"""Tests for src/recommender.py — scoring, filtering, diversity selection."""
import pytest
from unittest.mock import patch, MagicMock


def make_track(id, title="Song", artist="Artist A", source="favorite", duration=210,
               popularity=70.0, tags=None, explicit=False, bpm=None):
    return {
        "id": str(id),
        "title": title,
        "artist": artist,
        "artist_id": f"a{id}",
        "album": "Album",
        "duration_seconds": duration,
        "popularity": popularity,
        "source": source,
        "tags": tags or [],
        "explicit": explicit,
        "bpm": bpm,
    }


# ── build_scores ──────────────────────────────────────────────────────────────

class TestBuildScores:
    def test_favorite_has_highest_weight(self):
        from src.recommender import build_scores, SOURCE_WEIGHTS
        fav = make_track("1", source="favorite")
        hist = make_track("2", source="history_alltime")
        scores = build_scores([fav, hist])
        assert scores["1"]["score"] > scores["2"]["score"]

    def test_source_order_favorite_gt_monthly_gt_yearly_gt_alltime(self):
        from src.recommender import build_scores
        tracks = [
            make_track("1", source="favorite", popularity=0),
            make_track("2", source="history_monthly", popularity=0),
            make_track("3", source="history_yearly", popularity=0),
            make_track("4", source="history_alltime", popularity=0),
        ]
        scores = build_scores(tracks)
        assert scores["1"]["score"] > scores["2"]["score"]
        assert scores["2"]["score"] > scores["3"]["score"]
        assert scores["3"]["score"] > scores["4"]["score"]

    def test_popularity_adds_bonus(self):
        from src.recommender import build_scores
        low = make_track("1", source="favorite", popularity=0.0)
        high = make_track("2", source="favorite", popularity=100.0)
        scores = build_scores([low, high])
        assert scores["2"]["score"] > scores["1"]["score"]

    def test_dual_source_multiplier(self):
        """Track in both favorites and history gets score * 1.4."""
        from src.recommender import build_scores
        fav_only = make_track("1", source="favorite", popularity=0)
        # Same track appears twice with different sources
        fav_and_hist = [
            {"id": "2", "title": "T", "artist": "A", "artist_id": "ax", "album": "AL",
             "duration_seconds": 200, "popularity": 0.0, "source": "favorite"},
            {"id": "2", "title": "T", "artist": "A", "artist_id": "ax", "album": "AL",
             "duration_seconds": 200, "popularity": 0.0, "source": "history_monthly"},
        ]
        scores = build_scores([fav_only] + fav_and_hist)
        # "2" has favorite + history → multiplier; "1" has favorite only
        assert scores["2"]["score"] > scores["1"]["score"]

    def test_sources_list_deduplicated(self):
        from src.recommender import build_scores
        tracks = [make_track("1", source="favorite"), make_track("1", source="favorite")]
        scores = build_scores(tracks)
        assert scores["1"]["sources"].count("favorite") == 1

    def test_unknown_source_uses_fallback_weight(self):
        from src.recommender import build_scores
        track = make_track("1", source="unknown_source", popularity=0)
        scores = build_scores([track])
        assert scores["1"]["score"] > 0

    def test_recent_penalty_lowers_score(self):
        from src.recommender import build_scores, RECENT_PENALTY
        track = make_track("1", source="favorite", popularity=0)
        without = build_scores([track], recent_ids=set())
        with_penalty = build_scores([track], recent_ids={"1"})
        assert abs(with_penalty["1"]["score"] - without["1"]["score"] * RECENT_PENALTY) < 0.01

    def test_recent_penalty_only_affects_specified_ids(self):
        from src.recommender import build_scores
        t1 = make_track("1", source="favorite", popularity=0)
        t2 = make_track("2", source="favorite", popularity=0)
        scores = build_scores([t1, t2], recent_ids={"1"})
        # t2 unpenalized, t1 penalized
        assert scores["2"]["score"] > scores["1"]["score"]


# ── filter_explicit ───────────────────────────────────────────────────────────

class TestFilterExplicit:
    def test_excludes_explicit_when_flag_set(self):
        from src.recommender import filter_explicit
        tracks = [
            make_track("1", explicit=False),
            make_track("2", explicit=True),
            make_track("3", explicit=False),
        ]
        result = filter_explicit(tracks, exclude_explicit=True)
        ids = [t["id"] for t in result]
        assert "1" in ids and "3" in ids
        assert "2" not in ids

    def test_keeps_all_when_flag_not_set(self):
        from src.recommender import filter_explicit
        tracks = [make_track(i, explicit=(i % 2 == 0)) for i in range(10)]
        assert filter_explicit(tracks, exclude_explicit=False) == tracks


# ── filter_by_mood (BPM) ──────────────────────────────────────────────────────

