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

    const gameRoot = document.getElementById("game-container");
    const autoRevealSeconds = Number(gameRoot.dataset.autoRevealSeconds || 30);

    let currentSongData = null;
    let revealInterval = null;
    let isAutoRevealEnabled = true;
    let isCurrentlyPlaying = false;
    let pollInterval = null;
    let isTransitioning = false;
    let transitionGraceUntil = 0;
    let toastTimeout = null;

    const els = {
        loading: document.getElementById("loading"),
        songContent: document.getElementById("song-content"),
        finishedContent: document.getElementById("finished-content"),
        albumArt: document.getElementById("album-art"),
        songTitle: document.getElementById("song-title"),
        songArtist: document.getElementById("song-artist"),
        timeRemaining: document.getElementById("time-remaining"),
        revealCountdown: document.getElementById("reveal-countdown"),
        revealCountdownSec: document.getElementById("reveal-countdown-sec"),
        votesStatus: document.getElementById("votes-status"),
        votesCount: document.getElementById("votes-count"),
        skipVotesBadge: document.getElementById("skip-votes-badge"),
        skipVotesCount: document.getElementById("skip-votes-count"),
        playerBox: document.getElementById("player-box"),
        playerName: document.getElementById("player-name"),
        roundResults: document.getElementById("round-results"),
        btnLyrics: document.getElementById("btn-lyrics"),
        btnLyricsLabel: document.getElementById("btn-lyrics-label"),
        lyricsBox: document.getElementById("lyrics-box"),
        songCounterText: document.getElementById("song-counter-text"),
        btnPlayPause: document.getElementById("btn-play-pause"),
        btnPrev: document.getElementById("btn-prev"),
        btnReveal: document.getElementById("btn-reveal"),
        btnAutoReveal: document.getElementById("btn-auto-reveal"),
        btnNext: document.getElementById("btn-next"),
        scoreboardList: document.getElementById("scoreboard-list"),
        awardPoints: document.getElementById("award-points"),
        toastBanner: document.getElementById("toast-banner"),
        joinedSummary: document.getElementById("joined-summary"),
        btnToggleAdmin: document.getElementById("btn-toggle-admin"),
        btnCloseAdmin: document.getElementById("btn-close-admin"),
        hostPlayerView: document.getElementById("host-player-view"),
        hostAdminView: document.getElementById("host-admin-view"),
    };

    let isAdminOpen = false;

    function setAdminOpen(open) {
        isAdminOpen = Boolean(open);
        if (els.hostAdminView) els.hostAdminView.hidden = !isAdminOpen;
        if (els.hostPlayerView) els.hostPlayerView.hidden = isAdminOpen;
        if (els.btnToggleAdmin) {
            els.btnToggleAdmin.classList.toggle("active", isAdminOpen);
            els.btnToggleAdmin.setAttribute("aria-pressed", String(isAdminOpen));
        }
        document.body.classList.toggle("admin-open", isAdminOpen);
    }

    function showToast(message) {
        if (!els.toastBanner) return;
        els.toastBanner.textContent = message;
        els.toastBanner.classList.add("visible");
        if (toastTimeout) clearTimeout(toastTimeout);
        toastTimeout = setTimeout(() => {
            els.toastBanner.classList.remove("visible");
        }, 5000);
    }

    function setPlayPauseButton(playing) {
        isCurrentlyPlaying = playing;
        if (!els.btnPlayPause) return;
        els.btnPlayPause.innerHTML = playing
            ? `${icon("pause")}<span>${t("host.pause")}</span>`
            : `${icon("play")}<span>${t("host.play")}</span>`;
    }

    function stopPolling() {
        if (pollInterval) {
            clearInterval(pollInterval);
            pollInterval = null;
        }
    }

    function clearAutoRevealTimer() {
        if (revealInterval) {
            clearInterval(revealInterval);
            revealInterval = null;
        }
        if (els.revealCountdown) {
            els.revealCountdown.hidden = true;
        }
    }

    function renderRoundResults(results) {
        if (!els.roundResults) return;
        els.roundResults.innerHTML = "";
        if (!Array.isArray(results) || results.length === 0) return;

        for (const r of results) {
            const row = document.createElement("div");
            row.className = `result-row ${r.correct ? "correct" : "wrong"}`;

            const left = document.createElement("span");
            left.className = "result-row-detail";

            const voterStrong = document.createElement("strong");
            voterStrong.textContent = `${r.voter}:`;
            left.appendChild(voterStrong);

            const appendPart = (icoName, text) => {
                const span = document.createElement("span");
                span.className = "result-part";
                span.innerHTML = icon(icoName);
                const txt = document.createElement("span");
                txt.textContent = text;
                span.appendChild(txt);
                left.appendChild(span);
            };

            if (r.song_guess !== null && r.song_guess !== undefined) {
                appendPart("music", `${r.song_guess} (${r.song_correct ? `+${r.song_points}` : "0"})`);
            }
            if (r.artist_guess !== null && r.artist_guess !== undefined) {
                appendPart("mic", `${r.artist_guess} (${r.artist_correct ? `+${r.artist_points}` : "0"})`);
            }
            if (r.owner_guess !== null && r.owner_guess !== undefined) {
                appendPart("user", `${r.owner_guess} (${r.owner_correct ? `+${r.owner_points}` : "0"})`);
            }

            const right = document.createElement("strong");
            right.textContent = r.points > 0 ? `+${formatNumber(r.points)} ${t("play.pts")}` : `0 ${t("play.pts")}`;

            row.append(left, right);
            els.roundResults.appendChild(row);
        }
    }

    function updateMultiplayerBadges(joinedPlayers = [], votedPlayers = []) {
        const joinedSet = new Set(joinedPlayers);
        const votedSet = new Set(votedPlayers);
        const rows = els.scoreboardList.querySelectorAll(".score-row");

        rows.forEach((row) => {
            const player = row.dataset.player;
            const dot = row.querySelector(".status-dot");
            const badge = row.querySelector(".vote-badge");

            if (dot) {
                const isJoined = joinedSet.has(player);
                dot.classList.toggle("online", isJoined);
            }
            if (badge) {
                badge.hidden = !votedSet.has(player);
            }
        });

        if (els.joinedSummary) {
            els.joinedSummary.textContent = t("host.joined_count", {
                joined: joinedPlayers.length,
                total: rows.length,
            });
        }

        if (els.votesStatus && els.votesCount) {
            if (joinedPlayers.length > 0) {
                els.votesStatus.hidden = false;
                const allVoted = votedPlayers.length >= joinedPlayers.length;
                els.votesStatus.classList.toggle("all-voted", allVoted);
                els.votesCount.textContent = `${votedPlayers.length} / ${joinedPlayers.length}${allVoted ? ` — ${t("host.ready")}` : ""}`;
            } else {
                els.votesStatus.hidden = true;
            }
        }
    }

    function renderSong(data) {
        els.loading.style.display = "none";

        if (data.finished) {
            currentSongData = null;
            clearAutoRevealTimer();
            stopPolling();
            els.songContent.style.display = "none";
            els.finishedContent.style.display = "block";
            return false;
        }

        currentSongData = data;
        els.songContent.style.display = "block";
        els.finishedContent.style.display = "none";

        const hideSong = Boolean(data.guess_song && !data.revealed);
        els.songTitle.textContent = hideSong ? "???" : data.title;
        els.songArtist.textContent = hideSong ? t("host.guess_song_prompt") : data.artist;
        els.albumArt.hidden = hideSong;
        if (!hideSong) {
            els.albumArt.src = data.image || PLACEHOLDER_ART;
        }
        els.playerName.textContent = data.player;
        if (els.songCounterText) {
            els.songCounterText.textContent = t("host.song_of", {
                i: data.index,
                total: data.total,
            });
        }
        els.btnPrev.disabled = !data.has_previous;

        els.playerBox.classList.toggle("visible", Boolean(data.revealed));
        if (els.lyricsBox && els.btnLyricsLabel) {
            els.lyricsBox.hidden = true;
            els.lyricsBox.textContent = "";
            els.lyricsBox.dataset.loadedUri = "";
            els.btnLyricsLabel.textContent = t("host.show_lyrics");
        }
        if (!data.revealed) {
            if (els.roundResults) els.roundResults.innerHTML = "";
            updateRoundDeltas({});
        }

        if (isAutoRevealEnabled && !data.revealed) {
            startAutoRevealCountdown();
        } else {
            els.btnAutoReveal.textContent = isAutoRevealEnabled
                ? t("host.auto_reveal_on")
                : t("host.auto_reveal_off");
            els.btnAutoReveal.classList.toggle("active", isAutoRevealEnabled);
        }
        return true;
    }

    async function loadCurrentSong() {
        if (isTransitioning) return;
        isTransitioning = true;
        clearAutoRevealTimer();
        try {
            const response = await fetch("/api/current");
            const data = await response.json();
            if (!renderSong(data)) return;

            transitionGraceUntil = Date.now() + 3500;
            await playSong();
            transitionGraceUntil = Date.now() + 3500;
            if (!pollInterval) {
                pollInterval = setInterval(checkPlaybackStatus, 1000);
            }
        } catch (err) {
            console.error("Failed to load current song:", err);
            showToast("Failed to load current song.");
        } finally {
            isTransitioning = false;
        }
    }

    async function jumpToSong(index) {
        if (isTransitioning) return;
        isTransitioning = true;
        try {
            clearAutoRevealTimer();
            const response = await fetch("/api/jump", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ index }),
            });
            const data = await response.json();
            renderSong(data);
            transitionGraceUntil = Date.now() + 3500;
        } catch (err) {
            console.error("Error jumping to song:", err);
        } finally {
            isTransitioning = false;
        }
    }

    async function checkPlaybackStatus() {
        if (!currentSongData || isTransitioning) return;

        try {
            const res = await fetch("/api/status");
            const data = await res.json();

            if (data.joined_players || data.voted_players) {
                updateMultiplayerBadges(data.joined_players || [], data.voted_players || []);
            }
            if (els.skipVotesBadge && els.skipVotesCount) {
                if ((data.skip_votes || 0) > 0) {
                    els.skipVotesBadge.hidden = false;
                    els.skipVotesCount.textContent = `${data.skip_votes} / ${data.skip_needed}`;
                } else {
                    els.skipVotesBadge.hidden = true;
                }
            }
            if (data.scores) {
                updateScoreboard(data.scores);
            }
            if (
                typeof data.current_index === "number" &&
                data.current_index !== currentSongData.internal_index
            ) {
                await loadCurrentSong();
                return;
            }
            if (data.revealed) {
                els.playerBox.classList.add("visible");
                if (data.revealed_song) {
                    els.songTitle.textContent = data.revealed_song.title;
                    els.songArtist.textContent = data.revealed_song.artist;
                    els.albumArt.hidden = false;
                    els.albumArt.src = data.revealed_song.image || PLACEHOLDER_ART;
                    els.playerName.textContent = data.revealed_song.owner;
                }
                renderRoundResults(data.round_results || []);
                updateRoundDeltas(data.round_points || {}, data.round_outcomes || {});
            } else {
                updateRoundDeltas({}, {});
            }

            if (data.error) return;

            if (data.duration_ms > 0) {
                const remainingMs = Math.max(0, data.duration_ms - data.progress_ms);
                const seconds = Math.floor((remainingMs / 1000) % 60);
                const minutes = Math.floor(remainingMs / 1000 / 60);
                els.timeRemaining.textContent = `${minutes}:${seconds.toString().padStart(2, "0")}`;
            }

            setPlayPauseButton(Boolean(data.is_playing));

            if (Date.now() < transitionGraceUntil) {
                return;
            }

            if (currentSongData.next_uri && data.uri === currentSongData.next_uri) {
                await nextSong(true);
                return;
            }

            if (
                typeof data.playing_index === "number" &&
                data.playing_index !== -1 &&
                data.playing_index !== currentSongData.internal_index
            ) {
                await jumpToSong(data.playing_index);
                return;
            }
        } catch (err) {
            console.error("Polling error:", err);
        }
    }

    async function togglePlayback() {
        const endpoint = isCurrentlyPlaying ? "/api/pause" : "/api/play";
        try {
            const res = await fetch(endpoint, { method: "POST" });
            const data = await res.json();
            if (data.error) showToast(data.error);
        } catch (err) {
            console.error("Playback toggle error:", err);
            showToast("Could not communicate with Spotify.");
        }
    }

    async function playSong() {
        try {
            const res = await fetch("/api/play", { method: "POST" });
            const data = await res.json();
            if (data.error) showToast(data.error);
        } catch (err) {
            console.error("Play song error:", err);
            showToast("Error starting playback.");
        }
    }

    async function revealPlayer() {
        clearAutoRevealTimer();
        els.playerBox.classList.add("visible");
        els.btnAutoReveal.textContent = isAutoRevealEnabled
            ? t("host.auto_reveal_on")
            : t("host.auto_reveal_off");

        try {
            const res = await fetch("/api/reveal", { method: "POST" });
            const data = await res.json();
            if (data.title) els.songTitle.textContent = data.title;
            if (data.artist) els.songArtist.textContent = data.artist;
            if ("image" in data) {
                els.albumArt.hidden = false;
                els.albumArt.src = data.image || PLACEHOLDER_ART;
            }
            if (data.owner) els.playerName.textContent = data.owner;
            if (data.round_results) renderRoundResults(data.round_results);
            if (data.round_points || data.round_outcomes) {
                updateRoundDeltas(data.round_points || {}, data.round_outcomes || {});
            }
            if (data.scores) updateScoreboard(data.scores);
        } catch (err) {
            console.error("Error revealing round:", err);
        }
    }

    function toggleAutoReveal() {
        isAutoRevealEnabled = !isAutoRevealEnabled;
        fetch("/api/auto-reveal", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ enabled: isAutoRevealEnabled }),
        }).catch(() => {});

        if (isAutoRevealEnabled) {
            els.btnAutoReveal.classList.add("active");
            startAutoRevealCountdown();
        } else {
            els.btnAutoReveal.classList.remove("active");
            els.btnAutoReveal.textContent = t("host.auto_reveal_off");
            clearAutoRevealTimer();
        }
    }

    function startAutoRevealCountdown() {
        clearAutoRevealTimer();
        fetch("/api/auto-reveal", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ enabled: true }),
        }).catch(() => {});

        let timeLeft = autoRevealSeconds;
        els.btnAutoReveal.textContent = t("host.auto_reveal_sec", { s: timeLeft });
        if (els.revealCountdown && els.revealCountdownSec) {
            els.revealCountdownSec.textContent = `${timeLeft}s`;
            els.revealCountdown.hidden = false;
        }

        revealInterval = setInterval(() => {
            timeLeft -= 1;
            if (timeLeft <= 0) {
                clearAutoRevealTimer();
                revealPlayer();
            } else {
                els.btnAutoReveal.textContent = t("host.auto_reveal_sec", { s: timeLeft });
                if (els.revealCountdown && els.revealCountdownSec) {
                    els.revealCountdownSec.textContent = `${timeLeft}s`;
                    els.revealCountdown.hidden = false;
                }
            }
        }, 1000);
    }

    async function nextSong(fromSpotifySkip = false) {
        if (isTransitioning) return;
        isTransitioning = true;
        clearAutoRevealTimer();
        try {
            if (!fromSpotifySkip) {
                await fetch("/api/pause", { method: "POST" }).catch(() => {});
            }
            await fetch("/api/next", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                    expected_index: currentSongData ? currentSongData.internal_index : null,
                }),
            });
        } finally {
            isTransitioning = false;
        }
        await loadCurrentSong();
    }

    async function previousSong() {
        if (isTransitioning) return;
        isTransitioning = true;
        clearAutoRevealTimer();
        try {
            await fetch("/api/pause", { method: "POST" }).catch(() => {});
            await fetch("/api/previous", { method: "POST" });
        } finally {
            isTransitioning = false;
        }
        await loadCurrentSong();
    }

    async function updateScore(player, delta) {
        try {
            const res = await fetch("/api/score", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ player, delta }),
            });
            const scores = await res.json();
            if (!scores.error) {
                updateScoreboard(scores);
            }
        } catch (err) {
            console.error("Error updating score:", err);
        }
    }

    function updateRoundDeltas(roundPoints = {}, roundOutcomes = {}) {
        const rows = els.scoreboardList.querySelectorAll(".score-row");
        for (const row of rows) {
            const player = row.dataset.player;
            const iconsEl = row.querySelector(".lb-icons");
            if (iconsEl) {
                const outcome = roundOutcomes[player];
                const items = [];
                if (outcome && typeof outcome.song_correct === "boolean") {
                    items.push(["music", t("play.chip_title"), outcome.song_correct]);
                }
                if (outcome && typeof outcome.artist_correct === "boolean") {
                    items.push(["mic", t("play.chip_artist"), outcome.artist_correct]);
                }
                if (outcome && typeof outcome.owner_correct === "boolean") {
                    items.push(["user", t("play.chip_owner"), outcome.owner_correct]);
                }
                iconsEl.innerHTML = "";
                if (items.length > 0) {
                    for (const [icoName, label, isOk] of items) {
                        const badge = document.createElement("span");
                        badge.className = `lb-icon ${isOk ? "ok" : "miss"}`;
                        badge.title = label;
                        badge.setAttribute("aria-label", `${label}: ${isOk ? "OK" : "X"}`);
                        badge.innerHTML = icon(icoName);
                        iconsEl.appendChild(badge);
                    }
                    iconsEl.hidden = false;
                } else {
                    iconsEl.hidden = true;
                }
            }
            const deltaEl = row.querySelector(".score-delta");
            if (!deltaEl) continue;
            const pts = roundPoints[player] || 0;
            if (pts > 0) {
                deltaEl.textContent = `+${formatNumber(pts)}`;
                deltaEl.hidden = false;
            } else {
                deltaEl.textContent = "";
                deltaEl.hidden = true;
            }
        }
    }

    function updateScoreboard(scores) {
        const rows = Array.from(els.scoreboardList.querySelectorAll(".score-row"));
        for (const row of rows) {
            const player = row.dataset.player;
            if (player in scores) {
                const valEl = row.querySelector(".score-val");
                valEl.dataset.rawScore = String(scores[player]);
                valEl.textContent = formatNumber(scores[player]);
            }
        }

        rows.sort((a, b) => {
            const scoreA = parseInt(a.querySelector(".score-val").dataset.rawScore || "0", 10);
            const scoreB = parseInt(b.querySelector(".score-val").dataset.rawScore || "0", 10);
            return scoreB - scoreA;
        });

        rows.forEach((row) => els.scoreboardList.appendChild(row));
    }

    // Event bindings
    els.btnPlayPause.addEventListener("click", togglePlayback);
    els.btnPrev.addEventListener("click", previousSong);
    els.btnReveal.addEventListener("click", revealPlayer);
    els.btnAutoReveal.addEventListener("click", toggleAutoReveal);
    els.btnNext.addEventListener("click", () => nextSong(false));

    els.btnLyrics?.addEventListener("click", async () => {
        if (!els.lyricsBox || !currentSongData) return;
        if (!els.lyricsBox.hidden) {
            els.lyricsBox.hidden = true;
            if (els.btnLyricsLabel) els.btnLyricsLabel.textContent = t("host.show_lyrics");
            return;
        }
        if (els.lyricsBox.dataset.loadedUri === currentSongData.uri && els.lyricsBox.textContent) {
            els.lyricsBox.hidden = false;
            if (els.btnLyricsLabel) els.btnLyricsLabel.textContent = t("host.hide_lyrics");
            return;
        }
        els.btnLyrics.disabled = true;
        if (els.btnLyricsLabel) els.btnLyricsLabel.textContent = t("host.loading_lyrics");
        try {
            const res = await fetch("/api/lyrics");
            const data = await res.json();
            if (!res.ok) {
                els.lyricsBox.textContent = data.error || t("host.no_lyrics");
            } else {
                els.lyricsBox.textContent = data.lyrics;
                els.lyricsBox.dataset.loadedUri = currentSongData.uri;
            }
            els.lyricsBox.hidden = false;
            if (els.btnLyricsLabel) els.btnLyricsLabel.textContent = t("host.hide_lyrics");
        } catch {
            showToast(t("host.no_lyrics"));
            if (els.btnLyricsLabel) els.btnLyricsLabel.textContent = t("host.show_lyrics");
        } finally {
            els.btnLyrics.disabled = false;
        }
    });

    els.btnToggleAdmin?.addEventListener("click", () => {
        setAdminOpen(!isAdminOpen);
    });

    els.btnCloseAdmin?.addEventListener("click", () => {
        setAdminOpen(false);
    });

    document.querySelectorAll(".copy-join-btn").forEach((btn) => {
        btn.addEventListener("click", async () => {
            const url = btn.dataset.joinUrl;
            if (!url) return;
            const label = btn.querySelector("span");
            try {
                await navigator.clipboard.writeText(url);
                if (label) {
                    label.textContent = t("host.copied");
                    setTimeout(() => {
                        label.textContent = t("host.copy_link");
                    }, 1800);
                }
            } catch {
                showToast(url);
            }
        });
    });

    els.awardPoints.addEventListener("click", (event) => {
        const btn = event.target.closest("button[data-player]");
        if (!btn) return;
        const player = btn.dataset.player;
        const delta = parseInt(btn.dataset.delta, 10);
        if (player && !Number.isNaN(delta)) {
            updateScore(player, delta);
        }
    });

    document.addEventListener("keydown", (event) => {
        const helpModal = document.getElementById("help-modal");
        if (helpModal && !helpModal.hidden) return;
        if (event.key === "Escape" && isAdminOpen) {
            setAdminOpen(false);
            return;
        }
        if (!isAdminOpen) return;
        if (["INPUT", "TEXTAREA", "BUTTON"].includes(document.activeElement?.tagName)) return;

        if (event.code === "Space") {
            event.preventDefault();
            revealPlayer();
        } else if (event.key.toLowerCase() === "p") {
            event.preventDefault();
            togglePlayback();
        } else if (event.key === "ArrowRight") {
            event.preventDefault();
            nextSong(false);
        } else if (event.key === "ArrowLeft" && !els.btnPrev.disabled) {
            event.preventDefault();
            previousSong();
        }
    });

    onChange(() => {
        setPlayPauseButton(isCurrentlyPlaying);
        if (currentSongData && els.songCounterText) {
            els.songCounterText.textContent = t("host.song_of", {
                i: currentSongData.index,
                total: currentSongData.total,
            });
        }
    });

    loadCurrentSong();
})();
