"""CLI command tests using Click's CliRunner."""
import json
import pytest
from click.testing import CliRunner
from unittest.mock import patch, MagicMock


@pytest.fixture(autouse=True)
def isolated_db(tmp_path):
    with patch("src.db.DB_PATH", tmp_path / "test.db"):
        import src.db as db
        db.init_db()
        yield db


@pytest.fixture()
def runner():
    return CliRunner()


def _mock_session():
    s = MagicMock()
    s.check_login.return_value = True
    s.user.first_name = "Jane"
    s.user.last_name = "Smith"
    s.user.email = "jane@example.com"
    s.user.favorites.tracks.return_value = []
    s.user.favorites.artists.return_value = []
    s.mixes.return_value = []
    new_pl = MagicMock()
    new_pl.id = 123
    new_pl.tracks.return_value = []
    s.user.create_playlist.return_value = new_pl
    return s


class TestAuthCommand:
    def test_auth_success(self, runner, isolated_db):
        from main import cli
        session = _mock_session()
        with patch("src.tidal_client.get_session", return_value=session), \
             patch("src.tidal_client.get_user_info", return_value={
                 "first_name": "Jane", "last_name": "Smith", "email": "jane@example.com"
             }):
            result = runner.invoke(cli, ["auth"])
        assert result.exit_code == 0
        assert "Jane Smith" in result.output
        assert "jane@example.com" in result.output

    def test_auth_shows_session_saved(self, runner, isolated_db):
        from main import cli
        session = _mock_session()
        with patch("src.tidal_client.get_session", return_value=session), \
             patch("src.tidal_client.get_user_info", return_value={"first_name": "", "last_name": "", "email": ""}):
            result = runner.invoke(cli, ["auth"])
        assert "Session saved" in result.output


class TestSyncCommand:
    def test_sync_shows_counts(self, runner, isolated_db):
        from main import cli
        session = _mock_session()
        sync_result = {"favorites": 150, "history_alltime": 100, "history_monthly": 50,
                       "history_yearly": 100, "total_cached": 400}
        with patch("src.tidal_client.get_session", return_value=session), \
             patch("src.sync.sync", return_value=sync_result):
            result = runner.invoke(cli, ["sync"])
        assert result.exit_code == 0
        assert "150" in result.output
        assert "400" in result.output

    def test_sync_discover_flag(self, runner, isolated_db):
        from main import cli
        session = _mock_session()
        with patch("src.tidal_client.get_session", return_value=session), \
             patch("src.sync.sync", return_value={"favorites": 10, "history_alltime": 5,
                                                   "history_monthly": 3, "history_yearly": 5,
                                                   "total_cached": 23}), \
             patch("src.sync.discover", return_value={"discovery_artists": 8, "discovery_tracks": 40}) as mock_disc:
            result = runner.invoke(cli, ["sync", "--discover"])
        assert result.exit_code == 0
        mock_disc.assert_called_once()
        assert "8" in result.output


