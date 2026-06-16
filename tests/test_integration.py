"""Integration tests — full pipeline with mocked external boundaries.

These tests exercise the real code paths (db → recommender → tidal_client)
but intercept at the network boundary so no credentials are needed.
"""
import json
import pytest
from pathlib import Path
from unittest.mock import MagicMock, patch, PropertyMock


# ── Shared fixtures ────────────────────────────────────────────────────────────

def _make_mock_track(id: int, title="Song", artist="Artist", duration=210,
                     bpm=95.0, explicit=False, popularity=75.0):
    t = MagicMock()
    t.id = id
    t.name = title
    t.duration = duration
    t.popularity = popularity
    t.bpm = bpm
    t.explicit = explicit
    t.artist.name = artist
    t.artist.id = id * 10
    t.album.name = "Album"
    return t


def _make_mock_session(
    favorite_tracks=None,
    history_alltime=None,
    history_monthly=None,
    history_yearly=None,
    favorite_artists=None,
):
    """Build a tidalapi.Session mock with realistic user data."""
    session = MagicMock()
    session.check_login.return_value = True
    session.country_code = "US"

    # Favorites
    raw_fav = favorite_tracks or [_make_mock_track(i, f"Fav {i}", f"Artist {i % 5}") for i in range(20)]
    session.user.favorites.tracks.return_value = raw_fav
    session.user.favorites.artists.return_value = [
        MagicMock(id=i, name=f"Artist {i}") for i in range(5)
    ]

    # History mixes
    from tidalapi.mix import MixType
    def _make_mix(mix_type, tracks):
        m = MagicMock()
        m.mix_type = mix_type
        m.items.return_value = tracks
        return m

    alltime_tracks = history_alltime or [_make_mock_track(100 + i, f"Hist {i}", f"Artist {i % 3}") for i in range(10)]
    monthly_tracks = history_monthly or [_make_mock_track(200 + i, f"Month {i}", f"Artist {i % 3}") for i in range(5)]
    yearly_tracks = history_yearly or [_make_mock_track(300 + i, f"Year {i}", f"Artist {i % 3}") for i in range(5)]

    session.mixes.return_value = [
        _make_mix(MixType.history_alltime, alltime_tracks),
        _make_mix(MixType.history_monthly, monthly_tracks),
        _make_mix(MixType.history_yearly, yearly_tracks),
    ]

    # Artist top tracks
    artist_obj = MagicMock()
    artist_obj.get_top_tracks.return_value = [_make_mock_track(400 + i, f"ArtTop {i}") for i in range(5)]
    session.artist.return_value = artist_obj

    # Search
    session.search.return_value = {"artists": [artist_obj], "tracks": []}

    # Playlist creation
    new_playlist = MagicMock()
    new_playlist.id = 999
    new_playlist.tracks.return_value = []
    session.user.create_playlist.return_value = new_playlist

    return session


@pytest.fixture()
def isolated_db(tmp_path):
    """Patch DB_PATH to a temp location for each test."""
    with patch("src.db.DB_PATH", tmp_path / "test.db"):
        import src.db as db
        db.init_db()
        yield db


@pytest.fixture()
def mock_session():
    return _make_mock_session()


# ── Full sync → generate pipeline ─────────────────────────────────────────────

class TestSyncThenGenerate:
    def test_sync_populates_cache(self, isolated_db, mock_session):
        from src import sync as s
        with patch("src.tidal_client.get_session", return_value=mock_session):
            summary = s.sync(mock_session, expand_artists=True)

        assert summary["favorites"] == 20
        assert summary["history_alltime"] == 10
        assert summary["history_monthly"] == 5
        tracks = isolated_db.get_all_scored_tracks()
        # No scores yet (generate hasn't run)
        assert len(tracks) == 0

    def test_generate_after_sync_returns_playlist(self, isolated_db, mock_session):
        from src import sync as s, recommender

        with patch("src.lastfm._api_key", return_value=None), \
             patch("src.llm.is_available", return_value=False):
            summary = s.sync(mock_session, expand_artists=False)
            all_tracks = isolated_db.get_all_scored_tracks()

            # No scores yet — need to run generate which calls upsert_scores
            # Load raw tracks first (before scoring)
            from src import tidal_client as tc
            raw_tracks = (
                [tc._track_to_dict(t, "favorite") for t in mock_session.user.favorites.tracks()]
            )
            result = recommender.generate(raw_tracks, length_minutes=30, use_llm=False)

        assert len(result) > 0
        total_dur = sum(t["duration_seconds"] for t in result)
        assert total_dur <= 30 * 60 + 300  # within 5 min of target

    def test_full_pipeline_no_duplicates(self, isolated_db, mock_session):
        from src import sync as s, recommender, tidal_client as tc

        with patch("src.lastfm._api_key", return_value=None), \
             patch("src.llm.is_available", return_value=False):
            s.sync(mock_session, expand_artists=False)
            raw_tracks = (
                [tc._track_to_dict(t, "favorite") for t in mock_session.user.favorites.tracks()]
                + [tc._track_to_dict(t, "history_alltime") for t in mock_session.mixes()[0].items()]
            )
            result = recommender.generate(raw_tracks, length_minutes=60, use_llm=False)

        ids = [t["id"] for t in result]
        assert len(ids) == len(set(ids))

    def test_tracks_from_favorites_score_higher_than_history(self, isolated_db):
        from src import recommender, tidal_client as tc

        fav_track = tc._track_to_dict(_make_mock_track(1, popularity=0), "favorite")
        hist_track = tc._track_to_dict(_make_mock_track(2, popularity=0), "history_alltime")

        scores = recommender.build_scores([fav_track, hist_track])
        assert scores["1"]["score"] > scores["2"]["score"]

    def test_track_in_both_sources_gets_multiplier(self, isolated_db):
        from src import recommender, tidal_client as tc

        raw = _make_mock_track(1, popularity=0)
        fav = tc._track_to_dict(raw, "favorite")
        hist = tc._track_to_dict(raw, "history_monthly")

        scores = recommender.build_scores([fav, hist])
        base_score = recommender.SOURCE_WEIGHTS["favorite"] + recommender.SOURCE_WEIGHTS["history_monthly"]
        assert scores["1"]["score"] > base_score  # multiplier applied


