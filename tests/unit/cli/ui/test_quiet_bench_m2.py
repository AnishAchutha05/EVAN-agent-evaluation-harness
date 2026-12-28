from __future__ import annotations

import asyncio
from pathlib import Path

from textual.widgets import Button, Checkbox, Input, Select, Static

from aeh.cli.ui.quiet.app import QuietBenchApp
from aeh.cli.ui.quiet.plan import draft_signature, workload_tier
from aeh.cli.ui.quiet.screens.designer import DesignerScreen
from aeh.cli.ui.quiet.screens.plan_review import PlanReviewScreen
from aeh.cli.ui.quiet.screens.runs import RunsScreen


def _text(widget: Static) -> str:
    return str(widget.render())


async def _wait_for(pred, pilot, timeout=5.0):
    import time
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        await pilot.pause()
        await asyncio.sleep(0.05)
        if pred():
            return
    raise AssertionError('timeout waiting for condition')


def test_designer_loads_and_previews_with_existing_service(tmp_path: Path) -> None:
    async def run() -> None:
        app = QuietBenchApp(results_root=tmp_path)
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause()
            app.navigate_to("designer")
            await pilot.pause()
            await _wait_for(lambda: isinstance(app.screen, DesignerScreen) and not app.screen._loading, pilot)
            screen = app.screen
            assert isinstance(screen, DesignerScreen)
            status = _text(screen.query_one("#designer-status", Static))
            assert "Catalogs loaded" in status
            # defaults populated
            assert screen.query_one("#cfg-config-path", Input).value == "configs/pilot.yaml"
            # preview
            await pilot.press("ctrl+r")
            await _wait_for(lambda: app.state.preview.status in {"ready", "error"}, pilot)
            assert app.state.preview.status == "ready"
            result = app.state.preview.result
            assert isinstance(result, dict)
            assert result["plan"]["total_executions"] > 0
            assert "preview" in result
            summary = _text(screen.query_one("#preview-summary", Static))
            assert "CURRENT PREVIEW" in summary
            assert "Planned task executions" in summary or "planned task executions" in summary
            assert "estimated model/API calls" in summary
            # uses real selection
            assert result["selection"]["selected_architectures"]

    asyncio.run(run())


def test_stale_preview_invalidation_and_plan_review_block(tmp_path: Path) -> None:
    async def run() -> None:
        app = QuietBenchApp(results_root=tmp_path)
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause()
            app.navigate_to("designer")
            await _wait_for(lambda: isinstance(app.screen, DesignerScreen) and not app.screen._loading, pilot)
            screen = app.screen
            assert isinstance(screen, DesignerScreen)
            await pilot.press("ctrl+r")
            await _wait_for(lambda: app.state.preview.status == "ready", pilot)
            sig = app.state.preview.signature
            assert app.state.preview.result is not None
            # change input -> stale
            inp = screen.query_one("#cfg-runs", Input)
            inp.value = "2"
            await pilot.pause()
            assert draft_signature(app.state.draft) != sig
            summary = _text(screen.query_one("#preview-summary", Static))
            assert "STALE PREVIEW" in summary
            # plan review should be blocked
            await pilot.press("ctrl+g")
            await pilot.pause()
            assert isinstance(app.screen, DesignerScreen)
            preview_status = _text(screen.query_one("#preview-status", Static))
            assert "stale" in preview_status.lower()
            assert "ctrl+r" in preview_status.lower()

            # direct navigate to plan review also blocked/no current plan
            app.navigate_to("plan_review")
            await pilot.pause()
            assert isinstance(app.screen, PlanReviewScreen)
            plan_status = _text(app.screen.query_one("#plan-status", Static))
            assert "No current preview" in plan_status
            assert "Launch is blocked" in _text(app.screen.query_one("#plan-summary", Static))

    asyncio.run(run())


