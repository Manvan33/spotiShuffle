"""Command-line mode for SpotiShuffle."""

from __future__ import annotations

import random
import time

from spotipy.exceptions import SpotifyException

from spotishuffle.config import Config
from spotishuffle.spotify_client import Song, SpotifyService


def main() -> None:
    """Interactive CLI blind-test loop reusing SpotifyService."""
    cfg = Config()
    sp = SpotifyService(cfg)

    players: dict[str, str] = {}
    print("Enter players (leave name empty to start):")
    while True:
        name = input("Player name: ").strip()
        if not name:
            break
        link = input("Playlist link: ").strip()
        if link:
            players[name] = link

    if not players:
        print("No players entered. Exiting.")
        return

    songs: list[Song] = []
    for player, link in players.items():
        try:
            loaded = sp.fetch_playlist_songs(player, link)
            songs.extend(loaded)
        except SpotifyException as exc:
            print(f"Error loading playlist for {player} ({link}): {exc}")

    if not songs:
        print("No playable songs loaded. Exiting.")
        return

    random.shuffle(songs)
    print(f"\nStarting game... Loaded {len(songs)} songs from {len(players)} players.\n")

    for song in songs:
        print(f"Now playing: {song.title} – {song.artist}")
        print(f"Added by: {song.player}\n")
        try:
            sp.start_playback(uris=[song.uri])
            time.sleep(cfg.auto_reveal_seconds)
            sp.pause_playback()
        except SpotifyException as exc:
            print(f"Playback error: {exc}")
            print("Make sure Spotify is active on a device.")
