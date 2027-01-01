"""Flask web application factory and HTTP/API routes for SpotiShuffle."""

from __future__ import annotations

import hashlib
import hmac
import io
import logging
import re
import secrets
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import requests
import segno
from flask import Flask, Response, flash, jsonify, redirect, render_template, request, session, url_for
from spotipy.exceptions import SpotifyException
from spotipy.oauth2 import SpotifyOauthError
from werkzeug.middleware.proxy_fix import ProxyFix

from spotishuffle.config import BASE_DIR, Config
from spotishuffle.game import DEFAULT_SONGS_PER_PLAYER, SONG_MODES, GameManager, PlayerStore
from spotishuffle.spotify_client import PLAYER_SOURCE_TYPES, Song, SpotifyService

logger = logging.getLogger(__name__)


def _is_strict_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _compute_static_version(static_dir: Path) -> str:
    """Compute a short content hash of static assets for automatic cache busting."""
    digest = hashlib.sha256()
    if static_dir.exists():
        for path in sorted(p for p in static_dir.rglob("*") if p.is_file()):
            digest.update(str(path.relative_to(static_dir)).encode("utf-8"))
            digest.update(path.read_bytes())
    return digest.hexdigest()[:10]


def _validate_player_name(name: str) -> str | None:
    """Validate a player display name against empty, angle-bracket, or overly long input."""
    if not name:
        return "Please enter your name."
    if len(name) > 64:
        return "Player name must be 64 characters or fewer."
    if re.search(r"[<>]", name):
        return "Player name cannot contain '<' or '>'."
    return None


def _parse_songs_per_player(raw: Any) -> int | None:
    """Parse songs-per-player setting: positive int, or None for unlimited (0 / 'all')."""
    if raw is None or raw == "":
        return DEFAULT_SONGS_PER_PLAYER
    if isinstance(raw, bool):
        return DEFAULT_SONGS_PER_PLAYER
    try:
        val = int(raw)
    except (TypeError, ValueError):
        return DEFAULT_SONGS_PER_PLAYER
    return None if val <= 0 else val


def _fetch_lyrics(title: str, artist: str, duration_ms: int = 0) -> str | None:
    """Fetch plain lyrics from lrclib.net (free, no API key required)."""
    clean_title = re.sub(r"\s*[\(\[][^\)\]]*[\)\]]", "", title)
    clean_title = re.sub(r"\s+-\s+.*$", "", clean_title).strip() or title
    primary_artist = artist.split(",")[0].strip() or artist

    params: dict[str, Any] = {
        "track_name": clean_title,
        "artist_name": primary_artist,
    }
    if duration_ms > 0:
        params["duration"] = round(duration_ms / 1000)

    try:
        res = requests.get("https://lrclib.net/api/get", params=params, timeout=5)
        if res.status_code == 200:
            data = res.json()
            if data.get("plainLyrics"):
                return str(data["plainLyrics"])
    except Exception as exc:
        logger.debug("lrclib /api/get failed: %s", exc)

    try:
        res = requests.get(
            "https://lrclib.net/api/search",
            params={"q": f"{clean_title} {primary_artist}"},
            timeout=5,
        )
        if res.status_code == 200:
            items = res.json()
            if isinstance(items, list):
                for item in items:
                    if isinstance(item, dict) and item.get("plainLyrics"):
                        return str(item["plainLyrics"])
    except Exception as exc:
        logger.debug("lrclib /api/search failed: %s", exc)

    return None


