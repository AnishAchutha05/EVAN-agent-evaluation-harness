"""Example custom architecture for EVAN.

Manifest discovery (host does NOT import this file):
  --custom-arch ./examples/custom_architecture/aeh.architecture.yaml

This file is loaded inside the sandboxed worker process.
"""

from aeh.architectures.base import AgentBase, MemoryEvent, Message, Observation, TaskContext


class MyCustomAgent(AgentBase):
    """Simple custom architecture (keeps full history). Edit this to experiment."""

    architecture_name = "my_custom"

    def __init__(self) -> None:
        super().__init__()
        self._history: list[Message] = []

    def reset(self, ctx: TaskContext) -> None:
        self.context = ctx
        self._history = [
            Message("system", ctx.system_prompt),
            Message("user", ctx.user_goal),
        ]

    def build_messages(self, step: int) -> list[Message]:
        if self.context is None:
            raise RuntimeError("reset(ctx) must be called before building messages")
        return list(self._history)

    def observe(self, obs: Observation) -> None:
        self._history.append(Message("tool", obs.as_text()))

    def record_output(self, step: int, text: str) -> None:
        self._history.append(Message("assistant", text))

    def end_step(self, step: int) -> list[MemoryEvent]:
        return []

    def memory_snapshot(self) -> tuple[Message, ...]:
        return tuple(self._history)
