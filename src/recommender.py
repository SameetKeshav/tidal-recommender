"""Core recommendation engine."""
import random
import logging
from collections import defaultdict

from src import db, lastfm, llm

logger = logging.getLogger(__name__)

SOURCE_WEIGHTS = {
    "favorite": 3.0,
    "history_monthly": 2.5,
    "history_yearly": 1.5,
    "history_alltime": 1.0,
    "daily_mix": 2.0,       # Tidal personalised daily mixes — high signal
    "artist_top": 0.5,
    "discovery": 0.2,
    "search": 0.3,
}

# BPM ranges that complement each mood
MOOD_BPM: dict[str, tuple[float, float]] = {
    "focus": (50, 125),
    "chill": (50, 105),
    "energized": (110, 200),
}

RECENT_PENALTY = 0.3  # Multiplier applied to tracks used in last N playlists


def build_scores(tracks: list[dict], recent_ids: set[str] | None = None) -> dict[str, dict]:
    scores: dict[str, dict] = {}
    for track in tracks:
        tid = track["id"]
        weight = SOURCE_WEIGHTS.get(track.get("source", ""), 0.3)
        popularity_bonus = track.get("popularity", 0) / 100.0 * 0.5

        if tid not in scores:
            scores[tid] = {"score": 0.0, "sources": []}

        scores[tid]["score"] += weight + popularity_bonus
        src = track.get("source")
        if src and src not in scores[tid]["sources"]:
            scores[tid]["sources"].append(src)

    for tid, data in scores.items():
        has_fav = "favorite" in data["sources"]
        has_history = any(s.startswith("history") for s in data["sources"])
        if has_fav and has_history:
            data["score"] *= 1.4

    if recent_ids:
        for tid in recent_ids:
            if tid in scores:
                scores[tid]["score"] *= RECENT_PENALTY

    return scores


def enrich_with_tags(tracks: list[dict]) -> list[dict]:
    if not lastfm._api_key():
        logger.info("No Last.fm API key — skipping tag enrichment")
        for t in tracks:
            t.setdefault("tags", [])
        return tracks

    for track in tracks:
        tags = lastfm.get_track_tags(track["artist"], track["title"])
        if not tags:
            tags = lastfm.get_artist_tags(track["artist"])
        track["tags"] = tags

    return tracks


def filter_by_mood(tracks: list[dict], mood: str | None) -> list[dict]:
    if not mood:
        return tracks

    def _passes(t: dict) -> bool:
        tag_ok = lastfm.tags_match_mood(t.get("tags", []), mood)
        bpm = t.get("bpm")
        bpm_range = MOOD_BPM.get(mood)
        # BPM only used when available; treat missing BPM as passing
        bpm_ok = (bpm is None) or (bpm_range is None) or (bpm_range[0] <= bpm <= bpm_range[1])
        # Tags are primary signal; BPM is a tiebreaker bonus, not a blocker
        return tag_ok or (bpm_ok and bpm is not None)

    filtered = [t for t in tracks if _passes(t)]
    if len(filtered) < 20:
        logger.info("Mood filter '%s' too aggressive (%d tracks), relaxing", mood, len(filtered))
        return tracks
    return filtered


def filter_explicit(tracks: list[dict], exclude_explicit: bool) -> list[dict]:
    if not exclude_explicit:
        return tracks
    return [t for t in tracks if not t.get("explicit", False)]


def _select_by_duration(tracks: list[dict], target_seconds: int) -> list[dict]:
    """Pick tracks greedily until target duration is met, with diversity."""
    artist_counts: dict[str, int] = defaultdict(int)
    max_per_artist = max(2, target_seconds // (210 * 5))
    selected = []
    total = 0

    for track in tracks:
        if total >= target_seconds:
            break
        artist = track.get("artist", "Unknown")
        if artist_counts[artist] >= max_per_artist:
            continue
        selected.append(track)
        artist_counts[artist] += 1
        total += track.get("duration_seconds", 210)

    # Fill remainder ignoring diversity if short
    if total < target_seconds * 0.8:
        for track in tracks:
            if track in selected:
                continue
            if total >= target_seconds:
                break
            selected.append(track)
            total += track.get("duration_seconds", 210)

    return selected


def _diversity_shuffle(tracks: list[dict], target: int) -> list[dict]:
    artist_counts: dict[str, int] = defaultdict(int)
    max_per_artist = max(2, target // 5)
    selected = []

    for track in tracks:
        artist = track.get("artist", "Unknown")
        if artist_counts[artist] >= max_per_artist:
            continue
        selected.append(track)
        artist_counts[artist] += 1
        if len(selected) >= target:
            break

    if len(selected) < target:
        remaining = [t for t in tracks if t not in selected]
        selected.extend(remaining[: target - len(selected)])

    return selected


def generate(
    all_tracks: list[dict],
    length_minutes: int = 60,
    mood: str | None = None,
    use_llm: bool = True,
    exclude_explicit: bool = False,
    blacklist: set[str] | None = None,
    recent_penalty: bool = True,
) -> list[dict]:
    """Generate a playlist from pre-fetched tracks.

    Args:
        all_tracks: Tracks from all sources (favorites, history, discovery, etc.)
        length_minutes: Target playlist length
        mood: Optional mood filter (focus | energized | chill)
        use_llm: Attempt LM Studio curation
        exclude_explicit: Filter out explicit tracks
        blacklist: Set of track IDs to always exclude
        recent_penalty: Deprioritize tracks used in last 3 playlists
    """
    if not all_tracks:
        return []

    target_seconds = length_minutes * 60

    # Apply blacklist
    bl = blacklist or db.blacklist_ids()
    tracks = [t for t in all_tracks if t["id"] not in bl]

    # Apply explicit filter
    tracks = filter_explicit(tracks, exclude_explicit)

    if not tracks:
        return []

    # Score with recent deduplication penalty
    recent_ids = db.get_recent_track_ids(3) if recent_penalty else set()
    scores = build_scores(tracks, recent_ids=recent_ids)
    db.upsert_scores(scores)

    # Merge scores, deduplicate
    tracks_with_scores: list[dict] = []
    seen: set[str] = set()
    for track in tracks:
        tid = track["id"]
        if tid in seen:
            continue
        seen.add(tid)
        t = dict(track)
        t["score"] = scores.get(tid, {}).get("score", 0.0)
        tracks_with_scores.append(t)

    tracks_with_scores.sort(key=lambda t: t["score"], reverse=True)

    # Enrich top candidates with tags
    candidates = tracks_with_scores[: min(200, len(tracks_with_scores))]
    enrich_with_tags(candidates)

    # Filter by mood (tags + BPM)
    candidates = filter_by_mood(candidates, mood)

    # Try LM Studio curation
    if use_llm and llm.is_available():
        logger.info("Using LM Studio for curation")
        approx_target = max(10, int(target_seconds / 210))
        selected_ids = llm.curate_playlist(candidates, target_count=approx_target, mood=mood)
        if selected_ids:
            id_to_track = {t["id"]: t for t in candidates}
            selected = [id_to_track[i] for i in selected_ids if i in id_to_track]
            if len(selected) >= max(5, approx_target // 2):
                return selected[:approx_target]
            logger.info("LM Studio returned too few valid tracks, falling back")

    # Algorithmic: select by actual duration
    logger.info(
        "Algorithmic selection (%d candidates → ~%d min)",
        len(candidates), length_minutes,
    )
    selected = _select_by_duration(candidates, target_seconds)

    if len(selected) > 10:
        top = selected[:5]
        rest = selected[5:]
        random.shuffle(rest)
        selected = top + rest

    return selected
