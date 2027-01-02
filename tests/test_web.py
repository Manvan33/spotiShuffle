"""Unit tests for the SpotiShuffle Flask web routes and JSON API."""

from __future__ import annotations

import random
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

from spotishuffle.config import Config
from spotishuffle.game import GameManager, PlayerStore
from spotishuffle.spotify_client import Song
from spotishuffle.web import create_app


class TestWebApp(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.players_path = Path(self._tmpdir.name) / "players.json"
        self.spotify = MagicMock()
        self.game = GameManager(rng=random.Random(7))
        self.store = PlayerStore(self.players_path)
        self.app = create_app(
            config=Config(players_file=self.players_path, secret_key="test-secret"),
            spotify=self.spotify,
            game=self.game,
            player_store=self.store,
        )
        self.client = self.app.test_client()

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def test_index_and_empty_setup_redirect(self) -> None:
        landing = self.client.get("/")
        self.assertEqual(landing.status_code, 200)
        self.assertIn(b"SongsRoulette", landing.data)
        self.assertIn(b"/host", landing.data)
        self.assertIn(b"/join", landing.data)

        res = self.client.get("/host")
        self.assertEqual(res.status_code, 200)
        self.assertIn(b"SongsRoulette", res.data)
        self.assertIn(b"How to Play SongsRoulette", res.data)
        self.assertIn(b'name="songs_per_player"', res.data)
        self.assertIn(b'id="host-spotify-card"', res.data)
        self.assertIn(b'id="host-self-form"', res.data)
        self.assertIn(b'id="host-method-tabs"', res.data)
        self.assertIn(b'id="lobby-players-list"', res.data)
        self.assertNotIn(b'id="players-container"', res.data)

        join_res = self.client.get("/join/ABCD")
        self.assertEqual(join_res.status_code, 200)
        self.assertIn(b'id="lobby-method-tabs"', join_res.data)
        self.assertIn(b'id="lobby-spotify-panel"', join_res.data)
        self.assertIn(b'id="lobby-link-panel"', join_res.data)
        self.assertEqual(join_res.data.count(b'id="lobby-screen"'), 1)

        res_empty = self.client.post("/setup", data={"player_name": [""], "playlist_link": [""]})
        self.assertEqual(res_empty.status_code, 302)
        self.assertTrue(res_empty.headers["Location"].endswith("/host"))

    def test_setup_game_and_api_flow(self) -> None:
        self.spotify.fetch_playlist_songs.return_value = [
            Song(player="O'Neil", title="Song A", artist="Artist A", uri="spotify:track:a", duration_ms=120_000),
            Song(player="O'Neil", title="Song B", artist="Artist B", uri="spotify:track:b", duration_ms=130_000),
        ]

        res = self.client.post(
            "/setup",
            data={
                "player_name": ["O'Neil"],
                "playlist_link": ["https://open.spotify.com/playlist/xyz"],
            },
        )
        self.assertEqual(res.status_code, 302)
        self.assertTrue(res.headers["Location"].endswith("/game"))

        # Game page renders cleanly with special characters in player name, host player view, and wrench toggle
        game_page = self.client.get("/game")
        self.assertEqual(game_page.status_code, 200)
        self.assertIn(b"data-player=\"O&#39;Neil\"", game_page.data)
        self.assertIn(b"How to Play SongsRoulette", game_page.data)
        self.assertIn(b'id="btn-toggle-admin"', game_page.data)
        self.assertIn(b'id="host-player-view"', game_page.data)
        self.assertIn(b'id="host-admin-view"', game_page.data)

        # Current song API
        current = self.client.get("/api/current").get_json()
        self.assertFalse(current["finished"])
        self.assertEqual(current["total"], 2)

        # Play API starts playback with current + next URI
        self.spotify.current_playback.return_value = None
        play_res = self.client.post("/api/play")
        self.assertEqual(play_res.status_code, 200)
        self.assertEqual(play_res.get_json()["status"], "playing")
        self.spotify.start_playback.assert_called_once()

        # Score API validates input and updates score
        bad_score = self.client.post("/api/score", json={"player": "O'Neil", "delta": True})
        self.assertEqual(bad_score.status_code, 400)

        good_score = self.client.post("/api/score", json={"player": "O'Neil", "delta": 2})
        self.assertEqual(good_score.status_code, 200)
        self.assertEqual(good_score.get_json(), {"O'Neil": 2})

        # Jump API validates input
        bad_jump = self.client.post("/api/jump", json={"index": "nope"})
        self.assertEqual(bad_jump.status_code, 400)

        good_jump = self.client.post("/api/jump", json={"index": 1})
        self.assertEqual(good_jump.status_code, 200)
        self.assertEqual(good_jump.get_json()["index"], 2)

        # Previous API
        prev = self.client.post("/api/previous")
        self.assertEqual(prev.status_code, 200)
        self.assertEqual(prev.get_json()["index"], 1)

        # Status API
        self.spotify.current_playback.return_value = {
            "is_playing": True,
            "progress_ms": 10_000,
            "item": {"uri": current["uri"], "duration_ms": 120_000},
        }
        status = self.client.get("/api/status").get_json()
        self.assertTrue(status["is_playing"])
        self.assertEqual(status["playing_index"], 0)
        self.assertEqual(status["scores"], {"O'Neil": 2})

    def test_async_setup_progress_api(self) -> None:
        import time

        self.spotify.has_cached_token.return_value = True

        def fake_fetch(player, link, on_progress=None):
            if on_progress:
                on_progress(1)
            return [Song(player=player, title="T1", artist="A1", uri="spotify:track:1", duration_ms=100_000)]

        self.spotify.fetch_playlist_songs.side_effect = fake_fetch

        self.client.get("/host")
        start_res = self.client.post(
            "/api/setup/start",
            json={"players": [{"name": "Alice", "link": "https://open.spotify.com/playlist/abc"}]},
        )
        self.assertEqual(start_res.status_code, 202)

        progress = {}
        for _ in range(50):
            progress = self.client.get("/api/setup/progress").get_json()
            if progress["status"] in {"done", "error"}:
                break
            time.sleep(0.02)

        self.assertEqual(progress["status"], "done")
        self.assertEqual(progress["percent"], 100)
        self.assertEqual(progress["tracks_loaded"], 1)

    def test_multiplayer_routes_and_qr(self) -> None:
        self.spotify.fetch_playlist_songs.side_effect = [
            [Song(player="Alice", title="Song A", artist="Artist A", uri="spotify:track:a", duration_ms=120_000)],
            [Song(player="Bob", title="Song B", artist="Artist B", uri="spotify:track:b", duration_ms=120_000)],
        ]
        self.client.post(
            "/setup",
            data={
                "player_name": ["Alice", "Bob"],
                "playlist_link": ["https://open.spotify.com/playlist/1", "https://open.spotify.com/playlist/2"],
            },
        )
        code = self.game.room_code

        # QR SVG endpoint works
        qr_res = self.client.get("/api/qr.svg")
        self.assertEqual(qr_res.status_code, 200)
        self.assertIn(b"<svg", qr_res.data)

        # Join page & room info
        self.assertEqual(self.client.get(f"/join/{code}").status_code, 200)
        info = self.client.get(f"/api/room/{code}").get_json()
        self.assertEqual(info["players"], ["Alice", "Bob"])

        # Player joins and votes
        joined = self.client.post(f"/api/room/{code}/join", json={"player": "Alice"}).get_json()
        token = joined["token"]
        owner = self.game.get_current_song().player

        vote_res = self.client.post(
            f"/api/room/{code}/vote",
            headers={"X-Player-Token": token},
            json={"guess": owner},
        )
        self.assertEqual(vote_res.status_code, 200)

        # State before reveal hides owner
        pre = self.client.get(f"/api/room/{code}/state", headers={"X-Player-Token": token}).get_json()
        self.assertFalse(pre["revealed"])
        self.assertNotIn("owner", pre)

        # Host reveals -> player sees result & earned points
        rev = self.client.post("/api/reveal").get_json()
        self.assertEqual(rev["owner"], owner)
        self.assertGreaterEqual(rev["scores"]["Alice"], 200)

        post = self.client.get(f"/api/room/{code}/state", headers={"X-Player-Token": token}).get_json()
        self.assertTrue(post["revealed"])
        self.assertTrue(post["my_correct"])
        self.assertGreaterEqual(post["my_points_earned"], 200)

    def test_dual_mode_api_voting(self) -> None:
        self.spotify.fetch_playlist_songs.return_value = [
            Song(player="Alice", title="Imagine", artist="John Lennon", uri="spotify:track:im", duration_ms=180_000),
            Song(player="Alice", title="Yesterday", artist="Beatles", uri="spotify:track:ye", duration_ms=125_000),
            Song(player="Alice", title="Let It Be", artist="Beatles", uri="spotify:track:lb", duration_ms=240_000),
            Song(player="Alice", title="Hey Jude", artist="Beatles", uri="spotify:track:hj", duration_ms=431_000),
        ]
        self.client.post(
            "/setup",
            data={
                "player_name": ["Alice"],
                "playlist_link": ["https://open.spotify.com/playlist/1"],
                "guess_owner": "on",
                "guess_song": "on",
            },
        )
        code = self.game.room_code
        token = self.client.post(f"/api/room/{code}/join", json={"player": "Alice"}).get_json()["token"]
        current_title = self.game.get_current_song().title

        pre = self.client.get(f"/api/room/{code}/state", headers={"X-Player-Token": token}).get_json()
        self.assertIsNone(pre["title"])
        self.assertTrue(pre["guess_owner"])
        self.assertTrue(pre["guess_song"])
        self.assertEqual(len(pre["song_options"]), 4)
        self.assertIn(current_title, pre["song_options"])

        r_song = self.client.post(
            f"/api/room/{code}/vote",
            headers={"X-Player-Token": token},
            json={"type": "song", "guess": current_title},
        )
        self.assertEqual(r_song.status_code, 200)

        r_owner = self.client.post(
            f"/api/room/{code}/vote",
            headers={"X-Player-Token": token},
            json={"type": "owner", "guess": "Alice"},
        )
        self.assertEqual(r_owner.status_code, 200)

        rev = self.client.post("/api/reveal").get_json()
        self.assertEqual(rev["title"], current_title)
        self.assertGreaterEqual(rev["scores"]["Alice"], 400)
        self.assertTrue(rev["round_outcomes"]["Alice"]["song_correct"])
        self.assertFalse(rev["round_outcomes"]["Alice"]["artist_correct"])
        self.assertTrue(rev["round_outcomes"]["Alice"]["owner_correct"])

        post = self.client.get(f"/api/room/{code}/state", headers={"X-Player-Token": token}).get_json()
        lb_alice = post["leaderboard"][0]
        self.assertTrue(lb_alice["song_correct"])
        self.assertFalse(lb_alice["artist_correct"])
        self.assertTrue(lb_alice["owner_correct"])

        # Majority skip (1/1 joined) advances to next song and starts playback immediately
        skip_res = self.client.post(
            f"/api/room/{code}/skip",
            headers={"X-Player-Token": token},
        )
        self.assertEqual(skip_res.status_code, 200)
        self.assertTrue(skip_res.get_json()["skipped"])
        self.assertEqual(self.game.current_index, 1)
        self.spotify.start_playback.assert_called()


        # Lyrics are blocked before reveal and returned after reveal
        from unittest.mock import patch

        self.game.advance()
        self.assertEqual(self.client.get("/api/lyrics").status_code, 403)

        self.client.post("/api/reveal")
        with patch("spotishuffle.web._fetch_lyrics", return_value="Imagine all the people"):
            lyr = self.client.get("/api/lyrics")
            self.assertEqual(lyr.status_code, 200)
            self.assertEqual(lyr.get_json()["lyrics"], "Imagine all the people")

    def test_lobby_self_registration_oauth_and_transition_to_game(self) -> None:
        import time

        # 1. Host setup page creates a lobby room code and QR works immediately
        idx_res = self.client.get("/host")
        self.assertEqual(idx_res.status_code, 200)
        lobby = self.client.get("/api/lobby/state").get_json()
        code = lobby["room_code"]
        self.assertEqual(len(code), 4)
        self.assertFalse(lobby["game_started"])
        self.assertEqual(self.client.get("/api/qr.svg").status_code, 200)

        # 2. Room info before game starts shows lobby mode
        room_info = self.client.get(f"/api/room/{code}").get_json()
        self.assertFalse(room_info["game_started"])

        # 3. Trying to register liked_songs without Spotify OAuth returns 401
        unauth = self.client.post(
            f"/api/room/{code}/register",
            json={"name": "Ivan", "source_type": "liked_songs"},
        )
        self.assertEqual(unauth.status_code, 401)

        # 4. Simulate Spotify OAuth login + callback
        fake_oauth = MagicMock()
        fake_oauth.get_authorize_url.return_value = "https://accounts.spotify.com/authorize?mock=1"
        fake_oauth.get_access_token.return_value = {
            "access_token": "tok_ivan",
            "expires_at": int(time.time()) + 3600,
        }
        self.spotify.create_player_oauth.return_value = fake_oauth
        self.spotify.fetch_user_profile_and_playlists.return_value = {
            "id": "ivan123",
            "display_name": "Ivan",
            "playlists": [
                {"id": "pl1", "name": "My Chill Mix", "tracks_total": 42, "owner": "Ivan", "is_spotify_generated": False}
            ],
        }

        login_res = self.client.get(f"/auth/spotify/login?room={code}&next=/join/{code}")
        self.assertEqual(login_res.status_code, 302)
        with self.client.session_transaction() as sess:
            state_val = sess["oauth_state"]

        cb_res = self.client.get(f"/auth/spotify/callback?code=abc&state={state_val}")
        self.assertEqual(cb_res.status_code, 302)
        self.assertTrue(cb_res.headers["Location"].endswith(f"/join/{code}"))

        me = self.client.get("/api/spotify/me").get_json()
        self.assertTrue(me["connected"])
        self.assertEqual(me["display_name"], "Ivan")
        self.assertEqual(len(me["playlists"]), 1)

        # 5. Player registers in the lobby with Liked Songs
        reg = self.client.post(
            f"/api/room/{code}/register",
            json={"name": "Ivan", "source_type": "liked_songs", "source_label": "Liked Songs"},
        )
        self.assertEqual(reg.status_code, 200)
        reg_data = reg.get_json()
        ivan_token = reg_data["token"]
        self.assertTrue(reg_data["waiting"])

        # Waiting state returns waiting=True and lobby players
        wait_state = self.client.get(
            f"/api/room/{code}/state",
            headers={"X-Player-Token": ivan_token},
        ).get_json()
        self.assertTrue(wait_state["waiting"])
        self.assertEqual(wait_state["me"], "Ivan")

        # 6. Host starts game combining lobby player (Ivan) + manual player (Louis)
        self.spotify.has_cached_token.return_value = True
        self.spotify.fetch_user_source_songs.return_value = [
            Song(player="Ivan", title="Liked Track", artist="Artist I", uri="spotify:track:i1", duration_ms=150_000)
        ]
        self.spotify.fetch_playlist_songs.return_value = [
            Song(player="Louis", title="Manual Track", artist="Artist L", uri="spotify:track:l1", duration_ms=160_000)
        ]

        start_res = self.client.post(
            "/api/setup/start",
            json={"players": [{"name": "Louis", "link": "https://open.spotify.com/playlist/abc"}]},
        )
        self.assertEqual(start_res.status_code, 202)
        self.assertEqual(start_res.get_json()["total_players"], 2)

        for _ in range(50):
            prog = self.client.get("/api/setup/progress").get_json()
            if prog["status"] in {"done", "error"}:
                break
            time.sleep(0.02)
        self.assertEqual(prog["status"], "done")

        # 7. Ivan's existing token seamlessly transitions from waiting room into active game!
        active_state = self.client.get(
            f"/api/room/{code}/state",
            headers={"X-Player-Token": ivan_token},
        ).get_json()
        self.assertFalse(active_state.get("waiting", False))
        self.assertEqual(active_state["me"], "Ivan")
        self.assertEqual(active_state["total"], 2)
        self.assertIn("Louis", active_state["players"])

    def test_healthz_endpoint(self) -> None:
        res = self.client.get("/healthz")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.get_json(), {"status": "ok"})

    def test_host_web_oauth_setup_flow(self) -> None:
        import time
        from urllib.parse import parse_qs, urlparse

        self.spotify.uses_web_oauth.return_value = True
        fake_host_oauth = MagicMock()
        fake_host_oauth.get_authorize_url.side_effect = lambda: (
            f"https://accounts.spotify.com/authorize?state={self.spotify.create_host_oauth.call_args.kwargs['state']}"
        )
        fake_host_oauth.get_access_token.return_value = {
            "access_token": "tok_host_a",
            "refresh_token": "ref_host_a",
            "expires_at": int(time.time()) + 3600,
        }
        self.spotify.create_host_oauth.return_value = fake_host_oauth
        self.spotify.fetch_playlist_songs.return_value = [
            Song(player="Alice", title="T1", artist="A1", uri="spotify:track:1", duration_ms=100_000)
        ]

        self.client.get("/host")
        start_res = self.client.post(
            "/api/setup/start",
            json={"players": [{"name": "Alice", "link": "https://open.spotify.com/playlist/abc"}]},
        )
        self.assertEqual(start_res.status_code, 202)

        auth_url = None
        for _ in range(50):
            prog = self.client.get("/api/setup/progress").get_json()
            if prog["status"] == "auth" and prog.get("auth_url"):
                auth_url = prog["auth_url"]
                break
            time.sleep(0.02)

        self.assertIsNotNone(auth_url)
        state = parse_qs(urlparse(auth_url).query)["state"][0]
        self.assertTrue(state.startswith("host_"))

        cb_res = self.client.get(f"/auth/spotify/callback?code=host_code_123&state={state}")
        self.assertEqual(cb_res.status_code, 200)
        self.assertIn(b"Spotify connected", cb_res.data)
        self.spotify.complete_host_auth.assert_not_called()

        prog = {}
        for _ in range(50):
            prog = self.client.get("/api/setup/progress").get_json()
            if prog["status"] in {"done", "error"}:
                break
            time.sleep(0.02)

        self.assertEqual(prog["status"], "done")
        self.assertEqual(prog["tracks_loaded"], 1)
        self.assertEqual(
            self.spotify.fetch_playlist_songs.call_args.kwargs.get("token_info", {}).get("access_token"),
            "tok_host_a",
        )

    def test_host_spotify_sessions_are_isolated_between_users(self) -> None:
        import time
        from urllib.parse import parse_qs, urlparse

        self.spotify.uses_web_oauth.return_value = True
        self.spotify.has_cached_token.return_value = True  # Even if a stale .cache existed, web mode ignores it!
        self.spotify.extract_track_id.return_value = "track123"

        def fake_create_host_oauth(redirect_uri=None, state=None):
            oauth = MagicMock()
            oauth.get_authorize_url.return_value = f"https://accounts.spotify.com/authorize?state={state}"

            def fake_exchange(code, as_dict=True, check_cache=False):
                return {
                    "access_token": f"tok_{code}",
                    "refresh_token": f"ref_{code}",
                    "expires_at": int(time.time()) + 3600,
                }

            oauth.get_access_token.side_effect = fake_exchange
            return oauth

        self.spotify.create_host_oauth.side_effect = fake_create_host_oauth
        self.spotify.fetch_host_status.side_effect = lambda token_info=None: {
            "connected": True,
            "id": token_info["access_token"],
            "display_name": "Nestor" if token_info["access_token"] == "tok_nestor" else "Friend",
            "playlists": [],
            "devices": [],
            "active_device": None,
        }

        client_a = self.app.test_client()
        client_b = self.app.test_client()

        # Both visit /host -> each gets their own isolated room
        self.assertEqual(client_a.get("/host").status_code, 200)
        self.assertEqual(client_b.get("/host").status_code, 200)
        room_a = client_a.get("/api/lobby/state").get_json()["room_code"]
        room_b = client_b.get("/api/lobby/state").get_json()["room_code"]
        self.assertNotEqual(room_a, room_b)

        # Host A connects Spotify
        login_a = client_a.get("/auth/host/login")
        self.assertEqual(login_a.status_code, 302)
        state_a = parse_qs(urlparse(login_a.headers["Location"]).query)["state"][0]
        cb_a = client_a.get(f"/auth/spotify/callback?code=nestor&state={state_a}")
        self.assertEqual(cb_a.status_code, 302)

        # Host A is connected as Nestor; Host B is STILL disconnected!
        status_a = client_a.get("/api/host/spotify").get_json()
        status_b = client_b.get("/api/host/spotify").get_json()
        self.assertTrue(status_a["connected"])
        self.assertEqual(status_a["display_name"], "Nestor")
        self.assertFalse(status_b["connected"])

        # Host B cannot register using Host A's Spotify, like as host, or pause Host A's playback
        reg_b = client_b.post(
            f"/api/room/{room_b}/register",
            json={"name": "Friend", "source_type": "liked_songs", "use_host_spotify": True},
        )
        self.assertEqual(reg_b.status_code, 401)

        like_b = client_b.post(
            "/api/track/like",
            json={"uri": "spotify:track:track123", "liked": True, "as_host": True},
        )
        self.assertEqual(like_b.status_code, 401)

        pause_b = client_b.post("/api/pause")
        self.assertEqual(pause_b.status_code, 401)
        self.spotify.pause_playback.assert_not_called()

        # Host B connects their own Spotify -> isolated token and logout doesn't affect Host A
        login_b = client_b.get("/auth/host/login")
        state_b = parse_qs(urlparse(login_b.headers["Location"]).query)["state"][0]
        self.assertEqual(client_b.get(f"/auth/spotify/callback?code=friend&state={state_b}").status_code, 302)

        self.assertEqual(client_b.get("/api/host/spotify").get_json()["display_name"], "Friend")
        self.assertEqual(client_b.post("/api/pause").status_code, 200)
        self.assertEqual(
            self.spotify.pause_playback.call_args.kwargs["token_info"]["access_token"],
            "tok_friend",
        )

        # Host B logs out -> Host A remains connected!
        self.assertEqual(client_b.post("/api/host/spotify/logout").status_code, 200)
        self.assertFalse(client_b.get("/api/host/spotify").get_json()["connected"])
        self.assertTrue(client_a.get("/api/host/spotify").get_json()["connected"])

    def test_register_rejects_angle_brackets_in_name(self) -> None:
        self.client.get("/host")
        code = self.client.get("/api/lobby/state").get_json()["room_code"]
        res = self.client.post(
            f"/api/room/{code}/register",
            json={
                "name": "<script>alert(1)</script>",
                "source_type": "playlist_url",
                "source_value": "https://open.spotify.com/playlist/abc",
            },
        )
        self.assertEqual(res.status_code, 400)
        self.assertIn("error", res.get_json())

    def test_host_spotify_status_logout_and_self_register(self) -> None:
        import time

        self.client.get("/host")
        code = self.client.get("/api/lobby/state").get_json()["room_code"]

        # Disconnected host status
        self.spotify.has_cached_token.return_value = False
        disc = self.client.get("/api/host/spotify").get_json()
        self.assertFalse(disc["connected"])
        self.assertEqual(disc["devices"], [])

        # Host self-register with use_host_spotify fails with 401 when disconnected
        unauth = self.client.post(
            f"/api/room/{code}/register",
            json={
                "name": "Host",
                "source_type": "liked_songs",
                "use_host_spotify": True,
            },
        )
        self.assertEqual(unauth.status_code, 401)

        # Connected host status returns playlists and active device
        self.spotify.has_cached_token.return_value = True
        self.spotify.fetch_host_status.return_value = {
            "connected": True,
            "id": "host123",
            "display_name": "Nestor",
            "playlists": [
                {"id": "hpl1", "name": "Party Mix", "tracks_total": 30, "owner": "Nestor", "is_spotify_generated": False}
            ],
            "devices": [{"id": "dev1", "name": "MacBook", "type": "Computer", "is_active": True}],
            "active_device": {"id": "dev1", "name": "MacBook", "type": "Computer", "is_active": True},
        }
        conn = self.client.get("/api/host/spotify").get_json()
        self.assertTrue(conn["connected"])
        self.assertEqual(conn["display_name"], "Nestor")
        self.assertEqual(conn["active_device"]["name"], "MacBook")

        # Host registers using host Spotify
        reg = self.client.post(
            f"/api/room/{code}/register",
            json={
                "name": "Nestor",
                "source_type": "spotify_playlist",
                "source_value": "hpl1",
                "source_label": "Party Mix",
                "use_host_spotify": True,
                "spotify_user": "Nestor",
            },
        )
        self.assertEqual(reg.status_code, 200)
        self.assertTrue(reg.get_json()["waiting"])

        lobby_players = self.client.get("/api/lobby/state").get_json()["lobby_players"]
        self.assertEqual(len(lobby_players), 1)
        self.assertTrue(lobby_players[0]["spotify_connected"])

        # Starting the game fetches host tracks with token_info=None (uses sp.client)
        self.spotify.fetch_user_source_songs.return_value = [
            Song(player="Nestor", title="Host Track", artist="Artist H", uri="spotify:track:h1", duration_ms=140_000)
        ]
        start_res = self.client.post("/api/setup/start", json={"players": []})
        self.assertEqual(start_res.status_code, 202)
        for _ in range(50):
            prog = self.client.get("/api/setup/progress").get_json()
            if prog["status"] in {"done", "error"}:
                break
            time.sleep(0.02)
        self.assertEqual(prog["status"], "done")
        self.spotify.fetch_user_source_songs.assert_called_once()
        self.assertIsNone(self.spotify.fetch_user_source_songs.call_args.kwargs.get("token_info"))

        # Logout clears host token cache
        logout_res = self.client.post("/api/host/spotify/logout")
        self.assertEqual(logout_res.status_code, 200)
        self.assertFalse(logout_res.get_json()["connected"])
        self.spotify.clear_cached_token.assert_called()

    def test_server_side_supervisor_auto_reveal_and_auto_advance(self):
        fake_now = [100.0]
        gm = GameManager(rng=random.Random(1), clock=lambda: fake_now[0], scoring_window_seconds=30.0)
        app = create_app(
            config=Config(players_file=self.store.path),
            spotify=self.spotify,
            game=gm,
            player_store=self.store,
            start_playback_supervisor=False,
        )
        sup = app.playback_supervisor
        sup._clock = lambda: fake_now[0]

        songs = [
            Song(player="Alice", title="Song 1", artist="Art 1", uri="spotify:track:s1", duration_ms=180_000),
            Song(player="Bob", title="Song 2", artist="Art 2", uri="spotify:track:s2", duration_ms=180_000),
            Song(player="Alice", title="Song 3", artist="Art 3", uri="spotify:track:s3", duration_ms=180_000),
        ]
        gm.start_new_game({"Alice": "u1", "Bob": "u2"}, songs, guess_owner=True, guess_song=True)
        first_uri = gm.get_current_song().uri
        second_uri = gm.get_next_song_uri()

        # 1. Before deadline: not revealed
        self.spotify.current_playback.return_value = {
            "is_playing": True,
            "progress_ms": 10_000,
            "item": {"uri": first_uri, "duration_ms": 180_000},
        }
        self.assertEqual(sup.tick(), "ok")
        self.assertFalse(gm.get_host_round_state()["revealed"])

        # 2. Past 30s deadline: server auto-reveals without any host browser
        fake_now[0] = 131.0
        self.assertEqual(sup.tick(), "ok")
        self.assertTrue(gm.get_host_round_state()["revealed"])

        # 3. Spotify naturally moves to second_uri: server advances & queues third track
        self.spotify.current_playback.return_value = {
            "is_playing": True,
            "progress_ms": 1_000,
            "item": {"uri": second_uri, "duration_ms": 180_000},
        }
        fake_now[0] = 135.0
        self.assertEqual(sup.tick(), "advanced_next_uri")
        self.assertEqual(gm.current_index, 1)
        self.assertFalse(gm.get_host_round_state()["revealed"])

        # 4. Track 2 reaches near-end then stops at 0ms: server advances and starts track 3
        fake_now[0] = 140.0  # past 3.5s grace
        self.spotify.current_playback.return_value = {
            "is_playing": True,
            "progress_ms": 176_000,
            "item": {"uri": second_uri, "duration_ms": 180_000},
        }
        self.assertEqual(sup.tick(), "ok")

        self.spotify.current_playback.return_value = {
            "is_playing": False,
            "progress_ms": 0,
            "item": {"uri": second_uri, "duration_ms": 180_000},
        }
        fake_now[0] = 142.0
        self.assertEqual(sup.tick(), "advanced_track_ended")
        self.assertEqual(gm.current_index, 2)
        self.spotify.start_playback.assert_called()

    def test_replay_and_like_track_endpoints(self) -> None:
        from spotishuffle.spotify_client import SpotifyService

        self.spotify.extract_track_id.side_effect = SpotifyService.extract_track_id
        songs = [
            Song(player="Alice", title=f"Track {i}", artist=f"Artist {i}", uri=f"spotify:track:abc{i}")
            for i in range(4)
        ]
        self.game.start_new_game({"Alice": "u1"}, songs, songs_per_player=2)

        # Replay without errors picks new tracks and starts playback
        replay_res = self.client.post("/api/replay")
        self.assertEqual(replay_res.status_code, 200)
        replay_data = replay_res.get_json()
        self.assertEqual(replay_data["total"], 2)
        self.assertEqual(replay_data["new_tracks_count"], 2)

        # Invalid URI rejected with 400
        bad = self.client.post("/api/track/like", json={"uri": "not-a-uri", "as_host": True})
        self.assertEqual(bad.status_code, 400)

        # Player without Spotify session gets 401 needs_spotify
        unauth = self.client.post(
            "/api/track/like",
            json={"uri": "spotify:track:abc0", "liked": True, "as_host": False},
        )
        self.assertEqual(unauth.status_code, 401)
        self.assertTrue(unauth.get_json()["needs_spotify"])

        # Host with cached token can like & unlike
        self.spotify.has_cached_token.return_value = True
        like_res = self.client.post(
            "/api/track/like",
            json={"uri": "spotify:track:abc0", "liked": True, "as_host": True},
        )
        self.assertEqual(like_res.status_code, 200)
        self.assertTrue(like_res.get_json()["liked"])
        self.spotify.save_track.assert_called_once_with("spotify:track:abc0", token_info=None)

        unlike_res = self.client.post(
            "/api/track/like",
            json={"uri": "spotify:track:abc0", "liked": False, "as_host": True},
        )
        self.assertEqual(unlike_res.status_code, 200)
        self.assertFalse(unlike_res.get_json()["liked"])
        self.spotify.remove_saved_track.assert_called_once_with("spotify:track:abc0", token_info=None)

    def test_multi_room_registry_etag_304_and_sse_stream(self) -> None:
        songs_a = [Song(player="Alice", title="Song A", artist="Art A", uri="spotify:track:a1")]
        self.game.start_new_game({"Alice": "u1"}, songs_a)
        room_a = self.game.room_code

        # Create an independent second room via RoomRegistry
        gm_b = self.app.room_registry.create_room()
        songs_b = [Song(player="Bob", title="Song B", artist="Art B", uri="spotify:track:b1")]
        gm_b.start_new_game({"Bob": "u2"}, songs_b)
        room_b = gm_b.room_code
        self.assertNotEqual(room_a, room_b)

        # Both rooms are isolated and independently queryable
        info_a = self.client.get(f"/api/room/{room_a}").get_json()
        info_b = self.client.get(f"/api/room/{room_b}").get_json()
        self.assertEqual(info_a["players"], ["Alice"])
        self.assertEqual(info_b["players"], ["Bob"])

        tok_b = self.client.post(f"/api/room/{room_b}/join", json={"player": "Bob"}).get_json()["token"]

        # ETag / 304 Not Modified on /api/room/<code>/state
        first_res = self.client.get(
            f"/api/room/{room_b}/state", headers={"X-Player-Token": tok_b}
        )
        self.assertEqual(first_res.status_code, 200)
        etag = first_res.headers.get("ETag")
        self.assertTrue(etag)
        cached_res = self.client.get(
            f"/api/room/{room_b}/state",
            headers={"X-Player-Token": tok_b, "If-None-Match": etag},
        )
        self.assertEqual(cached_res.status_code, 304)

        # SSE stream returns text/event-stream with X-Accel-Buffering: no and initial state event
        stream_res = self.client.get(
            f"/api/room/{room_b}/stream?token={tok_b}",
            buffered=False,
        )
        self.assertEqual(stream_res.status_code, 200)
        self.assertIn("text/event-stream", stream_res.content_type)
        self.assertEqual(stream_res.headers.get("X-Accel-Buffering"), "no")
        first_chunk = next(stream_res.response).decode("utf-8")
        stream_res.close()
        self.assertIn("event: state", first_chunk)
        self.assertIn(f'"room_code":"{room_b}"', first_chunk)

    def test_multi_room_host_routes_are_isolated(self) -> None:
        import time

        # Room 1 on client A (default game)
        songs_a = [
            Song(player="Alice", title="Alpha 1", artist="Art A", uri="spotify:track:alpha1"),
            Song(player="Alice", title="Alpha 2", artist="Art A", uri="spotify:track:alpha2"),
        ]
        self.game.start_new_game({"Alice": "u1"}, songs_a)
        room_a = self.game.room_code

        # Room 2 on client B via GET /host?new=1
        client_b = self.app.test_client()
        self.assertEqual(client_b.get("/host?new=1").status_code, 200)
        lobby_b = client_b.get("/api/lobby/state").get_json()
        room_b = lobby_b["room_code"]
        self.assertNotEqual(room_a, room_b)

        reg_b = client_b.post(
            f"/api/room/{room_b}/register",
            json={
                "name": "Bob",
                "source_type": "playlist_url",
                "source_value": "https://open.spotify.com/playlist/bob",
            },
        )
        self.assertEqual(reg_b.status_code, 200)

        self.spotify.fetch_playlist_songs.return_value = [
            Song(player="Bob", title="Beta 1", artist="Art B", uri="spotify:track:beta1"),
            Song(player="Bob", title="Beta 2", artist="Art B", uri="spotify:track:beta2"),
        ]
        start_b = client_b.post("/api/setup/start", json={"players": []})
        self.assertEqual(start_b.status_code, 202)
        for _ in range(50):
            prog = client_b.get("/api/setup/progress").get_json()
            if prog["status"] in {"done", "error"}:
                break
            time.sleep(0.02)
        self.assertEqual(prog["status"], "done")

        # Client A progress remains idle while client B finished
        prog_a = self.client.get("/api/setup/progress").get_json()
        self.assertEqual(prog_a["status"], "idle")

        # /api/current, /api/status, /api/score, /api/next stay isolated per room
        cur_a = self.client.get("/api/current").get_json()
        cur_b = client_b.get("/api/current").get_json()
        self.assertEqual(cur_a["room_code"], room_a)
        self.assertEqual(cur_b["room_code"], room_b)
        self.assertEqual(cur_a["player"], "Alice")
        self.assertEqual(cur_b["player"], "Bob")

        scores_b = client_b.post("/api/score", json={"player": "Bob", "delta": 500}).get_json()
        self.assertEqual(scores_b, {"Bob": 500})
        self.assertEqual(self.game.scores, {"Alice": 0})

        status_b = client_b.get("/api/status").get_json()
        self.assertEqual(status_b["room_code"], room_b)
        self.assertEqual(status_b["scores"], {"Bob": 500})

        next_b = client_b.post("/api/next", json={"expected_index": 0}).get_json()
        self.assertEqual(next_b["room_code"], room_b)
        self.assertEqual(next_b["internal_index"], 1)
        self.assertEqual(self.game.current_index, 0)

    def test_host_routes_reject_idor_and_unauthenticated_access_in_web_mode(self) -> None:
        import time
        from urllib.parse import parse_qs, urlparse

        self.spotify.uses_web_oauth.return_value = True
        fake_oauth = MagicMock()
        fake_oauth.get_authorize_url.side_effect = lambda: (
            f"https://accounts.spotify.com/authorize?state={self.spotify.create_host_oauth.call_args.kwargs['state']}"
        )
        fake_oauth.get_access_token.return_value = {
            "access_token": "tok_owner",
            "refresh_token": "ref_owner",
            "expires_at": int(time.time()) + 3600,
        }
        self.spotify.create_host_oauth.return_value = fake_oauth

        host_a = self.app.test_client()
        host_a.get("/host")
        room_a = host_a.get("/api/lobby/state").get_json()["room_code"]
        gm_a = self.app.room_registry.get_by_code(room_a)
        gm_a.start_new_game(
            {"Alice": "u1"},
            [Song(player="Alice", title="Secret", artist="Art", uri="spotify:track:sec")],
            guess_owner=True,
            guess_song=True,
            preserve_lobby=True,
        )
        login_a = host_a.get("/auth/host/login")
        st_a = parse_qs(urlparse(login_a.headers["Location"]).query)["state"][0]
        self.assertEqual(host_a.get(f"/auth/spotify/callback?code=c1&state={st_a}").status_code, 302)

        attacker = self.app.test_client()
        for method, path, kwargs in (
            ("POST", f"/api/play?room={room_a}", {}),
            ("POST", f"/api/pause?room={room_a}", {}),
            ("POST", f"/api/reveal?room={room_a}", {}),
            ("POST", f"/api/score?room={room_a}", {"json": {"player": "Alice", "delta": 999}}),
            ("GET", f"/api/current?room={room_a}", {}),
            ("POST", f"/api/next?room={room_a}", {}),
            ("POST", f"/api/replay?room={room_a}", {}),
            ("DELETE", f"/api/lobby/player/Alice?room={room_a}", {}),
            ("GET", f"/api/lyrics?room={room_a}", {}),
            ("GET", "/api/current", {"headers": {"X-Room-Code": room_a}}),
        ):
            res = attacker.open(path, method=method, **kwargs)
            self.assertEqual(res.status_code, 403, f"Expected 403 for {method} {path}, got {res.status_code}")

        self.spotify.start_playback.assert_not_called()
        self.spotify.pause_playback.assert_not_called()

    def test_oauth_login_csrf_and_open_redirect_blocked(self) -> None:
        import time
        from urllib.parse import parse_qs, urlparse

        self.spotify.uses_web_oauth.return_value = True
        fake_host_oauth = MagicMock()
        fake_host_oauth.get_authorize_url.side_effect = lambda: (
            f"https://accounts.spotify.com/authorize?state={self.spotify.create_host_oauth.call_args.kwargs['state']}"
        )
        fake_host_oauth.get_access_token.return_value = {
            "access_token": "tok_victim",
            "expires_at": int(time.time()) + 3600,
        }
        self.spotify.create_host_oauth.return_value = fake_host_oauth

        # Host Login CSRF: attacker generates state, victim clicks callback link -> 400
        attacker = self.app.test_client()
        victim = self.app.test_client()
        attacker.get("/host")
        login_res = attacker.get("/auth/host/login")
        host_state = parse_qs(urlparse(login_res.headers["Location"]).query)["state"][0]
        victim_cb = victim.get(f"/auth/spotify/callback?code=victim_code&state={host_state}")
        self.assertEqual(victim_cb.status_code, 400)
        fake_host_oauth.get_access_token.assert_not_called()

        # Player Login CSRF: missing oauth_state in session must be rejected
        player = self.app.test_client()
        player_cb = player.get("/auth/spotify/callback?code=abc&state=forged")
        self.assertEqual(player_cb.status_code, 302)
        self.assertIn("auth_error=invalid_state", player_cb.headers["Location"])

        # Open redirect via backslash next parameter is sanitized to "/"
        fake_player_oauth = MagicMock()
        fake_player_oauth.get_authorize_url.return_value = "https://accounts.spotify.com/authorize?p=1"
        self.spotify.create_player_oauth.return_value = fake_player_oauth
        player.get("/auth/spotify/login?next=/\\evil.example")
        with player.session_transaction() as sess:
            self.assertEqual(sess["oauth_next"], "/")

    def test_csrf_cross_site_origin_and_fetch_site_blocked(self) -> None:
        self.client.get("/host")
        bad_origin = self.client.post("/api/reveal", headers={"Origin": "https://evil.example"})
        self.assertEqual(bad_origin.status_code, 403)
        null_origin = self.client.post("/api/reveal", headers={"Origin": "null"})
        self.assertEqual(null_origin.status_code, 403)
        bad_fetch = self.client.post("/api/reveal", headers={"Sec-Fetch-Site": "cross-site"})
        self.assertEqual(bad_fetch.status_code, 403)
        bad_referer = self.client.post("/api/reveal", headers={"Referer": "https://evil.example/page"})
        self.assertEqual(bad_referer.status_code, 403)

    def test_security_headers_and_no_inline_script_on_landing(self) -> None:
        res = self.client.get("/")
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.headers.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(res.headers.get("X-Frame-Options"), "DENY")
        self.assertEqual(res.headers.get("Referrer-Policy"), "no-referrer")
        csp = res.headers.get("Content-Security-Policy") or ""
        self.assertIn("script-src 'self'", csp)
        self.assertNotIn(b"<script>", res.data)
        self.assertIn(b"landing.js", res.data)

        self.spotify.has_cached_token.return_value = False
        api_res = self.client.get("/api/host/spotify")
        self.assertEqual(api_res.headers.get("Cache-Control"), "no-store")

    def test_dos_limits_payload_size_rate_limit_sse_and_room_collision(self) -> None:
        # 1. Payload > 256 KB rejected with 413
        big_res = self.client.post(
            "/api/score",
            data=b"{" + b"a" * (300 * 1024) + b"}",
            content_type="application/json",
        )
        self.assertEqual(big_res.status_code, 413)

        # 2. RoomRegistry.create_room regenerates colliding codes instead of overwriting
        existing_gm = self.app.room_registry.create_room()
        existing_code = existing_gm.room_code
        codes = iter([existing_code, existing_code, "ZZ99"])
        from unittest.mock import patch

        with patch.object(GameManager, "_generate_room_code", side_effect=lambda: next(codes)):
            new_gm = self.app.room_registry.create_room()
        self.assertEqual(new_gm.room_code, "ZZ99")
        self.assertIs(self.app.room_registry.get_by_code(existing_code), existing_gm)

        # 3. SSE works via HttpOnly session cookie (no ?token=) and enforces per-token cap (3)
        self.game.start_new_game(
            {"Alice": "u1"},
            [Song(player="Alice", title="T1", artist="A1", uri="spotify:track:1")],
        )
        room = self.game.room_code
        join_res = self.client.post(f"/api/room/{room}/join", json={"player": "Alice"})
        self.assertEqual(join_res.status_code, 200)

        streams = []
        try:
            for _ in range(3):
                s = self.client.get(f"/api/room/{room}/stream", buffered=False)
                self.assertEqual(s.status_code, 200)
                first_chunk = next(s.response).decode("utf-8")
                self.assertIn("event: state", first_chunk)
                streams.append(s)
            fourth = self.client.get(f"/api/room/{room}/stream", buffered=False)
            self.assertEqual(fourth.status_code, 429)
        finally:
            for s in reversed(streams):
                s.close()

        # After closing streams, a new stream is allowed again
        reopened = self.client.get(f"/api/room/{room}/stream", buffered=False)
        self.assertEqual(reopened.status_code, 200)
        reopened.close()

        # 4. Rate limit on /api/room/<code> triggers 429 after 30 lookups/min
        statuses = [self.client.get(f"/api/room/{room}").status_code for _ in range(31)]
        self.assertEqual(statuses[-1], 429)

    def test_room_lyrics_isolated_and_authenticated(self) -> None:
        from unittest.mock import patch

        gm_b = self.app.room_registry.create_room()
        gm_b.start_new_game(
            {"Bob": "u2"},
            [Song(player="Bob", title="Beta Song", artist="Beta Art", uri="spotify:track:b9")],
        )
        room_b = gm_b.room_code

        # Unauthenticated request rejected with 401
        self.assertEqual(self.client.get(f"/api/room/{room_b}/lyrics").status_code, 401)

        tok_b = self.client.post(f"/api/room/{room_b}/join", json={"player": "Bob"}).get_json()["token"]
        # Blocked before reveal
        self.assertEqual(
            self.client.get(f"/api/room/{room_b}/lyrics", headers={"X-Player-Token": tok_b}).status_code,
            403,
        )
        gm_b.reveal_round()
        with patch("spotishuffle.web._fetch_lyrics", return_value="Beta lyrics text"):
            res = self.client.get(f"/api/room/{room_b}/lyrics", headers={"X-Player-Token": tok_b})
            self.assertEqual(res.status_code, 200)
            self.assertEqual(res.get_json()["lyrics"], "Beta lyrics text")

    def test_web_mode_disables_global_player_store_and_blocks_private_guest_playlist(self) -> None:
        import time
        from urllib.parse import parse_qs, urlparse

        self.spotify.uses_web_oauth.return_value = True
        fake_oauth = MagicMock()
        fake_oauth.get_authorize_url.side_effect = lambda: (
            f"https://accounts.spotify.com/authorize?state={self.spotify.create_host_oauth.call_args.kwargs['state']}"
        )
        fake_oauth.get_access_token.return_value = {
            "access_token": "tok_h",
            "expires_at": int(time.time()) + 3600,
        }
        self.spotify.create_host_oauth.return_value = fake_oauth
        self.spotify.fetch_playlist_songs.side_effect = PermissionError("private")

        self.client.get("/host")
        login = self.client.get("/auth/host/login")
        st = parse_qs(urlparse(login.headers["Location"]).query)["state"][0]
        self.client.get(f"/auth/spotify/callback?code=c&state={st}")

        start_res = self.client.post(
            "/api/setup/start",
            json={"players": [{"name": "Guest", "link": "https://open.spotify.com/playlist/priv"}]},
        )
        self.assertEqual(start_res.status_code, 202)
        prog = {}
        for _ in range(50):
            prog = self.client.get("/api/setup/progress").get_json()
            if prog["status"] in {"done", "error"}:
                break
            time.sleep(0.02)

        self.assertEqual(prog["status"], "error")
        self.assertTrue(any("private" in w.lower() for w in prog["warnings"]))
        self.assertTrue(self.spotify.fetch_playlist_songs.call_args.kwargs.get("require_public"))
        self.assertFalse(self.players_path.exists())


if __name__ == "__main__":
    unittest.main()
