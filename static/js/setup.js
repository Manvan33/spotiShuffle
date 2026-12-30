(() => {
    const { t } = window.SpotiI18n;
    const container = document.getElementById("players-container");
    const addBtn = document.getElementById("btn-add-player");
    const form = document.getElementById("setup-form");
    const overlay = document.getElementById("loading-overlay");
    const statusEl = document.getElementById("loading-status");
    const detailEl = document.getElementById("loading-detail");
    const progressBar = document.getElementById("loading-progress-bar");
    const authLink = document.getElementById("loading-auth-link");
    const errorBanner = document.getElementById("setup-error");
    const optGuessOwner = document.getElementById("opt-guess-owner");
    const optGuessSong = document.getElementById("opt-guess-song");
    const songModePanel = document.getElementById("song-mode-panel");

    function syncSongModePanel() {
        if (songModePanel && optGuessSong) {
            songModePanel.hidden = !optGuessSong.checked;
        }
    }

    optGuessSong?.addEventListener("change", syncSongModePanel);
    syncSongModePanel();

    let pollTimer = null;

    function showError(message) {
        if (!errorBanner) return;
        errorBanner.textContent = message;
        errorBanner.hidden = false;
    }

    function hideError() {
        if (!errorBanner) return;
        errorBanner.hidden = true;
        errorBanner.textContent = "";
    }

    function setProgress(percent, step, detail, authUrl = null) {
        if (progressBar) progressBar.style.width = `${Math.max(0, Math.min(100, percent))}%`;
        if (statusEl && step) statusEl.textContent = step;
        if (detailEl) detailEl.textContent = detail || "";
        if (authLink) {
            if (authUrl) {
                authLink.href = authUrl;
                authLink.hidden = false;
            } else {
                authLink.hidden = true;
            }
        }
    }

    function createPlayerRow(name = "", link = "") {
        const row = document.createElement("div");
        row.className = "player-row";

        const nameInput = document.createElement("input");
        nameInput.type = "text";
        nameInput.name = "player_name";
        nameInput.placeholder = t("setup.player_placeholder");
        nameInput.setAttribute("data-i18n-placeholder", "setup.player_placeholder");
        nameInput.value = name;

        const linkInput = document.createElement("input");
        linkInput.type = "url";
        linkInput.name = "playlist_link";
        linkInput.placeholder = t("setup.playlist_placeholder");
        linkInput.setAttribute("data-i18n-placeholder", "setup.playlist_placeholder");
        linkInput.value = link;

        const removeBtn = document.createElement("button");
        removeBtn.type = "button";
        removeBtn.className = "danger-icon";
        removeBtn.title = "Remove player";
        removeBtn.setAttribute("aria-label", "Remove player");
        removeBtn.textContent = "×";

        row.append(nameInput, linkInput, removeBtn);
        return row;
    }

    function collectPlayers() {
        const rows = container.querySelectorAll(".player-row");
        const players = [];
        for (const row of rows) {
            const name = row.querySelector('input[name="player_name"]')?.value.trim() || "";
            const link = row.querySelector('input[name="playlist_link"]')?.value.trim() || "";
            if (name && link) {
                players.push({ name, link });
            }
        }
        return players;
    }

    function stopPolling() {
        if (pollTimer) {
            clearInterval(pollTimer);
            pollTimer = null;
        }
    }

    async function pollProgress() {
        try {
            const res = await fetch("/api/setup/progress");
            const data = await res.json();

            setProgress(
                data.percent || 0,
                data.step || "Loading Playlists...",
                data.detail || "",
                data.auth_url || null
            );

            if (data.status === "done") {
                stopPolling();
                window.location.href = "/game";
            } else if (data.status === "error") {
                stopPolling();
                overlay.classList.remove("visible");
                showError(data.error || "Could not load playlists.");
            }
        } catch (err) {
            console.error("Setup progress polling error:", err);
        }
    }

    addBtn.addEventListener("click", () => {
        container.appendChild(createPlayerRow());
    });

    container.addEventListener("click", (event) => {
        const btn = event.target.closest(".danger-icon");
        if (!btn) return;
        const rows = container.querySelectorAll(".player-row");
        if (rows.length > 1) {
            btn.closest(".player-row").remove();
        }
    });

    form.addEventListener("submit", async (event) => {
        event.preventDefault();
        hideError();

        const players = collectPlayers();
        if (players.length === 0) {
            showError(t("setup.err_no_player"));
            return;
        }

        const guessOwner = optGuessOwner ? optGuessOwner.checked : true;
        const guessSong = optGuessSong ? optGuessSong.checked : false;
        const selectedSongMode =
            form.querySelector('input[name="song_mode"]:checked')?.value || "title_only";
        if (!guessOwner && !guessSong) {
            showError(t("setup.err_no_mode"));
            return;
        }

        setProgress(5, t("setup.starting"), t("setup.preparing", { n: players.length }));
        overlay.classList.add("visible");

        try {
            const res = await fetch("/api/setup/start", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    players,
                    guess_owner: guessOwner,
                    guess_song: guessSong,
                    song_mode: selectedSongMode,
                }),
            });
            const data = await res.json();

            if (!res.ok) {
                overlay.classList.remove("visible");
                showError(data.error || "Could not start setup.");
                return;
            }

            stopPolling();
            pollTimer = setInterval(pollProgress, 300);
            pollProgress();
        } catch (err) {
            console.error("Setup start error:", err);
            overlay.classList.remove("visible");
            showError("Failed to contact server.");
        }
    });
})();
