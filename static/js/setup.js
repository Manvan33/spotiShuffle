(() => {
    const { t, icon, onChange } = window.SpotiI18n;

    const PLAYER_SESSION_KEY = "songsroulette_player_session";
    const roomCode = (
        document.body.dataset.roomCode ||
        document.getElementById("lobby-room-code")?.textContent ||
        ""
    ).trim().toUpperCase();

    const form = document.getElementById("setup-form");
    const overlay = document.getElementById("loading-overlay");
    const statusEl = document.getElementById("loading-status");
    const detailEl = document.getElementById("loading-detail");
    const progressBar = document.getElementById("loading-progress-bar");
    const authLink = document.getElementById("loading-auth-link");
    const errorBanner = document.getElementById("setup-error");
    const optGuessOwner = document.getElementById("opt-guess-owner");
    const optGuessSong = document.getElementById("opt-guess-song");
    const songsPerPlayerInput = document.getElementById("input-songs-per-player");
    const btnTracksDec = document.getElementById("btn-tracks-dec");
    const btnTracksInc = document.getElementById("btn-tracks-inc");
    const presetPills = document.querySelectorAll(".preset-pill[data-tracks]");
    const playersCountPill = document.getElementById("players-count-pill");
    const lobbyPlayersList = document.getElementById("lobby-players-list");
    const lobbyEmptyHint = document.getElementById("lobby-empty-hint");
    const btnCopyLobby = document.getElementById("btn-copy-lobby");

    // Host Spotify & self-join elements
    const hostSpotifyStatusPill = document.getElementById("host-spotify-status-pill");
    const hostSpotifyDisconnected = document.getElementById("host-spotify-disconnected");
    const hostSpotifyConnected = document.getElementById("host-spotify-connected");
    const hostSpotifyName = document.getElementById("host-spotify-name");
    const btnHostSpotifyDisconnect = document.getElementById("btn-host-spotify-disconnect");
    const hostDeviceText = document.getElementById("host-device-text");
    const btnRefreshHostDevices = document.getElementById("btn-refresh-host-devices");
    const hostJoinedBar = document.getElementById("host-joined-bar");
    const hostJoinedSummary = document.getElementById("host-joined-summary");
    const btnHostEditSelf = document.getElementById("btn-host-edit-self");
    const hostSelfForm = document.getElementById("host-self-form");
    const hostNameInput = document.getElementById("host-name-input");
    const hostMethodTabs = document.getElementById("host-method-tabs");
    const hostSpotifyPanel = document.getElementById("host-spotify-panel");
    const hostSpotifyNeedLogin = document.getElementById("host-spotify-need-login");
    const hostSpotifySources = document.getElementById("host-spotify-sources");
    const hostSourceChips = document.getElementById("host-source-chips");
    const hostPlaylistPicker = document.getElementById("host-playlist-picker");
    const hostPlaylistSelect = document.getElementById("host-playlist-select");
    const hostSpotifyGenNote = document.getElementById("host-spotify-gen-note");
    const hostLinkPanel = document.getElementById("host-link-panel");
    const hostUrlInput = document.getElementById("host-url-input");
    const btnHostJoinSubmit = document.getElementById("btn-host-join-submit");
    const btnHostJoinLabel = document.getElementById("btn-host-join-label");

    let lobbyPlayers = [];
    let lastLobbySnapshot = null;
    let pollTimer = null;

    let isHostSpotifyConnected = false;
    let hostSpotifyDisplayName = "";
    let hostDevices = [];
    let hostActiveDevice = null;
    let selectedHostMethod = "spotify";
    let lastHostSpotifySource = "liked_songs";
    let selectedHostSource = "liked_songs";

    let hostPlayerName = null;
    let hostPlayerToken = null;
    let hostSourceLabel = "";
    let isEditingHostSelf = false;

    function loadSavedHostSession() {
        try {
            const parsed = JSON.parse(localStorage.getItem(PLAYER_SESSION_KEY) || "null");
            if (parsed && parsed.room === roomCode && parsed.player && parsed.token) {
                return parsed;
            }
        } catch {
            // Ignore storage errors
        }
        return null;
    }

    function saveHostSession(player, token) {
        try {
            localStorage.setItem(
                PLAYER_SESSION_KEY,
                JSON.stringify({ room: roomCode, player, token })
            );
        } catch {
            // Ignore storage errors
        }
    }

    function clearHostSession() {
        try {
            const saved = loadSavedHostSession();
            if (saved) localStorage.removeItem(PLAYER_SESSION_KEY);
        } catch {
            // Ignore
        }
    }

    const savedSession = loadSavedHostSession();
    if (savedSession) {
        hostPlayerName = savedSession.player;
        hostPlayerToken = savedSession.token;
        if (hostNameInput && !hostNameInput.value.trim()) {
            hostNameInput.value = savedSession.player;
        }
    }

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

    function syncCountPill() {
        if (playersCountPill) {
            playersCountPill.textContent = t("setup.players_count", { n: lobbyPlayers.length });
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

    function updateHostSpotifyGenNote() {
        if (!hostSpotifyGenNote || !hostPlaylistSelect) return;
        if (selectedHostSource !== "spotify_playlist") {
            hostSpotifyGenNote.hidden = true;
            return;
        }
        const opt = hostPlaylistSelect.selectedOptions[0];
        hostSpotifyGenNote.hidden = !(opt && opt.dataset.spotifyGenerated === "true");
    }

    function selectHostSource(sourceType) {
        selectedHostSource = sourceType;
        if (sourceType !== "playlist_url") {
            lastHostSpotifySource = sourceType;
        }
        hostSourceChips?.querySelectorAll(".source-chip").forEach((chip) => {
            chip.classList.toggle("active", chip.dataset.source === sourceType);
        });
        if (hostPlaylistPicker) {
            hostPlaylistPicker.hidden = !(
                isHostSpotifyConnected && sourceType === "spotify_playlist"
            );
        }
        updateHostSpotifyGenNote();
    }

    function selectHostMethod(method) {
        selectedHostMethod = method === "link" ? "link" : "spotify";
        hostMethodTabs?.querySelectorAll(".lobby-method-tab").forEach((tab) => {
            const active = tab.dataset.method === selectedHostMethod;
            tab.classList.toggle("active", active);
            tab.setAttribute("aria-selected", String(active));
        });
        if (hostSpotifyPanel) hostSpotifyPanel.hidden = selectedHostMethod !== "spotify";
        if (hostLinkPanel) hostLinkPanel.hidden = selectedHostMethod !== "link";

        if (selectedHostMethod === "link") {
            selectHostSource("playlist_url");
            if (btnHostJoinSubmit) btnHostJoinSubmit.hidden = false;
        } else if (isHostSpotifyConnected) {
            selectHostSource(lastHostSpotifySource || "liked_songs");
            if (btnHostJoinSubmit) btnHostJoinSubmit.hidden = false;
        } else {
            if (btnHostJoinSubmit) btnHostJoinSubmit.hidden = true;
        }
    }

    function syncHostDeviceText() {
        if (!hostDeviceText) return;
        if (hostActiveDevice && hostActiveDevice.name) {
            hostDeviceText.textContent = t("setup.host_device_active", {
                name: hostActiveDevice.name,
            });
        } else if (hostDevices.length > 0 && hostDevices[0].name) {
            hostDeviceText.textContent = t("setup.host_device_ready", {
                name: hostDevices[0].name,
            });
        } else {
            hostDeviceText.textContent = t("setup.host_device_none");
        }
    }

    function syncHostJoinedUI() {
        const hostEntry = hostPlayerName
            ? lobbyPlayers.find((p) => p.name === hostPlayerName)
            : null;
        const isJoined = Boolean(hostEntry);

        if (isJoined) {
            hostSourceLabel = hostEntry.source_label || hostEntry.source_type;
        }

        if (hostJoinedBar) hostJoinedBar.hidden = !isJoined;
        if (hostJoinedSummary && isJoined) {
            hostJoinedSummary.textContent = t("setup.host_joined_as", {
                name: hostPlayerName,
                source: hostSourceLabel,
            });
        }
        if (hostSelfForm) {
            hostSelfForm.hidden = isJoined && !isEditingHostSelf;
        }
        if (btnHostJoinLabel) {
            btnHostJoinLabel.textContent = t(
                isJoined ? "setup.host_update_me" : "setup.host_add_me"
            );
        }
    }

    function syncHostSpotifyUI(data = null) {
        isHostSpotifyConnected = Boolean(data && data.connected);
        hostSpotifyDisplayName = isHostSpotifyConnected
            ? String(data.display_name || "Spotify")
            : "";
        hostDevices = (data && Array.isArray(data.devices)) ? data.devices : [];
        hostActiveDevice = (data && data.active_device) || null;
        const playlists = (data && Array.isArray(data.playlists)) ? data.playlists : [];

        if (hostSpotifyStatusPill) {
            hostSpotifyStatusPill.textContent = t(
                isHostSpotifyConnected ? "setup.host_connected" : "setup.host_not_connected"
            );
            hostSpotifyStatusPill.classList.toggle("status-pill-ok", isHostSpotifyConnected);
        }
        if (hostSpotifyDisconnected) hostSpotifyDisconnected.hidden = isHostSpotifyConnected;
        if (hostSpotifyConnected) hostSpotifyConnected.hidden = !isHostSpotifyConnected;
        if (hostSpotifyName && isHostSpotifyConnected) {
            hostSpotifyName.textContent = t("lobby.connected_as", {
                name: hostSpotifyDisplayName,
            });
        }
        if (hostSpotifyNeedLogin) hostSpotifyNeedLogin.hidden = isHostSpotifyConnected;
        if (hostSpotifySources) hostSpotifySources.hidden = !isHostSpotifyConnected;

        if (isHostSpotifyConnected && hostNameInput && !hostNameInput.value.trim()) {
            hostNameInput.value = hostSpotifyDisplayName;
        }

        if (hostPlaylistSelect) {
            const prevVal = hostPlaylistSelect.value;
            hostPlaylistSelect.innerHTML = "";
            const placeholder = document.createElement("option");
            placeholder.value = "";
            placeholder.textContent = t("lobby.select_playlist");
            hostPlaylistSelect.appendChild(placeholder);

            for (const pl of playlists) {
                const opt = document.createElement("option");
                opt.value = pl.id;
                opt.textContent = `${pl.name} (${pl.tracks_total})`;
                opt.dataset.playlistName = pl.name;
                opt.dataset.spotifyGenerated = pl.is_spotify_generated ? "true" : "false";
                hostPlaylistSelect.appendChild(opt);
            }
            if (prevVal) hostPlaylistSelect.value = prevVal;
        }

        syncHostDeviceText();
        selectHostMethod(isHostSpotifyConnected ? selectedHostMethod : selectedHostMethod);
    }

    async function loadHostSpotifyStatus() {
        try {
            const res = await fetch("/api/host/spotify");
            const data = await res.json();
            syncHostSpotifyUI(data);
        } catch {
            syncHostSpotifyUI(null);
        }
    }

    function renderLobbyPlayers() {
        if (!lobbyPlayersList || !lobbyEmptyHint) return;
        lobbyPlayersList.innerHTML = "";
        const hasPlayers = lobbyPlayers.length > 0;
        lobbyPlayersList.hidden = !hasPlayers;
        lobbyEmptyHint.hidden = hasPlayers;

        lobbyPlayers.forEach((p, idx) => {
            const row = document.createElement("div");
            row.className = "player-row lobby-player-row";

            const num = document.createElement("span");
            num.className = "player-row-num";
            num.textContent = String(idx + 1);

            const main = document.createElement("div");
            main.className = "lobby-player-main";

            const info = document.createElement("div");
            info.className = "lobby-player-info";

            const dot = document.createElement("span");
            dot.className = "status-dot online";

            const nameEl = document.createElement("strong");
            nameEl.textContent = p.name;

            info.append(dot, nameEl);

            if (hostPlayerName && p.name === hostPlayerName) {
                const hostPill = document.createElement("span");
                hostPill.className = "host-tag-pill";
                hostPill.textContent = t("setup.host_badge");
                info.appendChild(hostPill);
            }

            const sourceBadge = document.createElement("span");
            sourceBadge.className = "lobby-source-badge";
            sourceBadge.textContent = p.source_label || p.source_type;

            main.append(info, sourceBadge);

            const removeBtn = document.createElement("button");
            removeBtn.type = "button";
            removeBtn.className = "icon-remove-btn";
            removeBtn.title = "Remove player";
            removeBtn.setAttribute("aria-label", `Remove ${p.name}`);
            removeBtn.innerHTML = icon("x");
            removeBtn.addEventListener("click", async () => {
                try {
                    const res = await fetch(`/api/lobby/player/${encodeURIComponent(p.name)}`, {
                        method: "DELETE",
                    });
                    const data = await res.json();
                    if (hostPlayerName && p.name === hostPlayerName) {
                        hostPlayerName = null;
                        hostPlayerToken = null;
                        isEditingHostSelf = false;
                        clearHostSession();
                    }
                    if (Array.isArray(data.lobby_players)) {
                        lobbyPlayers = data.lobby_players;
                        lastLobbySnapshot = JSON.stringify(lobbyPlayers);
                        renderLobbyPlayers();
                    }
                } catch (err) {
                    console.error("Failed to remove lobby player:", err);
                }
            });

            row.append(num, main, removeBtn);
            lobbyPlayersList.appendChild(row);
        });

        syncCountPill();
        syncHostJoinedUI();
    }

    async function pollLobby(force = false) {
        try {
            const res = await fetch("/api/lobby/state");
            if (!res.ok) return;
            const data = await res.json();
            if (Array.isArray(data.lobby_players)) {
                const snapshot = JSON.stringify(data.lobby_players);
                if (force || snapshot !== lastLobbySnapshot) {
                    lastLobbySnapshot = snapshot;
                    lobbyPlayers = data.lobby_players;
                    renderLobbyPlayers();
                }
            }
        } catch {
            // Ignore transient polling errors
        }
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

    // Event bindings
    syncCountPill();
    syncTrackPresets();
    selectHostMethod("spotify");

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

    hostMethodTabs?.addEventListener("click", (event) => {
        const tab = event.target.closest(".lobby-method-tab");
        if (!tab) return;
        hideError();
        selectHostMethod(tab.dataset.method);
    });

    hostSourceChips?.addEventListener("click", (event) => {
        const chip = event.target.closest(".source-chip");
        if (!chip) return;
        selectHostSource(chip.dataset.source);
    });

    hostPlaylistSelect?.addEventListener("change", updateHostSpotifyGenNote);

    btnRefreshHostDevices?.addEventListener("click", () => {
        loadHostSpotifyStatus();
    });

    btnHostSpotifyDisconnect?.addEventListener("click", async () => {
        await fetch("/api/host/spotify/logout", { method: "POST" }).catch(() => {});
        syncHostSpotifyUI(null);
    });

    btnHostEditSelf?.addEventListener("click", () => {
        isEditingHostSelf = true;
        if (hostNameInput && hostPlayerName) hostNameInput.value = hostPlayerName;
        syncHostJoinedUI();
    });

    btnHostJoinSubmit?.addEventListener("click", async () => {
        hideError();
        const name = hostNameInput?.value.trim() || "";
        if (!name) {
            showError(t("lobby.err_name"));
            return;
        }
        if (selectedHostMethod === "spotify" && !isHostSpotifyConnected) {
            showError(t("lobby.err_source"));
            return;
        }

        let sourceValue = "";
        let sourceLabel = "";
        if (selectedHostMethod === "link") {
            sourceValue = hostUrlInput?.value.trim() || "";
            if (!sourceValue) {
                showError(t("lobby.err_source"));
                return;
            }
            sourceLabel = "Spotify Playlist";
        } else if (selectedHostSource === "spotify_playlist") {
            const opt = hostPlaylistSelect?.selectedOptions[0];
            sourceValue = opt ? opt.value : "";
            if (!sourceValue) {
                showError(t("lobby.err_source"));
                return;
            }
            sourceLabel = opt.dataset.playlistName || "Spotify Playlist";
        } else {
            const labelMap = {
                liked_songs: t("lobby.src_liked"),
                top_short: t("lobby.src_top_short"),
                top_medium: t("lobby.src_top_medium"),
                top_long: t("lobby.src_top_long"),
            };
            sourceLabel = labelMap[selectedHostSource] || selectedHostSource;
        }

        btnHostJoinSubmit.disabled = true;
        try {
            const res = await fetch(`/api/room/${encodeURIComponent(roomCode)}/register`, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    name,
                    source_type: selectedHostMethod === "link" ? "playlist_url" : selectedHostSource,
                    source_value: sourceValue,
                    source_label: sourceLabel,
                    use_host_spotify: selectedHostMethod === "spotify",
                    spotify_user: hostSpotifyDisplayName,
                    token: hostPlayerToken,
                }),
            });
            const data = await res.json();
            if (!res.ok) {
                showError(data.error || "Could not add you to the lobby.");
                return;
            }
            hostPlayerName = data.player;
            hostPlayerToken = data.token;
            hostSourceLabel = data.source_label || sourceLabel;
            isEditingHostSelf = false;
            saveHostSession(hostPlayerName, hostPlayerToken);
            await pollLobby(true);
        } catch (err) {
            console.error("Host self-join error:", err);
            showError("Failed to contact server.");
        } finally {
            btnHostJoinSubmit.disabled = false;
        }
    });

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

    onChange(() => {
        syncCountPill();
        if (hostSpotifyStatusPill) {
            hostSpotifyStatusPill.textContent = t(
                isHostSpotifyConnected ? "setup.host_connected" : "setup.host_not_connected"
            );
        }
        if (hostSpotifyName && isHostSpotifyConnected) {
            hostSpotifyName.textContent = t("lobby.connected_as", {
                name: hostSpotifyDisplayName,
            });
        }
        syncHostDeviceText();
        renderLobbyPlayers();
    });

    form.addEventListener("submit", async (event) => {
        event.preventDefault();
        hideError();

        if (lobbyPlayers.length === 0) {
            showError(t("setup.err_no_player"));
            return;
        }

        const guessOwner = optGuessOwner ? optGuessOwner.checked : true;
        const guessSong = optGuessSong ? optGuessSong.checked : false;
        const selectedSongMode = "both_separate";
        if (!guessOwner && !guessSong) {
            showError(t("setup.err_no_mode"));
            return;
        }

        const rawLimit = parseInt(songsPerPlayerInput?.value ?? "15", 10);
        const songsPerPlayer = Number.isNaN(rawLimit) ? 15 : Math.max(0, rawLimit);

        setProgress(5, t("setup.starting"), t("setup.preparing", { n: lobbyPlayers.length }));
        overlay.classList.add("visible");

        try {
            const res = await fetch("/api/setup/start", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    players: [],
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

    loadHostSpotifyStatus();
    pollLobby(true);
    setInterval(() => pollLobby(false), 2000);
})();
