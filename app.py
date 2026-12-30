from flask import Flask, render_template, request, redirect, url_for, jsonify
import spotipy
from spotipy.oauth2 import SpotifyOAuth
from dotenv import load_dotenv
import random
import os
import json

load_dotenv()

app = Flask(__name__)
app.secret_key = os.urandom(24)
PLAYERS_FILE = "players.json"

# Initialize Spotify Client
# We use a global client for this local single-user application
sp = spotipy.Spotify(
    auth_manager=SpotifyOAuth(
        scope="user-modify-playback-state user-read-playback-state",
        redirect_uri="http://localhost:8888/callback",
        open_browser=True
    )
)

# Global Game State
GAME_STATE = {
    "songs": [],
    "current_index": 0,
    "players": {},
    "scores": {},
    "last_queued_index": -1
}

def load_players_from_file():
    if os.path.exists(PLAYERS_FILE):
        try:
            with open(PLAYERS_FILE, 'r') as f:
                return json.load(f)
        except:
            return {}
    return {}

def save_players_to_file(players):
    with open(PLAYERS_FILE, 'w') as f:
        json.dump(players, f, indent=4)

@app.route('/')
def index():
    saved_players = load_players_from_file()
    return render_template('index.html', players=saved_players)

@app.route('/setup', methods=['POST'])
def setup():
    players_input = request.form.getlist('player_name')
    links_input = request.form.getlist('playlist_link')
    
    GAME_STATE["players"] = {}
    GAME_STATE["songs"] = []
    GAME_STATE["current_index"] = 0
    GAME_STATE["last_queued_index"] = -1
    
    # Process inputs
    for name, link in zip(players_input, links_input):
        name = name.strip()
        link = link.strip()
        if name and link:
            GAME_STATE["players"][name] = link
            GAME_STATE["scores"][name] = 0

    save_players_to_file(GAME_STATE["players"])

    # Fetch songs
    all_songs = []
    for player, link in GAME_STATE["players"].items():
        try:
            playlist = sp.playlist_items(link, additional_types=["track"])
            for item in playlist["items"]:
                track = item["track"]
                if track:
                    all_songs.append({
                        "player": player,
                        "title": track["name"],
                        "artist": track["artists"][0]["name"],
                        "uri": track["uri"],
                        "image": track["album"]["images"][0]["url"] if track["album"]["images"] else None,
                        "duration_ms": track["duration_ms"]
                    })
        except Exception as e:
            print(f"Error loading playlist for {player}: {e}")
            # In a real app, we might want to flash a message to the user

    random.shuffle(all_songs)
    GAME_STATE["songs"] = all_songs
    
    return redirect(url_for('game'))

@app.route('/game')
def game():
    if not GAME_STATE["songs"]:
        return redirect(url_for('index'))
    return render_template('game.html', players=list(GAME_STATE["players"].keys()))

@app.route('/api/current')
def api_current():
    if not GAME_STATE["songs"] or GAME_STATE["current_index"] >= len(GAME_STATE["songs"]):
        return jsonify({"finished": True})
    
    song = GAME_STATE["songs"][GAME_STATE["current_index"]]
    
    next_uri = None
    if GAME_STATE["current_index"] + 1 < len(GAME_STATE["songs"]):
        next_uri = GAME_STATE["songs"][GAME_STATE["current_index"] + 1]["uri"]

    return jsonify({
        "finished": False,
        "title": song["title"],
        "artist": song["artist"],
        "image": song["image"],
        "player": song["player"], # This will be hidden by frontend initially
        "duration_ms": song["duration_ms"],
        "uri": song["uri"],
        "next_uri": next_uri,
        "index": GAME_STATE["current_index"] + 1,
        "internal_index": GAME_STATE["current_index"],
        "total": len(GAME_STATE["songs"])
    })

