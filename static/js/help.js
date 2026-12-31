(() => {
    const openBtn = document.getElementById("btn-open-help");
    const modal = document.getElementById("help-modal");
    const closeBtn = document.getElementById("btn-close-help");
    const gotItBtn = document.getElementById("btn-help-got-it");

    if (openBtn && modal) {
        function openModal() {
            modal.hidden = false;
            closeBtn?.focus();
        }

        function closeModal() {
            modal.hidden = true;
            openBtn.focus();
        }

        openBtn.addEventListener("click", openModal);
        closeBtn?.addEventListener("click", closeModal);
        gotItBtn?.addEventListener("click", closeModal);

        modal.addEventListener("click", (event) => {
            if (event.target === modal) {
                closeModal();
            }
        });

        document.addEventListener("keydown", (event) => {
            if (event.key === "Escape" && !modal.hidden) {
                event.preventDefault();
                closeModal();
            }
        });
    }

    // Click-to-enlarge lightbox for any .qr-image on the page
    const qrImages = document.querySelectorAll("img.qr-image");
    if (qrImages.length === 0) return;

    const i18n = window.SpotiI18n;
    const t = (key, fallback) => (i18n && typeof i18n.t === "function" ? i18n.t(key) : fallback);

    function applyQrHints() {
        const hint = t("host.qr_zoom_hint", "Click to enlarge QR code");
        qrImages.forEach((img) => {
            img.title = hint;
            img.setAttribute("aria-label", hint);
        });
    }
    applyQrHints();

    const qrModal = document.createElement("div");
    qrModal.id = "qr-zoom-modal";
    qrModal.className = "modal-backdrop";
    qrModal.setAttribute("role", "dialog");
    qrModal.setAttribute("aria-modal", "true");
    qrModal.setAttribute("aria-labelledby", "qr-zoom-title");
    qrModal.hidden = true;
    qrModal.innerHTML =
        '<div class="modal-dialog qr-zoom-dialog">' +
            '<div class="modal-header">' +
                '<h2 id="qr-zoom-title"></h2>' +
                '<button type="button" id="btn-close-qr-zoom" class="modal-close" aria-label="Close">&times;</button>' +
            "</div>" +
            '<div class="qr-zoom-body">' +
                '<img id="qr-zoom-img" class="qr-zoom-image" src="" alt="Enlarged QR code">' +
                '<div id="qr-zoom-code" class="qr-zoom-code" hidden></div>' +
                '<p id="qr-zoom-url" class="muted-text qr-zoom-url" hidden></p>' +
            "</div>" +
        "</div>";
    document.body.appendChild(qrModal);

    const qrCloseBtn = qrModal.querySelector("#btn-close-qr-zoom");
    const qrTitleEl = qrModal.querySelector("#qr-zoom-title");
    const qrImgEl = qrModal.querySelector("#qr-zoom-img");
    const qrCodeEl = qrModal.querySelector("#qr-zoom-code");
    const qrUrlEl = qrModal.querySelector("#qr-zoom-url");
    let lastTriggerEl = null;

    function openQrModal(triggerImg) {
        lastTriggerEl = triggerImg;
        qrTitleEl.textContent = t("host.qr_zoom_title", "Scan to Join");
        qrImgEl.src = triggerImg.currentSrc || triggerImg.src;
        qrImgEl.alt = triggerImg.alt || "QR code";

        const code = (
            triggerImg.dataset.roomCode ||
            document.body.dataset.roomCode ||
            document.body.dataset.initialRoom ||
            ""
        ).trim();
        if (code) {
            qrCodeEl.textContent = code;
            qrCodeEl.hidden = false;
        } else {
            qrCodeEl.hidden = true;
        }

        const joinUrl = (
            triggerImg.dataset.joinUrl ||
            document.querySelector(".copy-join-btn[data-join-url]")?.dataset.joinUrl ||
            ""
        ).trim();
        if (joinUrl) {
            qrUrlEl.textContent = joinUrl;
            qrUrlEl.hidden = false;
        } else {
            qrUrlEl.hidden = true;
        }

        qrModal.hidden = false;
        qrCloseBtn?.focus();
    }

    function closeQrModal() {
        qrModal.hidden = true;
        lastTriggerEl?.focus();
    }

    qrImages.forEach((img) => {
        img.addEventListener("click", () => openQrModal(img));
        img.addEventListener("keydown", (event) => {
            if (event.key === "Enter" || event.key === " ") {
                event.preventDefault();
                openQrModal(img);
            }
        });
    });

    qrCloseBtn?.addEventListener("click", closeQrModal);
    qrImgEl?.addEventListener("click", closeQrModal);
    qrModal.addEventListener("click", (event) => {
        if (event.target === qrModal) {
            closeQrModal();
        }
    });
    document.addEventListener("keydown", (event) => {
        if (event.key === "Escape" && !qrModal.hidden) {
            event.preventDefault();
            closeQrModal();
        }
    });

    if (i18n && typeof i18n.onChange === "function") {
        i18n.onChange(() => {
            applyQrHints();
            if (!qrModal.hidden) {
                qrTitleEl.textContent = t("host.qr_zoom_title", "Scan to Join");
            }
        });
    }
})();
