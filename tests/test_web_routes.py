"""Web route tests using FastAPI TestClient."""
import json
import pytest
from unittest.mock import patch, MagicMock
from fastapi.testclient import TestClient


@pytest.fixture(autouse=True)
def isolated_db(tmp_path):
    with patch("src.db.DB_PATH", tmp_path / "test.db"):
        import src.db as db
        db.init_db()
        yield db


@pytest.fixture()
def client(isolated_db):
    """TestClient with scheduler, Tidal session, and sync mocked out."""
    mock_session = MagicMock()
    mock_session.check_login.return_value = True
    mock_session.user.favorites.tracks.return_value = []
    mock_session.user.favorites.artists.return_value = []
    mock_session.mixes.return_value = []
    new_pl = MagicMock()
    new_pl.id = "pl-test"
    new_pl.tracks.return_value = []
    mock_session.user.create_playlist.return_value = new_pl

    empty_sync = {"favorites": 0, "history_alltime": 0,
                  "history_monthly": 0, "history_yearly": 0, "total_cached": 0}

    with patch("src.scheduler.start"), \
         patch("src.scheduler.stop"), \
         patch("src.tidal_client.get_session", return_value=mock_session), \
         patch("src.sync.sync", return_value=empty_sync):
        import importlib
        import web as w
        importlib.reload(w)
        with TestClient(w.app, raise_server_exceptions=True) as c:
            yield c


class TestIndexRoute:
    def test_returns_200(self, client):
        resp = client.get("/")
        assert resp.status_code == 200

    def test_contains_generate_form(self, client):
        resp = client.get("/")
        assert "generate/preview" in resp.text

    def test_shows_no_sync_message_when_empty(self, client):
        resp = client.get("/")
        assert "No sync yet" in resp.text

    def test_shows_llm_status(self, client):
        with patch("src.llm.is_available", return_value=False):
            resp = client.get("/")
        assert "Not running" in resp.text or "not running" in resp.text.lower()


class TestApiStatus:
    def test_returns_json(self, client):
        resp = client.get("/api/status")
        assert resp.status_code == 200
        data = resp.json()
        assert "generation" in data
        assert "track_count" in data
        assert "llm_available" in data

    def test_track_count_zero_on_empty_db(self, client):
        resp = client.get("/api/status")
        assert resp.json()["track_count"] == 0

    def test_track_count_reflects_db(self, client, isolated_db):
        isolated_db.upsert_tracks([{
            "id": "1", "title": "T", "artist": "A", "artist_id": "10",
            "album": "AL", "duration_seconds": 200, "popularity": 70.0,
            "bpm": None, "explicit": False, "source": "favorite",
        }])
        isolated_db.upsert_scores({"1": {"score": 3.0, "sources": ["favorite"]}})
        resp = client.get("/api/status")
        assert resp.json()["track_count"] == 1


class TestApiPlaylists:
    def test_returns_empty_list_initially(self, client):
        resp = client.get("/api/playlists")
        assert resp.status_code == 200
        assert resp.json() == []

    def test_returns_logged_playlists(self, client, isolated_db):
        isolated_db.log_generated_playlist(
            "Work Mix", "tid-1", "focus",
            [{"id": "1", "duration_seconds": 200}]
        )
        resp = client.get("/api/playlists")
        data = resp.json()
        assert len(data) == 1
        assert data[0]["name"] == "Work Mix"


class TestSyncRoute:
    def test_redirects_after_sync(self, client):
        with patch("src.tidal_client.get_session") as mock_gs, \
             patch("src.sync.sync", return_value={"favorites": 10, "history_alltime": 5,
                                                   "history_monthly": 3, "history_yearly": 5,
                                                   "total_cached": 23}):
            resp = client.post("/sync", data={}, follow_redirects=False)
        assert resp.status_code == 303
        assert resp.headers["location"] == "/"


class TestPreviewRoute:
    def test_redirects_after_preview_request(self, client):
        resp = client.post(
            "/generate/preview",
            data={"length": "60", "mood": "", "name": "", "use_llm": "", "no_explicit": ""},
            follow_redirects=False,
        )
        assert resp.status_code == 303

    def test_discard_clears_preview(self, client):
        resp = client.post("/generate/discard", follow_redirects=False)
        assert resp.status_code == 303

    def test_confirm_redirects_when_no_preview(self, client):
        # No preview in state → should redirect without error
        resp = client.post("/generate/confirm", follow_redirects=False)
        assert resp.status_code == 303


class TestBlacklistRoutes:
    def test_add_blacklist_entry(self, client, isolated_db):
        resp = client.post(
            "/blacklist/add",
            data={"track_id": "999", "title": "Bad Song", "artist": "Artist", "reason": "too loud"},
            follow_redirects=False,
        )
        assert resp.status_code == 303
        # Give background task time to complete (TestClient runs sync)
        assert "999" in isolated_db.blacklist_ids()

    def test_remove_blacklist_entry(self, client, isolated_db):
        isolated_db.blacklist_add("888", "A", "T")
        resp = client.post(
            "/blacklist/remove",
            data={"track_id": "888"},
            follow_redirects=False,
        )
        assert resp.status_code == 303
        assert "888" not in isolated_db.blacklist_ids()

    def test_blacklist_shown_in_index(self, client, isolated_db):
        isolated_db.blacklist_add("777", "Noisy Artist", "Distracting Song")
        resp = client.get("/")
        assert "777" in resp.text
        assert "Distracting Song" in resp.text


class TestSchedulerTrigger:
    def test_trigger_redirects(self, client):
        with patch("src.scheduler.trigger_now"):
            resp = client.post("/schedule/trigger", follow_redirects=False)
        assert resp.status_code == 303
