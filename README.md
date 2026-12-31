# SongsRoulette

A Spotify party game / blind-test web app (and CLI) that merges and shuffles multiple players' Spotify playlists, plays tracks on your active Spotify device, and lets everyone guess who added each song (and/or the song title & artist) from their phone while tracking speed-based scores.

## Features

- **Multi-player playlist mixing**: Combines and shuffles tracks from any number of Spotify playlists (including playlists with 100+ tracks via automatic pagination).
- **Spotify playback sync**: Plays, pauses, queues the next song automatically, and detects skips made directly in Spotify.
- **Blind-test mode**: Hides who added each track until revealed manually (`Space`) or via an optional countdown (`Auto Reveal`).
- **Live scoreboard**: Award or remove points per player with automatic ranking.
- **Keyboard shortcuts**: `Space` (Reveal), `P` (Play/Pause), `←` / `→` (Previous/Next).
- **Persistent setup**: Remembers player names and playlist links locally in `players.json` (git-ignored).

## Prerequisites

- Python 3.11+ and [`uv`](https://docs.astral.sh/uv/)
- A **Spotify Premium** account (required by the Spotify Web API for playback control)
- A Spotify Developer app from the [Spotify Developer Dashboard](https://developer.spotify.com/dashboard) with redirect URI `http://127.0.0.1:8888/callback`

## Setup

1. Clone the repository and install dependencies:
   ```bash
   uv sync
   ```
2. Copy `.env.example` to `.env` and fill in your Spotify credentials:
   ```bash
   cp .env.example .env
   ```
3. Open Spotify on any device (desktop, phone, or web player) so an active playback device is available.

## Usage

### Web app
```bash
uv run python app.py
```
Then open [http://127.0.0.1:5001](http://127.0.0.1:5001) in your browser.

### CLI mode
```bash
uv run python main.py
```

## Development & Tests

Run the test suite:
```bash
uv run python -m unittest discover -s tests -v
```

## Project Structure

```text
spotishuffle/
  config.py          # Environment-based configuration
  spotify_client.py  # Lazy Spotipy wrapper with pagination & track filtering
  game.py            # Thread-safe game state, scoring, and players.json store
  web.py             # Flask app factory and HTTP/API routes
  cli.py             # Interactive CLI mode
static/
  css/style.css      # Responsive dark theme
  js/setup.js        # Setup form interactions
  js/game.js         # Playback polling, scoreboard, and shortcuts
templates/
  index.html         # Setup page
  game.html          # Game page
tests/               # Unit tests (no live Spotify account required)
```