def test_plan_review_three_tiers_and_launch_confirmation(tmp_path: Path) -> None:
    async def run() -> None:
        app = QuietBenchApp(results_root=tmp_path)
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause()
            app.navigate_to("designer")
            await _wait_for(lambda: isinstance(app.screen, DesignerScreen) and not app.screen._loading, pilot)
            # make a medium/large-ish config by using full_research mode? quick gives small.
            screen = app.screen
            assert isinstance(screen, DesignerScreen)
            screen.query_one("#cfg-mode", Select).value = "quick"
            screen.query_one("#cfg-runs", Input).value = "1"
            await pilot.press("ctrl+r")
            await _wait_for(lambda: app.state.preview.status == "ready", pilot)
            result = app.state.preview.result
            assert result is not None
            tier = workload_tier(result)
            assert tier["tier"] in {1, 2, 3}

            await pilot.press("ctrl+g")
            await _wait_for(lambda: isinstance(app.screen, PlanReviewScreen), pilot)
            pr = app.screen
            assert isinstance(pr, PlanReviewScreen)
            summary = _text(pr.query_one("#plan-summary", Static))
            assert "Launch runs the reviewed plan" in summary
            assert "does not start a run" in summary
            tier_text = _text(pr.query_one("#plan-tier", Static))
            assert "Tier" in tier_text
            assert "UI safeguard" in tier_text

            # checkbox required; launch is disabled until confirmation complete
            cb = pr.query_one("#ack-reviewed", Checkbox)
            assert cb.value is False
            confirm_state = _text(pr.query_one("#plan-confirm-state", Static))
            assert "INCOMPLETE" in confirm_state
            assert "Launch is blocked until confirmation is complete" in confirm_state
            launch_btn = pr.query_one("#btn-launch", Button)
            assert launch_btn.disabled is True

            cb.value = True
            await pilot.pause()
            if tier["required_phrase"] is None:
                confirm_state = _text(pr.query_one("#plan-confirm-state", Static))
                assert "CONFIRMATION: COMPLETE" in confirm_state
                assert "Launch is enabled" in confirm_state
            else:
                # still incomplete until phrase typed
                confirm_state = _text(pr.query_one("#plan-confirm-state", Static))
                assert "INCOMPLETE" in confirm_state
                assert launch_btn.disabled is True
                phrase = pr.query_one("#ack-phrase", Input)
                phrase.value = str(tier["required_phrase"])
                await pilot.pause()
                confirm_state = _text(pr.query_one("#plan-confirm-state", Static))
                assert "CONFIRMATION: COMPLETE" in confirm_state
                assert "Launch is enabled" in confirm_state
            assert launch_btn.disabled is False

    asyncio.run(run())


def test_plan_review_tier3_phrase_required(tmp_path: Path) -> None:
    async def run() -> None:
        app = QuietBenchApp(results_root=tmp_path)
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause()
            app.navigate_to("designer")
            await _wait_for(lambda: isinstance(app.screen, DesignerScreen) and not app.screen._loading, pilot)
            screen = app.screen
            assert isinstance(screen, DesignerScreen)
            # force larger workload: full_research, 5 repetitions
            screen.query_one("#cfg-mode", Select).value = "full_research"
            screen.query_one("#cfg-runs", Input).value = "5"
            await pilot.press("ctrl+r")
            await _wait_for(lambda: app.state.preview.status in {"ready", "error"}, pilot)
            assert app.state.preview.status == "ready"
            result = app.state.preview.result
            assert result is not None
            tier = workload_tier(result)
            # with all tasks/5 kinds/3 arches/5 reps this should be large
            assert tier["tier"] == 3
            assert tier["required_phrase"] == "REVIEW LARGE PLAN"

            await pilot.press("ctrl+g")
            await _wait_for(lambda: isinstance(app.screen, PlanReviewScreen), pilot)
            pr = app.screen
            assert isinstance(pr, PlanReviewScreen)
            pr.query_one("#ack-reviewed", Checkbox).value = True
            await pilot.pause()
            # wrong phrase
            pr.query_one("#ack-phrase", Input).value = "REVIEW"
            await pilot.pause()
            assert "INCOMPLETE" in _text(pr.query_one("#plan-confirm-state", Static))
            # correct phrase
            pr.query_one("#ack-phrase", Input).value = "REVIEW LARGE PLAN"
            await pilot.pause()
            confirm_state = _text(pr.query_one("#plan-confirm-state", Static))
            assert "CONFIRMATION: COMPLETE" in confirm_state
            assert "Launch is enabled" in confirm_state

    asyncio.run(run())


def test_m1_runs_still_works_after_m2(tmp_path: Path) -> None:
    async def run() -> None:
        app = QuietBenchApp(results_root=tmp_path)
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause()
            app.navigate_to("runs")
            await _wait_for(lambda: isinstance(app.screen, RunsScreen) and not app.screen._loading, pilot)
            screen = app.screen
            assert isinstance(screen, RunsScreen)
            assert "No runs found" in _text(screen.query_one("#runs-status", Static))

    asyncio.run(run())
