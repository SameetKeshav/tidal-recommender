"""Tests for src/db.py — all operations run against a temp in-memory DB."""
import json
import pytest
import sqlite3
from pathlib import Path
from unittest.mock import patch


def _make_in_memory_conn():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    return conn


@pytest.fixture(autouse=True)
def patch_db_conn(tmp_path):
    """Redirect all DB calls to a temp file so tests are isolated."""
    db_path = tmp_path / "test.db"
    with patch("src.db.DB_PATH", db_path):
        import src.db as db
        db.init_db()
        yield db


def make_track(id="1", title="Song", artist="Artist", source="favorite", duration=200, popularity=80.0):
    return {
        "id": id,
        "title": title,
        "artist": artist,
        "artist_id": f"a{id}",
        "album": "Album",
        "duration_seconds": duration,
        "popularity": popularity,
        "source": source,
    }


class TestUpsertTracks:
    def test_insert_single(self, patch_db_conn):
        db = patch_db_conn
        db.upsert_tracks([make_track("1")])
        with db.get_conn() as conn:
            rows = conn.execute("SELECT * FROM tracks").fetchall()
        assert len(rows) == 1
        assert rows[0]["id"] == "1"
        assert rows[0]["title"] == "Song"

    def test_upsert_replaces_on_same_id(self, patch_db_conn):
        db = patch_db_conn
        db.upsert_tracks([make_track("1", title="Old")])
        db.upsert_tracks([make_track("1", title="New")])
        with db.get_conn() as conn:
            rows = conn.execute("SELECT * FROM tracks").fetchall()
        assert len(rows) == 1
        assert rows[0]["title"] == "New"

    def test_insert_multiple(self, patch_db_conn):
        db = patch_db_conn
        tracks = [make_track(str(i)) for i in range(5)]
        db.upsert_tracks(tracks)
        with db.get_conn() as conn:
            count = conn.execute("SELECT COUNT(*) FROM tracks").fetchone()[0]
        assert count == 5


class TestUpsertAndGetScores:
    def test_round_trip(self, patch_db_conn):
        db = patch_db_conn
        db.upsert_tracks([make_track("1")])
        db.upsert_scores({"1": {"score": 4.2, "sources": ["favorite", "history_monthly"]}})

        scored = db.get_all_scored_tracks()
        assert len(scored) == 1
        assert abs(scored[0]["score"] - 4.2) < 0.01
        sources = json.loads(scored[0]["sources"])
        assert "favorite" in sources

    def test_min_score_filter(self, patch_db_conn):
        db = patch_db_conn
        db.upsert_tracks([make_track("1"), make_track("2")])
        db.upsert_scores({
            "1": {"score": 10.0, "sources": []},
            "2": {"score": 0.5, "sources": []},
        })
        high = db.get_all_scored_tracks(min_score=5.0)
        assert len(high) == 1
        assert high[0]["id"] == "1"

    def test_ordered_by_score_desc(self, patch_db_conn):
        db = patch_db_conn
        db.upsert_tracks([make_track("a"), make_track("b"), make_track("c")])
        db.upsert_scores({
            "a": {"score": 1.0, "sources": []},
            "b": {"score": 5.0, "sources": []},
            "c": {"score": 3.0, "sources": []},
        })
        scored = db.get_all_scored_tracks()
        assert [r["id"] for r in scored] == ["b", "c", "a"]

    def test_tracks_without_scores_excluded(self, patch_db_conn):
        db = patch_db_conn
        db.upsert_tracks([make_track("1"), make_track("2")])
        db.upsert_scores({"1": {"score": 2.0, "sources": []}})
        scored = db.get_all_scored_tracks()
        assert len(scored) == 1


class TestLastfmCache:
    def test_cache_and_retrieve(self, patch_db_conn):
        db = patch_db_conn
        db.cache_lastfm_tags("track::artist::song", ["rock", "indie"])
        result = db.get_cached_lastfm_tags("track::artist::song")
        assert result == ["rock", "indie"]

    def test_miss_returns_none(self, patch_db_conn):
        db = patch_db_conn
        result = db.get_cached_lastfm_tags("nonexistent::key")
        assert result is None

    def test_stale_cache_returns_none(self, patch_db_conn):
        db = patch_db_conn
        from datetime import datetime, timedelta, UTC
        old_time = (datetime.now(UTC) - timedelta(hours=100)).isoformat()
        with db.get_conn() as conn:
            conn.execute(
                "INSERT INTO lastfm_tags (cache_key, tags, fetched_at) VALUES (?, ?, ?)",
                ("old::key", '["pop"]', old_time),
            )
        result = db.get_cached_lastfm_tags("old::key", max_age_hours=72)
        assert result is None

    def test_upsert_updates_existing(self, patch_db_conn):
        db = patch_db_conn
        db.cache_lastfm_tags("key", ["old"])
        db.cache_lastfm_tags("key", ["new"])
        result = db.get_cached_lastfm_tags("key")
        assert result == ["new"]


