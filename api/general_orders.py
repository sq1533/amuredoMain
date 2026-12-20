"""일반 고객 온라인 주문 라우터.

주문 레코드(`booking_orders/{orderId}`)는 도매 주문(`ws_orders`)과 동일한 형태를 사용합니다.
- cart: [{id, name, unit_price, quantity, total_price}] (주문 시점 스냅샷)
- shipping: {postcode, address, detailAddress}
- customer / amount / status / createdAt / paidAt / method / pgProvider / courier / trackingNumber

RTDB 노드명(`booking_orders`, `booking_payments`)은 관리자 도구 호환을 위해 유지합니다.
"""
import logging
import random
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Form, HTTPException, Query, Request
from fastapi.responses import JSONResponse, RedirectResponse
from starlette.concurrency import run_in_threadpool
from firebase_admin import db as rtdb
from firebase_admin import firestore

from api.payment_common import (
    CANCEL_CHAT_ID,
    DANAL_MERCHANT_ID,
    REQUEST_CHAT_ID,
    _get_item_data_from_any_col,
    _get_items_map_from_any_col,
    confirm_danal_payment,
    kakaopay_approve,
    send_telegram_message,
    tosspay_execute,
)
from api.payment_fail import process_payment_fail

logger = logging.getLogger(__name__)
router = APIRouter()

PENDING_STATUS = "결제대기"
PAID_STATUS = "결제 완료"

# 취소/교환 요청이 가능한 주문 상태 (관리자 상태 전이값과 일치)
GENERAL_CLAIMABLE_STATUSES = (PAID_STATUS, "배송준비", "배송중", "배송완료")


def _legacy_items_to_cart(items_map: dict, item_ids: list) -> list:
    """레거시(items: 상품 ID 배열) 주문을 cart 스냅샷 형태로 변환합니다."""
    cart = []
    for item_id in item_ids:
        idata = items_map.get(item_id) or {}
        try:
            unit_price = int(idata.get("price", 0))
        except (TypeError, ValueError):
            unit_price = 0
        cart.append({
            "id": item_id,
            "name": idata.get("name", f"안경 상품 ({item_id})"),
            "unit_price": unit_price,
            "quantity": 1,
            "total_price": unit_price,
        })
    return cart


def _resolve_order_cart(data: dict, items_map: dict) -> list:
    cart = data.get("cart")
    if isinstance(cart, list) and cart:
        return cart
    return _legacy_items_to_cart(items_map, data.get("items", []) or [])


def _resolve_order_shipping(data: dict) -> dict:
    shipping = data.get("shipping")
    if isinstance(shipping, dict):
        return {
            "postcode": shipping.get("postcode", ""),
            "address": shipping.get("address", ""),
            "detailAddress": shipping.get("detailAddress", ""),
        }
    # 레거시(order 최상위 필드) 주문 대응
    return {
        "postcode": data.get("zipCode", ""),
        "address": data.get("address", ""),
        "detailAddress": data.get("detailAddress", ""),
    }


def _load_general_orders(email: str) -> list:
    """로그인한 고객의 온라인 주문(booking_orders) 목록을 최신순으로 반환합니다."""
    all_orders = rtdb.reference("booking_orders").get() or {}
    own_orders = []
    for order_id, data in all_orders.items():
        if not isinstance(data, dict):
            continue
        if (data.get("customer") or {}).get("email") != email:
            continue
        if data.get("status") == PENDING_STATUS:
            continue
        own_orders.append((order_id, data))

    # 레거시(items: ID 배열) 주문만 상품명 보강을 위해 Firestore를 조회합니다.
    legacy_item_ids = []
    for _, data in own_orders:
        if not (isinstance(data.get("cart"), list) and data.get("cart")):
            legacy_item_ids.extend([i for i in data.get("items", []) if isinstance(i, str)])
    items_map = _get_items_map_from_any_col(firestore.client(), legacy_item_ids) if legacy_item_ids else {}

    result = []
    for order_id, data in own_orders:
        customer = data.get("customer") or {}
        result.append({
            "orderId": order_id,
            "status": data.get("status", ""),
            "amount": data.get("amount", 0),
            "createdAt": data.get("createdAt", ""),
            "paidAt": data.get("paidAt", ""),
            "method": data.get("method", ""),
            "courier": data.get("courier", ""),
            "trackingNumber": data.get("trackingNumber", ""),
            "customer": {
                "name": customer.get("name", ""),
                "phone": customer.get("phone", ""),
            },
            "shipping": _resolve_order_shipping(data),
            "cart": _resolve_order_cart(data, items_map),
        })
    result.sort(key=lambda x: x.get("createdAt", ""), reverse=True)
    return result


