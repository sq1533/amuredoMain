// 🏁 전역 유틸리티 함수: 금액 포맷팅 (3자리 콤마 + ₩)
window.formatWon = function(num) {
    if (num === undefined || num === null) return "₩ 0";
    return "₩ " + num.toString().replace(/\B(?=(\d{3})+(?!\d))/g, ",");
};

// 🏁 전역 유틸리티 함수: 전화번호 하이픈 포맷팅
window.formatPhoneNumber = function(phone) {
    if (!phone) return "";
    const clean = phone.toString().replace(/[^0-9]/g, "");
    if (clean.startsWith("02")) {
        if (clean.length === 9) return clean.replace(/(\d{2})(\d{3})(\d{4})/, "$1-$2-$3");
        if (clean.length === 10) return clean.replace(/(\d{2})(\d{4})(\d{4})/, "$1-$2-$3");
    }
    if (clean.length === 10) return clean.replace(/(\d{3})(\d{3})(\d{4})/, "$1-$2-$3");
    if (clean.length === 11) return clean.replace(/(\d{3})(\d{4})(\d{4})/, "$1-$2-$3");
    return phone;
};

// 🏁 전역 팝업 이모티콘 완전 제거 유틸리티 (오직 텍스트만 노출)
window.stripPopupEmojis = function(str) {
    if (str === undefined || str === null) return "";
    return String(str)
        .replace(/[\p{Emoji_Presentation}\p{Extended_Pictographic}\uFE0F\u200D]/gu, "")
        .replace(/[👋🔒🛒🗑️⚠️🧭🚨🔄🔔📅🏦📦]/g, "")
        .trim();
};

// 🏁 전역 공통 팝업 DOM 빌더 (상단 10% 포인트 컬러, 중앙 고정, 이모티콘 없음)
function _mountAmuredoPopup(id, title, message, buttons) {
    const old = document.getElementById(id);
    if (old) old.remove();

    const overlay = document.createElement("div");
    overlay.id = id;
    overlay.className = "amuredo-popup-overlay open";
    overlay.style.display = "flex";

    const card = document.createElement("div");
    card.className = "amuredo-popup-card";

    const titleEl = document.createElement("div");
    titleEl.className = "amuredo-popup-title";
    titleEl.textContent = window.stripPopupEmojis(title) || "알림";

    const msgEl = document.createElement("div");
    msgEl.className = "amuredo-popup-message";
    msgEl.textContent = window.stripPopupEmojis(message);

    if (Array.isArray(buttons) && buttons.length > 0) {
        const actions = document.createElement("div");
        actions.className = "amuredo-popup-actions";

        buttons.forEach(cfg => {
            const btn = document.createElement("button");
            btn.type = "button";
            btn.className = cfg.className;
            btn.textContent = window.stripPopupEmojis(cfg.text);
            btn.onclick = () => {
                overlay.remove();
                if (typeof cfg.onClick === "function") cfg.onClick();
            };
            actions.appendChild(btn);
        });

        card.append(titleEl, msgEl, actions);
    } else {
        msgEl.style.setProperty("margin-bottom", "4px", "important");
        card.append(titleEl, msgEl);
    }

    overlay.appendChild(card);
    document.body.appendChild(overlay);
}

window.showAmuredoLoadingPopup = function(message = "처리 중입니다.\n잠시만 기다려 주세요.", title = "처리 중") {
    _mountAmuredoPopup("amuredoGlobalAlertModal", title, message, []);
};

window.hideAmuredoLoadingPopup = function() {
    const old = document.getElementById("amuredoGlobalAlertModal");
    if (old) old.remove();
};

window.showAmuredoAlert = function(message, title = "알림", onConfirm = null) {
    _mountAmuredoPopup("amuredoGlobalAlertModal", title, message, [
        { text: "확인", className: "amuredo-btn-keep", onClick: onConfirm }
    ]);
};

window.showAmuredoConfirm = function(options = {}) {
    const keepBtn = { text: options.keepText || "취소", className: "amuredo-btn-keep", onClick: options.onKeep };
    const leaveBtn = { text: options.leaveText || "확인", className: "amuredo-btn-leave", onClick: options.onLeave };
    const btns = options.keepFirst === false ? [leaveBtn, keepBtn] : [keepBtn, leaveBtn];
    _mountAmuredoPopup("amuredoGlobalConfirmModal", options.title || "확인", options.message || "", btns);
};

// 브라우저 기본 alert() 호출도 전역 커스텀 팝업으로 자동 연결
window.alert = function(msg) {
    window.showAmuredoAlert(msg, "알림");
};

