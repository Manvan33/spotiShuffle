"""Spotify API client wrapper with pagination and safe track parsing."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

import spotipy
from spotipy.cache_handler import CacheFileHandler, MemoryCacheHandler
from spotipy.oauth2 import SpotifyOAuth

from spotishuffle.config import Config

PLAYER_SOURCE_TYPES = (
    "playlist_url",
    "spotify_playlist",
    "liked_songs",
    "top_short",
    "top_medium",
    "top_long",
)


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


class SpotifyService:
    """Lazy wrapper around Spotipy for playlist loading and playback control."""

    def __init__(self, config: Config | None = None, client: spotipy.Spotify | None = None) -> None:
        self._config = config or Config()
        self._client = client
        self._injected_client = client is not None

    def uses_web_oauth(self) -> bool:
        """Return True when host OAuth should run via the Flask web callback instead of loopback."""
        parsed = urlparse(self._config.spotify_redirect_uri)
        return (
            parsed.scheme == "https"
            or parsed.hostname not in {"127.0.0.1", "localhost"}
            or parsed.path in {"/auth/spotify/callback", "/auth/host/callback"}
        )

    @property
    def client(self) -> spotipy.Spotify:
        if self._client is None:
            self._config.cache_path.parent.mkdir(parents=True, exist_ok=True)
            self._client = spotipy.Spotify(
                auth_manager=SpotifyOAuth(
                    scope=self._config.spotify_scope,
                    redirect_uri=self._config.spotify_redirect_uri,
                    open_browser=not self.uses_web_oauth(),
                    cache_handler=CacheFileHandler(cache_path=str(self._config.cache_path)),
                )
            )
        return self._client

    def has_cached_token(self) -> bool:
        """Return True if an injected client or valid scoped OAuth cache already exists."""
        if self._injected_client:
            return True
        if not self._config.cache_path.exists() or self._config.cache_path.stat().st_size == 0:
            return False
        token_info = CacheFileHandler(cache_path=str(self._config.cache_path)).get_cached_token()
        if not isinstance(token_info, dict) or not token_info.get("access_token"):
            return False
        if "scope" in token_info:
            required = set(self._config.spotify_scope.split())
            granted = set(str(token_info.get("scope") or "").split())
            return required.issubset(granted)
        return True

    def clear_cached_token(self) -> None:
        """Remove the cached host Spotify OAuth token file and reset non-injected client."""
        self._config.cache_path.unlink(missing_ok=True)
        if not self._injected_client:
            self._client = None

    def get_authorize_url(self, state: str | None = None) -> str | None:
        """Return the Spotify OAuth authorization URL if available."""
        auth_manager = getattr(self.client, "auth_manager", None)
        if auth_manager is not None and hasattr(auth_manager, "get_authorize_url"):
            if state is not None:
                return auth_manager.get_authorize_url(state=state)
            return auth_manager.get_authorize_url()
        return None

    def complete_host_auth(self, code: str) -> None:
        """Exchange a web OAuth authorization code and persist the host token in cache_path."""
        auth_manager = getattr(self.client, "auth_manager", None)
        if auth_manager is not None and hasattr(auth_manager, "get_access_token"):
            auth_manager.get_access_token(code=code, as_dict=False, check_cache=False)

    def ensure_authenticated(self) -> None:
        """Trigger Spotify OAuth flow ahead of playlist fetching if needed."""
        auth_manager = getattr(self.client, "auth_manager", None)
        if auth_manager is not None and hasattr(auth_manager, "get_access_token"):
            auth_manager.get_access_token(as_dict=False)

    def create_host_oauth(
        self, redirect_uri: str | None = None, state: str | None = None
    ) -> SpotifyOAuth:
        """Create an isolated, in-memory SpotifyOAuth instance for a web host session."""
        return SpotifyOAuth(
            scope=self._config.spotify_scope,
            redirect_uri=redirect_uri or self._config.spotify_redirect_uri,
            state=state,
            open_browser=False,
            cache_handler=MemoryCacheHandler(),
            show_dialog=True,
        )

    def create_player_oauth(self, redirect_uri: str, state: str | None = None) -> SpotifyOAuth:
        """Create an isolated, in-memory SpotifyOAuth instance for a player login."""
        return SpotifyOAuth(
            scope=self._config.player_spotify_scope,
            redirect_uri=redirect_uri,
            state=state,
            open_browser=False,
            cache_handler=MemoryCacheHandler(),
            show_dialog=True,
        )

    @staticmethod
    def client_from_token(token_info: dict[str, Any]) -> spotipy.Spotify:
        """Create a Spotipy client authenticated with a player's OAuth token."""
        return spotipy.Spotify(auth=str(token_info["access_token"]))

    @staticmethod
    def _extract_profile_and_playlists(user_client: spotipy.Spotify) -> dict[str, Any]:
        """Extract a user's Spotify display name and playlists from an authenticated client."""
        profile = user_client.current_user() or {}
        display_name = profile.get("display_name") or profile.get("id") or "Spotify User"

        playlists: list[dict[str, Any]] = []
        results = user_client.current_user_playlists(limit=50)
        while results and len(playlists) < 100:
            for item in results.get("items") or []:
                if not item or not item.get("id"):
                    continue
                owner_info = item.get("owner") or {}
                owner_id = str(owner_info.get("id") or "")
                tracks_info = item.get("tracks") or {}
                playlists.append(
                    {
                        "id": str(item["id"]),
                        "name": str(item.get("name") or "Untitled Playlist"),
                        "tracks_total": int(tracks_info.get("total") or 0),
                        "owner": str(owner_info.get("display_name") or owner_id or ""),
                        "is_spotify_generated": owner_id.lower() == "spotify"
                        or str(item["id"]).startswith("37i9dQ"),
                    }
                )
            results = user_client.next(results) if results.get("next") else None

        return {
            "id": str(profile.get("id") or ""),
            "display_name": str(display_name),
            "playlists": playlists,
        }

    def fetch_user_profile_and_playlists(self, token_info: dict[str, Any]) -> dict[str, Any]:
        """Fetch a connected player's Spotify display name and playlists."""
        user_client = self.client_from_token(token_info)
        return self._extract_profile_and_playlists(user_client)

    def _resolve_client(self, token_info: dict[str, Any] | None = None) -> spotipy.Spotify:
        """Return a token-scoped Spotipy client when token_info is provided, else the default client."""
        return self.client_from_token(token_info) if token_info else self.client

    def fetch_host_profile_and_playlists(
        self, *, token_info: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Fetch the host's Spotify display name and playlists."""
        return self._extract_profile_and_playlists(self._resolve_client(token_info))

    def fetch_host_status(
        self, *, token_info: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Fetch host Spotify connection status, playlists, and available playback devices."""
        if token_info is None and not self.has_cached_token():
            return {"connected": False, "devices": [], "active_device": None}

        host_client = self._resolve_client(token_info)
        profile_data = self._extract_profile_and_playlists(host_client)
        devices: list[dict[str, Any]] = []
        active_device: dict[str, Any] | None = None
        try:
            raw_devices = (host_client.devices() or {}).get("devices") or []
            for dev in raw_devices:
                if not isinstance(dev, dict):
                    continue
                normalized = {
                    "id": str(dev.get("id") or ""),
                    "name": str(dev.get("name") or "Spotify Device"),
                    "type": str(dev.get("type") or ""),
                    "is_active": bool(dev.get("is_active")),
                }
                devices.append(normalized)
                if normalized["is_active"] and active_device is None:
                    active_device = normalized
        except Exception:
            devices = []
            active_device = None

        return {
            "connected": True,
            **profile_data,
            "devices": devices,
            "active_device": active_device,
        }

    def fetch_user_source_songs(
        self,
        player: str,
        source_type: str,
        source_value: str = "",
        *,
        token_info: dict[str, Any] | None = None,
        on_progress: Callable[[int], None] | None = None,
        max_fetch: int = 300,
        require_public: bool = False,
    ) -> list[Song]:
        """Fetch playable tracks from a player's chosen source (playlist, liked songs, or top tracks)."""
        user_client = self.client_from_token(token_info) if token_info else self.client

        if source_type == "liked_songs":
            songs: list[Song] = []
            results = user_client.current_user_saved_tracks(limit=50)
            while results and len(songs) < max_fetch:
                for item in results.get("items", []):
                    song = self._parse_track_item(player, item)
                    if song is not None:
                        songs.append(song)
                        if len(songs) >= max_fetch:
                            break
                if on_progress is not None:
                    on_progress(len(songs))
                results = (
                    user_client.next(results)
                    if len(songs) < max_fetch and results.get("next")
                    else None
                )
            return songs

        if source_type in {"top_short", "top_medium", "top_long"}:
            time_range_map = {
                "top_short": "short_term",
                "top_medium": "medium_term",
                "top_long": "long_term",
            }
            time_range = time_range_map[source_type]
            songs = []
            for offset in (0, 50):
                results = user_client.current_user_top_tracks(
                    limit=50, offset=offset, time_range=time_range
                )
                items = (results or {}).get("items") or []
                for track in items:
                    song = self._parse_raw_track(player, track)
                    if song is not None:
                        songs.append(song)
                if on_progress is not None:
                    on_progress(len(songs))
                if len(items) < 50:
                    break
            return songs

        # Default: playlist_url or spotify_playlist
        if require_public:
            meta = user_client.playlist(source_value, fields="public") or {}
            if meta.get("public") is False:
                raise PermissionError(
                    "Only public playlists can be loaded without connecting Spotify."
                )
        songs = []
        results = user_client.playlist_items(source_value, additional_types=["track"])
        while results and len(songs) < max_fetch:
            for item in results.get("items", []):
                song = self._parse_track_item(player, item)
                if song is not None:
                    songs.append(song)
                    if len(songs) >= max_fetch:
                        break
            if on_progress is not None:
                on_progress(len(songs))
            results = (
                user_client.next(results)
                if len(songs) < max_fetch and results.get("next")
                else None
            )
        return songs

    def fetch_playlist_songs(
        self,
        player: str,
        playlist_link: str,
        on_progress: Callable[[int], None] | None = None,
        *,
        token_info: dict[str, Any] | None = None,
        require_public: bool = False,
        max_fetch: int = 300,
    ) -> list[Song]:
        """Fetch playable tracks from a Spotify playlist (handles pagination, capped by max_fetch)."""
        return self.fetch_user_source_songs(
            player,
            "playlist_url",
            playlist_link,
            token_info=token_info,
            on_progress=on_progress,
            max_fetch=max_fetch,
            require_public=require_public,
        )

    @staticmethod
    def _parse_track_item(player: str, item: dict[str, Any] | None) -> Song | None:
        if not item:
            return None
        return SpotifyService._parse_raw_track(player, item.get("track"))

    @staticmethod
    def _parse_raw_track(player: str, track: dict[str, Any] | None) -> Song | None:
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
        # Prefer medium ~300x300 cover art (4x lighter than 640x640 on mobile)
        image_url = None
        if len(images) >= 2 and images[1].get("url"):
            image_url = images[1].get("url")
        elif images:
            image_url = images[0].get("url")

        return Song(
            player=player,
            title=track.get("name") or "Unknown Title",
            artist=artist_names,
            uri=uri,
            image=image_url,
            duration_ms=int(track.get("duration_ms") or 0),
        )

    def current_playback(
        self, *, token_info: dict[str, Any] | None = None
    ) -> dict[str, Any] | None:
        return self._resolve_client(token_info).current_playback()

    @staticmethod
    def extract_track_id(track_uri: str) -> str | None:
        """Extract a Spotify track ID from a spotify:track:<id> URI or open.spotify.com URL."""
        raw = (track_uri or "").strip()
        if raw.startswith("spotify:track:"):
            track_id = raw.split(":", 2)[2].strip()
            return track_id or None
        parsed = urlparse(raw)
        if parsed.hostname and "spotify.com" in parsed.hostname:
            parts = [p for p in parsed.path.split("/") if p]
            if len(parts) >= 2 and parts[-2] == "track":
                return parts[-1]
        return None

    def _resolve_track_and_client(
        self, track_uri: str, token_info: dict[str, Any] | None = None
    ) -> tuple[str, spotipy.Spotify]:
        track_id = self.extract_track_id(track_uri)
        if not track_id:
            raise ValueError("Invalid Spotify track URI.")
        user_client = self.client_from_token(token_info) if token_info else self.client
        return track_id, user_client

    def save_track(
        self, track_uri: str, *, token_info: dict[str, Any] | None = None
    ) -> None:
        """Add a track to the authenticated user's Spotify Liked Songs."""
        track_id, user_client = self._resolve_track_and_client(track_uri, token_info)
        user_client.current_user_saved_tracks_add([track_id])

    def remove_saved_track(
        self, track_uri: str, *, token_info: dict[str, Any] | None = None
    ) -> None:
        """Remove a track from the authenticated user's Spotify Liked Songs."""
        track_id, user_client = self._resolve_track_and_client(track_uri, token_info)
        user_client.current_user_saved_tracks_delete([track_id])

    def get_preferred_device_id(
        self, *, token_info: dict[str, Any] | None = None
    ) -> str | None:
        """Return the active Spotify Connect device id, or the best available fallback."""
        try:
            raw_devices = (self._resolve_client(token_info).devices() or {}).get("devices") or []
        except Exception:
            return None

        usable = [
            dev
            for dev in raw_devices
            if isinstance(dev, dict) and dev.get("id") and not dev.get("is_restricted")
        ]
        if not usable:
            return None

        for dev in usable:
            if dev.get("is_active"):
                return str(dev["id"])

        return str(usable[0]["id"])

    def start_playback(
        self,
        uris: list[str] | None = None,
        device_id: str | None = None,
        *,
        token_info: dict[str, Any] | None = None,
    ) -> None:
        host_client = self._resolve_client(token_info)
        target_device = device_id or self.get_preferred_device_id(token_info=token_info)
        kwargs: dict[str, Any] = {}
        if target_device:
            kwargs["device_id"] = target_device
        if uris is not None:
            kwargs["uris"] = uris

        try:
            host_client.start_playback(**kwargs)
        except Exception:
            if not target_device:
                raise
            # Mobile Spotify Connect devices sometimes require an explicit transfer
            # after going idle in the background before accepting start_playback.
            try:
                host_client.transfer_playback(device_id=target_device, force_play=False)
            except Exception:
                pass
            host_client.start_playback(**kwargs)

    def pause_playback(self, *, token_info: dict[str, Any] | None = None) -> None:
        self._resolve_client(token_info).pause_playback()

    def add_to_queue(
        self,
        uri: str,
        device_id: str | None = None,
        *,
        token_info: dict[str, Any] | None = None,
    ) -> None:
        host_client = self._resolve_client(token_info)
        target_device = device_id or self.get_preferred_device_id(token_info=token_info)
        if target_device:
            host_client.add_to_queue(uri, device_id=target_device)
        else:
            host_client.add_to_queue(uri)