@router.post("/pending_general_order")
async def create_pending_general_order(request: Request):
    """
    온라인 주문서 제출 시 호출됩니다. 클라이언트 금액을 신뢰하지 않고
    Firestore 일반 소비자 가격으로 총액을 재계산해 가주문을 생성합니다.
    """
    email = request.session.get("user_id")
    if not email:
        return JSONResponse(status_code=403, content={"status": "error", "message": "로그인이 필요합니다."})

    try:
        body = await request.json()
    except Exception:
        return JSONResponse(status_code=400, content={"status": "error", "message": "요청 형식이 올바르지 않습니다."})

    selected_item_ids = [i for i in body.get("items", []) if isinstance(i, str) and i]
    address = (body.get("address") or "").strip()
    phone = (body.get("phone") or "").strip()
    postcode = (body.get("postcode") or "").strip()
    detail_address = (body.get("detailAddress") or "").strip()

    if not selected_item_ids or not address:
        return JSONResponse(status_code=400, content={"status": "error", "message": "주문 상품과 배송지 정보를 확인해 주세요."})

    def _prepare_pending_order():
        db_fs = firestore.client()
        user_doc = db_fs.collection("general_users").document(email).get()
        customer_name, customer_phone = "고객", ""
        if user_doc.exists:
            ud = user_doc.to_dict()
            customer_name = ud.get("name", "고객")
            customer_phone = ud.get("phoneNumber", "")

        items_map = _get_items_map_from_any_col(db_fs, selected_item_ids)
        cart_items = []
        total_amount = 0
        for item_id in selected_item_ids:
            idata = items_map.get(item_id)
            if not idata:
                return ("INVALID_ITEM", None, 0)
            try:
                unit_price = int(idata.get("price", 0))
            except (TypeError, ValueError):
                return ("INVALID_ITEM", None, 0)
            if unit_price <= 0:
                return ("INVALID_AMOUNT", None, 0)
            cart_items.append({
                "id": item_id,
                "name": idata.get("name", item_id),
                "unit_price": unit_price,
                "quantity": 1,
                "total_price": unit_price,
            })
            total_amount += unit_price

        if total_amount <= 0:
            return ("INVALID_AMOUNT", None, 0)

        now = datetime.now()
        order_id = f"GORD{now.strftime('%y%m%d%H%M%S')}{random.randint(100, 999)}"
        # 결제 원장(booking_payments) 경로 호환을 위한 레거시 키
        booking_id = f"DIRECT-{now.strftime('%Y%m%d%H%M%S')}"

        rtdb.reference(f"booking_orders/{order_id}").set({
            "orderId": order_id,
            "bookingId": booking_id,
            "orderName": f"아무래도 안경 온라인 주문 ({len(cart_items)}건)",
            "amount": total_amount,
            "cart": cart_items,
            "customer": {
                "name": customer_name,
                "phone": phone or customer_phone,
                "email": email,
            },
            "shipping": {
                "postcode": postcode,
                "address": address,
                "detailAddress": detail_address,
            },
            "status": PENDING_STATUS,
            "createdAt": now.isoformat(),
        })
        return ("OK", order_id, total_amount)

    try:
        prep_status, order_id, total_amount = await run_in_threadpool(_prepare_pending_order)
    except Exception as e:
        logger.error(f"🔥 일반 가주문 생성 에러: {e}")
        return JSONResponse(status_code=500, content={"status": "error", "message": "주문 생성 중 오류가 발생했습니다."})

    if prep_status == "INVALID_ITEM":
        return JSONResponse(status_code=400, content={"status": "error", "message": "주문 상품 정보를 확인할 수 없습니다."})
    if prep_status == "INVALID_AMOUNT":
        return JSONResponse(status_code=400, content={"status": "error", "message": "결제 금액이 올바르지 않습니다."})

    return {"status": "success", "orderId": order_id, "amount": total_amount}


@router.get("/general_orders")
def get_general_orders(request: Request):
    """로그인한 고객의 온라인 주문 내역 목록."""
    email = request.session.get("user_id")
    if not email:
        return JSONResponse(status_code=403, content={"status": "error", "message": "로그인이 필요합니다."})

    try:
        return {"status": "success", "orders": _load_general_orders(email)}
    except Exception as e:
        logger.error(f"🔥 일반 주문 목록 조회 에러: {e}")
        return JSONResponse(status_code=500, content={"status": "error", "message": "주문 내역을 불러오지 못했습니다."})


