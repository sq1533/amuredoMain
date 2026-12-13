from fastapi import APIRouter, Request, HTTPException, BackgroundTasks, Form, Query
from fastapi.responses import JSONResponse, RedirectResponse, HTMLResponse
from starlette.concurrency import run_in_threadpool
from typing import Optional
import requests
import json
import logging
import os
import random
import re
import base64
from datetime import datetime, timedelta, timezone
from firebase_admin import db as rtdb
from firebase_admin import firestore

logger = logging.getLogger(__name__)

router = APIRouter()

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
# 헬퍼 함수: 이메일을 DB 키로 안전하게 변환 (. -> ,)
# -------------------------------------------------------------
def sanitize_email(email: str):
    return email.replace(".", ",")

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
    반환: (금액, 오류 메시지)
    """
    if not order_id:
        return None, "주문번호가 누락되었습니다."

    if order_id.startswith("BKORD"):
        order_data = rtdb.reference(f"booking_orders/{order_id}").get()
        if not order_data:
            return None, "가주문 정보를 찾을 수 없습니다."
        owner = (order_data.get("customer") or {}).get("email")
        if owner and owner != email:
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


@router.get("/config")
async def get_payment_config(request: Request):
    """
    프론트엔드(SDK)를 그릴 때 필요한 다날 클라이언트 키 및 가맹점 ID 및 24시간 가상계좌 기한을 안전하게 제공
    """
    if not request.session.get("user_id"):
        raise HTTPException(status_code=403, detail="Unauthorized")
        
    kst = timezone(timedelta(hours=9))
    expire_time = datetime.now(kst) + timedelta(hours=24)
    expire_datetime_str = expire_time.strftime("%Y%m%d%H%M%S")
    expire_date_str = expire_time.strftime("%Y%m%d")
    expire_time_str = expire_time.strftime("%H%M")
    
    return {
        "client_key": DANAL_CLIENT_KEY,
        "merchant_id": DANAL_MERCHANT_ID,
        "expire_datetime": expire_datetime_str,
        "expire_date": expire_date_str,
        "expire_time": expire_time_str
    }

@router.post("/pending_order")
async def create_pending_order(request: Request):
    """
    고객이 결제 버튼을 눌렀을 때 결제창을 띄우기 직전에 호출됨.
    장바구니의 상품 ID/수량만 받아 도매가로 금액을 서버에서 재계산한 뒤
    계층 구조(ws_orders/email/orderId)로 가주문을 저장합니다.
    """
    email = request.session.get("user_id")
    if not email or not request.session.get("is_wholesale"):
        return JSONResponse(status_code=403, content={"status": "error", "message": "권한 없음"})

    try:
        body = await request.json()
    except Exception:
        return JSONResponse(status_code=400, content={"status": "error", "message": "요청 형식이 올바르지 않습니다."})

    order_id = body.get("orderId")
    if not order_id:
        return JSONResponse(status_code=400, content={"status": "error", "message": "주문번호가 누락되었습니다."})

    safe_email = sanitize_email(email)

    def _save_pending_order():
        db_fs = firestore.client()
        cart = body.get("cart", [])
        items_map = _get_items_map_from_any_col(
            db_fs,
            [entry.get("id") for entry in cart if isinstance(entry, dict)],
        )
        computed = _compute_wholesale_order(cart, items_map)
        if not computed:
            return None
        sanitized_cart, amount, raw_amount, discount_amount = computed

        ref = rtdb.reference(f'ws_orders/{safe_email}/{order_id}')
        ref.set({
            "orderId": order_id,
            "orderName": body.get("orderName"),
            "amount": amount,
            "rawAmount": raw_amount,
            "discountAmount": discount_amount,
            "cart": sanitized_cart,
            "customer": {
                "name": body.get("customerName"),
                "phone": body.get("customerPhone"),
                "email": email
            },
            "shipping": {
                "postcode": body.get("postcode"),
                "address": body.get("address"),
                "detailAddress": body.get("detailAddress")
            },
            "status": "결제대기",
            "createdAt": datetime.now().isoformat()
        })
        return amount

    try:
        amount = await run_in_threadpool(_save_pending_order)
    except Exception as e:
        logger.error(f"🔥 가주문 생성 에러: {e}")
        return JSONResponse(status_code=500, content={"status": "error", "message": "가주문 생성 중 오류가 발생했습니다."})

    if amount is None:
        return JSONResponse(status_code=400, content={"status": "error", "message": "주문 상품 정보를 확인할 수 없습니다. 장바구니를 다시 확인해 주세요."})

    return {"status": "success", "amount": amount}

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

@router.get("/my_orders")
def get_my_orders(request: Request):
    """
    현재 로그인한 도매 유저의 전체 주문 내역을 계층 구조에서 가져옴.
    """
    email = request.session.get("user_id")
    if not email:
        return JSONResponse(status_code=403, content={"status": "error", "message": "권한 없음"})
    
    try:
        safe_email = sanitize_email(email)
        ref = rtdb.reference(f'ws_orders/{safe_email}')
        orders_dict = ref.get() # 해당 유저의 모든 주문 노드 가져오기
        
        if not orders_dict:
            return []
            
        # 🏁 [필터링] '결제대기' 상태인 주문은 리스트에 포함하지 않음
        orders_list = [v for v in orders_dict.values() if v.get('status') != "결제대기"]
        
        # 최신순 정렬 (생성일자 기준 내림차순)
        orders_list.sort(key=lambda x: x.get('createdAt', ''), reverse=True)
        
        return orders_list
    except Exception as e:
        logger.error(f"🔥 내 주문 목록 로드 에러: {e}")
        return JSONResponse(status_code=500, content={"status": "error", "message": "요청을 처리하는 중 오류가 발생했습니다. 잠시 후 다시 시도해 주세요."})

async def _handle_ws_order_claim(request: Request, background_tasks: BackgroundTasks, action_label: str, icon: str):
    """도매 주문 취소/교환 요청 공통 처리 헬퍼"""
    email = request.session.get("user_id")
    if not email:
        return JSONResponse(status_code=403, content={"status": "error", "message": "권한 없음"})

    try:
        body = await request.json()
        order_id = body.get("orderId")
        safe_email = sanitize_email(email)
        
        ref = rtdb.reference(f'ws_orders/{safe_email}/{order_id}')
        order_data = await run_in_threadpool(ref.get)
        if not order_data:
            return JSONResponse(status_code=404, content={"status": "error", "message": "주문을 찾을 수 없습니다."})

        customer = order_data.get("customer", {})
        message = (
            f"<b>{icon} 도매 주문 {action_label} 요청 알림</b>\n\n"
            f"<b>주문번호:</b> {order_id}\n"
            f"<b>주문명:</b> {order_data.get('orderName')}\n"
            f"<b>금액:</b> ₩{order_data.get('amount'):,}\n\n"
            f"<b>[{action_label} 요청 고객 정보]</b>\n"
            f"<b>성함:</b> {customer.get('name')}\n"
            f"<b>연락처:</b> {customer.get('phone')}\n"
            f"<b>이메일:</b> {customer.get('email')}\n"
        )
        background_tasks.add_task(send_telegram_message, CANCEL_CHAT_ID, message)
        await run_in_threadpool(ref.update, {"status": f"{action_label} 요청 완료"})
        return {"status": "success", "message": f"{action_label} 요청이 완료되었습니다. 관리자 확인 후 처리가 진행됩니다."}
    except Exception as e:
        logger.error(f"🔥 {action_label} 요청 처리 에러: {e}")
        return JSONResponse(status_code=500, content={"status": "error", "message": "요청을 처리하는 중 오류가 발생했습니다. 잠시 후 다시 시도해 주세요."})

@router.post("/cancel_request")
async def request_order_cancel(request: Request, background_tasks: BackgroundTasks):
    return await _handle_ws_order_claim(request, background_tasks, "취소", "🚨")

@router.post("/exchange_request")
async def request_order_exchange(request: Request, background_tasks: BackgroundTasks):
    return await _handle_ws_order_claim(request, background_tasks, "교환", "🔄")

def get_next_hour_slot(time_str: str) -> str:
    """
    'HHMM' 형식의 예약 시간을 1시간 뒤 슬롯으로 변환합니다.
    형식이 잘못되었거나 자정을 넘어가는 경우(예: 2300) 빈 문자열을 반환합니다.
    """
    raw = (time_str or "").strip()
    if not re.fullmatch(r"\d{4}", raw):
        return ""
    hour, minute = int(raw[:2]), int(raw[2:])
    if hour > 23 or minute > 59:
        return ""
    next_val = int(raw) + 100
    if next_val >= 2400:
        return ""
    return f"{next_val:04d}"

@router.get("/check_active_booking")
def check_active_booking(request: Request):
    """
    현재 로그인한 고객의 활성 예약("예약 완료" 상태)이 이미 존재하는지 검사합니다. (1인 1회 제한용)
    """
    email = request.session.get("user_id")
    if not email:
        return JSONResponse(status_code=403, content={"status": "error", "message": "로그인이 필요합니다."})
    
    try:
        safe_email = sanitize_email(email)
        ref = rtdb.reference(f'booking/{safe_email}')
        bookings_dict = ref.get()
        
        has_active = False
        if bookings_dict:
            for b in bookings_dict.values():
                if b.get("status") == "예약 완료":
                    has_active = True
                    break
                    
        return {"status": "success", "has_active": has_active}
    except Exception as e:
        logger.error(f"🔥 중복 예약 체크 에러: {e}")
        return JSONResponse(status_code=500, content={"status": "error", "message": "요청을 처리하는 중 오류가 발생했습니다. 잠시 후 다시 시도해 주세요."})

@router.get("/visit_schedule")
def get_visit_schedule(date: str):
    """
    특정 날짜(YYYY-MM-DD)의 본사 방문 피팅 예약 가능 시간 슬롯 현황을 RTDB에서 조회합니다.
    """
    try:
        if not re.match(r"^\d{4}-\d{2}-\d{2}$", date):
            return JSONResponse(status_code=400, content={"status": "error", "message": "올바르지 않은 날짜 형식입니다."})
            
        ref = rtdb.reference(f'schedule/{date}')
        slots = ref.get()
        if not slots:
            slots = {}
            
        return {"status": "success", "schedule": slots}
    except Exception as e:
        logger.error(f"🔥 방문 스케줄 조회 에러: {e}")
        return JSONResponse(status_code=500, content={"status": "error", "message": "요청을 처리하는 중 오류가 발생했습니다. 잠시 후 다시 시도해 주세요."})

# -------------------------------------------------------------
# 🏁 일반 매장 및 방문 피팅 예약 확정 API 엔진 탑재
# -------------------------------------------------------------
@router.post("/booking")
async def create_booking(request: Request, background_tasks: BackgroundTasks):
    """
    일반 고객 또는 도매 고객의 오프라인 안경점 피팅 또는 본사 방문 피팅 예약을 최종 확정합니다.
    1인 1회 예약 제한 정책을 확인하고 중복 예약을 방어합니다.
    """
    email = request.session.get("user_id")
    user_role = request.session.get("user_role", "guest")
    if not email:
        return JSONResponse(status_code=403, content={"status": "error", "message": "권한 없음. 로그인이 필요합니다."})
    
    try:
        body = await request.json()
        items = body.get("items", [])
        booking_type = body.get("bookingType", "store") # "store" (안경점) 또는 "visit" (본사 방문)
        
        # 1. 필수 데이터 검증 및 분기 정보 세팅
        store_name = ""
        reserved_date = ""
        reserved_time = ""
        address = ""
        next_time = ""
        
        if booking_type == "visit":
            reserved_date = body.get("reservedDate", "")
            reserved_time = body.get("reservedTime", "")
            address = body.get("address", "")
            if not items or not reserved_date or not reserved_time or not address:
                return JSONResponse(status_code=400, content={"status": "error", "message": "필수 방문 예약 정보가 누락되었습니다."})
            
            # 당일 예약 및 과거 예약 금지 검증 추가
            try:
                booking_date_obj = datetime.strptime(reserved_date, "%Y-%m-%d").date()
                if booking_date_obj <= datetime.now().date():
                    return JSONResponse(status_code=400, content={"status": "error", "message": "당일 예약 또는 과거 날짜의 예약은 불가능합니다."})
            except ValueError:
                return JSONResponse(status_code=400, content={"status": "error", "message": "올바르지 않은 예약 날짜 형식입니다."})
                
            next_time = get_next_hour_slot(reserved_time)
            if not next_time:
                return JSONResponse(status_code=400, content={"status": "error", "message": "올바르지 않은 예약 시간입니다."})
        else:
            store_name = body.get("storeName", "")
            if not items or not store_name:
                return JSONResponse(status_code=400, content={"status": "error", "message": "필수 안경점 예약 정보가 누락되었습니다."})

        now = datetime.now()
        booking_id = f"B{now.strftime('%y%m%d%H%M%S')}{random.randint(100, 999)}"
        safe_email = sanitize_email(email)

        def _execute_booking_tx():
            bookings_ref = rtdb.reference(f'booking/{safe_email}')
            existing_bookings = bookings_ref.get()
            if existing_bookings:
                for b in existing_bookings.values():
                    if b.get("status") == "예약 완료":
                        return ("ACTIVE_EXISTS", None, None, None)

            # 본사 방문 피팅 예약인 경우: RTDB 원자적 트랜잭션(Transaction)으로 연속 2시간 슬롯 선점
            if booking_type == "visit":
                schedule_ref = rtdb.reference(f'schedule/{reserved_date}')
                def _tx_lock_slots(current_slots):
                    if current_slots is None:
                        current_slots = {}
                    s1 = (current_slots.get(reserved_time) or {}).get("status", "available")
                    s2 = (current_slots.get(next_time) or {}).get("status", "available")
                    if s1 == "reserved" or s2 == "reserved":
                        raise rtdb.TransactionAbortedError("Slot already reserved")
                    current_slots[reserved_time] = {"status": "reserved", "booking_id": booking_id}
                    current_slots[next_time] = {"status": "reserved", "booking_id": booking_id}
                    return current_slots
                try:
                    schedule_ref.transaction(_tx_lock_slots)
                except rtdb.TransactionAbortedError:
                    return ("SLOT_TAKEN", None, None, None)

            db_fs = firestore.client()
            c_name = "알 수 없음"
            c_phone = "알 수 없음"
            if user_role == "general":
                user_doc = db_fs.collection("general_users").document(email).get()
                if user_doc.exists:
                    ud = user_doc.to_dict()
                    c_name = ud.get("name", "일반 고객")
                    c_phone = ud.get("phoneNumber", "연락처 미등록")
            elif user_role == "wholesale":
                user_doc = db_fs.collection("wholesale_users").document(email).get()
                if user_doc.exists:
                    ud = user_doc.to_dict()
                    c_name = ud.get("name", "도매 고객")
                    c_phone = ud.get("business_number", "사업자 회원")

            f_item_name = "안경 상품"
            if len(items) > 0:
                try:
                    idata = _get_item_data_from_any_col(db_fs, items[0])
                    if idata:
                        f_item_name = idata.get("name", "안경 상품")
                except Exception as ie:
                    logger.error(f"🔥 예약 상품 정보 연동 중 에러: {ie}")

            booking_data = {
                "bookingId": booking_id,
                "items": items,
                "bookingType": booking_type,
                "storeName": store_name,
                "reservedDate": reserved_date,
                "reservedTime": reserved_time,
                "address": address,
                "customerName": c_name,
                "customerPhone": c_phone,
                "customerEmail": email,
                "status": "예약 완료",
                "createdAt": now.isoformat()
            }
            bookings_ref.child(booking_id).set(booking_data)
            return ("OK", c_name, c_phone, f_item_name)

        tx_status, customer_name, customer_phone, first_item_name = await run_in_threadpool(_execute_booking_tx)
        if tx_status == "ACTIVE_EXISTS":
            return JSONResponse(status_code=400, content={"status": "error", "message": "이미 활성화된 피팅 예약 내역이 존재합니다. 예약은 1인당 1회만 가능합니다."})
        if tx_status == "SLOT_TAKEN":
            return JSONResponse(status_code=400, content={"status": "error", "message": "선택하신 시간대에 이미 다른 예약이 확정되었습니다. 다른 시간을 선택해 주세요."})

        goods_summary = f"{first_item_name} 포함 총 {len(items)}개"
        
        # 7. 텔레그램 user_request_id 채널로 접수 메시지 전송
        if booking_type == "visit":
            place_info = f"방문 피팅 장소: {address} ({reserved_date} {reserved_time[0:2]}:{reserved_time[2:4]} ~ 2시간)"
        else:
            place_info = f"예약매장: {store_name}"
            if address:
                place_info += f" ({address})"
        tg_message = (
            f"📅 <b>[신규 피팅 예약 접수]</b>\n\n"
            f"<b>예약번호:</b> {booking_id}\n"
            f"<b>예약유형:</b> {'1:1 안경 피팅' if booking_type == 'visit' else '안경점 매장 피팅'}\n"
            f"<b>예약고객:</b> {customer_name} ({email})\n"
            f"<b>연락처:</b> {customer_phone}\n"
            f"<b>{place_info}</b>\n"
            f"<b>예약상품:</b> {goods_summary}\n"
            f"<b>접수일시:</b> {now.strftime('%Y-%m-%d %H:%M:%S')}\n"
        )
        
        if REQUEST_CHAT_ID:
            background_tasks.add_task(send_telegram_message, REQUEST_CHAT_ID, tg_message)
            
        return {"status": "success", "bookingId": booking_id}
        
    except Exception as e:
        logger.error(f"🔥 피팅 예약 처리 중 에러: {e}")
        return JSONResponse(status_code=500, content={"status": "error", "message": "요청을 처리하는 중 오류가 발생했습니다. 잠시 후 다시 시도해 주세요."})

# -------------------------------------------------------------
# 🏁 일반 매장 피팅 예약 조회 및 취소 API 엔진 탑재
# -------------------------------------------------------------
@router.get("/my_bookings")
def get_my_bookings(request: Request):
    """
    현재 로그인한 고객의 오프라인 안경점 피팅 예약 내역 목록을 RTDB에서 조회합니다.
    """
    email = request.session.get("user_id")
    if not email:
        return JSONResponse(status_code=403, content={"status": "error", "message": "로그인이 필요합니다."})
        
    try:
        safe_email = sanitize_email(email)
        ref = rtdb.reference(f'booking/{safe_email}')
        bookings_dict = ref.get()
        
        if not bookings_dict:
            return []
            
        # 🏁 리스트로 전환 및 생성일시 기준 내림차순(최신순) 정렬
        bookings_list = list(bookings_dict.values())
        bookings_list.sort(key=lambda x: x.get('createdAt', ''), reverse=True)
        
        return bookings_list
    except Exception as e:
        logger.error(f"🔥 내 예약 목록 로드 에러: {e}")
        return JSONResponse(status_code=500, content={"status": "error", "message": "요청을 처리하는 중 오류가 발생했습니다. 잠시 후 다시 시도해 주세요."})

@router.post("/booking/{booking_id}/cancel")
async def cancel_booking(request: Request, booking_id: str, background_tasks: BackgroundTasks):
    """
    고객의 오프라인 안경점 피팅 예약을 취소합니다.
    1. RTDB의 예약 데이터 상태를 '예약 취소'로 업데이트합니다. (고객 이력 보존 목적)
    2. 텔레그램 bot_token 및 user_cancel_id 채널을 통해 취소 알림을 발송합니다.
    """
    email = request.session.get("user_id")
    if not email:
        return JSONResponse(status_code=403, content={"status": "error", "message": "로그인이 필요합니다."})
        
    try:
        safe_email = sanitize_email(email)
        
        # 🏁 RTDB에서 기존 예약 정보 조회 (스레드풀 비동기 위임)
        ref = rtdb.reference(f'booking/{safe_email}/{booking_id}')
        booking_data = await run_in_threadpool(ref.get)
        
        if not booking_data:
            return JSONResponse(status_code=404, content={"status": "error", "message": "예약 내역을 찾을 수 없습니다."})
            
        # 🏁 [신규] 당일 취소 제한 및 과거 예약 취소 차단 로직 적용
        booking_type = booking_data.get("bookingType", "store")
        kst = timezone(timedelta(hours=9))
        now_kst = datetime.now(kst)
        today_kst = now_kst.date()

        if booking_type == "visit":
            reserved_date_str = booking_data.get("reservedDate")
            if reserved_date_str:
                try:
                    reserved_date = datetime.strptime(reserved_date_str, "%Y-%m-%d").date()
                    if reserved_date <= today_kst:
                        return JSONResponse(
                            status_code=400,
                            content={
                                "status": "error",
                                "message": "방문 피팅 당일(또는 예약일 이후)에는 예약 취소가 불가능합니다. 취소는 예약 전날까지만 가능합니다."
                            }
                        )
                except Exception as date_err:
                    logger.error(f"🔥 예약일 파싱 에러: {date_err}")
        elif booking_type == "store":
            created_at_str = booking_data.get("createdAt")
            if created_at_str:
                try:
                    created_at = datetime.fromisoformat(created_at_str)
                    if created_at.tzinfo is not None:
                        now_compare = datetime.now(timezone.utc)
                        time_diff = now_compare - created_at
                    else:
                        now_compare = datetime.now()
                        time_diff = now_compare - created_at
                    
                    if time_diff > timedelta(days=7):
                        return JSONResponse(
                            status_code=400,
                            content={
                                "status": "error",
                                "message": "안경점 매장 피팅 예약은 접수 후 7일 이내에만 취소할 수 있습니다."
                            }
                        )
                except Exception as date_err:
                    logger.error(f"🔥 매장 접수일 파싱 에러: {date_err}")
        
        def _execute_cancel_db():
            ref.update({
                "status": "예약 취소",
                "cancelledAt": datetime.now().isoformat()
            })
            if booking_type == "visit":
                r_date = booking_data.get("reservedDate")
                r_time = booking_data.get("reservedTime")
                if r_date and r_time:
                    n_time = get_next_hour_slot(r_time)
                    if n_time:
                        schedule_ref = rtdb.reference(f'schedule/{r_date}')
                        schedule_ref.child(r_time).update({"status": "available", "booking_id": None})
                        schedule_ref.child(n_time).update({"status": "available", "booking_id": None})
            db_fs = firestore.client()
            items_arr = booking_data.get("items", [])
            f_name = "안경 상품"
            if len(items_arr) > 0:
                try:
                    idata = _get_item_data_from_any_col(db_fs, items_arr[0])
                    if idata:
                        f_name = idata.get("name", "안경 상품")
                except Exception as exc:
                    logger.warning(f"⚠️ 예약 상품명 조회 실패(기본값 사용): {exc}")
            return f_name

        first_item_name = await run_in_threadpool(_execute_cancel_db)
        customer_name = booking_data.get("customerName", "알 수 없음")
        customer_phone = booking_data.get("customerPhone", "알 수 없음")
        store_name = booking_data.get("storeName", "미선택 매장")
        items = booking_data.get("items", [])
        goods_summary = f"{first_item_name} 포함 총 {len(items)}개"
        
        tg_message = (
            f"🚨 <b>[매장 피팅 예약 취소 알림]</b>\n\n"
            f"<b>예약번호:</b> {booking_id}\n"
            f"<b>예약고객:</b> {customer_name} ({email})\n"
            f"<b>연락처:</b> {customer_phone}\n"
            f"<b>예약매장:</b> {store_name}\n"
            f"<b>예약상품:</b> {goods_summary}\n"
            f"<b>취소일시:</b> {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
        )
        
        if CANCEL_CHAT_ID:
            background_tasks.add_task(send_telegram_message, CANCEL_CHAT_ID, tg_message)
            
        return {"status": "success", "message": "예약이 성공적으로 취소되었습니다."}
        
    except Exception as e:
        logger.error(f"🔥 매장 피팅 예약 취소 에러: {e}")
        return JSONResponse(status_code=500, content={"status": "error", "message": "요청을 처리하는 중 오류가 발생했습니다. 잠시 후 다시 시도해 주세요."})

@router.get("/search_external_store")
async def search_external_store(request: Request, keyword: str):
    """
    사용자의 동/면 입력값을 받아 "{keyword} 안경원"으로 카카오 로컬 검색 API를 호출합니다.
    """
    email = request.session.get("user_id")
    if not email:
        return JSONResponse(status_code=403, content={"status": "error", "message": "권한 없음. 로그인이 필요합니다."})
    
    if not keyword or not keyword.strip():
        return JSONResponse(status_code=400, content={"status": "error", "message": "검색어를 입력해 주세요."})
        
    # 카카오 API 키 로드
    api_key = ""
    kakao_path = os.path.join(os.path.dirname(__file__), "..", "database", "kakao_api.json")
    try:
        if os.path.exists(kakao_path):
            with open(kakao_path, "r", encoding="utf-8") as f:
                kakao_data = json.load(f)
                api_key = kakao_data.get("client_id", "")
    except Exception as e:
        logger.error(f"🔥 카카오 API 설정 로드 에러: {e}")
        return JSONResponse(status_code=500, content={"status": "error", "message": "카카오 API 설정을 불러올 수 없습니다."})
        
    if not api_key:
        return JSONResponse(status_code=500, content={"status": "error", "message": "카카오 API 키가 설정되지 않았습니다."})
        
    try:
        # "{입력값} 안경원" 검색어 조합
        query_str = f"{keyword.strip()} 안경원"
        url = "https://dapi.kakao.com/v2/local/search/keyword.json"
        headers = {
            "Authorization": f"KakaoAK {api_key}"
        }
        params = {
            "query": query_str,
            "size": 15 # 최대 15개 반환
        }
        
        response = await run_in_threadpool(requests.get, url, headers=headers, params=params, timeout=5)
        if response.status_code != 200:
            logger.error(f"🔥 카카오 로컬 API 호출 에러: {response.text}")
            return JSONResponse(status_code=response.status_code, content={"status": "error", "message": "카카오 API 호출에 실패했습니다."})
            
        result = response.json()
        documents = result.get("documents", [])
        
        # 필요한 정보만 가공하여 리턴
        stores = []
        for doc in documents:
            stores.append({
                "id": doc.get("id"),
                "place_name": doc.get("place_name"),
                "address_name": doc.get("address_name"),
                "road_address_name": doc.get("road_address_name"),
                "phone": doc.get("phone"),
                "place_url": doc.get("place_url")
            })
            
        return {"status": "success", "stores": stores}
    except Exception as e:
        logger.error(f"🔥 외부 매장 검색 에러: {e}")
        return JSONResponse(status_code=500, content={"status": "error", "message": "요청을 처리하는 중 오류가 발생했습니다. 잠시 후 다시 시도해 주세요."})

# -------------------------------------------------------------
# 🏁 피팅 완료 상품 선택 결제 신규 API 엔지니어링 탑재
# -------------------------------------------------------------
@router.get("/booking_checkout_details/{booking_id}")
def get_booking_checkout_details(request: Request, booking_id: str):
    """
    고객의 피팅 완료된 예약건의 상세 내역 및 상품 목록을 조회합니다.
    도매가(wsPrice)는 절대 참조하지 않고 일반 소비자 가격(price)만 강제 적용합니다.
    """
    email = request.session.get("user_id")
    if not email:
        return JSONResponse(status_code=403, content={"status": "error", "message": "로그인이 필요합니다."})
        
    try:
        safe_email = sanitize_email(email)
        
        # 1. 예약 정보 조회
        ref = rtdb.reference(f'booking/{safe_email}/{booking_id}')
        booking_data = ref.get()
        if not booking_data:
            return JSONResponse(status_code=404, content={"status": "error", "message": "예약 내역을 찾을 수 없습니다."})
            
        # 2. 예약 상태 검증 (이용 완료 또는 결제 완료일 때만 접근 가능)
        if booking_data.get("status") not in ["이용 완료", "결제 완료"]:
            return JSONResponse(status_code=400, content={"status": "error", "message": "피팅이 완료되지 않은 예약건은 결제할 수 없습니다."})
            
        # 3. 예약된 안경 아이템들의 정보 및 일반 소비자 가격 배치 조회 ('item_ato' 및 'item' 통합)
        db_fs = firestore.client()
        items_arr = booking_data.get("items", [])
        items_map = _get_items_map_from_any_col(db_fs, items_arr)
        
        items_list = []
        for item_id in items_arr:
            idata = items_map.get(item_id)
            if idata:
                # 오직 일반 소비자 가격(price)만 획득 (wsPrice 무시)
                price_val = idata.get("price", 0)
                items_list.append({
                    "id": item_id,
                    "name": idata.get("name", "안경 상품"),
                    "image": (idata.get("paths") and idata.get("paths")[0]) or "/static/img/ready.webp",
                    "category": idata.get("category", ""),
                    "price": price_val
                })
            else:
                items_list.append({
                    "id": item_id,
                    "name": f"안경 상품 ({item_id})",
                    "image": "/static/img/ready.webp",
                    "category": "",
                    "price": 0
                })
                
        # 4. 이미 결제 완료된 내역이 존재하는지 확인
        payment_ref = rtdb.reference(f'booking_payments/{booking_id}')
        payment_data = payment_ref.get() or {}
        
        paid_items = []
        for p_order in payment_data.values():
            if p_order.get("status") == "결제 완료":
                paid_items.extend(p_order.get("paidItems", []))

        return {
            "status": "success", 
            "booking": booking_data, 
            "items": items_list,
            "paidItems": paid_items
        }
    except Exception as e:
        logger.error(f"🔥 결제 상세 조회 에러: {e}")
        return JSONResponse(status_code=500, content={"status": "error", "message": "요청을 처리하는 중 오류가 발생했습니다. 잠시 후 다시 시도해 주세요."})

@router.post("/pending_booking_order")
async def create_pending_booking_order(request: Request):
    """
    피팅 상품 결제를 위해 토스페이먼츠창을 띄우기 전 가주문을 임시 생성합니다.
    클라이언트가 전달한 금액을 신뢰하지 않고 서버에서 직접 소비자 가격 기준으로 총액을 계산하여 검증합니다.
    """
    email = request.session.get("user_id")
    if not email:
        return JSONResponse(status_code=403, content={"status": "error", "message": "로그인이 필요합니다."})
        
    try:
        body = await request.json()
        booking_id = body.get("bookingId")
        selected_item_ids = body.get("items", [])
        address = body.get("address", "")
        phone = body.get("phone", "")
        
        if not booking_id or not selected_item_ids:
            return JSONResponse(status_code=400, content={"status": "error", "message": "필수 결제 요청 정보가 누락되었습니다."})
            
        safe_email = sanitize_email(email)
        
        def _prepare_pending_booking_order():
            db_fs = firestore.client()
            if booking_id.startswith("DIRECT-"):
                user_doc = db_fs.collection("general_users").document(email).get()
                user_name = "일반 고객"
                user_phone = ""
                if user_doc.exists:
                    ud = user_doc.to_dict()
                    user_name = ud.get("name", "일반 고객")
                    user_phone = ud.get("phoneNumber", "")
                b_data = {
                    "customerName": user_name,
                    "customerPhone": user_phone,
                    "bookingType": "direct"
                }
            else:
                booking_ref = rtdb.reference(f'booking/{safe_email}/{booking_id}')
                b_data = booking_ref.get()
                if not b_data:
                    return ("NOT_FOUND", None, 0)

            for iid in selected_item_ids:
                if not booking_id.startswith("DIRECT-") and iid not in b_data.get("items", []):
                    return ("INVALID_ITEM", None, 0)

            items_map = _get_items_map_from_any_col(db_fs, selected_item_ids)
            t_amount = 0
            for iid in selected_item_ids:
                idata = items_map.get(iid)
                if idata:
                    t_amount += int(idata.get("price", 0))

            if t_amount <= 0:
                return ("INVALID_AMOUNT", None, 0)

            now_dt = datetime.now()
            ord_id = f"BKORD{now_dt.strftime('%y%m%d%H%M%S')}{random.randint(100, 999)}"
            ref = rtdb.reference(f'booking_orders/{ord_id}')
            ref.set({
                "orderId": ord_id,
                "bookingId": booking_id,
                "amount": t_amount,
                "items": selected_item_ids,
                "customer": {
                    "name": b_data.get("customerName", "고객"),
                    "phone": phone or b_data.get("customerPhone", ""),
                    "email": email
                },
                "address": address or b_data.get("address", ""),
                "status": "결제대기",
                "createdAt": now_dt.isoformat()
            })
            return ("OK", ord_id, t_amount)

        prep_status, order_id, total_amount = await run_in_threadpool(_prepare_pending_booking_order)
        if prep_status == "NOT_FOUND":
            return JSONResponse(status_code=404, content={"status": "error", "message": "예약 내역을 찾을 수 없습니다."})
        if prep_status == "INVALID_ITEM":
            return JSONResponse(status_code=400, content={"status": "error", "message": "예약 내역에 포함되지 않은 상품이 선택되었습니다."})
        if prep_status == "INVALID_AMOUNT":
            return JSONResponse(status_code=400, content={"status": "error", "message": "결제 금액이 올바르지 않습니다."})
        
        return {"status": "success", "orderId": order_id, "amount": total_amount}
    except Exception as e:
        logger.error(f"🔥 피팅 가주문 생성 에러: {e}")
        return JSONResponse(status_code=500, content={"status": "error", "message": "요청을 처리하는 중 오류가 발생했습니다. 잠시 후 다시 시도해 주세요."})

# -------------------------------------------------------------
# 🏁 다날 결제 전용 성공/실패 콜백 엔드포인트
# -------------------------------------------------------------
async def process_wholesale_success(
    request: Request,
    background_tasks: BackgroundTasks,
    orderId: Optional[str] = None,
    orderNo: Optional[str] = None,
    pg_token: Optional[str] = None,
    code: Optional[str] = None,
    message: Optional[str] = None,
    transactionId: Optional[str] = None,
    method: Optional[str] = None,
    amount: Optional[int] = None
):
    final_order_id = orderId or orderNo
    if not final_order_id:
        return RedirectResponse(url="/wholesale/cart", status_code=303)
        
    email = request.session.get("user_id")
    if not email:
        return RedirectResponse(url="/login")

    # 0. 중복 결제 승인 콜백 멱등성(Idempotency) 방어: 이미 '결제 완료'된 주문이면 즉시 성공 페이지로 이동
    safe_session_email = sanitize_email(email)
    existing_ws_ref = rtdb.reference(f"ws_orders/{safe_session_email}/{final_order_id}")
    existing_ws_order = await run_in_threadpool(existing_ws_ref.get)
    if existing_ws_order and existing_ws_order.get("status") == "결제 완료":
        redirect_response = RedirectResponse(url=f"/wholesale/success?orderId={final_order_id}", status_code=303)
        redirect_response.delete_cookie(key="wholesale_cart", path="/")
        return redirect_response

    # 1. 결제수단 판별
    # pg_token이 전달된 경우 -> 카카오페이
    if pg_token:
        ref = rtdb.reference(f"payment_temp/{final_order_id}")
        temp_data = await run_in_threadpool(ref.get)
        if not temp_data:
            return await process_payment_fail(request, code="SESSION_NOT_FOUND", message="가결제 세션 정보를 찾을 수 없습니다.", orderId=final_order_id)
        
        tid = temp_data.get("tid")
        customer_email = temp_data.get("email")
        
        url = "https://open-api.kakaopay.com/online/v1/payment/approve"
        headers = {
            "Authorization": f"SECRET_KEY {KAKAOPAY_SECRET_KEY}",
            "Content-Type": "application/json"
        }
        payload = {
            "cid": KAKAOPAY_CID,
            "tid": tid,
            "partner_order_id": final_order_id,
            "partner_user_id": final_order_id,
            "pg_token": pg_token
        }
        response = await run_in_threadpool(requests.post, url, headers=headers, json=payload, timeout=10)
        res_json = response.json()
        if response.status_code != 200:
            err_msg = res_json.get("msg", "카카오페이 승인 실패")
            return await process_payment_fail(request, code="APPROVE_ERROR", message=err_msg, orderId=final_order_id)
            
        await run_in_threadpool(ref.delete)
        
        safe_email = sanitize_email(customer_email)
        ws_order_ref = rtdb.reference(f"ws_orders/{safe_email}/{final_order_id}")
        await run_in_threadpool(ws_order_ref.update, {
            "status": "결제 완료",
            "transactionId": tid,
            "paidAt": datetime.now().isoformat(),
            "method": "KAKAOPAY",
            "pgProvider": "kakaopay"
        })
        
        redirect_response = RedirectResponse(url=f"/wholesale/success?orderId={final_order_id}", status_code=303)
        redirect_response.delete_cookie(key="wholesale_cart", path="/")
        return redirect_response

    # code와 transactionId가 전달된 경우 -> 다날
    elif code and transactionId:
        if code != "SUCCESS":
            return RedirectResponse(url=f"/wholesale/order?status=fail&message={message}", status_code=303)
            
        safe_email = sanitize_email(email)
        ref = rtdb.reference(f'ws_orders/{safe_email}/{final_order_id}')
        order_data = await run_in_threadpool(ref.get)
        if not order_data:
            return RedirectResponse(url="/wholesale/cart", status_code=303)
            
        if amount is not None and int(amount) != int(order_data.get("amount", 0)):
            return RedirectResponse(url="/wholesale/cart", status_code=303)
            
        confirm_res = await run_in_threadpool(
            confirm_danal_payment,
            method=method or "DANAL",
            transaction_id=transactionId,
            merchant_id=DANAL_MERCHANT_ID,
            amount=int(amount) if amount is not None else int(order_data.get("amount", 0)),
            order_id=final_order_id
        )
        if confirm_res.get("code") != "SUCCESS":
            err_msg = confirm_res.get("message", "결제 승인 실패")
            return RedirectResponse(url=f"/wholesale/order?status=fail&message={err_msg}", status_code=303)
            
        confirm_method = confirm_res.get("method") or method or "DANAL"
        status_text = "결제 완료"
        
        update_payload = {
            "status": status_text,
            "transactionId": transactionId,
            "method": confirm_method,
            "pgProvider": "danal",
            "paidAt": datetime.now().isoformat()
        }
        
        await run_in_threadpool(ref.update, update_payload)
        
        redirect_response = RedirectResponse(url=f"/wholesale/success?orderId={final_order_id}", status_code=303)
        redirect_response.delete_cookie(key="wholesale_cart", path="/")
        return redirect_response

    # 그 외의 경우 -> 토스페이
    else:
        ref = rtdb.reference(f"payment_temp/{final_order_id}")
        temp_data = await run_in_threadpool(ref.get)
        if not temp_data:
            return await process_payment_fail(request, code="SESSION_NOT_FOUND", message="가결제 세션 정보를 찾을 수 없습니다.", orderId=final_order_id)
            
        pay_token = temp_data.get("payToken")
        customer_email = temp_data.get("email")
        
        url = "https://pay.toss.im/api/v2/execute"
        headers = {"Content-Type": "application/json"}
        payload = {
            "apiKey": TOSSPAY_API_KEY,
            "payToken": pay_token,
            "orderNo": final_order_id
        }
        response = await run_in_threadpool(requests.post, url, headers=headers, json=payload, timeout=10)
        res_json = response.json()
        if response.status_code != 200 or res_json.get("code") != 0:
            err_msg = res_json.get("msg", "토스페이 승인 실패")
            return await process_payment_fail(request, code="EXECUTE_ERROR", message=err_msg, orderId=final_order_id)
            
        await run_in_threadpool(ref.delete)
        
        safe_email = sanitize_email(customer_email)
        ws_order_ref = rtdb.reference(f"ws_orders/{safe_email}/{final_order_id}")
        await run_in_threadpool(ws_order_ref.update, {
            "status": "결제 완료",
            "transactionId": pay_token,
            "paidAt": datetime.now().isoformat(),
            "method": "TOSSPAY",
            "pgProvider": "tosspay"
        })
        
        redirect_response = RedirectResponse(url=f"/wholesale/success?orderId={final_order_id}", status_code=303)
        redirect_response.delete_cookie(key="wholesale_cart", path="/")
        return redirect_response

async def process_booking_success(
    request: Request,
    background_tasks: BackgroundTasks,
    orderId: Optional[str] = None,
    orderNo: Optional[str] = None,
    pg_token: Optional[str] = None,
    code: Optional[str] = None,
    message: Optional[str] = None,
    transactionId: Optional[str] = None,
    method: Optional[str] = None,
    amount: Optional[int] = None
):
    final_order_id = orderId or orderNo
    if not final_order_id:
        return HTMLResponse(content="<h1>잘못된 결제 성공 요청입니다.</h1>", status_code=400)
        
    email = request.session.get("user_id")
    if not email:
        return RedirectResponse(url="/login")

    # 0. 중복 결제 승인 콜백 멱등성(Idempotency) 방어: 이미 '결제 완료'된 주문이면 즉시 성공 페이지로 이동
    existing_bk_order_ref = rtdb.reference(f"booking_orders/{final_order_id}")
    existing_bk_order = await run_in_threadpool(existing_bk_order_ref.get)
    if existing_bk_order and existing_bk_order.get("status") == "결제 완료":
        return RedirectResponse(url=f"/general/payment_success?orderId={final_order_id}", status_code=303)

    selected_method = ""
    pg_provider = ""
    resolved_transaction_id = ""
    resolved_amount = 0
    customer_email = ""
    
    # 1. 결제수단 판별 & 승인 처리
    if pg_token:
        # 카카오페이 승인
        ref = rtdb.reference(f"payment_temp/{final_order_id}")
        temp_data = await run_in_threadpool(ref.get)
        if not temp_data:
            return HTMLResponse(content="<h1>가결제 세션 정보를 찾을 수 없습니다.</h1>", status_code=404)
            
        tid = temp_data.get("tid")
        resolved_amount = temp_data.get("amount")
        customer_email = temp_data.get("email")
        
        url = "https://open-api.kakaopay.com/online/v1/payment/approve"
        headers = {
            "Authorization": f"SECRET_KEY {KAKAOPAY_SECRET_KEY}",
            "Content-Type": "application/json"
        }
        payload = {
            "cid": KAKAOPAY_CID,
            "tid": tid,
            "partner_order_id": final_order_id,
            "partner_user_id": final_order_id,
            "pg_token": pg_token
        }
        response = await run_in_threadpool(requests.post, url, headers=headers, json=payload, timeout=10)
        res_json = response.json()
        if response.status_code != 200:
            err_msg = res_json.get("msg", "카카오페이 승인 실패")
            return await process_payment_fail(request, code="APPROVE_ERROR", message=err_msg, orderId=final_order_id)
            
        await run_in_threadpool(ref.delete)
        selected_method = "KAKAOPAY"
        pg_provider = "kakaopay"
        resolved_transaction_id = tid

    elif code and transactionId:
        # 다날 승인
        if code != "SUCCESS":
            safe_msg = json.dumps(f"결제 인증 실패: {message}")
            return HTMLResponse(content=f"<script>alert({safe_msg}); window.location.href='/general/bookings';</script>", status_code=200)
            
        order_ref = rtdb.reference(f'booking_orders/{final_order_id}')
        order_data = existing_bk_order or await run_in_threadpool(order_ref.get)
        if not order_data:
            return HTMLResponse(content="<h1>가주문 정보를 찾을 수 없습니다.</h1>", status_code=404)
            
        customer_email = order_data.get("customer", {}).get("email")
        resolved_amount = order_data.get("amount", 0)
        
        if amount is not None and int(amount) != int(resolved_amount):
            return HTMLResponse(content="<h1>결제 승인 금액이 위조되었습니다.</h1>", status_code=400)
            
        confirm_res = await run_in_threadpool(
            confirm_danal_payment,
            method=method or "DANAL",
            transaction_id=transactionId,
            merchant_id=DANAL_MERCHANT_ID,
            amount=int(resolved_amount),
            order_id=final_order_id
        )
        if confirm_res.get("code") != "SUCCESS":
            err_msg = confirm_res.get("message", "결제 승인 실패")
            safe_msg = json.dumps(f"결제 승인 실패: {err_msg}")
            return HTMLResponse(content=f"<script>alert({safe_msg}); window.location.href='/general/bookings';</script>", status_code=200)
            
        selected_method = confirm_res.get("method") or method or "DANAL"
        pg_provider = "danal"
        resolved_transaction_id = transactionId

    else:
        # 토스페이 승인
        ref = rtdb.reference(f"payment_temp/{final_order_id}")
        temp_data = await run_in_threadpool(ref.get)
        if not temp_data:
            return HTMLResponse(content="<h1>가결제 세션 정보를 찾을 수 없습니다.</h1>", status_code=404)
            
        pay_token = temp_data.get("payToken")
        resolved_amount = temp_data.get("amount")
        customer_email = temp_data.get("email")
        
        url = "https://pay.toss.im/api/v2/execute"
        headers = {"Content-Type": "application/json"}
        payload = {
            "apiKey": TOSSPAY_API_KEY,
            "payToken": pay_token,
            "orderNo": final_order_id
        }
        response = await run_in_threadpool(requests.post, url, headers=headers, json=payload, timeout=10)
        res_json = response.json()
        if response.status_code != 200 or res_json.get("code") != 0:
            err_msg = res_json.get("msg", "토스페이 승인 실패")
            return await process_payment_fail(request, code="EXECUTE_ERROR", message=err_msg, orderId=final_order_id)
            
        await run_in_threadpool(ref.delete)
        selected_method = "TOSSPAY"
        pg_provider = "tosspay"
        resolved_transaction_id = pay_token

    # 2. 피팅 완료 결제 성공 후 DB 상태 동기화 처리 (스레드풀 비동기 위임)
    booking_order_ref = rtdb.reference(f"booking_orders/{final_order_id}")
    order_data = existing_bk_order or await run_in_threadpool(booking_order_ref.get)
    if not order_data:
        return HTMLResponse(content="<h1>피팅 가결제 정보를 찾을 수 없습니다.</h1>", status_code=404)
        
    booking_id = order_data.get("bookingId")
    if not customer_email:
        customer_email = order_data.get("customer", {}).get("email")
        
    status_text = "결제 완료"
    paid_items_ids = order_data.get("items", [])

    def _finalize_booking_payment_db():
        now_iso = datetime.now().isoformat()
        payment_payload = {
            "orderId": final_order_id,
            "transactionId": resolved_transaction_id,
            "amount": int(resolved_amount),
            "paidItems": paid_items_ids,
            "status": status_text,
            "method": selected_method,
            "pgProvider": pg_provider,
            "paidAt": now_iso
        }
        payment_ref = rtdb.reference(f"booking_payments/{booking_id}/{final_order_id}")
        payment_ref.set(payment_payload)

        booking_order_update = {
            "status": status_text,
            "transactionId": resolved_transaction_id,
            "method": selected_method,
            "pgProvider": pg_provider,
            "paidAt": now_iso
        }
        booking_order_ref.update(booking_order_update)

        db_fs = firestore.client()
        if not booking_id.startswith("DIRECT-"):
            safe_email = sanitize_email(customer_email)
            booking_ref = rtdb.reference(f"booking/{safe_email}/{booking_id}")
            booking_ref.update({"status": status_text})

        f_item_name = "안경 상품"
        if len(paid_items_ids) > 0:
            try:
                idata = _get_item_data_from_any_col(db_fs, paid_items_ids[0])
                if idata:
                    f_item_name = idata.get("name", "안경 상품")
            except Exception as exc:
                logger.warning(f"⚠️ 결제 상품명 조회 실패(기본값 사용): {exc}")
        return f_item_name

    first_item_name = await run_in_threadpool(_finalize_booking_payment_db)
    customer_name = order_data.get("customer", {}).get("name", "알 수 없음")
    customer_phone = order_data.get("customer", {}).get("phone", "알 수 없음")
    goods_summary = f"{first_item_name} 포함 총 {len(paid_items_ids)}개"
    
    status_msg = "결제 완료"
    if booking_id.startswith("DIRECT-"):
        tg_message = (
            f"📦 <b>[온라인 바로 구매 결제 완료 ({selected_method})]</b>\n\n"
            f"<b>주문번호:</b> {final_order_id}\n"
            f"<b>고객명:</b> {customer_name} ({customer_email})\n"
            f"<b>연락처:</b> {customer_phone}\n"
            f"<b>배송지 주소:</b> {order_data.get('address', '미기재')}\n"
            f"<b>금액:</b> ₩{int(resolved_amount):,}\n"
            f"<b>상품:</b> {goods_summary}\n"
            f"<b>배송유형:</b> 택배 배송 상품\n"
            f"<b>일시:</b> {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
        )
    else:
        tg_message = (
            f"🏦 <b>[피팅 완료 상품 {status_msg} ({selected_method})]</b>\n\n"
            f"<b>예약번호:</b> {booking_id}\n"
            f"<b>주문번호:</b> {final_order_id}\n"
        f"<b>고객명:</b> {customer_name} ({customer_email})\n"
        f"<b>연락처:</b> {customer_phone}\n"
        f"<b>금액:</b> ₩{int(resolved_amount):,}\n"
        f"<b>상품:</b> {goods_summary}\n"
        f"<b>결제수단:</b> {selected_method}\n"
        f"<b>일시:</b> {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
    )

    if REQUEST_CHAT_ID:
        background_tasks.add_task(send_telegram_message, REQUEST_CHAT_ID, tg_message)

    return RedirectResponse(url=f"/general/payment_success?orderId={final_order_id}", status_code=303)

@router.get("/wholesale_success")
async def wholesale_success_get(
    request: Request,
    background_tasks: BackgroundTasks,
    orderId: Optional[str] = Query(None),
    orderNo: Optional[str] = Query(None),
    pg_token: Optional[str] = Query(None),
    code: Optional[str] = Query(None),
    message: Optional[str] = Query(None),
    transactionId: Optional[str] = Query(None),
    method: Optional[str] = Query(None),
    amount: Optional[int] = Query(None)
):
    return await process_wholesale_success(request, background_tasks, orderId, orderNo, pg_token, code, message, transactionId, method, amount)

@router.post("/wholesale_success")
async def wholesale_success_post(
    request: Request,
    background_tasks: BackgroundTasks,
    orderId: Optional[str] = Form(None),
    orderNo: Optional[str] = Form(None),
    pg_token: Optional[str] = Form(None),
    code: Optional[str] = Form(None),
    message: Optional[str] = Form(None),
    transactionId: Optional[str] = Form(None),
    method: Optional[str] = Form(None),
    amount: Optional[int] = Form(None)
):
    return await process_wholesale_success(request, background_tasks, orderId, orderNo, pg_token, code, message, transactionId, method, amount)

@router.get("/booking_success")
async def booking_success_get(
    request: Request,
    background_tasks: BackgroundTasks,
    orderId: Optional[str] = Query(None),
    orderNo: Optional[str] = Query(None),
    pg_token: Optional[str] = Query(None),
    code: Optional[str] = Query(None),
    message: Optional[str] = Query(None),
    transactionId: Optional[str] = Query(None),
    method: Optional[str] = Query(None),
    amount: Optional[int] = Query(None)
):
    return await process_booking_success(request, background_tasks, orderId, orderNo, pg_token, code, message, transactionId, method, amount)

@router.post("/booking_success")
async def booking_success_post(
    request: Request,
    background_tasks: BackgroundTasks,
    orderId: Optional[str] = Form(None),
    orderNo: Optional[str] = Form(None),
    pg_token: Optional[str] = Form(None),
    code: Optional[str] = Form(None),
    message: Optional[str] = Form(None),
    transactionId: Optional[str] = Form(None),
    method: Optional[str] = Form(None),
    amount: Optional[int] = Form(None)
):
    return await process_booking_success(request, background_tasks, orderId, orderNo, pg_token, code, message, transactionId, method, amount)

async def process_payment_fail(request: Request, code: Optional[str] = None, message: Optional[str] = None, orderId: Optional[str] = None):
    # None인 경우 기본값 지정
    code = code or "UNKNOWN"
    message = message or "결제 중 오류가 발생했거나 취소되었습니다."
    orderId = orderId or "UNKNOWN"
    
    logger.error(f"🔥 결제 실패 콜백: {code} - {message} (주문ID: {orderId})")
    
    order_id_html = f"<div class='info-row'><span class='info-label'>주문 번호</span><span class='info-value'>{orderId}</span></div>" if orderId != "UNKNOWN" else ""
    
    html_content = f"""
    <!DOCTYPE html>
    <html lang="ko">
    <head>
        <meta charset="UTF-8">
        <meta name="viewport" content="width=device-width, initial-scale=1.0">
        <title>결제 실패 - 아무래도 안경</title>
        <link rel="icon" href="/static/img/icon.webp" type="image/webp">
        <link rel="stylesheet" as="style" crossorigin href="https://cdn.jsdelivr.net/gh/orioncactus/pretendard@v1.3.9/dist/web/static/pretendard.min.css" />
        <style>
            * {{
                box-sizing: border-box;
                margin: 0;
                padding: 0;
                font-family: 'Pretendard', sans-serif;
            }}

            body {{
                background: radial-gradient(circle at top, #162a45, #0a1424);
                color: #fff;
                min-height: 100vh;
                display: flex;
                align-items: center;
                justify-content: center;
                padding: 20px;
            }}

            .fail-card {{
                background: rgba(255, 255, 255, 0.04);
                backdrop-filter: blur(20px);
                -webkit-backdrop-filter: blur(20px);
                border: 1px solid rgba(255, 255, 255, 0.08);
                border-radius: 24px;
                padding: 50px 40px;
                max-width: 500px;
                width: 100%;
                text-align: center;
                box-shadow: 0 20px 50px rgba(0, 0, 0, 0.3);
            }}

            .icon-container {{
                width: 80px;
                height: 80px;
                background: rgba(239, 68, 68, 0.1);
                border: 2px solid rgba(239, 68, 68, 0.3);
                border-radius: 50%;
                display: flex;
                align-items: center;
                justify-content: center;
                margin: 0 auto 30px auto;
                animation: pulse 2s infinite;
            }}

            .fail-icon {{
                font-size: 2.5rem;
                color: #ef4444;
            }}

            @keyframes pulse {{
                0% {{ transform: scale(1); }}
                50% {{ transform: scale(1.05); }}
                100% {{ transform: scale(1); }}
            }}

            .title {{
                font-size: 1.8rem;
                font-weight: 800;
                color: #f3f4f6;
                margin-bottom: 15px;
                letter-spacing: -0.5px;
            }}

            .subtitle {{
                font-size: 1rem;
                color: #9ca3af;
                margin-bottom: 35px;
                line-height: 1.6;
            }}

            /* 상세 에러 정보 박스 */
            .error-info-box {{
                background: rgba(0, 0, 0, 0.2);
                border-radius: 12px;
                padding: 20px;
                margin-bottom: 40px;
                text-align: left;
                border: 1px solid rgba(255, 255, 255, 0.03);
            }}

            .info-row {{
                display: flex;
                margin-bottom: 8px;
                font-size: 0.9rem;
            }}
            .info-row:last-child {{
                margin-bottom: 0;
            }}

            .info-label {{
                width: 90px;
                color: #6b7280;
                font-weight: 700;
            }}

            .info-value {{
                flex: 1;
                color: #e5e7eb;
                word-break: break-all;
            }}

            /* 액션 버튼 */
            .btn-group {{
                display: flex;
                flex-direction: column;
                gap: 12px;
            }}

            .btn {{
                display: inline-block;
                width: 100%;
                padding: 16px;
                font-size: 1rem;
                font-weight: 700;
                border-radius: 12px;
                text-decoration: none;
                cursor: pointer;
                transition: all 0.25s ease;
                text-align: center;
            }}

            .btn-primary {{
                background: #2563eb;
                color: #fff;
                border: none;
                box-shadow: 0 4px 15px rgba(37, 99, 235, 0.3);
            }}
            .btn-primary:hover {{
                background: #1d4ed8;
                transform: translateY(-2px);
            }}

            .btn-secondary {{
                background: transparent;
                color: #d1d5db;
                border: 1px solid rgba(255, 255, 255, 0.15);
            }}
            .btn-secondary:hover {{
                background: rgba(255, 255, 255, 0.05);
                color: #fff;
            }}

            @media (max-width: 480px) {{
                .fail-card {{
                    padding: 40px 20px;
                }}
                .title {{
                    font-size: 1.5rem;
                }}
            }}
        </style>
    </head>
    <body>
        <div class="fail-card">
            <div class="icon-container">
                <span class="fail-icon">✕</span>
            </div>
            <h1 class="title">결제를 완료하지 못했습니다</h1>
            <p class="subtitle">결제 진행 중 오류가 발생했거나<br>사용자에 의해 결제 요청이 취소되었습니다.</p>

            <!-- 상세 정보 박스 -->
            <div class="error-info-box">
                {order_id_html}
                <div class="info-row">
                    <span class="info-label">실패 사유</span>
                    <span class="info-value">{message} ({code})</span>
                </div>
            </div>

            <!-- 버튼 그룹 -->
            <div class="btn-group">
                <button class="btn btn-primary" onclick="window.history.back();">결제 페이지로 다시 넘어가기</button>
                <a href="/" class="btn btn-secondary">메인페이지로 넘어가기</a>
            </div>
        </div>
    </body>
    </html>
    """
    return HTMLResponse(content=html_content, status_code=200)

@router.get("/danal_fail")
async def danal_fail_get(
    request: Request,
    code: Optional[str] = Query(None),
    message: Optional[str] = Query(None),
    orderId: Optional[str] = Query(None)
):
    return await process_payment_fail(request, code, message, orderId)

@router.post("/danal_fail")
async def danal_fail_post(
    request: Request,
    code: Optional[str] = Form(None),
    message: Optional[str] = Form(None),
    orderId: Optional[str] = Form(None)
):
    return await process_payment_fail(request, code, message, orderId)

@router.get("/fail")
async def payment_fail_get(
    request: Request,
    code: Optional[str] = Query(None),
    message: Optional[str] = Query(None),
    orderId: Optional[str] = Query(None),
    orderNo: Optional[str] = Query(None)
):
    # PG사마다 orderId 혹은 orderNo 등으로 파라미터가 다르게 올 수 있으므로 모두 지원
    final_order_id = orderId or orderNo
    return await process_payment_fail(request, code, message, final_order_id)

@router.post("/fail")
async def payment_fail_post(
    request: Request,
    code: Optional[str] = Form(None),
    message: Optional[str] = Form(None),
    orderId: Optional[str] = Form(None),
    orderNo: Optional[str] = Form(None)
):
    final_order_id = orderId or orderNo
    return await process_payment_fail(request, code, message, final_order_id)

# -------------------------------------------------------------
# 🏁 카카오페이 API 엔드포인트
# -------------------------------------------------------------
@router.post("/kakaopay_ready")
async def kakaopay_ready(request: Request):
    """
    카카오페이 결제 준비 (Token 발급 및 결제창 URL 획득)
    """
    email = request.session.get("user_id")
    if not email:
        return JSONResponse(status_code=403, content={"status": "error", "message": "로그인이 필요합니다."})

    try:
        body = await request.json()
        order_id = body.get("orderId")
        order_name = body.get("orderName")
        
        if not order_id or not order_name:
            return JSONResponse(status_code=400, content={"status": "error", "message": "필수 결제 요청 정보가 누락되었습니다."})

        # 결제 금액은 가주문에 저장된 서버 계산값만 사용합니다. (클라이언트 전송 금액 무시)
        amount, amount_error = await run_in_threadpool(_resolve_order_amount, email, order_id)
        if amount is None:
            return JSONResponse(status_code=400, content={"status": "error", "message": amount_error})

        # 주문 성격 구분 (BKORD 시작 = 피팅 주문)
        order_type = "booking" if order_id.startswith("BKORD") else "wholesale"

        url = "https://open-api.kakaopay.com/online/v1/payment/ready"
        headers = {
            "Authorization": f"SECRET_KEY {KAKAOPAY_SECRET_KEY}",
            "Content-Type": "application/json"
        }

        base_url = get_base_url(request)
        if order_type == "booking":
            approval_url = f"{base_url}/api/payment/booking_success?orderNo={order_id}"
        else:
            approval_url = f"{base_url}/api/payment/wholesale_success?orderNo={order_id}"

        cancel_url = f"{base_url}/api/payment/fail?orderNo={order_id}&status=cancel"
        fail_url = f"{base_url}/api/payment/fail?orderNo={order_id}&status=fail"

        payload = {
            "cid": KAKAOPAY_CID,
            "partner_order_id": order_id,
            "partner_user_id": order_id,
            "item_name": order_name,
            "quantity": 1,
            "total_amount": int(amount),
            "tax_free_amount": 0,
            "approval_url": approval_url,
            "cancel_url": cancel_url,
            "fail_url": fail_url
        }

        response = await run_in_threadpool(requests.post, url, headers=headers, json=payload, timeout=10)
        res_json = response.json()

        if response.status_code == 200:
            tid = res_json.get("tid")
            redirect_url = res_json.get("next_redirect_pc_url") # PC 기준
            
            # 가주문 임시 세션 및 tid 보존 (스레드풀 비동기 위임)
            ref = rtdb.reference(f"payment_temp/{order_id}")
            await run_in_threadpool(ref.set, {
                "tid": tid,
                "amount": int(amount),
                "email": email,
                "type": order_type,
                "createdAt": datetime.now().isoformat()
            })

            return {"status": "success", "redirectUrl": redirect_url}
        else:
            logger.error(f"🔥 카카오페이 준비 API 실패: {response.text}")
            return JSONResponse(status_code=400, content={"status": "error", "message": res_json.get("msg", "카카오페이 준비 실패")})

    except Exception as e:
        logger.error(f"🔥 카카오페이 준비 예외 발생: {e}")
        return JSONResponse(status_code=500, content={"status": "error", "message": "요청을 처리하는 중 오류가 발생했습니다. 잠시 후 다시 시도해 주세요."})

@router.get("/kakaopay_fail")
async def kakaopay_fail(request: Request, orderNo: str, status: str):
    """
    카카오페이 결제 취소 / 실패 콜백
    """
    msg = "결제가 사용자에 의해 취소되었습니다." if status == "cancel" else "결제 승인 전 단계에서 처리에 실패했습니다."
    return await process_payment_fail(request, code=status, message=msg, orderId=orderNo)

# -------------------------------------------------------------
# 🏁 토스페이 API 엔드포인트 (Toss Pay V2 간편결제)
# -------------------------------------------------------------
@router.post("/tosspay_ready")
async def tosspay_ready(request: Request):
    """
    토스페이 결제 준비
    """
    email = request.session.get("user_id")
    if not email:
        return JSONResponse(status_code=403, content={"status": "error", "message": "로그인이 필요합니다."})

    try:
        body = await request.json()
        order_id = body.get("orderId")
        order_name = body.get("orderName")

        if not order_id or not order_name:
            return JSONResponse(status_code=400, content={"status": "error", "message": "필수 결제 요청 정보가 누락되었습니다."})

        # 결제 금액은 가주문에 저장된 서버 계산값만 사용합니다. (클라이언트 전송 금액 무시)
        amount, amount_error = await run_in_threadpool(_resolve_order_amount, email, order_id)
        if amount is None:
            return JSONResponse(status_code=400, content={"status": "error", "message": amount_error})

        order_type = "booking" if order_id.startswith("BKORD") else "wholesale"

        url = "https://pay.toss.im/api/v2/payments"
        headers = {"Content-Type": "application/json"}

        base_url = get_base_url(request)
        if order_type == "booking":
            ret_url = f"{base_url}/api/payment/booking_success?orderNo={order_id}"
        else:
            ret_url = f"{base_url}/api/payment/wholesale_success?orderNo={order_id}"

        ret_cancel_url = f"{base_url}/api/payment/fail?orderNo={order_id}&status=cancel"

        payload = {
            "orderNo": order_id,
            "amount": int(amount),
            "amountTaxFree": 0,
            "productDesc": order_name,
            "apiKey": TOSSPAY_API_KEY,
            "retUrl": ret_url,
            "retCancelUrl": ret_cancel_url,
            "autoExecute": False
        }

        response = await run_in_threadpool(requests.post, url, headers=headers, json=payload, timeout=10)
        res_json = response.json()

        if response.status_code == 200 and res_json.get("code") == 0:
            pay_token = res_json.get("payToken")
            redirect_url = res_json.get("checkoutPage")

            # 가주문 임시 세션 및 payToken 보존 (스레드풀 비동기 위임)
            ref = rtdb.reference(f"payment_temp/{order_id}")
            await run_in_threadpool(ref.set, {
                "payToken": pay_token,
                "amount": int(amount),
                "email": email,
                "type": order_type,
                "createdAt": datetime.now().isoformat()
            })

            return {"status": "success", "redirectUrl": redirect_url}
        else:
            logger.error(f"🔥 토스페이 준비 API 실패: {response.text}")
            return JSONResponse(status_code=400, content={"status": "error", "message": res_json.get("msg", "토스페이 준비 실패")})

    except Exception as e:
        logger.error(f"🔥 토스페이 준비 예외 발생: {e}")
        return JSONResponse(status_code=500, content={"status": "error", "message": "요청을 처리하는 중 오류가 발생했습니다. 잠시 후 다시 시도해 주세요."})

@router.get("/tosspay_fail")
async def tosspay_fail(request: Request, orderNo: str, status: str):
    """
    토스페이 결제 취소 / 실패 콜백
    """
    msg = "결제가 사용자에 의해 취소되었습니다." if status == "cancel" else "결제 승인 전 단계에서 처리에 실패했습니다."
    return await process_payment_fail(request, code=status, message=msg, orderId=orderNo)

# -------------------------------------------------------------
# 🏁 결제 성공 영수증 조회를 위한 신규 API 2종
# -------------------------------------------------------------
@router.get("/order/{order_id}")
def get_wholesale_order_detail(request: Request, order_id: str):
    email = request.session.get("user_id")
    if not email:
        raise HTTPException(status_code=403, detail="Unauthorized")
        
    try:
        safe_email = sanitize_email(email)
        ref = rtdb.reference(f'ws_orders/{safe_email}/{order_id}')
        order_data = ref.get()
        
        if not order_data:
            raise HTTPException(status_code=404, detail="Order not found")
            
        return {
            "status": "success",
            "orderId": order_id,
            "customerName": order_data.get("customer", {}).get("name", "가맹점주"),
            "amount": order_data.get("amount", 0),
            "items": order_data.get("cart", []),
            "method": order_data.get("method", "")
        }
    except Exception as e:
        logger.error(f"🔥 도매 주문 단건 조회 에러: {e}")
        raise HTTPException(status_code=500, detail="요청을 처리하는 중 오류가 발생했습니다. 잠시 후 다시 시도해 주세요.")

@router.get("/booking_order/{order_id}")
def get_booking_order_detail(request: Request, order_id: str):
    email = request.session.get("user_id")
    if not email:
        raise HTTPException(status_code=403, detail="Unauthorized")
        
    try:
        # 1. 가주문 정보 조회
        order_ref = rtdb.reference(f'booking_orders/{order_id}')
        order_data = order_ref.get()
        if not order_data:
            return JSONResponse(status_code=404, content={"status": "error", "message": "주문 내역을 찾을 수 없습니다."})

        # 2. 소유자 검증: 주문에 기록된 이메일과 로그인 세션이 일치해야 조회를 허용합니다.
        owner_email = (order_data.get("customer") or {}).get("email")
        if owner_email != email:
            return JSONResponse(status_code=403, content={"status": "error", "message": "조회 권한이 없습니다."})

        # 3. 아이템 ID 리스트를 기반으로 실제 상품 정보(이름, 단가) 배치 조회 ('item_ato' 및 'item' 통합)
        db_fs = firestore.client()
        items_arr = order_data.get("items", [])
        items_map = _get_items_map_from_any_col(db_fs, items_arr)
        
        items_list = []
        for item_id in items_arr:
            idata = items_map.get(item_id)
            if idata:
                items_list.append({
                    "id": item_id,
                    "name": idata.get("name", "안경 상품"),
                    "price": idata.get("price", 0),
                    "quantity": 1
                })
            else:
                items_list.append({
                    "id": item_id,
                    "name": f"안경 상품 ({item_id})",
                    "price": 0,
                    "quantity": 1
                })
                
        return {
            "status": "success",
            "orderId": order_id,
            "customerName": order_data.get("customer", {}).get("name", "고객"),
            "amount": order_data.get("amount", 0),
            "items": items_list,
            "method": order_data.get("method", "")
        }
    except Exception as e:
        logger.error(f"🔥 피팅 주문 단건 조회 에러: {e}")
        raise HTTPException(status_code=500, detail="요청을 처리하는 중 오류가 발생했습니다. 잠시 후 다시 시도해 주세요.")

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

@router.post("/review")
async def create_review(request: Request):
    """
    피팅 서비스 완료(이용 완료/결제 완료) 예약 건에 대해 리뷰를 작성하고 Firestore에 저장합니다.
    """
    email = request.session.get("user_id")
    if not email:
        raise HTTPException(status_code=403, detail="로그인이 필요합니다.")
        
    try:
        body = await request.json()
        booking_id = body.get("bookingId")
        content = body.get("content")
        rating = body.get("rating")
        
        if not booking_id or not content or rating is None:
            raise HTTPException(status_code=400, detail="필수 입력 항목이 누락되었습니다.")
            
        try:
            rating = int(rating)
            if rating < 1 or rating > 5:
                raise ValueError()
        except ValueError:
            raise HTTPException(status_code=400, detail="별점은 1에서 5 사이의 숫자여야 합니다.")
            
        if len(content.strip()) < 5:
            raise HTTPException(status_code=400, detail="후기는 최소 5자 이상 작성해 주세요.")
            
        safe_email = sanitize_email(email)
        
        def _save_review_db():
            booking_ref = rtdb.reference(f'booking/{safe_email}/{booking_id}')
            booking_data = booking_ref.get()
            if not booking_data:
                return (404, "예약 내역을 찾을 수 없습니다.")
            status = booking_data.get("status")
            if status not in ["이용 완료", "결제 완료"]:
                return (400, "이용 완료 또는 결제 완료된 예약만 후기를 작성할 수 있습니다.")
            reserved_date = booking_data.get("reservedDate")
            reserved_time = booking_data.get("reservedTime")
            customer_name = booking_data.get("customerName", "고객")
            if not reserved_date or not reserved_time:
                return (400, "예약 날짜 또는 시간 정보가 누락되었습니다.")
            review_doc_id = f"{reserved_date}_{reserved_time}"
            db_fs = firestore.client()
            review_ref = db_fs.collection("fitting_reviews").document(review_doc_id)
            if review_ref.get().exists:
                return (400, "이미 해당 예약에 대한 후기가 등록되어 있습니다.")
            review_data = {
                "bookingId": booking_id,
                "customerName": customer_name,
                "customerEmail": email,
                "reservedDate": reserved_date,
                "reservedTime": reserved_time,
                "content": content.strip(),
                "rating": rating,
                "created_at": datetime.now().isoformat()
            }
            review_ref.set(review_data)
            return (200, "OK")

        err_code, err_msg = await run_in_threadpool(_save_review_db)
        if err_code != 200:
            raise HTTPException(status_code=err_code, detail=err_msg)
        
        return {"status": "success", "message": "후기가 성공적으로 등록되었습니다."}
        
    except HTTPException as he:
        raise he
    except Exception as e:
        logger.error(f"🔥 리뷰 등록 중 에러: {e}")
        raise HTTPException(status_code=500, detail="요청을 처리하는 중 오류가 발생했습니다. 잠시 후 다시 시도해 주세요.")

@router.get("/booking/{booking_id}/review_status")
def get_booking_review_status(request: Request, booking_id: str):
    """
    특정 예약건에 이미 작성한 후기가 있는지 조회합니다.
    """
    email = request.session.get("user_id")
    if not email:
        raise HTTPException(status_code=403, detail="로그인이 필요합니다.")
        
    try:
        safe_email = sanitize_email(email)
        booking_ref = rtdb.reference(f'booking/{safe_email}/{booking_id}')
        booking_data = booking_ref.get()
        if not booking_data:
            return {"status": "success", "has_review": False}
            
        reserved_date = booking_data.get("reservedDate")
        reserved_time = booking_data.get("reservedTime")
        if not reserved_date or not reserved_time:
            return {"status": "success", "has_review": False}
            
        review_doc_id = f"{reserved_date}_{reserved_time}"
        
        db_fs = firestore.client()
        review_doc = db_fs.collection("fitting_reviews").document(review_doc_id).get()
        
        return {"status": "success", "has_review": review_doc.exists}
    except Exception as e:
        logger.error(f"🔥 리뷰 작성 여부 조회 중 에러: {e}")
        return {"status": "error", "message": "요청을 처리하는 중 오류가 발생했습니다. 잠시 후 다시 시도해 주세요.", "has_review": False}

@router.get("/fitting_reviews")
def get_fitting_reviews(limit: int = 30):
    """
    모든 고객들이 피팅 후기를 볼 수 있도록 전체 리뷰를 조회합니다. (최신순, limit 개수 제한)
    개인정보 보호를 위해 작성자명은 마스킹 처리하여 반환합니다.
    """
    try:
        db_fs = firestore.client()
        
        if db_fs is None:
            return {"status": "error", "message": "Firebase 연결 불가", "reviews": []}
            
        # created_at 기준 내림차순(최신순) 정렬 및 limit 개수 제한 적용
        reviews_query = db_fs.collection("fitting_reviews")\
            .order_by("created_at", direction=firestore.Query.DESCENDING)\
            .limit(limit)\
            .stream()
        
        reviews_list = []
        for doc in reviews_query:
            data = doc.to_dict()
            raw_name = data.get("customerName", "고객")
            masked_name = mask_name(raw_name)
            
            reviews_list.append({
                "customerName": masked_name,
                "reservedDate": data.get("reservedDate"),
                "reservedTime": data.get("reservedTime"),
                "content": data.get("content"),
                "rating": data.get("rating"),
                "created_at": data.get("created_at")
            })
            
        return {"status": "success", "reviews": reviews_list}
    except Exception as e:
        logger.error(f"🔥 전체 리뷰 조회 중 에러: {e}")
        return {"status": "error", "message": "요청을 처리하는 중 오류가 발생했습니다. 잠시 후 다시 시도해 주세요.", "reviews": []}

async def _handle_booking_order_claim(request: Request, background_tasks: BackgroundTasks, action_label: str, icon: str):
    """B2C 일반 예약 결제 주문 취소/교환 요청 공통 처리 헬퍼"""
    email = request.session.get("user_id")
    if not email:
        return JSONResponse(status_code=403, content={"status": "error", "message": "로그인이 필요합니다."})

    try:
        body = await request.json()
        booking_id = body.get("bookingId")
        if not booking_id:
            return JSONResponse(status_code=400, content={"status": "error", "message": "예약번호가 필요합니다."})

        payments_ref = rtdb.reference(f"booking_payments/{booking_id}")
        payments_data = await run_in_threadpool(payments_ref.get)
        if not payments_data:
            return JSONResponse(status_code=404, content={"status": "error", "message": "결제 정보를 찾을 수 없습니다."})

        order_ids = list(payments_data.keys())
        if not order_ids:
            return JSONResponse(status_code=404, content={"status": "error", "message": "주문번호를 조회할 수 없습니다."})
        
        order_id = next(
            (oid for oid in order_ids if isinstance(payments_data.get(oid), dict) and payments_data[oid].get("status") == "결제 완료"),
            order_ids[0]
        )

        order_ref = rtdb.reference(f"booking_orders/{order_id}")
        order_data = await run_in_threadpool(order_ref.get)
        if not order_data:
            return JSONResponse(status_code=404, content={"status": "error", "message": "주문 정보를 찾을 수 없습니다."})

        customer_email = order_data.get("customer", {}).get("email")
        if customer_email != email:
            return JSONResponse(status_code=403, content={"status": "error", "message": "요청 권한이 없습니다."})

        if order_data.get("status") != "결제 완료":
            return JSONResponse(status_code=400, content={"status": "error", "message": f"결제 완료 상태의 주문만 {action_label} 요청이 가능합니다."})

        status_text = f"{action_label} 요청 완료"
        def _sync_claim_status():
            order_ref.update({"status": status_text})
            payments_ref.child(order_id).update({"status": status_text})
            safe_email = sanitize_email(email)
            booking_ref = rtdb.reference(f"booking/{safe_email}/{booking_id}")
            if booking_ref.get():
                booking_ref.update({"status": status_text})
        await run_in_threadpool(_sync_claim_status)

        customer = order_data.get("customer", {})
        amount = order_data.get("amount", 0)
        message = (
            f"<b>{icon} B2C 일반 주문 {action_label} 요청 알림</b>\n\n"
            f"<b>주문번호:</b> {order_id}\n"
            f"<b>예약 ID:</b> {booking_id}\n"
            f"<b>금액:</b> ₩{amount:,}\n\n"
            f"<b>[{action_label} 요청 고객 정보]</b>\n"
            f"<b>성함:</b> {customer.get('name', '알 수 없음')}\n"
            f"<b>연락처:</b> {customer.get('phone', '알 수 없음')}\n"
            f"<b>이메일:</b> {customer_email}\n"
        )
        background_tasks.add_task(send_telegram_message, CANCEL_CHAT_ID, message)
        return {"status": "success", "message": f"{action_label} 요청이 완료되었습니다. 관리자 확인 후 처리가 진행됩니다."}
    except Exception as e:
        logger.error(f"🔥 일반 주문 {action_label} 요청 처리 에러: {e}")
        return JSONResponse(status_code=500, content={"status": "error", "message": "요청을 처리하는 중 오류가 발생했습니다. 잠시 후 다시 시도해 주세요."})

@router.post("/booking_order/cancel_request")
async def request_booking_order_cancel(request: Request, background_tasks: BackgroundTasks):
    return await _handle_booking_order_claim(request, background_tasks, "취소", "🚨")

@router.post("/booking_order/exchange_request")
async def request_booking_order_exchange(request: Request, background_tasks: BackgroundTasks):
    return await _handle_booking_order_claim(request, background_tasks, "교환", "🔄")
