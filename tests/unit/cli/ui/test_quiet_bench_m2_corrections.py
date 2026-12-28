from __future__ import annotations

import asyncio
from pathlib import Path

from textual.widgets import Button, Checkbox, Input, Select, Static

from aeh.cli.ui.quiet.app import QuietBenchApp
from aeh.cli.ui.quiet.plan import workload_tier
from aeh.cli.ui.quiet.screens.designer import DesignerScreen
from aeh.cli.ui.quiet.screens.plan_review import PlanReviewScreen


def _text(widget: Static) -> str:
    return str(widget.content)


async def _wait_for(predicate, pilot, attempts: int = 80) -> None:
    for _ in range(attempts):
        await pilot.pause()
        await asyncio.sleep(0.05)
        if predicate():
            return
    raise AssertionError("condition not reached")


def _preview_result(*, execs: int | None, calls: int | None) -> dict:
    return {
        "plan": {"total_executions": execs, "max_executions": None},
        "preview": {
            "planned_task_executions": execs,
            "estimated_model_api_calls_upper_bound": calls,
            "estimation_note": "test",
        },
        "selection": {
            "evaluation_mode": "quick",
            "selected_architectures": ["single"],
            "selected_run_kinds": ["baseline"],
            "selected_task_ids": ["t1"],
            "repetitions": 1,
        },
        "warnings": [],
        "execution_settings": {},
        "config_path": "configs/pilot.yaml",
    }


def test_workload_tier_boundaries_and_unavailable_estimates() -> None:
    # Tier 1 / Normal: fewer than 100 executions AND fewer than 500 estimated API calls.
    t = workload_tier(_preview_result(execs=99, calls=499))
    assert t["tier"] == 1 and t["required_phrase"] is None
    assert t["estimate_unavailable"] is False

    # Boundary crossings -> Tier 2.
    t = workload_tier(_preview_result(execs=100, calls=0))
    assert t["tier"] == 2 and t["required_phrase"] == "REVIEW"
    t = workload_tier(_preview_result(execs=0, calls=500))
    assert t["tier"] == 2 and t["required_phrase"] == "REVIEW"

    # Tier 3 boundaries.
    t = workload_tier(_preview_result(execs=1000, calls=0))
    assert t["tier"] == 3 and t["required_phrase"] == "REVIEW LARGE PLAN"
    t = workload_tier(_preview_result(execs=0, calls=5000))
    assert t["tier"] == 3 and t["required_phrase"] == "REVIEW LARGE PLAN"

    # Just below tier 3 remains tier 2.
    t = workload_tier(_preview_result(execs=999, calls=4999))
    assert t["tier"] == 2

    # Unavailable estimates: explicit uncertainty warning and stronger confirmation, never Normal.
    for payload in (
        _preview_result(execs=None, calls=10),
        _preview_result(execs=10, calls=None),
        _preview_result(execs=None, calls=None),
        {"plan": {}, "preview": {}},
    ):
        t = workload_tier(payload)
        assert t["estimate_unavailable"] is True
        assert t["tier"] == 3
        assert t["required_phrase"] == "REVIEW LARGE PLAN"
        assert t["uncertainty_warning"]
        assert "unavailable" in t["uncertainty_warning"].lower()


def test_invalid_input_recovery_and_stale_preview_invalidation(tmp_path: Path) -> None:
    async def run() -> None:
        app = QuietBenchApp(results_root=tmp_path)
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause()
            app.navigate_to("designer")
            await _wait_for(lambda: isinstance(app.screen, DesignerScreen) and not app.screen._loading, pilot)
            screen = app.screen
            assert isinstance(screen, DesignerScreen)

            # invalid input -> ERROR with specific message
            screen.query_one("#cfg-runs", Input).value = "not-a-number"
            await pilot.press("ctrl+r")
            await _wait_for(lambda: app.state.preview.status == "error", pilot)
            err = _text(screen.query_one("#preview-summary", Static))
            assert "ERROR" in err
            assert "repetitions must be an integer" in err
            assert screen.query_one("#btn-plan-review", Button).disabled is True

            # recover
            screen.query_one("#cfg-runs", Input).value = "1"
            await pilot.press("ctrl+r")
            await _wait_for(lambda: app.state.preview.status == "ready", pilot)
            assert app.state.preview.error is None
            assert screen.query_one("#btn-plan-review", Button).disabled is False
            assert "CURRENT" in _text(screen.query_one("#preview-status", Static))

            # draft change invalidates preview (stale) and resets confirmation
            app.state.plan_acknowledged = True
            app.state.plan_confirm_text = "REVIEW"
            screen.query_one("#cfg-runs", Input).value = "2"
            await pilot.pause()
            assert app.state.plan_acknowledged is False
            assert app.state.plan_confirm_text == ""
            assert "STALE" in _text(screen.query_one("#preview-status", Static))
            assert screen.query_one("#btn-plan-review", Button).disabled is True

    asyncio.run(run())


