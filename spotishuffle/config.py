"""Centralized configuration for SpotiShuffle."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Config:
    """Application configuration loaded from environment variables."""

    spotify_scope: str = "user-modify-playback-state user-read-playback-state"
    spotify_redirect_uri: str = os.getenv(
        "SPOTIPY_REDIRECT_URI", "http://127.0.0.1:8888/callback"
    )
    players_file: Path = Path(os.getenv("SPOTISHUFFLE_PLAYERS_FILE", str(BASE_DIR / "players.json")))
    host: str = os.getenv("SPOTISHUFFLE_HOST", "127.0.0.1")
    port: int = int(os.getenv("SPOTISHUFFLE_PORT", "5001"))
    debug: bool = os.getenv("SPOTISHUFFLE_DEBUG", "false").lower() in {"1", "true", "yes"}
    secret_key: str = os.getenv("FLASK_SECRET_KEY") or os.urandom(24).hex()
    auto_reveal_seconds: int = int(os.getenv("SPOTISHUFFLE_AUTO_REVEAL_SECONDS", "30"))
