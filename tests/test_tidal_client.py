"""Tests for src/tidal_client.py — pure helper _track_to_dict."""
import pytest
from unittest.mock import MagicMock


def _make_tidal_track(id=123, name="Song", artist_name="Artist", artist_id=456,
                      album_name="Album", duration=200, popularity=75.0,
                      bpm=120.0, explicit=False):
    track = MagicMock()
    track.id = id
    track.name = name
    track.duration = duration
    track.popularity = popularity
    track.artist.name = artist_name
    track.artist.id = artist_id
    track.album.name = album_name
    track.bpm = bpm
    track.explicit = explicit
    return track


class TestTrackToDict:
    def test_basic_fields(self):
        from src.tidal_client import _track_to_dict
        track = _make_tidal_track()
        result = _track_to_dict(track, "favorite")
        assert result["id"] == "123"
        assert result["title"] == "Song"
        assert result["artist"] == "Artist"
        assert result["artist_id"] == "456"
        assert result["album"] == "Album"
        assert result["duration_seconds"] == 200
        assert result["popularity"] == 75.0
        assert result["source"] == "favorite"

    def test_id_is_string(self):
        from src.tidal_client import _track_to_dict
        track = _make_tidal_track(id=99)
        result = _track_to_dict(track, "favorite")
        assert isinstance(result["id"], str)
        assert result["id"] == "99"

    def test_none_artist_uses_unknown(self):
        from src.tidal_client import _track_to_dict
        track = _make_tidal_track()
        track.artist = None
        result = _track_to_dict(track, "favorite")
        assert result["artist"] == "Unknown"
        assert result["artist_id"] is None

    def test_none_album_is_none(self):
        from src.tidal_client import _track_to_dict
        track = _make_tidal_track()
        track.album = None
        result = _track_to_dict(track, "favorite")
        assert result["album"] is None

    def test_none_duration_becomes_zero(self):
        from src.tidal_client import _track_to_dict
        track = _make_tidal_track(duration=None)
        result = _track_to_dict(track, "favorite")
        assert result["duration_seconds"] == 0

    def test_none_popularity_becomes_zero(self):
        from src.tidal_client import _track_to_dict
        track = _make_tidal_track(popularity=None)
        result = _track_to_dict(track, "favorite")
        assert result["popularity"] == 0.0

    def test_source_passed_through(self):
        from src.tidal_client import _track_to_dict
        track = _make_tidal_track()
        for source in ["favorite", "history_alltime", "history_monthly", "artist_top"]:
            assert _track_to_dict(track, source)["source"] == source

    def test_duration_truncated_to_int(self):
        from src.tidal_client import _track_to_dict
        track = _make_tidal_track(duration=213.7)
        result = _track_to_dict(track, "test")
        assert result["duration_seconds"] == 213
        assert isinstance(result["duration_seconds"], int)

    def test_bpm_included_when_present(self):
        from src.tidal_client import _track_to_dict
        track = _make_tidal_track(bpm=128.0)
        result = _track_to_dict(track, "test")
        assert result["bpm"] == 128.0

    def test_bpm_none_when_missing(self):
        from src.tidal_client import _track_to_dict
        track = _make_tidal_track(bpm=None)
        result = _track_to_dict(track, "test")
        assert result["bpm"] is None

    def test_explicit_true(self):
        from src.tidal_client import _track_to_dict
        track = _make_tidal_track(explicit=True)
        assert _track_to_dict(track, "test")["explicit"] is True

    def test_explicit_false(self):
        from src.tidal_client import _track_to_dict
        track = _make_tidal_track(explicit=False)
        assert _track_to_dict(track, "test")["explicit"] is False
