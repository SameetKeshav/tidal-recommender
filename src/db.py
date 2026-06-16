"""SQLite cache for Tidal data and enrichment results."""
import sqlite3
import json
from pathlib import Path
from datetime import datetime, UTC

DB_PATH = Path(__file__).parent.parent / "data" / "cache.db"


def get_conn() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def _migrate(conn: sqlite3.Connection) -> None:
    """Add columns that didn't exist in earlier versions."""
    existing = {r[1] for r in conn.execute("PRAGMA table_info(tracks)").fetchall()}
    for col, typedef in [("bpm", "REAL"), ("explicit", "INTEGER DEFAULT 0")]:
        if col not in existing:
            conn.execute(f"ALTER TABLE tracks ADD COLUMN {col} {typedef}")


def init_db() -> None:
    with get_conn() as conn:
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS tracks (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                artist TEXT NOT NULL,
                artist_id TEXT,
                album TEXT,
                duration_seconds INTEGER,
                popularity REAL,
                bpm REAL,
                explicit INTEGER DEFAULT 0,
                source TEXT,
                synced_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS track_scores (
                track_id TEXT PRIMARY KEY,
                score REAL NOT NULL DEFAULT 0,
                sources TEXT,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS lastfm_tags (
                cache_key TEXT PRIMARY KEY,
                tags TEXT NOT NULL,
                fetched_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS playlists_generated (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                tidal_playlist_id TEXT,
                name TEXT NOT NULL,
                mood TEXT,
                track_count INTEGER,
                duration_minutes REAL,
                created_at TEXT NOT NULL,
                track_ids TEXT
            );

            CREATE TABLE IF NOT EXISTS sync_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                synced_at TEXT NOT NULL,
                favorites_count INTEGER,
                history_alltime_count INTEGER,
                history_monthly_count INTEGER
            );

            CREATE TABLE IF NOT EXISTS blacklist (
                track_id TEXT PRIMARY KEY,
                artist TEXT NOT NULL,
                title TEXT NOT NULL,
                reason TEXT,
                added_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS managed_playlists (
                name TEXT PRIMARY KEY,
                tidal_playlist_id TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
        """)
        _migrate(conn)


def upsert_tracks(tracks: list[dict]) -> None:
    now = datetime.now(UTC).isoformat()
    with get_conn() as conn:
        conn.executemany(
            """INSERT OR REPLACE INTO tracks
               (id, title, artist, artist_id, album, duration_seconds, popularity,
                bpm, explicit, source, synced_at)
               VALUES (:id, :title, :artist, :artist_id, :album, :duration_seconds,
                       :popularity, :bpm, :explicit, :source, :synced_at)""",
            [{**t, "synced_at": now, "bpm": t.get("bpm"), "explicit": int(t.get("explicit", False))}
             for t in tracks],
        )


def upsert_scores(scores: dict[str, dict]) -> None:
    now = datetime.now(UTC).isoformat()
    with get_conn() as conn:
        conn.executemany(
            """INSERT OR REPLACE INTO track_scores (track_id, score, sources, updated_at)
               VALUES (?, ?, ?, ?)""",
            [(tid, s["score"], json.dumps(s.get("sources", [])), now) for tid, s in scores.items()],
        )


def get_all_tracks() -> list[dict]:
    """Return all synced tracks without requiring scores (used by generate on first run)."""
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM tracks ORDER BY popularity DESC").fetchall()
    return [dict(r) for r in rows]


def get_all_scored_tracks(min_score: float = 0) -> list[dict]:
    with get_conn() as conn:
        rows = conn.execute(
            """SELECT t.*, ts.score, ts.sources
               FROM tracks t
               JOIN track_scores ts ON t.id = ts.track_id
               WHERE ts.score >= ?
               ORDER BY ts.score DESC""",
            (min_score,),
        ).fetchall()
    return [dict(r) for r in rows]


def cache_lastfm_tags(cache_key: str, tags: list[str]) -> None:
    with get_conn() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO lastfm_tags (cache_key, tags, fetched_at) VALUES (?, ?, ?)",
            (cache_key, json.dumps(tags), datetime.now(UTC).isoformat()),
        )


def get_cached_lastfm_tags(cache_key: str, max_age_hours: int = 72) -> list[str] | None:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT tags, fetched_at FROM lastfm_tags WHERE cache_key = ?", (cache_key,)
        ).fetchone()
    if not row:
        return None
    fetched = datetime.fromisoformat(row["fetched_at"])
    if fetched.tzinfo is None:
        fetched = fetched.replace(tzinfo=UTC)
    age_hours = (datetime.now(UTC) - fetched).total_seconds() / 3600
    if age_hours > max_age_hours:
        return None
    return json.loads(row["tags"])


def log_sync(favorites_count: int, history_alltime: int, history_monthly: int) -> None:
    with get_conn() as conn:
        conn.execute(
            """INSERT INTO sync_log (synced_at, favorites_count, history_alltime_count, history_monthly_count)
               VALUES (?, ?, ?, ?)""",
            (datetime.now(UTC).isoformat(), favorites_count, history_alltime, history_monthly),
        )


def log_generated_playlist(
    name: str, tidal_id: str | None, mood: str | None, tracks: list[dict]
) -> None:
    duration = sum(t.get("duration_seconds", 0) for t in tracks) / 60
    with get_conn() as conn:
        conn.execute(
            """INSERT INTO playlists_generated
               (tidal_playlist_id, name, mood, track_count, duration_minutes, created_at, track_ids)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (
                tidal_id,
                name,
                mood,
                len(tracks),
                round(duration, 1),
                datetime.now(UTC).isoformat(),
                json.dumps([t["id"] for t in tracks]),
            ),
        )


def get_generated_playlists(limit: int = 20) -> list[dict]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM playlists_generated ORDER BY created_at DESC LIMIT ?", (limit,)
        ).fetchall()
    return [dict(r) for r in rows]


def get_last_sync() -> dict | None:
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM sync_log ORDER BY synced_at DESC LIMIT 1").fetchone()
    return dict(row) if row else None


def get_recent_track_ids(n_playlists: int = 3) -> set[str]:
    """Return track IDs that appeared in the last n_playlists generated."""
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT track_ids FROM playlists_generated ORDER BY created_at DESC LIMIT ?",
            (n_playlists,),
        ).fetchall()
    ids: set[str] = set()
    for row in rows:
        try:
            ids.update(json.loads(row["track_ids"]))
        except (json.JSONDecodeError, TypeError):
            pass
    return ids


# ── Blacklist ──────────────────────────────────────────────────────────────────

def blacklist_add(track_id: str, artist: str, title: str, reason: str = "") -> None:
    with get_conn() as conn:
        conn.execute(
            """INSERT OR REPLACE INTO blacklist (track_id, artist, title, reason, added_at)
               VALUES (?, ?, ?, ?, ?)""",
            (track_id, artist, title, reason, datetime.now(UTC).isoformat()),
        )


def blacklist_remove(track_id: str) -> bool:
    with get_conn() as conn:
        cur = conn.execute("DELETE FROM blacklist WHERE track_id = ?", (track_id,))
    return cur.rowcount > 0


def blacklist_get_all() -> list[dict]:
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM blacklist ORDER BY added_at DESC"
        ).fetchall()
    return [dict(r) for r in rows]


def blacklist_ids() -> set[str]:
    with get_conn() as conn:
        rows = conn.execute("SELECT track_id FROM blacklist").fetchall()
    return {r["track_id"] for r in rows}


# ── Managed playlists (replace mode) ──────────────────────────────────────────

def set_managed_playlist(name: str, tidal_playlist_id: str) -> None:
    with get_conn() as conn:
        conn.execute(
            """INSERT OR REPLACE INTO managed_playlists (name, tidal_playlist_id, updated_at)
               VALUES (?, ?, ?)""",
            (name, tidal_playlist_id, datetime.now(UTC).isoformat()),
        )


def get_managed_playlist_id(name: str) -> str | None:
    with get_conn() as conn:
        row = conn.execute(
            "SELECT tidal_playlist_id FROM managed_playlists WHERE name = ?", (name,)
        ).fetchone()
    return row["tidal_playlist_id"] if row else None
