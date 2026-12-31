"""Unit tests for SpotifyService playlist pagination and track filtering."""

from __future__ import annotations

import unittest
from unittest.mock import MagicMock

from spotishuffle.spotify_client import SpotifyService


class TestSpotifyService(unittest.TestCase):
    def test_fetch_playlist_songs_paginates_and_filters_unplayable_tracks(self) -> None:
        mock_client = MagicMock()
        page_1 = {
            "items": [
                {
                    "track": {
                        "name": "Valid Song",
                        "uri": "spotify:track:111",
                        "is_local": False,
                        "artists": [{"name": "Artist A"}, {"name": "Artist B"}],
                        "album": {"images": [{"url": "https://img/1.jpg"}]},
                        "duration_ms": 200_000,
                    }
                },
                {
                    "track": {
                        "name": "Local File",
                        "uri": "spotify:local:abc",
                        "is_local": True,
                        "artists": [{"name": "Local"}],
                        "album": {"images": []},
                        "duration_ms": 100_000,
                    }
                },
                {"track": None},
            ],
            "next": "https://api.spotify.com/page2",
        }
        page_2 = {
            "items": [
                {
                    "track": {
                        "name": "Second Page Song",
                        "uri": "spotify:track:222",
                        "is_local": False,
                        "artists": [],
                        "album": {"images": []},
                        "duration_ms": 150_000,
                    }
                }
            ],
            "next": None,
        }
        mock_client.playlist_items.return_value = page_1
        mock_client.next.return_value = page_2

        service = SpotifyService(client=mock_client)
        songs = service.fetch_playlist_songs("Alice", "https://open.spotify.com/playlist/test")

        self.assertEqual(len(songs), 2)
        self.assertEqual(songs[0].title, "Valid Song")
        self.assertEqual(songs[0].artist, "Artist A, Artist B")
        self.assertEqual(songs[0].image, "https://img/1.jpg")
        self.assertEqual(songs[1].title, "Second Page Song")
        self.assertEqual(songs[1].artist, "Unknown Artist")
        self.assertIsNone(songs[1].image)
        mock_client.next.assert_called_once_with(page_1)

    def test_fetch_user_source_songs_liked_and_top_tracks(self) -> None:
        mock_user_client = MagicMock()
        mock_user_client.current_user_saved_tracks.return_value = {
            "items": [
                {
                    "track": {
                        "name": "Liked One",
                        "uri": "spotify:track:liked1",
                        "is_local": False,
                        "artists": [{"name": "Fav Artist"}],
                        "album": {"images": [{"url": "https://img/l1.jpg"}]},
                        "duration_ms": 180_000,
                    }
                }
            ],
            "next": None,
        }
        mock_user_client.current_user_top_tracks.return_value = {
            "items": [
                {
                    "name": "Top One",
                    "uri": "spotify:track:top1",
                    "is_local": False,
                    "artists": [{"name": "Top Artist"}],
                    "album": {"images": []},
                    "duration_ms": 210_000,
                }
            ]
        }

        service = SpotifyService(client=MagicMock())
        service.client_from_token = MagicMock(return_value=mock_user_client)

        liked = service.fetch_user_source_songs(
            "Ivan", "liked_songs", token_info={"access_token": "tok"}
        )
        self.assertEqual(len(liked), 1)
        self.assertEqual(liked[0].title, "Liked One")

        top = service.fetch_user_source_songs(
            "Ivan", "top_medium", token_info={"access_token": "tok"}
        )
        self.assertEqual(len(top), 1)
        self.assertEqual(top[0].title, "Top One")
        mock_user_client.current_user_top_tracks.assert_called_once_with(
            limit=50, offset=0, time_range="medium_term"
        )

    def test_uses_web_oauth_and_custom_cache_path(self) -> None:
        import tempfile
        from pathlib import Path

        from spotishuffle.config import Config

        with tempfile.TemporaryDirectory() as tmpdir:
            cache_file = Path(tmpdir) / "nested" / ".cache"

            web_cfg = Config(
                spotify_redirect_uri="https://songsroulette.home.manvan.fr/auth/spotify/callback",
                cache_path=cache_file,
            )
            web_service = SpotifyService(config=web_cfg)
            self.assertTrue(web_service.uses_web_oauth())
            self.assertFalse(web_service.has_cached_token())

            cache_file.parent.mkdir(parents=True, exist_ok=True)
            cache_file.write_text('{"access_token": "abc"}', encoding="utf-8")
            self.assertTrue(web_service.has_cached_token())

            web_service.clear_cached_token()
            self.assertFalse(web_service.has_cached_token())

            local_cfg = Config(
                spotify_redirect_uri="http://127.0.0.1:8888/callback",
                cache_path=cache_file,
            )
            local_service = SpotifyService(config=local_cfg)
            self.assertFalse(local_service.uses_web_oauth())


if __name__ == "__main__":
    unittest.main()
