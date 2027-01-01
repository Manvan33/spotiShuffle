(() => {
    const { t, icon } = window.SpotiI18n;

    const PLACEHOLDER_ART =
        "data:image/svg+xml;utf8," +
        encodeURIComponent(
            '<svg xmlns="http://www.w3.org/2000/svg" width="300" height="300" viewBox="0 0 300 300">' +
                '<rect width="300" height="300" fill="#181818"/>' +
                '<text x="50%" y="50%" fill="#535353" font-family="sans-serif" font-size="24" text-anchor="middle" dy=".35em">No Cover</text>' +
                "</svg>"
        );

    const likedTrackUris = new Set();

    function spotifyTrackUrl(uri) {
        if (!uri || typeof uri !== "string") return null;
        const m = uri.match(/^spotify:track:([A-Za-z0-9]+)$/);
        return m ? `https://open.spotify.com/track/${m[1]}` : null;
    }

    function buildOutcomeIcons(entry) {
        if (!entry) return null;
        const items = [];
        if (typeof entry.song_correct === "boolean") {
            items.push(["music", t("play.chip_title"), entry.song_correct]);
        }
        if (typeof entry.artist_correct === "boolean") {
            items.push(["mic", t("play.chip_artist"), entry.artist_correct]);
        }
        if (typeof entry.owner_correct === "boolean") {
            items.push(["user", t("play.chip_owner"), entry.owner_correct]);
        }
        if (items.length === 0) return null;

        return items.map(([icoName, label, isOk]) => {
            const badge = document.createElement("span");
            badge.className = `lb-icon ${isOk ? "ok" : "miss"}`;
            badge.title = label;
            badge.setAttribute("aria-label", `${label}: ${isOk ? "OK" : "X"}`);
            badge.innerHTML = icon(icoName);
            return badge;
        });
    }

    function syncLikeButton(btn, uri, { withLabel = false } = {}) {
        if (!btn) return;
        const isLiked = Boolean(uri && likedTrackUris.has(uri));
        const titleText = isLiked ? t("play.liked_track") : t("play.like_track");
        btn.classList.toggle("liked", isLiked);
        btn.setAttribute("aria-pressed", String(isLiked));
        btn.title = titleText;
        btn.setAttribute("aria-label", titleText);
        if (uri) btn.dataset.likeUri = uri;
        btn.dataset.likeWithLabel = withLabel ? "1" : "0";
        const heartHtml = icon(isLiked ? "heartFilled" : "heart");
        if (withLabel) {
            btn.innerHTML = `${heartHtml}<span>${titleText}</span>`;
        } else {
            btn.innerHTML = heartHtml;
        }
    }

    async function toggleLikeTrack(uri, triggerBtn, { asHost = false, onError = null } = {}) {
        if (!uri) return;
        const nextLiked = !likedTrackUris.has(uri);
        if (triggerBtn) triggerBtn.disabled = true;
        try {
            const res = await fetch("/api/track/like", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ uri, liked: nextLiked, as_host: Boolean(asHost) }),
            });
            const data = await res.json();
            if (!res.ok) {
                if (onError) {
                    if (data.needs_reconnect) {
                        onError(t("play.like_need_reconnect"));
                    } else if (data.needs_spotify) {
                        onError(t("play.like_need_spotify"));
                    } else {
                        onError(data.error || "Could not like track.");
                    }
                }
                return;
            }
            if (data.liked) {
                likedTrackUris.add(uri);
            } else {
                likedTrackUris.delete(uri);
            }
            document.querySelectorAll(`[data-like-uri="${CSS.escape(uri)}"]`).forEach((b) => {
                syncLikeButton(b, uri, { withLabel: b.dataset.likeWithLabel === "1" });
            });
        } catch (err) {
            console.error("Like track error:", err);
            if (onError) onError("Network error while liking track.");
        } finally {
            if (triggerBtn) triggerBtn.disabled = false;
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
        for (const [val, label] of [
            [String(stats.rounds_played || 0), t("stats.rounds")],
            [String(stats.total_votes || 0), t("stats.votes")],
            [`${stats.overall_accuracy_pct || 0}%`, t("stats.accuracy")],
        ]) {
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

    function renderEndTracklist(container, tracklist, { asHost = false, onError = null } = {}) {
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
                syncLikeButton(likeBtn, item.uri, { withLabel: false });
                likeBtn.addEventListener("click", () =>
                    toggleLikeTrack(item.uri, likeBtn, { asHost, onError })
                );
                right.appendChild(likeBtn);
            }

            row.append(idxEl, cover, info, right);
            list.appendChild(row);
        }

        container.appendChild(list);
        container.hidden = false;
    }

    function bindCopyJoinButtons(buttons, onFallback = null) {
        if (!buttons) return;
        const list = buttons instanceof Element ? [buttons] : Array.from(buttons);
        list.forEach((btn) => {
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
                    if (onFallback) onFallback(url);
                }
            });
        });
    }

    function populateSpotifyPlaylists(selectEl, playlists, { preserveSelection = false } = {}) {
        if (!selectEl) return;
        const prevVal = preserveSelection ? selectEl.value : "";
        selectEl.innerHTML = "";

        const placeholder = document.createElement("option");
        placeholder.value = "";
        placeholder.textContent = t("lobby.select_playlist");
        selectEl.appendChild(placeholder);

        for (const pl of playlists || []) {
            const opt = document.createElement("option");
            opt.value = pl.id;
            opt.textContent = `${pl.name} (${pl.tracks_total})`;
            opt.dataset.playlistName = pl.name;
            opt.dataset.spotifyGenerated = pl.is_spotify_generated ? "true" : "false";
            selectEl.appendChild(opt);
        }

        if (prevVal) selectEl.value = prevVal;
    }

    function resolveSourceLabel(sourceType) {
        const labelMap = {
            liked_songs: t("lobby.src_liked"),
            top_short: t("lobby.src_top_short"),
            top_medium: t("lobby.src_top_medium"),
            top_long: t("lobby.src_top_long"),
        };
        return labelMap[sourceType] || sourceType;
    }

    window.SpotiUI = {
        PLACEHOLDER_ART,
        spotifyTrackUrl,
        buildOutcomeIcons,
        syncLikeButton,
        toggleLikeTrack,
        renderEndStats,
        renderEndTracklist,
        bindCopyJoinButtons,
        populateSpotifyPlaylists,
        resolveSourceLabel,
    };
})();
