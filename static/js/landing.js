(() => {
    const form = document.getElementById("landing-join-form");
    const input = document.getElementById("landing-room-code");
    input?.addEventListener("input", () => {
        input.value = input.value.toUpperCase().replace(/[^A-Z0-9]/g, "");
    });
    form?.addEventListener("submit", (event) => {
        event.preventDefault();
        const code = (input?.value || "").trim().toUpperCase();
        window.location.href = code ? `/join/${encodeURIComponent(code)}` : "/join";
    });
})();
