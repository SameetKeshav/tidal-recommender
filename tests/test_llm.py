"""Tests for src/llm.py — LM Studio curation (mocked OpenAI client)."""
import json
import pytest
from unittest.mock import patch, MagicMock


def make_candidate(id, score=3.0, tags=None):
    return {
        "id": str(id),
        "title": f"Track {id}",
        "artist": f"Artist {id}",
        "score": score,
        "tags": tags or ["indie"],
    }


def _mock_openai_response(content: str):
    choice = MagicMock()
    choice.message.content = content
    resp = MagicMock()
    resp.choices = [choice]
    return resp


class TestIsAvailable:
    def test_returns_true_when_models_list_succeeds(self):
        from src import llm
        mock_client = MagicMock()
        mock_client.models.list.return_value = []
        with patch.object(llm, "_client", None), \
             patch("src.llm._get_client", return_value=mock_client):
            assert llm.is_available() is True

    def test_returns_false_when_connection_fails(self):
        from src import llm
        mock_client = MagicMock()
        mock_client.models.list.side_effect = Exception("connection refused")
        with patch("src.llm._get_client", return_value=mock_client):
            assert llm.is_available() is False

    def test_returns_false_when_no_client(self):
        from src import llm
        with patch("src.llm._get_client", return_value=None):
            assert llm.is_available() is False


class TestCuratePlaylist:
    def test_returns_track_ids_from_valid_json(self):
        from src import llm
        candidates = [make_candidate(i) for i in range(10)]
        selected_ids = ["0", "2", "4", "6", "8"]
        mock_client = MagicMock()
        mock_client.chat.completions.create.return_value = _mock_openai_response(
            json.dumps(selected_ids)
        )
        with patch("src.llm._get_client", return_value=mock_client):
            result = llm.curate_playlist(candidates, target_count=5)
        assert result == selected_ids

    def test_strips_markdown_code_fences(self):
        from src import llm
        candidates = [make_candidate(i) for i in range(5)]
        selected_ids = ["1", "2", "3"]
        mock_client = MagicMock()
        mock_client.chat.completions.create.return_value = _mock_openai_response(
            "```json\n" + json.dumps(selected_ids) + "\n```"
        )
        with patch("src.llm._get_client", return_value=mock_client):
            result = llm.curate_playlist(candidates, target_count=3)
        assert result == selected_ids

    def test_returns_none_on_invalid_json(self):
        from src import llm
        candidates = [make_candidate(i) for i in range(5)]
        mock_client = MagicMock()
        mock_client.chat.completions.create.return_value = _mock_openai_response(
            "Sorry, I can't help with that."
        )
        with patch("src.llm._get_client", return_value=mock_client):
            result = llm.curate_playlist(candidates, target_count=3)
        assert result is None

    def test_returns_none_when_no_client(self):
        from src import llm
        with patch("src.llm._get_client", return_value=None):
            result = llm.curate_playlist([make_candidate(1)], target_count=1)
        assert result is None

    def test_returns_none_on_api_error(self):
        from src import llm
        candidates = [make_candidate(i) for i in range(5)]
        mock_client = MagicMock()
        mock_client.chat.completions.create.side_effect = Exception("timeout")
        with patch("src.llm._get_client", return_value=mock_client):
            result = llm.curate_playlist(candidates, target_count=3)
        assert result is None

    def test_returns_none_when_response_is_object_not_list(self):
        from src import llm
        candidates = [make_candidate(i) for i in range(5)]
        mock_client = MagicMock()
        mock_client.chat.completions.create.return_value = _mock_openai_response(
            '{"ids": ["1", "2"]}'
        )
        with patch("src.llm._get_client", return_value=mock_client):
            result = llm.curate_playlist(candidates, target_count=3)
        assert result is None

    def test_includes_mood_in_prompt_when_provided(self):
        from src import llm
        candidates = [make_candidate(i) for i in range(5)]
        mock_client = MagicMock()
        mock_client.chat.completions.create.return_value = _mock_openai_response('["1"]')
        with patch("src.llm._get_client", return_value=mock_client):
            llm.curate_playlist(candidates, target_count=1, mood="focus")
        call_args = mock_client.chat.completions.create.call_args
        prompt = call_args.kwargs["messages"][0]["content"]
        assert "focus" in prompt

    def test_caps_candidates_at_80_in_prompt(self):
        from src import llm
        # 100 candidates — only first 80 should appear in prompt
        candidates = [make_candidate(i) for i in range(100)]
        mock_client = MagicMock()
        mock_client.chat.completions.create.return_value = _mock_openai_response('[]')
        with patch("src.llm._get_client", return_value=mock_client):
            llm.curate_playlist(candidates, target_count=10)
        call_args = mock_client.chat.completions.create.call_args
        prompt = call_args.kwargs["messages"][0]["content"]
        # Cap is 60: track 59 should appear, track 60 should not
        assert "ID:59" in prompt
        assert "ID:60" not in prompt
