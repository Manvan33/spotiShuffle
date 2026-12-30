(() => {
    const openBtn = document.getElementById("btn-open-help");
    const modal = document.getElementById("help-modal");
    const closeBtn = document.getElementById("btn-close-help");
    const gotItBtn = document.getElementById("btn-help-got-it");

    if (!openBtn || !modal) return;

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
})();
