"""일반 고객 피팅 예약·주문 라우터."""
import json
import logging
import os
import random
import re
from datetime import datetime, timedelta, timezone
from typing import Optional

import requests
from fastapi import APIRouter, BackgroundTasks, Form, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from starlette.concurrency import run_in_threadpool
from firebase_admin import db as rtdb
from firebase_admin import firestore

from api.payment_common import (
    CANCEL_CHAT_ID,
    DANAL_API_URL,
    DANAL_CLIENT_KEY,
    DANAL_MERCHANT_ID,
    DANAL_SECRET_KEY,
    KAKAOPAY_CID,
    KAKAOPAY_SECRET_KEY,
    REQUEST_CHAT_ID,
    TELEGRAM_TOKEN,
    TOSSPAY_API_KEY,
    _compute_wholesale_order,
    _get_item_data_from_any_col,
    _get_items_map_from_any_col,
    _resolve_order_amount,
    confirm_danal_payment,
    get_base_url,
    kakaopay_approve,
    mask_name,
    sanitize_email,
    send_telegram_message,
    tosspay_execute,
)
from api.payment_fail import process_payment_fail

logger = logging.getLogger(__name__)
router = APIRouter()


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

        approved, res_json = await run_in_threadpool(kakaopay_approve, pg_token, tid, final_order_id)
        if not approved:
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

        approved, res_json = await run_in_threadpool(tosspay_execute, pay_token, final_order_id)
        if not approved:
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
