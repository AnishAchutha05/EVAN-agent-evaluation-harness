from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Self
from urllib.error import HTTPError

import pytest

from scripts.dev import try_gemini


def test_parse_env_handles_quotes_comments_and_malformed_lines() -> None:
	values = try_gemini.parse_env(
		'# ignored\nGEMINI_API_KEY="secret-value"\nGEMINI_MODEL=gemini-test # comment\nnot an assignment\n'
	)

	assert values == {"GEMINI_API_KEY": "secret-value", "GEMINI_MODEL": "gemini-test"}


def test_read_settings_prefers_process_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
	(tmp_path / ".env").write_text("GEMINI_API_KEY=file-key\nGEMINI_MODEL=file-model\n", encoding="utf-8")
	monkeypatch.setenv("GEMINI_API_KEY", "environment-key")
	monkeypatch.setenv("GEMINI_MODEL", "environment-model")

	assert try_gemini.read_local_settings(tmp_path) == ("environment-key", "environment-model")


def test_request_json_sends_key_in_header_not_url(monkeypatch: pytest.MonkeyPatch) -> None:
	seen: dict[str, object] = {}

	class FakeResponse:
		def __enter__(self) -> Self:
			return self

		def __exit__(self, *_args: object) -> None:
			return None

		def read(self) -> bytes:
			return b'{"models": []}'

	def fake_urlopen(request: object, timeout: int) -> FakeResponse:
		seen["request"] = request
		seen["timeout"] = timeout
		return FakeResponse()

	monkeypatch.setattr(try_gemini, "urlopen", fake_urlopen)
	response = try_gemini.request_json("https://example.test/v1beta/models", "header-secret")
	request = seen["request"]

	assert response == {"models": []}
	assert request.full_url == "https://example.test/v1beta/models"
	assert "header-secret" not in request.full_url
	assert request.get_header("X-goog-api-key") == "header-secret"


def test_model_selection_and_reply_parsing() -> None:
	models = [
		{"name": "models/not-supported", "supportedGenerationMethods": ["embedContent"]},
		{"name": "models/gemini-test", "supportedGenerationMethods": ["generateContent"]},
		{"name": "models/gemini-live", "supportedGenerationMethods": ["generateContent"]},
		{"name": "models/gemini-tts", "supportedGenerationMethods": ["generateContent"]},
		{"name": "models/gemini-image", "supportedGenerationMethods": ["generateContent"]},
		{"name": "models/gemini-audio", "supportedGenerationMethods": ["generateContent"]},
		{"name": "models/gemini-embedding", "supportedGenerationMethods": ["generateContent"]},
		{"name": "models/veo-3", "supportedGenerationMethods": ["generateContent"]},
		{"name": "models/imagen-4", "supportedGenerationMethods": ["generateContent"]},
	]

	text_models = [model for model in models if try_gemini._is_text_generation_model(model)]
	assert [model["name"] for model in text_models] == ["models/gemini-test"]
	assert try_gemini._choose_model(text_models, None) == "gemini-test"
	assert try_gemini._choose_model(models, "models/custom") == "custom"
	assert try_gemini._extract_reply(
		{"candidates": [{"content": {"parts": [{"text": "reply"}]}}]}
	) == "reply"


def test_main_masks_secret_on_http_failure(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
	secret = "AIzaSyUnitTestSecret123456789"
	monkeypatch.setattr(try_gemini, "read_local_settings", lambda: (secret, None))
	monkeypatch.setattr(
		try_gemini,
		"request_json",
		lambda *_args, **_kwargs: (_ for _ in ()).throw(
			HTTPError("https://example.test", 403, "denied", {}, io.BytesIO(
				json.dumps({"error": {"message": f"rejected {secret}"}}).encode()
			))
		),
	)

	assert try_gemini.main() == 1
	output = capsys.readouterr().out
	assert "HTTP status: 403" in output
	assert secret not in output
	assert "***" in output


def test_main_lists_models_then_generates_once(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
	calls: list[tuple[str, dict[str, object] | None]] = []
	monkeypatch.setattr(try_gemini, "read_local_settings", lambda: ("local-secret-key", "gemini-chosen"))

	def fake_request(url: str, _key: str, payload: dict[str, object] | None = None) -> dict[str, object]:
		calls.append((url, payload))
		if payload is None:
			return {"models": [{"name": "models/gemini-chosen", "supportedGenerationMethods": ["generateContent"]}]}
		return {
			"candidates": [{"content": {"parts": [{"text": "Gemini connection OK."}]}}],
			"usageMetadata": {"promptTokenCount": 8, "candidatesTokenCount": 5},
		}

	monkeypatch.setattr(try_gemini, "request_json", fake_request)

	assert try_gemini.main() == 0
	output = capsys.readouterr().out
	assert len(calls) == 2
	assert calls[0][0].endswith("/models")
	assert calls[1][0].endswith("/models/gemini-chosen:generateContent")
	assert "prompt=8, completion=5" in output
	assert "local-secret-key" not in output