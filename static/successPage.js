/**
 * 결제 성공 페이지 공통 스크립트 (일반 고객 / 도매 공용)
 * 페이지별 차이(주문 조회 API, 문구, 가격 필드)는 window.PAYMENT_SUCCESS_CONFIG 로 주입합니다.
 */
document.addEventListener("DOMContentLoaded", async () => {
    const config = window.PAYMENT_SUCCESS_CONFIG || {};
    const orderApiBase = config.orderApiBase || "/api/payment/general_order";
    const customerLabel = config.customerLabel || "고객님";
    const texts = config.texts || {};

    const urlParams = new URLSearchParams(window.location.search);
    const orderId = urlParams.get("orderId");
    const receiptLoader = document.getElementById("receiptLoader");
    const receiptContent = document.getElementById("receiptContent");

    if (!orderId) {
        document.getElementById("successDesc").textContent = texts.missingOrderId || "결제 완료 정보가 유실되었습니다.";
        receiptLoader.style.display = "none";
        return;
    }

    try {
        const res = await fetch(`${orderApiBase}/${orderId}`);
        const data = await res.json();

        if (res.status === 404 || data.status !== "success") {
            throw new Error("주문 내역 없음");
        }

        // 타이틀 커스텀 인사말 및 가상계좌 분기
        const isVaccount = data.method && data.method.toUpperCase() === "VACCOUNT";
        if (isVaccount) {
            document.getElementById("successTitle").textContent = "가상계좌 발급";
            document.getElementById("successDesc").innerHTML = `<strong>${data.customerName} ${customerLabel}</strong>, 가상계좌가 발급되었습니다.<br>아래 정보를 확인하여 기한 내 입금해 주시기 바랍니다.`;

            if (data.virtualAccount) {
                document.getElementById("vaccountBank").textContent = data.virtualAccount.bankName || "-";
                document.getElementById("vaccountNumber").textContent = data.virtualAccount.accountNumber || "-";

                let expireStr = data.virtualAccount.expireDateTime || "-";
                if (expireStr.length === 14) {
                    expireStr = `${expireStr.slice(0,4)}-${expireStr.slice(4,6)}-${expireStr.slice(6,8)} ${expireStr.slice(8,10)}:${expireStr.slice(10,12)}:${expireStr.slice(12,14)}`;
                } else if (expireStr.includes("T")) {
                    expireStr = expireStr.replace("T", " ").split("+")[0];
                }
                document.getElementById("vaccountExpire").textContent = expireStr;
                document.getElementById("vaccountInfoBox").style.display = "block";
            }
        } else {
            document.getElementById("successTitle").textContent = "결제 성공";
            document.getElementById("successDesc").innerHTML = `<strong>${data.customerName} ${customerLabel}</strong>, 결제해 주셔서 대단히 감사합니다.<br>${texts.paidMessage || ""}`;
            document.getElementById("vaccountInfoBox").style.display = "none";
        }

        // 영수증 정보 매핑
        document.getElementById("orderIdText").textContent = data.orderId;
        document.getElementById("paymentMethod").textContent = getMethodName(data.method);
        document.getElementById("totalAmount").textContent = `₩${data.amount.toLocaleString()}`;

        // 오늘 날짜 표시
        const now = new Date();
        document.getElementById("orderDateText").textContent = `${now.getFullYear()}-${(now.getMonth()+1).toString().padStart(2, '0')}-${now.getDate().toString().padStart(2, '0')}`;

        // 상품 아이템 렌더링 (도매 응답은 items, 일반 응답은 cart 키를 사용)
        const itemsContainer = document.getElementById("receiptItems");
        itemsContainer.innerHTML = "";

        const receiptItems = Array.isArray(data.items) ? data.items : (Array.isArray(data.cart) ? data.cart : []);
        receiptItems.forEach(item => {
            const row = document.createElement("div");
            row.className = "receipt-item-row";

            const rawPrice = item.unit_price !== undefined ? item.unit_price : item.price;
            const priceVal = typeof rawPrice === "string"
                ? (parseInt(rawPrice.replace(/[^0-9]/g, "")) || 0)
                : (parseInt(rawPrice) || 0);
            const qtyVal = parseInt(item.quantity) || 1;
            const totalVal = priceVal * qtyVal;

            row.innerHTML = `
                <div class="item-details">
                    <div class="item-name">${item.name}</div>
                    <div class="item-qty">수량 ${qtyVal}개</div>
                </div>
                <div class="item-price">₩${totalVal.toLocaleString()}</div>
            `;
            itemsContainer.appendChild(row);
        });

        receiptLoader.style.display = "none";
        receiptContent.style.display = "block";

    } catch (err) {
        console.error("영수증 로드 에러:", err);
        document.getElementById("successDesc").textContent = texts.error || "결제 완료 정보 조회를 실패했습니다.";
        receiptLoader.style.display = "none";
    }

    function getMethodName(method) {
        if (!method) return "간편결제";
        const upper = method.toUpperCase();
        if (upper === "KAKAOPAY") return "카카오페이";
        if (upper === "TOSSPAY") return "토스페이";
        if (upper === "CARD") return "신용카드";
        if (upper === "VACCOUNT") return "가상계좌";
        return method;
    }
});