@router.get("/general_order/{order_id}")
def get_general_order_detail(request: Request, order_id: str):
    """온라인 주문 단건 조회. 주문 소유자만 열람할 수 있습니다."""
    email = request.session.get("user_id")
    if not email:
        raise HTTPException(status_code=403, detail="Unauthorized")

    try:
        order_data = rtdb.reference(f"booking_orders/{order_id}").get()
        if not order_data:
            return JSONResponse(status_code=404, content={"status": "error", "message": "주문 내역을 찾을 수 없습니다."})

        owner_email = (order_data.get("customer") or {}).get("email")
        if owner_email != email:
            return JSONResponse(status_code=403, content={"status": "error", "message": "조회 권한이 없습니다."})

        items_map = {}
        if not (isinstance(order_data.get("cart"), list) and order_data.get("cart")):
            legacy_ids = [i for i in order_data.get("items", []) if isinstance(i, str)]
            if legacy_ids:
                items_map = _get_items_map_from_any_col(firestore.client(), legacy_ids)
        return {
            "status": "success",
            "orderId": order_id,
            "customerName": (order_data.get("customer") or {}).get("name", "고객"),
            "amount": order_data.get("amount", 0),
            "cart": _resolve_order_cart(order_data, items_map),
            "shipping": _resolve_order_shipping(order_data),
            "method": order_data.get("method", ""),
            "courier": order_data.get("courier", ""),
            "trackingNumber": order_data.get("trackingNumber", ""),
            "statusText": order_data.get("status", ""),
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"🔥 일반 주문 단건 조회 에러: {e}")
        raise HTTPException(status_code=500, detail="주문 정보를 불러오지 못했습니다.")


