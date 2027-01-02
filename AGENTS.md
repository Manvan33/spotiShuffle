# AGENTS.md — SongsRoulette (SpotiShuffle) v1.0.0

Comprehensive engineering & operations guide for AI coding agents working on this repository.

---

## 1. Project Overview

**SongsRoulette** (package `spotishuffle`, v1.0.0) is a multiplayer Spotify blind-test & playlist-roulette web app built with **Flask + Gunicorn (`gevent`) + Spotipy** on the backend and **vanilla ES6 JS + CSS3** on the frontend (zero frontend build step).

- **Live production URL:** `https://songsroulette.home.manvan.fr/`
- **GitHub repo:** `Manvan33/spotiShuffle` (`main`)
- **Docker stack (homelab):** `/Users/nestor/homelab/stacks/songsroulette` (container `songsroulette`, image `homelab-songsroulette:0.2.0` — note the compose image tag unless updated in the homelab stack)

---

## 2. Repository Map

```text
spotishuffle/
  __init__.py        # __version__ = "1.0.0"
  config.py          # Frozen Config dataclass loaded from env vars + Spotify OAuth scopes
  spotify_client.py  # Lazy Spotipy wrapper: OAuth (host & player), pagination, device targeting, save/remove Liked Songs
  game.py            # Thread-safe GameManager: lobby, artist-diverse sampling, full-pool distractors,
                     # voting, speed scoring, SSE version/subscriber pub-sub, final-3-rounds hidden scores,
                     # replay (unplayed-first), end-game stats/awards & full tracklist
  web.py             # Flask app factory, RoomRegistry (multi-room), adaptive PlaybackSupervisor,
                     # HTTP/API & SSE routes, bounded LRU lyrics cache, static ?v=<hash> cache busting
  cli.py             # Standalone terminal CLI mode

templates/
  landing.html       # Entry page ("Host a Game" vs "Join a Game")
  index.html         # Host lobby & setup (/host): Spotify connect, device status, QR zoom, player list, settings
  game.html          # Host game page (/game): embeds _player_view.html (host plays!) + toggleable admin panel
  play.html          # Mobile player wrapper (/join, /join/<code>): embeds _player_view.html
  _player_view.html  # Shared player UI: join, lobby 2-tabs, waiting room, active round, 2-flip showcase,
                     # client-side progress bar, 1.5s skip guard, sticky bottom bar, lyrics sheet, game over
  _help_modal.html   # Shared FR/EN help modal + QR zoom modal

static/
  css/style.css      # "Midnight Vinyl" dark theme, 3D 2-flip reveal, deck swipe skip, mobile GPU perf mode
  js/i18n.js         # FR/EN dictionary, SVG monochrome icon registry, DOM translator
  js/ui.js           # Shared UI helpers: placeholder art, outcome icons, Spotify Like state/sync,
                     # end-game stats/tracklist renderers, copy link, playlist select & source labels
  js/play.js         # Player & host-play runtime: SSE EventSource + ETag 304 fallback, client-side countdown
                     # & track progress bar, concurrent per-category voting, 2-flip reveal state machine,
                     # 1.5s skip guard, parenthetical title ellipsis, Spotify Like, replay, end stats & tracklist
  js/game.js         # Host admin panel runtime: playback controls, scoreboard, lyrics, like, replay
  js/setup.js        # Host lobby polling, host Spotify status/self-register, async setup progress bar
  js/confetti.js     # Dependency-free canvas confetti (mobile dpr=1, low-core particle scaling)
  js/help.js         # Help modal & QR zoom modal controller
  js/landing.js      # Landing page room-code form handler (no inline scripts for strict CSP)

tests/
  test_game.py       # Unit tests for GameManager & PlayerStore
  test_spotify_client.py # Unit tests for SpotifyService (mocked Spotipy)
  test_web.py        # Flask test client tests (routes, OAuth, SSE, ETag 304, RoomRegistry, supervisor)
```

---

## 3. Core Architecture & Invariants (Do Not Break)

