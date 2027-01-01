"""Flask web application factory and HTTP/API routes for SpotiShuffle."""

from __future__ import annotations

import hashlib
import hmac
import io
import json
import logging
import queue
import re
import secrets
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from pathlib import Path
from typing import Any

import requests
import segno
from flask import (
    Flask,
    Response,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    stream_with_context,
    url_for,
)
from spotipy.exceptions import SpotifyException
from spotipy.oauth2 import SpotifyOauthError
from werkzeug.middleware.proxy_fix import ProxyFix

from spotishuffle.config import BASE_DIR, Config
from spotishuffle.game import (
    DEFAULT_SONGS_PER_PLAYER,
    SONG_MODES,
    GameManager,
    PlayerStore,
    strip_title_metadata,
)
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


def _format_spotify_load_error(player: str, source_value: str, exc: SpotifyException) -> str:
    """Format a user-friendly warning message when a player's Spotify source fails to load."""
    if exc.http_status == 404 and "37i9dQ" in source_value:
        return (
            f"{player} (Spotify blocks API access to editorial/Wrapped playlists — "
            "use Liked Songs or Top Tracks instead)"
        )
    if exc.http_status == 404:
        return f"{player} (playlist not found or private)"
    return f"{player} (Spotify error {exc.http_status})"


def _fetch_lyrics(title: str, artist: str, duration_ms: int = 0) -> str | None:
    """Fetch plain lyrics from lrclib.net (free, no API key required)."""
    clean_title = strip_title_metadata(title) or title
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


class RoomRegistry:
    """Thread-safe multi-room registry enabling 200+ concurrent games with idle TTL eviction."""

    def __init__(self, default_game: GameManager, *, scoring_window_seconds: float = 30.0) -> None:
        self._lock = threading.RLock()
        self._default_game = default_game
        self._scoring_window_seconds = scoring_window_seconds
        self._rooms: dict[str, GameManager] = {}
        self.register(default_game)

    @property
    def default_game(self) -> GameManager:
        return self._default_game

    def register(self, game: GameManager) -> str:
        with self._lock:
            code = game.room_code.upper()
            # Remove stale code mappings pointing to this same game instance
            for old_code, existing in list(self._rooms.items()):
                if existing is game and old_code != code:
                    del self._rooms[old_code]
            if code:
                self._rooms[code] = game
            return code

    def get_by_code(self, code: str | None) -> GameManager | None:
        if not code:
            return None
        clean = code.strip().upper()
        with self._lock:
            found = self._rooms.get(clean)
            if found is not None:
                if found.room_code.upper() == clean:
                    return found
                self.register(found)
            if self._default_game.room_code.upper() == clean:
                self.register(self._default_game)
                return self._default_game
            for existing in list(self._rooms.values()):
                if existing.room_code.upper() == clean:
                    self.register(existing)
                    return existing
            return None

    def create_room(self) -> GameManager:
        with self._lock:
            new_gm = GameManager(scoring_window_seconds=self._scoring_window_seconds)
            for _ in range(20):
                if new_gm.room_code.upper() not in self._rooms:
                    break
                new_gm.ensure_lobby()
            self.register(new_gm)
            return new_gm

    def all_games(self) -> list[GameManager]:
        with self._lock:
            unique: list[GameManager] = []
            seen_ids: set[int] = set()
            for g in (self._default_game, *self._rooms.values()):
                if id(g) not in seen_ids:
                    seen_ids.add(id(g))
                    unique.append(g)
            return unique

    def evict_idle(self, max_idle_seconds: float = 7200.0) -> int:
        now = time.monotonic()
        removed = 0
        with self._lock:
            for code, g in list(self._rooms.items()):
                if g is self._default_game:
                    continue
                if (now - g.last_activity_at) > max_idle_seconds:
                    del self._rooms[code]
                    removed += 1
        return removed


