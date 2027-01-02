"""Thread-safe game state management, multiplayer voting, and player persistence."""

from __future__ import annotations

import difflib
import hmac
import json
import queue
import random
import re
import secrets
import threading
import time
import unicodedata
from collections.abc import Callable
from pathlib import Path
from typing import Any

from spotishuffle.spotify_client import Song

ROOM_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
MAX_ROUND_POINTS = 1000
MIN_ROUND_POINTS = 200
DEFAULT_SONGS_PER_PLAYER = 15
MAX_LOBBY_PLAYERS = 30
SONG_MODES = ("title_only", "artist_only", "both_combined", "both_separate")


def format_song_combined(song: Song) -> str:
    return f"{song.title} — {song.artist}"


def format_owners_label(owners: tuple[str, ...]) -> str:
    if len(owners) <= 1:
        return owners[0] if owners else ""
    if len(owners) == 2:
        return f"{owners[0]} & {owners[1]}"
    return f"{', '.join(owners[:-1])} & {owners[-1]}"


def _primary_artist_key(artist: str) -> str:
    """Return a normalized key for a track's primary artist to diversify sampling."""
    primary = (artist or "").split(",")[0].strip()
    return normalize_song_text(primary) or primary.lower()


def _sample_diverse_songs(
    player_songs: list[Song],
    limit: int,
    rng: random.Random,
) -> list[Song]:
    """Select up to `limit` tracks while minimizing repeated artists via randomized round-robin."""
    if len(player_songs) <= limit:
        return list(player_songs)

    by_artist: dict[str, list[Song]] = {}
    for song in player_songs:
        key = _primary_artist_key(song.artist)
        by_artist.setdefault(key, []).append(song)

    for bucket in by_artist.values():
        rng.shuffle(bucket)

    picked: list[Song] = []
    artists = list(by_artist.keys())
    while len(picked) < limit and artists:
        rng.shuffle(artists)
        next_artists: list[str] = []
        for artist_key in artists:
            if len(picked) >= limit:
                break
            bucket = by_artist[artist_key]
            picked.append(bucket.pop())
            if bucket:
                next_artists.append(artist_key)
        artists = next_artists
    return picked


def sample_songs_per_player(
    songs: list[Song],
    max_per_player: int | None,
    rng: random.Random,
    exclude_uris: set[str] | None = None,
) -> list[Song]:
    """Randomly cap each player's contribution to at most max_per_player artist-diverse tracks.

    When `exclude_uris` is provided, unplayed tracks are preferred first and previously played
    tracks are only used to top up when a player does not have enough unplayed tracks left.
    """
    excluded = exclude_uris or set()
    if max_per_player is None or max_per_player <= 0:
        if not excluded:
            return list(songs)
        fresh = [s for s in songs if s.uri not in excluded]
        return fresh if fresh else list(songs)

    by_player: dict[str, list[Song]] = {}
    seen_per_player: dict[str, set[str]] = {}
    for song in songs:
        owner = song.owners[0] if song.owners else song.player
        bucket = by_player.setdefault(owner, [])
        seen = seen_per_player.setdefault(owner, set())
        if song.uri not in seen:
            seen.add(song.uri)
            bucket.append(song)

    sampled: list[Song] = []
    for player_songs in by_player.values():
        if not excluded:
            sampled.extend(_sample_diverse_songs(player_songs, max_per_player, rng))
            continue
        fresh = [s for s in player_songs if s.uri not in excluded]
        older = [s for s in player_songs if s.uri in excluded]
        picked = _sample_diverse_songs(fresh, max_per_player, rng)
        if len(picked) < max_per_player and older:
            picked.extend(_sample_diverse_songs(older, max_per_player - len(picked), rng))
        sampled.extend(picked)
    return sampled


def deduplicate_songs(songs: list[Song]) -> list[Song]:
    """Merge duplicate tracks (by Spotify URI) so any of their owners counts as correct."""
    merged: dict[str, tuple[Song, list[str]]] = {}
    for song in songs:
        if song.uri not in merged:
            merged[song.uri] = (song, list(song.owners))
        else:
            _, owners_list = merged[song.uri]
            for owner in song.owners:
                if owner not in owners_list:
                    owners_list.append(owner)

    result: list[Song] = []
    for base_song, owners_list in merged.values():
        owners_tuple = tuple(owners_list)
        result.append(
            Song(
                player=format_owners_label(owners_tuple),
                title=base_song.title,
                artist=base_song.artist,
                uri=base_song.uri,
                image=base_song.image,
                duration_ms=base_song.duration_ms,
                owners=owners_tuple,
            )
        )
    return result


def strip_title_metadata(text: str) -> str:
    """Remove parenthetical/bracketed suffixes and trailing ' - ...' metadata from track titles."""
    cleaned = re.sub(r"\s*[\(\[][^\)\]]*[\)\]]", "", text)
    return re.sub(r"\s+-\s+.*$", "", cleaned).strip()


def normalize_song_text(text: str) -> str:
    """Normalize a song title or guess for forgiving blind-test comparison."""
    cleaned = strip_title_metadata(text)
    # Strip diacritics / accents
    cleaned = unicodedata.normalize("NFKD", cleaned)
    cleaned = "".join(ch for ch in cleaned if not unicodedata.combining(ch))
    # Lowercase and keep alphanumeric + spaces
    cleaned = re.sub(r"[^a-z0-9\s]", " ", cleaned.lower())
    return re.sub(r"\s+", " ", cleaned).strip()


def is_song_guess_correct(guess: str, title: str) -> bool:
    """Return True if the player's guess reasonably matches the song title."""
    norm_guess = normalize_song_text(guess)
    norm_title = normalize_song_text(title)
    if not norm_guess or not norm_title:
        return False
    if norm_guess == norm_title:
        return True
    # Accept if user typed "Artist - Title" or extra words containing the full title
    if len(norm_title) >= 4 and norm_title in norm_guess:
        return True
    # Fuzzy match for minor typos (e.g. "bohemian rapsody")
    ratio = difflib.SequenceMatcher(None, norm_guess, norm_title).ratio()
    return ratio >= 0.75