### 3.1 Multi-Room & Real-Time State Sync
- **`RoomRegistry`** ([spotishuffle/web.py](spotishuffle/web.py)): stores `room_code -> GameManager` with automatic idle eviction (> 2 h). Always look up `/api/room/<room_code>/*` via `room_registry.get_by_code(room_code)` and host endpoints via `_resolve_host_game()`.
- **State versioning & SSE pub-sub** ([spotishuffle/game.py](spotishuffle/game.py)):
  - Every state mutation in `GameManager` **MUST** call `self._bump_version_locked()` while holding `self._lock`.
  - `_bump_version_locked()` increments `_state_version`, updates `_last_activity_at`, and notifies all `queue.Queue` SSE subscribers (non-blocking).
  - `GET /api/room/<code>/stream` streams `event: state` only when `state_version` changes (with `X-Accel-Buffering: no` for reverse proxies and 25 s `: ping` keepalives).
  - `GET /api/room/<code>/state` supports `ETag: W/"v<state_version>"` + `If-None-Match` → `304 Not Modified` as automatic fallback.
- **Gunicorn worker**: `Dockerfile` runs `gunicorn --worker-class gevent --worker-connections 2000 --workers 1`.
  - **Invariant:** `gunicorn` 27's `gevent` worker imports `packaging` at startup — keep both `gevent` and `packaging` in `pyproject.toml` / `uv.lock`.
  - Keep `--workers 1` unless state + pub/sub is moved to Redis (state is in-memory per process).

### 3.2 Server-Side Playback & Auto-Reveal
- **`PlaybackSupervisor`** ([spotishuffle/web.py](spotishuffle/web.py)): runs in a single daemon thread so locking the host's mobile phone never stalls auto-reveal or natural track transitions.
  - Every tick (1 s): runs `check_auto_reveal()` across **all** active rooms (pure in-memory, 0 Spotify API calls).
  - Adaptive Spotify polling: polls `current_playback()` every **6 s** mid-track, tightening to **1.5 s** in the last 12 s of a track (~80% fewer Spotify API calls).
  - In unit tests (`start_playback_supervisor=False`), `spotify_poll_interval` defaults to `0.0` so `sup.tick()` is deterministic.
- **All-voted 10 s cap**: in `GameManager._maybe_shorten_reveal_deadline_locked()`, once every joined player has completed all active challenges, if `remaining > 10s`, the auto-reveal deadline is shortened to `now + 10s` (never extended if `<= 10s`).
- **Spotify playback reliability**: avoid sending an extra `pause` before switching tracks (causes mobile audio-focus drops on Android/iOS); target active device explicitly via `get_preferred_device_id()`.

### 3.3 Gameplay Rules & Anti-Spoiler Guarantees
- **Artist-diverse sampling + full-pool distractors**: `start_new_game()` keeps the full deduplicated catalog in `_distractor_pool` (and raw per-player tracks in `_raw_songs`) *before* sampling `songs_per_player` via `_sample_diverse_songs()` (randomized round-robin by normalized primary artist).
- **Replay (`POST /api/replay`)**: `replay_with_new_songs()` tracks `_previously_played_uris`, prefers unplayed tracks per player, preserves room code & connected player tokens, increments `game_id`, and resets scores.
- **No spoiler leaks before reveal**:
  - `title`, `artist`, `image` are `None` when `guess_song` is enabled and `not revealed`.
  - `uri`, `duration_ms`, `round_elapsed_s` are **only** included in `get_player_state()` once `self._round_revealed` is `True`.
- **Final-3-rounds suspense**: `_is_final_stretch_locked()` returns `True` when `total > 3` and `total - current_index <= 3`. During those rounds, `hide_scores: True` masks `my_score`, `my_points_earned`, and leaderboard scores, sorts rows alphabetically, and exposes only per-criterion booleans (`song_correct`, `artist_correct`, `owner_correct`). Full scores return at `finished: True`.
- **Parenthetical title ellipsis**: `shortenTitleParens()` in `static/js/play.js` shortens `(inner)` with `inner.length > 14` to `(...)` on choice buttons only (with collision safeguard), while sending the raw full title to `/api/room/<code>/vote`.

### 3.4 Frontend Performance & UX Invariants
- **Concurrent voting**: `play.js` uses `submittingVoteTypes` (`Set` per category: `song`, `artist`, `owner`) — **never** a single global boolean lock — plus optimistic instant selection feedback so rapid mobile taps never get dropped.
- **Zero-shift choice badges**: `.choice-mark` is `position: absolute; top: -6px; right: -6px;` so clicking a button never steals horizontal width or wraps text onto a new line.
- **Client-side timers**: both the `30s → 0s` reveal countdown (anchored to `reveal_deadline_epoch_ms`) and the post-reveal track progress bar (anchored to `round_elapsed_s` / `duration_ms`) tick locally at 250 ms with zero server traffic.
- **Mobile GPU budget (old Samsung / Android)**:
  - Keep `@media (hover: none), (max-width: 768px)` disabling `backdrop-filter: blur(...)` on `.card`, `.sticky-bottom-bar`, `.modal-backdrop`.
  - Animate only `transform` and `opacity` in hot keyframes (avoid animating `box-shadow` or `filter: blur(...)`).
  - Keep `confetti.js` at `dpr = 1` on touch/mobile and reduced particle count on low-core devices.
  - Keep `spotify_client.py` preferring `images[1]` (`300×300`) over `images[0]` (`640×640`).
