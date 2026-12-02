"""Unit tests for universal LLM client and parallel local LLM auto-detection."""

from __future__ import annotations

import json
import unittest
from unittest.mock import patch

import llm_client


class _FakeHTTPResp:
    def __init__(self, payload: dict) -> None:
        self._raw = json.dumps(payload).encode("utf-8")

    def read(self) -> bytes:
        return self._raw

    def __enter__(self) -> "_FakeHTTPResp":
        return self

    def __exit__(self, *args) -> None:
        return None


class TestLocalLLMAutoDetect(unittest.TestCase):
    def test_detect_local_llms_finds_ollama_and_lmstudio(self) -> None:
        def fake_urlopen(req, timeout=0.65):
            url = req.full_url
            if ":11434/api/tags" in url:
                return _FakeHTTPResp({"models": [{"name": "qwen2.5:7b"}, {"name": "llama3.2:latest"}]})
            if ":1234/v1/models" in url:
                return _FakeHTTPResp({"data": [{"id": "unsloth/llama-3.2-3b-gguf"}]})
            raise ConnectionRefusedError("port closed")

        with patch("urllib.request.urlopen", side_effect=fake_urlopen):
            found = llm_client.detect_local_llms(timeout=0.5)

        self.assertEqual(len(found), 2)
        self.assertEqual(found[0]["tool"], "Ollama")
        self.assertEqual(found[0]["provider"], "ollama")
        self.assertEqual(found[0]["model"], "qwen2.5:7b")
        self.assertEqual(found[1]["tool"], "LM Studio")
        self.assertEqual(found[1]["provider"], "lmstudio")
        self.assertEqual(found[1]["model"], "unsloth/llama-3.2-3b-gguf")

    def test_resolve_api_type_covers_all_providers(self) -> None:
        self.assertEqual(llm_client.resolve_api_type("ollama", "http://localhost:11434/api/chat"), "ollama")
        self.assertEqual(llm_client.resolve_api_type("openai", "https://api.openai.com/v1/chat/completions"), "openai_compat")
        self.assertEqual(
            llm_client.resolve_api_type("gemini", "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"),
            "gemini",
        )
        self.assertEqual(llm_client.resolve_api_type("anthropic", "https://api.anthropic.com/v1/messages"), "anthropic")
        self.assertEqual(llm_client.resolve_api_type("groq", "https://api.groq.com/openai/v1/chat/completions"), "openai_compat")


if __name__ == "__main__":
    unittest.main()
