"""결제·주문 공통 설정, 도매 금액 계산, PG 승인 클라이언트."""
import base64
import json
import logging
import os
from typing import Optional

import requests
from fastapi import Request
from firebase_admin import db as rtdb
from firebase_admin import firestore

from api.rtdb_keys import sanitize_order_key

logger = logging.getLogger(__name__)


def get_base_url(request: Request) -> str:
    is_local = "localhost" in request.url.netloc or "127.0.0.1" in request.url.netloc
    scheme = "http" if is_local else "https"
    return f"{scheme}://{request.url.netloc}"

# -------------------------------------------------------------
# 다날 결제 설정 로드
# -------------------------------------------------------------
DANAL_CLIENT_KEY = ""

DANAL_MERCHANT_ID = ""

DANAL_SECRET_KEY = ""

DANAL_API_URL = "https://one-api.danalpay.com"

danal_config_path = os.path.join(os.path.dirname(__file__), "..", "database", "danal_api.json")

try:
    if os.path.exists(danal_config_path):
        with open(danal_config_path, "r", encoding="utf-8") as f:
            danal_data = json.load(f)
            DANAL_CLIENT_KEY = danal_data.get("client_key", "")
            DANAL_MERCHANT_ID = danal_data.get("merchant_id", "")
            DANAL_SECRET_KEY = danal_data.get("secret_key", "")
            DANAL_API_URL = danal_data.get("api_url", "https://api.danalpay.com")
except Exception as e:
    logger.error(f"🔥 다날 설정 로드 에러: {e}")

# -------------------------------------------------------------
# 카카오페이 & 토스페이 설정 로드
# -------------------------------------------------------------
KAKAOPAY_CID = ""

KAKAOPAY_SECRET_KEY = ""

TOSSPAY_API_KEY = ""

pay_config_path = os.path.join(os.path.dirname(__file__), "..", "database", "pay_api.json")

try:
    if os.path.exists(pay_config_path):
        with open(pay_config_path, "r", encoding="utf-8") as f:
            pay_data = json.load(f)
            kp_data = pay_data.get("kakaopay", {})
            KAKAOPAY_CID = kp_data.get("cid", "")
            KAKAOPAY_SECRET_KEY = kp_data.get("secret_key", "")
            tp_data = pay_data.get("tosspay", {})
            TOSSPAY_API_KEY = tp_data.get("api_key", "")
except Exception as e:
    logger.error(f"🔥 카카오페이/토스페이 설정 로드 에러: {e}")

def confirm_danal_payment(method: str, transaction_id: str, merchant_id: str, amount: int, order_id: str) -> dict:
    """
    다날 승인 API 호출 헬퍼
    """
    auth_str = f"{DANAL_SECRET_KEY}:"
    auth_bytes = auth_str.encode('utf-8')
    auth_b64 = base64.b64encode(auth_bytes).decode('utf-8')
    
    headers = {
        "Authorization": f"Basic {auth_b64}",
        "Content-Type": "application/json"
    }
    
    payload = {
        "method": method,
        "transactionId": transaction_id,
        "merchantId": merchant_id,
        "amount": amount,
        "orderId": order_id
    }
    
    confirm_url = f"{DANAL_API_URL.rstrip('/')}/payments/confirm"
    
    try:
        response = requests.post(confirm_url, json=payload, headers=headers, timeout=10)
        logger.info(f"Danal Confirm Request Payload: {payload}")
        logger.info(f"Danal Confirm Response: {response.status_code} - {response.text}")
        if response.status_code == 200:
            return response.json()
        else:
            try:
                err_data = response.json()
                return err_data
            except Exception:
                return {"code": "HTTP_ERROR", "message": f"HTTP {response.status_code}: {response.text}"}
    except Exception as e:
        logger.error(f"🔥 다날 승인 API 호출 에러: {e}")
        return {"code": "EXCEPTION", "message": "요청을 처리하는 중 오류가 발생했습니다. 잠시 후 다시 시도해 주세요."}

# -------------------------------------------------------------
# 헬퍼 함수: 이메일을 주문/예약 노드 키로 변환 (규칙은 api/rtdb_keys.py)
# -------------------------------------------------------------
def sanitize_email(email: str):
    return sanitize_order_key(email)

