(() => {
    const PLACEHOLDER_ART =
        "data:image/svg+xml;utf8," +
        encodeURIComponent(
            '<svg xmlns="http://www.w3.org/2000/svg" width="300" height="300" viewBox="0 0 300 300">' +
                '<rect width="300" height="300" fill="#181818"/>' +
                '<text x="50%" y="50%" fill="#535353" font-family="sans-serif" font-size="24" text-anchor="middle" dy=".35em">No Cover</text>' +
                "</svg>"
        );

    const MYSTERY_ART =
        "data:image/svg+xml;utf8," +
        encodeURIComponent(
            '<svg xmlns="http://www.w3.org/2000/svg" width="300" height="300" viewBox="0 0 300 300">' +
                '<rect width="300" height="300" fill="#181818"/>' +
                '<circle cx="150" cy="150" r="92" fill="#242424" stroke="#1db954" stroke-width="5"/>' +
                '<text x="50%" y="52%" fill="#1db954" font-family="sans-serif" font-weight="bold" font-size="110" text-anchor="middle" dy=".35em">?</text>' +
                "</svg>"
        );

    const STORAGE_KEY = "spotishuffle_player_session";

    const initialRoom = (document.body.dataset.initialRoom || "").trim().toUpperCase();
    let activeRoom = initialRoom;
    let playerToken = null;
    let playerName = null;
    let pollTimer = null;
    let isSubmittingVote = false;
    let lastRoundIndex = null;

    const els = {
        errorBanner: document.getElementById("player-error"),
        playerBadge: document.getElementById("player-badge"),
        joinScreen: document.getElementById("join-screen"),
        playScreen: document.getElementById("play-screen"),
        finishedScreen: document.getElementById("play-finished-screen"),
        lookupForm: document.getElementById("room-lookup-form"),
        roomInput: document.getElementById("room-code-input"),
        seatPicker: document.getElementById("seat-picker"),
        seatList: document.getElementById("seat-list"),
        pIndex: document.getElementById("p-index"),
        pTotal: document.getElementById("p-total"),
        pRevealTimer: document.getElementById("p-reveal-timer"),
        pRevealSec: document.getElementById("p-reveal-sec"),
        pRevealBar: document.getElementById("p-reveal-bar"),
        pScore: document.getElementById("p-score"),
        pAlbumArt: document.getElementById("p-album-art"),
        pSongTitle: document.getElementById("p-song-title"),
        pSongArtist: document.getElementById("p-song-artist"),
        pSongGuessSection: document.getElementById("p-song-guess-section"),
        pSongPrompt: document.getElementById("p-song-prompt"),
        pSongChoices: document.getElementById("p-song-choices"),
        pArtistGuessSection: document.getElementById("p-artist-guess-section"),
        pArtistChoices: document.getElementById("p-artist-choices"),
        pOwnerGuessSection: document.getElementById("p-owner-guess-section"),
        pChoices: document.getElementById("p-choices"),
        pVoteStatus: document.getElementById("p-vote-status"),
        pSkipSection: document.getElementById("p-skip-section"),
        btnVoteSkip: document.getElementById("btn-vote-skip"),
        pRevealBanner: document.getElementById("p-reveal-banner"),
        pRevealHeadline: document.getElementById("p-reveal-headline"),
        pRevealSub: document.getElementById("p-reveal-sub"),
        pLyricsSection: document.getElementById("p-lyrics-section"),
        btnPLyrics: document.getElementById("btn-p-lyrics"),
        pLyricsBox: document.getElementById("p-lyrics-box"),
        pLeaderboardBox: document.getElementById("p-leaderboard-box"),
        pLeaderboard: document.getElementById("p-leaderboard"),
        pFinalLeaderboard: document.getElementById("p-final-leaderboard"),
        btnRejoinNew: document.getElementById("btn-rejoin-new"),
    };

    function showError(msg) {
        els.errorBanner.textContent = msg;
        els.errorBanner.hidden = false;
    }

    function clearError() {
        els.errorBanner.hidden = true;
        els.errorBanner.textContent = "";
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

    function stopPolling() {
        if (pollTimer) {
            clearInterval(pollTimer);
            pollTimer = null;
        }
    }

    function showScreen(screen) {
        els.joinScreen.hidden = screen !== "join";
        els.playScreen.hidden = screen !== "play";
        els.finishedScreen.hidden = screen !== "finished";
    }

    function renderLeaderboard(container, leaderboard) {
        container.innerHTML = "";
        for (const [idx, entry] of leaderboard.entries()) {
            const row = document.createElement("div");
            row.className = `score-row${entry.player === playerName ? " me-row" : ""}`;

            const left = document.createElement("span");
            left.className = "score-name";
            left.textContent = `#${idx + 1} ${entry.player}`;

            const right = document.createElement("span");
            right.className = "score-right";

            if (entry.round_points > 0) {
                const delta = document.createElement("span");
                delta.className = "score-delta";
                delta.textContent = `+${entry.round_points}`;
                right.appendChild(delta);
            }

            const total = document.createElement("span");
            total.className = "score-val";
            total.textContent = `${entry.score} pts`;
            right.appendChild(total);

            row.append(left, right);
            container.appendChild(row);
        }
    }

    async function fetchRoomInfo(code) {
        clearError();
        const cleanCode = code.trim().toUpperCase();
        if (cleanCode.length !== 4) {
            showError("Enter a 4-letter room code.");
            return;
        }

        try {
            const res = await fetch(`/api/room/${encodeURIComponent(cleanCode)}`);
            const data = await res.json();
            if (!res.ok) {
                els.seatPicker.hidden = true;
                showError(data.error || "Room not found.");
                return;
            }

            activeRoom = data.room_code;
            els.roomInput.value = activeRoom;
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

        for (const name of players) {
            const isMySavedSeat = saved && saved.room === activeRoom && saved.player === name;
            const isTaken = joinedSet.has(name) && !isMySavedSeat;

            const btn = document.createElement("button");
            btn.type = "button";
            btn.className = `choice-btn${isTaken ? " taken" : ""}`;
            btn.disabled = isTaken;
            btn.textContent = isTaken ? `${name} (Taken)` : name;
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

            els.playerBadge.textContent = `${playerName} · ${activeRoom}`;
            els.playerBadge.hidden = false;
            showScreen("play");
            startPolling();
        } catch (err) {
            console.error("Join error:", err);
            showError("Could not join room.");
        }
    }

    async function submitVote(guess, type = "owner") {
        if (isSubmittingVote || !playerToken) return;
        isSubmittingVote = true;
        clearError();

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
            }
            await pollState();
        } catch (err) {
            console.error("Vote error:", err);
            showError("Network error while submitting vote.");
        } finally {
            isSubmittingVote = false;
        }
    }

    function renderPlayState(state) {
        if (state.finished) {
            stopPolling();
            showScreen("finished");
            renderLeaderboard(els.pFinalLeaderboard, state.leaderboard || []);
            return;
        }

        showScreen("play");
        els.pIndex.textContent = state.index;
        els.pTotal.textContent = state.total;
        els.pScore.textContent = state.my_score;

        if (els.pRevealTimer && els.pRevealSec) {
            if (!state.revealed && typeof state.reveal_remaining_s === "number") {
                const totalS = state.reveal_total_s || 30;
                const pct = Math.max(0, Math.min(100, (state.reveal_remaining_s / totalS) * 100));
                els.pRevealSec.textContent = `${state.reveal_remaining_s}s`;
                if (els.pRevealBar) {
                    els.pRevealBar.style.width = `${pct}%`;
                }
                els.pRevealTimer.hidden = false;
            } else {
                els.pRevealTimer.hidden = true;
            }
        }

        const isNewRound = state.index !== lastRoundIndex;
        if (isNewRound) {
            lastRoundIndex = state.index;
            if (els.pLyricsBox && els.btnPLyrics) {
                els.pLyricsBox.hidden = true;
                els.pLyricsBox.textContent = "";
                els.pLyricsBox.dataset.loadedIndex = "";
                els.btnPLyrics.textContent = "🎤 Show Lyrics";
            }
        }

        const hideSong = Boolean(state.guess_song && !state.revealed);
        els.pAlbumArt.hidden = hideSong;
        if (!hideSong) {
            els.pAlbumArt.src = state.image || PLACEHOLDER_ART;
        }
        els.pSongTitle.textContent = hideSong ? "???" : state.title;
        els.pSongArtist.textContent = hideSong ? "Guess the song!" : state.artist;

        // Song guessing section (4 multiple-choice options: title or combined title — artist)
        const hasSongVote = Boolean(state.my_song_vote);
        const showSongChoice = Boolean(state.has_song_choice);
        els.pSongGuessSection.hidden = !showSongChoice;
        if (showSongChoice) {
            if (els.pSongPrompt) {
                els.pSongPrompt.textContent =
                    state.song_mode === "both_combined"
                        ? "Which song & artist?"
                        : "Which song is playing?";
            }
            const songLocked = hasSongVote || state.revealed;
            const correctOption = state.expected_song_option || state.title;
            els.pSongChoices.innerHTML = "";

            for (const titleOption of state.song_options || []) {
                const btn = document.createElement("button");
                btn.type = "button";
                btn.className = "choice-btn";
                btn.textContent = titleOption;
                btn.disabled = songLocked;

                if (state.my_song_vote === titleOption) {
                    btn.classList.add("selected");
                }
                if (state.revealed) {
                    if (titleOption === correctOption) {
                        btn.classList.add("correct-choice");
                    } else if (state.my_song_vote === titleOption && titleOption !== correctOption) {
                        btn.classList.add("wrong-choice");
                    }
                }

                if (!songLocked) {
                    btn.addEventListener("click", () => submitVote(titleOption, "song"));
                }
                els.pSongChoices.appendChild(btn);
            }
        }

        // Artist guessing section (4 multiple-choice options: artist_only or both_separate)
        const hasArtistVote = Boolean(state.my_artist_vote);
        const showArtistChoice = Boolean(state.has_artist_choice);
        els.pArtistGuessSection.hidden = !showArtistChoice;
        if (showArtistChoice) {
            const artistLocked = hasArtistVote || state.revealed;
            els.pArtistChoices.innerHTML = "";

            for (const artistOption of state.artist_options || []) {
                const btn = document.createElement("button");
                btn.type = "button";
                btn.className = "choice-btn";
                btn.textContent = artistOption;
                btn.disabled = artistLocked;

                if (state.my_artist_vote === artistOption) {
                    btn.classList.add("selected");
                }
                if (state.revealed) {
                    if (artistOption === state.artist) {
                        btn.classList.add("correct-choice");
                    } else if (state.my_artist_vote === artistOption && artistOption !== state.artist) {
                        btn.classList.add("wrong-choice");
                    }
                }

                if (!artistLocked) {
                    btn.addEventListener("click", () => submitVote(artistOption, "artist"));
                }
                els.pArtistChoices.appendChild(btn);
            }
        }

        // Owner guessing section
        const hasOwnerVote = Boolean(state.my_owner_vote);
        els.pOwnerGuessSection.hidden = !state.guess_owner;
        if (state.guess_owner) {
            const ownerLocked = hasOwnerVote || state.revealed;
            els.pChoices.innerHTML = "";

            for (const candidate of state.players || []) {
                const btn = document.createElement("button");
                btn.type = "button";
                btn.className = "choice-btn";
                btn.textContent = candidate;
                btn.disabled = ownerLocked;

                if (state.my_owner_vote === candidate) {
                    btn.classList.add("selected");
                }
                if (state.revealed) {
                    const validOwners = Array.isArray(state.owners) ? state.owners : [state.owner];
                    if (validOwners.includes(candidate)) {
                        btn.classList.add("correct-choice");
                    } else if (state.my_owner_vote === candidate && !validOwners.includes(candidate)) {
                        btn.classList.add("wrong-choice");
                    }
                }

                if (!ownerLocked) {
                    btn.addEventListener("click", () => submitVote(candidate, "owner"));
                }
                els.pChoices.appendChild(btn);
            }
        }

        const allMyDone =
            (!state.guess_owner || hasOwnerVote) &&
            (!showSongChoice || hasSongVote) &&
            (!showArtistChoice || hasArtistVote);

        if (!state.revealed) {
            els.pVoteStatus.textContent = allMyDone
                ? `All locked in! (${state.votes_count}/${state.joined_count} ready) — Waiting for reveal...`
                : `${state.votes_count}/${state.joined_count} ready — Faster correct answers earn more points!`;
            els.pVoteStatus.hidden = false;
        } else {
            els.pVoteStatus.hidden = true;
        }

        // Skip vote button: only available after reveal
        if (els.pSkipSection) {
            els.pSkipSection.hidden = !state.revealed;
        }
        if (els.btnVoteSkip && state.revealed) {
            const skipVotes = state.skip_votes || 0;
            const skipNeeded = state.skip_needed || 1;
            const votedSkip = Boolean(state.my_skip_vote);
            els.btnVoteSkip.disabled = votedSkip;
            els.btnVoteSkip.textContent = votedSkip
                ? `✓ Skip Voted (${skipVotes}/${skipNeeded})`
                : `⏭ Vote Skip (${skipVotes}/${skipNeeded})`;
        }

        // Reveal banner & leaderboard
        if (state.revealed) {
            els.pRevealBanner.hidden = false;
            els.pRevealBanner.className = "reveal-banner";

            const earned = state.my_points_earned || 0;
            const breakdown = [];
            if (showSongChoice) {
                const label = state.song_mode === "both_combined" ? "Song & Artist" : "Title";
                breakdown.push(
                    state.my_song_correct
                        ? `${label} ✓ (+${state.my_song_points})`
                        : `${label} ✗ (${state.expected_song_option || state.title})`
                );
            }
            if (showArtistChoice) {
                breakdown.push(
                    state.my_artist_correct
                        ? `Artist ✓ (+${state.my_artist_points})`
                        : `Artist ✗ (${state.artist})`
                );
            }
            if (state.guess_owner) {
                breakdown.push(
                    state.my_owner_correct
                        ? `Owner ✓ (+${state.my_owner_points})`
                        : `Owner ✗ (${state.owner})`
                );
            }

            if (earned > 0) {
                els.pRevealBanner.classList.add("correct");
                els.pRevealHeadline.textContent = `+${earned} pts!`;
            } else if (!hasOwnerVote && !hasSongVote && !hasArtistVote) {
                els.pRevealBanner.classList.add("neutral");
                els.pRevealHeadline.textContent = "Round Revealed (+0 pts)";
            } else {
                els.pRevealBanner.classList.add("wrong");
                els.pRevealHeadline.textContent = "No points this round";
            }
            els.pRevealSub.textContent = breakdown.join(" · ");

            els.pLeaderboardBox.hidden = false;
            renderLeaderboard(els.pLeaderboard, state.leaderboard || []);
            if (els.pLyricsSection) {
                els.pLyricsSection.hidden = false;
            }
        } else {
            els.pRevealBanner.hidden = true;
            els.pLeaderboardBox.hidden = true;
            if (els.pLyricsSection) {
                els.pLyricsSection.hidden = true;
            }
        }
    }

    async function pollState() {
        if (!activeRoom || !playerToken) return;
        try {
            const res = await fetch(`/api/room/${encodeURIComponent(activeRoom)}/state`, {
                headers: { "X-Player-Token": playerToken },
            });
            const data = await res.json();
            if (!res.ok) {
                stopPolling();
                clearSession();
                playerToken = null;
                els.playerBadge.hidden = true;
                showScreen("join");
                showError(data.error || "Session ended. Please rejoin.");
                return;
            }
            renderPlayState(data);
        } catch (err) {
            console.error("State polling error:", err);
        }
    }

    function startPolling() {
        stopPolling();
        pollState();
        pollTimer = setInterval(pollState, 1000);
    }

    // Event bindings
    els.lookupForm.addEventListener("submit", (event) => {
        event.preventDefault();
        fetchRoomInfo(els.roomInput.value);
    });

    els.roomInput.addEventListener("input", () => {
        els.roomInput.value = els.roomInput.value.toUpperCase().replace(/[^A-Z0-9]/g, "");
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

    els.btnPLyrics?.addEventListener("click", async () => {
        if (!els.pLyricsBox) return;
        if (!els.pLyricsBox.hidden) {
            els.pLyricsBox.hidden = true;
            els.btnPLyrics.textContent = "🎤 Show Lyrics";
            return;
        }
        const idxKey = String(lastRoundIndex ?? "");
        if (els.pLyricsBox.dataset.loadedIndex === idxKey && els.pLyricsBox.textContent) {
            els.pLyricsBox.hidden = false;
            els.btnPLyrics.textContent = "🎤 Hide Lyrics";
            return;
        }
        els.btnPLyrics.disabled = true;
        els.btnPLyrics.textContent = "Loading lyrics...";
        try {
            const res = await fetch("/api/lyrics");
            const data = await res.json();
            if (!res.ok) {
                els.pLyricsBox.textContent = data.error || "No lyrics found.";
            } else {
                els.pLyricsBox.textContent = data.lyrics;
                els.pLyricsBox.dataset.loadedIndex = idxKey;
            }
            els.pLyricsBox.hidden = false;
            els.btnPLyrics.textContent = "🎤 Hide Lyrics";
        } catch {
            showError("Failed to load lyrics.");
            els.btnPLyrics.textContent = "🎤 Show Lyrics";
        } finally {
            els.btnPLyrics.disabled = false;
        }
    });

    els.btnRejoinNew.addEventListener("click", () => {
        stopPolling();
        clearSession();
        playerToken = null;
        playerName = null;
        lastRoundIndex = null;
        els.playerBadge.hidden = true;
        els.seatPicker.hidden = true;
        els.roomInput.value = "";
        showScreen("join");
    });

    // Auto-reconnect if saved session matches current room, or auto-lookup initial room code
    (async () => {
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
                els.playerBadge.textContent = `${playerName} · ${activeRoom}`;
                els.playerBadge.hidden = false;
                renderPlayState(state);
                if (!state.finished) startPolling();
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
