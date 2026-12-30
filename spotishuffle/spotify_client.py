"""Spotify API client wrapper with pagination and safe track parsing."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import spotipy
from spotipy.oauth2 import SpotifyOAuth

from spotishuffle.config import BASE_DIR, Config


@dataclass(frozen=True)
class Song:
    """Normalized representation of a playable Spotify track."""

    player: str
    title: str
    artist: str
    uri: str
    image: str | None = None
    duration_ms: int = 0
    owners: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.owners:
            object.__setattr__(self, "owners", (self.player,))

    def to_dict(self) -> dict[str, Any]:
        return {
            "player": self.player,
            "owners": list(self.owners),
            "title": self.title,
            "artist": self.artist,
            "uri": self.uri,
            "image": self.image,
            "duration_ms": self.duration_ms,
        }


class SpotifyService:
    """Lazy wrapper around Spotipy for playlist loading and playback control."""

    def __init__(self, config: Config | None = None, client: spotipy.Spotify | None = None) -> None:
        self._config = config or Config()
        self._client = client

    @property
    def client(self) -> spotipy.Spotify:
        if self._client is None:
            self._client = spotipy.Spotify(
                auth_manager=SpotifyOAuth(
                    scope=self._config.spotify_scope,
                    redirect_uri=self._config.spotify_redirect_uri,
                    open_browser=True,
                )
            )
        return self._client

    def has_cached_token(self) -> bool:
        """Return True if an injected client or local OAuth cache already exists."""
        return self._client is not None or (BASE_DIR / ".cache").exists()

    def get_authorize_url(self) -> str | None:
        """Return the Spotify OAuth authorization URL if available."""
        auth_manager = getattr(self.client, "auth_manager", None)
        if auth_manager is not None and hasattr(auth_manager, "get_authorize_url"):
            return auth_manager.get_authorize_url()
        return None

    def ensure_authenticated(self) -> None:
        """Trigger Spotify OAuth flow ahead of playlist fetching if needed."""
        auth_manager = getattr(self.client, "auth_manager", None)
        if auth_manager is not None and hasattr(auth_manager, "get_access_token"):
            auth_manager.get_access_token(as_dict=False)

    def fetch_playlist_songs(
        self,
        player: str,
        playlist_link: str,
        on_progress: Callable[[int], None] | None = None,
    ) -> list[Song]:
        """Fetch all playable tracks from a Spotify playlist (handles pagination)."""
        songs: list[Song] = []
        results = self.client.playlist_items(playlist_link, additional_types=["track"])

        while results:
            for item in results.get("items", []):
                song = self._parse_track_item(player, item)
                if song is not None:
                    songs.append(song)
            if on_progress is not None:
                on_progress(len(songs))
            results = self.client.next(results) if results.get("next") else None

        return songs

    @staticmethod
    def _parse_track_item(player: str, item: dict[str, Any] | None) -> Song | None:
        if not item:
            return None
        track = item.get("track")
        if not track:
            return None

        uri = track.get("uri")
        # Skip local files or non-track items (episodes, unavailable tracks)
        if not uri or track.get("is_local") or not uri.startswith("spotify:track:"):
            return None

        artists = track.get("artists") or []
        artist_names = ", ".join(a.get("name", "") for a in artists if a.get("name")) or "Unknown Artist"

        album = track.get("album") or {}
        images = album.get("images") or []
        image_url = images[0].get("url") if images else None

        return Song(
            player=player,
            title=track.get("name") or "Unknown Title",
            artist=artist_names,
            uri=uri,
            image=image_url,
            duration_ms=int(track.get("duration_ms") or 0),
        )

    def current_playback(self) -> dict[str, Any] | None:
        return self.client.current_playback()

    def start_playback(self, uris: list[str] | None = None) -> None:
        if uris is None:
            self.client.start_playback()
        else:
            self.client.start_playback(uris=uris)

    def pause_playback(self) -> None:
        self.client.pause_playback()

    def add_to_queue(self, uri: str) -> None:
        self.client.add_to_queue(uri)