def test_default_vs_explicit_task_selection_and_empty_explicit_blocks(tmp_path: Path) -> None:
    async def run() -> None:
        app = QuietBenchApp(results_root=tmp_path)
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause()
            app.navigate_to("designer")
            await _wait_for(lambda: isinstance(app.screen, DesignerScreen) and not app.screen._loading, pilot)
            screen = app.screen
            assert isinstance(screen, DesignerScreen)

            # default mode: preview uses service selection; mode is reported.
            screen.query_one("#cfg-task-mode", Select).value = "default"
            await pilot.press("ctrl+r")
            await _wait_for(lambda: app.state.preview.status == "ready", pilot)
            assert app.state.draft.task_selection_mode == "default"
            summary = _text(screen.query_one("#preview-summary", Static))
            assert "Task selection: default" in summary

            # explicit mode with no selected tasks must NOT be treated as default.
            screen.query_one("#cfg-task-mode", Select).value = "explicit"
            await pilot.pause()
            # clear any selections
            task_list = screen.query_one("#sel-tasks")
            task_list.deselect_all()
            await pilot.pause()
            await pilot.press("ctrl+r")
            await _wait_for(lambda: app.state.preview.status == "error", pilot)
            err = _text(screen.query_one("#preview-summary", Static)).lower()
            assert "explicit task selection is empty" in err
            assert "default" in err  # tells user how to recover
            assert screen.query_one("#btn-plan-review", Button).disabled is True

            # explicit with selection works and is distinguishable.
            for opt in list(task_list._options)[:1]:
                task_list.select(opt)
            await pilot.pause()
            await pilot.press("ctrl+r")
            await _wait_for(lambda: app.state.preview.status == "ready", pilot)
            assert app.state.draft.task_selection_mode == "explicit"
            summary = _text(screen.query_one("#preview-summary", Static))
            assert "Task selection: explicit" in summary

            app.navigate_to("plan_review")
            await _wait_for(lambda: isinstance(app.screen, PlanReviewScreen), pilot)
            pr = app.screen
            assert isinstance(pr, PlanReviewScreen)
            plan_text = _text(pr.query_one("#plan-summary", Static))
            assert "Task selection: Explicit task IDs (manual selection)" in plan_text

    asyncio.run(run())


def test_unavailable_estimate_requires_stronger_confirmation_and_guarded_launch(tmp_path: Path, monkeypatch) -> None:
    from aeh.services import experiments as exp_mod

    def fake_preview(self, **kwargs):
        return _preview_result(execs=None, calls=None)

    monkeypatch.setattr(exp_mod.ExperimentService, "preview", fake_preview)

    async def run() -> None:
        app = QuietBenchApp(results_root=tmp_path)
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause()
            app.navigate_to("designer")
            await _wait_for(lambda: isinstance(app.screen, DesignerScreen) and not app.screen._loading, pilot)
            await pilot.press("ctrl+r")
            await _wait_for(lambda: app.state.preview.status == "ready", pilot)
            summary = _text(app.screen.query_one("#workload-summary", Static))
            assert "unavailable" in summary.lower()
            assert "WARNING" in summary

            app.navigate_to("plan_review")
            await _wait_for(lambda: isinstance(app.screen, PlanReviewScreen), pilot)
            pr = app.screen
            assert isinstance(pr, PlanReviewScreen)
            top = _text(pr.query_one("#plan-workload-top", Static))
            assert "unavailable" in top.lower()
            assert "WARNING" in top
            tier_text = _text(pr.query_one("#plan-tier", Static))
            assert "Tier 3" in tier_text
            assert "REVIEW LARGE PLAN" in tier_text

            # incorrect phrase does not confirm
            pr.query_one("#ack-reviewed", Checkbox).value = True
            pr.query_one("#ack-phrase", Input).value = "REVIEW"
            await pilot.click("#btn-confirm-review")
            await pilot.pause()
            confirm_state = _text(pr.query_one("#plan-confirm-state", Static))
            assert "INCOMPLETE" in confirm_state
            assert pr.query_one("#btn-launch", Button).disabled is True

            # correct phrase confirms review and enables guarded launch
            pr.query_one("#ack-phrase", Input).value = "REVIEW LARGE PLAN"
            await pilot.click("#btn-confirm-review")
            await pilot.pause()
            confirm_state = _text(pr.query_one("#plan-confirm-state", Static))
            assert "CONFIRMATION: COMPLETE" in confirm_state
            assert "Launch is enabled" in confirm_state
            assert len(pr.query(Button)) == 4  # confirm/launch/details/back
            assert pr.query_one("#btn-launch", Button).disabled is False

    asyncio.run(run())


def test_keyboard_navigation_reachable_at_80x24(tmp_path: Path) -> None:
    async def run() -> None:
        app = QuietBenchApp(results_root=tmp_path)
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            app.navigate_to("designer")
            await _wait_for(lambda: isinstance(app.screen, DesignerScreen) and not app.screen._loading, pilot)
            screen = app.screen
            assert isinstance(screen, DesignerScreen)

            # key controls are present/focusable in narrow layout
            for wid in ("#cfg-config-path", "#cfg-mode", "#cfg-runs", "#cfg-task-mode", "#sel-architectures", "#sel-run-kinds", "#sel-tasks", "#btn-preview"):
                assert screen.query_one(wid) is not None

            # keyboard focus traversal works
            await pilot.press("tab")
            await pilot.pause()
            assert app.focused is not None

            # preview via keyboard
            await pilot.press("ctrl+r")
            await _wait_for(lambda: app.state.preview.status in {"ready", "error"}, pilot)
            assert app.state.preview.status == "ready"

            # keyboard to plan review
            await pilot.press("ctrl+g")
            await _wait_for(lambda: isinstance(app.screen, PlanReviewScreen), pilot)
            pr = app.screen
            assert isinstance(pr, PlanReviewScreen)

            # confirmation controls reachable
            assert pr.query_one("#ack-reviewed", Checkbox) is not None
            assert pr.query_one("#btn-confirm-review", Button) is not None
            assert pr.query_one("#btn-details", Button) is not None

            # keyboard details toggle
            await pilot.press("ctrl+d")
            await pilot.pause()
            assert pr._show_full_details is True

    asyncio.run(run())