async def process_general_order_success(
    request: Request,
    background_tasks: BackgroundTasks,
    orderId: Optional[str] = None,
    orderNo: Optional[str] = None,
    pg_token: Optional[str] = None,
    code: Optional[str] = None,
    message: Optional[str] = None,
    transactionId: Optional[str] = None,
    method: Optional[str] = None,
    amount: Optional[int] = None,
):
    final_order_id = orderId or orderNo
    if not final_order_id:
        return JSONResponse(status_code=400, content={"status": "error", "message": "잘못된 결제 성공 요청입니다."})

    email = request.session.get("user_id")
    if not email:
        return RedirectResponse(url="/login")

    order_ref = rtdb.reference(f"booking_orders/{final_order_id}")
    existing_order = await run_in_threadpool(order_ref.get)
    if not existing_order:
        return JSONResponse(status_code=404, content={"status": "error", "message": "가주문 정보를 찾을 수 없습니다."})

    owner_email = (existing_order.get("customer") or {}).get("email")
    if owner_email != email:
        return JSONResponse(status_code=403, content={"status": "error", "message": "결제 권한이 없습니다."})

    # 중복 승인 콜백 방어
    if existing_order.get("status") == PAID_STATUS:
        return RedirectResponse(url=f"/general/payment_success?orderId={final_order_id}", status_code=303)

    selected_method = ""
    pg_provider = ""
    resolved_transaction_id = ""
    resolved_amount = 0

    temp_ref = rtdb.reference(f"payment_temp/{final_order_id}")

    if pg_token:
        temp_data = await run_in_threadpool(temp_ref.get)
        if not temp_data:
            return _error_response("가결제 세션 정보를 찾을 수 없습니다.")
        tid = temp_data.get("tid")
        resolved_amount = temp_data.get("amount")

        approved, res_json = await run_in_threadpool(kakaopay_approve, pg_token, tid, final_order_id)
        if not approved:
            err_msg = res_json.get("msg", "카카오페이 승인 실패")
            return await process_payment_fail(request, code="APPROVE_ERROR", message=err_msg, orderId=final_order_id)

        await run_in_threadpool(temp_ref.delete)
        selected_method = "KAKAOPAY"
        pg_provider = "kakaopay"
        resolved_transaction_id = tid

    elif code and transactionId:
        if code != "SUCCESS":
            return await process_payment_fail(request, code=code, message=message, orderId=final_order_id)

        resolved_amount = existing_order.get("amount", 0)
        if amount is not None and int(amount) != int(resolved_amount):
            return JSONResponse(status_code=400, content={"status": "error", "message": "결제 승인 금액이 위조되었습니다."})

        confirm_res = await run_in_threadpool(
            confirm_danal_payment,
            method=method or "DANAL",
            transaction_id=transactionId,
            merchant_id=DANAL_MERCHANT_ID,
            amount=int(resolved_amount),
            order_id=final_order_id,
        )
        if confirm_res.get("code") != "SUCCESS":
            err_msg = confirm_res.get("message", "결제 승인 실패")
            return await process_payment_fail(request, code="APPROVE_ERROR", message=err_msg, orderId=final_order_id)

        selected_method = confirm_res.get("method") or method or "DANAL"
        pg_provider = "danal"
        resolved_transaction_id = transactionId

    else:
        temp_data = await run_in_threadpool(temp_ref.get)
        if not temp_data:
            return _error_response("가결제 세션 정보를 찾을 수 없습니다.")
        pay_token = temp_data.get("payToken")
        resolved_amount = temp_data.get("amount")

        approved, res_json = await run_in_threadpool(tosspay_execute, pay_token, final_order_id)
        if not approved:
            err_msg = res_json.get("msg", "토스페이 승인 실패")
            return await process_payment_fail(request, code="EXECUTE_ERROR", message=err_msg, orderId=final_order_id)

        await run_in_threadpool(temp_ref.delete)
        selected_method = "TOSSPAY"
        pg_provider = "tosspay"
        resolved_transaction_id = pay_token

    def _finalize():
        now_iso = datetime.now().isoformat()
        booking_id = existing_order.get("bookingId") or final_order_id
        rtdb.reference(f"booking_payments/{booking_id}/{final_order_id}").set({
            "orderId": final_order_id,
            "transactionId": resolved_transaction_id,
            "amount": int(resolved_amount),
            "paidItems": existing_order.get("items", []) or [
                item.get("id") for item in existing_order.get("cart", []) if isinstance(item, dict)
            ],
            "status": PAID_STATUS,
            "method": selected_method,
            "pgProvider": pg_provider,
            "paidAt": now_iso,
        })
        order_ref.update({
            "status": PAID_STATUS,
            "transactionId": resolved_transaction_id,
            "method": selected_method,
            "pgProvider": pg_provider,
            "paidAt": now_iso,
        })

    await run_in_threadpool(_finalize)

    customer = existing_order.get("customer") or {}
    shipping = _resolve_order_shipping(existing_order)
    order_cart = existing_order.get("cart") if isinstance(existing_order.get("cart"), list) else []
    order_cart = [item for item in order_cart if isinstance(item, dict)]
    if order_cart:
        first_item_name = order_cart[0].get("name") or "안경 상품"
        total_line_count = len(order_cart)
    else:
        # 레거시(items: 상품 ID 배열) 주문은 상품명을 조회해 보강합니다.
        first_item_name = "안경 상품"
        paid_items_ids = existing_order.get("items", []) or []
        total_line_count = len(paid_items_ids)
        if paid_items_ids:
            try:
                idata = _get_item_data_from_any_col(firestore.client(), paid_items_ids[0])
                if idata:
                    first_item_name = idata.get("name", "안경 상품")
            except Exception as exc:
                logger.warning(f"⚠️ 주문 상품명 조회 실패(기본값 사용): {exc}")

    full_address = " ".join(
        part for part in (shipping.get("address", ""), shipping.get("detailAddress", "")) if part
    ).strip()

    if REQUEST_CHAT_ID:
        tg_message = (
            f"📦 <b>[온라인 주문 결제 완료 ({selected_method})]</b>\n\n"
            f"<b>주문번호:</b> {final_order_id}\n"
            f"<b>고객명:</b> {customer.get('name', '알 수 없음')} ({customer.get('email', '')})\n"
            f"<b>연락처:</b> {customer.get('phone', '미입력')}\n"
            f"<b>배송지 주소:</b> {full_address or '미기재'}\n"
            f"<b>금액:</b> ₩{int(resolved_amount):,}\n"
            f"<b>상품:</b> {first_item_name} 포함 총 {total_line_count}개\n"
            f"<b>일시:</b> {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
        )
        background_tasks.add_task(send_telegram_message, REQUEST_CHAT_ID, tg_message)

    return RedirectResponse(url=f"/general/payment_success?orderId={final_order_id}", status_code=303)


