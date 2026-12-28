from __future__ import annotations

import asyncio
import json
import threading
import time
from pathlib import Path
from typing import Any

from textual.widgets import Button, Checkbox, DataTable, Input, Static

from aeh.cli.ui.quiet.app import QuietBenchApp
from aeh.cli.ui.quiet.format import format_monitor_event
from aeh.cli.ui.quiet.launch import (
    launch_kwargs_from_preview,
    preview_kwargs,
    previews_match,
)
from aeh.cli.ui.quiet.modals import CancelRunModal, QuitActiveRunModal
from aeh.cli.ui.quiet.screens.designer import DesignerScreen
from aeh.cli.ui.quiet.screens.live_monitor import LiveMonitorScreen
from aeh.cli.ui.quiet.screens.plan_review import PlanReviewScreen
from aeh.cli.ui.quiet.screens.run_detail import RunDetailScreen
from aeh.cli.ui.quiet.screens.runs import RunsScreen
from aeh.cli.ui.quiet.state import ActiveRunState, DesignerDraft
from aeh.services.runs import RunExecutionService

TASK_FIXTURE = Path(__file__).parents[3] / "fixtures" / "tasks.json"
SECRET = "sk-abcdefghijklmnopqrstuvwx1234567890"


def _text(widget: Static) -> str:
    return str(widget.render())


def _write_config(tmp_path: Path, *, runs: int = 1) -> Path:
    config = {
        "seed": 7,
        "runs": runs,
        "tasks": str(TASK_FIXTURE),
        "architectures": ["stateful"],
        "run_kinds": ["clean"],
        "max_tokens": 32,
        "temperature": 0.0,
        "provider": "fake",
        "model": "fake-model",
    }
    path = tmp_path / "config.yaml"
    path.write_text(json.dumps(config), encoding="utf-8")
    return path


def _setup_draft(
    app: QuietBenchApp,
    config_path: Path,
    *,
    task_ids: list[str] | None = None,
) -> None:
    draft = app.state.draft
    draft.config_path = str(config_path)
    draft.provider = "fake"
    draft.model = "fake-model"
    draft.base_url = ""
    draft.evaluation_mode = "quick"
    draft.repetitions = "1"
    draft.task_limit = ""
    draft.max_executions = ""
    draft.selected_architectures = ["stateful"]
    draft.selected_run_kinds = ["clean"]
    selected = list(task_ids or ["arithmetic-01"])
    draft.selected_task_ids = selected
    draft.task_selection_mode = "explicit"


