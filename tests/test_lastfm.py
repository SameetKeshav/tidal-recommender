"""Tests for src/lastfm.py — tag matching (pure) and HTTP calls (mocked)."""
import pytest
from unittest.mock import patch, MagicMock


# ── tags_match_mood ───────────────────────────────────────────────────────────

class TestTagsMatchMood:
    def test_no_mood_always_matches(self):
        from src.lastfm import tags_match_mood
        assert tags_match_mood([], None) is True
        assert tags_match_mood(["anything"], None) is True

    def test_unknown_mood_always_matches(self):
        from src.lastfm import tags_match_mood
        assert tags_match_mood(["jazz"], "unknown_mood") is True

    def test_focus_matches_instrumental(self):
        from src.lastfm import tags_match_mood
        assert tags_match_mood(["instrumental", "post-rock"], "focus") is True

    def test_focus_matches_ambient(self):
        from src.lastfm import tags_match_mood
        assert tags_match_mood(["ambient"], "focus") is True

    def test_focus_matches_lo_fi_variants(self):
        from src.lastfm import tags_match_mood
        assert tags_match_mood(["lo-fi"], "focus") is True
        assert tags_match_mood(["lo fi"], "focus") is True
        assert tags_match_mood(["lofi"], "focus") is True

    def test_focus_rejects_dance(self):
        from src.lastfm import tags_match_mood
        assert tags_match_mood(["dance", "pop"], "focus") is False

    def test_energized_matches_electronic(self):
        from src.lastfm import tags_match_mood
        assert tags_match_mood(["electronic", "house"], "energized") is True

    def test_energized_matches_hiphop_variants(self):
        from src.lastfm import tags_match_mood
        assert tags_match_mood(["hip-hop"], "energized") is True
        assert tags_match_mood(["hiphop"], "energized") is True
        assert tags_match_mood(["rap"], "energized") is True

    def test_energized_rejects_ambient(self):
        from src.lastfm import tags_match_mood
        assert tags_match_mood(["ambient", "drone"], "energized") is False

    def test_chill_matches_acoustic(self):
        from src.lastfm import tags_match_mood
        assert tags_match_mood(["acoustic", "folk"], "chill") is True

    def test_chill_matches_bedroom_pop(self):
        from src.lastfm import tags_match_mood
        assert tags_match_mood(["bedroom pop"], "chill") is True

    def test_empty_tags_no_match(self):
        from src.lastfm import tags_match_mood
        assert tags_match_mood([], "focus") is False

    def test_case_insensitive(self):
        from src.lastfm import tags_match_mood
        assert tags_match_mood(["AMBIENT"], "focus") is True
        assert tags_match_mood(["Instrumental"], "focus") is True


# ── get_track_tags (mocked HTTP) ──────────────────────────────────────────────

class TestGetTrackTags:
    @pytest.fixture(autouse=True)
    def patch_env_and_cache(self, tmp_path, monkeypatch):
        monkeypatch.setenv("LASTFM_API_KEY", "test-key")
        with patch("src.db.DB_PATH", tmp_path / "test.db"):
            import src.db as db
            db.init_db()
            yield

    def _mock_response(self, tags_data):
        resp = MagicMock()
        resp.json.return_value = {"toptags": {"tag": tags_data}}
        resp.raise_for_status.return_value = None
        return resp

    def test_returns_high_count_tags(self, tmp_path):
        from src.lastfm import get_track_tags
        tags_data = [
            {"name": "indie rock", "count": "95"},
            {"name": "alternative", "count": "80"},
            {"name": "obscure", "count": "5"},  # below threshold
        ]
        with patch("requests.get", return_value=self._mock_response(tags_data)):
            result = get_track_tags("Artist", "Song")
        assert "indie rock" in result
        assert "alternative" in result
        assert "obscure" not in result

    def test_filters_low_count_tags(self, tmp_path):
        from src.lastfm import get_track_tags
        tags_data = [{"name": "barely-there", "count": "3"}]
        with patch("requests.get", return_value=self._mock_response(tags_data)):
            result = get_track_tags("Artist", "Song")
        assert result == []

    def test_returns_empty_on_api_error(self, tmp_path):
        from src.lastfm import get_track_tags
        with patch("requests.get", side_effect=Exception("network error")):
            result = get_track_tags("Artist", "Song")
        assert result == []

    def test_returns_empty_when_no_api_key(self, monkeypatch):
        monkeypatch.delenv("LASTFM_API_KEY", raising=False)
        from src.lastfm import get_track_tags
        with patch("requests.get") as mock_get:
            result = get_track_tags("Artist", "Song")
        mock_get.assert_not_called()
        assert result == []

    def test_uses_cache_on_second_call(self, tmp_path):
        from src.lastfm import get_track_tags
        tags_data = [{"name": "jazz", "count": "90"}]
        with patch("requests.get", return_value=self._mock_response(tags_data)) as mock_get:
            get_track_tags("Artist", "Song")
            get_track_tags("Artist", "Song")
        # Should only call HTTP once
        assert mock_get.call_count == 1

    def test_tags_lowercased(self, tmp_path):
        from src.lastfm import get_track_tags
        tags_data = [{"name": "INDIE ROCK", "count": "90"}]
        with patch("requests.get", return_value=self._mock_response(tags_data)):
            result = get_track_tags("Artist", "Song")
        assert "indie rock" in result


# ── get_similar_artists (mocked HTTP) ─────────────────────────────────────────

class TestGetSimilarArtists:
    @pytest.fixture(autouse=True)
    def patch_env(self, monkeypatch):
        monkeypatch.setenv("LASTFM_API_KEY", "test-key")

    def test_returns_high_match_artists(self):
        from src.lastfm import get_similar_artists
        resp = MagicMock()
        resp.json.return_value = {
            "similarartists": {
                "artist": [
                    {"name": "Artist B", "match": "0.9"},
                    {"name": "Artist C", "match": "0.1"},  # below threshold
                ]
            }
        }
        resp.raise_for_status.return_value = None
        with patch("requests.get", return_value=resp):
            result = get_similar_artists("Artist A")
        assert "Artist B" in result
        assert "Artist C" not in result

    def test_returns_empty_on_error(self):
        from src.lastfm import get_similar_artists
        with patch("requests.get", side_effect=Exception("timeout")):
            result = get_similar_artists("Artist A")
        assert result == []