class PlaybackSupervisor:
    """Server-side background loop that drives auto-reveal and adaptive Spotify track progression.

    Runs independently of the host browser so locking the host's phone never freezes
    auto-reveal or natural song transitions, while keeping Spotify API calls minimal.
    """

    def __init__(
        self,
        game: GameManager,
        spotify: SpotifyService,
        start_playback_fn: Callable[..., str],
        *,
        clock: Callable[[], float] | None = None,
        poll_interval: float = 1.0,
        spotify_poll_interval: float = 0.0,
        room_registry: RoomRegistry | None = None,
        get_room_token_fn: Callable[[GameManager], tuple[bool, dict[str, Any] | None]] | None = None,
        on_evict_fn: Callable[[], None] | None = None,
    ) -> None:
        self._game = game
        self._spotify = spotify
        self._start_playback_fn = start_playback_fn
        self._clock = clock or time.monotonic
        self._poll_interval = max(0.25, float(poll_interval))
        self._spotify_poll_interval = max(0.0, float(spotify_poll_interval))
        self._room_registry = room_registry
        self._get_room_token_fn = get_room_token_fn
        self._on_evict_fn = on_evict_fn

        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._transition_grace_until: dict[int, float] = {}
        self._near_end_index: dict[int, int | None] = {}
        self._last_evict_ts: float = 0.0

        self._cached_playback: dict[int, dict[str, Any] | None] = {}
        self._cache_ts: dict[int, float] = {}
        self._cache_error: dict[int, str | None] = {}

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

    def note_transition(
        self, target_gm: GameManager | None = None, grace_seconds: float = 3.5
    ) -> None:
        """Suppress auto-advance briefly while Spotify Connect settles on a new track."""
        rid = id(target_gm or self._game)
        with self._lock:
            self._transition_grace_until[rid] = max(
                self._transition_grace_until.get(rid, 0.0), self._clock() + grace_seconds
            )
            self._near_end_index[rid] = None
            self._cache_ts[rid] = 0.0

    def get_cached_playback(
        self, target_gm: GameManager | None = None, max_age: float = 1.5
    ) -> tuple[bool, dict[str, Any] | None, str | None]:
        """Return (hit, playback, error) if the background loop fetched recently."""
        rid = id(target_gm or self._game)
        with self._lock:
            ts = self._cache_ts.get(rid, 0.0)
            if ts > 0 and (self._clock() - ts) <= max_age:
                return True, self._cached_playback.get(rid), self._cache_error.get(rid)
            return False, None, None

    def _clear_room_cache(self, rid: int) -> None:
        with self._lock:
            self._cached_playback.pop(rid, None)
            self._cache_ts.pop(rid, None)
            self._cache_error.pop(rid, None)
            self._near_end_index.pop(rid, None)
            self._transition_grace_until.pop(rid, None)

    def _run(self) -> None:
        while not self._stop_event.is_set():
            try:
                self.tick()
            except Exception as exc:
                logger.debug("PlaybackSupervisor tick error: %s", exc)
            self._stop_event.wait(self._poll_interval)

    def _tick_room_playback(self, room_game: GameManager, now: float) -> str:
        rid = id(room_game)
        if not room_game.is_active_round:
            self._clear_room_cache(rid)
            return "idle"

        if self._get_room_token_fn is not None:
            has_auth, token_info = self._get_room_token_fn(room_game)
            if not has_auth:
                return "no_auth"
        else:
            if room_game is not self._game:
                return "no_auth"
            token_info = None

        # Adaptive Spotify playback polling: ~6s mid-track, ~1.5s near track end (-80% API calls)
        if self._spotify_poll_interval > 0:
            with self._lock:
                ts = self._cache_ts.get(rid, 0.0)
                age = now - ts if ts > 0 else 9999.0
                cached = self._cached_playback.get(rid)
                near_end = self._near_end_index.get(rid) == room_game.current_index
            needed_interval = self._spotify_poll_interval
            if near_end:
                needed_interval = min(needed_interval, 1.5)
            elif isinstance(cached, dict):
                c_item = cached.get("item") or {}
                c_dur = int(c_item.get("duration_ms") or 0)
                c_prog = int(cached.get("progress_ms") or 0)
                if c_dur > 0 and (c_dur - c_prog) <= 12_000:
                    needed_interval = min(needed_interval, 1.5)
            if age < needed_interval:
                return "cached"

        try:
            playback = (
                self._spotify.current_playback(token_info=token_info)
                if token_info is not None
                else self._spotify.current_playback()
            )
            with self._lock:
                self._cached_playback[rid] = playback
                self._cache_ts[rid] = self._clock()
                self._cache_error[rid] = None
        except Exception as exc:
            with self._lock:
                self._cache_error[rid] = str(exc)
                self._cache_ts[rid] = self._clock()
            logger.debug("Supervisor playback poll failed: %s", exc)
            return "poll_error"

        if not playback:
            return "no_playback"

        with self._lock:
            in_grace = self._clock() < self._transition_grace_until.get(rid, 0.0)
        if in_grace:
            return "grace"

        song = room_game.get_current_song()
        if song is None:
            return "idle"

        internal_idx = room_game.current_index
        next_uri = room_game.get_next_song_uri()
        item = playback.get("item") or {}
        current_uri = item.get("uri")
        is_playing = bool(playback.get("is_playing"))
        progress_ms = int(playback.get("progress_ms") or 0)
        duration_ms = int(item.get("duration_ms") or 0)

        if current_uri == song.uri and duration_ms > 0 and progress_ms >= max(0, duration_ms - 6000):
            with self._lock:
                self._near_end_index[rid] = internal_idx

        # Case A: Spotify naturally transitioned to the queued next track
        if next_uri and current_uri == next_uri:
            room_game.advance(expected_index=internal_idx)
            self.note_transition(room_game)
            try:
                self._start_playback_fn(room_game)
            except Exception as exc:
                logger.debug("Supervisor queue-next after natural advance failed: %s", exc)
            return "advanced_next_uri"

        # Case B: User skipped on Spotify to another track in the game queue
        playing_index = room_game.find_playing_index(current_uri)
        if playing_index != -1 and playing_index != internal_idx:
            room_game.jump_to(playing_index)
            self.note_transition(room_game)
            return "jumped"

        # Case C: Track ended and stopped on Spotify (e.g. last song or device didn't auto-play next)
        with self._lock:
            was_near_end = self._near_end_index.get(rid) == internal_idx
        if current_uri == song.uri and not is_playing and progress_ms == 0 and was_near_end:
            room_game.advance(expected_index=internal_idx)
            self.note_transition(room_game)
            if room_game.get_current_song() is not None:
                try:
                    self._start_playback_fn(room_game)
                except Exception as exc:
                    logger.debug("Supervisor start-next after track end failed: %s", exc)
            return "advanced_track_ended"

        return "ok"

    def tick(self) -> str:
        """Run one server-side game & playback synchronization step."""
        now = self._clock()

        games = (
            self._room_registry.all_games()
            if self._room_registry is not None
            else [self._game]
        )

        # 1. Server-side auto-reveal across ALL active rooms (pure in-memory, 0 Spotify calls)
        for room_game in games:
            if room_game.is_active_round:
                room_game.check_auto_reveal()

        if self._room_registry is not None and (now - self._last_evict_ts) > 300.0:
            self._last_evict_ts = now
            self._room_registry.evict_idle()
            if self._on_evict_fn is not None:
                self._on_evict_fn()
            active_ids = {id(g) for g in self._room_registry.all_games()}
            with self._lock:
                for stale_id in list(self._cache_ts.keys()):
                    if stale_id not in active_ids:
                        self._cached_playback.pop(stale_id, None)
                        self._cache_ts.pop(stale_id, None)
                        self._cache_error.pop(stale_id, None)
                        self._near_end_index.pop(stale_id, None)
                        self._transition_grace_until.pop(stale_id, None)

        # 2. Poll Spotify playback per active room with its own isolated host token
        primary_result = "idle"
        for room_game in games:
            res = self._tick_room_playback(room_game, now)
            if room_game is self._game:
                primary_result = res
        return primary_result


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
    app.config["SEND_FILE_MAX_AGE_DEFAULT"] = 31536000
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=1)  # type: ignore[method-assign]

    static_version = _compute_static_version(BASE_DIR / "static")

    @app.url_defaults
    def _add_static_version(endpoint: str, values: dict[str, Any]) -> None:
        if endpoint == "static" and "v" not in values:
            values["v"] = static_version

    room_registry = RoomRegistry(gm, scoring_window_seconds=cfg.auto_reveal_seconds)
    app.room_registry = room_registry  # type: ignore[attr-defined]

    def _resolve_host_game() -> GameManager:
        explicit = (
            request.args.get("room")
            or request.headers.get("X-Room-Code")
            or session.get("host_room_code")
        )
        if explicit:
            found = room_registry.get_by_code(explicit)
            if found is not None:
                return found
        room_registry.register(gm)
        return gm

    setup_lock = threading.Lock()
    oauth_lock = threading.Lock()
    claimed_default_session: dict[str, str | None] = {"id": None}
    pending_host_oauth: dict[str, dict[str, Any]] = {}
    host_oauth_tokens: dict[str, dict[str, Any]] = {}
    room_host_oauth: dict[int, str] = {}
    player_oauth_tokens: dict[str, dict[str, Any]] = {}
    lyrics_cache: OrderedDict[str, str | None] = OrderedDict()
    MAX_LYRICS_CACHE = 500
    TOKEN_TTL_SECONDS = 6 * 3600
    HOST_TOKEN_TTL_SECONDS = 24 * 3600

    def _is_web_host_oauth() -> bool:
        return callable(getattr(sp, "uses_web_oauth", None)) and (sp.uses_web_oauth() is True)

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

    def _get_host_redirect_uri() -> str:
        if cfg.spotify_redirect_uri and _is_web_host_oauth():
            return cfg.spotify_redirect_uri
        return f"{request.host_url.rstrip('/')}/auth/spotify/callback"

    def _get_fresh_host_token(host_oauth_id: str | None) -> dict[str, Any] | None:
        if not host_oauth_id:
            return None
        with oauth_lock:
            record = host_oauth_tokens.get(host_oauth_id)
            if not record:
                return None
            token_info = dict(record["token_info"])
            redirect_uri = record["redirect_uri"]

        expires_at = int(token_info.get("expires_at") or 0)
        if expires_at and expires_at - int(time.time()) < 60 and token_info.get("refresh_token"):
            try:
                oauth = sp.create_host_oauth(redirect_uri=redirect_uri)
                refreshed = oauth.refresh_access_token(token_info["refresh_token"])
                if refreshed:
                    token_info = refreshed
                    with oauth_lock:
                        if host_oauth_id in host_oauth_tokens:
                            host_oauth_tokens[host_oauth_id]["token_info"] = token_info
                            host_oauth_tokens[host_oauth_id]["updated_at"] = time.time()
            except Exception as exc:
                logger.warning("Failed to refresh host Spotify token: %s", exc)
                if "invalid_grant" in str(exc):
                    with oauth_lock:
                        host_oauth_tokens.pop(host_oauth_id, None)
                return None
        return token_info

    def _get_session_host_token() -> tuple[dict[str, Any] | None, str | None]:
        host_oauth_id = session.get("host_spotify_oauth_id")
        if not host_oauth_id:
            return None, None
        token_info = _get_fresh_host_token(host_oauth_id)
        if token_info is None:
            session.pop("host_spotify_oauth_id", None)
            return None, None
        return token_info, host_oauth_id

    def _bind_room_host_token(target_gm: GameManager, host_oauth_id: str | None) -> None:
        if not host_oauth_id:
            return
        with oauth_lock:
            room_host_oauth[id(target_gm)] = host_oauth_id

    def _get_room_host_token(
        target_gm: GameManager, *, allow_session: bool = False
    ) -> tuple[bool, dict[str, Any] | None]:
        """Return (has_auth, token_info) for a room.

        In web OAuth mode, NEVER falls back to the global .cache file so one host can
        never access another user's Spotify account or playback devices.
        """
        with oauth_lock:
            bound_id = room_host_oauth.get(id(target_gm))
        if bound_id:
            token_info = _get_fresh_host_token(bound_id)
            if token_info is not None:
                return True, token_info

        if allow_session:
            sess_token, sess_id = _get_session_host_token()
            if sess_token is not None:
                _bind_room_host_token(target_gm, sess_id)
                return True, sess_token

        if _is_web_host_oauth():
            return False, None

        return (target_gm is gm), None

    def _cleanup_stale_host_tokens() -> None:
        active_room_ids = {id(g) for g in room_registry.all_games()}
        now_ts = time.time()
        with oauth_lock:
            for rid in list(room_host_oauth.keys()):
                if rid not in active_room_ids:
                    room_host_oauth.pop(rid, None)
            referenced_ids = set(room_host_oauth.values())
            for hid, rec in list(host_oauth_tokens.items()):
                if hid not in referenced_ids and (
                    now_ts - float(rec.get("updated_at") or 0)
                ) > HOST_TOKEN_TTL_SECONDS:
                    host_oauth_tokens.pop(hid, None)
            for st, rec in list(pending_host_oauth.items()):
                if (now_ts - float(rec.get("created_at") or 0)) > 900.0:
                    pending_host_oauth.pop(st, None)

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
    def _default_setup_state() -> dict[str, Any]:
        return {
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

    setup_states: dict[int, dict[str, Any]] = {}

    def _get_setup_state(target_gm: GameManager) -> dict[str, Any]:
        with setup_lock:
            return dict(setup_states.get(id(target_gm)) or _default_setup_state())

    def _set_setup_state(target_gm: GameManager, **updates: Any) -> None:
        with setup_lock:
            state = setup_states.setdefault(id(target_gm), _default_setup_state())
            state.update(updates)

    def _run_setup_job(
        target_gm: GameManager,
        player_sources: list[dict[str, Any]],
        *,
        guess_owner: bool = True,
        guess_song: bool = False,
        song_mode: str = "both_separate",
        songs_per_player: int | None = DEFAULT_SONGS_PER_PLAYER,
        preserve_lobby: bool = True,
        host_oauth_id: str | None = None,
        host_redirect_uri: str | None = None,
    ) -> None:
        total = len(player_sources)
        all_songs: list[Song] = []
        failed_players: list[str] = []
        players_map: dict[str, str] = {}

        is_web_oauth = _is_web_host_oauth()
        host_token_info: dict[str, Any] | None = (
            _get_fresh_host_token(host_oauth_id) if host_oauth_id else None
        )

        if is_web_oauth:
            if host_token_info is None:
                host_state = f"host_{secrets.token_urlsafe(16)}"
                ev = threading.Event()
                redirect_uri = host_redirect_uri or cfg.spotify_redirect_uri
                pending_entry: dict[str, Any] = {
                    "event": ev,
                    "error": None,
                    "redirect_to": None,
                    "redirect_uri": redirect_uri,
                    "room_id": id(target_gm),
                    "host_oauth_id": None,
                    "created_at": time.time(),
                }
                with oauth_lock:
                    pending_host_oauth[host_state] = pending_entry
                oauth = sp.create_host_oauth(redirect_uri=redirect_uri, state=host_state)
                auth_url = oauth.get_authorize_url()
                _set_setup_state(
                    target_gm,
                    status="auth",
                    step="Waiting for Spotify login...",
                    detail="Click the button below to authorize Spotify in your browser.",
                    percent=5,
                    auth_url=auth_url,
                )
                completed = ev.wait(timeout=300)
                with oauth_lock:
                    pending_host_oauth.pop(host_state, None)
                    err = pending_entry.get("error")
                    new_host_id = pending_entry.get("host_oauth_id")
                host_token_info = _get_fresh_host_token(new_host_id) if new_host_id else None
                if not completed or err or host_token_info is None:
                    _set_setup_state(
                        target_gm,
                        status="error",
                        step="Spotify authentication failed",
                        detail="",
                        percent=0,
                        auth_url=None,
                        error=err or "Spotify authentication timed out. Please try again.",
                    )
                    return
                host_oauth_id = new_host_id
                _bind_room_host_token(target_gm, host_oauth_id)
                _set_setup_state(target_gm, auth_url=None)
        elif not sp.has_cached_token():
            auth_url = sp.get_authorize_url()
            _set_setup_state(
                target_gm,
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
                    target_gm,
                    status="error",
                    step="Spotify authentication failed",
                    detail="",
                    percent=0,
                    auth_url=None,
                    error="Spotify authentication failed. Please try again.",
                )
                return
            _set_setup_state(target_gm, auth_url=None)

        for idx, entry in enumerate(player_sources, start=1):
            player = entry["name"]
            source_type = entry.get("source_type", "playlist_url")
            source_value = entry.get("source_value", "")
            token_info = entry.get("token_info")
            players_map[player] = source_value or source_type

            base_percent = int(((idx - 1) / total) * 90)
            _set_setup_state(
                target_gm,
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
                    target_gm,
                    status="loading",
                    step=f"Loading tracks {_idx}/{total}: {_player}",
                    detail=f"{running_total} tracks loaded so far...",
                    tracks_loaded=running_total,
                )

            effective_token = token_info if token_info is not None else host_token_info
            try:
                if source_type == "playlist_url" and effective_token is None:
                    playlist_songs = sp.fetch_playlist_songs(player, source_value, on_progress=_on_page)
                elif source_type == "playlist_url":
                    playlist_songs = sp.fetch_playlist_songs(
                        player,
                        source_value,
                        on_progress=_on_page,
                        token_info=effective_token,
                    )
                else:
                    playlist_songs = sp.fetch_user_source_songs(
                        player,
                        source_type,
                        source_value,
                        token_info=effective_token,
                        on_progress=_on_page,
                    )
                if not playlist_songs:
                    failed_players.append(f"{player} (no playable tracks)")
                else:
                    all_songs.extend(playlist_songs)
            except SpotifyOauthError as exc:
                logger.warning("Spotify OAuth error while loading %s: %s", player, exc)
                if not token_info and not is_web_oauth and "invalid_grant" in str(exc):
                    _clear_host_cache()
                _set_setup_state(
                    target_gm,
                    status="error",
                    step="Spotify authentication failed",
                    detail="",
                    percent=0,
                    error="Spotify session expired (refresh token revoked). Click Start Game again to re-authenticate.",
                )
                return
            except SpotifyException as exc:
                logger.warning("Error loading source for %s (%s): %s", player, source_value, exc)
                failed_players.append(_format_spotify_load_error(player, source_value, exc))
            except Exception as exc:
                logger.warning("Error loading source for %s (%s): %s", player, source_value, exc)
                failed_players.append(player)

            _set_setup_state(
                target_gm,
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
                target_gm,
                status="error",
                step="Failed to load playlists",
                detail="",
                percent=0,
                warnings=failed_players,
                error=f"{warning_text}No playable songs were loaded. Check your playlist links and Spotify auth.",
            )
            return

        _set_setup_state(
            target_gm,
            status="loading",
            step=f"Shuffling {len(all_songs)} tracks...",
            detail="Almost ready!",
            percent=96,
            tracks_loaded=len(all_songs),
        )
        target_gm.start_new_game(
            players_map,
            all_songs,
            guess_owner=guess_owner,
            guess_song=guess_song,
            song_mode=song_mode,
            songs_per_player=songs_per_player,
            preserve_lobby=preserve_lobby,
        )
        room_registry.register(target_gm)
        if host_oauth_id:
            _bind_room_host_token(target_gm, host_oauth_id)
        has_playback_auth, _ = _get_room_host_token(target_gm)
        if has_playback_auth and (target_gm is gm or is_web_oauth):
            supervisor.note_transition(target_gm)
            try:
                _start_current_song_playback(target_gm)
            except Exception as exc:
                logger.debug("Initial server-side playback start skipped: %s", exc)
        selected_total = target_gm.get_current_payload().get("total", len(all_songs))
        _set_setup_state(
            target_gm,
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
        force_new = request.args.get("new", "").lower() in {"1", "true", "yes"}
        host_session_id = session.get("host_session_id")
        if not host_session_id:
            host_session_id = secrets.token_urlsafe(16)
            session["host_session_id"] = host_session_id
        session_code = session.get("host_room_code")
        if force_new:
            target_gm = room_registry.create_room()
        elif session_code and room_registry.get_by_code(session_code) is not None:
            target_gm = room_registry.get_by_code(session_code)  # type: ignore[assignment]
        elif claimed_default_session["id"] in {None, host_session_id} and not gm.game_started:
            claimed_default_session["id"] = host_session_id
            target_gm = gm
        else:
            target_gm = room_registry.create_room()
        room_code = target_gm.ensure_lobby()
        room_registry.register(target_gm)
        session["host_room_code"] = room_code
        join_url = f"{request.host_url.rstrip('/')}/join/{room_code}"
        return render_template(
            "index.html",
            players=saved_players,
            default_songs_per_player=DEFAULT_SONGS_PER_PLAYER,
            room_code=room_code,
            join_url=join_url,
            lobby_players=target_gm.get_lobby_players_public(),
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

        host_token, host_oauth_id = _get_session_host_token()
        if _is_web_host_oauth() and host_token is None:
            flash("Please connect your Spotify account before starting a game.", "error")
            return redirect(url_for("host_setup"))

        store.save(players)

        all_songs: list[Song] = []
        failed_players: list[str] = []
        auth_error = False

        for player, link in players.items():
            try:
                playlist_songs = (
                    sp.fetch_playlist_songs(player, link, token_info=host_token)
                    if host_token is not None
                    else sp.fetch_playlist_songs(player, link)
                )
                if not playlist_songs:
                    failed_players.append(f"{player} (no playable tracks)")
                else:
                    all_songs.extend(playlist_songs)
            except SpotifyOauthError as exc:
                logger.warning("Spotify OAuth error while loading %s: %s", player, exc)
                auth_error = True
                if not _is_web_host_oauth() and "invalid_grant" in str(exc):
                    _clear_host_cache()
                break
            except SpotifyException as exc:
                logger.warning("Error loading playlist for %s (%s): %s", player, link, exc)
                failed_players.append(_format_spotify_load_error(player, link, exc))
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

        target_gm = _resolve_host_game()
        target_gm.start_new_game(
            players,
            all_songs,
            guess_owner=guess_owner,
            guess_song=guess_song,
            song_mode=song_mode,
            songs_per_player=songs_per_player,
        )
        room_registry.register(target_gm)
        session["host_room_code"] = target_gm.room_code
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

        target_gm = _resolve_host_game()
        lobby_entries = target_gm.get_lobby_player_entries()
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
            state = setup_states.setdefault(id(target_gm), _default_setup_state())
            if state["status"] in {"auth", "loading"}:
                return jsonify({"status": state["status"], "message": "Setup already in progress"}), 202
            state.update(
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
        _, current_host_oauth_id = _get_session_host_token()
        if current_host_oauth_id:
            _bind_room_host_token(target_gm, current_host_oauth_id)
        host_redirect_uri = _get_host_redirect_uri()
        thread = threading.Thread(
            target=_run_setup_job,
            args=(target_gm, combined_sources),
            kwargs={
                "guess_owner": guess_owner,
                "guess_song": guess_song,
                "song_mode": song_mode,
                "songs_per_player": songs_per_player,
                "preserve_lobby": True,
                "host_oauth_id": current_host_oauth_id,
                "host_redirect_uri": host_redirect_uri,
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
        redirect_uri = _get_host_redirect_uri()
        target_gm = _resolve_host_game()
        with oauth_lock:
            pending_host_oauth[host_state] = {
                "event": None,
                "error": None,
                "redirect_to": "/host",
                "redirect_uri": redirect_uri,
                "room_id": id(target_gm),
                "host_oauth_id": None,
                "created_at": time.time(),
            }
        if _is_web_host_oauth():
            oauth = sp.create_host_oauth(redirect_uri=redirect_uri, state=host_state)
            auth_url = oauth.get_authorize_url()
        else:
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

        host_entry: dict[str, Any] | None = None
        if state:
            with oauth_lock:
                host_entry = pending_host_oauth.pop(state, None)

        if host_entry is not None:
            host_ev: threading.Event | None = host_entry.get("event")
            host_redirect_to: str | None = host_entry.get("redirect_to")
            if request.args.get("error") or not code:
                with oauth_lock:
                    host_entry["error"] = "Spotify authorization was denied."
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
                if _is_web_host_oauth():
                    oauth = sp.create_host_oauth(redirect_uri=host_entry.get("redirect_uri"))
                    token_info = oauth.get_access_token(code, as_dict=True, check_cache=False)
                    if not isinstance(token_info, dict) or not token_info.get("access_token"):
                        raise ValueError("Missing access_token in Spotify response")
                    host_oauth_id = session.get("host_spotify_oauth_id") or secrets.token_urlsafe(24)
                    now_ts = time.time()
                    with oauth_lock:
                        host_oauth_tokens[host_oauth_id] = {
                            "token_info": token_info,
                            "redirect_uri": host_entry.get("redirect_uri") or cfg.spotify_redirect_uri,
                            "updated_at": now_ts,
                        }
                        if host_entry.get("room_id") is not None:
                            room_host_oauth[int(host_entry["room_id"])] = host_oauth_id
                        host_entry["host_oauth_id"] = host_oauth_id
                        host_entry["error"] = None
                    session["host_spotify_oauth_id"] = host_oauth_id
                else:
                    sp.complete_host_auth(code)
                    with oauth_lock:
                        host_entry["error"] = None
            except Exception as exc:
                logger.warning("Host Spotify OAuth callback error: %s", exc)
                with oauth_lock:
                    host_entry["error"] = "Spotify token exchange failed."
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
        now_ts = time.time()
        with oauth_lock:
            # Prune expired player OAuth tokens to prevent unbounded memory growth
            for old_id, rec in list(player_oauth_tokens.items()):
                if (now_ts - float(rec.get("updated_at") or 0)) > TOKEN_TTL_SECONDS:
                    del player_oauth_tokens[old_id]
            player_oauth_tokens[oauth_id] = {
                "token_info": token_info,
                "redirect_uri": redirect_uri,
                "display_name": None,
                "updated_at": now_ts,
            }
        session["spotify_oauth_id"] = oauth_id
        return redirect(next_url)

    @app.route("/api/host/spotify")
    def api_host_spotify():
        host_token, host_oauth_id = _get_session_host_token()
        if _is_web_host_oauth():
            if host_token is None:
                return jsonify({"connected": False, "devices": [], "active_device": None})
        elif host_token is None and not sp.has_cached_token():
            return jsonify({"connected": False, "devices": [], "active_device": None})
        try:
            status = (
                sp.fetch_host_status(token_info=host_token)
                if host_token is not None
                else sp.fetch_host_status()
            )
            return jsonify(status)
        except SpotifyOauthError as exc:
            logger.warning("Host Spotify OAuth error during status check: %s", exc)
            if "invalid_grant" in str(exc):
                if host_oauth_id:
                    session.pop("host_spotify_oauth_id", None)
                    with oauth_lock:
                        host_oauth_tokens.pop(host_oauth_id, None)
                elif not _is_web_host_oauth():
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
        host_oauth_id = session.pop("host_spotify_oauth_id", None)
        if host_oauth_id:
            with oauth_lock:
                host_oauth_tokens.pop(host_oauth_id, None)
                for rid, bound_id in list(room_host_oauth.items()):
                    if bound_id == host_oauth_id:
                        room_host_oauth.pop(rid, None)
        if not _is_web_host_oauth():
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
        target_gm = _resolve_host_game()
        room_code = target_gm.room_code or target_gm.ensure_lobby()
        room_registry.register(target_gm)
        join_url = f"{request.host_url.rstrip('/')}/join/{room_code}"
        return jsonify(
            {
                "room_code": room_code,
                "join_url": join_url,
                "game_started": target_gm.game_started,
                "lobby_players": target_gm.get_lobby_players_public(),
            }
        )

    @app.route("/api/lobby/player/<path:player_name>", methods=["DELETE"])
    def api_lobby_remove_player(player_name: str):
        target_gm = _resolve_host_game()
        removed = target_gm.remove_lobby_player(player_name)
        return jsonify({"removed": removed, "lobby_players": target_gm.get_lobby_players_public()})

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
                host_token, _ = _get_session_host_token()
                if _is_web_host_oauth():
                    if host_token is None:
                        return jsonify({"error": "Connect your Spotify account to use this source."}), 401
                    token_info = host_token
                else:
                    if host_token is None and not sp.has_cached_token():
                        return jsonify({"error": "Connect your Spotify account to use this source."}), 401
                    token_info = host_token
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

        target_gm = room_registry.get_by_code(room_code)
        if target_gm is None:
            return jsonify({"error": "Room not found."}), 404

        payload, err = target_gm.register_lobby_player(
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
        return jsonify(_get_setup_state(_resolve_host_game()))

    @app.route("/game")
    def game():
        target_gm = _resolve_host_game()
        if not target_gm.has_songs:
            return redirect(url_for("host_setup"))
        join_url = f"{request.host_url.rstrip('/')}/join/{target_gm.room_code}"
        return render_template(
            "game.html",
            players=target_gm.player_names,
            auto_reveal_seconds=cfg.auto_reveal_seconds,
            room_code=target_gm.room_code,
            join_url=join_url,
            mode_label=target_gm.mode_label,
            guess_owner=target_gm.guess_owner,
            guess_song=target_gm.guess_song,
        )

    @app.route("/join")
    @app.route("/join/<room_code>")
    def join_page(room_code: str = ""):
        return render_template("play.html", initial_room_code=room_code.strip().upper())

    @app.route("/api/qr.svg")
    def api_qr_svg():
        target_gm = _resolve_host_game()
        if not target_gm.room_code:
            return jsonify({"error": "No active room"}), 404
        join_url = f"{request.host_url.rstrip('/')}/join/{target_gm.room_code}"
        qr = segno.make(join_url)
        buf = io.BytesIO()
        qr.save(buf, kind="svg", scale=6, border=2, dark="#121212", light="#ffffff")
        return Response(buf.getvalue(), mimetype="image/svg+xml")

    @app.route("/api/reveal", methods=["POST"])
    def api_reveal():
        return jsonify(_resolve_host_game().reveal_round())

    @app.route("/api/auto-reveal", methods=["POST"])
    def api_auto_reveal():
        data = request.get_json(silent=True) or {}
        enabled = bool(data.get("enabled", False))
        return jsonify(_resolve_host_game().set_auto_reveal(enabled))

    @app.route("/api/replay", methods=["POST"])
    def api_replay():
        target_gm = _resolve_host_game()
        payload, err = target_gm.replay_with_new_songs()
        if err or payload is None:
            return jsonify({"error": err or "Could not replay game."}), 400
        has_auth, _ = _get_room_host_token(target_gm, allow_session=True)
        if has_auth:
            supervisor.note_transition(target_gm)
            try:
                _start_current_song_playback(target_gm, allow_session=True)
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
            if as_host:
                host_token, _ = _get_session_host_token()
                if host_token is not None:
                    token_info = host_token
                elif not _is_web_host_oauth() and sp.has_cached_token():
                    token_info = None
                else:
                    return jsonify(
                        {
                            "error": "Connect your Spotify account to like tracks.",
                            "needs_spotify": True,
                        }
                    ), 401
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
        target_gm = _resolve_host_game()
        song = target_gm.get_current_song()
        if song is None:
            return jsonify({"error": "No active song."}), 404
        if not target_gm.get_host_round_state().get("revealed"):
            return jsonify({"error": "Lyrics are only available after reveal."}), 403

        if song.uri in lyrics_cache:
            lyrics_cache.move_to_end(song.uri)
            lyrics = lyrics_cache[song.uri]
        else:
            lyrics = _fetch_lyrics(song.title, song.artist, song.duration_ms)
            lyrics_cache[song.uri] = lyrics
            while len(lyrics_cache) > MAX_LYRICS_CACHE:
                lyrics_cache.popitem(last=False)

        if not lyrics:
            return jsonify({"error": "No lyrics found for this track."}), 404

        return jsonify({"title": song.title, "artist": song.artist, "lyrics": lyrics})

    @app.route("/api/room/<room_code>")
    def api_room_info(room_code: str):
        target_gm = room_registry.get_by_code(room_code)
        info = target_gm.get_room_info(room_code) if target_gm is not None else None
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
        target_gm = room_registry.get_by_code(room_code)
        if target_gm is None:
            return jsonify({"error": "Room not found or no active game."}), 400
        payload, err = target_gm.join_player(room_code, player_name.strip(), existing_token)
        if err:
            status_code = 409 if "already joined" in err else 400
            return jsonify({"error": err}), status_code
        return jsonify(payload)

    @app.route("/api/room/<room_code>/state")
    def api_room_state(room_code: str):
        token = request.headers.get("X-Player-Token") or request.args.get("token", "")
        if not token:
            return jsonify({"error": "Missing player token"}), 401
        target_gm = room_registry.get_by_code(room_code)
        if target_gm is None:
            return jsonify({"error": "Room not found."}), 404
        target_gm.check_auto_reveal()
        etag = f'W/"v{target_gm.state_version}"'
        if request.headers.get("If-None-Match") == etag:
            return Response(status=304, headers={"ETag": etag, "Cache-Control": "no-cache"})
        payload, err = target_gm.get_player_state(room_code, token)
        if err:
            status_code = 404 if "Room not found" in err else 401
            return jsonify({"error": err}), status_code
        resp = jsonify(payload)
        resp.headers["ETag"] = f'W/"v{payload.get("state_version", target_gm.state_version)}"'
        resp.headers["Cache-Control"] = "no-cache"
        return resp

    @app.route("/api/room/<room_code>/stream")
    def api_room_stream(room_code: str):
        """Server-Sent Events stream pushing room state only when state_version changes."""
        token = request.headers.get("X-Player-Token") or request.args.get("token", "")
        if not token:
            return jsonify({"error": "Missing player token"}), 401
        target_gm = room_registry.get_by_code(room_code)
        if target_gm is None:
            return jsonify({"error": "Room not found."}), 404
        initial, err = target_gm.get_player_state(room_code, token)
        if err or initial is None:
            status_code = 404 if err and "Room not found" in err else 401
            return jsonify({"error": err or "Session not found."}), status_code

        @stream_with_context
        def _event_stream():
            sub_q = target_gm.subscribe()
            try:
                last_ver = initial.get("state_version")
                yield f"event: state\ndata: {json.dumps(initial, separators=(',', ':'))}\n\n"
                while True:
                    # Compute smart wait timeout so auto-reveal fires promptly even if idle
                    rem = initial.get("reveal_remaining_s")
                    wait_s = 25.0
                    if isinstance(rem, (int, float)) and rem >= 0:
                        wait_s = min(wait_s, max(0.5, float(rem) + 0.25))
                    try:
                        sub_q.get(timeout=wait_s)
                        # Coalesce rapid burst notifications
                        while not sub_q.empty():
                            try:
                                sub_q.get_nowait()
                            except queue.Empty:
                                break
                    except queue.Empty:
                        target_gm.check_auto_reveal()

                    state, state_err = target_gm.get_player_state(room_code, token)
                    if state_err or state is None:
                        yield f"event: closed\ndata: {json.dumps({'error': state_err or 'Room closed'})}\n\n"
                        return
                    cur_ver = state.get("state_version")
                    if cur_ver != last_ver:
                        last_ver = cur_ver
                        yield f"event: state\ndata: {json.dumps(state, separators=(',', ':'))}\n\n"
                    else:
                        yield ": ping\n\n"
            finally:
                target_gm.unsubscribe(sub_q)

        return Response(
            _event_stream(),
            mimetype="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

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
        target_gm = room_registry.get_by_code(room_code)
        if target_gm is None:
            return jsonify({"error": "Invalid room code."}), 400
        payload, err = target_gm.submit_vote(room_code, token, guess.strip(), guess_type=guess_type)
        if err:
            status_code = 409 if "already" in err or "closed" in err else 400
            return jsonify({"error": err}), status_code
        return jsonify(payload)

    def _start_current_song_playback(
        target_gm: GameManager | None = None,
        *,
        allow_session: bool = False,
    ) -> str:
        """Start or resume the current song on Spotify without dropping mobile audio focus."""
        active_gm = target_gm or gm
        song = active_gm.get_current_song()
        if song is None:
            return "no_song"

        has_auth, token_info = _get_room_host_token(active_gm, allow_session=allow_session)
        if not has_auth:
            raise PermissionError("Connect your Spotify account to control playback.")

        next_song_uri = active_gm.get_next_song_uri()
        current_idx = active_gm.current_index

        current_playback = (
            sp.current_playback(token_info=token_info)
            if token_info is not None
            else sp.current_playback()
        )
        current_item = (current_playback or {}).get("item")
        if current_item and current_item.get("uri") == song.uri:
            if not current_playback.get("is_playing"):
                if token_info is not None:
                    sp.start_playback(token_info=token_info)
                else:
                    sp.start_playback()
                return "resumed"

            if active_gm.last_queued_index != current_idx:
                if next_song_uri:
                    try:
                        if token_info is not None:
                            sp.add_to_queue(next_song_uri, token_info=token_info)
                        else:
                            sp.add_to_queue(next_song_uri)
                    except Exception:
                        pass
                active_gm.last_queued_index = current_idx
                return "playing (continued, queued next)"
            return "playing (continued)"

        uris = [song.uri]
        if next_song_uri:
            uris.append(next_song_uri)

        if token_info is not None:
            sp.start_playback(uris=uris, token_info=token_info)
        else:
            sp.start_playback(uris=uris)
        active_gm.last_queued_index = current_idx
        supervisor.note_transition(active_gm)
        return "playing"

    supervisor = PlaybackSupervisor(
        gm,
        sp,
        _start_current_song_playback,
        spotify_poll_interval=6.0 if should_start_supervisor else 0.0,
        room_registry=room_registry,
        get_room_token_fn=_get_room_host_token,
        on_evict_fn=_cleanup_stale_host_tokens,
    )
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
        target_gm = room_registry.get_by_code(room_code)
        if target_gm is None:
            return jsonify({"error": "Invalid room code."}), 400
        payload, err = target_gm.vote_skip(room_code, token, expected_index=expected_index)
        if err:
            return jsonify({"error": err}), 400
        if payload and payload.get("skipped"):
            has_auth, token_info = _get_room_host_token(target_gm)
            if has_auth:
                supervisor.note_transition(target_gm)
                try:
                    if target_gm.get_current_song() is not None:
                        _start_current_song_playback(target_gm)
                    elif token_info is not None:
                        sp.pause_playback(token_info=token_info)
                    else:
                        sp.pause_playback()
                except Exception as exc:
                    logger.warning("Playback transition on vote-skip failed: %s", exc)
        return jsonify(payload)

    @app.route("/api/current")
    def api_current():
        return jsonify(_resolve_host_game().get_current_payload())

    @app.route("/api/play", methods=["POST"])
    def api_play():
        target_gm = _resolve_host_game()
        if target_gm.get_current_song() is None:
            return jsonify({"error": "No song to play"}), 400

        try:
            status = _start_current_song_playback(target_gm, allow_session=True)
            return jsonify({"status": status})
        except PermissionError as exc:
            return jsonify({"error": str(exc)}), 401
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
        target_gm = _resolve_host_game()
        has_auth, token_info = _get_room_host_token(target_gm, allow_session=True)
        if not has_auth:
            return jsonify({"error": "Connect your Spotify account to control playback."}), 401
        try:
            if token_info is not None:
                sp.pause_playback(token_info=token_info)
            else:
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
        target_gm = _resolve_host_game()
        supervisor.note_transition(target_gm)
        return jsonify(target_gm.advance(expected_index=expected_index))

    @app.route("/api/previous", methods=["POST"])
    def api_previous():
        target_gm = _resolve_host_game()
        supervisor.note_transition(target_gm)
        return jsonify(target_gm.previous())

    @app.route("/api/jump", methods=["POST"])
    def api_jump():
        data = request.get_json(silent=True) or {}
        new_index = data.get("index")
        if not _is_strict_int(new_index):
            return jsonify({"error": "Invalid 'index' parameter"}), 400
        target_gm = _resolve_host_game()
        supervisor.note_transition(target_gm)
        return jsonify(target_gm.jump_to(new_index))

    @app.route("/api/status")
    def api_status():
        target_gm = _resolve_host_game()
        host_mp = target_gm.get_host_round_state()
        try:
            has_auth, token_info = _get_room_host_token(target_gm, allow_session=True)
            cache_hit, playback, cache_err = (
                supervisor.get_cached_playback(target_gm) if has_auth else (False, None, None)
            )
            if has_auth:
                if cache_hit and cache_err is None:
                    pass
                elif token_info is not None:
                    playback = sp.current_playback(token_info=token_info)
                else:
                    playback = sp.current_playback()
            else:
                playback = None
            if not playback:
                return jsonify(
                    {
                        "is_playing": False,
                        "progress_ms": 0,
                        "duration_ms": 0,
                        "uri": None,
                        "scores": target_gm.scores,
                        "playing_index": -1,
                        **host_mp,
                    }
                )

            item = playback.get("item")
            current_uri = item.get("uri") if item else None
            playing_index = target_gm.find_playing_index(current_uri)

            return jsonify(
                {
                    "is_playing": bool(playback.get("is_playing")),
                    "progress_ms": int(playback.get("progress_ms") or 0),
                    "duration_ms": int(item.get("duration_ms") or 0) if item else 0,
                    "uri": current_uri,
                    "scores": target_gm.scores,
                    "playing_index": playing_index,
                    **host_mp,
                }
            )
        except Exception as exc:
            logger.warning("Playback status polling error: %s", exc)
            return jsonify({"error": str(exc), "scores": target_gm.scores, **host_mp}), 500

    @app.route("/api/score", methods=["POST"])
    def api_score():
        data = request.get_json(silent=True) or {}
        player = data.get("player")
        delta = data.get("delta", 1)
        if not isinstance(player, str) or not _is_strict_int(delta):
            return jsonify({"error": "Invalid 'player' or 'delta' parameter"}), 400
        return jsonify(_resolve_host_game().update_score(player, delta))

    return app


def main() -> None:
    """Run the SpotiShuffle web server."""
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    cfg = Config()
    app = create_app(cfg)
    app.run(host=cfg.host, port=cfg.port, debug=cfg.debug)
