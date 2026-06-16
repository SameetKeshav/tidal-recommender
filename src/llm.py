"""LM Studio integration — optional curation layer."""
import os
import json
import logging

logger = logging.getLogger(__name__)

_client = None


def _get_client():
    global _client
    if _client is not None:
        return _client
    try:
        from openai import OpenAI
        base_url = os.getenv("LM_STUDIO_BASE_URL", "http://localhost:1234/v1")
        _client = OpenAI(base_url=base_url, api_key="lm-studio")
        return _client
    except Exception:
        return None


def is_available() -> bool:
    client = _get_client()
    if not client:
        return False
    try:
        client.models.list()
        return True
    except Exception:
        return False


def curate_playlist(
    candidates: list[dict],
    target_count: int,
    mood: str | None = None,
    extra_context: str = "",
) -> list[str] | None:
    """Ask LM Studio to select track IDs from candidates. Returns list of track IDs or None on failure."""
    client = _get_client()
    if not client:
        return None

    model = os.getenv("LM_STUDIO_MODEL", "local-model")

    mood_line = f"Mood: {mood}." if mood else ""
    extra_line = extra_context.strip() if extra_context else ""
    track_list = "\n".join(
        f"ID:{t['id']} | {t['title']} - {t['artist']} | tags:{','.join(t.get('tags', [])[:4])} score:{t.get('score', 0):.1f}"
        for t in candidates[:60]
    )

    prompt = f"""Pick exactly {target_count} track IDs for a work playlist. {mood_line} {extra_line}
Prioritize high score, vary artists, keep energy consistent for focus/work.
Return ONLY a JSON array of IDs, no other text.

Tracks:
{track_list}

JSON array:"""

    try:
        resp = client.chat.completions.create(
            model=model,
            messages=[{"role": "user", "content": prompt}],
            temperature=0.4,
            max_tokens=10000,
            # Disable chain-of-thought for Qwen3/thinking models — faster, no benefit here
            extra_body={"thinking": {"type": "disabled"}},
        )
        content = (resp.choices[0].message.content or "").strip()
        # Strip markdown code fences if present
        if content.startswith("```"):
            content = content.split("```")[1]
            if content.startswith("json"):
                content = content[4:]
        ids = json.loads(content.strip())
        if isinstance(ids, list) and all(isinstance(i, str) for i in ids):
            return ids
    except Exception as e:
        logger.warning("LM Studio curation failed: %s", e)

    return None
