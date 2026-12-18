from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from aeh.providers import (
    AnthropicProvider,
    FakeProvider,
    GeminiProvider,
    OpenAIProvider,
    build_provider,
)
from aeh.providers.local.lumina_edge import LuminaEdgeProvider


@dataclass
class Msg:
    role: str
    content: str


REQUIRED_FIELDS = {
    "text",
    "latency_s",
    "total_latency_s",
    "prompt_tokens",
    "completion_tokens",
    "attempts",
    "model",
    "finish_reason",
    "error",
    "error_message",
}


def _assert_completion_shape(result) -> None:
    for field in REQUIRED_FIELDS:
        assert hasattr(result, field), field


def test_fake_provider_accepts_duck_typed_messages() -> None:
    provider = FakeProvider(responses=["ACTION: none\nFINAL: ok"])
    result = provider.complete(
        [Msg("system", "s"), Msg("user", "u")], max_tokens=16, temperature=0.0, seed=1
    )
    _assert_completion_shape(result)
    assert result.text == "ACTION: none\nFINAL: ok"


def test_provider_classes_expose_complete_health_describe() -> None:
    for cls in [LuminaEdgeProvider, OpenAIProvider, AnthropicProvider, GeminiProvider, FakeProvider]:
        assert hasattr(cls, "complete")
        assert hasattr(cls, "health")
        assert hasattr(cls, "describe")


def test_fake_provider_via_factory_satisfies_port() -> None:
    provider = build_provider("fake", "fake-model")
    result = provider.complete([Msg("user", "hello")], max_tokens=8, temperature=0.0, seed=7)
    _assert_completion_shape(result)
    assert result.error is None


def test_executor_runs_with_fake_provider(tmp_path: Path) -> None:
    from aeh.architectures.stateful import StatefulAgent
    from aeh.runner.executor import Executor
    from aeh.tasks.loader import load_tasks
    from aeh.trace.store import TraceStore

    tasks, _ = load_tasks(Path(__file__).parents[1] / "fixtures" / "tasks.json")
    provider = FakeProvider(responses=["FINAL: 42"])
    trace = Executor(provider, trace_store=TraceStore(tmp_path / "results")).execute(
        tasks[0], StatefulAgent(), run_id="fake-port"
    )
    assert trace.final_answer == "42"