def _error_response(message: str):
    return JSONResponse(status_code=400, content={"status": "error", "message": message})


@router.get("/general_order_success")
async def general_order_success_get(
    request: Request,
    background_tasks: BackgroundTasks,
    orderId: Optional[str] = Query(None),
    orderNo: Optional[str] = Query(None),
    pg_token: Optional[str] = Query(None),
    code: Optional[str] = Query(None),
    message: Optional[str] = Query(None),
    transactionId: Optional[str] = Query(None),
    method: Optional[str] = Query(None),
    amount: Optional[int] = Query(None),
):
    return await process_general_order_success(
        request, background_tasks, orderId, orderNo, pg_token, code, message, transactionId, method, amount
    )


@router.post("/general_order_success")
async def general_order_success_post(
    request: Request,
    background_tasks: BackgroundTasks,
    orderId: Optional[str] = Form(None),
    orderNo: Optional[str] = Form(None),
    pg_token: Optional[str] = Form(None),
    code: Optional[str] = Form(None),
    message: Optional[str] = Form(None),
    transactionId: Optional[str] = Form(None),
    method: Optional[str] = Form(None),
    amount: Optional[int] = Form(None),
):
    return await process_general_order_success(
        request, background_tasks, orderId, orderNo, pg_token, code, message, transactionId, method, amount
    )


async def _handle_general_order_claim(request: Request, background_tasks: BackgroundTasks, action_label: str, icon: str):
    """온라인 주문 취소/교환 요청 공통 처리."""
    email = request.session.get("user_id")
    if not email:
        return JSONResponse(status_code=403, content={"status": "error", "message": "로그인이 필요합니다."})

    try:
        body = await request.json()
        order_id = body.get("orderId")
        if not order_id:
            return JSONResponse(status_code=400, content={"status": "error", "message": "주문번호가 필요합니다."})

        order_ref = rtdb.reference(f"booking_orders/{order_id}")
        order_data = await run_in_threadpool(order_ref.get)
        if not order_data:
            return JSONResponse(status_code=404, content={"status": "error", "message": "주문 내역을 찾을 수 없습니다."})

        customer = order_data.get("customer") or {}
        if customer.get("email") != email:
            return JSONResponse(status_code=403, content={"status": "error", "message": "요청 권한이 없습니다."})

        if order_data.get("status") not in GENERAL_CLAIMABLE_STATUSES:
            return JSONResponse(
                status_code=400,
                content={
                    "status": "error",
                    "message": f"결제 완료 또는 배송 단계의 주문만 {action_label} 요청이 가능합니다.",
                },
            )

        status_text = f"{action_label} 요청 완료"
        booking_id = order_data.get("bookingId") or order_id

        def _sync_claim_status():
            order_ref.update({"status": status_text})
            payment_ref = rtdb.reference(f"booking_payments/{booking_id}/{order_id}")
            if payment_ref.get():
                payment_ref.update({"status": status_text})

        await run_in_threadpool(_sync_claim_status)

        message = (
            f"<b>{icon} 온라인 주문 {action_label} 요청 알림</b>\n\n"
            f"<b>주문번호:</b> {order_id}\n"
            f"<b>금액:</b> ₩{order_data.get('amount', 0):,}\n\n"
            f"<b>[{action_label} 요청 고객 정보]</b>\n"
            f"<b>성함:</b> {customer.get('name', '알 수 없음')}\n"
            f"<b>연락처:</b> {customer.get('phone', '알 수 없음')}\n"
            f"<b>이메일:</b> {email}\n"
        )
        background_tasks.add_task(send_telegram_message, CANCEL_CHAT_ID, message)
        return {"status": "success", "message": f"{action_label} 요청이 완료되었습니다. 관리자 확인 후 처리가 진행됩니다."}
    except Exception as e:
        logger.error(f"🔥 온라인 주문 {action_label} 요청 처리 에러: {e}")
        return JSONResponse(status_code=500, content={"status": "error", "message": "요청 처리 중 오류가 발생했습니다."})


@router.post("/general_order/cancel_request")
async def request_general_order_cancel(request: Request, background_tasks: BackgroundTasks):
    return await _handle_general_order_claim(request, background_tasks, "취소", "🚨")


@router.post("/general_order/exchange_request")
async def request_general_order_exchange(request: Request, background_tasks: BackgroundTasks):
    return await _handle_general_order_claim(request, background_tasks, "교환", "🔄")