class TestSyncWithDiscovery:
    def test_discover_skipped_without_lastfm_key(self, isolated_db, mock_session, capsys):
        from src import sync as s
        with patch("src.lastfm._api_key", return_value=None):
            result = s.discover(mock_session)
        assert result["discovery_tracks"] == 0
        assert result["discovery_artists"] == 0

    def test_discover_with_similar_artists(self, isolated_db, mock_session):
        from src import sync as s

        with patch("src.lastfm._api_key", return_value="test-key"), \
             patch("src.lastfm.get_similar_artists", return_value=["New Artist A", "New Artist B"]), \
             patch("src.tidal_client.search_artist_tracks",
                   return_value=[{"id": f"disc_{i}", "title": f"D{i}", "artist": "New Artist A",
                                  "artist_id": "99", "album": "AL", "duration_seconds": 200,
                                  "popularity": 50.0, "bpm": None, "explicit": False,
                                  "source": "discovery"}
                                 for i in range(5)]):
            result = s.discover(mock_session, n_similar_per_artist=2, max_known_artists=2)

        assert result["discovery_artists"] > 0
        assert result["discovery_tracks"] > 0


class TestPlaylistCreation:
    def test_create_new_playlist(self, isolated_db, mock_session):
        from src import tidal_client as tc

        playlist = tc.create_playlist(mock_session, "Work Mix", "desc", ["1", "2", "3"])
        mock_session.user.create_playlist.assert_called_once_with("Work Mix", "desc")
        playlist.add.assert_called_once_with(["1", "2", "3"], allow_duplicates=False)

    def test_replace_playlist_clears_then_refills(self, isolated_db, mock_session):
        from src import tidal_client as tc

        playlist = MagicMock()
        tc.replace_playlist_tracks(playlist, ["10", "20"])
        playlist.clear.assert_called_once()
        playlist.add.assert_called_once_with(["10", "20"], allow_duplicates=False)

    def test_replace_empty_ids_only_clears(self, isolated_db, mock_session):
        from src import tidal_client as tc
        playlist = MagicMock()
        tc.replace_playlist_tracks(playlist, [])
        playlist.clear.assert_called_once()
        playlist.add.assert_not_called()

    def test_log_generated_playlist_persists(self, isolated_db):
        tracks = [{"id": str(i), "title": f"T{i}", "artist": "A",
                   "duration_seconds": 200} for i in range(10)]
        isolated_db.log_generated_playlist("Work Mix", "tidal-99", "focus", tracks)
        playlists = isolated_db.get_generated_playlists()
        assert len(playlists) == 1
        assert playlists[0]["tidal_playlist_id"] == "tidal-99"
        assert playlists[0]["track_count"] == 10


