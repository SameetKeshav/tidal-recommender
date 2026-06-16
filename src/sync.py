"""Sync Tidal data into local cache, with optional discovery expansion."""
import logging
from src import tidal_client as tc, db, lastfm

logger = logging.getLogger(__name__)


def sync(session, expand_artists: bool = True, max_artist_tracks: int = 10) -> dict:
    """Pull all available data from Tidal and cache it locally."""
    all_tracks: list[dict] = []

    logger.info("Fetching favorite tracks...")
    favorites = tc.fetch_favorite_tracks(session, limit=500)
    logger.info("  %d favorite tracks", len(favorites))
    all_tracks.extend(favorites)

    logger.info("Fetching history mixes...")
    history_alltime = tc.fetch_history_mix(session, "alltime")
    history_monthly = tc.fetch_history_mix(session, "monthly")
    history_yearly = tc.fetch_history_mix(session, "yearly")
    logger.info(
        "  alltime: %d  monthly: %d  yearly: %d",
        len(history_alltime), len(history_monthly), len(history_yearly),
    )
    all_tracks.extend(history_alltime)
    all_tracks.extend(history_monthly)
    all_tracks.extend(history_yearly)

    # Fall back to daily mixes when history mixes aren't available
    # (happens when account lacks sufficient listening history)
    daily_mix_tracks: list[dict] = []
    if not (history_alltime or history_monthly or history_yearly):
        logger.info("No history mixes found — fetching personalised daily mixes instead...")
        daily_mix_tracks = tc.fetch_daily_mixes(session, max_mixes=4)
        logger.info("  daily mixes: %d tracks", len(daily_mix_tracks))
        all_tracks.extend(daily_mix_tracks)

    if expand_artists:
        logger.info("Fetching top tracks for favorite artists...")
        favorite_artists = tc.fetch_favorite_artists(session)
        logger.info("  %d favorite artists", len(favorite_artists))
        for artist in favorite_artists[:30]:
            artist_tracks = tc.fetch_artist_top_tracks(
                session, artist["id"], limit=max_artist_tracks
            )
            all_tracks.extend(artist_tracks)

    db.upsert_tracks(all_tracks)
    db.log_sync(
        favorites_count=len(favorites),
        history_alltime=len(history_alltime),
        history_monthly=len(history_monthly),
    )

    return {
        "favorites": len(favorites),
        "history_alltime": len(history_alltime),
        "history_monthly": len(history_monthly),
        "history_yearly": len(history_yearly),
        "daily_mixes": len(daily_mix_tracks),
        "total_cached": len(all_tracks),
    }


def discover(
    session,
    n_similar_per_artist: int = 5,
    tracks_per_similar: int = 8,
    max_known_artists: int = 20,
) -> dict:
    """Expand discovery: find similar artists via Last.fm → fetch their Tidal top tracks.

    Returns summary of discovery tracks added.
    """
    if not lastfm._api_key():
        logger.warning("Discovery requires LASTFM_API_KEY — skipping")
        return {"discovery_artists": 0, "discovery_tracks": 0}

    known_artists = tc.fetch_favorite_artists(session)[:max_known_artists]
    logger.info("Discovering similar artists for %d known artists...", len(known_artists))

    discovered_artist_names: set[str] = {a["name"].lower() for a in known_artists}
    new_artists: list[str] = []

    for artist in known_artists:
        similar = lastfm.get_similar_artists(artist["name"], limit=n_similar_per_artist)
        for name in similar:
            if name.lower() not in discovered_artist_names:
                discovered_artist_names.add(name.lower())
                new_artists.append(name)

    logger.info("  Found %d new artists to explore", len(new_artists))

    discovery_tracks: list[dict] = []
    for artist_name in new_artists[:40]:
        tracks = tc.search_artist_tracks(session, artist_name, limit=tracks_per_similar)
        discovery_tracks.extend(tracks)

    if discovery_tracks:
        db.upsert_tracks(discovery_tracks)
        logger.info("  Added %d discovery tracks to cache", len(discovery_tracks))

    return {
        "discovery_artists": len(new_artists),
        "discovery_tracks": len(discovery_tracks),
    }


def get_all_tracks_for_recommendation(session=None) -> list[dict]:
    tracks = db.get_all_scored_tracks()
    if tracks:
        return tracks
    if session is None:
        return []
    logger.info("Cache empty, running sync first...")
    sync(session)
    return db.get_all_scored_tracks()