class TestSyncLog:
    def test_log_and_retrieve_last_sync(self, patch_db_conn):
        db = patch_db_conn
        db.log_sync(100, 50, 30)
        last = db.get_last_sync()
        assert last is not None
        assert last["favorites_count"] == 100
        assert last["history_alltime_count"] == 50
        assert last["history_monthly_count"] == 30

    def test_last_sync_returns_most_recent(self, patch_db_conn):
        db = patch_db_conn
        db.log_sync(10, 5, 3)
        db.log_sync(20, 10, 6)
        last = db.get_last_sync()
        assert last["favorites_count"] == 20

    def test_no_sync_returns_none(self, patch_db_conn):
        db = patch_db_conn
        result = db.get_last_sync()
        assert result is None


class TestGeneratedPlaylists:
    def test_log_and_retrieve(self, patch_db_conn):
        db = patch_db_conn
        tracks = [make_track(str(i), duration=180) for i in range(10)]
        db.log_generated_playlist("Work Mix", "tidal-123", "focus", tracks)
        playlists = db.get_generated_playlists()
        assert len(playlists) == 1
        p = playlists[0]
        assert p["name"] == "Work Mix"
        assert p["tidal_playlist_id"] == "tidal-123"
        assert p["mood"] == "focus"
        assert p["track_count"] == 10
        assert abs(p["duration_minutes"] - 30.0) < 0.1

    def test_limit_respected(self, patch_db_conn):
        db = patch_db_conn
        for i in range(25):
            db.log_generated_playlist(f"Mix {i}", None, None, [make_track("1")])
        playlists = db.get_generated_playlists(limit=5)
        assert len(playlists) == 5

    def test_ordered_most_recent_first(self, patch_db_conn):
        db = patch_db_conn
        db.log_generated_playlist("First", None, None, [make_track("1")])
        db.log_generated_playlist("Second", None, None, [make_track("1")])
        playlists = db.get_generated_playlists()
        assert playlists[0]["name"] == "Second"


class TestBlacklist:
    def test_add_and_retrieve(self, patch_db_conn):
        db = patch_db_conn
        db.blacklist_add("123", "Artist", "Song", "too distracting")
        entries = db.blacklist_get_all()
        assert len(entries) == 1
        assert entries[0]["track_id"] == "123"
        assert entries[0]["reason"] == "too distracting"

    def test_ids_returns_set(self, patch_db_conn):
        db = patch_db_conn
        db.blacklist_add("1", "A", "T1")
        db.blacklist_add("2", "A", "T2")
        ids = db.blacklist_ids()
        assert ids == {"1", "2"}

    def test_remove_existing(self, patch_db_conn):
        db = patch_db_conn
        db.blacklist_add("1", "A", "T")
        assert db.blacklist_remove("1") is True
        assert db.blacklist_ids() == set()

    def test_remove_nonexistent_returns_false(self, patch_db_conn):
        db = patch_db_conn
        assert db.blacklist_remove("nonexistent") is False

    def test_upsert_replaces(self, patch_db_conn):
        db = patch_db_conn
        db.blacklist_add("1", "A", "T", "old reason")
        db.blacklist_add("1", "A", "T", "new reason")
        entries = db.blacklist_get_all()
        assert len(entries) == 1
        assert entries[0]["reason"] == "new reason"

    def test_empty_returns_empty_set(self, patch_db_conn):
        db = patch_db_conn
        assert db.blacklist_ids() == set()


class TestRecentTrackIds:
    def test_returns_ids_from_recent_playlists(self, patch_db_conn):
        db = patch_db_conn
        db.log_generated_playlist("Mix 1", None, None, [make_track("a"), make_track("b")])
        db.log_generated_playlist("Mix 2", None, None, [make_track("c")])
        ids = db.get_recent_track_ids(n_playlists=2)
        assert ids == {"a", "b", "c"}

    def test_respects_n_limit(self, patch_db_conn):
        db = patch_db_conn
        db.log_generated_playlist("Mix 1", None, None, [make_track("old")])
        db.log_generated_playlist("Mix 2", None, None, [make_track("new")])
        ids = db.get_recent_track_ids(n_playlists=1)
        assert "new" in ids
        assert "old" not in ids

    def test_empty_when_no_playlists(self, patch_db_conn):
        db = patch_db_conn
        assert db.get_recent_track_ids() == set()


class TestManagedPlaylists:
    def test_set_and_get(self, patch_db_conn):
        db = patch_db_conn
        db.set_managed_playlist("Work Mix", "tidal-abc")
        assert db.get_managed_playlist_id("Work Mix") == "tidal-abc"

    def test_update_existing(self, patch_db_conn):
        db = patch_db_conn
        db.set_managed_playlist("Work Mix", "old-id")
        db.set_managed_playlist("Work Mix", "new-id")
        assert db.get_managed_playlist_id("Work Mix") == "new-id"

    def test_missing_returns_none(self, patch_db_conn):
        db = patch_db_conn
        assert db.get_managed_playlist_id("Nonexistent") is None