async def _wait_for(predicate: Any, pilot: Any, *, timeout: float = 15.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        await pilot.pause()
        if predicate():
            return
        await asyncio.sleep(0.02)
    raise AssertionError("condition not reached before timeout")


async def _open_ready_plan_review(
    app: QuietBenchApp, pilot: Any, *, confirm: bool = True
) -> PlanReviewScreen:
    app.navigate_to("designer")
    await _wait_for(
        lambda: isinstance(app.screen, DesignerScreen) and not app.screen._loading,
        pilot,
    )
    await pilot.press("ctrl+r")
    await _wait_for(lambda: app.state.preview.status in {"ready", "error"}, pilot)
    assert app.state.preview.status == "ready", app.state.preview.error
    await pilot.press("ctrl+g")
    await _wait_for(lambda: isinstance(app.screen, PlanReviewScreen), pilot)
    screen = app.screen
    assert isinstance(screen, PlanReviewScreen)
    if confirm:
        screen.query_one("#ack-reviewed", Checkbox).value = True
        await pilot.pause()
        phrase = screen.query_one("#ack-phrase", Input)
        if not phrase.disabled:
            phrase.value = "REVIEW"
            await pilot.pause()
    return screen


def test_launch_adapter_builds_preview_and_raw_launch_kwargs() -> None:
    draft = DesignerDraft(
        config_path="custom.yaml",
        provider="fake",
        model="fake-model",
        base_url="http://127.0.0.1:8080/v1",
        evaluation_mode="quick",
        repetitions="2",
        task_limit="3",
        max_executions="5",
        selected_architectures=["stateful", "ephemeral"],
        selected_run_kinds=["clean", "fault"],
        selected_task_ids=["arithmetic-01"],
        task_selection_mode="explicit",
    )
    preview_args = preview_kwargs(draft)
    assert preview_args["config_path"] == "custom.yaml"
    assert preview_args["cli_mode"] == "quick"
    assert preview_args["cli_runs"] == 2
    assert preview_args["cli_limit"] == 3
    assert preview_args["cli_architectures"] == ["stateful", "ephemeral"]
    assert preview_args["cli_run_kinds"] == ["clean", "fault"]
    assert preview_args["cli_task_ids"] == ["arithmetic-01"]
    assert preview_args["provider"] == "fake"
    assert preview_args["model"] == "fake-model"
    assert preview_args["max_executions"] == 5

    launch_args = launch_kwargs_from_preview(preview_args)
    assert launch_args["config_path"] == "custom.yaml"
    assert launch_args["mode"] == "quick"
    assert launch_args["runs"] == 2
    assert launch_args["limit"] == 3
    assert launch_args["architectures"] == ["stateful", "ephemeral"]
    assert launch_args["task_ids"] == ["arithmetic-01"]
    assert launch_args["run_kinds"] == ["clean", "fault"]
    assert launch_args["provider"] == "fake"
    assert launch_args["model"] == "fake-model"
    assert launch_args["base_url"] == "http://127.0.0.1:8080/v1"
    assert launch_args["max_executions"] == 5
    assert all(not key.startswith("cli_") for key in launch_args)

    # Default task selection does not send explicit task IDs.
    draft.task_selection_mode = "default"
    draft.selected_task_ids = []
    default_args = preview_kwargs(draft)
    assert default_args["cli_task_ids"] is None

    # Explicit empty selection is rejected and never falls back to default.
    draft.task_selection_mode = "explicit"
    try:
        preview_kwargs(draft)
    except ValueError as exc:
        assert "explicit task selection is empty" in str(exc)
    else:
        raise AssertionError("empty explicit selection must be rejected")

    # Invalid numeric inputs are rejected before any service call.
    for field, value, expected in (
        ("repetitions", "0", "repetitions must be >= 1"),
        ("repetitions", "abc", "repetitions must be an integer"),
        ("max_executions", "-1", "max executions must be >= 0"),
    ):
        bad = DesignerDraft(
            config_path="custom.yaml",
            **{field: value},
        )
        try:
            preview_kwargs(bad)
        except ValueError as exc:
            assert expected in str(exc)
        else:
            raise AssertionError(f"invalid {field} must be rejected")

    reviewed = {
        "config_path": "custom.yaml",
        "selection": {"selected_task_ids": ["a"]},
        "plan": {"total_executions": 1},
        "preview": {"planned_task_executions": 1},
        "execution_settings": {"provider": "fake"},
        "provider_settings": {"timeout_s": 30.0},
        "experiment_metadata": {"seed": 1},
        "experiment_identity": {"identity": "x"},
        "experiment_fingerprint": "a" * 64,
    }
    fresh = json.loads(json.dumps(reviewed))
    assert previews_match(reviewed, fresh) is True
    fresh["experiment_fingerprint"] = "b" * 64
    assert previews_match(reviewed, fresh) is False
    fresh = json.loads(json.dumps(reviewed))
    fresh["plan"]["total_executions"] = 2
    assert previews_match(reviewed, fresh) is False


def test_monitor_event_formatting_redacts_secrets() -> None:
    failed = format_monitor_event({"type": "job.failed", "error": f"boom {SECRET}"})
    assert "***" in failed
    assert SECRET not in failed
    progress = format_monitor_event(
        {
            "type": "run.progress",
            "index": 1,
            "total": 2,
            "task_id": "t1",
            "architecture": "stateful",
            "run_idx": 0,
            "run_kind": "clean",
        }
    )
    assert "Progress 1/2" in progress
    assert "task t1" in progress


def test_fake_provider_launch_progress_navigation_and_detail(tmp_path: Path) -> None:
    config = _write_config(tmp_path)
    results_root = tmp_path / "results"

    async def run() -> None:
        app = QuietBenchApp(results_root=results_root)
        _setup_draft(app, config)
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause()
            pr = await _open_ready_plan_review(app, pilot)
            assert app.state.preview.result is not None
            assert app.state.preview.result["plan"]["total_executions"] == 1
            assert app.state.preview.result["selection"]["selected_task_ids"] == ["arithmetic-01"]
            launch_btn = pr.query_one("#btn-launch", Button)
            assert launch_btn.disabled is False
            await pilot.click("#btn-launch")
            await _wait_for(lambda: isinstance(app.screen, LiveMonitorScreen), pilot)
            assert isinstance(app.screen, LiveMonitorScreen)

            def finished() -> bool:
                active = app.state.active_run
                return (
                    active is not None
                    and active.run_id not in {"", "<pending>"}
                    and active.is_terminal
                    and any(event.get("type") == "job.finished" for event in active.events)
                )

            await _wait_for(finished, pilot)
            active = app.state.active_run
            assert active is not None
            assert active.status in {"complete", "completed"}
            assert active.planned == 1
            assert active.completed == 1
            assert active.failed == 0
            assert active.remaining == 0
            event_types = {event.get("type") for event in active.events}
            assert "job.queued" in event_types
            assert "job.started" in event_types
            assert "run.resolved" in event_types
            assert "run.progress" in event_types
            assert "job.finished" in event_types

            run_id = active.run_id
            run_dir = results_root / run_id
            assert (run_dir / "manifest.json").is_file()
            assert (run_dir / "run_state.json").is_file()
            assert list((run_dir / "traces").rglob("run*.json"))

            monitor = app.screen
            assert isinstance(monitor, LiveMonitorScreen)
            monitor_summary = _text(monitor.query_one("#monitor-summary", Static))
            assert run_id in monitor_summary
            assert "JOB SUMMARY" in monitor_summary
            events_text = _text(monitor.query_one("#monitor-events", Static))
            assert "EVENT LOG" in events_text
            assert "Job finished" in events_text

            strip = monitor.query_one("#active-run-strip", Static)
            assert strip.display is True
            assert "LAST RUN" in _text(strip)

            # App-scoped state and strip survive navigation.
            app.navigate_to("runs")
            await _wait_for(
                lambda: isinstance(app.screen, RunsScreen) and not app.screen._loading,
                pilot,
            )
            runs_screen = app.screen
            assert isinstance(runs_screen, RunsScreen)
            table = runs_screen.query_one("#runs-table", DataTable)
            assert table.row_count == 1
            runs_strip = runs_screen.query_one("#active-run-strip", Static)
            assert runs_strip.display is True
            assert "LAST RUN" in _text(runs_strip)
            assert app.state.active_run is active

            app.navigate_to("live_monitor")
            await pilot.pause()
            monitor = app.screen
            assert isinstance(monitor, LiveMonitorScreen)
            assert app.state.active_run is active
            assert run_id in _text(monitor.query_one("#monitor-summary", Static))
            detail_btn = monitor.query_one("#btn-monitor-detail", Button)
            assert detail_btn.disabled is False
            await pilot.click("#btn-monitor-detail")
            await _wait_for(
                lambda: isinstance(app.screen, RunDetailScreen) and not app.screen._loading,
                pilot,
            )
            detail = app.screen
            assert isinstance(detail, RunDetailScreen)
            content = _text(detail.query_one("#detail-content", Static))
            assert run_id in content
            assert "COMPLETE" in content.upper()

    asyncio.run(run())


def test_stale_revalidation_blocks_launch_before_start(tmp_path: Path) -> None:
    config = _write_config(tmp_path)
    results_root = tmp_path / "results"

    async def run() -> None:
        app = QuietBenchApp(results_root=results_root)
        _setup_draft(app, config)
        start_calls: list[dict[str, Any]] = []
        real_start = app.run_service.start_run

        def spy_start(**kwargs: Any) -> dict[str, Any]:
            start_calls.append(dict(kwargs))
            return real_start(**kwargs)

        app.run_service.start_run = spy_start  # type: ignore[method-assign]
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause()
            pr = await _open_ready_plan_review(app, pilot)
            assert pr.query_one("#btn-launch", Button).disabled is False
            # Config changes after review but before launch: fresh preview no
            # longer matches the reviewed plan.
            changed = json.loads(config.read_text(encoding="utf-8"))
            changed["max_tokens"] = 64
            config.write_text(json.dumps(changed), encoding="utf-8")

            await pilot.click("#btn-launch")
            await _wait_for(
                lambda: "Launch blocked" in _text(pr.query_one("#plan-status", Static)),
                pilot,
            )
            status = _text(pr.query_one("#plan-status", Static))
            assert "Preview changed" in status
            assert app.state.active_run is None
            assert start_calls == []
            assert not results_root.exists() or not any(results_root.iterdir())
            assert app.is_running is True

    asyncio.run(run())


def test_launch_error_is_redacted_and_retryable(tmp_path: Path) -> None:
    config = _write_config(tmp_path)
    results_root = tmp_path / "results"

    async def run() -> None:
        app = QuietBenchApp(results_root=results_root)
        _setup_draft(app, config)

        def boom(**kwargs: Any) -> dict[str, Any]:
            raise RuntimeError(f"boom {SECRET}")

        app.run_service.start_run = boom  # type: ignore[method-assign]
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause()
            pr = await _open_ready_plan_review(app, pilot)
            await pilot.click("#btn-launch")
            await _wait_for(
                lambda: "Launch failed" in _text(pr.query_one("#plan-status", Static)),
                pilot,
            )
            status = _text(pr.query_one("#plan-status", Static))
            assert "Launch failed" in status
            assert SECRET not in status
            assert "***" in status
            assert app.state.active_run is None
            # Failure clears launch guard so the user can retry.
            assert pr.query_one("#btn-launch", Button).disabled is False
            assert app.is_running is True

    asyncio.run(run())


def test_launch_revalidation_off_loop_and_double_submit_prevented(
    tmp_path: Path,
) -> None:
    config = _write_config(tmp_path)
    results_root = tmp_path / "results"

    async def run() -> None:
        app = QuietBenchApp(results_root=results_root)
        _setup_draft(app, config)
        start_calls: list[dict[str, Any]] = []
        real_start = app.run_service.start_run
        real_preview = app.experiment_service.preview
        entered = threading.Event()
        release = threading.Event()

        def spy_start(**kwargs: Any) -> dict[str, Any]:
            start_calls.append(dict(kwargs))
            return real_start(**kwargs)

        def gated_preview(**kwargs: Any) -> dict[str, Any]:
            entered.set()
            assert release.wait(timeout=10)
            return real_preview(**kwargs)

        app.run_service.start_run = spy_start  # type: ignore[method-assign]
        app.experiment_service.preview = gated_preview  # type: ignore[method-assign]
        try:
            async with app.run_test(size=(120, 36)) as pilot:
                await pilot.pause()
                pr = await _open_ready_plan_review(app, pilot)
                await pilot.click("#btn-launch")
                await _wait_for(lambda: entered.is_set(), pilot)
                # UI remains responsive while blocking preflight runs off-loop.
                await pilot.press("ctrl+d")
                await pilot.pause()
                assert pr._show_full_details is True
                assert "Launch is already in progress" not in _text(
                    pr.query_one("#plan-status", Static)
                )

                # Second launch attempt while first is still revalidating is blocked.
                messages: list[tuple[bool, str]] = []
                accepted = app.launch_reviewed_plan(
                    app.state.draft,
                    app.state.preview.result,
                    lambda ok, message: messages.append((ok, message)),
                )
                assert accepted is False
                assert messages and messages[0][0] is False
                assert "already in progress" in messages[0][1]

                release.set()
                await _wait_for(
                    lambda: (
                        app.state.active_run is not None
                        and app.state.active_run.is_terminal
                        and any(
                            event.get("type") == "job.finished"
                            for event in app.state.active_run.events
                        )
                    ),
                    pilot,
                )
                assert len(start_calls) == 1
                assert start_calls[0]["background"] is True
                assert start_calls[0]["config_path"] == str(config)
                assert start_calls[0]["provider"] == "fake"
                assert start_calls[0]["model"] == "fake-model"
                assert start_calls[0]["task_ids"] == ["arithmetic-01"]
                assert all(not key.startswith("cli_") for key in start_calls[0])
        finally:
            release.set()

    asyncio.run(run())


def test_slow_run_navigation_duplicate_block_and_cooperative_cancel(
    tmp_path: Path,
) -> None:
    config = _write_config(tmp_path)
    results_root = tmp_path / "results"
    task_ids = ["arithmetic-01", "lookup-01", "record-update-01"]

    async def run() -> None:
        run_service = RunExecutionService(results_root=results_root)
        original_build = run_service.provider_service.build_provider
        calls = 0
        calls_lock = threading.Lock()
        second_call_started = threading.Event()
        release_second_call = threading.Event()

        def slow_build(*args: Any, **kwargs: Any) -> Any:
            model = original_build(*args, **kwargs)
            real_complete = model.complete

            def delayed(messages: Any, **kwargs: Any) -> Any:
                nonlocal calls
                with calls_lock:
                    calls += 1
                    call_number = calls
                if call_number == 2:
                    second_call_started.set()
                    assert release_second_call.wait(timeout=20)
                return real_complete(messages, **kwargs)

            model.complete = delayed  # type: ignore[method-assign]
            return model

        run_service.provider_service.build_provider = slow_build  # type: ignore[method-assign]
        app = QuietBenchApp(results_root=results_root, run_service=run_service)
        _setup_draft(app, config, task_ids=task_ids)
        try:
            async with app.run_test(size=(120, 36)) as pilot:
                await pilot.pause()
                await _open_ready_plan_review(app, pilot)
                assert app.state.preview.result is not None
                assert app.state.preview.result["plan"]["total_executions"] == 3
                await pilot.click("#btn-launch")
                await _wait_for(lambda: isinstance(app.screen, LiveMonitorScreen), pilot)
                await _wait_for(
                    lambda: (
                        app.state.active_run is not None
                        and app.state.active_run.run_id not in {"", "<pending>"}
                        and app.state.active_run.completed >= 1
                        and second_call_started.is_set()
                    ),
                    pilot,
                )
                active = app.state.active_run
                assert active is not None
                assert active.is_live

                # Navigation away and back preserves app-scoped state and monitoring.
                app.navigate_to("home")
                await pilot.pause()
                home_strip = app.screen.query_one("#active-run-strip", Static)
                assert home_strip.display is True
                assert "ACTIVE RUN" in _text(home_strip)
                assert app.state.active_run is active

                app.navigate_to("live_monitor")
                await pilot.pause()
                monitor = app.screen
                assert isinstance(monitor, LiveMonitorScreen)
                assert "Monitoring job" in _text(monitor.query_one("#monitor-status", Static))
                assert app.state.active_run is active

                # Launch remains blocked while another in-session run is live.
                app.navigate_to("plan_review")
                await pilot.pause()
                pr = app.screen
                assert isinstance(pr, PlanReviewScreen)
                confirm_state = _text(pr.query_one("#plan-confirm-state", Static))
                assert "Another run is already active" in confirm_state
                assert pr.query_one("#btn-launch", Button).disabled is True
                messages: list[tuple[bool, str]] = []
                accepted = app.launch_reviewed_plan(
                    app.state.draft,
                    app.state.preview.result,
                    lambda ok, message: messages.append((ok, message)),
                )
                assert accepted is False
                assert messages and "already active" in messages[0][1]

                app.navigate_to("live_monitor")
                await pilot.pause()
                monitor = app.screen
                assert isinstance(monitor, LiveMonitorScreen)

                # Quit confirmation: stay keeps the run alive.
                await pilot.press("q")
                await pilot.pause()
                assert isinstance(app.screen, QuitActiveRunModal)
                assert "RUN STILL ACTIVE" in _text(app.screen.query_one(".modal-title", Static))
                await pilot.click("#quit-stay")
                await pilot.pause()
                assert isinstance(app.screen, LiveMonitorScreen)
                assert app.is_running is True
                assert app.state.active_run is active
                assert active.cancel_requested is False

                # Cooperative cancellation modal: stay first, then confirm.
                await pilot.press("c")
                await pilot.pause()
                assert isinstance(app.screen, CancelRunModal)
                assert (
                    "cooperative" in _text(app.screen.query_one(".modal-subtitle", Static)).lower()
                )
                await pilot.click("#cancel-stay")
                await pilot.pause()
                assert isinstance(app.screen, LiveMonitorScreen)
                assert active.cancel_requested is False

                await pilot.press("c")
                await pilot.pause()
                assert isinstance(app.screen, CancelRunModal)
                await pilot.click("#cancel-confirm")
                await _wait_for(
                    lambda: (
                        app.state.active_run is not None and app.state.active_run.cancel_requested
                    ),
                    pilot,
                )
                # Let the in-flight execution finish; the run stops before the
                # next execution (cooperative cancellation).
                release_second_call.set()
                await _wait_for(
                    lambda: (
                        app.state.active_run is not None
                        and app.state.active_run.is_terminal
                        and any(
                            event.get("type") == "job.finished"
                            for event in app.state.active_run.events
                        )
                    ),
                    pilot,
                    timeout=20.0,
                )
                active = app.state.active_run
                assert active is not None
                assert active.status == "cancelled"
                assert active.stop_reason == "cancelled"
                assert active.completed >= 1
                assert active.remaining >= 1
                assert active.cancel_requested is True
                event_types = {event.get("type") for event in active.events}
                assert "job.cancel_requested" in event_types
                assert "job.finished" in event_types

                monitor = app.screen
                assert isinstance(monitor, LiveMonitorScreen)
                summary = _text(monitor.query_one("#monitor-summary", Static))
                assert "CANCELLED" in summary.upper()
                assert monitor.query_one("#btn-cancel-run", Button).disabled is True
                strip = monitor.query_one("#active-run-strip", Static)
                assert strip.display is True
                assert "LAST RUN" in _text(strip)
                assert "CANCELLED" in _text(strip).upper()
        finally:
            release_second_call.set()

    asyncio.run(run())


def test_quit_force_with_active_run_requests_cancel_and_exits(tmp_path: Path) -> None:
    class StubRunService:
        def __init__(self) -> None:
            self.cancelled: list[str] = []

        def cancel_job(self, job_id: str) -> dict[str, Any]:
            self.cancelled.append(job_id)
            return {"job_id": job_id, "run_id": "run-x", "status": "cancel_requested"}

    async def run() -> None:
        stub = StubRunService()
        app = QuietBenchApp(results_root=tmp_path, run_service=stub)
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause()
            app.state.active_run = ActiveRunState(
                job_id="job-x",
                run_id="run-x",
                status="running",
                planned=2,
                completed=1,
                remaining=1,
            )
            app.refresh_active_run_views()
            await pilot.pause()
            await pilot.press("q")
            await pilot.pause()
            assert isinstance(app.screen, QuitActiveRunModal)
            body = _text(app.screen.query_one(".modal-subtitle", Static))
            assert "cooperative" in body.lower()
            await pilot.click("#quit-force")
            await pilot.pause()
            await pilot.pause()
            assert app.is_running is False
            assert stub.cancelled and set(stub.cancelled) == {"job-x"}

    asyncio.run(run())
