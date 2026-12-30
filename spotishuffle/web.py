"""Flask web application factory and HTTP/API routes for SpotiShuffle."""

from __future__ import annotations

import io
import logging
import re
import threading
from typing import Any

import requests
import segno
from flask import Flask, Response, flash, jsonify, redirect, render_template, request, url_for
from spotipy.exceptions import SpotifyException
from spotipy.oauth2 import SpotifyOauthError

from spotishuffle.config import BASE_DIR, Config
from spotishuffle.game import SONG_MODES, GameManager, PlayerStore
from spotishuffle.spotify_client import Song, SpotifyService

logger = logging.getLogger(__name__)


def _is_strict_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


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


def create_app(
    config: Config | None = None,
    spotify: SpotifyService | None = None,
    game: GameManager | None = None,
    player_store: PlayerStore | None = None,
) -> Flask:
    """Create and configure the SpotiShuffle Flask application."""
    cfg = config or Config()
    sp = spotify or SpotifyService(cfg)
    gm = game or GameManager(scoring_window_seconds=cfg.auto_reveal_seconds)
    store = player_store or PlayerStore(cfg.players_file)

    app = Flask(
        __name__,
        template_folder=str(BASE_DIR / "templates"),
        static_folder=str(BASE_DIR / "static"),
    )
    app.secret_key = cfg.secret_key

    setup_lock = threading.Lock()
    lyrics_cache: dict[str, str | None] = {}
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
        players: dict[str, str],
        *,
        guess_owner: bool = True,
        guess_song: bool = False,
        song_mode: str = "title_only",
    ) -> None:
        total = len(players)
        all_songs: list[Song] = []
        failed_players: list[str] = []

        if not sp.has_cached_token():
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
                    (BASE_DIR / ".cache").unlink(missing_ok=True)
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

        for idx, (player, link) in enumerate(players.items(), start=1):
            base_percent = int(((idx - 1) / total) * 90)
            _set_setup_state(
                status="loading",
                step=f"Loading playlist {idx}/{total}: {player}",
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
                    step=f"Loading playlist {_idx}/{total}: {_player}",
                    detail=f"{running_total} tracks loaded so far...",
                    tracks_loaded=running_total,
                )

            try:
                playlist_songs = sp.fetch_playlist_songs(player, link, on_progress=_on_page)
                if not playlist_songs:
                    failed_players.append(f"{player} (no playable tracks)")
                else:
                    all_songs.extend(playlist_songs)
            except SpotifyOauthError as exc:
                logger.warning("Spotify OAuth error while loading %s: %s", player, exc)
                if "invalid_grant" in str(exc):
                    cache_file = BASE_DIR / ".cache"
                    if cache_file.exists():
                        cache_file.unlink(missing_ok=True)
                _set_setup_state(
                    status="error",
                    step="Spotify authentication failed",
                    detail="",
                    percent=0,
                    error="Spotify session expired (refresh token revoked). Cache cleared — click Start Game again to re-authenticate.",
                )
                return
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
            players,
            all_songs,
            guess_owner=guess_owner,
            guess_song=guess_song,
            song_mode=song_mode,
        )
        _set_setup_state(
            status="done",
            step=f"Loaded {len(all_songs)} tracks!",
            detail="Starting game...",
            percent=100,
            completed_players=total,
            tracks_loaded=len(all_songs),
            warnings=failed_players,
            error=None,
        )

    @app.route("/")
    def index():
        saved_players = store.load()
        return render_template("index.html", players=saved_players)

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
        song_mode = request.form.get("song_mode", "title_only")
        if song_mode not in SONG_MODES:
            song_mode = "title_only"

        if not players:
            flash("Please add at least one player with a valid Spotify playlist link.", "error")
            return redirect(url_for("index"))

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
                    cache_file = BASE_DIR / ".cache"
                    if cache_file.exists():
                        cache_file.unlink(missing_ok=True)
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
            return redirect(url_for("index"))

        if failed_players:
            flash(
                f"Could not load playlist(s) for: {', '.join(failed_players)}.",
                "warning",
            )

        if not all_songs:
            flash("No playable songs were loaded. Check your playlist links and Spotify auth.", "error")
            return redirect(url_for("index"))

        gm.start_new_game(
            players,
            all_songs,
            guess_owner=guess_owner,
            guess_song=guess_song,
            song_mode=song_mode,
        )
        return redirect(url_for("game"))

    @app.route("/api/setup/start", methods=["POST"])
    def api_setup_start():
        data = request.get_json(silent=True) or {}
        raw_players = data.get("players")
        if not isinstance(raw_players, list):
            return jsonify({"error": "Invalid 'players' payload"}), 400

        players: dict[str, str] = {}
        for entry in raw_players:
            if not isinstance(entry, dict):
                continue
            clean_name = str(entry.get("name", "")).strip()
            clean_link = str(entry.get("link", "")).strip()
            if clean_name and clean_link:
                players[clean_name] = clean_link

        guess_owner = bool(data.get("guess_owner", True))
        guess_song = bool(data.get("guess_song", False))
        song_mode = str(data.get("song_mode", "title_only"))
        if song_mode not in SONG_MODES:
            song_mode = "title_only"
        if not guess_owner and not guess_song:
            return jsonify({"error": "Select at least one game mode (Guess Playlist Owner or Guess Song)."}), 400

        if not players:
            return jsonify(
                {"error": "Please add at least one player with a valid Spotify playlist link."}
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
                    "total_players": len(players),
                    "tracks_loaded": 0,
                    "auth_url": None,
                    "warnings": [],
                    "error": None,
                }
            )

        store.save(players)
        thread = threading.Thread(
            target=_run_setup_job,
            args=(players,),
            kwargs={
                "guess_owner": guess_owner,
                "guess_song": guess_song,
                "song_mode": song_mode,
            },
            daemon=True,
        )
        thread.start()
        return jsonify({"status": "started", "total_players": len(players)}), 202

    @app.route("/api/setup/progress")
    def api_setup_progress():
        with setup_lock:
            return jsonify(dict(setup_state))

    @app.route("/game")
    def game():
        if not gm.has_songs:
            return redirect(url_for("index"))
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
        if not gm.has_songs or not gm.room_code:
            return jsonify({"error": "No active game"}), 404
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
            try:
                sp.pause_playback()
            except Exception:
                pass
        return jsonify(payload)

    @app.route("/api/current")
    def api_current():
        return jsonify(gm.get_current_payload())

    @app.route("/api/play", methods=["POST"])
    def api_play():
        song = gm.get_current_song()
        if song is None:
            return jsonify({"error": "No song to play"}), 400

        next_song_uri = gm.get_next_song_uri()
        current_idx = gm.current_index

        try:
            current_playback = sp.current_playback()
            current_item = (current_playback or {}).get("item")
            if current_item and current_item.get("uri") == song.uri:
                if not current_playback.get("is_playing"):
                    sp.start_playback()
                    return jsonify({"status": "resumed"})

                if gm.last_queued_index != current_idx:
                    if next_song_uri:
                        sp.add_to_queue(next_song_uri)
                    gm.last_queued_index = current_idx
                    return jsonify({"status": "playing (continued, queued next)"})
                return jsonify({"status": "playing (continued)"})

            uris = [song.uri]
            if next_song_uri:
                uris.append(next_song_uri)

            sp.start_playback(uris=uris)
            gm.last_queued_index = current_idx
            return jsonify({"status": "playing"})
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
        return jsonify(gm.advance(expected_index=expected_index))

    @app.route("/api/previous", methods=["POST"])
    def api_previous():
        return jsonify(gm.previous())

    @app.route("/api/jump", methods=["POST"])
    def api_jump():
        data = request.get_json(silent=True) or {}
        new_index = data.get("index")
        if not _is_strict_int(new_index):
            return jsonify({"error": "Invalid 'index' parameter"}), 400
        return jsonify(gm.jump_to(new_index))

    @app.route("/api/status")
    def api_status():
        host_mp = gm.get_host_round_state()
        try:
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
