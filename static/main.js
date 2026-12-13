// HTML 문서 전체 로딩(DOM 인식) 후 스크립트 실행
document.addEventListener("DOMContentLoaded", () => {

    /* ====================================================
       🏁 5. 피팅 서비스 리뷰(후기) 동적 로딩 및 렌더링 로직
       ==================================================== */
    const reviewsContainer = document.getElementById("reviewsContainer");

    function loadReviews() {
        if (!reviewsContainer) return; // index.html이 아닐 경우 리턴

        fetch("/api/payment/fitting_reviews?limit=30")
            .then(response => response.json())
            .then(data => {
                if (data.status === "success" && data.reviews) {
                    renderReviews(data.reviews);
                    setupSliderLogic();
                } else {
                    renderReviewsEmpty();
                }
            })
            .catch(error => {
                console.error("피팅 후기 로딩 실패:", error);
                renderReviewsEmpty();
            });
    }

    function renderReviews(reviews) {
        reviewsContainer.innerHTML = "";
        
        if (reviews.length === 0) {
            renderReviewsEmpty();
            return;
        }

        reviews.forEach(review => {
            const card = document.createElement("div");
            card.className = "review-card";

            // 별 아이콘 생성
            const starText = "★".repeat(review.rating) + "☆".repeat(5 - review.rating);

            // 날짜 포맷 (YYYY-MM-DD -> YY.MM.DD)
            let displayDate = "";
            if (review.reservedDate) {
                const parts = review.reservedDate.split("-");
                if (parts.length === 3) {
                    displayDate = `${parts[0].slice(-2)}.${parts[1]}.${parts[2]}`;
                } else {
                    displayDate = review.reservedDate;
                }
            }

            card.innerHTML = `
                <div class="review-header-info">
                    <span class="review-stars fs-sm">${starText}</span>
                    <span class="review-date fs-s">${displayDate} 피팅</span>
                </div>
                <p class="review-body fs-m">${escapeHTML(review.content || "")}</p>
                <div class="review-footer">
                    <span class="review-author fs-sm">${review.customerName} 고객님</span>
                    <span class="review-badge fs-s">피팅 후기</span>
                </div>
            `;
            reviewsContainer.appendChild(card);
        });
    }

    function setupSliderLogic() {
        const prevBtn = document.getElementById("reviewPrevBtn");
        const nextBtn = document.getElementById("reviewNextBtn");
        if (!prevBtn || !nextBtn) return;

        let currentIdx = 0;

        function updateSlider() {
            const cards = reviewsContainer.querySelectorAll(".review-card");
            const total = cards.length;
            if (total === 0) return;

            // 모든 카드의 3D 클래스 초기화
            cards.forEach(card => {
                card.classList.remove("active", "prev-card", "next-card");
            });

            if (total === 1) {
                cards[0].classList.add("active");
            } else if (total === 2) {
                cards[currentIdx].classList.add("active");
                const nextIdx = (currentIdx + 1) % total;
                cards[nextIdx].classList.add("next-card");
            } else {
                const prevIdx = (currentIdx - 1 + total) % total;
                const nextIdx = (currentIdx + 1) % total;

                cards[currentIdx].classList.add("active");
                cards[prevIdx].classList.add("prev-card");
                cards[nextIdx].classList.add("next-card");
            }
        }

        prevBtn.addEventListener("click", () => {
            const cards = reviewsContainer.querySelectorAll(".review-card");
            const total = cards.length;
            if (total <= 1) return;
            currentIdx = (currentIdx - 1 + total) % total;
            updateSlider();
        });

        nextBtn.addEventListener("click", () => {
            const cards = reviewsContainer.querySelectorAll(".review-card");
            const total = cards.length;
            if (total <= 1) return;
            currentIdx = (currentIdx + 1) % total;
            updateSlider();
        });

        updateSlider();
    }

    function renderReviewsEmpty() {
        if (reviewsContainer) {
            reviewsContainer.innerHTML = `
                <div style="grid-column: 1 / -1; text-align: center; padding: 40px 20px; background: rgba(255, 255, 255, 0.5); border-radius: 16px; border: 1px dashed #ddd; color: #888;">
                    <p style="font-weight: 700; margin-bottom: 5px;">등록된 피팅 후기가 없습니다.</p>
                    <p style="font-size: 0.9rem;">아무래도 안경의 첫 번째 피팅 후기 주인공이 되어보세요!</p>
                </div>
            `;
        }
    }

    function escapeHTML(str) {
        return str
            .replace(/&/g, "&amp;")
            .replace(/</g, "&lt;")
            .replace(/>/g, "&gt;")
            .replace(/"/g, "&quot;")
            .replace(/'/g, "&#039;");
    }

    // 리뷰 로드 실행
    loadReviews();

    /* ====================================================
       🏁 6. 메인 비디오 배너 반응형 로딩 및 순차 재생 로직
       ==================================================== */
    let currentEnv = null; // 'mo' 또는 'pc'
    let activeVideos = [];
    let activeVideoUrls = [];
    let resizeTimer = null;

    const setupResponsiveBanner = () => {
        const bannerCell = document.querySelector('.banner-cell');
        if (!bannerCell) return;

        const isMobileOrTablet = window.innerWidth <= 1024;
        const env = isMobileOrTablet ? 'mo' : 'pc';

        // 이미 동일한 환경의 비디오가 로딩 중이거나 로드된 경우 리턴 (불필요한 리로드 방지)
        if (currentEnv === env) return;
        currentEnv = env;

        // 비디오 컨테이너 초기화
        const videoContainer = bannerCell.querySelector('.video-container');
        if (!videoContainer) return;
        videoContainer.innerHTML = '';
        activeVideos = [];

        // 이미지 복구 (영상 로딩 중 이미지 보이기)
        const fallbackImg = bannerCell.querySelector('.banner-fallback-img');
        if (fallbackImg) {
            fallbackImg.style.opacity = '1';
            fallbackImg.style.display = 'block';
        }

        const suffix = env === 'mo' ? '_mo' : '_pc';
        activeVideoUrls = [
            `/static/img/00_bn01${suffix}.mp4`,
            `/static/img/00_bn02${suffix}.mp4`,
            `/static/img/00_bn03${suffix}.mp4`
        ];

        let loadedCount = 0;
        const totalVideos = activeVideoUrls.length;

        // 비디오가 모두 로딩(canplay)되었을 때 첫 비디오 재생 및 이미지 페이드아웃
        const onAllVideosLoaded = () => {
            // 이번에 로드된 환경이 여전히 현재 환경과 같은지 최종 확인
            if (currentEnv !== env) return;

            if (fallbackImg) {
                fallbackImg.style.opacity = '0';
                setTimeout(() => {
                    if (currentEnv === env) fallbackImg.style.display = 'none';
                }, 800); // transition 시간만큼 대기 후 숨김
            }
            playVideoSequence(0);
        };

        const playVideoSequence = (index) => {
            if (currentEnv !== env) return;

            activeVideos.forEach((v, idx) => {
                if (idx === index) {
                    v.style.display = 'block';
                    v.currentTime = 0;
                    v.play().catch(err => {
                        console.log("비디오 자동재생 시도 실패:", err);
                    });
                } else {
                    v.style.display = 'none';
                    v.pause();
                }
            });

            const activeVideo = activeVideos[index];
            if (activeVideo) {
                activeVideo.onended = () => {
                    const nextIndex = (index + 1) % totalVideos;
                    playVideoSequence(nextIndex);
                };
            }
        };

        activeVideoUrls.forEach((url, index) => {
            const video = document.createElement('video');
            video.src = url;
            video.muted = true;
            video.playsInline = true;
            video.autoplay = false;
            video.controls = false;
            video.style.display = 'none';
            video.style.width = '100%';
            video.style.height = '100%';
            video.style.objectFit = 'cover';

            // 00_bn03_pc / 00_bn03_mo 비디오는 상단 기준으로 맞춰 안경이 잘려 나가는 것을 방지
            if (index === 2) {
                video.style.objectPosition = 'top center';
            }

            const handleLoad = () => {
                if (video.dataset.loaded) return;
                video.dataset.loaded = 'true';
                loadedCount++;
                if (loadedCount === totalVideos) {
                    onAllVideosLoaded();
                }
            };

            // canplay 및 loadeddata 모두 등록하여 안전하게 확인
            video.addEventListener('canplay', handleLoad);
            video.addEventListener('loadeddata', handleLoad);

            videoContainer.appendChild(video);
            activeVideos.push(video);
            video.load();
        });
    };

    // 초기 실행
    setupResponsiveBanner();

    // 윈도우 리사이즈 이벤트 바인딩 (디바운스 적용하여 과도한 실행 차단)
    window.addEventListener("resize", () => {
        clearTimeout(resizeTimer);
        resizeTimer = setTimeout(() => {
            setupResponsiveBanner();
        }, 250);
    });

    /* ====================================================
       🏁 7. '안경의 새로운 시선, 안티오크' 환경별 스토리텔링 로직
       - PC(1025px 이상): 휠 스냅형 3단계 수평 -> 최종 3분할 수직 전환
       - 와이드모바일·모바일(1024px 이하): 스크롤 차단 없이 I -> II -> III 순차 페이드업(Fade-Up)
       ==================================================== */
    const setupAntiochScrollytelling = () => {
        const storySection = document.getElementById("antiochStorySection");
        if (!storySection) return;

        let scrollyCompleted = false;
        let currentStep = 0; // 0: 진입 전, 1: 1단계, 2: 2단계, 3: 3단계
        let isTransitioning = false;
        let staggerObserver = null;

        // [와이드모바일·모바일 (1024px 이하)] 스크롤 차단 없이 I -> II -> III 순차 페이드업 활성화
        const enableMobileStaggerMode = () => {
            cleanupPcListeners();
            storySection.classList.remove("scrolly-active");
            storySection.classList.add("scrolly-done", "scrolly-mobile-stagger");
            storySection.removeAttribute("data-step");
            storySection.removeAttribute("data-phase");

            const items = storySection.querySelectorAll(".antioch-story-col, .antioch-story-divider");
            if ("IntersectionObserver" in window) {
                if (staggerObserver) staggerObserver.disconnect();
                staggerObserver = new IntersectionObserver((entries, obs) => {
                    entries.forEach(entry => {
                        if (entry.isIntersecting) {
                            entry.target.classList.add("is-visible");
                            obs.unobserve(entry.target);
                        }
                    });
                }, { threshold: 0.15, rootMargin: "0px 0px -30px 0px" });

                items.forEach(el => staggerObserver.observe(el));
            } else {
                items.forEach(el => el.classList.add("is-visible"));
            }
        };

        // [PC (1025px 이상)] 섹션을 화면 중앙으로 부드럽게 맞춤
        const snapSectionToCenter = () => {
            const rect = storySection.getBoundingClientRect();
            const vh = window.innerHeight;
            const targetTop = window.scrollY + rect.top - Math.max(60, (vh - rect.height) / 2);
            window.scrollTo({
                top: Math.max(0, targetTop),
                behavior: "smooth"
            });
        };

        // [PC (1025px 이상)] 제자리에서 단계 전환 (현재 단계 Fade Out -> 다음 단계 Fade In)
        const transitionToStep = (nextStep) => {
            if (isTransitioning || scrollyCompleted) return;
            isTransitioning = true;

            if (currentStep === 0) {
                currentStep = nextStep;
                storySection.setAttribute("data-step", String(currentStep));
                storySection.setAttribute("data-phase", "in");
                setTimeout(() => {
                    isTransitioning = false;
                }, 550);
                return;
            }

            // 1) 현재 단계 페이드 아웃
            storySection.setAttribute("data-phase", "out");

            setTimeout(() => {
                if (nextStep <= 3) {
                    // 2) 다음 단계(1~3) 페이드 인
                    currentStep = nextStep;
                    storySection.setAttribute("data-step", String(currentStep));
                    storySection.setAttribute("data-phase", "in");

                    setTimeout(() => {
                        isTransitioning = false;
                    }, 500);
                } else {
                    // 3) 3단계 이후 최종 완료: 현재의 3분할 전체 UI 노출 (1회만 실행)
                    scrollyCompleted = true;
                    storySection.classList.remove("scrolly-active");
                    storySection.classList.add("scrolly-done");
                    storySection.removeAttribute("data-step");
                    storySection.removeAttribute("data-phase");
                    isTransitioning = false;

                    cleanupPcListeners();
                }
            }, 320);
        };

        // 섹션이 화면 유효 영역에 도달했는지 판별
        const isSectionInSnapZone = () => {
            const rect = storySection.getBoundingClientRect();
            const vh = window.innerHeight;
            const center = rect.top + rect.height / 2;
            return center >= vh * 0.22 && center <= vh * 0.78;
        };

        // PC 스크롤 진입 시 1단계 자동 활성화
        const onScroll = () => {
            if (scrollyCompleted || currentStep > 0) return;
            const rect = storySection.getBoundingClientRect();
            const vh = window.innerHeight;
            if (rect.top <= vh * 0.85 && rect.bottom >= vh * 0.15) {
                transitionToStep(1);
            }
        };

        // PC 마우스 휠 조작 감지 (1회 휠마다 1 -> 2 -> 3 -> 최종 3분할 UI)
        const onWheel = (e) => {
            if (scrollyCompleted) return;

            const rect = storySection.getBoundingClientRect();
            const vh = window.innerHeight;
            const approaching = e.deltaY > 0 && rect.top <= vh * 0.45 && rect.top >= -vh * 0.15;

            if (!isSectionInSnapZone() && !approaching) return;

            if (currentStep === 0 && e.deltaY > 0) {
                e.preventDefault();
                snapSectionToCenter();
                transitionToStep(1);
                return;
            }

            // 1단계에서 위로 스크롤할 때는 상단으로 자유롭게 이동 허용
            if (currentStep === 1 && e.deltaY < -10) {
                return;
            }

            // 섹션 내에 머무르는 동안 기본 스크롤 차단 후 제자리에서 단계 전환
            e.preventDefault();
            if (isTransitioning) return;
            if (Math.abs(e.deltaY) < 12) return;

            snapSectionToCenter();
            if (e.deltaY > 0) {
                transitionToStep(currentStep + 1);
            } else if (e.deltaY < 0 && currentStep > 1) {
                transitionToStep(currentStep - 1);
            }
        };

        const cleanupPcListeners = () => {
            window.removeEventListener("scroll", onScroll);
            window.removeEventListener("wheel", onWheel, { passive: false });
        };

        // 초기 해상도 분기 및 리사이즈 대응
        const mqMobile = window.matchMedia("(max-width: 1024px)");
        const handleViewportMode = (e) => {
            if (e.matches) {
                enableMobileStaggerMode();
            } else if (!scrollyCompleted) {
                if (staggerObserver) staggerObserver.disconnect();
                storySection.classList.remove("scrolly-done", "scrolly-mobile-stagger");
                storySection.classList.add("scrolly-active");
                currentStep = 0;
                isTransitioning = false;
                storySection.setAttribute("data-step", "1");
                storySection.setAttribute("data-phase", "out");
                window.addEventListener("scroll", onScroll, { passive: true });
                window.addEventListener("wheel", onWheel, { passive: false });
                onScroll();
            }
        };

        handleViewportMode(mqMobile);
        if (mqMobile.addEventListener) {
            mqMobile.addEventListener("change", handleViewportMode);
        }
    };

    setupAntiochScrollytelling();
});