- **Static cache busting**: `web.py` computes a SHA-256 content hash of `static/` at boot (`@app.url_defaults` appends `?v=<hash>`) and serves `/static/*` with `SEND_FILE_MAX_AGE_DEFAULT = 31536000`.
- **Memory bounds**: `lyrics_cache` is an LRU `OrderedDict` capped at 500 entries (guarded by `lyrics_lock`); `pending_host_oauth` (500), `host_oauth_tokens` (2 000), and `player_oauth_tokens` (2 000) prune expired entries and evict oldest entries.
- **Security invariants (public deployment)**:
  - **Host room ownership & OAuth isolation**: In web OAuth mode (`uses_web_oauth() is True`), host tokens live only in memory per browser session (`host_spotify_oauth_id`) and room (`room_host_oauth`) — `/data/.cache` and `/data/players.json` are never read or written. `_resolve_host_game()` strictly checks `session["host_room_code"]` + `session["host_session_id"]` against `room_owner_sessions` (never accepts `?room=` or `X-Room-Code`).
  - **OAuth Login CSRF & redirects**: Both host and player OAuth callbacks require exact session-bound `state` matching (constant-time `hmac.compare_digest`), and `next` is validated by `_is_safe_local_redirect()`.
  - **CSRF & HTTP hardening**: Mutating requests reject cross-site `Sec-Fetch-Site` / `Origin` / `Referer`; `after_request` sets strict CSP (`script-src 'self'`), `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, `Permissions-Policy`, HSTS (when `secure_cookies`), and `Cache-Control: no-store` on `/api/` and `/auth/`. `ProxyFix` sets `x_host=0, x_prefix=0`; set `SPOTISHUFFLE_PUBLIC_URL` in production for canonical invite/QR URLs.
  - **DoS & session limits**: `MAX_CONTENT_LENGTH = 256 KB`, `MAX_ROOMS = 250` (`SPOTISHUFFLE_MAX_ROOMS`, lobbies idle-evicted at 20 min, games at 2 h), `MAX_LOBBY_PLAYERS = 30`, playlist `max_fetch = 300`, guest `playlist_url` enforces `require_public=True`, sliding-window `RateLimiter`, SSE connection caps (3/token, 15/IP, 60/room), and server-minted player tokens only (rejecting client-chosen fixation).
  - **Accessibility**: `.lb-icon.miss` uses muted grey (not red) so colorblind players can distinguish hit vs miss clearly; `prefers-reduced-motion: reduce` disables animations.

---

## 4. API & Route Reference

### Pages
| Route | Purpose |
|---|---|
| `GET /` | Landing page (`landing.html`) |
| `GET /host` | Host lobby & setup (`index.html`). Pass `?new=1` to force a fresh room. |
| `GET /game` | Host play view + toggleable admin controls (`game.html`) |
| `GET /join`, `GET /join/<room_code>` | Mobile player page (`play.html`) |
| `GET /healthz` | Healthcheck (`{"status": "ok"}`) |

### OAuth & Spotify
| Route | Purpose |
|---|---|
| `GET /auth/host/login` | Host Spotify OAuth login (web flow) |
| `GET /auth/spotify/login` | Per-player Spotify OAuth login |
| `GET /auth/spotify/callback`, `/auth/host/callback` | Shared OAuth callback (dispatches via `state`) |
| `GET /api/host/spotify` | Host connection status, playlists, available/active devices |
| `POST /api/host/spotify/logout` | Clears host `.cache` token |
| `GET /api/spotify/me` | Connected player's Spotify profile & playlists |
| `POST /api/spotify/logout` | Clears player's session Spotify token |
| `POST /api/track/like` | Save/remove track in Spotify Liked Songs (`{uri, liked, as_host}`) |

### Lobby & Setup
| Route | Purpose |
|---|---|
| `GET /api/lobby/state` | Current room code, join URL, `lobby_players` |
| `DELETE /api/lobby/player/<name>` | Remove a player from the lobby |
| `POST /api/room/<code >/register` | Player (or host via `use_host_spotify`) self-registration |
| `POST /api/setup/start` | Async background track loading + game start |
| `GET /api/setup/progress` | Poll setup job progress (`idle`/`auth`/`loading`/`done`/`error`) |
| `GET /api/qr.svg` | Dynamic SVG QR code for `/join/<room_code>` |

### Gameplay (Player & Host)
| Route | Auth | Purpose |
|---|---|---|
| `GET /api/room/<code>` | None | Room info (lobby vs started, players, joined) |
| `POST /api/room/<code>/join` | None | Claim a seat, returns `token` |
| `GET /api/room/<code>/state` | `X-Player-Token` / `?token=` | Full player state (supports `ETag` / `304`) |
| `GET /api/room/<code>/stream` | Cookie / `X-Player-Token` | SSE push stream (`event: state`, `event: closed`; capped per token/IP/room) |
| `GET /api/room/<code>/lyrics` | Cookie / `X-Player-Token` / Host | Post-reveal plain lyrics from `lrclib.net` (LRU cached, room-isolated) |
| `POST /api/room/<code>/vote` | `X-Player-Token` | Lock vote `{guess, type: "owner"|"song"|"artist"}` |
| `POST /api/room/<code>/skip` | `X-Player-Token` | Vote skip (post-reveal, strict majority advances) |
| `GET /api/current` | Host | Current song payload (or `finished` stats + tracklist) |
| `GET /api/status` | Host | Cached Spotify playback + host multiplayer state |
| `POST /api/play`, `/api/pause` | Host | Start/resume or pause Spotify playback |
| `POST /api/next`, `/api/previous`, `/api/jump` | Host | Manual round navigation |
| `POST /api/reveal`, `/api/auto-reveal` | Host | Reveal round / toggle auto-reveal |
| `POST /api/replay` | Host | Start new round with same playlists, prioritizing unplayed songs |
| `POST /api/score` | Host | Manual score adjustment `{player, delta}` |
| `GET /api/lyrics` | Post-reveal | Fetch plain lyrics from `lrclib.net` (LRU cached) |

---

## 5. Development, Testing & Deployment

### Local Validation (run before every commit or deploy)
```bash
# 1. JS syntax checks
node --check static/js/i18n.js && node --check static/js/ui.js && node --check static/js/play.js && node --check static/js/game.js && node --check static/js/setup.js && node --check static/js/confetti.js && node --check static/js/help.js && node --check static/js/landing.js

