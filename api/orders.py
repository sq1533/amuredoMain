"""도매(B2B) 주문·결제 라우터."""
import logging
import random
from datetime import datetime, timedelta, timezone
from typing import Optional

import requests
from fastapi import APIRouter, BackgroundTasks, Form, HTTPException, Query, Request
from fastapi.responses import JSONResponse, RedirectResponse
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

        approved, res_json = await run_in_threadpool(kakaopay_approve, pg_token, tid, final_order_id)
        if not approved:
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

        approved, res_json = await run_in_threadpool(tosspay_execute, pay_token, final_order_id)
        if not approved:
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
        order_type = "general" if order_id.startswith("GORD") else "wholesale"

        url = "https://open-api.kakaopay.com/online/v1/payment/ready"
        headers = {
            "Authorization": f"SECRET_KEY {KAKAOPAY_SECRET_KEY}",
            "Content-Type": "application/json"
        }

        base_url = get_base_url(request)
        if order_type == "general":
            approval_url = f"{base_url}/api/payment/general_order_success?orderNo={order_id}"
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

        order_type = "general" if order_id.startswith("GORD") else "wholesale"

        url = "https://pay.toss.im/api/v2/payments"
        headers = {"Content-Type": "application/json"}

        base_url = get_base_url(request)
        if order_type == "general":
            ret_url = f"{base_url}/api/payment/general_order_success?orderNo={order_id}"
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
