# SongsRoulette (v1.0.0)

A multiplayer Spotify blind-test & playlist-roulette web app (and CLI) that blends players' Spotify playlists, Liked Songs, or Top Tracks, plays them on the host's Spotify device, and lets everyone guess **the song title, artist, and/or playlist owner** from their phone with Kahoot-style speed scoring.

## Highlights

- **Self-serve Multiplayer Lobby**: Players scan the room QR code (with tap-to-zoom) to join via their **Spotify Account** (Liked Songs, Top Tracks 4w/6m/all-time, or personal playlists) or a **public playlist link**. The host can also play directly and toggle admin controls via the wrench icon.
- **Smart Track Selection**: Artist-diversified sampling per player (`15` tracks/player by default) with multiple-choice distractors drawn from the **full unsampled playlist catalog** and automatic parenthetical ellipsis `(...)` for long `(feat. ...)` tags.
- **Server-Side Playback Supervisor**: Auto-reveal (ON by default, shortened to `10s` once everyone votes) and natural track progression run on the server, so locking the host's phone never pauses the game.
- **Real-Time & Mobile-Optimized**:
  - **SSE (`EventSource`)** push sync powered by Gunicorn `gevent` (2,000+ concurrent connections) with `ETag`/`304` fallback and multi-room `RoomRegistry`.
  - **Client-side** reveal countdown and post-reveal track progress bar, 3D 2-flip reveal showcase + deck-swipe skip with a `1.5s` anti-misclick buffer, and mobile GPU performance mode.
  - **Post-reveal actions**: 1-tap **Like on Spotify**, **Lyrics** bottom-sheet (`lrclib.net`), majority **Vote Skip**, and colorblind-friendly outcome icons in the leaderboard.
- **Suspense & Finale**:
  - Scores and rankings are hidden on the **last 3 rounds** (showing only per-criterion hits/misses) until the final podium.
  - **End-of-game highlights**: fun awards (*Own-Playlist Amnesiac*, *Main Character*, *Fastest Fingers*, *Sharpshooter*, *Mystery DJ*, *#1 Fan*, etc.), full played **tracklist with owners & Like buttons**, and **Replay (New Songs)** prioritizing unplayed tracks.
- **Bilingual UI**: Instant **FR / EN** toggle.

## Prerequisites

- Python 3.11+ and [`uv`](https://docs.astral.sh/uv/)
- A **Spotify Premium** account for the host (required by the Spotify Web API for playback control)
- A Spotify Developer app from the [Spotify Developer Dashboard](https://developer.spotify.com/dashboard)

## Quick Start

1. Clone and install dependencies:
   ```bash
   uv sync
   ```
2. Copy `.env.example` to `.env` and set your Spotify credentials:
   ```bash
   cp .env.example .env
   ```
3. Open Spotify on any active device (desktop, mobile, or web player) and start the server:
   ```bash
   uv run python app.py
   ```
4. Open [http://127.0.0.1:5001](http://127.0.0.1:5001) to host or join a room (or run `uv run python main.py` for CLI mode).

### Docker

```bash
docker build -t songsroulette:1.0.0 .
docker run -p 5001:5001 --env-file .env -v songsroulette_data:/data songsroulette:1.0.0
```

## Environment Variables

| Variable | Default | Description |
|---|---|---|
| `SPOTIPY_CLIENT_ID` | *(required)* | Spotify Developer App Client ID |
| `SPOTIPY_CLIENT_SECRET` | *(required)* | Spotify Developer App Client Secret |
| `SPOTIPY_REDIRECT_URI` | `http://127.0.0.1:8888/callback` | Host OAuth callback (use `https://<domain>/auth/host/callback` in prod) |
| `SPOTIPY_PLAYER_REDIRECT_URI` | `<origin>/auth/spotify/callback` | Optional explicit player OAuth redirect URI |
| `SPOTISHUFFLE_HOST` | `127.0.0.1` | Bind host (`0.0.0.0` in Docker) |
| `SPOTISHUFFLE_PORT` | `5001` | Bind port |
| `SPOTISHUFFLE_AUTO_REVEAL_SECONDS` | `30` | Default auto-reveal countdown |
| `SPOTISHUFFLE_SECURE_COOKIES` | `false` | Set `true` behind HTTPS |
| `FLASK_SECRET_KEY` | random | Persistent Flask session secret key |
| `SPOTIPY_CACHE_PATH` | `./.cache` | Host Spotify token cache path (`/data/.cache` in Docker) |
| `SPOTISHUFFLE_PLAYERS_FILE` | `./players.json` | Saved manual players file (`/data/players.json` in Docker) |

## Development & Tests

```bash
# Unit tests (no live Spotify account required)
uv run python -m unittest discover -s tests -v

# Frontend JS syntax check
node --check static/js/i18n.js static/js/play.js static/js/game.js static/js/setup.js static/js/confetti.js
```

For architecture internals, invariants, API contracts, and deployment notes for AI agents / contributors, see **[AGENTS.md](AGENTS.md)**.
