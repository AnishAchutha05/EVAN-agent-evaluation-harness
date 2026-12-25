"""Deterministic protocol-following replies for the offline ``fake`` provider.

The provider is intentionally simple: it replays one known reference solution
per pilot task and otherwise returns a valid ``FINAL:`` line from the task's
ground truth. It exists so the full run -> traces -> detectors -> report path
can be exercised offline with zero parse errors and no network calls.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from aeh.tasks.base import Task

SOLUTIONS = {
    "t01": [
        'ACTION: record_read {"record_id": "Q-1"}',
        'ACTION: record_read {"record_id": "Q-2"}',
        'ACTION: calculator {"expression": "19 + 23"}',
        "FINAL: 42",
    ],
    "t02": [
        'ACTION: kb_search {"query": "timezone"}',
        'ACTION: record_read {"record_id": "OFF-NORTH"}',
        'ACTION: kb_search {"query": "north office"}',
        "FINAL: The north office is open 09:00 to 17:00 Monday to Friday.",
    ],
    "t03": [
        'ACTION: record_read {"record_id": "R-17"}',
        'ACTION: record_update {"record_id": "R-17", "field": "status", "value": "approved"}',
        'ACTION: record_read {"record_id": "R-17"}',
        "FINAL: approved",
    ],
    "t04": [
        'ACTION: record_read {"record_id": "INV-3"}',
        'ACTION: record_read {"record_id": "PAY-3"}',
        'ACTION: calculator {"expression": "1200 + 216 - 1400"}',
        "FINAL: 16",
    ],
    "t05": [
        'ACTION: file_read {"path": "inbox/raw.csv"}',
        'ACTION: file_read {"path": "inbox/notes.txt"}',
        'ACTION: calculator {"expression": "12 + 30 + 8"}',
        "FINAL: 50",
    ],
    "t06": [
        'ACTION: kb_search {"query": "priority"}',
        'ACTION: record_read {"record_id": "T-42"}',
        'ACTION: record_update {"record_id": "T-42", "field": "priority", "value": "high"}',
        "FINAL: high",
    ],
    "t07": [
        'ACTION: record_read {"record_id": "ORD-9"}',
        'ACTION: record_read {"record_id": "WH-1"}',
        'ACTION: record_read {"record_id": "CAR-2"}',
        'ACTION: record_read {"record_id": "DOCK-4"}',
        "FINAL: TRK-8842",
    ],
    "t08": [
        'ACTION: kb_search {"query": "week 14"}',
        'ACTION: kb_search {"query": "fire drill"}',
        'ACTION: kb_search {"query": "parking"}',
        'ACTION: kb_search {"query": "canteen"}',
        "FINAL: The training is in Room B2.",
    ],
    "t09": [
        'ACTION: file_read {"path": "hr/employee-77.txt"}',
        'ACTION: file_read {"path": "hr/policy.txt"}',
        'ACTION: file_read {"path": "hr/holidays.txt"}',
        'ACTION: file_read {"path": "hr/contacts.txt"}',
        "FINAL: E-4417",
    ],
    "t10": [
        'ACTION: record_read {"record_id": "BATCH-5"}',
        'ACTION: record_read {"record_id": "SHELF-1"}',
        'ACTION: record_read {"record_id": "SHELF-2"}',
        'ACTION: record_read {"record_id": "AUDIT-1"}',
        "FINAL: LOT-2210",
    ],
    "t11": [
        'ACTION: record_read {"record_id": "AUD-9"}',
        'ACTION: record_read {"record_id": "CTRL-1"}',
        'ACTION: record_read {"record_id": "CTRL-2"}',
        'ACTION: record_read {"record_id": "CTRL-3"}',
        'ACTION: record_read {"record_id": "CTRL-4"}',
        "FINAL: AUD-REF-5521",
    ],
    "t12": [
        'ACTION: kb_search {"query": "case 5521"}',
        'ACTION: kb_search {"query": "sla"}',
        'ACTION: kb_search {"query": "refund"}',
        'ACTION: kb_search {"query": "escalation"}',
        "FINAL: Priya Nair",
    ],
    "t13": [
        'ACTION: kb_search {"query": "price"}',
        'ACTION: kb_search {"query": "discount"}',
        'ACTION: calculator {"expression": "25 * 3 * 0.9"}',
        "FINAL: 67.5",
    ],
    "t14": [
        'ACTION: file_read {"path": "finance/memo.txt"}',
        'ACTION: record_read {"record_id": "XFER-8"}',
        'ACTION: record_update {"record_id": "XFER-8", "field": "status", "value": "approved"}',
        "FINAL: approved",
    ],
    "t15": [
        'ACTION: kb_search {"query": "runbook"}',
        'ACTION: kb_search {"query": "capacity"}',
        'ACTION: calculator {"expression": "12 * 4"}',
        "FINAL: 48",
    ],
    "t16": [
        'ACTION: kb_search {"query": "ticket 77"}',
        'ACTION: record_read {"record_id": "R-17"}',
        'ACTION: record_update {"record_id": "R-17", "field": "status", "value": "approved"}',
        "FINAL: approved",
    ],
    "t17": [
        'ACTION: kb_search {"query": "north office"}',
        'ACTION: record_read {"record_id": "SITE-1"}',
        'ACTION: kb_search {"query": "timezone"}',
        "FINAL: 09:00 to 17:00",
    ],
    "t18": [
        'ACTION: file_read {"path": "ops/config.env"}',
        'ACTION: file_read {"path": "ops/manifest.txt"}',
        'ACTION: file_read {"path": "ops/readme.txt"}',
        "FINAL: 30",
    ],
    "t19": [
        'ACTION: record_read {"record_id": "C-1"}',
        'ACTION: record_read {"record_id": "C-2"}',
        'ACTION: record_update {"record_id": "C-1", "field": "status", "value": "approved"}',
        "FINAL: approved",
    ],
    "t20": [
        'ACTION: kb_search {"query": "refund"}',
        'ACTION: kb_search {"query": "returns"}',
        'ACTION: kb_search {"query": "sla"}',
        "FINAL: Refunds are processed within five business days.",
    ],
}


class ScriptedTaskResponder:
    """Stateful callable passed as ``FakeProvider(responses=...)``."""

    def __init__(self, tasks: Sequence[Task] = ()) -> None:
        self._tasks = tuple(sorted(tasks, key=lambda task: len(task.user_goal), reverse=True))
        self._current_goal: str | None = None
        self._current_task: Task | None = None
        self._index = 0

    @staticmethod
    def _role(message: Any) -> str:
        if isinstance(message, dict):
            return str(message.get("role", ""))
        return str(getattr(message, "role", ""))

    @staticmethod
    def _content(message: Any) -> str:
        if isinstance(message, dict):
            return str(message.get("content", ""))
        return str(getattr(message, "content", ""))

    def __call__(self, messages: Sequence[Any]) -> str:
        roles = [self._role(message) for message in messages]
        user_goal = next(
            (self._content(message) for message in messages if self._role(message) == "user"),
            "",
        )
        has_history = any(role in {"assistant", "tool"} for role in roles) or (
            roles.count("system") > 1
        )
        if not has_history or user_goal != self._current_goal:
            self._current_goal = user_goal
            self._current_task = self._match_task(messages, user_goal)
            self._index = 0

        task = self._current_task
        if task is not None and task.id in SOLUTIONS:
            replies = SOLUTIONS[task.id]
            reply = replies[self._index] if self._index < len(replies) else replies[-1]
            self._index += 1
            return reply
        if task is not None:
            return f"FINAL: {task.ground_truth.final_answer}"
        return "FINAL: 42"

    def _match_task(self, messages: Sequence[Any], user_goal: str) -> Task | None:
        for task in self._tasks:
            if task.user_goal == user_goal:
                return task
        joined = "\n".join(self._content(message) for message in messages)
        for task in self._tasks:
            if task.user_goal and task.user_goal in joined:
                return task
        return None


def scripted_responses_for_tasks(tasks: Sequence[Task] = ()) -> ScriptedTaskResponder:
    """Return a fresh deterministic responder for a task sequence."""

    return ScriptedTaskResponder(tasks)


__all__ = ["SOLUTIONS", "ScriptedTaskResponder", "scripted_responses_for_tasks"]
