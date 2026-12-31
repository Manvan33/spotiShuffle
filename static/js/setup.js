(() => {
    const { t, icon, onChange } = window.SpotiI18n;
    const container = document.getElementById("players-container");
    const playersCountPill = document.getElementById("players-count-pill");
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
    // const songModePanel = document.getElementById("song-mode-panel");
    const songsPerPlayerInput = document.getElementById("input-songs-per-player");
    const btnTracksDec = document.getElementById("btn-tracks-dec");
    const btnTracksInc = document.getElementById("btn-tracks-inc");
    const presetPills = document.querySelectorAll(".preset-pill[data-tracks]");
    const lobbyPlayersList = document.getElementById("lobby-players-list");
    const lobbyEmptyHint = document.getElementById("lobby-empty-hint");
    const btnCopyLobby = document.getElementById("btn-copy-lobby");

    let lobbyPlayers = [];

    // function syncSongModePanel() {
    //     if (songModePanel && optGuessSong) {
    //         songModePanel.hidden = !optGuessSong.checked;
    //     }
    // }

    function syncRowNumbers() {
        const rows = container.querySelectorAll(".player-row");
        rows.forEach((row, idx) => {
            const numEl = row.querySelector(".player-row-num");
            if (numEl) numEl.textContent = String(idx + 1);
        });
        if (playersCountPill) {
            playersCountPill.textContent = t("setup.players_count", { n: rows.length });
        }
    }

    function syncTrackPresets() {
        if (!songsPerPlayerInput) return;
        const val = parseInt(songsPerPlayerInput.value, 10);
        presetPills.forEach((pill) => {
            const target = parseInt(pill.dataset.tracks, 10);
            pill.classList.toggle("active", !Number.isNaN(val) && val === target);
        });
    }

    function setTracksValue(nextVal) {
        if (!songsPerPlayerInput) return;
        const clamped = Math.max(0, Math.min(500, nextVal));
        songsPerPlayerInput.value = String(clamped);
        syncTrackPresets();
    }

    // optGuessSong?.addEventListener("change", syncSongModePanel);
    // syncSongModePanel();
    syncRowNumbers();
    syncTrackPresets();

    btnTracksDec?.addEventListener("click", () => {
        const cur = parseInt(songsPerPlayerInput.value, 10) || 0;
        setTracksValue(cur <= 1 ? 0 : cur - 1);
    });

    btnTracksInc?.addEventListener("click", () => {
        const cur = parseInt(songsPerPlayerInput.value, 10) || 0;
        setTracksValue(cur + 1);
    });

    songsPerPlayerInput?.addEventListener("input", syncTrackPresets);

    presetPills.forEach((pill) => {
        pill.addEventListener("click", () => {
            setTracksValue(parseInt(pill.dataset.tracks, 10) || 0);
        });
    });

    let pollTimer = null;

    function renderLobbyPlayers() {
        if (!lobbyPlayersList || !lobbyEmptyHint) return;
        lobbyPlayersList.innerHTML = "";
        lobbyEmptyHint.hidden = lobbyPlayers.length > 0;

        for (const p of lobbyPlayers) {
            const row = document.createElement("div");
            row.className = "lobby-player-row";

            const info = document.createElement("div");
            info.className = "lobby-player-info";

            const dot = document.createElement("span");
            dot.className = "status-dot online";

            const nameEl = document.createElement("strong");
            nameEl.textContent = p.name;

            const sourceBadge = document.createElement("span");
            sourceBadge.className = "lobby-source-badge";
            sourceBadge.textContent = p.source_label || p.source_type;

            info.append(dot, nameEl, sourceBadge);

            const removeBtn = document.createElement("button");
            removeBtn.type = "button";
            removeBtn.className = "icon-remove-btn";
            removeBtn.title = "Remove player";
            removeBtn.innerHTML = icon("x");
            removeBtn.addEventListener("click", async () => {
                try {
                    const res = await fetch(`/api/lobby/player/${encodeURIComponent(p.name)}`, {
                        method: "DELETE",
                    });
                    const data = await res.json();
                    if (Array.isArray(data.lobby_players)) {
                        lobbyPlayers = data.lobby_players;
                        renderLobbyPlayers();
                    }
                } catch (err) {
                    console.error("Failed to remove lobby player:", err);
                }
            });

            row.append(info, removeBtn);
            lobbyPlayersList.appendChild(row);
        }
    }

    async function pollLobby() {
        try {
            const res = await fetch("/api/lobby/state");
            if (!res.ok) return;
            const data = await res.json();
            if (Array.isArray(data.lobby_players)) {
                lobbyPlayers = data.lobby_players;
                renderLobbyPlayers();
            }
        } catch {
            // Ignore transient polling errors
        }
    }

    btnCopyLobby?.addEventListener("click", async () => {
        const url = btnCopyLobby.dataset.joinUrl;
        if (!url) return;
        const label = btnCopyLobby.querySelector("span");
        try {
            await navigator.clipboard.writeText(url);
            if (label) {
                label.textContent = t("host.copied");
                setTimeout(() => {
                    label.textContent = t("host.copy_link");
                }, 1800);
            }
        } catch {
            showError(url);
        }
    });

    pollLobby();
    setInterval(pollLobby, 2000);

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

        const num = document.createElement("span");
        num.className = "player-row-num";

        const nameInput = document.createElement("input");
        nameInput.type = "text";
        nameInput.className = "input-name";
        nameInput.name = "player_name";
        nameInput.placeholder = t("setup.player_placeholder");
        nameInput.setAttribute("data-i18n-placeholder", "setup.player_placeholder");
        nameInput.value = name;

        const linkInput = document.createElement("input");
        linkInput.type = "url";
        linkInput.className = "input-link";
        linkInput.name = "playlist_link";
        linkInput.placeholder = t("setup.playlist_placeholder");
        linkInput.setAttribute("data-i18n-placeholder", "setup.playlist_placeholder");
        linkInput.value = link;

        const removeBtn = document.createElement("button");
        removeBtn.type = "button";
        removeBtn.className = "icon-remove-btn";
        removeBtn.title = "Remove player";
        removeBtn.setAttribute("aria-label", "Remove player");
        removeBtn.innerHTML = icon("x");

        row.append(num, nameInput, linkInput, removeBtn);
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
                data.step || t("setup.loading"),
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
        const row = createPlayerRow();
        container.appendChild(row);
        syncRowNumbers();
        row.querySelector(".input-name")?.focus();
    });

    container.addEventListener("click", (event) => {
        const btn = event.target.closest(".icon-remove-btn");
        if (!btn) return;
        const rows = container.querySelectorAll(".player-row");
        if (rows.length > 1) {
            btn.closest(".player-row").remove();
            syncRowNumbers();
        }
    });

    onChange(() => {
        syncRowNumbers();
    });

    form.addEventListener("submit", async (event) => {
        event.preventDefault();
        hideError();

        const players = collectPlayers();
        const totalPlayers = players.length + lobbyPlayers.length;
        if (totalPlayers === 0) {
            showError(t("setup.err_no_player"));
            return;
        }

        const guessOwner = optGuessOwner ? optGuessOwner.checked : true;
        const guessSong = optGuessSong ? optGuessSong.checked : false;
        // Other song_mode options disabled for now; always use Title + Artist (separate):
        // const selectedSongMode =
        //     form.querySelector('input[name="song_mode"]:checked')?.value || "both_separate";
        const selectedSongMode = "both_separate";
        if (!guessOwner && !guessSong) {
            showError(t("setup.err_no_mode"));
            return;
        }

        const rawLimit = parseInt(songsPerPlayerInput?.value ?? "15", 10);
        const songsPerPlayer = Number.isNaN(rawLimit) ? 15 : Math.max(0, rawLimit);

        setProgress(5, t("setup.starting"), t("setup.preparing", { n: totalPlayers }));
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
                    songs_per_player: songsPerPlayer,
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