document.addEventListener("DOMContentLoaded", () => {
    // 🏁 전역 공통 역할 획득 유틸리티
    const getRoleFromCookie = () => {
        const match = document.cookie.match(new RegExp('(^| )amuredo_role=([^;]+)'));
        if (match) {
            return decodeURIComponent(match[2]);
        }
        return "guest"; // 쿠키가 없으면 비로그인(guest)이 기본값
    };

    // 🏁 로그인 상태별 우측 내비게이션 렌더링 (정적 헤더의 컨테이너를 채움)
    const renderPcNavRight = (role) => {
        let rightNavHTML = "";
        if (role === "wholesale") {
            rightNavHTML = `
                <button class="nav-switch-btn" onclick="location.href='/wholesale/cart'" style="position: relative; display: inline-flex; align-items: center; justify-content: center; padding: 0 4px;" title="Cart"><span class="material-icons" style="font-size: 1.45rem;">local_mall</span><span class="cart-count-badge" id="pcHeaderCartBadge" style="display: none; position: absolute; top: -5px; right: -5px;">0</span></button>
                <button class="nav-switch-btn" onclick="location.href='/wholesale/orders'" style="display: inline-flex; align-items: center; justify-content: center; padding: 0 4px;" title="주문현황"><span class="material-icons" style="font-size: 1.45rem;">receipt_long</span></button>
                <button class="nav-switch-btn" onclick="location.href='/wholesale/mypage'" style="display: inline-flex; align-items: center; justify-content: center; padding: 0 4px;" title="My Page"><span class="material-icons" style="font-size: 1.45rem;">person</span></button>
                <button class="nav-switch-btn globalLogoutBtnTrigger" style="color: #d32f2f; display: inline-flex; align-items: center; justify-content: center; padding: 0 4px;" title="Logout"><span class="material-icons" style="font-size: 1.45rem;">logout</span></button>
            `;
        } else if (role === "general") {
            rightNavHTML = `
                <button class="nav-switch-btn" onclick="location.href='/general/cart'" style="position: relative; display: inline-flex; align-items: center; justify-content: center; padding: 0 4px;" title="Cart"><span class="material-icons" style="font-size: 1.45rem;">local_mall</span><span class="cart-count-badge" id="pcHeaderCartBadge" style="display: none; position: absolute; top: -5px; right: -5px;">0</span></button>
                <button class="nav-switch-btn" onclick="location.href='/general/orders'" style="display: inline-flex; align-items: center; justify-content: center; padding: 0 4px;" title="주문 내역"><span class="material-icons" style="font-size: 1.45rem;">receipt_long</span></button>
                <button class="nav-switch-btn" onclick="location.href='/general/mypage'" style="display: inline-flex; align-items: center; justify-content: center; padding: 0 4px;" title="My Page"><span class="material-icons" style="font-size: 1.45rem;">person</span></button>
                <button class="nav-switch-btn globalLogoutBtnTrigger" style="color: #d32f2f; display: inline-flex; align-items: center; justify-content: center; padding: 0 4px;" title="Logout"><span class="material-icons" style="font-size: 1.45rem;">logout</span></button>
            `;
        } else { // guest
            rightNavHTML = `
                <button class="nav-switch-btn" onclick="location.href='/login'" style="display: inline-flex; align-items: center; justify-content: center; padding: 0 4px;" title="Login"><span class="material-icons" style="font-size: 1.45rem;">login</span></button>
            `;
        }
        const container = document.getElementById("globalPcNavRight");
        if (container) container.innerHTML = rightNavHTML;
        return rightNavHTML;
    };

    // 🏁 전역 공통 헤더 주입 로직
    const injectGlobalHeader = () => {
        // 구글 아이콘 폰트 CDN 동적 삽입
        if (!document.getElementById("googleIconFontsCDN")) {
            const link = document.createElement("link");
            link.id = "googleIconFontsCDN";
            link.href = "https://fonts.googleapis.com/icon?family=Material+Icons";
            link.rel = "stylesheet";
            document.head.appendChild(link);
        }

        const role = getRoleFromCookie();

        // 정적 마크업이 이미 있으면 우측 내비게이션만 채우고 종료
        if (document.getElementById("globalMainHeader")) {
            renderPcNavRight(role);
            return;
        }

        // 기존 헤더가 있으면 제거 (구식 헤더와의 충돌 방지)
        const existingHeader = document.querySelector(".main-header");
        if (existingHeader) existingHeader.remove();

        const headerHTML = `
            <header class="main-header" id="globalMainHeader">
                <button class="menu-toggle-btn" id="menuToggleBtn" aria-label="메뉴 열기">
                    <span class="hamburger-box"></span>
                </button>
                <div class="logo-wrapper">
                    <img src="/static/img/logo.png" alt="amuredo Logo" class="logo" style="cursor: pointer;" onclick="location.href='/'">
                </div>
                <nav class="pc-nav-center" id="pcNavCenter">
                    <button type="button" class="nav-switch-btn pc-brand-trigger" data-brand="amuredo" aria-expanded="false">
                        <span>아무래도</span>
                        <span class="nav-chevron" aria-hidden="true">▾</span>
                    </button>
                    <button type="button" class="nav-switch-btn pc-brand-trigger" data-brand="antioch" aria-expanded="false">
                        <span>안티오크</span>
                        <span class="nav-chevron" aria-hidden="true">▾</span>
                    </button>
                    <button type="button" class="nav-switch-btn pc-top-link" onclick="location.href='/style'">STYLE</button>
                    <button type="button" class="nav-switch-btn pc-top-link" onclick="location.href='/about'">STORY</button>
                </nav>
                <nav class="pc-nav-right" id="globalPcNavRight"></nav>
                <div class="pc-subnav-bar" id="pcSubnavBar" aria-hidden="true">
                    <div class="pc-subnav-group" data-brand-panel="amuredo">
                        <button type="button" class="nav-switch-btn subnav-item-btn" onclick="location.href='/oxford'">옥스포드</button>
                        <button type="button" class="nav-switch-btn subnav-item-btn" onclick="location.href='/denim'">데님</button>
                        <button type="button" class="nav-switch-btn subnav-item-btn" onclick="location.href='/linen'">린넨</button>
                    </div>
                    <div class="pc-subnav-group" data-brand-panel="antioch">
                        <button type="button" class="nav-switch-btn subnav-item-btn" onclick="location.href='/trench'">트렌치</button>
                        <button type="button" class="nav-switch-btn subnav-item-btn" onclick="location.href='/ascot'">애스콧</button>
                        <button type="button" class="nav-switch-btn subnav-item-btn" onclick="location.href='/uncon'">언컨</button>
                        <button type="button" class="nav-switch-btn subnav-item-btn" onclick="location.href='/chesterfield'">체스터필드</button>
                        <button type="button" class="nav-switch-btn subnav-item-btn" onclick="location.href='/bolero'">볼레로</button>
                        <button type="button" class="nav-switch-btn subnav-item-btn" onclick="location.href='/dublin'">더블린</button>
                    </div>
                </div>
                <nav class="page-nav" id="pageNav">
                    <button class="close-menu-btn" id="closeMenuBtn" aria-label="메뉴 닫기">✕</button>
                    <ul class="nav-links">
                        <li class="mobile-nav-group" data-mobile-brand="amuredo">
                            <button type="button" class="nav-switch-btn mobile-brand-trigger" aria-expanded="false">
                                <span>아무래도</span>
                                <span class="mobile-nav-chevron" aria-hidden="true">▾</span>
                            </button>
                            <ul class="mobile-subnav-list">
                                <li><button type="button" class="nav-switch-btn mobile-subnav-btn" onclick="location.href='/oxford'">옥스포드</button></li>
                                <li><button type="button" class="nav-switch-btn mobile-subnav-btn" onclick="location.href='/denim'">데님</button></li>
                                <li><button type="button" class="nav-switch-btn mobile-subnav-btn" onclick="location.href='/linen'">린넨</button></li>
                            </ul>
                        </li>
                        <li class="mobile-nav-group" data-mobile-brand="antioch">
                            <button type="button" class="nav-switch-btn mobile-brand-trigger" aria-expanded="false">
                                <span>안티오크</span>
                                <span class="mobile-nav-chevron" aria-hidden="true">▾</span>
                            </button>
                            <ul class="mobile-subnav-list">
                                <li><button type="button" class="nav-switch-btn mobile-subnav-btn" onclick="location.href='/trench'">트렌치</button></li>
                                <li><button type="button" class="nav-switch-btn mobile-subnav-btn" onclick="location.href='/ascot'">애스콧</button></li>
                                <li><button type="button" class="nav-switch-btn mobile-subnav-btn" onclick="location.href='/uncon'">언컨</button></li>
                                <li><button type="button" class="nav-switch-btn mobile-subnav-btn" onclick="location.href='/chesterfield'">체스터필드</button></li>
                                <li><button type="button" class="nav-switch-btn mobile-subnav-btn" onclick="location.href='/bolero'">볼레로</button></li>
                                <li><button type="button" class="nav-switch-btn mobile-subnav-btn" onclick="location.href='/dublin'">더블린</button></li>
                            </ul>
                        </li>
                        <li><button type="button" class="nav-switch-btn mobile-top-link" onclick="location.href='/style'">STYLE</button></li>
                        <li><button type="button" class="nav-switch-btn mobile-top-link" onclick="location.href='/about'">STORY</button></li>
                        <li style="margin-top: 25px; border-top: 1px solid #4A2E1B; padding-top: 15px;">
                            <button class="nav-switch-btn" id="sidebarSearchBtn" style="display: inline-flex; align-items: center; gap: 10px; color: #555; font-weight: 600;">
                                <span class="material-icons" style="font-size: 1.45rem;">search</span>
                                <span>Search</span>
                            </button>
                        </li>
                    </ul>
                </nav>
                <div class="nav-overlay" id="navOverlay"></div>
            </header>
        `;
        document.body.insertAdjacentHTML("afterbegin", headerHTML);
    };

    // 🏁 전역 공통 푸터 주입 로직
    const injectGlobalFooter = () => {
        // 정적 마크업이 이미 있으면 그대로 사용
        if (document.querySelector(".main-footer")) return;

        const footerHTML = `
            <footer class="main-footer">
                <hr class="footer-divider">
                <div class="footer-info">
                    <p class="footer-terms-wrap">
                        <a href="/about" class="footer-terms-link">about us</a>
                        <span style="color: #ccc; margin: 0 8px;">|</span>
                        <a href="/contact" class="footer-terms-link" style="color: #000000 !important; font-weight: 700;">문의하기</a>
                        <span style="color: #ccc; margin: 0 8px;">|</span>
                        <a href="/static/terms.html" class="footer-terms-link">이용약관</a> 
                        <span style="color: #ccc; margin: 0 8px;">|</span> 
                        <a href="/static/privacy.html" class="footer-terms-link">개인정보처리방침</a>
                    </p>
                    <p>상호명 및 호스트 서비스 제공 : 주식회사 키제이</p>
                    <p>대표 : 서명원 / 연락처 : 070-8064-4598</p>
                    <p>email : amuredo_shop@naver.com</p>
                    <p>서울시 관악구 난곡로 128, 1층</p>
                    <p>사업자 등록 번호 : 257-87-03297</p>
                    <p>통신판매업 신고 : 2026-서울관악-0029</p>
                </div>
            </footer>
        `;
        document.body.insertAdjacentHTML("beforeend", footerHTML);
    };

    injectGlobalHeader();
    injectGlobalFooter();

    const bindMenuEvents = () => {
        const mainHeader = document.getElementById("globalMainHeader") || document.querySelector(".main-header");
        const menuBtn = document.getElementById("menuToggleBtn");
        const closeBtn = document.getElementById("closeMenuBtn");
        const pageNav = document.getElementById("pageNav");
        const overlay = document.getElementById("navOverlay");

        if (menuBtn && pageNav && overlay) {
            const toggleMenu = () => {
                pageNav.classList.toggle("open");
                overlay.classList.toggle("active");
            };
            menuBtn.onclick = toggleMenu;
            if (closeBtn) closeBtn.onclick = toggleMenu;
            overlay.onclick = toggleMenu;
        }

        // PC 2-Depth 슬림 서브 헤더바 (Hover & Click 제어)
        const pcBrandTriggers = document.querySelectorAll(".pc-brand-trigger");
        const pcSubnavBar = document.getElementById("pcSubnavBar");
        const pcSubnavGroups = document.querySelectorAll(".pc-subnav-group");
        let subnavCloseTimer = null;

        const openPcSubnav = (brand) => {
            if (subnavCloseTimer) {
                clearTimeout(subnavCloseTimer);
                subnavCloseTimer = null;
            }
            if (mainHeader) mainHeader.classList.add("subnav-open");
            if (pcSubnavBar) {
                pcSubnavBar.classList.add("open");
                pcSubnavBar.setAttribute("aria-hidden", "false");
            }
            pcBrandTriggers.forEach(btn => {
                const isMatch = btn.getAttribute("data-brand") === brand;
                btn.classList.toggle("active", isMatch);
                btn.setAttribute("aria-expanded", isMatch ? "true" : "false");
            });
            pcSubnavGroups.forEach(group => {
                const isMatch = group.getAttribute("data-brand-panel") === brand;
                group.classList.toggle("active", isMatch);
            });
        };

        const closePcSubnav = () => {
            if (mainHeader) mainHeader.classList.remove("subnav-open");
            if (pcSubnavBar) {
                pcSubnavBar.classList.remove("open");
                pcSubnavBar.setAttribute("aria-hidden", "true");
            }
            pcBrandTriggers.forEach(btn => {
                btn.classList.remove("active");
                btn.setAttribute("aria-expanded", "false");
            });
            pcSubnavGroups.forEach(group => group.classList.remove("active"));
        };

        const scheduleClosePcSubnav = () => {
            if (subnavCloseTimer) clearTimeout(subnavCloseTimer);
            subnavCloseTimer = setTimeout(closePcSubnav, 140);
        };

        pcBrandTriggers.forEach(btn => {
            const brand = btn.getAttribute("data-brand");
            btn.addEventListener("mouseenter", () => openPcSubnav(brand));
            btn.addEventListener("click", (e) => {
                e.stopPropagation();
                if (btn.classList.contains("active") && pcSubnavBar && pcSubnavBar.classList.contains("open")) {
                    closePcSubnav();
                } else {
                    openPcSubnav(brand);
                }
            });
        });

        if (mainHeader) {
            mainHeader.addEventListener("mouseleave", scheduleClosePcSubnav);
            mainHeader.addEventListener("mouseenter", () => {
                if (subnavCloseTimer) {
                    clearTimeout(subnavCloseTimer);
                    subnavCloseTimer = null;
                }
            });
        }
        document.addEventListener("click", (e) => {
            if (mainHeader && !mainHeader.contains(e.target)) {
                closePcSubnav();
            }
        });

        // 모바일 드로어 아코디언 제어 (현재 경로에 해당하는 그룹은 자동 펼침)
        const mobileGroups = document.querySelectorAll(".mobile-nav-group");
        const currentPath = window.location.pathname.toLowerCase();
        const amuredoPaths = ["/oxford", "/denim", "/linen"];
        const antiochPaths = ["/trench", "/ascot", "/uncon", "/chesterfield", "/bolero", "/dublin"];

        mobileGroups.forEach(group => {
            const trigger = group.querySelector(".mobile-brand-trigger");
            const brand = group.getAttribute("data-mobile-brand");
            if ((brand === "amuredo" && amuredoPaths.includes(currentPath)) ||
                (brand === "antioch" && antiochPaths.includes(currentPath))) {
                group.classList.add("open");
                if (trigger) trigger.setAttribute("aria-expanded", "true");
            }
            if (trigger) {
                trigger.onclick = (e) => {
                    e.preventDefault();
                    const isOpen = group.classList.toggle("open");
                    trigger.setAttribute("aria-expanded", isOpen ? "true" : "false");
                };
            }
        });

        // STYLE / STORY 바로가기 링크의 현재 페이지 활성화 표시
        const normalizedPath = currentPath.replace(/\/+$/, "") || "/";
        document.querySelectorAll(".pc-top-link, .mobile-top-link").forEach(link => {
            const hrefMatch = (link.getAttribute("onclick") || "").match(/location\.href\s*=\s*['"]([^'"]+)['"]/);
            if (hrefMatch && hrefMatch[1].toLowerCase() === normalizedPath) {
                link.classList.add("active");
                link.setAttribute("aria-current", "page");
            }
        });
    };
    bindMenuEvents();

    const bindScrollHeaderEvent = () => {
        const mainHeader = document.querySelector(".main-header");
        if (mainHeader) {
            window.addEventListener("scroll", () => {
                if (window.scrollY > 50) {
                    mainHeader.classList.add("scrolled");
                } else {
                    mainHeader.classList.remove("scrolled");
                }
            });
            // 초기 스크롤 상태도 확인
            if (window.scrollY > 50) {
                mainHeader.classList.add("scrolled");
            }
        }
    };
    bindScrollHeaderEvent();

    const initGlobalIntersectionObserver = () => {
        const fadeElements = document.querySelectorAll(".fade-in-section");
        if (fadeElements.length > 0) {
            const observer = new IntersectionObserver((entries, obs) => {
                entries.forEach(entry => {
                    if (entry.isIntersecting) {
                        entry.target.classList.add("is-visible");
                        obs.unobserve(entry.target);
                    }
                });
            }, {
                threshold: 0.1
            });
            fadeElements.forEach(el => observer.observe(el));
        }
    };
    initGlobalIntersectionObserver();

    const renderQuickMenu = (role) => {
        // 기존 퀵 메뉴 및 모바일 탭바, 모달창이 있다면 중복 렌더링 방지를 위해 말끔히 청소
        const oldPcMenu = document.getElementById("globalWholesaleMenuContainer");
        if (oldPcMenu) oldPcMenu.remove();
        const oldSearchOverlay = document.getElementById("globalSearchOverlay");
        if (oldSearchOverlay) oldSearchOverlay.remove();
        const oldMobileBar = document.querySelector(".mobile-common-bottom-nav") || document.querySelector(".mobile-wholesale-bottom-nav");
        if (oldMobileBar) oldMobileBar.remove();
        const oldMobileStyle = document.getElementById("mobileBottomNavStyles");
        if (oldMobileStyle) oldMobileStyle.remove();


        let mobileNavItemsHTML = "";
        if (role === "general") {
            mobileNavItemsHTML = `
                <a href="/" class="bottom-nav-item">
                    <span class="material-icons">home</span>
                    <span>Home</span>
                </a>
                <a href="/general/cart" class="bottom-nav-item" style="position: relative;">
                    <div class="mobile-cart-icon-wrapper">
                        <span class="material-icons">local_mall</span>
                        <span class="cart-count-badge mobile-cart-badge" id="mobileBottomCartBadge" style="display: none;">0</span>
                    </div>
                    <span>장바구니</span>
                </a>
                <a href="/general/orders" class="bottom-nav-item">
                    <span class="material-icons">receipt_long</span>
                    <span>주문내역</span>
                </a>
                <a href="/general/mypage" class="bottom-nav-item">
                    <span class="material-icons">person</span>
                    <span>My Page</span>
                </a>
                <a href="#" class="bottom-nav-item" id="bottomNavTopTrigger">
                    <span class="material-icons">arrow_upward</span>
                    <span>Top</span>
                </a>
            `;
        } else if (role === "wholesale") {
            mobileNavItemsHTML = `
                <a href="/" class="bottom-nav-item">
                    <span class="material-icons">home</span>
                    <span>Home</span>
                </a>
                <a href="/wholesale/cart" class="bottom-nav-item" style="position: relative;">
                    <div class="mobile-cart-icon-wrapper">
                        <span class="material-icons">local_mall</span>
                        <span class="cart-count-badge mobile-cart-badge" id="mobileBottomCartBadge" style="display: none;">0</span>
                    </div>
                    <span>장바구니</span>
                </a>
                <a href="/wholesale/orders" class="bottom-nav-item">
                    <span class="material-icons">receipt_long</span>
                    <span>구매현황</span>
                </a>
                <a href="/wholesale/mypage" class="bottom-nav-item">
                    <span class="material-icons">business</span>
                    <span>My Page</span>
                </a>
                <a href="#" class="bottom-nav-item" id="bottomNavTopTrigger">
                    <span class="material-icons">arrow_upward</span>
                    <span>Top</span>
                </a>
            `;
        } else {
            mobileNavItemsHTML = `
                <a href="/" class="bottom-nav-item">
                    <span class="material-icons">home</span>
                    <span>Home</span>
                </a>
                <a href="/login" class="bottom-nav-item">
                    <span class="material-icons">login</span>
                    <span>로그인</span>
                </a>
                <a href="#" class="bottom-nav-item" id="bottomNavSearchTrigger">
                    <span class="material-icons">search</span>
                    <span>Search</span>
                </a>
                <a href="#" class="bottom-nav-item" id="bottomNavTopTrigger">
                    <span class="material-icons">arrow_upward</span>
                    <span>Top</span>
                </a>
            `;
        }

        const menuHTML = `
            <div id="globalWholesaleMenuContainer" class="pc-only-wholesale-menu floating-quick-menu">
                <button class="quick-btn search-btn" id="quickSearchBtn">검색</button>
                <div class="diagonal-divider"></div>
                <button class="quick-btn top-btn" id="quickTopBtn">TOP</button>
            </div>
            
            <nav class="mobile-common-bottom-nav">
                ${mobileNavItemsHTML}
            </nav>

            <!-- 글로벌 검색 오버레이 패널 (오른쪽 -> 왼쪽 슬라이드인) -->
            <div id="globalSearchOverlay" class="search-overlay">
                <div class="search-panel">
                    <button class="search-close-btn" id="searchCloseBtn">✕</button>
                    <div style="font-size: 1.5rem; font-weight: 800; color: #4A2E1B; margin-bottom: 20px; text-transform: uppercase; letter-spacing: 1px;">Search Gear</div>
                    <div class="search-input-wrapper">
                        <input type="text" id="globalSearchInput" placeholder="검색어를 입력하세요..." autocomplete="off">
                        <button class="search-submit-btn" id="globalSearchSubmitBtn">검색</button>
                    </div>
                </div>
            </div>

            <style id="mobileBottomNavStyles">
                .cart-count-badge {
                    display: none;
                    position: absolute;
                    top: 2px;
                    right: 9px;
                    color: #d9534f;
                    background: transparent !important;
                    border: none !important;
                    font-size: 0.9rem;
                    font-weight: 800;
                    line-height: 1;
                    padding: 0;
                    min-width: auto;
                    height: auto;
                }
                .mobile-cart-icon-wrapper {
                    position: relative;
                    display: inline-block;
                    width: 24px;
                    height: 24px;
                }
                .cart-count-badge.mobile-cart-badge {
                    position: absolute;
                    top: -3px;
                    right: -7px;
                    margin-left: 0;
                    font-size: 0.7rem;
                }
                @media (max-width: 1024px) {
                    .pc-only-wholesale-menu { display: none !important; }
                }
                /* ==========================================================================
                   🌐 GLOBAL NAVIGATION (Mobile Bottom Nav)
                   - PC: 숨김
                   - Wild Mobile & Mobile: 노출
                   ========================================================================== */
                .mobile-common-bottom-nav {
                    display: none;
                    position: fixed;
                    bottom: 0;
                    left: 0;
                    width: 100%;
                    height: calc(var(--shell-bottom-nav-h, 60px) + var(--safe-bottom, 0px));
                    background: rgba(255, 255, 255, 0.9);
                    backdrop-filter: blur(15px);
                    -webkit-backdrop-filter: blur(15px);
                    border-top: 1px solid rgba(0, 0, 0, 0.05);
                    z-index: 10002 !important;
                    justify-content: space-around;
                    align-items: center;
                    padding-bottom: var(--safe-bottom, 0px);
                    box-shadow: 0 -5px 20px rgba(0,0,0,0.05);
                }
                /* 와일드 모바일 & 모바일 환경 하단 메뉴바 노출 */
                @media (max-width: 1024px) {
                    .mobile-common-bottom-nav { display: flex; z-index: 10025; }
                    body { padding-bottom: calc(var(--shell-bottom-nav-h, 60px) + var(--safe-bottom, 0px) + 10px) !important; }
                }
                .bottom-nav-item {
                    flex: 1;
                    display: flex;
                    flex-direction: column;
                    align-items: center;
                    justify-content: center;
                    text-decoration: none;
                    color: #555;
                    gap: 2px;
                    transition: all 0.2s;
                }
                .bottom-nav-item .material-icons {
                    font-size: 1.5rem;
                }
                .bottom-nav-item span:not(.material-icons) {
                    font-size: 0.72rem;
                    font-weight: 700;
                }
                .bottom-nav-item:active {
                    transform: scale(0.95);
                }
                @keyframes menuFadeIn {
                    from { opacity: 0; transform: translateY(-10px); }
                    to { opacity: 1; transform: translateY(0); }
                }
            </style>
        `;

        const appContainer = document.querySelector('.app-container') || document.body;
        appContainer.insertAdjacentHTML("afterbegin", menuHTML);

        // 🏁 퀵 메뉴 및 검색 오버레이 인터랙션 바인딩
        const quickSearchBtn = document.getElementById("quickSearchBtn");
        const quickTopBtn = document.getElementById("quickTopBtn");
        const searchOverlay = document.getElementById("globalSearchOverlay");
        const searchCloseBtn = document.getElementById("searchCloseBtn");
        const searchInput = document.getElementById("globalSearchInput");

        if (quickSearchBtn && searchOverlay && searchInput) {
            quickSearchBtn.onclick = (e) => {
                e.preventDefault();
                searchOverlay.classList.add("active");
                setTimeout(() => searchInput.focus(), 150); // 패널 미끄러져 들어온 뒤 포커싱
            };
        }
        
        // 🏁 모바일 하단 탭바 검색 및 탑 액션 동시 연동
        const bottomSearchBtn = document.getElementById("bottomNavSearchTrigger");
        if (bottomSearchBtn && searchOverlay && searchInput) {
            bottomSearchBtn.onclick = (e) => {
                e.preventDefault();
                searchOverlay.classList.add("active");
                setTimeout(() => searchInput.focus(), 150);
            };
        }

        if (searchCloseBtn && searchOverlay) {
            searchCloseBtn.onclick = () => {
                searchOverlay.classList.remove("active");
            };
            searchOverlay.onclick = (e) => {
                if (e.target === searchOverlay) {
                    searchOverlay.classList.remove("active");
                }
            };
        }

        // 🏁 전역 검색 제출(Submit) 처리 로직
        const globalSearchSubmitBtn = document.getElementById("globalSearchSubmitBtn");
        const executeGlobalSearch = () => {
            const query = searchInput.value.trim();
            if (query) {
                searchOverlay.classList.remove("active");
                location.href = `/search?q=${encodeURIComponent(query)}`;
            } else {
                alert("검색어를 입력해 주세요.");
            }
        };

        if (globalSearchSubmitBtn && searchInput) {
            globalSearchSubmitBtn.onclick = (e) => {
                e.preventDefault();
                executeGlobalSearch();
            };
            searchInput.onkeypress = (e) => {
                if (e.key === 'Enter') {
                    e.preventDefault();
                    executeGlobalSearch();
                }
            };
        }

        // 🏁 모바일 사이드바 검색 연동
        const sidebarSearchBtn = document.getElementById("sidebarSearchBtn");
        if (sidebarSearchBtn && searchOverlay && searchInput) {
            sidebarSearchBtn.onclick = (e) => {
                e.preventDefault();
                searchOverlay.classList.add("active");
                setTimeout(() => searchInput.focus(), 150);
            };
        }
        if (quickTopBtn) {
            quickTopBtn.onclick = (e) => {
                e.preventDefault();
                window.scrollTo({ top: 0, behavior: 'smooth' });
            };
        }
        const bottomTopBtn = document.getElementById("bottomNavTopTrigger");
        if (bottomTopBtn) {
            bottomTopBtn.onclick = (e) => {
                e.preventDefault();
                window.scrollTo({ top: 0, behavior: 'smooth' });
            };
        }

        // 🏁 장바구니 초깃값 백업 (Dirty Checking용)
        const backupInitialCart = (role) => {
            if (role === "guest") {
                sessionStorage.removeItem("initialCartState");
                return;
            }
            if (sessionStorage.getItem("initialCartState")) return;
            
            const cookieName = role === "wholesale" ? "wholesale_cart" : "general_cart";
            const match = document.cookie.match(new RegExp('(^| )' + cookieName + '=([^;]+)'));
            let cart = [];
            if (match) {
                try {
                    cart = JSON.parse(decodeURIComponent(match[2]));
                } catch(e) { cart = []; }
            }
            sessionStorage.setItem("initialCartState", JSON.stringify(cart));
        };

        // 로그아웃 이벤트 전동 바인딩
        document.querySelectorAll(".globalLogoutBtnTrigger").forEach(btn => {
            btn.addEventListener("click", (e) => {
                e.preventDefault();
                
                const role = getRoleFromCookie();
                const cookieName = role === "wholesale" ? "wholesale_cart" : "general_cart";
                
                // 1. 현재 쿠키 데이터 읽기
                const match = document.cookie.match(new RegExp('(^| )' + cookieName + '=([^;]+)'));
                let currentCart = [];
                if (match) {
                    try {
                        currentCart = JSON.parse(decodeURIComponent(match[2]));
                    } catch(err) { currentCart = []; }
                }
                
                // 2. 백업된 초깃값 읽기
                let initialCart = [];
                const backup = sessionStorage.getItem("initialCartState");
                if (backup) {
                    try {
                        initialCart = JSON.parse(backup);
                    } catch(err) { initialCart = []; }
                }
                
                // 3. Dirty Checking (내용 및 순서 비교)
                const isDirty = JSON.stringify(currentCart) !== JSON.stringify(initialCart);
                
                const performLogout = () => {
                    fetch('/api/user/logout')
                        .then(res => res.json())
                        .then(logoutData => {
                            if (logoutData.status === 'success') {
                                sessionStorage.removeItem("initialCartState");
                                window.showAmuredoAlert("안전하게 로그아웃 되었습니다.\n메인 화면으로 이동합니다.", "로그아웃 완료", () => {
                                    window.location.href = '/';
                                });
                            }
                        });
                };
                
                if (isDirty && role !== "guest") {
                    // 변경사항이 있을 때만 서버에 동기화 API 호출
                    fetch('/api/user/cart/sync', {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json' },
                        body: JSON.stringify({ cart: currentCart })
                    })
                    .then(res => res.json())
                    .then(syncData => {
                        performLogout();
                    })
                    .catch(err => {
                        console.error("로그아웃 전 장바구니 동기화 실패:", err);
                        performLogout(); // 에러 발생 시에도 안전하게 로그아웃 진행
                    });
                } else {
                    performLogout();
                }
            });
        });
        
        // 초기 로딩 시 즉각 백업 실행
        backupInitialCart(role);
    };

    // 🏁 실시간 장바구니 배지 업데이트 엔진 전역 선언
    window.updateGlobalCartBadge = (role) => {
        if (!role || role === "guest") {
            const pcHeaderBadge = document.getElementById("pcHeaderCartBadge");
            if (pcHeaderBadge) pcHeaderBadge.style.display = "none";
            return;
        }

        const pcBadge = document.getElementById("pcCartBadge");
        const pcHeaderBadge = document.getElementById("pcHeaderCartBadge");
        const mobileBadge = document.getElementById("mobileCartBadge");
        const mobileBottomBadge = document.getElementById("mobileBottomCartBadge");

        const setBadgeText = (count) => {
            if (count > 0) {
                if (pcBadge) {
                    pcBadge.textContent = count;
                    pcBadge.style.display = "inline-flex";
                }
                if (pcHeaderBadge) {
                    pcHeaderBadge.textContent = count;
                    pcHeaderBadge.style.display = "inline-flex";
                }
                if (mobileBadge) {
                    mobileBadge.textContent = count;
                    mobileBadge.style.display = "inline-flex";
                }
                if (mobileBottomBadge) {
                    mobileBottomBadge.textContent = count;
                    mobileBottomBadge.style.display = "inline-flex";
                }
            } else {
                if (pcBadge) pcBadge.style.display = "none";
                if (pcHeaderBadge) pcHeaderBadge.style.display = "none";
                if (mobileBadge) mobileBadge.style.display = "none";
                if (mobileBottomBadge) mobileBottomBadge.style.display = "none";
            }
        };

        // Step 1. 로컬 쿠키 장바구니 개수로 1차 선제 렌더링
        const cookieName = role === "wholesale" ? "wholesale_cart" : "general_cart";
        const match = document.cookie.match(new RegExp('(^| )' + cookieName + '=([^;]+)'));
        let count = 0;
        if (match) {
            try {
                const cart = JSON.parse(decodeURIComponent(match[2]));
                count = Array.isArray(cart) ? cart.length : 0;
            } catch (e) {
                count = 0;
            }
        }
        setBadgeText(count);

        // Step 2. 백그라운드 비동기 통신을 통해 Realtime DB 최신본 패치 및 로컬 캐시/배지 갱신
        fetch("/api/user/cart/load")
            .then(res => res.json())
            .then(data => {
                if (data.status === "success" && Array.isArray(data.cart)) {
                    const latestCount = data.cart.length;
                    setBadgeText(latestCount);
                    // 로컬 쿠키 동기화
                    document.cookie = `${cookieName}=${encodeURIComponent(JSON.stringify(data.cart))}; path=/; max-age=2592000`;
                }
            })
            .catch(err => {
                console.error("실시간 장바구니 데이터 로드 실패:", err);
            });
    };

    // 1단계: 쿠키 값 기준으로 지연 없이 즉각 선제 렌더링
    const initialRole = getRoleFromCookie();
    renderQuickMenu(initialRole);
    window.updateGlobalCartBadge(initialRole);

    // 2단계: 백그라운드 세션 체크 및 불일치 시 UI 보정
    fetch("/api/user/status")
        .then(res => res.json())
        .then(data => {
            const verifiedRole = data.user_role || "guest";
            // 로컬 캐시와 실제 세션 등급이 다르면 정정 렌더링 수행
            if (verifiedRole !== initialRole) {
                // 쿠키 갱신 (유효기간 30일)
                document.cookie = `amuredo_role=${encodeURIComponent(verifiedRole)}; path=/; max-age=2592000`;
                renderQuickMenu(verifiedRole);
                window.updateGlobalCartBadge(verifiedRole);
            } else {
                // 평상시에도 실시간 DB 수량을 체크하여 쿠키/UI 반영
                window.updateGlobalCartBadge(verifiedRole);
            }
        })
        .catch(err => {
            console.error("로그인 상태 백그라운드 확인 오류:", err);
        });

    // 🏁 회원가입 완료 미니멀 팝업 모듈 (이모티콘/버튼 없이 1.5초 노출 후 메인페이지 자동 전환)
    const checkSignupSuccess = () => {
        const urlParams = new URLSearchParams(window.location.search);
        if (urlParams.get('signup') === 'success') {
            const oldModal = document.getElementById("globalSignupSuccessModal");
            if (oldModal) oldModal.remove();

            // 텍스트 정의 및 개행(\n) 반영
            const contentText = "아무래도 안경 회원가입이\n완료되었습니다.";

            // 기존 .ws-modal-overlay 의 display: none 속성이 영향을 주지 않도록 인라인 스타일을 통해 display: flex !important 와 absolute 레이아웃을 강력하게 강제합니다.
            const signupModalHTML = `
                <div id="globalSignupSuccessModal" class="amuredo-popup-overlay open" style="display: flex !important; opacity: 1; transition: opacity 0.4s ease;">
                    <div class="amuredo-popup-card">
                        <div class="amuredo-popup-title">회원가입 완료</div>
                        <div class="amuredo-popup-message" style="margin-bottom: 0 !important;">${contentText}</div>
                    </div>
                </div>
            `;
            document.body.insertAdjacentHTML("beforeend", signupModalHTML);

            // 1.5초(1500ms) 동안 띄운 후 페이드아웃 효과와 함께 메인페이지(/)로 자동 이동(switch)
            setTimeout(() => {
                const modal = document.getElementById("globalSignupSuccessModal");
                if (modal) {
                    modal.style.opacity = "0";
                    setTimeout(() => {
                        modal.remove();
                        // 🏁 현재 페이지가 이미 메인이면 페이지 리로드 없이 깔끔하게 URL 파라미터만 정리
                        if (window.location.pathname === "/") {
                            window.history.replaceState({}, document.title, "/");
                        } else {
                            window.location.href = "/"; // 메인 페이지로 이동하면서 URL 쿼리 파라미터 완전 정화
                        }
                    }, 400);
                } else {
                    window.location.href = "/";
                }
            }, 1500);
        }
    };
    checkSignupSuccess();
});