class TestFilterByMoodBPM:
    def test_bpm_helps_focus_tracks_pass_without_tags(self):
        from src.recommender import filter_by_mood
        # 30 tracks with focus-range BPM but no genre tags
        tracks = [make_track(i, tags=[], bpm=90.0) for i in range(30)]
        result = filter_by_mood(tracks, "focus")
        assert len(result) == 30  # bpm passes focus range 50-125

    def test_bpm_out_of_range_with_no_tags_fails(self):
        from src.recommender import filter_by_mood
        # Only 5 tracks — below fallback threshold of 20 → returns all
        tracks = [make_track(i, tags=[], bpm=160.0) for i in range(5)]
        result = filter_by_mood(tracks, "focus")
        # Too few pass → fallback
        assert len(result) == 5

    def test_missing_bpm_treated_as_passing(self):
        from src.recommender import filter_by_mood
        # 30 tracks with mood tags but no BPM — should still pass tag filter
        tracks = [make_track(i, tags=["ambient"], bpm=None) for i in range(30)]
        result = filter_by_mood(tracks, "focus")
        assert len(result) == 30


# ── filter_by_mood ────────────────────────────────────────────────────────────

class TestFilterByMood:
    def test_no_mood_returns_all(self):
        from src.recommender import filter_by_mood
        tracks = [make_track(i) for i in range(10)]
        assert filter_by_mood(tracks, None) == tracks

    def test_mood_filters_non_matching(self):
        from src.recommender import filter_by_mood
        matched = [make_track(i, tags=["ambient", "instrumental"]) for i in range(30)]
        unmatched = [make_track(i + 100, tags=["dance", "edm"]) for i in range(30)]
        result = filter_by_mood(matched + unmatched, "focus")
        assert all(t in matched for t in result)
        assert not any(t in unmatched for t in result)

    def test_falls_back_when_filter_too_aggressive(self):
        """If fewer than 20 tracks match, returns all tracks."""
        from src.recommender import filter_by_mood
        tracks = [make_track(i) for i in range(50)]  # no tags → none match focus
        result = filter_by_mood(tracks, "focus")
        assert len(result) == 50  # fallback to all

    def test_energized_mood_tags(self):
        from src.recommender import filter_by_mood
        matched = [make_track(i, tags=["dance", "electronic"]) for i in range(25)]
        unmatched = [make_track(i + 100, tags=["ambient"]) for i in range(25)]
        result = filter_by_mood(matched + unmatched, "energized")
        assert all(t in matched for t in result)


# ── _target_track_count ───────────────────────────────────────────────────────

class TestSelectByDuration:
    def _tracks(self, n, duration=210):
        return [make_track(i, artist=f"Artist {i}", duration=duration) for i in range(n)]

    def test_stops_near_target_duration(self):
        from src.recommender import _select_by_duration
        tracks = self._tracks(50, duration=210)
        selected = _select_by_duration(tracks, target_seconds=60 * 60)
        total = sum(t["duration_seconds"] for t in selected)
        # Should reach 80%+ of target
        assert total >= 60 * 60 * 0.8

    def test_short_catalog_returns_all_available(self):
        from src.recommender import _select_by_duration
        tracks = self._tracks(3, duration=120)  # 6 min total
        selected = _select_by_duration(tracks, target_seconds=60 * 60)
        assert len(selected) == 3

    def test_longer_target_picks_more_tracks(self):
        from src.recommender import _select_by_duration
        tracks = self._tracks(50, duration=210)
        short = _select_by_duration(tracks, target_seconds=30 * 60)
        long_ = _select_by_duration(tracks, target_seconds=90 * 60)
        assert len(long_) > len(short)


# ── _diversity_shuffle ────────────────────────────────────────────────────────

class TestDiversityShuffle:
    def test_caps_per_artist_when_diverse_alternatives_exist(self):
        from src.recommender import _diversity_shuffle
        # 5 tracks by "Dominant", plus 20 tracks by unique artists → diverse alternatives exist
        dominant = [make_track(i, artist="Dominant") for i in range(5)]
        diverse = [make_track(i + 100, artist=f"Artist {i}") for i in range(20)]
        tracks = dominant + diverse
        # max_per_artist = max(2, 15//5) = 3
        selected = _diversity_shuffle(tracks, 15)
        dominant_count = sum(1 for t in selected if t["artist"] == "Dominant")
        assert dominant_count <= 3

    def test_fallback_fills_beyond_diversity_cap_when_needed(self):
        from src.recommender import _diversity_shuffle
        # 20 tracks all by same artist, target 10 — fallback fills the gap
        tracks = [make_track(i, artist="Only Artist") for i in range(20)]
        selected = _diversity_shuffle(tracks, 10)
        assert len(selected) == 10

    def test_fills_target_when_enough_tracks(self):
        from src.recommender import _diversity_shuffle
        tracks = [make_track(i, artist=f"Artist {i}") for i in range(30)]
        selected = _diversity_shuffle(tracks, 15)
        assert len(selected) == 15

    def test_returns_all_if_fewer_than_target(self):
        from src.recommender import _diversity_shuffle
        tracks = [make_track(i, artist=f"Artist {i}") for i in range(5)]
        selected = _diversity_shuffle(tracks, 20)
        assert len(selected) == 5

    def test_diverse_artists_all_included(self):
        from src.recommender import _diversity_shuffle
        tracks = [make_track(i, artist=f"Artist {i}") for i in range(10)]
        selected = _diversity_shuffle(tracks, 10)
        selected_artists = {t["artist"] for t in selected}
        assert len(selected_artists) == 10