class TestGenerateCommand:
    def _seed_db(self, isolated_db, n=30):
        tracks = [{"id": str(i), "title": f"Track {i}", "artist": f"Artist {i % 5}",
                   "artist_id": str(i * 10), "album": "AL", "duration_seconds": 210,
                   "popularity": 70.0, "bpm": 100.0, "explicit": False, "source": "favorite"}
                  for i in range(n)]
        isolated_db.upsert_tracks(tracks)
        isolated_db.upsert_scores({str(i): {"score": float(n - i), "sources": ["favorite"]}
                                    for i in range(n)})

    def test_generate_no_save_shows_tracks(self, runner, isolated_db):
        from main import cli
        self._seed_db(isolated_db)
        session = _mock_session()
        with patch("src.tidal_client.get_session", return_value=session), \
             patch("src.llm.is_available", return_value=False), \
             patch("src.recommender.enrich_with_tags", side_effect=lambda t: t):
            result = runner.invoke(cli, ["generate", "--no-save", "--length", "20"])
        assert result.exit_code == 0
        assert "Selected" in result.output
        assert "no-save" in result.output.lower() or "--no-save" in result.output.lower()

    def test_generate_creates_playlist(self, runner, isolated_db):
        from main import cli
        self._seed_db(isolated_db)
        session = _mock_session()
        with patch("src.tidal_client.get_session", return_value=session), \
             patch("src.llm.is_available", return_value=False), \
             patch("src.recommender.enrich_with_tags", side_effect=lambda t: t):
            result = runner.invoke(cli, ["generate", "--length", "20", "--name", "Test Mix"])
        assert result.exit_code == 0
        session.user.create_playlist.assert_called_once()
        call_name = session.user.create_playlist.call_args[0][0]
        assert call_name == "Test Mix"

    def test_generate_no_explicit_filters(self, runner, isolated_db):
        from main import cli
        # Mix explicit and clean tracks
        tracks = [{"id": str(i), "title": f"Track {i}", "artist": f"Artist {i % 5}",
                   "artist_id": str(i * 10), "album": "AL", "duration_seconds": 210,
                   "popularity": 70.0, "bpm": 100.0, "explicit": (i % 2 == 0), "source": "favorite"}
                  for i in range(30)]
        isolated_db.upsert_tracks(tracks)
        isolated_db.upsert_scores({str(i): {"score": float(30 - i), "sources": ["favorite"]}
                                    for i in range(30)})
        session = _mock_session()
        with patch("src.tidal_client.get_session", return_value=session), \
             patch("src.llm.is_available", return_value=False), \
             patch("src.recommender.enrich_with_tags", side_effect=lambda t: t):
            result = runner.invoke(cli, ["generate", "--no-save", "--no-explicit", "--length", "20"])
        assert result.exit_code == 0
        assert "[E]" not in result.output

    def test_generate_exits_when_no_cache(self, runner, isolated_db):
        from main import cli
        session = _mock_session()
        with patch("src.tidal_client.get_session", return_value=session):
            result = runner.invoke(cli, ["generate"])
        assert result.exit_code != 0
        assert "sync" in result.output.lower()

    def test_generate_mood_flag_accepted(self, runner, isolated_db):
        from main import cli
        self._seed_db(isolated_db)
        session = _mock_session()
        with patch("src.tidal_client.get_session", return_value=session), \
             patch("src.llm.is_available", return_value=False), \
             patch("src.recommender.enrich_with_tags", side_effect=lambda t: t):
            result = runner.invoke(cli, ["generate", "--mood", "focus", "--no-save", "--length", "20"])
        assert result.exit_code == 0
        assert "focus" in result.output.lower()


class TestBlacklistCommands:
    def test_blacklist_add(self, runner, isolated_db):
        from main import cli
        result = runner.invoke(cli, ["blacklist", "add", "12345", "--title", "Bad Song", "--artist", "Noisy"])
        assert result.exit_code == 0
        assert "12345" in result.output
        assert "12345" in isolated_db.blacklist_ids()

    def test_blacklist_list_empty(self, runner, isolated_db):
        from main import cli
        result = runner.invoke(cli, ["blacklist", "list"])
        assert result.exit_code == 0
        assert "empty" in result.output.lower()

    def test_blacklist_list_shows_entries(self, runner, isolated_db):
        from main import cli
        isolated_db.blacklist_add("111", "Artist X", "Distracting Hit")
        result = runner.invoke(cli, ["blacklist", "list"])
        assert "111" in result.output
        assert "Distracting Hit" in result.output

    def test_blacklist_remove(self, runner, isolated_db):
        from main import cli
        isolated_db.blacklist_add("222", "A", "T")
        result = runner.invoke(cli, ["blacklist", "remove", "222"])
        assert result.exit_code == 0
        assert "222" in result.output
        assert "222" not in isolated_db.blacklist_ids()

    def test_blacklist_remove_nonexistent(self, runner, isolated_db):
        from main import cli
        result = runner.invoke(cli, ["blacklist", "remove", "9999"])
        assert result.exit_code == 0
        assert "not in blacklist" in result.output.lower()


class TestStatusCommand:
    def test_status_no_sync(self, runner, isolated_db):
        from main import cli
        with patch("src.llm.is_available", return_value=False):
            result = runner.invoke(cli, ["status"])
        assert result.exit_code == 0
        assert "No sync recorded" in result.output

    def test_status_shows_blacklist_count(self, runner, isolated_db):
        from main import cli
        isolated_db.blacklist_add("1", "A", "T")
        isolated_db.blacklist_add("2", "A", "T2")
        with patch("src.llm.is_available", return_value=False):
            result = runner.invoke(cli, ["status"])
        assert "2" in result.output

    def test_status_shows_llm_available(self, runner, isolated_db):
        from main import cli
        with patch("src.llm.is_available", return_value=True):
            result = runner.invoke(cli, ["status"])
        assert "available" in result.output.lower()
