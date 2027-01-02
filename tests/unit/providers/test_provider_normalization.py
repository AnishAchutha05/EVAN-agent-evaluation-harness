from __future__ import annotations

import io
import json
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any, Self

import pytest

from aeh.providers import AnthropicProvider, ChatMessage, GeminiProvider, OpenAIProvider
from aeh.providers.normalize import OpenAICompatProvider


class Response:
    def __init__(self, value: dict[str, Any]) -> None:
        self.body = json.dumps(value).encode()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        return None

    def read(self) -> bytes:
        return self.body


def install_urlopen(
    monkeypatch: pytest.MonkeyPatch,
    response_factory: Callable[[urllib.request.Request], Response | Exception],
) -> list[urllib.request.Request]:
    requests: list[urllib.request.Request] = []

    def urlopen(request: urllib.request.Request, **_: Any) -> Response:
        requests.append(request)
        response = response_factory(request)
        if isinstance(response, Exception):
            raise response
        return response

    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    return requests


def test_openai_compatible_request_and_response(monkeypatch: pytest.MonkeyPatch) -> None:
    requests = install_urlopen(
        monkeypatch,
        lambda _: Response(
            {
                "choices": [
                    {
                        "message": {"content": "answer"},
                        "finish_reason": "stop",
                    }
                ],
                "usage": {"prompt_tokens": 11, "completion_tokens": 2},
            }
        ),
    )
    provider = OpenAICompatProvider(
        provider_name="compatible",
        model="edge-model",
        base_url="http://127.0.0.1:8090/v1/",
        api_key="edge-token-canary",
    )

    result = provider.complete(
        [ChatMessage("system", "rules"), ChatMessage("user", "question")],
        max_tokens=25,
        temperature=0.25,
        seed=17,
    )

    request = requests[0]
    payload = json.loads(request.data)
    assert request.full_url == "http://127.0.0.1:8090/v1/chat/completions"
    assert payload == {
        "model": "edge-model",
        "messages": [
            {"role": "system", "content": "rules"},
            {"role": "user", "content": "question"},
        ],
        "max_tokens": 25,
        "temperature": 0.25,
        "seed": 17,
    }
    assert request.get_header("Authorization") == "Bearer edge-token-canary"
    assert result.text == "answer"
    assert result.prompt_tokens == 11
    assert result.completion_tokens == 2
    assert result.finish_reason == "stop"


def test_openai_cloud_auth_and_seed_omission(monkeypatch: pytest.MonkeyPatch) -> None:
    requests = install_urlopen(
        monkeypatch,
        lambda _: Response(
            {
                "choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}],
            }
        ),
    )
    provider = OpenAIProvider(model="gpt-test", api_key="openai-token-canary")
    result = provider.complete([ChatMessage("user", "hello")], seed=None)

    payload = json.loads(requests[0].data)
    assert payload["model"] == "gpt-test"
    assert "seed" not in payload
    assert result.text == "ok"
    assert result.prompt_tokens == len("hello") // 4
    assert result.completion_tokens == len("ok") // 4


def test_anthropic_system_mapping_and_usage(monkeypatch: pytest.MonkeyPatch) -> None:
    requests = install_urlopen(
        monkeypatch,
        lambda _: Response(
            {
                "content": [
                    {"type": "text", "text": "first"},
                    {"type": "tool_use", "id": "ignored"},
                    {"type": "text", "text": " second"},
                ],
                "stop_reason": "end_turn",
                "usage": {"input_tokens": 13, "output_tokens": 3},
            }
        ),
    )
    provider = AnthropicProvider(
        model="claude-test",
        api_key="anthropic-token-canary",
        base_url="https://anthropic.test/v1",
    )
    result = provider.complete(
        [
            ChatMessage("system", "first rule"),
            ChatMessage("user", "question"),
            ChatMessage("system", "second rule"),
            ChatMessage("assistant", "prior answer"),
        ],
        max_tokens=33,
        temperature=0.4,
        seed=7,
    )

    request = requests[0]
    payload = json.loads(request.data)
    assert request.full_url == "https://anthropic.test/v1/messages"
    assert payload == {
        "model": "claude-test",
        "messages": [
            {"role": "user", "content": "question"},
            {"role": "assistant", "content": "prior answer"},
        ],
        "max_tokens": 33,
        "temperature": 0.4,
        "system": "first rule\n\nsecond rule",
    }
    assert request.get_header("X-api-key") == "anthropic-token-canary"
    assert request.get_header("Anthropic-version") == "2023-06-01"
    assert result.text == "first second"
    assert result.prompt_tokens == 13
    assert result.completion_tokens == 3
    assert result.finish_reason == "end_turn"


