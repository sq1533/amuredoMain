document.addEventListener("DOMContentLoaded", () => {
    const contactForm = document.getElementById("contactForm");
    const emailInput = document.getElementById("email");
    const messageInput = document.getElementById("message");
    const imageInput = document.getElementById("images");
    const consentCheckbox = document.getElementById("consent");
    const submitBtn = document.getElementById("submitBtn");
    const filePreview = document.getElementById("filePreview");

    // [상태 관리] 현재 선택된 파일들을 담는 전용 배열
    let selectedFiles = [];

    // 1. 전송 버튼 제어 (체크박스 및 필수 입력값 기반)
    function updateSubmitBtnState() {
        const isEmailValid = emailInput.value.includes("@"); // 간단한 클라이언트 체크
        if (consentCheckbox.checked && isEmailValid && messageInput.value.trim().length > 0) {
            submitBtn.disabled = false;
        } else {
            submitBtn.disabled = true;
        }
    }

    consentCheckbox.addEventListener("change", updateSubmitBtnState);
    emailInput.addEventListener("input", updateSubmitBtnState);
    messageInput.addEventListener("input", updateSubmitBtnState);

    // 1-1. 문의는 로그인한 일반 고객만 작성할 수 있습니다. (비로그인/도매 계정은 안내 노출)
    const contactGate = document.getElementById("contactGate");
    const contactGateText = document.getElementById("contactGateText");
    const contactGateBtn = document.getElementById("contactGateBtn");
    let customerEmail = "";

    function showGate(message, showLoginButton) {
        contactForm.style.display = "none";
        contactGate.style.display = "block";
        contactGateText.textContent = message;
        contactGateBtn.style.display = showLoginButton ? "inline-block" : "none";
    }

    fetch("/api/user/status")
        .then(res => res.json())
        .then(data => {
            if (data.user_role === "general" && data.user_email) {
                customerEmail = data.user_email;
                emailInput.value = customerEmail;
                contactGate.style.display = "none";
                contactForm.style.display = "block";
                updateSubmitBtnState();
                return;
            }
            if (data.user_role === "wholesale") {
                showGate("문의하기는 일반 고객만 이용할 수 있습니다.", false);
            } else {
                showGate("문의하기는 로그인한 고객만 이용할 수 있습니다.", true);
            }
        })
        .catch(err => {
            console.error("로그인 상태 로드 실패:", err);
            showGate("로그인 상태를 확인하지 못했습니다. 잠시 후 다시 시도해 주세요.", true);
        });

    // 2. 파일명 리스트 렌더링 함수 (단순 파일명 표시 버전)
    function renderPreviews() {
        filePreview.innerHTML = ""; // 기존 UI 초기화

        selectedFiles.forEach((file, index) => {
            const itemWrap = document.createElement("div");
            itemWrap.className = "file-info-item";

            const nameSpan = document.createElement("span");
            nameSpan.className = "file-name";
            nameSpan.textContent = file.name;

            const removeBtn = document.createElement("button");
            removeBtn.type = "button";
            removeBtn.className = "btn-remove-file";
            removeBtn.setAttribute("data-index", index);
            removeBtn.setAttribute("aria-label", `${file.name} 첨부 취소`);
            removeBtn.textContent = "✕";
            removeBtn.addEventListener("click", () => {
                removeFile(index);
            });

            itemWrap.appendChild(nameSpan);
            itemWrap.appendChild(removeBtn);
            filePreview.appendChild(itemWrap);
        });
    }

    // 3. 파일 개별 삭제 로직
    function removeFile(index) {
        selectedFiles.splice(index, 1); // 배열에서 해당 인덱스 제거
        renderPreviews(); // 다시 그리기
    }

    // 4. 이미지 파일 추가 이벤트 (전송 전 브라우저에서 리사이즈/압축)
    const MAX_FILE_COUNT = 5;
    const MAX_RAW_SIZE = 20 * 1024 * 1024;   // 원본 허용 최대 20MB
    const MAX_UPLOAD_SIZE = 2 * 1024 * 1024; // 압축 후 서버 전송 한도 2MB
    const MAX_DIMENSION = 1280;
    const JPEG_QUALITY = 0.8;

    async function compressImage(file) {
        const isJpeg = /jpe?g$/i.test(file.name);
        if (isJpeg && file.size <= 500 * 1024) return file;

        try {
            const bitmap = await createImageBitmap(file);
            const scale = Math.min(1, MAX_DIMENSION / Math.max(bitmap.width, bitmap.height));
            const width = Math.max(1, Math.round(bitmap.width * scale));
            const height = Math.max(1, Math.round(bitmap.height * scale));

            const canvas = document.createElement("canvas");
            canvas.width = width;
            canvas.height = height;
            const ctx = canvas.getContext("2d");
            ctx.fillStyle = "#ffffff"; // 투명 PNG를 JPEG로 변환할 때 검게 나오지 않도록 흰색 배경
            ctx.fillRect(0, 0, width, height);
            ctx.drawImage(bitmap, 0, 0, width, height);
            if (bitmap.close) bitmap.close();

            const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", JPEG_QUALITY));
            if (!blob || blob.size >= file.size) return file;

            const outputName = `${file.name.replace(/\.[^.]+$/, "")}.jpg`;
            return new File([blob], outputName, { type: "image/jpeg", lastModified: Date.now() });
        } catch (error) {
            console.warn("이미지 압축 실패, 원본을 그대로 사용합니다:", error);
            return file;
        }
    }

    imageInput.addEventListener("change", async (e) => {
        const newFiles = Array.from(e.target.files);
        const allowedExtensions = ["jpg", "jpeg", "png", "webp"];

        for (const file of newFiles) {
            // 5장 제한 체크
            if (selectedFiles.length >= MAX_FILE_COUNT) {
                alert("이미지는 최대 5개까지만 첨부할 수 있습니다.");
                break;
            }

            // 확장자 및 원본 크기 검사
            const ext = file.name.split(".").pop().toLowerCase();
            if (!allowedExtensions.includes(ext)) {
                alert(`허용되지 않은 파일 형식입니다: ${file.name}`);
                continue;
            }
            if (file.size > MAX_RAW_SIZE) {
                alert(`파일 크기가 20MB를 초과합니다: ${file.name}`);
                continue;
            }

            const compressed = await compressImage(file);
            if (compressed.size > MAX_UPLOAD_SIZE) {
                alert(`이미지를 압축했지만 2MB를 초과합니다: ${file.name}`);
                continue;
            }

            selectedFiles.push(compressed);
        }

        renderPreviews();
        imageInput.value = ""; // 동일 파일 다시 올리기 가능하도록 인풋 리셋
    });

    // 5. 폼 전송 처리 (보내기 클릭 -> 문의 접수 중 안내 팝업 -> 접수 완료 -> 전송 완료 팝업)
    contactForm.addEventListener("submit", async (e) => {
        e.preventDefault();

        // 중복 전송 방지 및 버튼 비활성화
        submitBtn.disabled = true;
        const originalText = submitBtn.innerText;
        submitBtn.innerText = "전송 중...";

        // 1단계: 보내기 클릭 즉시 '문의 전송 중' 안내 팝업 노출
        if (window.showAmuredoLoadingPopup) {
            window.showAmuredoLoadingPopup(
                "문의 내용을 전송하고 있습니다.\n잠시만 기다려 주세요.",
                "문의 전송 중"
            );
        }

        const formData = new FormData();
        formData.append("email", emailInput.value);
        formData.append("message", messageInput.value);
        formData.append("consent", consentCheckbox.checked);

        // [핵심] selectedFiles 배열에 담긴 실제 파일을 FormData에 추가
        selectedFiles.forEach(file => {
            formData.append("images", file);
        });

        try {
            const response = await fetch("/api/contact", {
                method: "POST",
                body: formData
            });

            const result = await response.json();

            // 2단계: 문의 접수 완료 후 '전송 완료' 팝업으로 전환
            if (result.status === "success") {
                contactForm.reset();
                emailInput.value = customerEmail; // reset으로 지워진 계정 이메일 복원
                selectedFiles = []; // 상태 초기화
                renderPreviews();
                updateSubmitBtnState();
                window.showAmuredoAlert(
                    "문의가 성공적으로 전달되었습니다.\n감사합니다.",
                    "문의 전송 완료"
                );
            } else {
                window.showAmuredoAlert(`전송 실패: ${result.message}`, "문의 전송 실패");
                submitBtn.disabled = false;
            }
        } catch (error) {
            console.error("Error submitting form:", error);
            window.showAmuredoAlert(
                "서버 통신 중 오류가 발생했습니다.\n잠시 후 다시 시도해 주세요.",
                "문의 전송 실패"
            );
            submitBtn.disabled = false;
        } finally {
            submitBtn.innerText = originalText;
        }
    });
});