# ── generate (integration, mocked deps) ──────────────────────────────────────

class TestGenerate:
    def _make_tracks(self, n=40):
        sources = ["favorite", "history_monthly", "history_yearly", "history_alltime"]
        return [
            make_track(i, artist=f"Artist {i % 10}", source=sources[i % len(sources)])
            for i in range(n)
        ]

    def test_returns_tracks(self, tmp_path):
        from src.recommender import generate
        with patch("src.db.DB_PATH", tmp_path / "test.db"):
            import src.db as db
            db.init_db()
            with patch("src.db.upsert_scores"), patch("src.recommender.llm.is_available", return_value=False), \
                 patch("src.recommender.enrich_with_tags", side_effect=lambda t: t):
                result = generate(self._make_tracks(40), length_minutes=60, use_llm=False)
        assert len(result) > 0

    def test_respects_length(self, tmp_path):
        from src.recommender import generate
        with patch("src.db.DB_PATH", tmp_path / "test.db"):
            import src.db as db
            db.init_db()
            with patch("src.db.upsert_scores"), \
                 patch("src.recommender.llm.is_available", return_value=False), \
                 patch("src.recommender.enrich_with_tags", side_effect=lambda t: t):
                result = generate(self._make_tracks(40), length_minutes=30, use_llm=False)
        total_seconds = sum(t["duration_seconds"] for t in result)
        # Duration-based selection: total should be within ~1 track of 30 min
        assert total_seconds <= 30 * 60 + 300  # at most 5 min over

    def test_empty_input_returns_empty(self, tmp_path):
        from src.recommender import generate
        with patch("src.db.DB_PATH", tmp_path / "test.db"):
            import src.db as db
            db.init_db()
            with patch("src.db.upsert_scores"):
                result = generate([], length_minutes=60, use_llm=False)
        assert result == []

    def test_no_duplicate_track_ids(self, tmp_path):
        from src.recommender import generate
        tracks = self._make_tracks(40)
        # Add duplicates
        tracks += tracks[:10]
        with patch("src.db.DB_PATH", tmp_path / "test.db"):
            import src.db as db
            db.init_db()
            with patch("src.db.upsert_scores"), \
                 patch("src.recommender.llm.is_available", return_value=False), \
                 patch("src.recommender.enrich_with_tags", side_effect=lambda t: t):
                result = generate(tracks, length_minutes=60, use_llm=False)
        ids = [t["id"] for t in result]
        assert len(ids) == len(set(ids))

    def test_llm_path_used_when_available(self, tmp_path):
        from src.recommender import generate
        tracks = self._make_tracks(40)
        # approx_target for 60min at 210s avg ≈ 17; need > max(5, 17//2)=8 IDs
        llm_ids = [str(i) for i in range(10)]

        with patch("src.db.DB_PATH", tmp_path / "test.db"):
            import src.db as db
            db.init_db()
            with patch("src.db.upsert_scores"), \
                 patch("src.recommender.llm.is_available", return_value=True), \
                 patch("src.recommender.llm.curate_playlist", return_value=llm_ids) as mock_llm, \
                 patch("src.recommender.enrich_with_tags", side_effect=lambda t: t):
                result = generate(tracks, length_minutes=60, use_llm=True)

        mock_llm.assert_called_once()
        # All result tracks must be from LLM-selected IDs
        assert all(t["id"] in llm_ids for t in result)

    def test_llm_fallback_when_returns_too_few(self, tmp_path):
        from src.recommender import generate
        tracks = self._make_tracks(40)

        with patch("src.db.DB_PATH", tmp_path / "test.db"):
            import src.db as db
            db.init_db()
            with patch("src.db.upsert_scores"), \
                 patch("src.recommender.llm.is_available", return_value=True), \
                 patch("src.recommender.llm.curate_playlist", return_value=["0", "1"]), \
                 patch("src.recommender.enrich_with_tags", side_effect=lambda t: t):
                result = generate(tracks, length_minutes=60, use_llm=True)

        # LLM returned only 2 IDs (< target//2), so fallback to algorithmic = more tracks
        assert len(result) > 2