class PlayerStore:
    """Persists player name -> playlist URL mappings to disk."""

    def __init__(self, path: Path) -> None:
        self.path = path

    def load(self) -> dict[str, str]:
        if not self.path.exists():
            return {}
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return {str(k): str(v) for k, v in data.items()}
        except (OSError, json.JSONDecodeError):
            pass
        return {}

    def save(self, players: dict[str, str]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps(players, indent=4, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )


class GameManager:
    """Manages the shuffled song queue, game modes, multiplayer room, voting, and scoreboard."""

    def __init__(
        self,
        rng: random.Random | None = None,
        clock: Callable[[], float] | None = None,
        scoring_window_seconds: float = 30.0,
    ) -> None:
        self._lock = threading.RLock()
        self._custom_rng = rng is not None
        self._rng = rng or random.Random()
        self._clock = clock or time.monotonic
        self._scoring_window_seconds = max(1.0, float(scoring_window_seconds))

        self._songs: list[Song] = []
        self._raw_songs: list[Song] = []
        self._distractor_pool: list[Song] = []
        self._previously_played_uris: set[str] = set()
        self._game_id: int = 0
        self._current_index: int = 0
        self._players: dict[str, str] = {}
        self._scores: dict[str, int] = {}
        self._last_queued_index: int = -1

        # Game mode options
        self._guess_owner: bool = True
        self._guess_song: bool = False
        self._song_mode: str = "both_separate"
        self._songs_per_player: int | None = DEFAULT_SONGS_PER_PLAYER
        self._auto_reveal_enabled: bool = True
        self._reveal_deadline: float | None = None

        # Multiplayer room & pre-game lobby state
        self._room_code: str = self._generate_room_code()
        self._game_started: bool = False
        self._lobby_players: dict[str, dict[str, Any]] = {}
        self._joined_by_player: dict[str, str] = {}  # player_name -> client_token
        self._player_by_token: dict[str, str] = {}   # client_token -> player_name
        self._round_started_at: float = 0.0
        self._round_revealed: bool = False
        self._owner_votes: dict[str, dict[str, Any]] = {}
        self._song_votes: dict[str, dict[str, Any]] = {}
        self._artist_votes: dict[str, dict[str, Any]] = {}
        self._skip_votes: set[str] = set()
        self._round_song_options: list[str] = []
        self._round_artist_options: list[str] = []
        self._round_history: dict[int, dict[str, Any]] = {}
        self._state_version: int = 1
        self._last_activity_at: float = time.monotonic()
        self._subscribers: set[queue.Queue[int]] = set()

    def _bump_version_locked(self) -> int:
        self._state_version += 1
        self._last_activity_at = time.monotonic()
        ver = self._state_version
        for sub in list(self._subscribers):
            try:
                sub.put_nowait(ver)
            except queue.Full:
                pass
        return ver

    def subscribe(self) -> queue.Queue[int]:
        """Register an SSE listener queue notified whenever room state changes."""
        q: queue.Queue[int] = queue.Queue(maxsize=4)
        with self._lock:
            self._subscribers.add(q)
        return q

    def unsubscribe(self, q: queue.Queue[int]) -> None:
        with self._lock:
            self._subscribers.discard(q)

    @property
    def state_version(self) -> int:
        with self._lock:
            return self._state_version

    @property
    def last_activity_at(self) -> float:
        with self._lock:
            return self._last_activity_at

    def _generate_room_code(self) -> str:
        if self._custom_rng:
            return "".join(self._rng.choice(ROOM_CODE_ALPHABET) for _ in range(4))
        return "".join(secrets.choice(ROOM_CODE_ALPHABET) for _ in range(4))

    def regenerate_room_code(self) -> str:
        """Generate and assign a fresh room code under lock (used on registry collision)."""
        with self._lock:
            self._room_code = self._generate_room_code()
            self._bump_version_locked()
            return self._room_code

    def is_valid_player_token(self, token: str) -> bool:
        """Return True if `token` belongs to a seated player or registered lobby player."""
        if not token:
            return False
        with self._lock:
            for known in self._player_by_token:
                if hmac.compare_digest(known, token):
                    return True
            for entry in self._lobby_players.values():
                known = entry.get("client_token")
                if isinstance(known, str) and hmac.compare_digest(known, token):
                    return True
            return False

    def _has_song_choice_locked(self) -> bool:
        return self._guess_song and self._song_mode in {"title_only", "both_combined", "both_separate"}

    def _has_artist_choice_locked(self) -> bool:
        return self._guess_song and self._song_mode in {"artist_only", "both_separate"}

    def _build_song_options_locked(self) -> list[str]:
        """Build up to 4 shuffled distinct song/combined options using the full playlist pool."""
        if not self._has_song_choice_locked() or not self._songs or not (0 <= self._current_index < len(self._songs)):
            return []
        current = self._songs[self._current_index]
        pool = self._distractor_pool or self._songs
        if self._song_mode == "both_combined":
            correct = format_song_combined(current)
            distractors = list({format_song_combined(s) for s in pool if format_song_combined(s) != correct})
        else:
            correct = current.title
            distractors = list({s.title for s in pool if s.title != correct})
        sample_size = min(3, len(distractors))
        options = [correct] + self._rng.sample(distractors, sample_size)
        self._rng.shuffle(options)
        return options

    def _build_artist_options_locked(self) -> list[str]:
        """Build up to 4 shuffled distinct artist options using the full playlist pool."""
        if not self._has_artist_choice_locked() or not self._songs or not (0 <= self._current_index < len(self._songs)):
            return []
        current = self._songs[self._current_index]
        pool = self._distractor_pool or self._songs
        correct = current.artist
        distractors = list({s.artist for s in pool if s.artist != correct})
        sample_size = min(3, len(distractors))
        options = [correct] + self._rng.sample(distractors, sample_size)
        self._rng.shuffle(options)
        return options

    def _reset_round_locked(self) -> None:
        now = self._clock()
        self._round_started_at = now
        self._round_revealed = False
        self._owner_votes = {}
        self._song_votes = {}
        self._artist_votes = {}
        self._skip_votes = set()
        self._round_song_options = self._build_song_options_locked()
        self._round_artist_options = self._build_artist_options_locked()
        self._reveal_deadline = (
            now + self._scoring_window_seconds if self._auto_reveal_enabled else None
        )
        self._bump_version_locked()

    def set_auto_reveal(self, enabled: bool) -> dict[str, Any]:
        with self._lock:
            self._auto_reveal_enabled = bool(enabled)
            if self._auto_reveal_enabled and not self._round_revealed:
                self._reveal_deadline = self._clock() + self._scoring_window_seconds
            else:
                self._reveal_deadline = None
            self._bump_version_locked()
            return {
                "auto_reveal_enabled": self._auto_reveal_enabled,
                "reveal_remaining_s": self._reveal_remaining_locked(),
            }

    def _reveal_remaining_locked(self) -> int | None:
        if not self._auto_reveal_enabled or self._round_revealed or self._reveal_deadline is None:
            return None
        return max(0, int(round(self._reveal_deadline - self._clock())))

    def _reveal_deadline_epoch_ms_locked(self) -> int | None:
        if not self._auto_reveal_enabled or self._round_revealed or self._reveal_deadline is None:
            return None
        remaining_s = max(0.0, self._reveal_deadline - self._clock())
        return int((time.time() + remaining_s) * 1000)

    def _check_auto_reveal_locked(self) -> dict[str, Any] | None:
        """Automatically reveal the current round once its server-side deadline expires."""
        if (
            not self._game_started
            or not self._auto_reveal_enabled
            or self._round_revealed
            or self._reveal_deadline is None
            or not self._songs
            or not (0 <= self._current_index < len(self._songs))
        ):
            return None
        if self._clock() >= self._reveal_deadline:
            return self.reveal_round()
        return None

    def check_auto_reveal(self) -> dict[str, Any] | None:
        """Public thread-safe trigger for server-side auto-reveal."""
        with self._lock:
            return self._check_auto_reveal_locked()

    def start_new_game(
        self,
        players: dict[str, str],
        songs: list[Song],
        *,
        guess_owner: bool = True,
        guess_song: bool = False,
        song_mode: str = "both_separate",
        songs_per_player: int | None = None,
        preserve_lobby: bool = False,
    ) -> None:
        """Reset all game & room state, set modes, generate a room code, and shuffle songs."""
        if not guess_owner and not guess_song:
            guess_owner = True
        if song_mode not in SONG_MODES:
            song_mode = "both_separate"

        full_pool = deduplicate_songs(songs)
        sampled = sample_songs_per_player(songs, songs_per_player, self._rng)
        shuffled = deduplicate_songs(sampled)
        self._rng.shuffle(shuffled)
        with self._lock:
            self._players = dict(players)
            self._scores = {name: 0 for name in players}
            self._songs = shuffled
            self._raw_songs = list(songs)
            self._distractor_pool = full_pool
            self._previously_played_uris = set()
            self._game_id += 1
            self._current_index = 0
            self._last_queued_index = -1
            self._guess_owner = bool(guess_owner)
            self._guess_song = bool(guess_song)
            self._song_mode = song_mode
            self._songs_per_player = songs_per_player
            self._game_started = True
            self._round_history = {}

            if preserve_lobby and self._room_code:
                # Keep the lobby room code and auto-seat players who registered in the lobby
                new_joined: dict[str, str] = {}
                new_by_token: dict[str, str] = {}
                for name, entry in self._lobby_players.items():
                    tok = entry.get("client_token")
                    if name in self._players and tok:
                        new_joined[name] = tok
                        new_by_token[tok] = name
                self._joined_by_player = new_joined
                self._player_by_token = new_by_token
                self._lobby_players = {}
            else:
                self._room_code = self._generate_room_code()
                self._joined_by_player = {}
                self._player_by_token = {}
                self._lobby_players = {}

            self._reset_round_locked()

    def replay_with_new_songs(self) -> tuple[dict[str, Any] | None, str | None]:
        """Start a fresh game using the same playlists/players/room while prioritizing unplayed tracks."""
        with self._lock:
            if not self._raw_songs or not self._players:
                return None, "No previous playlists available to replay."

            for song in self._songs:
                self._previously_played_uris.add(song.uri)

            prev_uris = set(self._previously_played_uris)
            has_unplayed = any(s.uri not in prev_uris for s in self._raw_songs)
            if not has_unplayed:
                self._previously_played_uris = set()
                prev_uris = set()

            sampled = sample_songs_per_player(
                self._raw_songs,
                self._songs_per_player,
                self._rng,
                exclude_uris=prev_uris,
            )
            shuffled = deduplicate_songs(sampled)
            self._rng.shuffle(shuffled)

            new_tracks_count = sum(1 for s in shuffled if s.uri not in prev_uris)
            self._songs = shuffled
            self._scores = {name: 0 for name in self._players}
            self._current_index = 0
            self._last_queued_index = -1
            self._round_history = {}
            self._game_started = True
            self._game_id += 1
            self._reset_round_locked()

            return {
                "room_code": self._room_code,
                "game_id": self._game_id,
                "total": len(shuffled),
                "new_tracks_count": new_tracks_count,
            }, None

    def _build_played_tracklist_locked(self) -> list[dict[str, Any]]:
        """Return the ordered list of tracks played in the game with their owners."""
        return [
            {
                "index": idx + 1,
                "title": song.title,
                "artist": song.artist,
                "owner": song.player,
                "owners": list(song.owners),
                "image": song.image,
                "uri": song.uri,
            }
            for idx, song in enumerate(self._songs)
        ]

    @property
    def game_started(self) -> bool:
        with self._lock:
            return self._game_started and len(self._songs) > 0

    def ensure_lobby(self) -> str:
        """Ensure a lobby room code exists (opening a fresh lobby if a prior game was running)."""
        with self._lock:
            if not self._room_code:
                self._room_code = self._generate_room_code()
            if self._game_started:
                self._game_started = False
                self._lobby_players = {}
                self._room_code = self._generate_room_code()
            return self._room_code

    def register_lobby_player(
        self,
        code: str,
        name: str,
        source_type: str,
        source_value: str,
        source_label: str,
        *,
        token_info: dict[str, Any] | None = None,
        spotify_user: str | None = None,
        existing_token: str | None = None,
    ) -> tuple[dict[str, Any] | None, str | None]:
        """Register or update a self-joining player in the pre-game lobby."""
        with self._lock:
            if not self._matches_room_locked(code):
                return None, "Room not found."
            if self._game_started and self._songs:
                return None, "Game has already started."

            clean_name = name.strip()
            if not clean_name:
                return None, "Please enter your name."
            if clean_name not in self._lobby_players and len(self._lobby_players) >= MAX_LOBBY_PLAYERS:
                return None, f"Lobby is full (max {MAX_LOBBY_PLAYERS} players)."

            # Only accept existing_token if it actually matches an existing lobby player token
            matched_token: str | None = None
            matched_name: str | None = None
            if existing_token:
                for old_name, old_entry in list(self._lobby_players.items()):
                    old_tok = old_entry.get("client_token")
                    if isinstance(old_tok, str) and hmac.compare_digest(old_tok, existing_token):
                        matched_token = old_tok
                        matched_name = old_name
                        break

            # If this client already registered under another name, replace that entry
            if matched_name is not None and matched_name != clean_name:
                del self._lobby_players[matched_name]

            existing_entry = self._lobby_players.get(clean_name)
            if existing_entry:
                entry_tok = existing_entry.get("client_token")
                if not matched_token or not isinstance(entry_tok, str) or not hmac.compare_digest(
                    entry_tok, matched_token
                ):
                    return None, f"{clean_name} is already registered in the lobby."

            client_token = matched_token or secrets.token_urlsafe(16)
            self._lobby_players[clean_name] = {
                "name": clean_name,
                "source_type": source_type,
                "source_value": source_value,
                "source_label": source_label or source_value,
                "token_info": token_info,
                "spotify_user": spotify_user,
                "client_token": client_token,
            }
            self._bump_version_locked()
            return {
                "room_code": self._room_code,
                "player": clean_name,
                "token": client_token,
                "waiting": True,
                "source_label": source_label or source_value,
            }, None

    def remove_lobby_player(self, name: str) -> bool:
        with self._lock:
            removed = self._lobby_players.pop(name, None) is not None
            if removed:
                self._bump_version_locked()
            return removed

    def get_lobby_players_public(self) -> list[dict[str, Any]]:
        with self._lock:
            return [
                {
                    "name": entry["name"],
                    "source_type": entry["source_type"],
                    "source_label": entry["source_label"],
                    "spotify_connected": bool(entry.get("token_info")) or bool(entry.get("spotify_user")),
                    "spotify_user": entry.get("spotify_user"),
                }
                for entry in self._lobby_players.values()
            ]

    def get_lobby_player_entries(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            return {k: dict(v) for k, v in self._lobby_players.items()}

    @property
    def room_code(self) -> str:
        with self._lock:
            return self._room_code

    @property
    def guess_owner(self) -> bool:
        with self._lock:
            return self._guess_owner

    @property
    def guess_song(self) -> bool:
        with self._lock:
            return self._guess_song

    @property
    def song_mode(self) -> str:
        with self._lock:
            return self._song_mode

    @property
    def mode_label(self) -> str:
        with self._lock:
            parts: list[str] = []
            if self._guess_owner:
                parts.append("Owner")
            if self._guess_song:
                song_labels = {
                    "title_only": "Title",
                    "artist_only": "Artist",
                    "both_combined": "Title & Artist",
                    "both_separate": "Title + Artist",
                }
                parts.append(song_labels.get(self._song_mode, "Song"))
            return " + ".join(parts) if parts else "Owner"

    @property
    def player_names(self) -> list[str]:
        with self._lock:
            return list(self._players.keys())

    @property
    def has_songs(self) -> bool:
        with self._lock:
            return len(self._songs) > 0

    @property
    def scores(self) -> dict[str, int]:
        with self._lock:
            return dict(self._scores)

    @property
    def current_index(self) -> int:
        with self._lock:
            return self._current_index

    @property
    def is_active_round(self) -> bool:
        with self._lock:
            return bool(
                self._game_started
                and self._songs
                and 0 <= self._current_index < len(self._songs)
            )

    @property
    def last_queued_index(self) -> int:
        with self._lock:
            return self._last_queued_index

    @last_queued_index.setter
    def last_queued_index(self, value: int) -> None:
        with self._lock:
            self._last_queued_index = value

    def get_current_song(self) -> Song | None:
        with self._lock:
            if not self._songs or not (0 <= self._current_index < len(self._songs)):
                return None
            return self._songs[self._current_index]

    def get_next_song_uri(self) -> str | None:
        with self._lock:
            next_idx = self._current_index + 1
            if 0 <= next_idx < len(self._songs):
                return self._songs[next_idx].uri
            return None

    def _is_final_stretch_locked(self) -> bool:
        """Return True on the last 3 rounds (for games > 3 tracks) to hide scores & rankings."""
        total = len(self._songs)
        return total > 3 and 0 <= self._current_index < total and (total - self._current_index) <= 3

    def get_current_payload(self) -> dict[str, Any]:
        with self._lock:
            self._check_auto_reveal_locked()
            if not self._songs or self._current_index >= len(self._songs):
                return {
                    "finished": True,
                    "game_id": self._game_id,
                    "state_version": self._state_version,
                    "room_code": self._room_code,
                    "guess_owner": self._guess_owner,
                    "guess_song": self._guess_song,
                    "can_replay": bool(self._raw_songs),
                    "stats": self._compute_game_stats_locked(),
                    "tracklist": self._build_played_tracklist_locked(),
                }

            song = self._songs[self._current_index]
            next_uri = (
                self._songs[self._current_index + 1].uri
                if self._current_index + 1 < len(self._songs)
                else None
            )
            hide_song = self._guess_song and not self._round_revealed

            return {
                "finished": False,
                "game_id": self._game_id,
                "room_code": self._room_code,
                "hide_scores": self._is_final_stretch_locked(),
                "guess_owner": self._guess_owner,
                "guess_song": self._guess_song,
                "title": None if hide_song else song.title,
                "artist": None if hide_song else song.artist,
                "image": None if hide_song else song.image,
                "player": song.player,
                "duration_ms": song.duration_ms,
                "uri": song.uri,
                "next_uri": next_uri,
                "index": self._current_index + 1,
                "internal_index": self._current_index,
                "total": len(self._songs),
                "has_previous": self._current_index > 0,
                "revealed": self._round_revealed,
                "auto_reveal_enabled": self._auto_reveal_enabled,
                "reveal_remaining_s": self._reveal_remaining_locked(),
            }

    def advance(self, expected_index: int | None = None) -> dict[str, Any]:
        with self._lock:
            if expected_index is not None and expected_index != self._current_index:
                return self.get_current_payload()
            if self._current_index < len(self._songs):
                self._current_index += 1
                self._reset_round_locked()
            return self.get_current_payload()

    def previous(self) -> dict[str, Any]:
        with self._lock:
            if self._current_index > 0:
                self._current_index -= 1
                self._last_queued_index = -1
                self._reset_round_locked()
            return self.get_current_payload()

    def jump_to(self, index: int) -> dict[str, Any]:
        with self._lock:
            if 0 <= index < len(self._songs):
                if index != self._current_index:
                    self._current_index = index
                    self._reset_round_locked()
                self._last_queued_index = index
            return self.get_current_payload()

    def update_score(self, player: str, delta: int) -> dict[str, int]:
        with self._lock:
            if player in self._scores:
                self._scores[player] += delta
                self._bump_version_locked()
            return dict(self._scores)

    def find_playing_index(self, current_uri: str | None) -> int:
        """Find the song index matching current_uri, preferring the closest to current_index."""
        if not current_uri:
            return -1
        with self._lock:
            if not self._songs:
                return -1
            if (
                0 <= self._current_index < len(self._songs)
                and self._songs[self._current_index].uri == current_uri
            ):
                return self._current_index
            matches = [i for i, s in enumerate(self._songs) if s.uri == current_uri]
            if not matches:
                return -1
            return min(matches, key=lambda idx: abs(idx - self._current_index))

    # --- Multiplayer room & voting methods ---

    def _matches_room_locked(self, code: str | None) -> bool:
        return bool(self._room_code and code and code.strip().upper() == self._room_code)

    def _compute_speed_points(self, elapsed_s: float) -> int:
        ratio = max(0.0, 1.0 - (max(0.0, elapsed_s) / self._scoring_window_seconds))
        return int(round(MIN_ROUND_POINTS + (MAX_ROUND_POINTS - MIN_ROUND_POINTS) * ratio))

    def _completed_voters_locked(self) -> list[str]:
        """Return players who have locked in all active guess types for this round."""
        completed: list[str] = []
        need_song = self._has_song_choice_locked()
        need_artist = self._has_artist_choice_locked()
        for player in self._joined_by_player:
            owner_ok = (not self._guess_owner) or (player in self._owner_votes)
            song_ok = (not need_song) or (player in self._song_votes)
            artist_ok = (not need_artist) or (player in self._artist_votes)
            if owner_ok and song_ok and artist_ok:
                completed.append(player)
        return completed

    def get_room_info(self, code: str) -> dict[str, Any] | None:
        with self._lock:
            if not self._matches_room_locked(code):
                return None
            started = self._game_started and len(self._songs) > 0
            return {
                "room_code": self._room_code,
                "game_started": started,
                "players": list(self._players.keys()) if started else [],
                "joined_players": list(self._joined_by_player.keys()) if started else [],
                "lobby_players": self.get_lobby_players_public(),
                "guess_owner": self._guess_owner,
                "guess_song": self._guess_song,
            }

    def join_player(
        self, code: str, player_name: str, existing_token: str | None = None
    ) -> tuple[dict[str, Any] | None, str | None]:
        """Claim a seat for a setup player. Returns (payload, error_message)."""
        with self._lock:
            if not self._matches_room_locked(code) or not self._songs:
                return None, "Room not found or no active game."
            if player_name not in self._players:
                return None, "Only players from the game setup can join."

            current_token = self._joined_by_player.get(player_name)
            if current_token is not None:
                if existing_token and hmac.compare_digest(existing_token, current_token):
                    return {
                        "room_code": self._room_code,
                        "player": player_name,
                        "token": current_token,
                    }, None
                return None, f"{player_name} has already joined on another device."

            # Only reuse existing_token if it is already issued by this room (prevents fixation)
            matched_token: str | None = None
            if existing_token:
                for known_tok in list(self._player_by_token.keys()):
                    if hmac.compare_digest(known_tok, existing_token):
                        matched_token = known_tok
                        old_player = self._player_by_token.pop(known_tok)
                        self._joined_by_player.pop(old_player, None)
                        break

            token = matched_token or secrets.token_urlsafe(16)
            self._joined_by_player[player_name] = token
            self._player_by_token[token] = player_name
            self._bump_version_locked()
            return {
                "room_code": self._room_code,
                "player": player_name,
                "token": token,
            }, None

    def submit_vote(
        self,
        code: str,
        token: str,
        guess: str,
        guess_type: str = "owner",
    ) -> tuple[dict[str, Any] | None, str | None]:
        """Lock in a player's single vote for 'owner' or 'song' in the current round."""
        with self._lock:
            if not self._matches_room_locked(code):
                return None, "Invalid room code."
            voter = self._player_by_token.get(token)
            if not voter:
                return None, "You must join the room before voting."
            if not self._songs or self._current_index >= len(self._songs):
                return None, "The game has finished."
            if self._round_revealed:
                return None, "Voting is closed for this round."

            elapsed_s = round(max(0.0, self._clock() - self._round_started_at), 2)

            if guess_type == "owner":
                if not self._guess_owner:
                    return None, "Owner guessing is not enabled for this game."
                if voter in self._owner_votes:
                    return None, "You have already locked in your owner vote for this round."
                if guess not in self._players:
                    return None, "Invalid player choice."
                self._owner_votes[voter] = {
                    "guess": guess,
                    "elapsed_s": elapsed_s,
                    "correct": False,
                    "points": 0,
                }
            elif guess_type == "song":
                if not self._has_song_choice_locked():
                    return None, "Song title guessing is not enabled for this game."
                if voter in self._song_votes:
                    return None, "You have already locked in your song guess for this round."
                clean_guess = guess.strip()
                if clean_guess not in self._round_song_options:
                    return None, "Invalid song choice."
                self._song_votes[voter] = {
                    "guess": clean_guess,
                    "elapsed_s": elapsed_s,
                    "correct": False,
                    "points": 0,
                }
            elif guess_type == "artist":
                if not self._has_artist_choice_locked():
                    return None, "Artist guessing is not enabled for this game."
                if voter in self._artist_votes:
                    return None, "You have already locked in your artist guess for this round."
                clean_guess = guess.strip()
                if clean_guess not in self._round_artist_options:
                    return None, "Invalid artist choice."
                self._artist_votes[voter] = {
                    "guess": clean_guess,
                    "elapsed_s": elapsed_s,
                    "correct": False,
                    "points": 0,
                }
            else:
                return None, "Invalid guess type."

            self._maybe_shorten_reveal_deadline_locked()
            self._bump_version_locked()
            return {
                "status": "locked",
                "type": guess_type,
                "guess": guess.strip(),
                "elapsed_s": elapsed_s,
            }, None

    def _maybe_shorten_reveal_deadline_locked(self, max_remaining_s: float = 10.0) -> None:
        """Shorten auto-reveal countdown to at most 10s once every joined player has completed all votes."""
        if (
            not self._auto_reveal_enabled
            or self._round_revealed
            or self._reveal_deadline is None
            or not self._joined_by_player
        ):
            return
        if len(self._completed_voters_locked()) < len(self._joined_by_player):
            return
        now = self._clock()
        capped = now + max_remaining_s
        if self._reveal_deadline > capped:
            self._reveal_deadline = capped

    def reveal_round(self) -> dict[str, Any]:
        """Reveal the current song/owner and award Kahoot-style speed points once."""
        with self._lock:
            song = self.get_current_song()
            if song is None:
                return {"finished": True, "scores": dict(self._scores)}

            if not self._round_revealed:
                self._round_revealed = True
                if self._guess_owner:
                    for voter, vote in self._owner_votes.items():
                        if vote["guess"] in song.owners:
                            pts = self._compute_speed_points(vote["elapsed_s"])
                            vote["correct"] = True
                            vote["points"] = pts
                            if voter in self._scores:
                                self._scores[voter] += pts
                        else:
                            vote["correct"] = False
                            vote["points"] = 0

                if self._has_song_choice_locked():
                    expected_song = (
                        format_song_combined(song)
                        if self._song_mode == "both_combined"
                        else song.title
                    )
                    for voter, vote in self._song_votes.items():
                        if vote["guess"] == expected_song:
                            pts = self._compute_speed_points(vote["elapsed_s"])
                            vote["correct"] = True
                            vote["points"] = pts
                            if voter in self._scores:
                                self._scores[voter] += pts
                        else:
                            vote["correct"] = False
                            vote["points"] = 0

                if self._has_artist_choice_locked():
                    for voter, vote in self._artist_votes.items():
                        if vote["guess"] == song.artist:
                            pts = self._compute_speed_points(vote["elapsed_s"])
                            vote["correct"] = True
                            vote["points"] = pts
                            if voter in self._scores:
                                self._scores[voter] += pts
                        else:
                            vote["correct"] = False
                            vote["points"] = 0

                self._round_history[self._current_index] = {
                    "index": self._current_index,
                    "title": song.title,
                    "artist": song.artist,
                    "owners": list(song.owners),
                    "owner_votes": {k: dict(v) for k, v in self._owner_votes.items()},
                    "song_votes": {k: dict(v) for k, v in self._song_votes.items()},
                    "artist_votes": {k: dict(v) for k, v in self._artist_votes.items()},
                }
                self._bump_version_locked()

            return {
                "finished": False,
                "owner": song.player,
                "owners": list(song.owners),
                "title": song.title,
                "artist": song.artist,
                "image": song.image,
                "guess_owner": self._guess_owner,
                "guess_song": self._guess_song,
                "revealed": True,
                "round_results": self._format_round_results_locked(),
                "round_points": self._round_points_by_player_locked(),
                "round_outcomes": self._round_outcomes_by_player_locked(),
                "scores": dict(self._scores),
            }

    def _compute_game_stats_locked(self) -> dict[str, Any]:
        rounds = [self._round_history[idx] for idx in sorted(self._round_history)]
        rounds_played = len(rounds)

        own_owner_misses: dict[str, int] = {}
        own_any_misses: dict[str, int] = {}
        self_claims_wrong: dict[str, int] = {}
        total_votes_by_player: dict[str, int] = {}
        correct_votes_by_player: dict[str, int] = {}
        song_artist_correct: dict[str, int] = {}
        fastest_correct: tuple[float, str] | None = None
        owner_spotted_ok: dict[str, int] = {}
        owner_spotted_total: dict[str, int] = {}
        fan_pairs: dict[tuple[str, str], int] = {}
        cur_streak: dict[str, int] = {}
        best_streak: dict[str, int] = {}

        total_votes = 0
        total_correct = 0
        hardest_song: tuple[float, int, str, str] | None = None

        for rd in rounds:
            owners = set(rd.get("owners") or [])
            ov_map: dict[str, dict[str, Any]] = rd.get("owner_votes") or {}
            sv_map: dict[str, dict[str, Any]] = rd.get("song_votes") or {}
            av_map: dict[str, dict[str, Any]] = rd.get("artist_votes") or {}

            rd_votes = 0
            rd_correct = 0
            rd_earned_voters: set[str] = set()

            for vote_map, kind in ((ov_map, "owner"), (sv_map, "song"), (av_map, "artist")):
                for voter, vote in vote_map.items():
                    total_votes += 1
                    rd_votes += 1
                    total_votes_by_player[voter] = total_votes_by_player.get(voter, 0) + 1
                    is_ok = bool(vote.get("correct"))
                    if is_ok:
                        total_correct += 1
                        rd_correct += 1
                        rd_earned_voters.add(voter)
                        correct_votes_by_player[voter] = correct_votes_by_player.get(voter, 0) + 1
                        elapsed = float(vote.get("elapsed_s") or 0.0)
                        if fastest_correct is None or elapsed < fastest_correct[0]:
                            fastest_correct = (elapsed, voter)
                        if kind in {"song", "artist"}:
                            song_artist_correct[voter] = song_artist_correct.get(voter, 0) + 1

            for voter, vote in ov_map.items():
                guess = str(vote.get("guess") or "")
                is_ok = bool(vote.get("correct"))
                if voter in owners:
                    if not is_ok:
                        own_owner_misses[voter] = own_owner_misses.get(voter, 0) + 1
                else:
                    if guess == voter:
                        self_claims_wrong[voter] = self_claims_wrong.get(voter, 0) + 1
                    for owner in owners:
                        owner_spotted_total[owner] = owner_spotted_total.get(owner, 0) + 1
                        if is_ok:
                            owner_spotted_ok[owner] = owner_spotted_ok.get(owner, 0) + 1
                            if guess == owner:
                                fan_pairs[(voter, owner)] = fan_pairs.get((voter, owner), 0) + 1

            for owner in owners:
                missed_own = False
                if owner in ov_map and not ov_map[owner].get("correct"):
                    missed_own = True
                if owner in sv_map and not sv_map[owner].get("correct"):
                    missed_own = True
                if owner in av_map and not av_map[owner].get("correct"):
                    missed_own = True
                if missed_own:
                    own_any_misses[owner] = own_any_misses.get(owner, 0) + 1

            for player in self._players:
                if player in rd_earned_voters:
                    cur_streak[player] = cur_streak.get(player, 0) + 1
                    if cur_streak[player] > best_streak.get(player, 0):
                        best_streak[player] = cur_streak[player]
                else:
                    cur_streak[player] = 0

            if rd_votes > 0 and rd_correct < rd_votes:
                rate = rd_correct / rd_votes
                cand = (rate, -rd_votes, str(rd.get("title") or ""), str(rd.get("artist") or ""))
                if hardest_song is None or (cand[0], cand[1]) < (hardest_song[0], hardest_song[1]):
                    hardest_song = cand

        awards: list[dict[str, Any]] = []

        # 1. Own-playlist amnesiac
        if own_owner_misses:
            player, count = max(own_owner_misses.items(), key=lambda kv: (kv[1], kv[0]))
            awards.append(
                {
                    "id": "amnesiac_owner",
                    "icon": "help",
                    "player": player,
                    "vars": {"player": player, "n": count},
                }
            )
        elif own_any_misses:
            player, count = max(own_any_misses.items(), key=lambda kv: (kv[1], kv[0]))
            awards.append(
                {
                    "id": "amnesiac_track",
                    "icon": "help",
                    "player": player,
                    "vars": {"player": player, "n": count},
                }
            )

        # 2. Main character (claimed other people's songs)
        if self_claims_wrong:
            player, count = max(self_claims_wrong.items(), key=lambda kv: (kv[1], kv[0]))
            awards.append(
                {
                    "id": "narcissist",
                    "icon": "user",
                    "player": player,
                    "vars": {"player": player, "n": count},
                }
            )

        # 3. Fastest fingers
        if fastest_correct is not None:
            sec, player = fastest_correct
            awards.append(
                {
                    "id": "speed_demon",
                    "icon": "zap",
                    "player": player,
                    "vars": {"player": player, "s": f"{sec:.1f}"},
                }
            )

        # 4. Sharpshooter (best accuracy with >= 3 votes)
        eligible_acc = [
            (correct_votes_by_player.get(p, 0) / tot, correct_votes_by_player.get(p, 0), tot, p)
            for p, tot in total_votes_by_player.items()
            if tot >= 3 and correct_votes_by_player.get(p, 0) > 0
        ]
        if eligible_acc:
            rate, ok, tot, player = max(eligible_acc, key=lambda x: (x[0], x[1], x[3]))
            awards.append(
                {
                    "id": "sniper",
                    "icon": "target",
                    "player": player,
                    "vars": {"player": player, "pct": int(round(rate * 100)), "ok": ok, "total": tot},
                }
            )

        # 5. Music encyclopedia (most titles + artists)
        if song_artist_correct:
            player, count = max(song_artist_correct.items(), key=lambda kv: (kv[1], kv[0]))
            awards.append(
                {
                    "id": "blind_test_king",
                    "icon": "music",
                    "player": player,
                    "vars": {"player": player, "n": count},
                }
            )

        # 6. Hot streak (>= 2 consecutive rounds)
        streaks = [(n, p) for p, n in best_streak.items() if n >= 2]
        if streaks:
            count, player = max(streaks, key=lambda x: (x[0], x[1]))
            awards.append(
                {
                    "id": "hot_streak",
                    "icon": "flame",
                    "player": player,
                    "vars": {"player": player, "n": count},
                }
            )

        # 7. Mystery DJ & Open Book (playlist recognition by others, >= 2 votes)
        recog = [
            (owner_spotted_ok.get(o, 0) / tot, owner_spotted_ok.get(o, 0), tot, o)
            for o, tot in owner_spotted_total.items()
            if tot >= 2
        ]
        mystery_owner: str | None = None
        if recog:
            rate, ok, tot, owner = min(recog, key=lambda x: (x[0], -x[2], x[3]))
            if rate < 0.75:
                mystery_owner = owner
                awards.append(
                    {
                        "id": "mystery_dj",
                        "icon": "eyeOff",
                        "player": owner,
                        "vars": {"player": owner, "pct": int(round(rate * 100)), "ok": ok, "total": tot},
                    }
                )
            best_rate, best_ok, best_tot, best_owner = max(recog, key=lambda x: (x[0], x[2], x[3]))
            if best_owner != mystery_owner and best_rate >= 0.6:
                awards.append(
                    {
                        "id": "open_book",
                        "icon": "eye",
                        "player": best_owner,
                        "vars": {
                            "player": best_owner,
                            "pct": int(round(best_rate * 100)),
                            "ok": best_ok,
                            "total": best_tot,
                        },
                    }
                )

        # 8. #1 Fan (most correct guesses on a specific other player, >= 2)
        fans = [(cnt, voter, target) for (voter, target), cnt in fan_pairs.items() if cnt >= 2]
        if fans:
            count, voter, target = max(fans, key=lambda x: (x[0], x[1], x[2]))
            awards.append(
                {
                    "id": "best_fan",
                    "icon": "heart",
                    "player": voter,
                    "vars": {"player": voter, "target": target, "n": count},
                }
            )

        # 9. Hardest track of the night
        if hardest_song is not None:
            rate, _, title, artist = hardest_song
            awards.append(
                {
                    "id": "hardest_song",
                    "icon": "disc",
                    "player": title,
                    "vars": {"title": title, "artist": artist, "pct": int(round(rate * 100))},
                }
            )

        overall_pct = int(round((total_correct / total_votes) * 100)) if total_votes > 0 else 0
        return {
            "rounds_played": rounds_played,
            "total_votes": total_votes,
            "overall_accuracy_pct": overall_pct,
            "awards": awards,
        }

    def _round_outcomes_by_player_locked(self) -> dict[str, dict[str, bool]]:
        """Return per-player correctness flags for active challenges in the current round."""
        has_song = self._has_song_choice_locked()
        has_artist = self._has_artist_choice_locked()
        outcomes: dict[str, dict[str, bool]] = {}
        for name in self._scores:
            entry: dict[str, bool] = {}
            if has_song:
                sv = self._song_votes.get(name)
                entry["song_correct"] = bool(sv and sv["correct"])
            if has_artist:
                av = self._artist_votes.get(name)
                entry["artist_correct"] = bool(av and av["correct"])
            if self._guess_owner:
                ov = self._owner_votes.get(name)
                entry["owner_correct"] = bool(ov and ov["correct"])
            outcomes[name] = entry
        return outcomes

    def _round_points_by_player_locked(self) -> dict[str, int]:
        points: dict[str, int] = {}
        voters = (
            set(self._owner_votes.keys())
            | set(self._song_votes.keys())
            | set(self._artist_votes.keys())
        )
        for voter in voters:
            ov = self._owner_votes.get(voter)
            sv = self._song_votes.get(voter)
            av = self._artist_votes.get(voter)
            total = (
                (ov["points"] if ov else 0)
                + (sv["points"] if sv else 0)
                + (av["points"] if av else 0)
            )
            if total > 0:
                points[voter] = total
        return points

    def _format_round_results_locked(self) -> list[dict[str, Any]]:
        voters = (
            set(self._owner_votes.keys())
            | set(self._song_votes.keys())
            | set(self._artist_votes.keys())
        )
        results: list[dict[str, Any]] = []

        for voter in voters:
            ov = self._owner_votes.get(voter)
            sv = self._song_votes.get(voter)
            av = self._artist_votes.get(voter)
            total_pts = (
                (ov["points"] if ov else 0)
                + (sv["points"] if sv else 0)
                + (av["points"] if av else 0)
            )
            min_elapsed = min(
                [v["elapsed_s"] for v in (ov, sv, av) if v is not None],
                default=0.0,
            )
            results.append(
                {
                    "voter": voter,
                    "owner_guess": ov["guess"] if ov else None,
                    "owner_correct": ov["correct"] if ov else False,
                    "owner_points": ov["points"] if ov else 0,
                    "owner_elapsed_s": ov["elapsed_s"] if ov else None,
                    "song_guess": sv["guess"] if sv else None,
                    "song_correct": sv["correct"] if sv else False,
                    "song_points": sv["points"] if sv else 0,
                    "song_elapsed_s": sv["elapsed_s"] if sv else None,
                    "artist_guess": av["guess"] if av else None,
                    "artist_correct": av["correct"] if av else False,
                    "artist_points": av["points"] if av else 0,
                    "artist_elapsed_s": av["elapsed_s"] if av else None,
                    "points": total_pts,
                    "correct": total_pts > 0,
                    "elapsed_s": min_elapsed,
                }
            )

        results.sort(key=lambda r: (-r["points"], r["elapsed_s"]))
        return results

    def _skip_needed_locked(self) -> int:
        joined = len(self._joined_by_player)
        return (joined // 2) + 1 if joined > 0 else 1

    def vote_skip(
        self, code: str, token: str, expected_index: int | None = None
    ) -> tuple[dict[str, Any] | None, str | None]:
        """Record a player's skip vote; advance immediately if strict majority is reached."""
        with self._lock:
            if not self._matches_room_locked(code):
                return None, "Invalid room code."
            voter = self._player_by_token.get(token)
            if not voter:
                return None, "You must join the room before voting."
            if not self._songs or self._current_index >= len(self._songs):
                return None, "The game has finished."
            if not self._round_revealed:
                return None, "You can only vote to skip after the reveal."

            # Ignore stale skip votes sent for a round that has already changed
            if expected_index is not None and expected_index != self._current_index:
                return {
                    "skipped": False,
                    "stale": True,
                    "skip_votes": len(self._skip_votes),
                    "skip_needed": self._skip_needed_locked(),
                }, None

            self._skip_votes.add(voter)
            needed = self._skip_needed_locked()
            count = len(self._skip_votes)

            if count >= needed:
                self._current_index += 1
                self._last_queued_index = -1
                self._reset_round_locked()
                return {
                    "skipped": True,
                    "skip_votes": count,
                    "skip_needed": needed,
                }, None

            self._bump_version_locked()
            return {
                "skipped": False,
                "skip_votes": count,
                "skip_needed": needed,
            }, None

    def get_host_round_state(self) -> dict[str, Any]:
        """Return multiplayer status for the host screen without leaking guesses before reveal."""
        with self._lock:
            self._check_auto_reveal_locked()
            song = self.get_current_song()
            finished = bool(self._game_started and self._songs and self._current_index >= len(self._songs))
            state: dict[str, Any] = {
                "room_code": self._room_code,
                "game_id": self._game_id,
                "state_version": self._state_version,
                "current_index": self._current_index,
                "finished": finished,
                "hide_scores": self._is_final_stretch_locked(),
                "guess_owner": self._guess_owner,
                "guess_song": self._guess_song,
                "joined_players": list(self._joined_by_player.keys()),
                "voted_players": self._completed_voters_locked(),
                "skip_votes": len(self._skip_votes),
                "skip_needed": self._skip_needed_locked(),
                "auto_reveal_enabled": self._auto_reveal_enabled,
                "reveal_remaining_s": self._reveal_remaining_locked(),
                "revealed": self._round_revealed,
                "round_results": (
                    self._format_round_results_locked() if self._round_revealed else []
                ),
                "round_points": (
                    self._round_points_by_player_locked() if self._round_revealed else {}
                ),
                "round_outcomes": (
                    self._round_outcomes_by_player_locked() if self._round_revealed else {}
                ),
            }
            if self._round_revealed and song is not None:
                state["revealed_song"] = {
                    "title": song.title,
                    "artist": song.artist,
                    "image": song.image,
                    "owner": song.player,
                }
            return state

    def get_player_state(self, code: str, token: str) -> tuple[dict[str, Any] | None, str | None]:
        """Return mobile player state for the lobby or the current round."""
        with self._lock:
            self._check_auto_reveal_locked()
            if not self._matches_room_locked(code):
                return None, "Room not found."

            if not (self._game_started and self._songs):
                for entry in self._lobby_players.values():
                    if entry.get("client_token") == token:
                        return {
                            "waiting": True,
                            "finished": False,
                            "state_version": self._state_version,
                            "room_code": self._room_code,
                            "me": entry["name"],
                            "source_label": entry["source_label"],
                            "lobby_players": self.get_lobby_players_public(),
                        }, None
                return None, "Session not found. Please join the lobby."

            voter = self._player_by_token.get(token)
            if not voter:
                return None, "Session not found. Please rejoin the room."

            hide_scores = self._is_final_stretch_locked()
            sorted_scores = sorted(
                self._scores.items(), key=lambda kv: kv[1], reverse=True
            )
            round_pts = self._round_points_by_player_locked() if self._round_revealed else {}
            round_outcomes = (
                self._round_outcomes_by_player_locked()
                if (self._round_revealed and self._songs and self._current_index < len(self._songs))
                else {}
            )
            if hide_scores:
                leaderboard = [
                    {
                        "player": name,
                        "score": None,
                        "round_points": 0,
                        **round_outcomes.get(name, {}),
                    }
                    for name in sorted(self._scores.keys(), key=str.lower)
                ]
            else:
                leaderboard = [
                    {
                        "player": name,
                        "score": pts,
                        "round_points": round_pts.get(name, 0),
                        **round_outcomes.get(name, {}),
                    }
                    for name, pts in sorted_scores
                ]

            if not self._songs or self._current_index >= len(self._songs):
                final_leaderboard = [
                    {
                        "player": name,
                        "score": pts,
                        "round_points": 0,
                    }
                    for name, pts in sorted_scores
                ]
                return {
                    "finished": True,
                    "game_id": self._game_id,
                    "state_version": self._state_version,
                    "room_code": self._room_code,
                    "me": voter,
                    "my_score": self._scores.get(voter, 0),
                    "can_replay": bool(self._raw_songs),
                    "leaderboard": final_leaderboard,
                    "stats": self._compute_game_stats_locked(),
                    "tracklist": self._build_played_tracklist_locked(),
                }, None

            song = self._songs[self._current_index]
            my_owner = self._owner_votes.get(voter)
            my_song = self._song_votes.get(voter)
            my_artist = self._artist_votes.get(voter)
            hide_song = self._guess_song and not self._round_revealed

            payload: dict[str, Any] = {
                "finished": False,
                "game_id": self._game_id,
                "state_version": self._state_version,
                "room_code": self._room_code,
                "me": voter,
                "my_score": None if hide_scores else self._scores.get(voter, 0),
                "hide_scores": hide_scores,
                "index": self._current_index + 1,
                "total": len(self._songs),
                "guess_owner": self._guess_owner,
                "guess_song": self._guess_song,
                "song_mode": self._song_mode,
                "has_song_choice": self._has_song_choice_locked(),
                "has_artist_choice": self._has_artist_choice_locked(),
                "title": None if hide_song else song.title,
                "artist": None if hide_song else song.artist,
                "image": None if hide_song else song.image,
                "players": list(self._players.keys()),
                "song_options": list(self._round_song_options),
                "artist_options": list(self._round_artist_options),
                "my_owner_vote": my_owner["guess"] if my_owner else None,
                "my_song_vote": my_song["guess"] if my_song else None,
                "my_artist_vote": my_artist["guess"] if my_artist else None,
                "revealed": self._round_revealed,
                "votes_count": len(self._completed_voters_locked()),
                "joined_count": len(self._joined_by_player),
                "skip_votes": len(self._skip_votes),
                "skip_needed": self._skip_needed_locked(),
                "my_skip_vote": voter in self._skip_votes,
                "auto_reveal_enabled": self._auto_reveal_enabled,
                "reveal_remaining_s": self._reveal_remaining_locked(),
                "reveal_deadline_epoch_ms": self._reveal_deadline_epoch_ms_locked(),
                "reveal_total_s": int(self._scoring_window_seconds),
                "leaderboard": leaderboard,
            }

            if self._round_revealed:
                owner_pts = my_owner["points"] if my_owner else 0
                song_pts = my_song["points"] if my_song else 0
                artist_pts = my_artist["points"] if my_artist else 0
                payload["owner"] = song.player
                payload["owners"] = list(song.owners)
                payload["uri"] = song.uri
                payload["duration_ms"] = song.duration_ms
                payload["round_elapsed_s"] = round(
                    max(0.0, self._clock() - self._round_started_at), 2
                )
                payload["expected_song_option"] = (
                    format_song_combined(song)
                    if self._song_mode == "both_combined"
                    else song.title
                )
                payload["my_owner_correct"] = bool(my_owner and my_owner["correct"])
                payload["my_owner_points"] = None if hide_scores else owner_pts
                payload["my_song_correct"] = bool(my_song and my_song["correct"])
                payload["my_song_points"] = None if hide_scores else song_pts
                payload["my_artist_correct"] = bool(my_artist and my_artist["correct"])
                payload["my_artist_points"] = None if hide_scores else artist_pts
                payload["my_points_earned"] = None if hide_scores else (owner_pts + song_pts + artist_pts)
                payload["my_correct"] = (owner_pts + song_pts + artist_pts) > 0
                payload["round_results"] = [] if hide_scores else self._format_round_results_locked()

            return payload, None