def _get_item_data_from_any_col(db_fs, item_id: str) -> Optional[dict]:
    """
    Firestore 'item_ato'(안티오크) 및 'item'(아무래도) 컬렉션에서 단일 상품을 1회 배치 RPC(get_all)로 통합 조회합니다.
    """
    if not item_id:
        return None
    refs = [
        db_fs.collection("item_ato").document(item_id),
        db_fs.collection("item").document(item_id),
    ]
    for snap in db_fs.get_all(refs):
        if snap.exists:
            return snap.to_dict()
    return None

def _get_items_map_from_any_col(db_fs, item_ids: list) -> dict:
    """
    여러 상품 ID를 'item_ato'와 'item' 두 컬렉션에서 단일 배치 RPC(get_all)로 한 번에 조회하여 {id: dict} 맵으로 반환합니다.
    """
    unique_ids = [iid for iid in dict.fromkeys(item_ids or []) if iid]
    if not unique_ids:
        return {}
    refs = []
    for iid in unique_ids:
        refs.append(db_fs.collection("item_ato").document(iid))
        refs.append(db_fs.collection("item").document(iid))
    result = {}
    for snap in db_fs.get_all(refs):
        if snap.exists and snap.id not in result:
            result[snap.id] = snap.to_dict()
    return result

# -------------------------------------------------------------
# 도매 파트너 할인 정책 (프론트 표시와 무관하게 서버가 최종 금액을 계산)
# -------------------------------------------------------------
WS_BULK_QTY_THRESHOLD = 5          # 총 수량 5개 이상

WS_BULK_DISCOUNT_RATE = 0.05       # 5% 할인

WS_AMOUNT_THRESHOLD = 300000       # 총 결제금액 30만원 이상

WS_AMOUNT_DISCOUNT_RATE = 0.05     # 5% 할인

def _compute_wholesale_order(cart: list, items_map: dict):
    """
    클라이언트가 보낸 장바구니에서는 상품 ID와 수량만 신뢰하고,
    단가는 Firestore의 도매가(wsPrice, 없으면 price)로 재계산합니다.
    반환: (정제된 장바구니, 최종 결제금액, 원금, 할인금액) / 검증 실패 시 None
    """
    sanitized_cart = []
    total_qty = 0
    raw_amount = 0
    for entry in cart or []:
        if not isinstance(entry, dict):
            return None
        item_id = str(entry.get("id") or "").strip()
        try:
            quantity = int(entry.get("quantity"))
        except (TypeError, ValueError):
            return None
        if not item_id or quantity <= 0:
            return None
        item_data = items_map.get(item_id)
        if not item_data:
            return None
        try:
            unit_price = int(float(item_data.get("wsPrice", item_data.get("price", 0))))
        except (TypeError, ValueError):
            return None
        if unit_price <= 0:
            return None
        total_qty += quantity
        raw_amount += unit_price * quantity
        sanitized_cart.append({
            "id": item_id,
            "name": item_data.get("name", entry.get("name", "")),
            "unit_price": unit_price,
            "quantity": quantity,
            "total_price": unit_price * quantity,
        })
    if raw_amount <= 0:
        return None

    discount_rate = 0.0
    if total_qty >= WS_BULK_QTY_THRESHOLD:
        discount_rate += WS_BULK_DISCOUNT_RATE
    if raw_amount >= WS_AMOUNT_THRESHOLD:
        discount_rate += WS_AMOUNT_DISCOUNT_RATE
    discount_amount = int(raw_amount * discount_rate)  # 프론트 Math.floor와 동일한 내림 처리
    return sanitized_cart, raw_amount - discount_amount, raw_amount, discount_amount

