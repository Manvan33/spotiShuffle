import random
import time
import spotipy
from spotipy.oauth2 import SpotifyOAuth

from dotenv import load_dotenv

load_dotenv()

sp = spotipy.Spotify(
    auth_manager=SpotifyOAuth(
        scope="user-modify-playback-state user-read-playback-state",
        redirect_uri="http://127.0.0.1:8888/callback",
    )
)

players = {}

print("Enter players (leave name empty to start):")
while True:
    name = input("Player name: ").strip()
    if not name:
        break
    link = input("Playlist link: ").strip()
    players[name] = link

songs = []

for player, link in players.items():
    try:
        playlist = sp.playlist_items(link, additional_types=["track"])
    except spotipy.exceptions.SpotifyException as e:
        print(f"Error loading playlist for {player} ({link}): {e}")
        continue

    for item in playlist["items"]:
        track = item["track"]
        if track:
            songs.append({
                "player": player,
                "title": track["name"],
                "artist": track["artists"][0]["name"],
                "uri": track["uri"]
            })

random.shuffle(songs)

print("\nStarting game...\n")
# print how many songs are loaded
print(f"Loaded {len(songs)} songs from {len(players)} players.\n")
for s in songs:
    print(f"Now playing: {s['title']} – {s['artist']}")
    print(f"Added by: {s['player']}\n")
    try:
        sp.start_playback(uris=[s["uri"]])
        time.sleep(30)
        sp.pause_playback()
    except spotipy.exceptions.SpotifyException as e:
        print(f"Playback error: {e}")
        print("Make sure Spotify is active on a device.")