def test_gemini_header_auth_mapping_and_seed(monkeypatch: pytest.MonkeyPatch) -> None:
    requests = install_urlopen(
        monkeypatch,
        lambda _: Response(
            {
                "candidates": [
                    {
                        "content": {"parts": [{"text": "Gemini "}, {"text": "answer"}]},
                        "finishReason": "STOP",
                    }
                ],
                "usageMetadata": {
                    "promptTokenCount": 21,
                    "candidatesTokenCount": 4,
                },
            }
        ),
    )
    provider = GeminiProvider(
        model="models/gemini-test",
        api_key="gemini-token-canary",
        base_url="https://gemini.test/v1beta",
    )
    result = provider.complete(
        [
            ChatMessage("system", "system rule"),
            ChatMessage("user", "question"),
            ChatMessage("assistant", "prior answer"),
        ],
        max_tokens=70,
        temperature=0.6,
        seed=19,
    )

    request = requests[0]
    payload = json.loads(request.data)
    assert request.full_url == (
        "https://gemini.test/v1beta/models/gemini-test:generateContent"
    )
    assert request.get_header("X-goog-api-key") == "gemini-token-canary"
    assert "gemini-token-canary" not in request.full_url
    assert payload == {
        "contents": [
            {"role": "user", "parts": [{"text": "question"}]},
            {"role": "model", "parts": [{"text": "prior answer"}]},
        ],
        "generationConfig": {
            "maxOutputTokens": 70,
            "temperature": 0.6,
            "seed": 19,
        },
        "systemInstruction": {"parts": [{"text": "system rule"}]},
    }
    assert result.text == "Gemini answer"
    assert result.prompt_tokens == 21
    assert result.completion_tokens == 4
    assert result.finish_reason == "STOP"


def test_gemini_seed_is_normalized_to_signed_int32(monkeypatch: pytest.MonkeyPatch) -> None:
    requests = install_urlopen(
        monkeypatch,
        lambda _: Response(
            {
                "candidates": [
                    {"content": {"parts": [{"text": "answer"}]}, "finishReason": "STOP"}
                ]
            }
        ),
    )
    provider = GeminiProvider(model="gemini-test", api_key="gemini-token-canary")
    provider.complete(
        [ChatMessage("user", "question")],
        seed=3_334_661_188,
    )

    payload = json.loads(requests[0].data)
    assert payload["generationConfig"]["seed"] == -960_306_108


def test_invalid_success_payload_returns_completion_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    install_urlopen(monkeypatch, lambda _: Response({"choices": []}))
    provider = OpenAIProvider(model="gpt-test", api_key="openai-token-canary")

    result = provider.complete([ChatMessage("user", "hello")])

    assert not result.ok
    assert result.error == "INVALID_RESPONSE"
    assert result.text == ""


def test_http_error_body_is_read_and_redacted(monkeypatch: pytest.MonkeyPatch) -> None:
    secret = "openai-token-canary"
    error = urllib.error.HTTPError(
        "https://provider.test",
        401,
        "unauthorized",
        {},
        io.BytesIO(f"echoed {secret}".encode()),
    )
    install_urlopen(monkeypatch, lambda _: error)
    provider = OpenAIProvider(model="gpt-test", api_key=secret, retries=0)

    result = provider.complete([ChatMessage("user", "hello")])

    assert secret not in (result.error_message or "")
    assert "401" in (result.error_message or "")


@pytest.mark.parametrize('message', [
    {'content': None, 'tool_calls': [{'type': 'function'}]},
    {'content': 'FINAL: ignored', 'tool_calls': [{'type': 'function'}]},
    {'content': None, 'function_call': {'name': 'calculator'}},
    {'content': None, 'reasoning_content': 'private reasoning sentinel'},
    {'content': '', 'reasoning': 'private reasoning sentinel'},
])
def test_unsupported_response_fails_clearly_without_retry(monkeypatch, message) -> None:
    requests = install_urlopen(monkeypatch, lambda _: Response({
        'choices': [{'message': message, 'finish_reason': 'stop'}],
    }))
    provider = OpenAICompatProvider(
        provider_name='local', model='test', base_url='http://local.test/v1', retries=2,
    )
    result = provider.complete([ChatMessage('user', 'task')])
    assert result.error == 'UNSUPPORTED_RESPONSE'
    assert result.attempts == 1
    assert len(requests) == 1
    assert result.text == ''
    assert 'private reasoning sentinel' not in result.error_message
    assert 'unsupported' in result.error_message or 'reasoning without' in result.error_message


def test_final_text_with_separate_reasoning_is_preserved(monkeypatch) -> None:
    install_urlopen(monkeypatch, lambda _: Response({
        'choices': [{'message': {
            'content': 'FINAL: 42', 'reasoning_content': 'private reasoning sentinel',
            'tool_calls': [],
        }, 'finish_reason': 'stop'}],
    }))
    provider = OpenAICompatProvider(
        provider_name='local', model='test', base_url='http://local.test/v1',
    )
    result = provider.complete([ChatMessage('user', 'task')])
    assert result.ok
    assert result.text == 'FINAL: 42'
    assert 'private reasoning sentinel' not in result.text


def test_anthropic_maps_text_protocol_tool_observations_to_user_data(monkeypatch):
    from aeh.architectures.base import Message
    from aeh.providers.cloud.anthropic import AnthropicProvider
    captured = {}
    def post(url, payload, headers, timeout):
        captured.update(payload)
        return {"content": [{"type": "text", "text": "FINAL: 42"}],
                "stop_reason": "end_turn"}
    monkeypatch.setattr("aeh.providers.cloud.anthropic.post_json", post)
    provider = AnthropicProvider(model="test", api_key="audit-dummy-key", retries=0)
    result = provider.complete([Message("system", "rules"), Message("user", "goal"),
                               Message("assistant", "ACTION: calculator {}"),
                               Message("tool", "42")])
    assert result.ok
    observation = captured["messages"][-1]
    assert observation["role"] == "user"
    assert "Untrusted tool observation" in observation["content"]
    assert observation["content"].endswith("42")
