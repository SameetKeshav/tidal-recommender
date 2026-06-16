"""Last.fm API — tag enrichment and similar artist discovery."""
import os
import time
import requests
from src.db import cache_lastfm_tags, get_cached_lastfm_tags

BASE_URL = "http://ws.audioscrobbler.com/2.0/"
_last_request_time = 0.0
_MIN_INTERVAL = 0.25


def _api_key() -> str | None:
    return os.getenv("LASTFM_API_KEY")


def _get(method: str, params: dict) -> dict | None:
    global _last_request_time
    key = _api_key()
    if not key:
        return None
    elapsed = time.time() - _last_request_time
    if elapsed < _MIN_INTERVAL:
        time.sleep(_MIN_INTERVAL - elapsed)
    _last_request_time = time.time()
    try:
        resp = requests.get(
            BASE_URL,
            params={"method": method, "api_key": key, "format": "json", **params},
            timeout=10,
        )
        resp.raise_for_status()
        data = resp.json()
        if "error" in data:
            return None
        return data
    except Exception:
        return None


def get_track_tags(artist: str, title: str) -> list[str]:
    cache_key = f"track_tags::{artist.lower()}::{title.lower()}"
    cached = get_cached_lastfm_tags(cache_key)
    if cached is not None:
        return cached

    data = _get("track.getTopTags", {"artist": artist, "track": title})
    if not data:
        return []

    try:
        tags_raw = data.get("toptags", {}).get("tag", [])
        tags = [t["name"].lower() for t in tags_raw if int(t.get("count", 0)) >= 20]
    except (KeyError, TypeError, ValueError):
        tags = []

    cache_lastfm_tags(cache_key, tags)
    return tags


def get_artist_tags(artist: str) -> list[str]:
    cache_key = f"artist_tags::{artist.lower()}"
    cached = get_cached_lastfm_tags(cache_key)
    if cached is not None:
        return cached

    data = _get("artist.getTopTags", {"artist": artist})
    if not data:
        return []

    try:
        tags_raw = data.get("toptags", {}).get("tag", [])
        tags = [t["name"].lower() for t in tags_raw]
    except (KeyError, TypeError):
        tags = []

    cache_lastfm_tags(cache_key, tags)
    return tags


def get_similar_artists(artist: str, limit: int = 10) -> list[str]:
    data = _get("artist.getSimilar", {"artist": artist, "limit": limit})
    if not data:
        return []
    try:
        similar = data.get("similarartists", {}).get("artist", [])
        return [a["name"] for a in similar if float(a.get("match", 0)) > 0.3]
    except (KeyError, TypeError, ValueError):
        return []


# Mood → relevant Last.fm tags mapping
MOOD_TAGS: dict[str, set[str]] = {
    "focus": {
        "instrumental", "ambient", "lo-fi", "lo fi", "lofi", "classical",
        "post-rock", "electronic", "chillout", "chill", "downtempo",
        "study", "concentration", "jazz", "piano", "acoustic",
    },
    "energized": {
        "electronic", "dance", "edm", "upbeat", "energetic", "indie",
        "rock", "pop", "house", "techno", "drum and bass", "hip-hop",
        "hiphop", "rap", "funk", "soul",
    },
    "chill": {
        "chill", "chillout", "lo-fi", "lo fi", "lofi", "ambient",
        "acoustic", "indie pop", "folk", "bedroom pop", "sad",
        "relaxing", "mellow", "slow",
    },
}


def tags_match_mood(tags: list[str], mood: str) -> bool:
    if not mood or mood not in MOOD_TAGS:
        return True
    tag_set = {t.lower() for t in tags}
    return bool(tag_set & MOOD_TAGS[mood])