@app.route('/api/play', methods=['POST'])
def api_play():
    if not GAME_STATE["songs"] or GAME_STATE["current_index"] >= len(GAME_STATE["songs"]):
        return jsonify({"error": "No song to play"}), 400
    
    # Prevent duplicate queueing if we already handled this index
    # But allow if we are resuming or if it's a forced play
    # Actually, we should only skip the queueing part if we already did it.
    # But start_playback resets the queue, so we should track that too.
    
    song = GAME_STATE["songs"][GAME_STATE["current_index"]]
    
    # Determine next song URI
    next_song_uri = None
    if GAME_STATE["current_index"] + 1 < len(GAME_STATE["songs"]):
        next_song_uri = GAME_STATE["songs"][GAME_STATE["current_index"] + 1]["uri"]

    try:
        # Check if already playing the correct song
        current_playback = sp.current_playback()
        if current_playback and current_playback.get('item') and current_playback['item']['uri'] == song["uri"]:
            if not current_playback['is_playing']:
                # Resume playback
                sp.start_playback()
                return jsonify({"status": "resumed"})
            else:
                # Already playing
                # Only add to queue if we haven't done so for this index
                if GAME_STATE["last_queued_index"] != GAME_STATE["current_index"]:
                    if next_song_uri:
                        sp.add_to_queue(next_song_uri)
                    GAME_STATE["last_queued_index"] = GAME_STATE["current_index"]
                    return jsonify({"status": "playing (continued, queued next)"})
                else:
                    return jsonify({"status": "playing (continued)"})

        # Not playing or different song, start fresh
        uris = [song["uri"]]
        if next_song_uri:
            uris.append(next_song_uri)
            
        sp.start_playback(uris=uris)
        GAME_STATE["last_queued_index"] = GAME_STATE["current_index"]
        return jsonify({"status": "playing"})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route('/api/pause', methods=['POST'])
def api_pause():
    try:
        sp.pause_playback()
        return jsonify({"status": "paused"})
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route('/api/next', methods=['POST'])
def api_next():
    GAME_STATE["current_index"] += 1
    return api_current()

@app.route('/api/jump', methods=['POST'])
def api_jump():
    data = request.json
    new_index = data.get('index')
    if new_index is not None and isinstance(new_index, int):
        if 0 <= new_index < len(GAME_STATE["songs"]):
            GAME_STATE["current_index"] = new_index
            # Update last_queued_index so we don't re-queue the current song
            # But we want to ensure the NEXT song is queued eventually.
            # If we jump, we assume the song at new_index is playing.
            GAME_STATE["last_queued_index"] = new_index
    return api_current()

@app.route('/api/status')
def api_status():
    try:
        playback = sp.current_playback()
        if not playback:
            return jsonify({
                "is_playing": False, 
                "progress_ms": 0, 
                "duration_ms": 0, 
                "uri": None,
                "scores": GAME_STATE["scores"],
                "playing_index": -1
            })
        
        current_uri = playback['item']['uri'] if playback['item'] else None
        playing_index = -1
        
        if current_uri and GAME_STATE["songs"]:
            # Try to find the index of the current song
            # First check if the current_index song matches (most likely)
            current_idx = GAME_STATE["current_index"]
            if 0 <= current_idx < len(GAME_STATE["songs"]) and GAME_STATE["songs"][current_idx]["uri"] == current_uri:
                playing_index = current_idx
            else:
                # Search for the song in the playlist
                # Prefer the one closest to current_index
                matching_indices = [i for i, s in enumerate(GAME_STATE["songs"]) if s["uri"] == current_uri]
                if matching_indices:
                    playing_index = min(matching_indices, key=lambda x: abs(x - current_idx))

        return jsonify({
            "is_playing": playback['is_playing'],
            "progress_ms": playback['progress_ms'],
            "duration_ms": playback['item']['duration_ms'] if playback['item'] else 0,
            "uri": current_uri,
            "scores": GAME_STATE["scores"],
            "playing_index": playing_index
        })
    except Exception as e:
        return jsonify({"error": str(e)}), 500

@app.route('/api/score', methods=['POST'])
def api_score():
    data = request.json
    player = data.get('player')
    delta = data.get('delta', 1)
    if player in GAME_STATE["scores"]:
        GAME_STATE["scores"][player] += delta
    return jsonify(GAME_STATE["scores"])
if __name__ == '__main__':
    app.run(debug=True, port=5001)
