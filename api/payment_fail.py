"""결제 실패 콜백 라우터."""
import logging
from typing import Optional

from fastapi import APIRouter, Form, Query, Request
from fastapi.responses import HTMLResponse

logger = logging.getLogger(__name__)
router = APIRouter()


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