class TestBlacklistIntegration:
    def test_blacklisted_tracks_excluded_from_generate(self, isolated_db):
        from src import recommender, tidal_client as tc

        tracks = [tc._track_to_dict(_make_mock_track(i), "favorite") for i in range(30)]
        blacklisted_id = tracks[0]["id"]
        isolated_db.blacklist_add(blacklisted_id, "A", "T")

        with patch("src.lastfm._api_key", return_value=None), \
             patch("src.llm.is_available", return_value=False):
            result = recommender.generate(
                tracks, length_minutes=60, use_llm=False,
                blacklist=isolated_db.blacklist_ids()
            )

        result_ids = {t["id"] for t in result}
        assert blacklisted_id not in result_ids

    def test_explicit_tracks_excluded_when_flag_set(self, isolated_db):
        from src import recommender, tidal_client as tc

        clean = [tc._track_to_dict(_make_mock_track(i, explicit=False), "favorite") for i in range(15)]
        explicit = [tc._track_to_dict(_make_mock_track(100 + i, explicit=True), "favorite") for i in range(15)]

        with patch("src.lastfm._api_key", return_value=None), \
             patch("src.llm.is_available", return_value=False):
            result = recommender.generate(
                clean + explicit, length_minutes=60, use_llm=False,
                exclude_explicit=True, blacklist=set()
            )

        assert all(not t.get("explicit") for t in result)


class TestRecentPenaltyIntegration:
    def test_recently_played_tracks_deprioritized(self, isolated_db):
        from src import recommender, tidal_client as tc

        # Make 2 groups: A tracks (in recent playlist), B tracks (fresh)
        a_tracks = [tc._track_to_dict(_make_mock_track(i, f"A{i}", "ArtA"), "favorite")
                    for i in range(10)]
        b_tracks = [tc._track_to_dict(_make_mock_track(100 + i, f"B{i}", "ArtB"), "favorite")
                    for i in range(10)]

        # Log A tracks as "recently played"
        isolated_db.log_generated_playlist("Old Mix", None, None,
                                            [{"id": t["id"]} for t in a_tracks])

        all_tracks = a_tracks + b_tracks
        recent_ids = isolated_db.get_recent_track_ids(1)

        scores = recommender.build_scores(all_tracks, recent_ids=recent_ids)

        # Every A track should score lower than every B track (same source weight)
        a_scores = [scores[t["id"]]["score"] for t in a_tracks]
        b_scores = [scores[t["id"]]["score"] for t in b_tracks]
        assert max(a_scores) < min(b_scores)


class TestManagedPlaylistIntegration:
    def test_replace_uses_stored_id(self, isolated_db, mock_session):
        from src import tidal_client as tc

        # Store a managed playlist ID
        isolated_db.set_managed_playlist("Work Mix", "tidal-abc")

        existing_playlist = MagicMock()
        existing_playlist.id = "tidal-abc"
        existing_playlist.tracks.return_value = []

        with patch("src.tidal_client.find_user_playlist_by_id", return_value=existing_playlist):
            managed_id = isolated_db.get_managed_playlist_id("Work Mix")
            assert managed_id == "tidal-abc"

            playlist = tc.find_user_playlist_by_id(mock_session, managed_id)
            tc.replace_playlist_tracks(playlist, ["1", "2"])
            playlist.clear.assert_called_once()

    def test_missing_managed_id_falls_back_to_create(self, isolated_db):
        assert isolated_db.get_managed_playlist_id("Nonexistent Mix") is None


class TestSchemaAndMigration:
    def test_init_db_creates_all_tables(self, tmp_path):
        import sqlite3
        with patch("src.db.DB_PATH", tmp_path / "test.db"):
            import importlib
            import src.db as db
            db.init_db()
            with db.get_conn() as conn:
                tables = {r[0] for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()}
        expected = {"tracks", "track_scores", "lastfm_tags",
                    "playlists_generated", "sync_log", "blacklist", "managed_playlists"}
        assert expected.issubset(tables)

    def test_tracks_table_has_bpm_and_explicit(self, tmp_path):
        import sqlite3
        with patch("src.db.DB_PATH", tmp_path / "test.db"):
            import src.db as db
            db.init_db()
            with db.get_conn() as conn:
                cols = {r[1] for r in conn.execute("PRAGMA table_info(tracks)").fetchall()}
        assert "bpm" in cols
        assert "explicit" in cols

    def test_migration_adds_columns_to_legacy_db(self, tmp_path):
        """Simulate upgrading from pre-bpm/explicit schema."""
        import sqlite3
        db_path = tmp_path / "legacy.db"

        # Create legacy schema WITHOUT bpm/explicit
        conn = sqlite3.connect(db_path)
        conn.execute("""
            CREATE TABLE tracks (
                id TEXT PRIMARY KEY, title TEXT, artist TEXT, artist_id TEXT,
                album TEXT, duration_seconds INTEGER, popularity REAL,
                source TEXT, synced_at TEXT
            )
        """)
        conn.commit()
        conn.close()

        with patch("src.db.DB_PATH", db_path):
            import src.db as db
            db.init_db()  # should run _migrate and add columns
            with db.get_conn() as conn:
                cols = {r[1] for r in conn.execute("PRAGMA table_info(tracks)").fetchall()}

        assert "bpm" in cols
        assert "explicit" in cols