# 2. Python unit & security tests (no live Spotify needed)
uv run python -m unittest discover -s tests -v

# 3. Whitespace / patch hygiene
git diff --check
```

### Deploying to Production (Homelab Docker)
> **Important:** Never rebuild/restart production while a live game is in progress unless the user explicitly asks to redeploy — container restart clears in-memory rooms.

```bash
docker build -t homelab-songsroulette:0.2.0 /Users/nestor/deploy/spotiShuffle
cd /Users/nestor/homelab/stacks/songsroulette && docker compose up -d --force-recreate
# Verify health & HTTPS
docker inspect --format '{{.State.Status}} {{if .State.Health}}{{.State.Health.Status}}{{end}}' songsroulette
curl -fsS https://songsroulette.home.manvan.fr/healthz
```

---

## 6. Known Operational Notes & Gotchas

- **Spotify Scopes** ([spotishuffle/config.py](spotishuffle/config.py)): adding a new scope requires existing users to reconnect Spotify once because `has_cached_token()` verifies `required.issubset(granted)`. Current scopes include `user-library-modify` for track liking.
- **Spotify Jam**: if the host is in an active Spotify Jam, Spotify's playback API can conflict with `start_playback()` / `add_to_queue()`. Leave any Jam before hosting.
- **Editorial / Algorithmic Playlists (`37i9dQ...`)**: Spotify blocks Web API access to some Spotify-generated playlists (Wrapped, Daylist, Mixes) with HTTP 404. The UI guides players to use **Liked Songs** or **Top Tracks** instead.
- **Read-only rootfs in container**: Gunicorn's control socket warns about `/home/app` being read-only; this is harmless because `/tmp` (`--worker-tmp-dir /tmp`) and `/data` (volume `songsroulette_data`) are writable.
