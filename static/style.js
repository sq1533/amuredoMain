// STYLE(룩북) 페이지: 모델 착용 이미지를 3열 인스타그램형 그리드로 렌더링
document.addEventListener("DOMContentLoaded", () => {
    const grid = document.getElementById("styleGrid");
    const loader = document.getElementById("styleLoader");
    const emptyState = document.getElementById("styleEmptyState");

    if (!grid) return;

    function showEmpty(message) {
        if (loader) loader.style.display = "none";
        if (emptyState) {
            if (message) {
                const desc = emptyState.querySelector(".style-empty-desc");
                if (desc) desc.textContent = message;
            }
            emptyState.style.display = "block";
        }
    }

    fetch("/api/style")
        .then(response => response.json())
        .then(data => {
            const items = data.items || [];

            if (items.length === 0) {
                showEmpty();
                return;
            }

            const fragment = document.createDocumentFragment();
            items.forEach(item => {
                const label = item.name || item.desc || "STYLE";
                const hasItemLink = Boolean(item.id);

                // 상품 ID가 연결된 항목만 상품 상세로 이동하고, 없으면 이미지만 노출합니다.
                const card = document.createElement(hasItemLink ? "a" : "div");
                card.className = "style-grid-item";
                if (hasItemLink) {
                    card.href = `/item/${encodeURIComponent(item.id)}`;
                    card.setAttribute("aria-label", `${label} 상품 상세 보기`);
                }

                const img = document.createElement("img");
                img.src = item.image_url;
                img.alt = item.desc || label;
                img.loading = "lazy";
                card.appendChild(img);

                const overlay = document.createElement("span");
                overlay.className = "style-grid-overlay";
                const nameSpan = document.createElement("span");
                nameSpan.className = "style-grid-name";
                nameSpan.textContent = label;
                overlay.appendChild(nameSpan);
                card.appendChild(overlay);

                fragment.appendChild(card);
            });

            grid.appendChild(fragment);
            grid.style.display = "grid";
            if (loader) loader.style.display = "none";
        })
        .catch(error => {
            console.error("STYLE 데이터를 불러오는 중 오류 발생:", error);
            showEmpty("데이터를 불러오는 데 실패했습니다. 잠시 후 다시 시도해 주세요.");
        });
});