class PlaybackSupervisor:
    """Server-side background loop that drives auto-reveal and Spotify track progression.

    Runs independently of the host browser so locking the host's phone never freezes
    auto-reveal or natural song transitions.
    """

    def __init__(
        self,
        game: GameManager,
        spotify: SpotifyService,
        start_playback_fn: Callable[[], str],
        *,
        clock: Callable[[], float] | None = None,
        poll_interval: float = 1.0,
    ) -> None:
        self._game = game
        self._spotify = spotify
        self._start_playback_fn = start_playback_fn
        self._clock = clock or time.monotonic
        self._poll_interval = max(0.25, float(poll_interval))

        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._transition_grace_until: float = 0.0
        self._near_end_index: int | None = None

        self._cached_playback: dict[str, Any] | None = None
        self._cache_ts: float = 0.0
        self._cache_error: str | None = None

    def start(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop_event.clear()
            self._thread = threading.Thread(
                target=self._run,
                name="songsroulette-playback-supervisor",
                daemon=True,
            )
            self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()

    def note_transition(self, grace_seconds: float = 3.5) -> None:
        """Suppress auto-advance briefly while Spotify Connect settles on a new track."""
        with self._lock:
            self._transition_grace_until = max(
                self._transition_grace_until, self._clock() + grace_seconds
            )
            self._near_end_index = None
            self._cache_ts = 0.0

    def get_cached_playback(
        self, max_age: float = 1.5
    ) -> tuple[bool, dict[str, Any] | None, str | None]:
        """Return (hit, playback, error) if the background loop fetched recently."""
        with self._lock:
            if self._cache_ts > 0 and (self._clock() - self._cache_ts) <= max_age:
                return True, self._cached_playback, self._cache_error
            return False, None, None

    def _run(self) -> None:
        while not self._stop_event.is_set():
            try:
                self.tick()
            except Exception as exc:
                logger.debug("PlaybackSupervisor tick error: %s", exc)
            self._stop_event.wait(self._poll_interval)

    def tick(self) -> str:
        """Run one server-side game & playback synchronization step."""
        if not self._game.is_active_round:
            with self._lock:
                self._cached_playback = None
                self._cache_ts = 0.0
                self._cache_error = None
                self._near_end_index = None
            return "idle"

        # 1. Server-side auto-reveal (works even when host screen is off)
        self._game.check_auto_reveal()

        # 2. Poll Spotify playback state once per tick
        try:
            playback = self._spotify.current_playback()
            with self._lock:
                self._cached_playback = playback
                self._cache_ts = self._clock()
                self._cache_error = None
        except Exception as exc:
            with self._lock:
                self._cache_error = str(exc)
                self._cache_ts = self._clock()
            logger.debug("Supervisor playback poll failed: %s", exc)
            return "poll_error"

        if not playback:
            return "no_playback"

        with self._lock:
            in_grace = self._clock() < self._transition_grace_until
        if in_grace:
            return "grace"

        song = self._game.get_current_song()
        if song is None:
            return "idle"

        internal_idx = self._game.current_index
        next_uri = self._game.get_next_song_uri()
        item = playback.get("item") or {}
        current_uri = item.get("uri")
        is_playing = bool(playback.get("is_playing"))
        progress_ms = int(playback.get("progress_ms") or 0)
        duration_ms = int(item.get("duration_ms") or 0)

        if current_uri == song.uri and duration_ms > 0 and progress_ms >= max(0, duration_ms - 6000):
            with self._lock:
                self._near_end_index = internal_idx

        # Case A: Spotify naturally transitioned to the queued next track
        if next_uri and current_uri == next_uri:
            self._game.advance(expected_index=internal_idx)
            self.note_transition()
            try:
                self._start_playback_fn()
            except Exception as exc:
                logger.debug("Supervisor queue-next after natural advance failed: %s", exc)
            return "advanced_next_uri"

        # Case B: User skipped on Spotify to another track in the game queue
        playing_index = self._game.find_playing_index(current_uri)
        if playing_index != -1 and playing_index != internal_idx:
            self._game.jump_to(playing_index)
            self.note_transition()
            return "jumped"

        # Case C: Track ended and stopped on Spotify (e.g. last song or device didn't auto-play next)
        with self._lock:
            was_near_end = self._near_end_index == internal_idx
        if current_uri == song.uri and not is_playing and progress_ms == 0 and was_near_end:
            self._game.advance(expected_index=internal_idx)
            self.note_transition()
            if self._game.get_current_song() is not None:
                try:
                    self._start_playback_fn()
                except Exception as exc:
                    logger.debug("Supervisor start-next after track end failed: %s", exc)
            return "advanced_track_ended"

        return "ok"


def create_app(
    config: Config | None = None,
    spotify: SpotifyService | None = None,
    game: GameManager | None = None,
    player_store: PlayerStore | None = None,
    *,
    start_playback_supervisor: bool | None = None,
) -> Flask:
    """Create and configure the SpotiShuffle Flask application."""
    cfg = config or Config()
    sp = spotify or SpotifyService(cfg)
    gm = game or GameManager(scoring_window_seconds=cfg.auto_reveal_seconds)
    store = player_store or PlayerStore(cfg.players_file)
    # Auto-start the server-side playback loop in production (when no mock spotify is injected)
    should_start_supervisor = (
        start_playback_supervisor if start_playback_supervisor is not None else (spotify is None)
    )

    app = Flask(
        __name__,
        template_folder=str(BASE_DIR / "templates"),
        static_folder=str(BASE_DIR / "static"),
    )
    app.secret_key = cfg.secret_key
    app.config["SESSION_COOKIE_HTTPONLY"] = True
    app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
    app.config["SESSION_COOKIE_SECURE"] = cfg.secure_cookies
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=1)  # type: ignore[method-assign]

    static_version = _compute_static_version(BASE_DIR / "static")

    @app.url_defaults
    def _add_static_version(endpoint: str, values: dict[str, Any]) -> None:
        if endpoint == "static" and "v" not in values:
            values["v"] = static_version

    setup_lock = threading.Lock()
    oauth_lock = threading.Lock()
    pending_host_oauth: dict[str, Any] = {
        "state": None,
        "event": None,
        "error": None,
        "redirect_to": None,
    }
    player_oauth_tokens: dict[str, dict[str, Any]] = {}
    lyrics_cache: dict[str, str | None] = {}

    def _clear_host_cache() -> None:
        clear_fn = getattr(sp, "clear_cached_token", None)
        if callable(clear_fn):
            clear_fn()
        else:
            cfg.cache_path.unlink(missing_ok=True)

    def _get_player_redirect_uri() -> str:
        if cfg.player_redirect_uri:
            return cfg.player_redirect_uri
        return f"{request.host_url.rstrip('/')}/auth/spotify/callback"

    def _get_fresh_player_token(oauth_id: str | None) -> tuple[dict[str, Any] | None, str | None]:
        if not oauth_id:
            return None, None
        with oauth_lock:
            record = player_oauth_tokens.get(oauth_id)
            if not record:
                return None, None
            token_info = dict(record["token_info"])
            redirect_uri = record["redirect_uri"]
            display_name = record.get("display_name")

        expires_at = int(token_info.get("expires_at") or 0)
        if expires_at and expires_at - int(time.time()) < 60 and token_info.get("refresh_token"):
            try:
                oauth = sp.create_player_oauth(redirect_uri=redirect_uri)
                refreshed = oauth.refresh_access_token(token_info["refresh_token"])
                if refreshed:
                    token_info = refreshed
                    with oauth_lock:
                        if oauth_id in player_oauth_tokens:
                            player_oauth_tokens[oauth_id]["token_info"] = token_info
            except Exception as exc:
                logger.warning("Failed to refresh player Spotify token: %s", exc)
                return None, None
        return token_info, display_name
    setup_state: dict[str, Any] = {
        "status": "idle",
        "step": "",
        "detail": "",
        "percent": 0,
        "completed_players": 0,
        "total_players": 0,
        "tracks_loaded": 0,
        "auth_url": None,
        "warnings": [],
        "error": None,
    }

    def _set_setup_state(**updates: Any) -> None:
        with setup_lock:
            setup_state.update(updates)

    def _run_setup_job(
        player_sources: list[dict[str, Any]],
        *,
        guess_owner: bool = True,
        guess_song: bool = False,
        song_mode: str = "both_separate",
        songs_per_player: int | None = DEFAULT_SONGS_PER_PLAYER,
        preserve_lobby: bool = True,
    ) -> None:
        total = len(player_sources)
        all_songs: list[Song] = []
        failed_players: list[str] = []
        players_map: dict[str, str] = {}

        if not sp.has_cached_token():
            is_web_oauth = callable(getattr(sp, "uses_web_oauth", None)) and (
                sp.uses_web_oauth() is True
            )
            if is_web_oauth:
                host_state = f"host_{secrets.token_urlsafe(16)}"
                ev = threading.Event()
                with oauth_lock:
                    pending_host_oauth.update(
                        {
                            "state": host_state,
                            "event": ev,
                            "error": None,
                            "redirect_to": None,
                        }
                    )
                auth_url = sp.get_authorize_url(state=host_state)
                _set_setup_state(
                    status="auth",
                    step="Waiting for Spotify login...",
                    detail="Click the button below to authorize Spotify in your browser.",
                    percent=5,
                    auth_url=auth_url,
                )
                completed = ev.wait(timeout=300)
                with oauth_lock:
                    err = pending_host_oauth.get("error")
                    if pending_host_oauth.get("event") is ev:
                        pending_host_oauth["state"] = None
                        pending_host_oauth["event"] = None
                if not completed or err or not sp.has_cached_token():
                    _set_setup_state(
                        status="error",
                        step="Spotify authentication failed",
                        detail="",
                        percent=0,
                        auth_url=None,
                        error=err or "Spotify authentication timed out. Please try again.",
                    )
                    return
                _set_setup_state(auth_url=None)
            else:
                auth_url = sp.get_authorize_url()
                _set_setup_state(
                    status="auth",
                    step="Waiting for Spotify login...",
                    detail="Click the button below to authorize Spotify in your browser.",
                    percent=5,
                    auth_url=auth_url,
                )
                try:
                    sp.ensure_authenticated()
                except SpotifyOauthError as exc:
                    logger.warning("Spotify OAuth error: %s", exc)
                    if "invalid_grant" in str(exc):
                        _clear_host_cache()
                    _set_setup_state(
                        status="error",
                        step="Spotify authentication failed",
                        detail="",
                        percent=0,
                        auth_url=None,
                        error="Spotify authentication failed. Please try again.",
                    )
                    return
                _set_setup_state(auth_url=None)

        for idx, entry in enumerate(player_sources, start=1):
            player = entry["name"]
            source_type = entry.get("source_type", "playlist_url")
            source_value = entry.get("source_value", "")
            token_info = entry.get("token_info")
            players_map[player] = source_value or source_type

            base_percent = int(((idx - 1) / total) * 90)
            _set_setup_state(
                status="loading",
                step=f"Loading tracks {idx}/{total}: {player}",
                detail=f"{len(all_songs)} tracks loaded so far...",
                percent=max(10, base_percent),
                completed_players=idx - 1,
                total_players=total,
                tracks_loaded=len(all_songs),
            )

            def _on_page(player_count: int, _player: str = player, _idx: int = idx) -> None:
                running_total = len(all_songs) + player_count
                _set_setup_state(
                    status="loading",
                    step=f"Loading tracks {_idx}/{total}: {_player}",
                    detail=f"{running_total} tracks loaded so far...",
                    tracks_loaded=running_total,
                )

            try:
                if source_type == "playlist_url" and not token_info:
                    playlist_songs = sp.fetch_playlist_songs(player, source_value, on_progress=_on_page)
                else:
                    playlist_songs = sp.fetch_user_source_songs(
                        player,
                        source_type,
                        source_value,
                        token_info=token_info,
                        on_progress=_on_page,
                    )
                if not playlist_songs:
                    failed_players.append(f"{player} (no playable tracks)")
                else:
                    all_songs.extend(playlist_songs)
            except SpotifyOauthError as exc:
                logger.warning("Spotify OAuth error while loading %s: %s", player, exc)
                if not token_info and "invalid_grant" in str(exc):
                    _clear_host_cache()
                _set_setup_state(
                    status="error",
                    step="Spotify authentication failed",
                    detail="",
                    percent=0,
                    error="Spotify session expired (refresh token revoked). Click Start Game again to re-authenticate.",
                )
                return
            except SpotifyException as exc:
                logger.warning("Error loading source for %s (%s): %s", player, source_value, exc)
                if exc.http_status == 404 and "37i9dQ" in source_value:
                    failed_players.append(
                        f"{player} (Spotify blocks API access to editorial/Wrapped playlists — use Liked Songs or Top Tracks instead)"
                    )
                elif exc.http_status == 404:
                    failed_players.append(f"{player} (playlist not found or private)")
                else:
                    failed_players.append(f"{player} (Spotify error {exc.http_status})")
            except Exception as exc:
                logger.warning("Error loading source for %s (%s): %s", player, source_value, exc)
                failed_players.append(player)

            _set_setup_state(
                completed_players=idx,
                tracks_loaded=len(all_songs),
                percent=int((idx / total) * 90),
            )

        if not all_songs:
            warning_text = (
                f"Could not load playlist(s) for: {', '.join(failed_players)}. "
                if failed_players
                else ""
            )
            _set_setup_state(
                status="error",
                step="Failed to load playlists",
                detail="",
                percent=0,
                warnings=failed_players,
                error=f"{warning_text}No playable songs were loaded. Check your playlist links and Spotify auth.",
            )
            return

        _set_setup_state(
            status="loading",
            step=f"Shuffling {len(all_songs)} tracks...",
            detail="Almost ready!",
            percent=96,
            tracks_loaded=len(all_songs),
        )
        gm.start_new_game(
            players_map,
            all_songs,
            guess_owner=guess_owner,
            guess_song=guess_song,
            song_mode=song_mode,
            songs_per_player=songs_per_player,
            preserve_lobby=preserve_lobby,
        )
        supervisor.note_transition()
        try:
            _start_current_song_playback()
        except Exception as exc:
            logger.debug("Initial server-side playback start skipped: %s", exc)
        selected_total = gm.get_current_payload().get("total", len(all_songs))
        _set_setup_state(
            status="done",
            step=f"Ready with {selected_total} tracks!",
            detail="Starting game...",
            percent=100,
            completed_players=total,
            tracks_loaded=selected_total,
            warnings=failed_players,
            error=None,
        )

    @app.route("/healthz")
    def healthz():
        return jsonify({"status": "ok"})

    @app.route("/")
    def index():
        return render_template("landing.html")

    @app.route("/host")
    def host_setup():
        saved_players = store.load()
        room_code = gm.ensure_lobby()
        join_url = f"{request.host_url.rstrip('/')}/join/{room_code}"
        return render_template(
            "index.html",
            players=saved_players,
            default_songs_per_player=DEFAULT_SONGS_PER_PLAYER,
            room_code=room_code,
            join_url=join_url,
            lobby_players=gm.get_lobby_players_public(),
        )

    @app.route("/setup", methods=["POST"])
    def setup():
        players_input = request.form.getlist("player_name")
        links_input = request.form.getlist("playlist_link")

        players: dict[str, str] = {}
        for name, link in zip(players_input, links_input):
            clean_name = name.strip()
            clean_link = link.strip()
            if clean_name and clean_link:
                players[clean_name] = clean_link

        guess_owner = "guess_owner" in request.form or ("guess_song" not in request.form)
        guess_song = "guess_song" in request.form
        song_mode = request.form.get("song_mode", "both_separate")
        if song_mode not in SONG_MODES:
            song_mode = "both_separate"
        songs_per_player = _parse_songs_per_player(request.form.get("songs_per_player"))

        if not players:
            flash("Please add at least one player with a valid Spotify playlist link.", "error")
            return redirect(url_for("host_setup"))

        store.save(players)

        all_songs: list[Song] = []
        failed_players: list[str] = []
        auth_error = False

        for player, link in players.items():
            try:
                playlist_songs = sp.fetch_playlist_songs(player, link)
                if not playlist_songs:
                    failed_players.append(f"{player} (no playable tracks)")
                else:
                    all_songs.extend(playlist_songs)
            except SpotifyOauthError as exc:
                logger.warning("Spotify OAuth error while loading %s: %s", player, exc)
                auth_error = True
                if "invalid_grant" in str(exc):
                    _clear_host_cache()
                break
            except SpotifyException as exc:
                logger.warning("Error loading playlist for %s (%s): %s", player, link, exc)
                if exc.http_status == 404 and "37i9dQ" in link:
                    failed_players.append(f"{player} (Spotify-generated playlist not accessible via API)")
                elif exc.http_status == 404:
                    failed_players.append(f"{player} (playlist not found or private)")
                else:
                    failed_players.append(f"{player} (Spotify error {exc.http_status})")
            except Exception as exc:
                logger.warning("Error loading playlist for %s (%s): %s", player, link, exc)
                failed_players.append(player)

        if auth_error:
            flash(
                "Spotify session expired (refresh token revoked). The stale .cache file was cleared — click Start Game again to re-authenticate.",
                "error",
            )
            return redirect(url_for("host_setup"))

        if failed_players:
            flash(
                f"Could not load playlist(s) for: {', '.join(failed_players)}.",
                "warning",
            )

        if not all_songs:
            flash("No playable songs were loaded. Check your playlist links and Spotify auth.", "error")
            return redirect(url_for("host_setup"))

        gm.start_new_game(
            players,
            all_songs,
            guess_owner=guess_owner,
            guess_song=guess_song,
            song_mode=song_mode,
            songs_per_player=songs_per_player,
        )
        return redirect(url_for("game"))

    @app.route("/api/setup/start", methods=["POST"])
    def api_setup_start():
        data = request.get_json(silent=True) or {}
        raw_players = data.get("players")
        if raw_players is None:
            raw_players = []
        if not isinstance(raw_players, list):
            return jsonify({"error": "Invalid 'players' payload"}), 400

        manual_players: dict[str, str] = {}
        for entry in raw_players:
            if not isinstance(entry, dict):
                continue
            clean_name = str(entry.get("name", "")).strip()
            clean_link = str(entry.get("link", "")).strip()
            if clean_name and clean_link:
                name_error = _validate_player_name(clean_name)
                if name_error:
                    return jsonify({"error": name_error}), 400
                manual_players[clean_name] = clean_link

        lobby_entries = gm.get_lobby_player_entries()
        combined_sources: list[dict[str, Any]] = []
        seen_names: set[str] = set()

        for name, l_entry in lobby_entries.items():
            combined_sources.append(l_entry)
            seen_names.add(name)

        for name, link in manual_players.items():
            if name not in seen_names:
                combined_sources.append(
                    {
                        "name": name,
                        "source_type": "playlist_url",
                        "source_value": link,
                        "token_info": None,
                    }
                )
                seen_names.add(name)

        guess_owner = bool(data.get("guess_owner", True))
        guess_song = bool(data.get("guess_song", False))
        song_mode = str(data.get("song_mode", "both_separate"))
        if song_mode not in SONG_MODES:
            song_mode = "both_separate"
        songs_per_player = _parse_songs_per_player(data.get("songs_per_player"))
        if not guess_owner and not guess_song:
            return jsonify({"error": "Select at least one game mode (Guess Playlist Owner or Guess Song)."}), 400

        if not combined_sources:
            return jsonify(
                {"error": "Add at least one player (or wait for players to join the lobby)."}
            ), 400

        with setup_lock:
            if setup_state["status"] in {"auth", "loading"}:
                return jsonify({"status": setup_state["status"], "message": "Setup already in progress"}), 202
            setup_state.update(
                {
                    "status": "loading",
                    "step": "Starting...",
                    "detail": "",
                    "percent": 2,
                    "completed_players": 0,
                    "total_players": len(combined_sources),
                    "tracks_loaded": 0,
                    "auth_url": None,
                    "warnings": [],
                    "error": None,
                }
            )

        if manual_players:
            store.save(manual_players)
        thread = threading.Thread(
            target=_run_setup_job,
            args=(combined_sources,),
            kwargs={
                "guess_owner": guess_owner,
                "guess_song": guess_song,
                "song_mode": song_mode,
                "songs_per_player": songs_per_player,
                "preserve_lobby": True,
            },
            daemon=True,
        )
        thread.start()
        return jsonify({"status": "started", "total_players": len(combined_sources)}), 202

    @app.route("/auth/spotify/login")
    def auth_spotify_login():
        room = request.args.get("room", "").strip().upper()
        next_url = request.args.get("next", "").strip()
        if not next_url or not next_url.startswith("/") or next_url.startswith("//"):
            next_url = f"/join/{room}" if room else "/"

        state = secrets.token_urlsafe(16)
        redirect_uri = _get_player_redirect_uri()
        session["oauth_state"] = state
        session["oauth_next"] = next_url
        session["oauth_redirect_uri"] = redirect_uri

        oauth = sp.create_player_oauth(redirect_uri=redirect_uri, state=state)
        return redirect(oauth.get_authorize_url())

    @app.route("/auth/host/login")
    def auth_host_login():
        host_state = f"host_{secrets.token_urlsafe(16)}"
        with oauth_lock:
            pending_host_oauth.update(
                {
                    "state": host_state,
                    "event": None,
                    "error": None,
                    "redirect_to": "/host",
                }
            )
        auth_url = sp.get_authorize_url(state=host_state)
        if not auth_url:
            flash("Spotify authorization URL is unavailable. Check Spotify credentials.", "error")
            return redirect(url_for("host_setup"))
        return redirect(auth_url)

    @app.route("/auth/spotify/callback")
    @app.route("/auth/host/callback")
    def auth_spotify_callback():
        code = request.args.get("code")
        state = request.args.get("state") or ""

        host_ev: threading.Event | None = None
        host_redirect_to: str | None = None
        is_host_callback = False
        with oauth_lock:
            expected_host_state = pending_host_oauth.get("state")
            if expected_host_state and hmac.compare_digest(state, expected_host_state):
                is_host_callback = True
                pending_host_oauth["state"] = None
                host_ev = pending_host_oauth.get("event")
                host_redirect_to = pending_host_oauth.get("redirect_to")
                pending_host_oauth["redirect_to"] = None

        if is_host_callback:
            if request.args.get("error") or not code:
                with oauth_lock:
                    pending_host_oauth["error"] = "Spotify authorization was denied."
                if host_ev is not None:
                    host_ev.set()
                if host_redirect_to:
                    flash("Spotify authorization was denied.", "error")
                    return redirect(host_redirect_to)
                return (
                    "<!doctype html><html><body><p>Spotify authorization was denied.</p>"
                    '<p><a href="/host">Back to SongsRoulette</a></p></body></html>',
                    400,
                )

            try:
                sp.complete_host_auth(code)
            except Exception as exc:
                logger.warning("Host Spotify OAuth callback error: %s", exc)
                with oauth_lock:
                    pending_host_oauth["error"] = "Spotify token exchange failed."
                if host_ev is not None:
                    host_ev.set()
                if host_redirect_to:
                    flash("Spotify token exchange failed.", "error")
                    return redirect(host_redirect_to)
                return (
                    "<!doctype html><html><body><p>Spotify token exchange failed.</p>"
                    '<p><a href="/host">Back to SongsRoulette</a></p></body></html>',
                    502,
                )

            with oauth_lock:
                pending_host_oauth["error"] = None
            if host_ev is not None:
                host_ev.set()
            if host_redirect_to:
                flash("Spotify connected!", "success")
                return redirect(host_redirect_to)
            return (
                "<!doctype html><html><body>"
                "<p>Spotify connected! You can close this tab.</p>"
                '<p><a href="/host">Back to SongsRoulette</a></p>'
                "<script>window.close()</script>"
                "</body></html>",
                200,
            )

        next_url = session.pop("oauth_next", "/")
        expected_state = session.pop("oauth_state", None)
        redirect_uri = session.pop("oauth_redirect_uri", _get_player_redirect_uri())

        if request.args.get("error"):
            return redirect(f"{next_url}?auth_error=denied")

        if not code or (expected_state and not hmac.compare_digest(state, expected_state)):
            return redirect(f"{next_url}?auth_error=invalid_state")

        try:
            oauth = sp.create_player_oauth(redirect_uri=redirect_uri)
            token_info = oauth.get_access_token(code, as_dict=True, check_cache=False)
            if not token_info or not token_info.get("access_token"):
                return redirect(f"{next_url}?auth_error=token_failed")
        except Exception as exc:
            logger.warning("Player Spotify OAuth callback error: %s", exc)
            return redirect(f"{next_url}?auth_error=token_failed")

        oauth_id = session.get("spotify_oauth_id") or secrets.token_urlsafe(24)
        with oauth_lock:
            player_oauth_tokens[oauth_id] = {
                "token_info": token_info,
                "redirect_uri": redirect_uri,
                "display_name": None,
            }
        session["spotify_oauth_id"] = oauth_id
        return redirect(next_url)

    @app.route("/api/host/spotify")
    def api_host_spotify():
        if not sp.has_cached_token():
            return jsonify({"connected": False, "devices": [], "active_device": None})
        try:
            return jsonify(sp.fetch_host_status())
        except SpotifyOauthError as exc:
            logger.warning("Host Spotify OAuth error during status check: %s", exc)
            if "invalid_grant" in str(exc):
                _clear_host_cache()
                return jsonify(
                    {
                        "connected": False,
                        "devices": [],
                        "active_device": None,
                        "error": "Spotify session expired. Please reconnect.",
                    }
                )
            return jsonify(
                {
                    "connected": False,
                    "devices": [],
                    "active_device": None,
                    "error": "Could not reach Spotify. Please try again.",
                }
            )
        except Exception as exc:
            logger.warning("Failed to fetch host Spotify status: %s", exc)
            return jsonify(
                {
                    "connected": False,
                    "devices": [],
                    "active_device": None,
                    "error": "Could not reach Spotify. Please try again.",
                }
            )

    @app.route("/api/host/spotify/logout", methods=["POST"])
    def api_host_spotify_logout():
        _clear_host_cache()
        return jsonify({"connected": False})

    @app.route("/api/spotify/me")
    def api_spotify_me():
        oauth_id = session.get("spotify_oauth_id")
        token_info, _ = _get_fresh_player_token(oauth_id)
        if not token_info:
            return jsonify({"connected": False})
        try:
            data = sp.fetch_user_profile_and_playlists(token_info)
            with oauth_lock:
                if oauth_id in player_oauth_tokens:
                    player_oauth_tokens[oauth_id]["display_name"] = data.get("display_name")
            return jsonify({"connected": True, **data})
        except Exception as exc:
            logger.warning("Failed to fetch player Spotify profile/playlists: %s", exc)
            return jsonify({"connected": False, "error": "Spotify session expired. Please reconnect."})

    @app.route("/api/spotify/logout", methods=["POST"])
    def api_spotify_logout():
        oauth_id = session.pop("spotify_oauth_id", None)
        if oauth_id:
            with oauth_lock:
                player_oauth_tokens.pop(oauth_id, None)
        return jsonify({"connected": False})

    @app.route("/api/lobby/state")
    def api_lobby_state():
        room_code = gm.room_code or gm.ensure_lobby()
        join_url = f"{request.host_url.rstrip('/')}/join/{room_code}"
        return jsonify(
            {
                "room_code": room_code,
                "join_url": join_url,
                "game_started": gm.game_started,
                "lobby_players": gm.get_lobby_players_public(),
            }
        )

    @app.route("/api/lobby/player/<path:player_name>", methods=["DELETE"])
    def api_lobby_remove_player(player_name: str):
        removed = gm.remove_lobby_player(player_name)
        return jsonify({"removed": removed, "lobby_players": gm.get_lobby_players_public()})

    @app.route("/api/room/<room_code>/register", methods=["POST"])
    def api_room_register(room_code: str):
        data = request.get_json(silent=True) or {}
        name = str(data.get("name", "")).strip()
        source_type = str(data.get("source_type", "playlist_url")).strip()
        source_value = str(data.get("source_value", "")).strip()
        source_label = str(data.get("source_label", "")).strip()
        existing_token = data.get("token")
        if existing_token is not None and not isinstance(existing_token, str):
            existing_token = None

        name_error = _validate_player_name(name)
        if name_error:
            return jsonify({"error": name_error}), 400
        if source_type not in PLAYER_SOURCE_TYPES:
            return jsonify({"error": "Invalid music source type."}), 400

        use_host_spotify = bool(data.get("use_host_spotify", False))
        oauth_id = session.get("spotify_oauth_id")
        token_info, display_name = _get_fresh_player_token(oauth_id)

        if source_type in {"liked_songs", "top_short", "top_medium", "top_long", "spotify_playlist"}:
            if use_host_spotify:
                if not sp.has_cached_token():
                    return jsonify({"error": "Connect your Spotify account to use this source."}), 401
                token_info = None
                raw_user = re.sub(r"[<>]", "", str(data.get("spotify_user") or "Host")).strip()[:64]
                display_name = raw_user or "Host"
            elif not token_info:
                return jsonify({"error": "Connect your Spotify account to use this source."}), 401
            if source_type == "spotify_playlist" and not source_value:
                return jsonify({"error": "Select a Spotify playlist."}), 400
        elif source_type == "playlist_url":
            if not source_value:
                return jsonify({"error": "Paste a Spotify playlist link."}), 400

        default_labels = {
            "liked_songs": "Liked Songs",
            "top_short": "Top Tracks (4 weeks)",
            "top_medium": "Top Tracks (6 months)",
            "top_long": "Top Tracks (All time)",
        }
        final_label = source_label or default_labels.get(source_type, "Spotify Playlist")

        payload, err = gm.register_lobby_player(
            room_code,
            name,
            source_type,
            source_value,
            final_label,
            token_info=token_info,
            spotify_user=display_name,
            existing_token=existing_token,
        )
        if err:
            status_code = 409 if "already" in err else 400
            return jsonify({"error": err}), status_code
        return jsonify(payload)

    @app.route("/api/setup/progress")
    def api_setup_progress():
        with setup_lock:
            return jsonify(dict(setup_state))

    @app.route("/game")
    def game():
        if not gm.has_songs:
            return redirect(url_for("host_setup"))
        join_url = f"{request.host_url.rstrip('/')}/join/{gm.room_code}"
        return render_template(
            "game.html",
            players=gm.player_names,
            auto_reveal_seconds=cfg.auto_reveal_seconds,
            room_code=gm.room_code,
            join_url=join_url,
            mode_label=gm.mode_label,
            guess_owner=gm.guess_owner,
            guess_song=gm.guess_song,
        )

    @app.route("/join")
    @app.route("/join/<room_code>")
    def join_page(room_code: str = ""):
        return render_template("play.html", initial_room_code=room_code.strip().upper())

    @app.route("/api/qr.svg")
    def api_qr_svg():
        if not gm.room_code:
            return jsonify({"error": "No active room"}), 404
        join_url = f"{request.host_url.rstrip('/')}/join/{gm.room_code}"
        qr = segno.make(join_url)
        buf = io.BytesIO()
        qr.save(buf, kind="svg", scale=6, border=2, dark="#121212", light="#ffffff")
        return Response(buf.getvalue(), mimetype="image/svg+xml")

    @app.route("/api/reveal", methods=["POST"])
    def api_reveal():
        return jsonify(gm.reveal_round())

    @app.route("/api/auto-reveal", methods=["POST"])
    def api_auto_reveal():
        data = request.get_json(silent=True) or {}
        enabled = bool(data.get("enabled", False))
        return jsonify(gm.set_auto_reveal(enabled))

    @app.route("/api/replay", methods=["POST"])
    def api_replay():
        payload, err = gm.replay_with_new_songs()
        if err or payload is None:
            return jsonify({"error": err or "Could not replay game."}), 400
        supervisor.note_transition()
        try:
            _start_current_song_playback()
        except Exception as exc:
            logger.debug("Playback start on replay skipped: %s", exc)
        return jsonify(payload)

    @app.route("/api/track/like", methods=["POST"])
    def api_track_like():
        data = request.get_json(silent=True) or {}
        uri = str(data.get("uri") or "").strip()
        liked = bool(data.get("liked", True))
        as_host = bool(data.get("as_host", False))

        if not uri or not sp.extract_track_id(uri):
            return jsonify({"error": "Invalid Spotify track URI."}), 400

        oauth_id = session.get("spotify_oauth_id")
        token_info, _ = _get_fresh_player_token(oauth_id)

        if token_info is None:
            if as_host and sp.has_cached_token():
                token_info = None
            else:
                return jsonify(
                    {
                        "error": "Connect your Spotify account to like tracks.",
                        "needs_spotify": True,
                    }
                ), 401

        try:
            if liked:
                sp.save_track(uri, token_info=token_info)
            else:
                sp.remove_saved_track(uri, token_info=token_info)
            return jsonify({"liked": liked, "uri": uri})
        except SpotifyException as exc:
            logger.warning("Spotify save/remove track error: %s", exc)
            if exc.http_status in {401, 403}:
                return jsonify(
                    {
                        "error": "Reconnect Spotify to allow liking tracks.",
                        "needs_reconnect": True,
                    }
                ), 403
            return jsonify({"error": "Could not update Spotify Liked Songs."}), 502
        except Exception as exc:
            logger.warning("Unexpected track like error: %s", exc)
            return jsonify({"error": "Could not update Spotify Liked Songs."}), 500

    @app.route("/api/lyrics")
    def api_lyrics():
        song = gm.get_current_song()
        if song is None:
            return jsonify({"error": "No active song."}), 404
        if not gm.get_host_round_state().get("revealed"):
            return jsonify({"error": "Lyrics are only available after reveal."}), 403

        if song.uri not in lyrics_cache:
            lyrics_cache[song.uri] = _fetch_lyrics(song.title, song.artist, song.duration_ms)

        lyrics = lyrics_cache[song.uri]
        if not lyrics:
            return jsonify({"error": "No lyrics found for this track."}), 404

        return jsonify({"title": song.title, "artist": song.artist, "lyrics": lyrics})

    @app.route("/api/room/<room_code>")
    def api_room_info(room_code: str):
        info = gm.get_room_info(room_code)
        if info is None:
            return jsonify({"error": "Room not found or no active game."}), 404
        return jsonify(info)

    @app.route("/api/room/<room_code>/join", methods=["POST"])
    def api_room_join(room_code: str):
        data = request.get_json(silent=True) or {}
        player_name = data.get("player")
        existing_token = data.get("token")
        if not isinstance(player_name, str) or not player_name.strip():
            return jsonify({"error": "Invalid 'player' parameter"}), 400
        if existing_token is not None and not isinstance(existing_token, str):
            existing_token = None
        payload, err = gm.join_player(room_code, player_name.strip(), existing_token)
        if err:
            status_code = 409 if "already joined" in err else 400
            return jsonify({"error": err}), status_code
        return jsonify(payload)

    @app.route("/api/room/<room_code>/state")
    def api_room_state(room_code: str):
        token = request.headers.get("X-Player-Token") or request.args.get("token", "")
        if not token:
            return jsonify({"error": "Missing player token"}), 401
        payload, err = gm.get_player_state(room_code, token)
        if err:
            status_code = 404 if "Room not found" in err else 401
            return jsonify({"error": err}), status_code
        return jsonify(payload)

    @app.route("/api/room/<room_code>/vote", methods=["POST"])
    def api_room_vote(room_code: str):
        data = request.get_json(silent=True) or {}
        token = request.headers.get("X-Player-Token") or data.get("token", "")
        guess = data.get("guess")
        guess_type = data.get("type", "owner")
        if not isinstance(token, str) or not token:
            return jsonify({"error": "Missing player token"}), 401
        if not isinstance(guess, str) or not guess.strip():
            return jsonify({"error": "Invalid 'guess' parameter"}), 400
        if not isinstance(guess_type, str) or guess_type not in {"owner", "song", "artist"}:
            return jsonify({"error": "Invalid 'type' parameter"}), 400
        payload, err = gm.submit_vote(room_code, token, guess.strip(), guess_type=guess_type)
        if err:
            status_code = 409 if "already" in err or "closed" in err else 400
            return jsonify({"error": err}), status_code
        return jsonify(payload)

    def _start_current_song_playback() -> str:
        """Start or resume the current song on Spotify without dropping mobile audio focus."""
        song = gm.get_current_song()
        if song is None:
            return "no_song"

        next_song_uri = gm.get_next_song_uri()
        current_idx = gm.current_index

        current_playback = sp.current_playback()
        current_item = (current_playback or {}).get("item")
        if current_item and current_item.get("uri") == song.uri:
            if not current_playback.get("is_playing"):
                sp.start_playback()
                return "resumed"

            if gm.last_queued_index != current_idx:
                if next_song_uri:
                    try:
                        sp.add_to_queue(next_song_uri)
                    except Exception:
                        pass
                gm.last_queued_index = current_idx
                return "playing (continued, queued next)"
            return "playing (continued)"

        uris = [song.uri]
        if next_song_uri:
            uris.append(next_song_uri)

        sp.start_playback(uris=uris)
        gm.last_queued_index = current_idx
        supervisor.note_transition()
        return "playing"

    supervisor = PlaybackSupervisor(gm, sp, _start_current_song_playback)
    app.playback_supervisor = supervisor  # type: ignore[attr-defined]
    if should_start_supervisor:
        supervisor.start()

    @app.route("/api/room/<room_code>/skip", methods=["POST"])
    def api_room_skip(room_code: str):
        data = request.get_json(silent=True) or {}
        token = request.headers.get("X-Player-Token") or data.get("token", "")
        expected_index = data.get("round_index")
        if expected_index is not None and not _is_strict_int(expected_index):
            return jsonify({"error": "Invalid 'round_index' parameter"}), 400
        if not isinstance(token, str) or not token:
            return jsonify({"error": "Missing player token"}), 401
        payload, err = gm.vote_skip(room_code, token, expected_index=expected_index)
        if err:
            return jsonify({"error": err}), 400
        if payload and payload.get("skipped"):
            supervisor.note_transition()
            try:
                if gm.get_current_song() is not None:
                    _start_current_song_playback()
                else:
                    sp.pause_playback()
            except Exception as exc:
                logger.warning("Playback transition on vote-skip failed: %s", exc)
        return jsonify(payload)

    @app.route("/api/current")
    def api_current():
        return jsonify(gm.get_current_payload())

    @app.route("/api/play", methods=["POST"])
    def api_play():
        if gm.get_current_song() is None:
            return jsonify({"error": "No song to play"}), 400

        try:
            status = _start_current_song_playback()
            return jsonify({"status": status})
        except SpotifyException as exc:
            logger.error("Spotify playback error: %s", exc)
            return jsonify(
                {"error": "Spotify playback failed. Make sure Spotify is open and active on a device."}
            ), 502
        except Exception as exc:
            logger.exception("Unexpected playback error")
            return jsonify({"error": str(exc)}), 500

    @app.route("/api/pause", methods=["POST"])
    def api_pause():
        try:
            sp.pause_playback()
            return jsonify({"status": "paused"})
        except SpotifyException as exc:
            logger.error("Spotify pause error: %s", exc)
            return jsonify({"error": "Could not pause Spotify playback."}), 502
        except Exception as exc:
            logger.exception("Unexpected pause error")
            return jsonify({"error": str(exc)}), 500

    @app.route("/api/next", methods=["POST"])
    def api_next():
        data = request.get_json(silent=True) or {}
        expected_index = data.get("expected_index")
        if expected_index is not None and not _is_strict_int(expected_index):
            return jsonify({"error": "Invalid 'expected_index' parameter"}), 400
        supervisor.note_transition()
        return jsonify(gm.advance(expected_index=expected_index))

    @app.route("/api/previous", methods=["POST"])
    def api_previous():
        supervisor.note_transition()
        return jsonify(gm.previous())

    @app.route("/api/jump", methods=["POST"])
    def api_jump():
        data = request.get_json(silent=True) or {}
        new_index = data.get("index")
        if not _is_strict_int(new_index):
            return jsonify({"error": "Invalid 'index' parameter"}), 400
        supervisor.note_transition()
        return jsonify(gm.jump_to(new_index))

    @app.route("/api/status")
    def api_status():
        host_mp = gm.get_host_round_state()
        try:
            cache_hit, playback, cache_err = supervisor.get_cached_playback()
            if cache_hit and cache_err is None:
                pass
            else:
                playback = sp.current_playback()
            if not playback:
                return jsonify(
                    {
                        "is_playing": False,
                        "progress_ms": 0,
                        "duration_ms": 0,
                        "uri": None,
                        "scores": gm.scores,
                        "playing_index": -1,
                        **host_mp,
                    }
                )

            item = playback.get("item")
            current_uri = item.get("uri") if item else None
            playing_index = gm.find_playing_index(current_uri)

            return jsonify(
                {
                    "is_playing": bool(playback.get("is_playing")),
                    "progress_ms": int(playback.get("progress_ms") or 0),
                    "duration_ms": int(item.get("duration_ms") or 0) if item else 0,
                    "uri": current_uri,
                    "scores": gm.scores,
                    "playing_index": playing_index,
                    **host_mp,
                }
            )
        except Exception as exc:
            logger.warning("Playback status polling error: %s", exc)
            return jsonify({"error": str(exc), "scores": gm.scores, **host_mp}), 500

    @app.route("/api/score", methods=["POST"])
    def api_score():
        data = request.get_json(silent=True) or {}
        player = data.get("player")
        delta = data.get("delta", 1)
        if not isinstance(player, str) or not _is_strict_int(delta):
            return jsonify({"error": "Invalid 'player' or 'delta' parameter"}), 400
        return jsonify(gm.update_score(player, delta))

    return app


def main() -> None:
    """Run the SpotiShuffle web server."""
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    cfg = Config()
    app = create_app(cfg)
    app.run(host=cfg.host, port=cfg.port, debug=cfg.debug)
