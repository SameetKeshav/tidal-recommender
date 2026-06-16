"""Tidal API wrapper — auth, data fetching, playlist management."""
import logging
import tidalapi
from pathlib import Path

logger = logging.getLogger(__name__)
SESSION_FILE = Path(__file__).parent.parent / "data" / "tidal-session.json"


def _session_file() -> Path:
    SESSION_FILE.parent.mkdir(exist_ok=True)
    return SESSION_FILE


def get_session(force_reauth: bool = False) -> tidalapi.Session:
    session = tidalapi.Session()
    sf = _session_file()
    if force_reauth and sf.exists():
        sf.unlink()
    session.login_session_file(sf, do_pkce=False)
    if not session.check_login():
        raise RuntimeError("Tidal authentication failed")
    return session


def _track_to_dict(track, source: str) -> dict:
    artist = track.artist.name if track.artist else "Unknown"
    artist_id = str(track.artist.id) if track.artist else None
    album = track.album.name if track.album else None
    bpm = getattr(track, "bpm", None)
    explicit = bool(getattr(track, "explicit", False))
    return {
        "id": str(track.id),
        "title": track.name,
        "artist": artist,
        "artist_id": artist_id,
        "album": album,
        "duration_seconds": int(track.duration) if track.duration else 0,
        "popularity": float(track.popularity) if track.popularity else 0.0,
        "bpm": float(bpm) if bpm else None,
        "explicit": explicit,
        "source": source,
    }


def fetch_favorite_tracks(session: tidalapi.Session, limit: int = 500) -> list[dict]:
    tracks = []
    offset = 0
    batch = 100
    while True:
        batch_tracks = session.user.favorites.tracks(limit=batch, offset=offset)
        if not batch_tracks:
            break
        tracks.extend(_track_to_dict(t, "favorite") for t in batch_tracks)
        if len(batch_tracks) < batch or len(tracks) >= limit:
            break
        offset += batch
    return tracks[:limit]


def _get_all_mixes(session: tidalapi.Session) -> list:
    """Return flat list of Mix objects from the mixes Page (or list in tests)."""
    try:
        result = session.mixes()
        # Real API returns a Page object with categories
        if hasattr(result, "categories"):
            mixes = []
            for category in result.categories:
                items = getattr(category, "items", None)
                if items:
                    mixes.extend(items)
            return mixes
        # Fallback: result is already a list (test mocks)
        return list(result)
    except Exception:
        return []


def fetch_history_mix(session: tidalapi.Session, mix_type_name: str) -> list[dict]:
    from tidalapi.mix import MixType
    type_map = {
        "alltime": MixType.history_alltime,
        "monthly": MixType.history_monthly,
        "yearly": MixType.history_yearly,
    }
    target_type = type_map.get(mix_type_name)
    if target_type is None:
        return []
    for mix in _get_all_mixes(session):
        try:
            if mix.mix_type == target_type:
                items = mix.items()
                return [
                    _track_to_dict(item, f"history_{mix_type_name}")
                    for item in items
                    if hasattr(item, "name")
                ]
        except Exception:
            continue
    return []


def fetch_daily_mixes(session: tidalapi.Session, max_mixes: int = 4) -> list[dict]:
    """Fetch tracks from personalised daily mixes (My Mix 1–N).

    Used when history mixes aren't available — daily mixes reflect current taste.
    """
    from tidalapi.mix import MixType
    tracks: list[dict] = []
    count = 0
    for mix in _get_all_mixes(session):
        if count >= max_mixes:
            break
        try:
            if mix.mix_type == MixType.daily:
                items = mix.items()
                tracks.extend(
                    _track_to_dict(item, "daily_mix")
                    for item in items
                    if hasattr(item, "name")
                )
                count += 1
        except Exception:
            continue
    return tracks


def fetch_favorite_artists(session: tidalapi.Session) -> list[dict]:
    try:
        artists = session.user.favorites.artists(limit=100)
        return [{"id": str(a.id), "name": a.name} for a in artists]
    except Exception:
        return []


def fetch_artist_top_tracks(session: tidalapi.Session, artist_id: str, limit: int = 20) -> list[dict]:
    try:
        artist = session.artist(int(artist_id))
        tracks = artist.get_top_tracks(limit=limit)
        return [_track_to_dict(t, "artist_top") for t in tracks]
    except Exception:
        return []


def search_artist_tracks(session: tidalapi.Session, artist_name: str, limit: int = 10) -> list[dict]:
    """Search Tidal for top tracks by an artist name (used for discovery)."""
    try:
        results = session.search(artist_name, models=[tidalapi.Artist], limit=3)
        artists = results.get("artists", [])
        if not artists:
            return []
        artist = artists[0]
        tracks = artist.get_top_tracks(limit=limit)
        return [_track_to_dict(t, "discovery") for t in tracks]
    except Exception:
        return []


def search_tracks(session: tidalapi.Session, query: str, limit: int = 20) -> list[dict]:
    try:
        results = session.search(query, models=[tidalapi.Track], limit=limit)
        return [_track_to_dict(t, "search") for t in results.get("tracks", [])]
    except Exception:
        return []


# ── Playlist management ────────────────────────────────────────────────────────

def create_playlist(
    session: tidalapi.Session,
    name: str,
    description: str = "",
    track_ids: list[str] | None = None,
) -> tidalapi.UserPlaylist:
    playlist = session.user.create_playlist(name, description)
    if track_ids:
        playlist.add(track_ids, allow_duplicates=False)
    return playlist


def find_user_playlist_by_id(session: tidalapi.Session, playlist_id: str) -> tidalapi.UserPlaylist | None:
    """Fetch an existing user playlist by its Tidal ID."""
    try:
        playlist = session.playlist(playlist_id)
        return playlist
    except Exception:
        return None


def replace_playlist_tracks(
    playlist: tidalapi.UserPlaylist,
    track_ids: list[str],
) -> None:
    """Clear a playlist and refill it with new track IDs."""
    playlist.clear()
    if track_ids:
        playlist.add(track_ids, allow_duplicates=False)


def archive_current_tracks(
    session: tidalapi.Session,
    current_track_ids: list[str],
    archive_playlist_name: str,
) -> tidalapi.UserPlaylist:
    """Append current tracks to an archive playlist (create it if needed)."""
    from src.db import get_managed_playlist_id, set_managed_playlist

    archive_id = get_managed_playlist_id(archive_playlist_name)
    archive_playlist = None
    if archive_id:
        archive_playlist = find_user_playlist_by_id(session, archive_id)

    if archive_playlist is None:
        logger.info("Creating archive playlist: %s", archive_playlist_name)
        archive_playlist = session.user.create_playlist(
            archive_playlist_name,
            "Archive of past work playlist tracks",
        )
        set_managed_playlist(archive_playlist_name, str(archive_playlist.id))

    if current_track_ids:
        archive_playlist.add(current_track_ids, allow_duplicates=False)

    return archive_playlist


def get_user_info(session: tidalapi.Session) -> dict:
    user = session.user
    return {
        "id": str(user.id),
        "username": getattr(user, "username", ""),
        "first_name": getattr(user, "first_name", ""),
        "last_name": getattr(user, "last_name", ""),
        "email": getattr(user, "email", ""),
        "country_code": getattr(session, "country_code", ""),
    }
