(() => {
    const { t, icon, formatNumber, onChange } = window.SpotiI18n;

    const PLACEHOLDER_ART =
        "data:image/svg+xml;utf8," +
        encodeURIComponent(
            '<svg xmlns="http://www.w3.org/2000/svg" width="300" height="300" viewBox="0 0 300 300">' +
                '<rect width="300" height="300" fill="#181818"/>' +
                '<text x="50%" y="50%" fill="#535353" font-family="sans-serif" font-size="24" text-anchor="middle" dy=".35em">No Cover</text>' +
                "</svg>"
        );

    const STORAGE_KEY = "songsroulette_player_session";

    const initialRoom = (document.body.dataset.initialRoom || "").trim().toUpperCase();
    const isHostMode = document.body.dataset.hostMode === "true";
    let activeRoom = initialRoom;
    let playerToken = null;
    let playerName = null;
    let pollTimer = null;
    let pollIntervalMs = 2500;
    let eventSource = null;
    let lastStateEtag = null;
    let revealCountdownTimer = null;
    let revealDeadlineEpochMs = null;
    let revealTotalSeconds = 30;
    let lastGameId = null;
    const submittingVoteTypes = new Set();
    let lastRoundIndex = null;
    let lastState = null;
    let choicesExpandedAfterReveal = false;
    let lastAmbientArt = null;
    let lastAlbumArtSrc = null;
    let lastSongChoicesKey = null;
    let lastArtistChoicesKey = null;
    let lastOwnerChoicesKey = null;
    let lastLeaderboardKey = null;
    let lastSummaryKey = null;
    let lastFinishedKey = null;
    const ROUND_TRANSITION_MS = 1500;
    const SKIP_SWIPE_OUT_MS = 380;
    let roundTransitionUntil = 0;
    let roundTransitionTimer = null;
    let roundSwipeTimer = null;
    let trackProgressTimer = null;
    let trackProgressAnchor = null;
    let revealPhase = "idle"; // "idle" | "charge" | "showcase" | "flip2" | "done"
    let revealPhaseTimers = [];
    let seenUnrevealedRoundIndex = null;
    let scoreCounterRaf = null;
    const likedTrackUris = new Set();

    function clearRevealSequence() {
        revealPhaseTimers.forEach(clearTimeout);
        revealPhaseTimers = [];
        if (scoreCounterRaf) {
            cancelAnimationFrame(scoreCounterRaf);
            scoreCounterRaf = null;
        }
        revealPhase = "idle";
        els.playScreen?.classList.remove("deck-charge", "deck-flip-in", "deck-flip-out", "play-screen-pulse");
    }

    function animateScoreHeadline(el, targetPts) {
        if (!el || targetPts <= 0) return;
        if (scoreCounterRaf) cancelAnimationFrame(scoreCounterRaf);
        const start = performance.now();
        const dur = 680;
        const ptsLabel = t("play.pts");
        const step = (now) => {
            const p = Math.min(1, (now - start) / dur);
            const eased = 1 - Math.pow(1 - p, 3);
            const val = Math.round(targetPts * eased);
            el.textContent = `+${formatNumber(val)} ${ptsLabel}!`;
            if (p < 1) {
                scoreCounterRaf = requestAnimationFrame(step);
            } else {
                scoreCounterRaf = null;
            }
        };
        scoreCounterRaf = requestAnimationFrame(step);
    }

    function startRevealFlipSequence(state, showSongChoice, showArtistChoice) {
        clearRevealSequence();
        const expectedIdx = state.index;
        revealPhase = "charge";

        // Phase 1: 3D Lift & Charge (0 -> 700ms)
        if (els.playScreen) {
            els.playScreen.classList.remove("deck-charge", "deck-flip-in", "deck-flip-out");
            void els.playScreen.offsetWidth;
            els.playScreen.classList.add("deck-charge");
        }

        // Phase 2: 1st 3D Flip -> Big Square Cover + Title + Artist + Owner (700ms -> 2350ms)
        revealPhaseTimers.push(setTimeout(() => {
            if (lastRoundIndex !== expectedIdx) return;
            revealPhase = "showcase";
            if (els.playScreen) {
                els.playScreen.classList.remove("deck-charge", "deck-flip-out");
                void els.playScreen.offsetWidth;
                els.playScreen.classList.add("deck-flip-in");
            }
            if (lastState) renderPlayState(lastState);
        }, 700));

        // Phase 3: 2nd 3D Flip Out (2350ms -> 2630ms)
        revealPhaseTimers.push(setTimeout(() => {
            if (lastRoundIndex !== expectedIdx) return;
            revealPhase = "flip2";
            if (els.playScreen) {
                els.playScreen.classList.remove("deck-flip-in");
                void els.playScreen.offsetWidth;
                els.playScreen.classList.add("deck-flip-out");
            }
        }, 2350));

        // Phase 4: 2nd 3D Flip In -> Points + Chips + Leaderboard (2630ms+)
        revealPhaseTimers.push(setTimeout(() => {
            if (lastRoundIndex !== expectedIdx) return;
            revealPhase = "done";
            if (els.playScreen) {
                els.playScreen.classList.remove("deck-flip-out");
                void els.playScreen.offsetWidth;
                els.playScreen.classList.add("deck-flip-in");
            }
            if (lastState) {
                const hideScores = Boolean(lastState.hide_scores);
                const earned = lastState.my_points_earned || 0;
                const gotAnyRight = Boolean(lastState.my_correct);
                renderPlayState(lastState);
                if (!hideScores && earned > 0) {
                    animateScoreHeadline(els.pRevealHeadline, earned);
                }
                if (gotAnyRight) {
                    els.playScreen?.classList.add("play-screen-pulse");
                    if (roundConfettiIndex !== expectedIdx && window.SRConfetti) {
                        const perfect =
                            (!showSongChoice || lastState.my_song_correct) &&
                            (!showArtistChoice || lastState.my_artist_correct) &&
                            (!lastState.guess_owner || lastState.my_owner_correct);
                        roundConfettiIndex = expectedIdx;
                        window.SRConfetti.launch({
                            count: perfect ? 62 : 28,
                            durationMs: 2100,
                            originY: 0.35,
                        });
                    }
                }
            }
        }, 2630));
    }

    function formatClockMs(ms) {
        const totalSec = Math.max(0, Math.floor(ms / 1000));
        const m = Math.floor(totalSec / 60);
        const s = totalSec % 60;
        return `${m}:${String(s).padStart(2, "0")}`;
    }

    function stopTrackProgress() {
        if (trackProgressTimer) {
            clearInterval(trackProgressTimer);
            trackProgressTimer = null;
        }
        trackProgressAnchor = null;
        if (els.pTrackProgress) els.pTrackProgress.hidden = true;
    }

    function tickTrackProgress() {
        if (!trackProgressAnchor || !els.pTrackProgress) return;
        const { startedAtMs, durationMs } = trackProgressAnchor;
        const elapsedMs = Math.min(durationMs, Math.max(0, Date.now() - startedAtMs));
        const remainingMs = Math.max(0, durationMs - elapsedMs);
        const pct = durationMs > 0 ? Math.min(100, (elapsedMs / durationMs) * 100) : 0;
        if (els.pTrackProgressFill) els.pTrackProgressFill.style.width = `${pct.toFixed(2)}%`;
        setText(els.pTrackElapsed, formatClockMs(elapsedMs));
        setText(els.pTrackRemaining, `-${formatClockMs(remainingMs)}`);
    }

    function syncTrackProgress(state) {
        if (!els.pTrackProgress) return;
        const durationMs = Number(state.duration_ms || 0);
        if (!state.revealed || durationMs <= 0) {
            stopTrackProgress();
            return;
        }
        if (!trackProgressAnchor || trackProgressAnchor.index !== state.index || trackProgressAnchor.durationMs !== durationMs) {
            const elapsedMs = Math.max(0, Number(state.round_elapsed_s || 0) * 1000);
            trackProgressAnchor = {
                index: state.index,
                startedAtMs: Date.now() - elapsedMs,
                durationMs,
            };
            els.pTrackProgress.hidden = false;
            tickTrackProgress();
            if (trackProgressTimer) clearInterval(trackProgressTimer);
            trackProgressTimer = setInterval(tickTrackProgress, 250);
        }
    }

    function clearRoundTransition() {
        if (roundTransitionTimer) {
            clearTimeout(roundTransitionTimer);
            roundTransitionTimer = null;
        }
        if (roundSwipeTimer) {
            clearTimeout(roundSwipeTimer);
            roundSwipeTimer = null;
        }
        roundTransitionUntil = 0;
        els.playScreen?.classList.remove("deck-skip-out", "deck-skip-in");
    }

    function triggerRoundTransition() {
        clearRoundTransition();
        roundTransitionUntil = Date.now() + ROUND_TRANSITION_MS;

        // Option 3: 3D Deck Swipe Off to the Left -> Rise from Deck Depth
        if (els.playScreen) {
            els.playScreen.classList.remove("deck-skip-out", "deck-skip-in");
            void els.playScreen.offsetWidth;
            els.playScreen.classList.add("deck-skip-out");
        }

        roundSwipeTimer = setTimeout(() => {
            roundSwipeTimer = null;
            if (els.playScreen) {
                els.playScreen.classList.remove("deck-skip-out");
                void els.playScreen.offsetWidth;
                els.playScreen.classList.add("deck-skip-in");
            }
            if (els.pRoundLoadingBar) {
                els.pRoundLoadingBar.classList.remove("animate");
                void els.pRoundLoadingBar.offsetWidth;
                els.pRoundLoadingBar.classList.add("animate");
            }
        }, SKIP_SWIPE_OUT_MS);

        roundTransitionTimer = setTimeout(() => {
            roundTransitionTimer = null;
            roundTransitionUntil = 0;
            els.playScreen?.classList.remove("deck-skip-in");
            if (lastState) {
                renderPlayState(lastState);
                if (els.pGridsWrapper) {
                    els.pGridsWrapper.classList.remove("deck-choices-in");
                    void els.pGridsWrapper.offsetWidth;
                    els.pGridsWrapper.classList.add("deck-choices-in");
                }
            }
        }, ROUND_TRANSITION_MS);
    }

    function resetRenderCaches() {
        lastAlbumArtSrc = null;
        lastSongChoicesKey = null;
        lastArtistChoicesKey = null;
        lastOwnerChoicesKey = null;
        lastLeaderboardKey = null;
        lastSummaryKey = null;
        lastFinishedKey = null;
    }

    function shortenTitleParens(text, maxInnerLen = 14) {
        return String(text || "").replace(/\(([^()]+)\)/g, (match, inner) => {
            return inner.trim().length > maxInnerLen ? "(...)" : match;
        });
    }

    function buildChoiceDisplayLabels(options) {
        const shortened = options.map((opt) => shortenTitleParens(opt));
        const counts = new Map();
        for (const s of shortened) {
            counts.set(s, (counts.get(s) || 0) + 1);
        }
        return options.map((raw, idx) => (counts.get(shortened[idx]) > 1 ? raw : shortened[idx]));
    }

    function spotifyTrackUrl(uri) {
        if (!uri || typeof uri !== "string") return null;
        const m = uri.match(/^spotify:track:([A-Za-z0-9]+)$/);
        return m ? `https://open.spotify.com/track/${m[1]}` : null;
    }

    const els = {
        ambientBackdrop: document.getElementById("ambient-backdrop"),
        errorBanner: document.getElementById("player-error"),
        playerBadge: document.getElementById("player-badge"),
        playerBadgeText: document.getElementById("player-badge-text"),
        joinScreen: document.getElementById("join-screen"),
        lobbyScreen: document.getElementById("lobby-screen"),
        lobbyWaitingScreen: document.getElementById("lobby-waiting-screen"),
        playScreen: document.getElementById("play-screen"),
        finishedScreen: document.getElementById("play-finished-screen"),
        spotifyConnectBox: document.getElementById("spotify-connect-box"),
        btnSpotifyConnect: document.getElementById("btn-spotify-connect"),
        spotifyConnectedBar: document.getElementById("spotify-connected-bar"),
        spotifyConnectedName: document.getElementById("spotify-connected-name"),
        btnSpotifyDisconnect: document.getElementById("btn-spotify-disconnect"),
        lobbyForm: document.getElementById("lobby-register-form"),
        lobbyNameInput: document.getElementById("lobby-name-input"),
        lobbyMethodTabs: document.getElementById("lobby-method-tabs"),
        lobbySpotifyPanel: document.getElementById("lobby-spotify-panel"),
        lobbyLinkPanel: document.getElementById("lobby-link-panel"),
        lobbySpotifySources: document.getElementById("lobby-spotify-sources"),
        lobbySourceChips: document.getElementById("lobby-source-chips"),
        lobbyPlaylistPicker: document.getElementById("lobby-playlist-picker"),
        lobbyPlaylistSelect: document.getElementById("lobby-playlist-select"),
        lobbySpotifyGenNote: document.getElementById("lobby-spotify-gen-note"),
        lobbyUrlPicker: document.getElementById("lobby-url-picker"),
        lobbyUrlInput: document.getElementById("lobby-url-input"),
        btnLobbySubmit: document.getElementById("btn-lobby-submit"),
        waitingMySource: document.getElementById("waiting-my-source"),
        waitingPlayersList: document.getElementById("waiting-players-list"),
        btnLobbyEdit: document.getElementById("btn-lobby-edit"),
        lookupForm: document.getElementById("room-lookup-form"),
        roomInput: document.getElementById("room-code-input"),
        seatPicker: document.getElementById("seat-picker"),
        seatList: document.getElementById("seat-list"),
        roomNotFoundCta: document.getElementById("room-not-found-cta"),
        pIndex: document.getElementById("p-index"),
        pTotal: document.getElementById("p-total"),
        pRevealTimer: document.getElementById("p-reveal-timer"),
        pRevealSec: document.getElementById("p-reveal-sec"),
        pRevealBar: document.getElementById("p-reveal-bar"),
        pScore: document.getElementById("p-score"),
        pRevealShowcase: document.getElementById("p-reveal-showcase"),
        pShowcaseArt: document.getElementById("p-showcase-art"),
        pShowcaseTitle: document.getElementById("p-showcase-title"),
        pShowcaseArtist: document.getElementById("p-showcase-artist"),
        pShowcaseOwner: document.getElementById("p-showcase-owner"),
        pTrackHeader: document.getElementById("p-track-header"),
        pAlbumArt: document.getElementById("p-album-art"),
        pSongTitle: document.getElementById("p-song-title"),
        pSongArtist: document.getElementById("p-song-artist"),
        pSongOwner: document.getElementById("p-song-owner"),
        pTrackProgress: document.getElementById("p-track-progress"),
        pTrackProgressFill: document.getElementById("p-track-progress-fill"),
        pTrackElapsed: document.getElementById("p-track-elapsed"),
        pTrackRemaining: document.getElementById("p-track-remaining"),
        pRoundLoading: document.getElementById("p-round-loading"),
        pRoundLoadingBar: document.getElementById("p-round-loading-bar"),
        pGridsWrapper: document.getElementById("p-grids-wrapper"),
        pSongGuessSection: document.getElementById("p-song-guess-section"),
        pSongPrompt: document.getElementById("p-song-prompt"),
        pSongChoices: document.getElementById("p-song-choices"),
        pArtistGuessSection: document.getElementById("p-artist-guess-section"),
        pArtistChoices: document.getElementById("p-artist-choices"),
        pOwnerGuessSection: document.getElementById("p-owner-guess-section"),
        pChoices: document.getElementById("p-choices"),
        pVoteStatus: document.getElementById("p-vote-status"),
        pBottomBar: document.getElementById("p-bottom-bar"),
        btnVoteSkip: document.getElementById("btn-vote-skip"),
        btnVoteSkipLabel: document.getElementById("btn-vote-skip-label"),
        pRevealBanner: document.getElementById("p-reveal-banner"),
        pRevealHeadline: document.getElementById("p-reveal-headline"),
        pSummaryChips: document.getElementById("p-summary-chips"),
        btnToggleChoices: document.getElementById("btn-toggle-choices"),
        btnToggleChoicesLabel: document.getElementById("btn-toggle-choices-label"),
        btnLikeTrack: document.getElementById("btn-like-track"),
        btnPLyrics: document.getElementById("btn-p-lyrics"),
        lyricsModal: document.getElementById("lyrics-modal"),
        lyricsModalTitle: document.getElementById("lyrics-modal-title"),
        btnCloseLyrics: document.getElementById("btn-close-lyrics"),
        pLyricsBox: document.getElementById("p-lyrics-box"),
        pLeaderboardBox: document.getElementById("p-leaderboard-box"),
        pLeaderboard: document.getElementById("p-leaderboard"),
        pFinalLeaderboard: document.getElementById("p-final-leaderboard"),
        pFinalStats: document.getElementById("p-final-stats"),
        pFinalTracklist: document.getElementById("p-final-tracklist"),
        btnReplaySame: document.getElementById("btn-replay-same"),
        btnRejoinNew: document.getElementById("btn-rejoin-new"),
    };

    function setText(el, value) {
        if (!el) return;
        const str = String(value ?? "");
        if (el.textContent !== str) {
            el.textContent = str;
        }
    }

    function showError(msg) {
        els.errorBanner.textContent = msg;
        els.errorBanner.hidden = false;
    }

    function clearError() {
        els.errorBanner.hidden = true;
        els.errorBanner.textContent = "";
        if (els.roomNotFoundCta) els.roomNotFoundCta.hidden = true;
    }

    function setAmbientArt(imageUrl) {
        if (!els.ambientBackdrop) return;
        const next = imageUrl || null;
        if (next === lastAmbientArt) return;
        lastAmbientArt = next;
        if (next) {
            els.ambientBackdrop.style.backgroundImage = `url("${next}")`;
            els.ambientBackdrop.classList.add("active");
        } else {
            els.ambientBackdrop.classList.remove("active");
            els.ambientBackdrop.style.backgroundImage = "";
        }
    }

    function loadSavedSession() {
        try {
            return JSON.parse(localStorage.getItem(STORAGE_KEY) || "null");
        } catch {
            return null;
        }
    }

    function saveSession(room, player, token) {
        try {
            localStorage.setItem(STORAGE_KEY, JSON.stringify({ room, player, token }));
        } catch {
            // Ignore storage errors
        }
    }

    function clearSession() {
        try {
            localStorage.removeItem(STORAGE_KEY);
        } catch {
            // Ignore
        }
    }

    function syncRoomUrl(code) {
        if (isHostMode) return;
        const clean = (code || "").trim().toUpperCase();
        const targetPath = clean ? `/join/${encodeURIComponent(clean)}` : "/join";
        if (window.location.pathname !== targetPath) {
            window.history.replaceState({}, "", targetPath);
        }
    }

    function stopRevealCountdown() {
        if (revealCountdownTimer) {
            clearInterval(revealCountdownTimer);
            revealCountdownTimer = null;
        }
        revealDeadlineEpochMs = null;
        if (els.pRevealTimer) {
            els.pRevealTimer.classList.remove("urgent");
            els.pRevealTimer.hidden = true;
        }
    }

    function tickRevealCountdown() {
        if (!els.pRevealTimer || !els.pRevealSec || !revealDeadlineEpochMs) return;
        const remMs = Math.max(0, revealDeadlineEpochMs - Date.now());
        const remSec = Math.ceil(remMs / 1000);
        const totalMs = Math.max(1000, revealTotalSeconds * 1000);
        const pct = Math.max(0, Math.min(100, (remMs / totalMs) * 100));
        setText(els.pRevealSec, `${remSec}s`);
        if (els.pRevealBar) els.pRevealBar.style.width = `${pct.toFixed(1)}%`;
        els.pRevealTimer.classList.toggle("urgent", remSec <= 5);
        els.pRevealTimer.hidden = false;
    }

    function syncRevealCountdown(state) {
        if (!els.pRevealTimer || !els.pRevealSec) return;
        if (state.revealed || (typeof state.reveal_deadline_epoch_ms !== "number" && typeof state.reveal_remaining_s !== "number")) {
            stopRevealCountdown();
            return;
        }
        revealTotalSeconds = Number(state.reveal_total_s || 30);
        const nextDeadline =
            typeof state.reveal_deadline_epoch_ms === "number"
                ? state.reveal_deadline_epoch_ms
                : Date.now() + Number(state.reveal_remaining_s) * 1000;
        // Only re-anchor if drift > 1.2s so the bar never jitters
        if (!revealDeadlineEpochMs || Math.abs(nextDeadline - revealDeadlineEpochMs) > 1200) {
            revealDeadlineEpochMs = nextDeadline;
        }
        tickRevealCountdown();
        if (!revealCountdownTimer) {
            revealCountdownTimer = setInterval(tickRevealCountdown, 250);
        }
    }

    function stopPolling() {
        if (pollTimer) {
            clearInterval(pollTimer);
            pollTimer = null;
        }
        if (eventSource) {
            eventSource.close();
            eventSource = null;
        }
    }

    let spotifyConnected = false;
    let spotifyDisplayName = "";
    let spotifyPlaylists = [];
    let selectedLobbyMethod = "spotify";
    let lastSpotifySource = "liked_songs";
    let selectedLobbySource = "liked_songs";

    function showScreen(screen) {
        els.joinScreen.hidden = screen !== "join";
        if (els.lobbyScreen) els.lobbyScreen.hidden = screen !== "lobby";
        if (els.lobbyWaitingScreen) els.lobbyWaitingScreen.hidden = screen !== "waiting";
        els.playScreen.hidden = screen !== "play";
        els.finishedScreen.hidden = screen !== "finished";
        if (screen !== "play") {
            els.pBottomBar.hidden = true;
            document.body.classList.remove("has-bottom-bar");
            setAmbientArt(null);
        }
    }

    function selectLobbyMethod(method) {
        selectedLobbyMethod = method === "link" ? "link" : "spotify";
        els.lobbyMethodTabs?.querySelectorAll(".lobby-method-tab").forEach((tab) => {
            const active = tab.dataset.method === selectedLobbyMethod;
            tab.classList.toggle("active", active);
            tab.setAttribute("aria-selected", String(active));
        });
        if (els.lobbySpotifyPanel) els.lobbySpotifyPanel.hidden = selectedLobbyMethod !== "spotify";
        if (els.lobbyLinkPanel) els.lobbyLinkPanel.hidden = selectedLobbyMethod !== "link";

        if (selectedLobbyMethod === "link") {
            selectLobbySource("playlist_url");
            if (els.btnLobbySubmit) els.btnLobbySubmit.hidden = false;
        } else if (spotifyConnected) {
            selectLobbySource(lastSpotifySource || "liked_songs");
            if (els.btnLobbySubmit) els.btnLobbySubmit.hidden = false;
        } else {
            if (els.btnLobbySubmit) els.btnLobbySubmit.hidden = true;
        }
    }

    function selectLobbySource(sourceType) {
        selectedLobbySource = sourceType;
        if (sourceType !== "playlist_url") {
            lastSpotifySource = sourceType;
        }
        els.lobbySourceChips?.querySelectorAll(".source-chip").forEach((chip) => {
            chip.classList.toggle("active", chip.dataset.source === sourceType);
        });
        if (els.lobbyPlaylistPicker) {
            els.lobbyPlaylistPicker.hidden = !(
                spotifyConnected && sourceType === "spotify_playlist"
            );
        }
        updateSpotifyGenNote();
    }

    function updateSpotifyGenNote() {
        if (!els.lobbySpotifyGenNote || !els.lobbyPlaylistSelect) return;
        if (selectedLobbySource !== "spotify_playlist") {
            els.lobbySpotifyGenNote.hidden = true;
            return;
        }
        const opt = els.lobbyPlaylistSelect.selectedOptions[0];
        els.lobbySpotifyGenNote.hidden = !(opt && opt.dataset.spotifyGenerated === "true");
    }

    function syncLobbySpotifyUI(profile = null) {
        spotifyConnected = Boolean(profile && profile.connected);
        spotifyDisplayName = spotifyConnected ? String(profile.display_name || "Spotify") : "";
        spotifyPlaylists = (profile && Array.isArray(profile.playlists)) ? profile.playlists : [];

        if (els.btnSpotifyConnect && activeRoom) {
            els.btnSpotifyConnect.href = `/auth/spotify/login?room=${encodeURIComponent(activeRoom)}&next=${encodeURIComponent(`/join/${activeRoom}`)}`;
        }
        if (els.spotifyConnectBox) els.spotifyConnectBox.hidden = spotifyConnected;
        if (els.spotifyConnectedBar) els.spotifyConnectedBar.hidden = !spotifyConnected;
        if (els.lobbySpotifySources) els.lobbySpotifySources.hidden = !spotifyConnected;
        if (els.spotifyConnectedName && spotifyConnected) {
            els.spotifyConnectedName.textContent = t("lobby.connected_as", {
                name: spotifyDisplayName,
            });
        }
        if (spotifyConnected && els.lobbyNameInput && !els.lobbyNameInput.value.trim() && profile.display_name) {
            els.lobbyNameInput.value = profile.display_name;
        }

        if (els.lobbyPlaylistSelect) {
            els.lobbyPlaylistSelect.innerHTML = "";
            const placeholder = document.createElement("option");
            placeholder.value = "";
            placeholder.textContent = t("lobby.select_playlist");
            els.lobbyPlaylistSelect.appendChild(placeholder);

            for (const pl of spotifyPlaylists) {
                const opt = document.createElement("option");
                opt.value = pl.id;
                opt.textContent = `${pl.name} (${pl.tracks_total})`;
                opt.dataset.playlistName = pl.name;
                opt.dataset.spotifyGenerated = pl.is_spotify_generated ? "true" : "false";
                els.lobbyPlaylistSelect.appendChild(opt);
            }
        }

        selectLobbyMethod(spotifyConnected ? "spotify" : selectedLobbyMethod);
    }

    async function loadSpotifyProfileForLobby() {
        try {
            const res = await fetch("/api/spotify/me");
            const data = await res.json();
            syncLobbySpotifyUI(data);
        } catch {
            syncLobbySpotifyUI(null);
        }
    }

    function renderWaitingRoom(state) {
        showScreen("waiting");
        if (els.waitingMySource) {
            els.waitingMySource.textContent = state.source_label || "";
        }
        if (els.waitingPlayersList) {
            els.waitingPlayersList.innerHTML = "";
            for (const p of state.lobby_players || []) {
                const row = document.createElement("div");
                row.className = `score-row${p.name === playerName ? " me-row" : ""}`;

                const left = document.createElement("span");
                left.className = "score-name";
                const dot = document.createElement("span");
                dot.className = "status-dot online";
                const nameSpan = document.createElement("span");
                nameSpan.textContent = p.name;
                left.append(dot, nameSpan);

                const badge = document.createElement("span");
                badge.className = "lobby-source-badge";
                badge.textContent = p.source_label || p.source_type;

                row.append(left, badge);
                els.waitingPlayersList.appendChild(row);
            }
        }
    }

    function leaveToJoinScreen() {
        stopPolling();
        clearRoundTransition();
        clearRevealSequence();
        stopTrackProgress();
        stopRevealCountdown();
        lastStateEtag = null;
        clearSession();
        playerToken = null;
        playerName = null;
        lastRoundIndex = null;
        lastState = null;
        resetRenderCaches();
        els.playerBadge.hidden = true;
        els.seatPicker.hidden = true;
        showScreen("join");
        if (isHostMode && initialRoom) {
            activeRoom = initialRoom;
            els.roomInput.value = initialRoom;
            fetchRoomInfo(initialRoom);
        } else {
            activeRoom = "";
            els.roomInput.value = "";
            syncRoomUrl("");
        }
    }

    function applyGridLayout(container, count) {
        container.classList.toggle("cols-3", count === 3);
        container.classList.toggle("odd-tail", count > 3 && count % 2 === 1);
    }

    function renderLeaderboard(container, leaderboard, hideScores = false) {
        container.innerHTML = "";
        const hasAnyDelta =
            !hideScores && leaderboard.some((entry) => Number(entry.round_points || 0) > 0);
        for (const [idx, entry] of leaderboard.entries()) {
            const rank = idx + 1;
            const row = document.createElement("div");
            row.className = `score-row${entry.player === playerName ? " me-row" : ""}`;

            const left = document.createElement("span");
            left.className = "score-name lb-left";

            if (!hideScores) {
                const rankBadge = document.createElement("span");
                rankBadge.className = `rank-badge rank-${rank <= 3 ? rank : "other"}`;
                rankBadge.textContent = String(rank);
                left.append(rankBadge);
            }

            const nameSpan = document.createElement("span");
            nameSpan.textContent = entry.player;

            left.append(nameSpan);

            const right = document.createElement("span");
            right.className = "score-right";

            const iconEntries = [];
            if (typeof entry.song_correct === "boolean") {
                iconEntries.push(["music", t("play.chip_title"), entry.song_correct]);
            }
            if (typeof entry.artist_correct === "boolean") {
                iconEntries.push(["mic", t("play.chip_artist"), entry.artist_correct]);
            }
            if (typeof entry.owner_correct === "boolean") {
                iconEntries.push(["user", t("play.chip_owner"), entry.owner_correct]);
            }
            if (iconEntries.length > 0) {
                const iconsWrap = document.createElement("span");
                iconsWrap.className = "lb-icons";
                for (const [icoName, label, isOk] of iconEntries) {
                    const badge = document.createElement("span");
                    badge.className = `lb-icon ${isOk ? "ok" : "miss"}`;
                    badge.title = label;
                    badge.setAttribute("aria-label", `${label}: ${isOk ? "OK" : "X"}`);
                    badge.innerHTML = icon(icoName);
                    iconsWrap.appendChild(badge);
                }
                right.appendChild(iconsWrap);
            }

            if (!hideScores) {
                if (hasAnyDelta) {
                    const delta = document.createElement("span");
                    if (entry.round_points > 0) {
                        delta.className = "score-delta";
                        delta.textContent = `+${formatNumber(entry.round_points)}`;
                    } else {
                        delta.className = "score-delta score-delta-empty";
                        delta.setAttribute("aria-hidden", "true");
                    }
                    right.appendChild(delta);
                }

                const total = document.createElement("span");
                total.className = "score-val";
                total.textContent = `${formatNumber(entry.score)} ${t("play.pts")}`;
                right.appendChild(total);
            }

            row.append(left, right);
            container.appendChild(row);
        }
    }

    function renderEndStats(container, stats) {
        if (!container) return;
        container.innerHTML = "";
        if (!stats || (!stats.rounds_played && (!stats.awards || stats.awards.length === 0))) {
            container.hidden = true;
            return;
        }

        const heading = document.createElement("h3");
        heading.className = "end-stats-heading";
        heading.textContent = t("stats.title");
        container.appendChild(heading);

        const summary = document.createElement("div");
        summary.className = "stats-summary-bar";
        const metrics = [
            [String(stats.rounds_played || 0), t("stats.rounds")],
            [String(stats.total_votes || 0), t("stats.votes")],
            [`${stats.overall_accuracy_pct || 0}%`, t("stats.accuracy")],
        ];
        for (const [val, label] of metrics) {
            const pill = document.createElement("div");
            pill.className = "stats-metric-pill";
            const strong = document.createElement("strong");
            strong.textContent = val;
            const span = document.createElement("span");
            span.textContent = label;
            pill.append(strong, span);
            summary.appendChild(pill);
        }
        container.appendChild(summary);

        const awards = Array.isArray(stats.awards) ? stats.awards : [];
        if (awards.length > 0) {
            const grid = document.createElement("div");
            grid.className = "awards-grid";
            awards.forEach((award, idx) => {
                const card = document.createElement("div");
                card.className = "award-card";
                card.style.setProperty("--award-idx", String(idx));

                const icoWrap = document.createElement("div");
                icoWrap.className = "award-icon";
                icoWrap.innerHTML = icon(award.icon || "music");

                const body = document.createElement("div");
                body.className = "award-body";

                const titleEl = document.createElement("div");
                titleEl.className = "award-title";
                titleEl.textContent = t(`stats.${award.id}.title`);

                const winnerEl = document.createElement("div");
                winnerEl.className = "award-winner";
                winnerEl.textContent = award.player || "";

                const descEl = document.createElement("div");
                descEl.className = "award-desc";
                descEl.textContent = t(`stats.${award.id}.desc`, award.vars || {});

                body.append(titleEl, winnerEl, descEl);
                card.append(icoWrap, body);
                grid.appendChild(card);
            });
            container.appendChild(grid);
        }

        container.hidden = false;
    }

    function syncLikeButtonState(btn, uri) {
        if (!btn) return;
        const isLiked = Boolean(uri && likedTrackUris.has(uri));
        btn.classList.toggle("liked", isLiked);
        btn.setAttribute("aria-pressed", String(isLiked));
        btn.title = isLiked ? t("play.liked_track") : t("play.like_track");
        btn.setAttribute("aria-label", btn.title);
        btn.innerHTML = icon(isLiked ? "heartFilled" : "heart");
        if (uri) btn.dataset.likeUri = uri;
    }

    async function toggleLikeTrack(uri, triggerBtn) {
        if (!uri) return;
        const nextLiked = !likedTrackUris.has(uri);
        if (triggerBtn) triggerBtn.disabled = true;
        clearError();
        try {
            const res = await fetch("/api/track/like", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ uri, liked: nextLiked, as_host: isHostMode }),
            });
            const data = await res.json();
            if (!res.ok) {
                if (data.needs_reconnect) {
                    showError(t("play.like_need_reconnect"));
                } else if (data.needs_spotify) {
                    showError(t("play.like_need_spotify"));
                } else {
                    showError(data.error || "Could not like track.");
                }
                return;
            }
            if (data.liked) {
                likedTrackUris.add(uri);
            } else {
                likedTrackUris.delete(uri);
            }
            document.querySelectorAll(`[data-like-uri="${CSS.escape(uri)}"]`).forEach((b) => {
                syncLikeButtonState(b, uri);
            });
            if (els.btnLikeTrack && lastState?.uri === uri) {
                syncLikeButtonState(els.btnLikeTrack, uri);
            }
        } catch (err) {
            console.error("Like track error:", err);
            showError("Network error while liking track.");
        } finally {
            if (triggerBtn) triggerBtn.disabled = false;
        }
    }

    function renderEndTracklist(container, tracklist) {
        if (!container) return;
        container.innerHTML = "";
        if (!Array.isArray(tracklist) || tracklist.length === 0) {
            container.hidden = true;
            return;
        }

        const heading = document.createElement("h3");
        heading.className = "end-stats-heading";
        heading.textContent = t("play.tracklist_title", { n: tracklist.length });
        container.appendChild(heading);

        const list = document.createElement("div");
        list.className = "tracklist-list";

        for (const item of tracklist) {
            const row = document.createElement("div");
            row.className = "tracklist-row";

            const idxEl = document.createElement("span");
            idxEl.className = "tracklist-index";
            idxEl.textContent = String(item.index ?? "");

            const cover = document.createElement("img");
            cover.className = "tracklist-cover";
            cover.src = item.image || PLACEHOLDER_ART;
            cover.alt = "";
            cover.loading = "lazy";

            const info = document.createElement("div");
            info.className = "tracklist-info";

            const url = spotifyTrackUrl(item.uri);
            const titleEl = document.createElement(url ? "a" : "div");
            titleEl.className = "tracklist-title";
            titleEl.textContent = item.title || "";
            if (url) {
                titleEl.href = url;
                titleEl.target = "_blank";
                titleEl.rel = "noopener noreferrer";
            }

            const artistEl = document.createElement("div");
            artistEl.className = "tracklist-artist";
            artistEl.textContent = item.artist || "";

            info.append(titleEl, artistEl);

            const right = document.createElement("div");
            right.className = "tracklist-right";

            if (item.owner) {
                const ownerPill = document.createElement("span");
                ownerPill.className = "tracklist-owner";
                ownerPill.textContent = item.owner;
                right.appendChild(ownerPill);
            }

            if (item.uri) {
                const likeBtn = document.createElement("button");
                likeBtn.type = "button";
                likeBtn.className = "secondary like-track-btn tracklist-like-btn icon-btn";
                syncLikeButtonState(likeBtn, item.uri);
                likeBtn.addEventListener("click", () => toggleLikeTrack(item.uri, likeBtn));
                right.appendChild(likeBtn);
            }

            row.append(idxEl, cover, info, right);
            list.appendChild(row);
        }

        container.appendChild(list);
        container.hidden = false;
    }

    function renderSummaryChips(state, showSongChoice, showArtistChoice) {
        els.pSummaryChips.innerHTML = "";
        const hideScores = Boolean(state.hide_scores);
        let chipIdx = 0;
        const addChip = (icoName, label, isCorrect, pts, detail) => {
            const chip = document.createElement("span");
            chip.className = `summary-chip ${isCorrect ? "ok" : "miss"}`;
            chip.style.setProperty("--chip-idx", String(chipIdx++));
            const ptsHtml = hideScores
                ? ""
                : `<strong>${isCorrect ? `+${formatNumber(pts)}` : detail}</strong>`;
            chip.innerHTML =
                icon(icoName) +
                `<span>${label}</span>` +
                icon(isCorrect ? "check" : "x") +
                ptsHtml;
            els.pSummaryChips.appendChild(chip);
        };

        if (showSongChoice) {
            const label =
                state.song_mode === "both_combined"
                    ? t("play.chip_song_artist")
                    : t("play.chip_title");
            addChip("music", label, state.my_song_correct, state.my_song_points, "0");
        }
        if (showArtistChoice) {
            addChip("mic", t("play.chip_artist"), state.my_artist_correct, state.my_artist_points, "0");
        }
        if (state.guess_owner) {
            addChip("user", t("play.chip_owner"), state.my_owner_correct, state.my_owner_points, "0");
        }
    }

    function createChoiceButton(label, { locked, selected, correct, wrong, onClick, tooltip }) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "choice-btn";
        btn.disabled = locked;
        if (tooltip && tooltip !== label) {
            btn.title = tooltip;
        }

        const textSpan = document.createElement("span");
        textSpan.textContent = label;
        btn.appendChild(textSpan);

        if (selected) {
            btn.classList.add("selected");
            const checkWrap = document.createElement("span");
            checkWrap.className = "choice-mark";
            checkWrap.innerHTML = icon("check");
            btn.appendChild(checkWrap);
        }
        if (correct) btn.classList.add("correct-choice");
        if (wrong) btn.classList.add("wrong-choice");

        if (!locked && onClick) {
            btn.addEventListener("click", () => onClick(btn));
        }
        return btn;
    }

    async function fetchRoomInfo(code) {
        clearError();
        const cleanCode = code.trim().toUpperCase();
        if (cleanCode.length !== 4) {
            showError(t("play.err_code"));
            return;
        }

        try {
            const res = await fetch(`/api/room/${encodeURIComponent(cleanCode)}`);
            const data = await res.json();
            if (!res.ok) {
                els.seatPicker.hidden = true;
                showError(data.error || "Room not found.");
                if (els.roomNotFoundCta && res.status === 404) {
                    els.roomNotFoundCta.hidden = false;
                }
                return;
            }

            activeRoom = data.room_code;
            els.roomInput.value = activeRoom;
            syncRoomUrl(activeRoom);
            if (data.game_started === false && !isHostMode) {
                showScreen("lobby");
                await loadSpotifyProfileForLobby();
                return;
            }
            renderSeatPicker(data.players, data.joined_players || []);
        } catch (err) {
            console.error("Room lookup error:", err);
            showError("Could not reach the server.");
        }
    }

    function renderSeatPicker(players, joinedPlayers) {
        const joinedSet = new Set(joinedPlayers);
        const saved = loadSavedSession();
        els.seatList.innerHTML = "";
        applyGridLayout(els.seatList, players.length);

        for (const name of players) {
            const isMySavedSeat = saved && saved.room === activeRoom && saved.player === name;
            const isTaken = joinedSet.has(name) && !isMySavedSeat;

            const btn = document.createElement("button");
            btn.type = "button";
            btn.className = `choice-btn${isTaken ? " taken" : ""}`;
            btn.disabled = isTaken;
            btn.textContent = isTaken ? t("play.taken", { name }) : name;
            btn.addEventListener("click", () => claimSeat(name, isMySavedSeat ? saved.token : null));
            els.seatList.appendChild(btn);
        }

        els.seatPicker.hidden = false;
    }

    async function claimSeat(name, existingToken = null) {
        clearError();
        try {
            const res = await fetch(`/api/room/${encodeURIComponent(activeRoom)}/join`, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ player: name, token: existingToken }),
            });
            const data = await res.json();
            if (!res.ok) {
                showError(data.error || "Could not join room.");
                await fetchRoomInfo(activeRoom);
                return;
            }

            activeRoom = data.room_code;
            playerName = data.player;
            playerToken = data.token;
            saveSession(activeRoom, playerName, playerToken);
            syncRoomUrl(activeRoom);

            els.playerBadgeText.textContent = `${playerName} · ${activeRoom}`;
            els.playerBadge.hidden = false;
            showScreen("play");
            startPolling();
        } catch (err) {
            console.error("Join error:", err);
            showError("Could not join room.");
        }
    }

    async function submitVote(guess, type = "owner", clickedBtn = null) {
        if (submittingVoteTypes.has(type) || !playerToken) return;
        submittingVoteTypes.add(type);
        clearError();

        // Instant optimistic feedback for this category only (never blocks other categories!)
        const containerMap = {
            song: els.pSongChoices,
            artist: els.pArtistChoices,
            owner: els.pChoices,
        };
        const gridEl = containerMap[type];
        if (gridEl) {
            gridEl.querySelectorAll(".choice-btn").forEach((b) => {
                b.disabled = true;
            });
        }
        if (clickedBtn && !clickedBtn.classList.contains("selected")) {
            clickedBtn.classList.add("selected");
            if (!clickedBtn.querySelector(".choice-mark")) {
                const checkWrap = document.createElement("span");
                checkWrap.className = "choice-mark";
                checkWrap.innerHTML = icon("check");
                clickedBtn.appendChild(checkWrap);
            }
        }

        try {
            const res = await fetch(`/api/room/${encodeURIComponent(activeRoom)}/vote`, {
                method: "POST",
                headers: {
                    "Content-Type": "application/json",
                    "X-Player-Token": playerToken,
                },
                body: JSON.stringify({ guess, type }),
            });
            const data = await res.json();
            if (!res.ok) {
                showError(data.error || "Could not submit vote.");
                resetRenderCaches();
                await pollState(true);
            } else if (!eventSource) {
                await pollState(true);
            }
        } catch (err) {
            console.error("Vote error:", err);
            showError("Network error while submitting vote.");
            resetRenderCaches();
            await pollState(true);
        } finally {
            submittingVoteTypes.delete(type);
        }
    }

    let lastScoreValue = null;
    let wasRoundRevealed = false;
    let finishedConfettiFired = false;
    let roundConfettiIndex = null;

    function triggerScoreBump() {
        const pill = els.pScore?.closest(".my-score-pill");
        if (!pill) return;
        pill.classList.remove("score-bump");
        void pill.offsetWidth;
        pill.classList.add("score-bump");
    }

    function renderPlayState(state) {
        lastState = state;
        if (state.waiting) {
            finishedConfettiFired = false;
            renderWaitingRoom(state);
            return;
        }
        if (state.finished) {
            clearRoundTransition();
            clearRevealSequence();
            stopTrackProgress();
            stopRevealCountdown();
            if (!eventSource && (pollIntervalMs !== 4000 || !pollTimer)) {
                startPolling(4000);
            }
            showScreen("finished");
            const finKey = JSON.stringify([
                state.game_id,
                state.leaderboard || [],
                state.stats || null,
                (state.tracklist || []).length,
            ]);
            if (finKey !== lastFinishedKey) {
                lastFinishedKey = finKey;
                renderLeaderboard(els.pFinalLeaderboard, state.leaderboard || []);
                renderEndStats(els.pFinalStats, state.stats);
                renderEndTracklist(els.pFinalTracklist, state.tracklist || []);
            }
            if (els.btnReplaySame) {
                els.btnReplaySame.hidden = !(isHostMode && state.can_replay);
            }
            if (!finishedConfettiFired && window.SRConfetti) {
                finishedConfettiFired = true;
                window.SRConfetti.launch({ count: 85, durationMs: 2800, originY: 0.25 });
            }
            return;
        }

        if (!eventSource && pollIntervalMs !== 2500 && pollTimer) {
            startPolling(2500);
        }
        if (typeof state.game_id === "number" && lastGameId !== null && state.game_id !== lastGameId) {
            lastRoundIndex = null;
            lastScoreValue = null;
            wasRoundRevealed = false;
            roundConfettiIndex = null;
            choicesExpandedAfterReveal = false;
            resetRenderCaches();
        }
        if (typeof state.game_id === "number") {
            lastGameId = state.game_id;
        }

        finishedConfettiFired = false;
        showScreen("play");
        setText(els.pIndex, state.index);
        setText(els.pTotal, state.total);
        const hideScores = Boolean(state.hide_scores);
        if (hideScores) {
            setText(els.pScore, "???");
        } else {
            const numericScore = Number(state.my_score || 0);
            if (lastScoreValue !== null && numericScore > lastScoreValue) {
                triggerScoreBump();
            }
            lastScoreValue = numericScore;
            setText(els.pScore, formatNumber(state.my_score));
        }

        const isNewRound = state.index !== lastRoundIndex;
        if (isNewRound) {
            const hadPreviousRound = lastRoundIndex !== null;
            lastRoundIndex = state.index;
            wasRoundRevealed = false;
            choicesExpandedAfterReveal = false;
            resetRenderCaches();
            clearRevealSequence();
            els.pAlbumArt.classList.remove("art-revealed");
            els.pTrackHeader.classList.remove("reveal-animate");
            els.pRevealBanner.classList.remove("reveal-flash");
            els.pLeaderboardBox.classList.remove("lb-reveal-in");
            stopTrackProgress();
            els.lyricsModal.hidden = true;
            els.pLyricsBox.textContent = "";
            els.pLyricsBox.dataset.loadedIndex = "";
            const hasAnyVote = Boolean(
                state.my_owner_vote || state.my_song_vote || state.my_artist_vote
            );
            if (!state.revealed) {
                seenUnrevealedRoundIndex = state.index;
            }
            if (hadPreviousRound && !state.revealed && !hasAnyVote) {
                triggerRoundTransition();
            } else {
                clearRoundTransition();
            }
        }
        if (!state.revealed) {
            seenUnrevealedRoundIndex = state.index;
        }

        // Reveal countdown (pure client-side 250ms tick anchored to server deadline)
        syncRevealCountdown(state);

        const justRevealed = Boolean(state.revealed && !wasRoundRevealed);
        if (state.revealed) {
            wasRoundRevealed = true;
            if (justRevealed) {
                const sawUnrevealed = seenUnrevealedRoundIndex === state.index;
                if (sawUnrevealed) {
                    startRevealFlipSequence(
                        state,
                        Boolean(state.has_song_choice),
                        Boolean(state.has_artist_choice)
                    );
                } else {
                    revealPhase = "done";
                }
            }
        } else {
            revealPhase = "idle";
        }

        const isChargingReveal = state.revealed && revealPhase === "charge";
        const isShowcasePhase = state.revealed && (revealPhase === "showcase" || revealPhase === "flip2");
        const isFinalRevealed = state.revealed && revealPhase === "done";

        // Populate & toggle 1st-flip big square album showcase
        if (els.pRevealShowcase) {
            els.pRevealShowcase.hidden = !isShowcasePhase;
            if (isShowcasePhase) {
                const artSrc = state.image || PLACEHOLDER_ART;
                if (els.pShowcaseArt && els.pShowcaseArt.src !== artSrc) {
                    els.pShowcaseArt.src = artSrc;
                }
                setText(els.pShowcaseTitle, state.title || "");
                setText(els.pShowcaseArtist, state.artist || "");
                if (els.pShowcaseOwner) {
                    if (state.owner) {
                        setText(els.pShowcaseOwner, t("play.added_by", { owner: state.owner }));
                        els.pShowcaseOwner.hidden = false;
                    } else {
                        els.pShowcaseOwner.hidden = true;
                    }
                }
            }
        }

        const hideSong = Boolean(state.guess_song && (!state.revealed || isChargingReveal));
        const showCompactHeader = Boolean(isFinalRevealed || !state.guess_song);
        els.pTrackHeader.hidden = isShowcasePhase;
        els.pTrackHeader.classList.toggle("compact", showCompactHeader);
        els.pAlbumArt.hidden = hideSong;
        if (!hideSong) {
            const artSrc = state.image || PLACEHOLDER_ART;
            if (artSrc !== lastAlbumArtSrc) {
                lastAlbumArtSrc = artSrc;
                els.pAlbumArt.src = artSrc;
            }
        }
        setAmbientArt(state.revealed && !isChargingReveal && state.image ? state.image : null);
        syncTrackProgress(isFinalRevealed ? state : { ...state, revealed: false });

        setText(els.pSongTitle, hideSong ? "???" : state.title);
        setText(els.pSongArtist, hideSong ? t("host.guess_song_prompt") : state.artist);
        if (isFinalRevealed && state.owner) {
            setText(els.pSongOwner, t("play.added_by", { owner: state.owner }));
            els.pSongOwner.hidden = false;
        } else {
            els.pSongOwner.hidden = true;
        }

        // Song guessing section
        const hasSongVote = Boolean(state.my_song_vote);
        const showSongChoice = Boolean(state.has_song_choice);
        els.pSongGuessSection.hidden = !showSongChoice;
        if (showSongChoice) {
            els.pSongPrompt.textContent =
                state.song_mode === "both_combined"
                    ? t("play.which_song_artist")
                    : t("play.which_song");

            const songLocked = hasSongVote || state.revealed;
            const correctOption = state.expected_song_option || state.title;
            const options = state.song_options || [];
            const songKey = JSON.stringify([
                state.index,
                state.revealed,
                state.my_song_vote,
                correctOption,
                options,
            ]);
            if (songKey !== lastSongChoicesKey) {
                lastSongChoicesKey = songKey;
                els.pSongChoices.innerHTML = "";
                applyGridLayout(els.pSongChoices, options.length);
                const displayLabels = buildChoiceDisplayLabels(options);

                options.forEach((titleOption, optIdx) => {
                    els.pSongChoices.appendChild(
                        createChoiceButton(displayLabels[optIdx], {
                            locked: songLocked,
                            selected: state.my_song_vote === titleOption,
                            correct: state.revealed && titleOption === correctOption,
                            wrong: state.revealed && state.my_song_vote === titleOption && titleOption !== correctOption,
                            tooltip: titleOption,
                            onClick: (btn) => submitVote(titleOption, "song", btn),
                        })
                    );
                });
            }
        }

        // Artist guessing section
        const hasArtistVote = Boolean(state.my_artist_vote);
        const showArtistChoice = Boolean(state.has_artist_choice);
        els.pArtistGuessSection.hidden = !showArtistChoice;
        if (showArtistChoice) {
            const artistLocked = hasArtistVote || state.revealed;
            const options = state.artist_options || [];
            const artistKey = JSON.stringify([
                state.index,
                state.revealed,
                state.my_artist_vote,
                state.artist,
                options,
            ]);
            if (artistKey !== lastArtistChoicesKey) {
                lastArtistChoicesKey = artistKey;
                els.pArtistChoices.innerHTML = "";
                applyGridLayout(els.pArtistChoices, options.length);

                for (const artistOption of options) {
                    els.pArtistChoices.appendChild(
                        createChoiceButton(artistOption, {
                            locked: artistLocked,
                            selected: state.my_artist_vote === artistOption,
                            correct: state.revealed && artistOption === state.artist,
                            wrong: state.revealed && state.my_artist_vote === artistOption && artistOption !== state.artist,
                            onClick: (btn) => submitVote(artistOption, "artist", btn),
                        })
                    );
                }
            }
        }

        // Owner guessing section
        const hasOwnerVote = Boolean(state.my_owner_vote);
        els.pOwnerGuessSection.hidden = !state.guess_owner;
        if (state.guess_owner) {
            const ownerLocked = hasOwnerVote || state.revealed;
            const candidates = state.players || [];
            const validOwners = Array.isArray(state.owners) ? state.owners : [state.owner];
            const ownerKey = JSON.stringify([
                state.index,
                state.revealed,
                state.my_owner_vote,
                validOwners,
                candidates,
            ]);
            if (ownerKey !== lastOwnerChoicesKey) {
                lastOwnerChoicesKey = ownerKey;
                els.pChoices.innerHTML = "";
                applyGridLayout(els.pChoices, candidates.length);

                for (const candidate of candidates) {
                    els.pChoices.appendChild(
                        createChoiceButton(candidate, {
                            locked: ownerLocked,
                            selected: state.my_owner_vote === candidate,
                            correct: state.revealed && validOwners.includes(candidate),
                            wrong: state.revealed && state.my_owner_vote === candidate && !validOwners.includes(candidate),
                            onClick: (btn) => submitVote(candidate, "owner", btn),
                        })
                    );
                }
            }
        }

        // Brief 2s loading guard between rounds to prevent accidental misclicks on skip
        const inTransitionGuard = !state.revealed && Date.now() < roundTransitionUntil;
        if (els.pRoundLoading) {
            els.pRoundLoading.hidden = !inTransitionGuard;
        }

        // Collapse grids during transition guard, reveal flip phases, or after reveal!
        els.pGridsWrapper.hidden =
            inTransitionGuard ||
            isShowcasePhase ||
            (isFinalRevealed && !choicesExpandedAfterReveal);

        const allMyDone =
            (!state.guess_owner || hasOwnerVote) &&
            (!showSongChoice || hasSongVote) &&
            (!showArtistChoice || hasArtistVote);

        if ((!state.revealed || isChargingReveal) && !inTransitionGuard) {
            els.pVoteStatus.textContent = allMyDone
                ? t("play.all_locked", { v: state.votes_count, j: state.joined_count })
                : t("play.waiting_votes", { v: state.votes_count, j: state.joined_count });
            els.pVoteStatus.hidden = false;
        } else {
            els.pVoteStatus.hidden = true;
        }

        // Sticky bottom action bar (Vote Skip + Lyrics): only after 2nd reveal flip finishes
        els.pBottomBar.hidden = !isFinalRevealed;
        document.body.classList.toggle("has-bottom-bar", Boolean(isFinalRevealed));

        if (els.btnVoteSkip && els.btnVoteSkipLabel && isFinalRevealed) {
            const skipVotes = state.skip_votes || 0;
            const skipNeeded = state.skip_needed || 1;
            const votedSkip = Boolean(state.my_skip_vote);
            els.btnVoteSkip.disabled = votedSkip;
            els.btnVoteSkipLabel.textContent = votedSkip
                ? t("play.skip_voted", { v: skipVotes, n: skipNeeded })
                : t("play.vote_skip", { v: skipVotes, n: skipNeeded });
        }

        if (els.btnLikeTrack) {
            const showLike = Boolean(isFinalRevealed && state.uri);
            els.btnLikeTrack.hidden = !showLike;
            if (showLike) {
                syncLikeButtonState(els.btnLikeTrack, state.uri);
            }
        }

        // Reveal banner + summary chips + leaderboard (only after 2nd flip)
        if (isFinalRevealed) {
            els.pRevealBanner.hidden = false;
            const earned = state.my_points_earned || 0;
            const gotAnyRight = Boolean(state.my_correct);
            let bannerClass = "reveal-banner wrong";
            let headlineText = hideScores ? t("play.final_stretch_miss") : t("play.no_points");
            if (hideScores) {
                if (gotAnyRight) {
                    bannerClass = "reveal-banner correct";
                    headlineText = t("play.final_stretch_hit");
                } else if (!hasOwnerVote && !hasSongVote && !hasArtistVote) {
                    bannerClass = "reveal-banner neutral";
                    headlineText = t("play.final_stretch_results");
                }
            } else if (earned > 0) {
                bannerClass = "reveal-banner correct";
                headlineText = `+${formatNumber(earned)} ${t("play.pts")}!`;
            } else if (!hasOwnerVote && !hasSongVote && !hasArtistVote) {
                bannerClass = "reveal-banner neutral";
                headlineText = t("play.round_revealed");
            }
            if (!els.pRevealBanner.classList.contains(bannerClass.split(" ")[1])) {
                els.pRevealBanner.className = `${bannerClass} reveal-flash`;
            }
            if (!scoreCounterRaf) {
                setText(els.pRevealHeadline, headlineText);
            }

            const summaryKey = JSON.stringify([
                state.index,
                hideScores,
                showSongChoice,
                showArtistChoice,
                state.guess_owner,
                state.song_mode,
                state.my_song_correct,
                state.my_song_points,
                state.my_artist_correct,
                state.my_artist_points,
                state.my_owner_correct,
                state.my_owner_points,
            ]);
            if (summaryKey !== lastSummaryKey) {
                lastSummaryKey = summaryKey;
                renderSummaryChips(state, showSongChoice, showArtistChoice);
            }
            els.btnToggleChoices.hidden = false;
            els.btnToggleChoicesLabel.textContent = choicesExpandedAfterReveal
                ? t("play.hide_choices")
                : t("play.show_choices");

            els.pLeaderboardBox.hidden = false;
            const lbTitle = els.pLeaderboardBox.querySelector("h3");
            if (lbTitle) {
                setText(lbTitle, hideScores ? t("play.final_stretch_results") : t("play.leaderboard"));
            }
            const lbKey = JSON.stringify([hideScores, state.leaderboard || []]);
            if (lbKey !== lastLeaderboardKey) {
                lastLeaderboardKey = lbKey;
                renderLeaderboard(els.pLeaderboard, state.leaderboard || [], hideScores);
            }
        } else {
            els.pRevealBanner.hidden = true;
            els.btnToggleChoices.hidden = true;
            els.pLeaderboardBox.hidden = true;
        }
    }

    async function pollState(forceFresh = false) {
        if (!activeRoom || !playerToken) return;
        try {
            const headers = { "X-Player-Token": playerToken };
            if (!forceFresh && lastStateEtag) {
                headers["If-None-Match"] = lastStateEtag;
            }
            const res = await fetch(`/api/room/${encodeURIComponent(activeRoom)}/state`, {
                headers,
            });
            if (res.status === 304) return;
            const etag = res.headers.get("ETag");
            if (etag) lastStateEtag = etag;
            const data = await res.json();
            if (!res.ok) {
                leaveToJoinScreen();
                showError(data.error || "Session ended. Please rejoin.");
                if (els.roomNotFoundCta && res.status === 404) {
                    els.roomNotFoundCta.hidden = false;
                }
                return;
            }
            renderPlayState(data);
        } catch (err) {
            console.error("State polling error:", err);
        }
    }

    function startFallbackPolling(intervalMs = 2500) {
        if (pollTimer) clearInterval(pollTimer);
        pollIntervalMs = intervalMs;
        pollTimer = setInterval(() => {
            if (!document.hidden) pollState(false);
        }, intervalMs);
    }

    function startPolling(intervalMs = 2500) {
        stopPolling();
        if (!activeRoom || !playerToken) return;
        pollIntervalMs = intervalMs;

        if (typeof window.EventSource === "function") {
            const url = `/api/room/${encodeURIComponent(activeRoom)}/stream?token=${encodeURIComponent(playerToken)}`;
            const es = new EventSource(url);
            eventSource = es;

            es.addEventListener("state", (ev) => {
                try {
                    const data = JSON.parse(ev.data);
                    if (data && typeof data.state_version === "number") {
                        lastStateEtag = `W/"v${data.state_version}"`;
                    }
                    renderPlayState(data);
                } catch (err) {
                    console.error("SSE parse error:", err);
                }
            });

            es.addEventListener("closed", (ev) => {
                es.close();
                if (eventSource === es) eventSource = null;
                let msg = "Session ended. Please rejoin.";
                try {
                    const d = JSON.parse(ev.data);
                    if (d && d.error) msg = d.error;
                } catch {}
                leaveToJoinScreen();
                showError(msg);
                if (els.roomNotFoundCta) els.roomNotFoundCta.hidden = false;
            });

            es.onerror = () => {
                // Keep SSE auto-reconnecting, but run ETag fallback polling while disconnected
                if (!pollTimer && activeRoom && playerToken) {
                    startFallbackPolling(intervalMs);
                }
            };

            es.onopen = () => {
                // SSE is healthy: stop fallback polling to keep server load near zero
                if (pollTimer) {
                    clearInterval(pollTimer);
                    pollTimer = null;
                }
            };
            return;
        }

        pollState(true);
        startFallbackPolling(intervalMs);
    }

    document.addEventListener("visibilitychange", () => {
        if (!activeRoom || !playerToken) return;
        if (document.hidden) {
            stopPolling();
        } else {
            lastStateEtag = null;
            startPolling(pollIntervalMs);
        }
    });

    // Event bindings
    els.lookupForm.addEventListener("submit", (event) => {
        event.preventDefault();
        fetchRoomInfo(els.roomInput.value);
    });

    els.roomInput.addEventListener("input", () => {
        els.roomInput.value = els.roomInput.value.toUpperCase().replace(/[^A-Z0-9]/g, "");
    });

    els.playerBadge.addEventListener("click", () => {
        if (window.confirm(t("play.leave_confirm"))) {
            leaveToJoinScreen();
        }
    });

    els.btnToggleChoices.addEventListener("click", () => {
        choicesExpandedAfterReveal = !choicesExpandedAfterReveal;
        if (lastState) renderPlayState(lastState);
    });

    els.btnVoteSkip?.addEventListener("click", async () => {
        if (!playerToken || !activeRoom || els.btnVoteSkip.disabled) return;
        els.btnVoteSkip.disabled = true;
        clearError();
        try {
            const roundIndex = typeof lastRoundIndex === "number" ? lastRoundIndex - 1 : null;
            const res = await fetch(`/api/room/${encodeURIComponent(activeRoom)}/skip`, {
                method: "POST",
                headers: {
                    "Content-Type": "application/json",
                    "X-Player-Token": playerToken,
                },
                body: JSON.stringify({ round_index: roundIndex }),
            });
            const data = await res.json();
            if (!res.ok) {
                showError(data.error || "Could not vote skip.");
            }
            await pollState();
        } catch (err) {
            console.error("Skip vote error:", err);
            showError("Network error while voting skip.");
            els.btnVoteSkip.disabled = false;
        }
    });

    els.btnLikeTrack?.addEventListener("click", () => {
        if (lastState && lastState.uri) {
            toggleLikeTrack(lastState.uri, els.btnLikeTrack);
        }
    });

    els.btnReplaySame?.addEventListener("click", async () => {
        if (!els.btnReplaySame || els.btnReplaySame.disabled) return;
        els.btnReplaySame.disabled = true;
        const labelSpan = els.btnReplaySame.querySelector("span");
        if (labelSpan) labelSpan.textContent = t("host.replaying");
        clearError();
        try {
            const res = await fetch("/api/replay", { method: "POST" });
            const data = await res.json();
            if (!res.ok) {
                showError(data.error || "Could not replay game.");
                return;
            }
            window.dispatchEvent(new CustomEvent("sr:replayed"));
            startPolling(1000);
        } catch (err) {
            console.error("Replay error:", err);
            showError("Network error while starting replay.");
        } finally {
            els.btnReplaySame.disabled = false;
            if (labelSpan) labelSpan.textContent = t("host.replay_same");
        }
    });

    els.btnPLyrics?.addEventListener("click", async () => {
        els.lyricsModal.hidden = false;
        if (lastState && lastState.title) {
            els.lyricsModalTitle.textContent = `${lastState.title} — ${lastState.artist}`;
        }
        const idxKey = String(lastRoundIndex ?? "");
        if (els.pLyricsBox.dataset.loadedIndex === idxKey && els.pLyricsBox.textContent) {
            return;
        }
        els.pLyricsBox.textContent = t("host.loading_lyrics");
        try {
            const res = await fetch("/api/lyrics");
            const data = await res.json();
            if (!res.ok) {
                els.pLyricsBox.textContent = data.error || t("host.no_lyrics");
            } else {
                els.pLyricsBox.textContent = data.lyrics;
                els.pLyricsBox.dataset.loadedIndex = idxKey;
            }
        } catch {
            els.pLyricsBox.textContent = t("host.no_lyrics");
        }
    });

    els.btnCloseLyrics?.addEventListener("click", () => {
        els.lyricsModal.hidden = true;
    });

    els.lyricsModal?.addEventListener("click", (event) => {
        if (event.target === els.lyricsModal) {
            els.lyricsModal.hidden = true;
        }
    });

    document.addEventListener("keydown", (event) => {
        if (event.key === "Escape" && !els.lyricsModal.hidden) {
            els.lyricsModal.hidden = true;
        }
    });

    els.btnRejoinNew.addEventListener("click", leaveToJoinScreen);

    els.lobbyMethodTabs?.addEventListener("click", (event) => {
        const tab = event.target.closest(".lobby-method-tab");
        if (!tab) return;
        clearError();
        selectLobbyMethod(tab.dataset.method);
    });

    els.lobbySourceChips?.addEventListener("click", (event) => {
        const chip = event.target.closest(".source-chip");
        if (!chip || chip.disabled) return;
        selectLobbySource(chip.dataset.source);
    });

    els.lobbyPlaylistSelect?.addEventListener("change", updateSpotifyGenNote);

    els.btnSpotifyDisconnect?.addEventListener("click", async () => {
        await fetch("/api/spotify/logout", { method: "POST" }).catch(() => {});
        syncLobbySpotifyUI(null);
    });

    els.btnLobbyEdit?.addEventListener("click", async () => {
        stopPolling();
        showScreen("lobby");
        if (els.lobbyNameInput && playerName) els.lobbyNameInput.value = playerName;
        if (els.btnLobbySubmit) els.btnLobbySubmit.textContent = t("lobby.update_btn");
        await loadSpotifyProfileForLobby();
    });

    els.lobbyForm?.addEventListener("submit", async (event) => {
        event.preventDefault();
        clearError();
        const name = els.lobbyNameInput?.value.trim() || "";
        if (!name) {
            showError(t("lobby.err_name"));
            return;
        }
        if (selectedLobbyMethod === "spotify" && !spotifyConnected) {
            showError(t("lobby.err_source"));
            return;
        }

        let sourceValue = "";
        let sourceLabel = "";
        if (selectedLobbySource === "playlist_url") {
            sourceValue = els.lobbyUrlInput?.value.trim() || "";
            if (!sourceValue) {
                showError(t("lobby.err_source"));
                return;
            }
            sourceLabel = "Spotify Playlist";
        } else if (selectedLobbySource === "spotify_playlist") {
            const opt = els.lobbyPlaylistSelect?.selectedOptions[0];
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
            sourceLabel = labelMap[selectedLobbySource] || selectedLobbySource;
        }

        try {
            const res = await fetch(`/api/room/${encodeURIComponent(activeRoom)}/register`, {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    name,
                    source_type: selectedLobbySource,
                    source_value: sourceValue,
                    source_label: sourceLabel,
                    token: playerToken,
                }),
            });
            const data = await res.json();
            if (!res.ok) {
                showError(data.error || "Could not join lobby.");
                return;
            }
            activeRoom = data.room_code;
            playerName = data.player;
            playerToken = data.token;
            saveSession(activeRoom, playerName, playerToken);
            syncRoomUrl(activeRoom);
            els.playerBadgeText.textContent = `${playerName} · ${activeRoom}`;
            els.playerBadge.hidden = false;
            startPolling();
        } catch (err) {
            console.error("Lobby registration error:", err);
            showError("Could not reach the server.");
        }
    });

    onChange(() => {
        if (spotifyConnected && els.spotifyConnectedName) {
            els.spotifyConnectedName.textContent = t("lobby.connected_as", {
                name: spotifyDisplayName,
            });
        }
        resetRenderCaches();
        if (lastState) renderPlayState(lastState);
    });

    // Auto-reconnect if saved session matches current room, or auto-lookup initial room code
    (async () => {
        const params = new URLSearchParams(window.location.search);
        if (params.get("auth_error")) {
            showError(t("lobby.auth_failed"));
            window.history.replaceState({}, "", window.location.pathname);
        }
        const saved = loadSavedSession();
        const targetRoom = initialRoom || (saved ? saved.room : "");

        if (saved && (!initialRoom || saved.room === initialRoom)) {
            activeRoom = saved.room;
            playerName = saved.player;
            playerToken = saved.token;
            const res = await fetch(`/api/room/${encodeURIComponent(activeRoom)}/state`, {
                headers: { "X-Player-Token": playerToken },
            }).catch(() => null);

            if (res && res.ok) {
                const state = await res.json();
                syncRoomUrl(activeRoom);
                els.playerBadgeText.textContent = `${playerName} · ${activeRoom}`;
                els.playerBadge.hidden = false;
                renderPlayState(state);
                startPolling(state.finished ? 2500 : 1000);
                return;
            }
            clearSession();
            playerToken = null;
            playerName = null;
        }

        if (targetRoom && targetRoom.length === 4) {
            els.roomInput.value = targetRoom;
            await fetchRoomInfo(targetRoom);
        }
    })();
})();
