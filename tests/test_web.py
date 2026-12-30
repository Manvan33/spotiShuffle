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
        res = self.client.get("/")
        self.assertEqual(res.status_code, 200)
        self.assertIn(b"SpotiShuffle Setup", res.data)
        self.assertIn(b"How to Play SpotiShuffle", res.data)

        res_empty = self.client.post("/setup", data={"player_name": [""], "playlist_link": [""]})
        self.assertEqual(res_empty.status_code, 302)
        self.assertTrue(res_empty.headers["Location"].endswith("/"))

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

        # Game page renders cleanly with special characters in player name
        game_page = self.client.get("/game")
        self.assertEqual(game_page.status_code, 200)
        self.assertIn(b"data-player=\"O&#39;Neil\"", game_page.data)
        self.assertIn(b"How to Play SpotiShuffle", game_page.data)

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

        # Majority skip (1/1 joined) advances to next song and pauses playback
        skip_res = self.client.post(
            f"/api/room/{code}/skip",
            headers={"X-Player-Token": token},
        )
        self.assertEqual(skip_res.status_code, 200)
        self.assertTrue(skip_res.get_json()["skipped"])
        self.assertEqual(self.game.current_index, 1)
        self.spotify.pause_playback.assert_called()


        # Lyrics are blocked before reveal and returned after reveal
        from unittest.mock import patch

        self.game.advance()
        self.assertEqual(self.client.get("/api/lyrics").status_code, 403)

        self.client.post("/api/reveal")
        with patch("spotishuffle.web._fetch_lyrics", return_value="Imagine all the people"):
            lyr = self.client.get("/api/lyrics")
            self.assertEqual(lyr.status_code, 200)
            self.assertEqual(lyr.get_json()["lyrics"], "Imagine all the people")


if __name__ == "__main__":
    unittest.main()
