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


if __name__ == "__main__":
    unittest.main()