def _resolve_order_amount(email: str, order_id: str):
    """
    결제 준비 단계에서 사용할 금액을 가주문에 저장된 서버 계산값으로부터 조회합니다.
    (클라이언트가 전달한 금액은 신뢰하지 않습니다.)
    일반 고객 주문(GORD)과 도매 주문(ws_orders)을 모두 지원합니다.
    반환: (금액, 오류 메시지)
    """
    if not order_id:
        return None, "주문번호가 누락되었습니다."

    if order_id.startswith("GORD"):
        order_data = rtdb.reference(f"booking_orders/{order_id}").get()
        if not order_data:
            return None, "가주문 정보를 찾을 수 없습니다."
        owner = (order_data.get("customer") or {}).get("email")
        if owner != email:
            return None, "주문 소유자가 일치하지 않습니다."
    else:
        safe_email = sanitize_email(email)
        order_data = rtdb.reference(f"ws_orders/{safe_email}/{order_id}").get()
        if not order_data:
            return None, "가주문 정보를 찾을 수 없습니다."

    if order_data.get("status") == "결제 완료":
        return None, "이미 결제가 완료된 주문입니다."

    try:
        amount = int(order_data.get("amount"))
    except (TypeError, ValueError):
        return None, "주문 금액을 확인할 수 없습니다."
    if amount <= 0:
        return None, "주문 금액을 확인할 수 없습니다."
    return amount, None

# -------------------------------------------------------------
# 텔레그램 설정 로드
# -------------------------------------------------------------
TELEGRAM_TOKEN = ""

CANCEL_CHAT_ID = ""

REQUEST_CHAT_ID = ""

tg_path = os.path.join(os.path.dirname(__file__), "..", "database", "telegram.json")

try:
    if os.path.exists(tg_path):
        with open(tg_path, "r", encoding="utf-8") as f:
            tg_data = json.load(f)
            TELEGRAM_TOKEN = tg_data.get("bot_token", "")
            CANCEL_CHAT_ID = tg_data.get("user_cancel_id", "")
            REQUEST_CHAT_ID = tg_data.get("user_request_id", "")
except Exception as e:
    logger.error(f"🔥 텔레그램 설정 로드 에러: {e}")

def send_telegram_message(chat_id, text):
    if not TELEGRAM_TOKEN or not chat_id:
        return
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    try:
        requests.post(url, json={"chat_id": chat_id, "text": text, "parse_mode": "HTML"}, timeout=3)
    except Exception as e:
        logger.error(f"🔥 텔레그램 발송 에러: {e}")

# -------------------------------------------------------------
# 🏁 피팅 서비스 리뷰(후기) 연동 API 탑재
# -------------------------------------------------------------
def mask_name(name: str) -> str:
    if not name:
        return ""
    name = name.strip()
    length = len(name)
    if length <= 1:
        return name
    elif length == 2:
        return name[0] + "*"
    elif length == 3:
        return name[0] + "*" + name[2]
    else:
        return name[0] + "*" * (length - 2) + name[-1]

# -------------------------------------------------------------
# PG 승인 클라이언트 (성공 콜백에서 공통 사용)
# -------------------------------------------------------------
def kakaopay_approve(pg_token: str, tid: str, order_id: str):
    """카카오페이 결제 승인. 반환: (성공여부, 응답 JSON)"""
    url = "https://open-api.kakaopay.com/online/v1/payment/approve"
    headers = {
        "Authorization": f"SECRET_KEY {KAKAOPAY_SECRET_KEY}",
        "Content-Type": "application/json",
    }
    payload = {
        "cid": KAKAOPAY_CID,
        "tid": tid,
        "partner_order_id": order_id,
        "partner_user_id": order_id,
        "pg_token": pg_token,
    }
    response = requests.post(url, headers=headers, json=payload, timeout=10)
    try:
        return response.status_code == 200, response.json()
    except ValueError:
        return False, {}


def tosspay_execute(pay_token: str, order_id: str):
    """토스페이 결제 승인. 반환: (성공여부, 응답 JSON)"""
    url = "https://pay.toss.im/api/v2/execute"
    headers = {"Content-Type": "application/json"}
    payload = {
        "apiKey": TOSSPAY_API_KEY,
        "payToken": pay_token,
        "orderNo": order_id,
    }
    response = requests.post(url, headers=headers, json=payload, timeout=10)
    try:
        data = response.json()
    except ValueError:
        return False, {}
    return response.status_code == 200 and data.get("code") == 0, data

