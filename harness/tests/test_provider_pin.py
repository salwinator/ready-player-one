#!/usr/bin/env python3
"""Offline check for explicit OpenRouter provider pinning (no network)."""
import json
import os
import sys
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from harness.model_client import ModelClient  # noqa: E402


def run_with_provider(slug, base_url=None, api_provider=None):
    captured = {}

    class Resp:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return json.dumps({"provider": "Relace", "choices": [{"message": {"content": "ok"}}],
                               "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}).encode()

        headers = {}

    def fake_urlopen(req, timeout):
        captured.update(json.loads(req.data))
        captured["_url"] = req.full_url
        return Resp()

    with patch.dict(os.environ, {"OPENROUTER_PROVIDER": slug}, clear=False):
        if base_url is not None:
            os.environ["LLM_BASE_URL"] = base_url
        if api_provider is not None:
            os.environ["LLM_PROVIDER"] = api_provider
        with patch("urllib.request.urlopen", fake_urlopen):
            ModelClient(model_id="z-ai/glm-5.3", api_key="x").chat([{"role": "user", "content": "hi"}])
    return captured


def main():
    pinned = run_with_provider("relace")
    assert pinned["provider"] == {"order": ["relace"], "allow_fallbacks": False}, pinned
    unpinned = run_with_provider("")
    assert "provider" not in unpinned, unpinned
    mistral = run_with_provider("", base_url="https://api.mistral.ai/v1", api_provider="mistral")
    assert mistral["_url"] == "https://api.mistral.ai/v1/chat/completions", mistral
    assert "provider" not in mistral, "Mistral must not receive OpenRouter provider options"
    print("provider-pin self-test: PASS")


if __name__ == "__main__":
    main()
