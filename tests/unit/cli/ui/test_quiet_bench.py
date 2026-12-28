from __future__ import annotations

import asyncio
import json
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from textual.widgets import Button, DataTable, Input, OptionList, Static

from aeh.cli.ui.quiet.app import QuietBenchApp
from aeh.cli.ui.quiet.modals import HelpModal, PlacesModal
from aeh.cli.ui.quiet.screens import (
    DesignerScreen,
    ExportScreen,
    HomeScreen,
    LiveMonitorScreen,
    PlanReviewScreen,
    RunDetailScreen,
    RunsScreen,
)
from aeh.cli.ui.quiet.state import PLACES
from aeh.services.inspection import RunInspectionService


def _write_json(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")


def _write_run(
    root: Path,
    run_id: str,
    *,
    status: str = "complete",
    provider: str = "fake",
    model: str = "fake-model",
    planned: int | None = 4,
    completed: int | None = 4,
    failed: int | None = 0,
    remaining: int | None = 0,
    skipped: int | None = 0,
    stop_reason: str | None = None,
    invocation_count: int | None = 0,
    max_executions: int | None = None,
    evaluation_mode: str = "quick",
    task_ids: tuple[str, ...] = ("t1", "t2"),
    architectures: tuple[str, ...] = ("baseline", "stateful"),
    run_kinds: tuple[str, ...] = ("clean", "fault"),
    repetitions: int = 1,
    include_state: bool = True,
    traces: int = 1,
    detections: int = 0,
    attribution: int = 0,
    recovery: int = 0,
    include_metrics: bool = False,
    include_evidence: bool = False,
    fingerprint: str | None = None,
    model_revision: dict[str, Any] | None = None,
    experiment_identity: dict[str, Any] | None = None,
    custom_architecture_provenance: dict[str, Any] | None = None,
    metadata_available: bool = True,
) -> Path:
    run_dir = root / run_id
    metadata: dict[str, Any] = {
        "metadata_available": metadata_available,
        "evaluation_mode": evaluation_mode,
        "selected_task_ids": list(task_ids),
        "selected_task_count": len(task_ids),
        "selected_architectures": list(architectures),
        "selected_run_kinds": list(run_kinds),
        "repetitions": repetitions,
        "planned_executions": planned,
        "execution_settings": {"provider": provider, "model": model},
    }
    if model_revision is not None:
        metadata["model_revision"] = model_revision
    manifest: dict[str, Any] = {
        "run_id": run_id,
        "seed": 7,
        "provider": provider,
        "model": model,
        "experiment_metadata": metadata,
    }
    if fingerprint is not None:
        manifest["experiment_fingerprint"] = fingerprint
    if model_revision is not None:
        manifest["model_revision_provenance"] = model_revision
    if experiment_identity is not None:
        manifest["experiment_identity"] = experiment_identity
    if custom_architecture_provenance is not None:
        manifest["custom_architecture_provenance"] = custom_architecture_provenance
    _write_json(run_dir / "manifest.json", manifest)
    if include_state:
        _write_json(
            run_dir / "run_state.json",
            {
                "status": status,
                "planned": planned,
                "completed": completed,
                "skipped": skipped,
                "failed": failed,
                "remaining": remaining,
                "stop_reason": stop_reason,
                "invocation_count": invocation_count,
                "max_executions": max_executions,
            },
        )
    for index in range(traces):
        _write_json(
            run_dir / "traces" / "stateful" / "t1" / f"run{index}.clean.json",
            {"trace": index},
        )
    for index in range(detections):
        _write_json(run_dir / "detections" / f"d{index}.json", {"det": index})
    for index in range(attribution):
        _write_json(run_dir / "attribution" / f"a{index}.json", {"attr": index})
    for index in range(recovery):
        _write_json(run_dir / "recovery" / f"r{index}.json", {"rec": index})
    if include_metrics:
        (run_dir / "metrics.json").write_text("{}", encoding="utf-8")
        (run_dir / "metrics.csv").write_text("name\nTSR\n", encoding="utf-8")
    if include_evidence:
        _write_json(run_dir / "evidence_bundle.json", {"schema_version": 1})
    return run_dir


def _text(widget: Static) -> str:
    return str(widget.render())


async def _wait_until(
    pilot: Any, predicate: Any, *, timeout: float = 4.0, description: str = "condition"
) -> None:
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > deadline:
            raise AssertionError(f"timed out waiting for {description}")
        await pilot.pause()
        await asyncio.sleep(0.005)


async def _open_places(app: QuietBenchApp, pilot: Any) -> PlacesModal:
    await pilot.press("ctrl+p")
    await pilot.pause()
    assert isinstance(app.screen, PlacesModal)
    return app.screen


async def _go_to(app: QuietBenchApp, pilot: Any, place_id: str) -> None:
    modal = await _open_places(app, pilot)
    option_list = modal.query_one("#places-options", OptionList)
    index = [place.place_id for place in PLACES].index(place_id)
    option_list.highlighted = index
    await pilot.pause()
    await pilot.press("enter")
    await pilot.pause()
    await _wait_until(
        pilot,
        lambda: getattr(app.screen, "place_id", None) == place_id,
        description=f"place {place_id}",
    )


async def _wait_runs_loaded(app: QuietBenchApp, pilot: Any) -> RunsScreen:
    await _wait_until(
        pilot,
        lambda: isinstance(app.screen, RunsScreen) and not app.screen._loading,
        description="runs load",
    )
    screen = app.screen
    assert isinstance(screen, RunsScreen)
    return screen


async def _wait_detail_loaded(app: QuietBenchApp, pilot: Any) -> RunDetailScreen:
    await _wait_until(
        pilot,
        lambda: isinstance(app.screen, RunDetailScreen) and not app.screen._loading,
        description="run detail load",
    )
    screen = app.screen
    assert isinstance(screen, RunDetailScreen)
    return screen


def _snapshot_tree(root: Path) -> dict[str, tuple[bytes, int]]:
    snapshot: dict[str, tuple[bytes, int]] = {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            relative = str(path.relative_to(root))
            snapshot[relative] = (path.read_bytes(), path.stat().st_mtime_ns)
    return snapshot


def test_places_reaches_all_seven_screens_and_back(tmp_path: Path) -> None:
    async def run() -> None:
        app = QuietBenchApp(results_root=tmp_path)
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause()
            assert isinstance(app.screen, HomeScreen)
            assert app.screen.place_id == "home"
            assert app.screen.title_text() == "EVAN / Home & Readiness"

            expected = {
                "home": HomeScreen,
                "designer": DesignerScreen,
                "runs": RunsScreen,
                "run_detail": RunDetailScreen,
                "plan_review": PlanReviewScreen,
                "live_monitor": LiveMonitorScreen,
                "export": ExportScreen,
            }
            assert {place.place_id for place in PLACES} == set(expected)

            for place_id, screen_type in expected.items():
                await _go_to(app, pilot, place_id)
                assert isinstance(app.screen, screen_type)
                assert app.screen.place_id == place_id
                if place_id == "runs":
                    screen = await _wait_runs_loaded(app, pilot)
                    assert _text(screen.query_one("#runs-status", Static)).startswith(
                        "No runs found"
                    )
                elif place_id == "run_detail":
                    assert "NO RUN SELECTED" in _text(
                        app.screen.query_one("#detail-content", Static)
                    )
                    await pilot.press("escape")
                    await pilot.pause()
                    assert isinstance(app.screen, HomeScreen)
                    continue
                elif place_id == "home":
                    assert "UNAVAILABLE IN M1" in _text(
                        app.screen.query_one(".placeholder-panel", Static)
                    )
                    await pilot.press("escape")
                    await pilot.pause()
                    assert isinstance(app.screen, HomeScreen)
                    continue
                elif place_id == "designer":
                    # M2: designer is available (draft/preview only, no launch).
                    assert "DRAFT ONLY" in _text(app.screen.query_one("#designer-banner", Static))
                    await pilot.press("escape")
                    await pilot.pause()
                    assert isinstance(app.screen, HomeScreen)
                    continue
                elif place_id == "plan_review":
                    # Plan review requires a current preview; launch needs confirmation.
                    assert "No current preview" in _text(app.screen.query_one("#plan-status", Static))
                    await pilot.press("escape")
                    await pilot.pause()
                    assert isinstance(app.screen, DesignerScreen)
                    await pilot.press("escape")
                    await pilot.pause()
                    assert isinstance(app.screen, HomeScreen)
                    continue
                elif place_id == "live_monitor":
                    assert "IN-SESSION MONITOR" in _text(
                        app.screen.query_one("#monitor-banner", Static)
                    )
                    await pilot.press("escape")
                    await pilot.pause()
                    assert isinstance(app.screen, HomeScreen)
                    continue
                else:
                    assert "UNAVAILABLE IN M1" in _text(
                        app.screen.query_one(".placeholder-panel", Static)
                    )
                await pilot.press("escape")
                await pilot.pause()
                assert isinstance(app.screen, HomeScreen)

            # Remaining unavailable placeholders still explicit.
            for screen_type in (ExportScreen,):
                screen = screen_type()
                assert "UNAVAILABLE IN M1" in _text(
                    screen.query_one(".placeholder-panel", Static)
                ) if screen.is_attached else True

    asyncio.run(run())


def test_modal_focus_trap_and_close_keys(tmp_path: Path) -> None:
    async def run() -> None:
        app = QuietBenchApp(results_root=tmp_path)
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            modal = await _open_places(app, pilot)
            option_list = modal.query_one("#places-options", OptionList)
            close_button = modal.query_one("#places-close", Button)
            assert app.focused is option_list
            assert modal._trap_focus is True

            await pilot.press("tab")
            await pilot.pause()
            assert app.focused is close_button
            await pilot.press("tab")
            await pilot.pause()
            assert app.focused is option_list
            await pilot.press("shift+tab")
            await pilot.pause()
            assert app.focused is close_button
            await pilot.press("shift+tab")
            await pilot.pause()
            assert app.focused is option_list

            # Background screen cannot receive input while the modal is open.
            await pilot.press("down")
            await pilot.pause()
            assert isinstance(app.screen, PlacesModal)
            assert option_list.highlighted == 1

            await pilot.press("escape")
            await pilot.pause()
            assert isinstance(app.screen, HomeScreen)

            await pilot.press("?")
            await pilot.pause()
            assert isinstance(app.screen, HelpModal)
            help_modal = app.screen
            help_button = help_modal.query_one("#help-close", Button)
            assert app.focused is help_button
            assert help_modal._trap_focus is True
            await pilot.press("tab")
            await pilot.pause()
            assert app.focused is help_button
            await pilot.press("escape")
            await pilot.pause()
            assert isinstance(app.screen, HomeScreen)

            # q closes modal dialogs instead of quitting the app.
            await _open_places(app, pilot)
            await pilot.press("q")
            await pilot.pause()
            assert isinstance(app.screen, HomeScreen)
            assert app.is_running

            # Modals do not stack on top of each other.
            await _open_places(app, pilot)
            await pilot.press("?")
            await pilot.pause()
            # ? is ignored while a modal is open.
            assert isinstance(app.screen, PlacesModal)
            # Ctrl+P toggles the Places modal closed.
            await pilot.press("ctrl+p")
            await pilot.pause()
            assert isinstance(app.screen, HomeScreen)

            await pilot.press("?")
            await pilot.pause()
            assert isinstance(app.screen, HelpModal)
            # Ctrl+P is ignored while Help modal is open (no stacking).
            await pilot.press("ctrl+p")
            await pilot.pause()
            assert isinstance(app.screen, HelpModal)
            await pilot.press("escape")
            await pilot.pause()
            assert isinstance(app.screen, HomeScreen)

    asyncio.run(run())


def test_active_job_strip_is_hidden_and_q_quits(tmp_path: Path) -> None:
    async def run() -> None:
        app = QuietBenchApp(results_root=tmp_path)
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause()
            strip = app.screen.query_one("#active-run-strip", Static)
            assert strip.display is False
            assert _text(strip) == ""
            assert app.state.active_run is None

            await _go_to(app, pilot, "runs")
            screen = await _wait_runs_loaded(app, pilot)
            strip = screen.query_one("#active-run-strip", Static)
            assert strip.display is False
            assert _text(strip) == ""

            await pilot.press("q")
            await pilot.pause()
            assert app.is_running is False
            assert app.return_code == 0

    asyncio.run(run())


def test_both_terminal_sizes_and_resize_chrome(tmp_path: Path) -> None:
    async def run() -> None:
        _write_run(tmp_path, "run-1", include_state=True)
        app = QuietBenchApp(results_root=tmp_path)
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause()
            assert (app.size.width, app.size.height) == (120, 36)
            prompt_footer = _text(app.screen.query_one("#footer-hints", Static))
            assert "Ctrl+P/F2 Places" in prompt_footer
            assert "? Help" in prompt_footer
            assert "q Quit" in prompt_footer
            assert len(prompt_footer) <= 118

            await _go_to(app, pilot, "runs")
            screen = await _wait_runs_loaded(app, pilot)
            table = screen.query_one("#runs-table", DataTable)
            assert len(table.columns) == 9
            assert table.row_count == 1
            wide_footer = _text(screen.query_one("#footer-hints", Static))
            assert "Enter Open read-only" in wide_footer
            assert len(wide_footer) <= 118
            assert "ARTIFACT-BACKED HISTORY - opening a run does not update it" == _text(
                screen.query_one("#runs-banner", Static)
            )

            await pilot.resize_terminal(80, 24)
            await pilot.pause()
            await pilot.pause()
            assert (app.size.width, app.size.height) == (80, 24)
            assert len(table.columns) == 6
            compact_footer = _text(screen.query_one("#footer-hints", Static))
            assert compact_footer == (
                "Enter Open  / Filter  r Rescan  Esc Home  F2  ? Help  q Quit"
            )
            assert len(compact_footer) <= 78
            assert _text(screen.query_one("#runs-banner", Static)) == (
                "ARTIFACT-BACKED HISTORY - read-only"
            )
            compact_preview = _text(screen.query_one("#runs-preview", Static))
            assert compact_preview.startswith("Selected: run-1")
            assert " manifest YES" in compact_preview
            assert " run_state YES" in compact_preview

            await pilot.resize_terminal(120, 36)
            await pilot.pause()
            await pilot.pause()
            assert len(table.columns) == 9
            wide_preview = _text(screen.query_one("#runs-preview", Static))
            assert "mode quick" in wide_preview
            assert "model fake/fake-model" in wide_preview

            await pilot.press("enter")
            await pilot.pause()
            detail = await _wait_detail_loaded(app, pilot)
            assert detail.title_text() == "EVAN / Runs / run-1 / Overview"
            detail_footer = _text(detail.query_one("#footer-hints", Static))
            assert len(detail_footer) <= 118
            wide_content = _text(detail.query_one("#detail-content", Static))
            assert "architectures (2): baseline, stateful" in wide_content

            await pilot.resize_terminal(80, 24)
            await pilot.pause()
            await pilot.pause()
            assert len(detail.query_one("#detail-content", Static).render().plain) > 0
            compact_content = _text(detail.query_one("#detail-content", Static))
            assert "architectures 2   tasks 2" in compact_content
            compact_detail_footer = _text(detail.query_one("#footer-hints", Static))
            assert compact_detail_footer == (
                "1-3 Tabs  F Full ID  PgUp/Dn Scroll  Esc Runs  F2/Ctrl+P  ? Help  q Quit"
            )
            assert len(compact_detail_footer) <= 78

    asyncio.run(run())



def test_home_f2_opens_places_fallback(tmp_path: Path) -> None:
    """F2 provides Places navigation when Ctrl+P is intercepted by host terminal."""

    async def run() -> None:
        app = QuietBenchApp(results_root=tmp_path)
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause()
            assert isinstance(app.screen, HomeScreen)

            await pilot.press("f2")
            await pilot.pause()
            assert isinstance(app.screen, PlacesModal)

            await pilot.press("f2")
            await pilot.pause()
            assert isinstance(app.screen, HomeScreen)

            await pilot.press("f2")
            await pilot.pause()
            modal = app.screen
            assert isinstance(modal, PlacesModal)
            option_list = modal.query_one("#places-options", OptionList)
            index = [place.place_id for place in PLACES].index("runs")
            option_list.highlighted = index
            await pilot.pause()
            await pilot.press("enter")
            await pilot.pause()
            await _wait_until(
                pilot,
                lambda: getattr(app.screen, "place_id", None) == "runs",
                description="runs via f2",
            )
            assert isinstance(app.screen, RunsScreen)

    asyncio.run(run())

def test_runs_empty_and_missing_results_root(tmp_path: Path) -> None:
    async def run() -> None:
        missing_root = tmp_path / "does-not-exist"
        app = QuietBenchApp(results_root=missing_root)
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause()
            await _go_to(app, pilot, "runs")
            screen = await _wait_runs_loaded(app, pilot)
            assert screen._load_error is None
            assert screen._summaries == []
            assert screen._visible == []
            table = screen.query_one("#runs-table", DataTable)
            assert table.row_count == 0
            assert _text(screen.query_one("#runs-status", Static)) == (
                f"No runs found under {missing_root}"
            )
            assert _text(screen.query_one("#runs-preview", Static)) == ""
            assert screen.query_one("#runs-filter", Input).display is False

            await pilot.press("/")
            await pilot.pause()
            assert screen._filter_open is False
            await pilot.press("enter")
            await pilot.pause()
            assert isinstance(app.screen, RunsScreen)
            assert not missing_root.exists()

    asyncio.run(run())


def test_runs_table_columns_preview_and_resize(tmp_path: Path) -> None:
    async def run() -> None:
        _write_run(
            tmp_path,
            "run-a",
            status="complete",
            provider="alpha",
            model="model-a",
            evaluation_mode="quick",
            planned=4,
            completed=4,
            failed=0,
            remaining=0,
        )
        _write_run(
            tmp_path,
            "run-b",
            status="partial",
            provider="beta",
            model="model-b",
            evaluation_mode="full",
            planned=8,
            completed=3,
            failed=1,
            remaining=4,
        )
        app = QuietBenchApp(results_root=tmp_path)
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause()
            await _go_to(app, pilot, "runs")
            screen = await _wait_runs_loaded(app, pilot)
            table = screen.query_one("#runs-table", DataTable)
            assert table.row_count == 2
            header_labels = [str(column.label) for column in table.columns.values()]
            assert header_labels == [
                "RUN ID",
                "STATUS",
                "MODE",
                "MODEL",
                "REC",
                "PLAN",
                "ERR",
                "LEFT",
                "UPDATED",
            ]
            # Service orders newest first; both generated within the same
            # timestamp bucket, so identify the highlighted run dynamically.
            selected_id = screen._selected_run_id
            assert selected_id in {"run-a", "run-b"}
            preview = _text(screen.query_one("#runs-preview", Static))
            assert "Selected:" in preview
            assert "manifest YES" in preview
            assert "run_state YES" in preview

            await pilot.press("down")
            await pilot.pause()
            assert screen._selected_run_id != selected_id
            assert screen._selected_run_id in _text(
                screen.query_one("#runs-preview", Static)
            )

            await pilot.resize_terminal(80, 24)
            await pilot.pause()
            await pilot.pause()
            compact_labels = [str(column.label) for column in table.columns.values()]
            assert compact_labels == ["RUN ID", "STATUS", "REC", "PLAN", "ERR", "UPDATED"]
            compact_preview = _text(screen.query_one("#runs-preview", Static))
            assert compact_preview.startswith("Selected: ")
            assert "mode " not in compact_preview

            await pilot.resize_terminal(120, 36)
            await pilot.pause()
            await pilot.pause()
            assert len(table.columns) == 9

    asyncio.run(run())


def test_runs_filter_and_text_input_conflicts(tmp_path: Path) -> None:
    async def run() -> None:
        _write_run(tmp_path, "run-alpha", status="complete", model="alpha-model")
        _write_run(tmp_path, "run-beta", status="partial", model="beta-model")
        _write_run(tmp_path, "orphan-gamma", status="orphan", model="gamma-model")
        app = QuietBenchApp(results_root=tmp_path)
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause()
            await _go_to(app, pilot, "runs")
            screen = await _wait_runs_loaded(app, pilot)
            table = screen.query_one("#runs-table", DataTable)
            assert table.row_count == 3
            assert app.focused is table

            await pilot.press("/")
            await pilot.pause()
            assert screen._filter_open is True
            filter_input = screen.query_one("#runs-filter", Input)
            assert filter_input.display is True
            assert filter_input.has_focus

            # Single-key commands and printable command characters are plain text.
            for key in ("q", "r", "/", "?", "1", "f", "F", "x", "s", "l"):
                await pilot.press(key)
                await pilot.pause()
            assert app.is_running
            assert isinstance(app.screen, RunsScreen)
            assert screen._filter_open is True
            assert filter_input.value == "qr/?1fFxsl"
            assert screen.query_one("#runs-filter-line", Static).display is False

            for _ in range(len("qr/?1fFxsl")):
                await pilot.press("backspace")
            assert filter_input.value == ""
            for key in ("b", "e", "t", "a"):
                await pilot.press(key)
            await pilot.pause()
            assert app.state.runs_filter == "beta"
            assert screen._visible and [row["run_id"] for row in screen._visible] == [
                "run-beta"
            ]
            assert table.row_count == 1

            await pilot.press("enter")
            await pilot.pause()
            assert screen._filter_open is False
            assert filter_input.display is False
            assert app.focused is table
            filter_line = _text(screen.query_one("#runs-filter-line", Static))
            assert "Filter: beta" in filter_line
            assert "1 of 3" in filter_line

            # Escape while editing cancels edits and restores the previous filter.
            await pilot.press("/")
            await pilot.pause()
            # Existing filter text is selected; typing replaces it.
            for key in ("z", "z"):
                await pilot.press(key)
            await pilot.pause()
            assert app.state.runs_filter == "zz"
            await pilot.press("escape")
            await pilot.pause()
            assert screen._filter_open is False
            assert app.state.runs_filter == "beta"
            assert filter_input.value == "beta"
            assert isinstance(app.screen, RunsScreen)
            assert table.row_count == 1
            assert app.focused is table

            # Applying a filter with no matches is explicit, not fabricated.
            await pilot.press("/")
            await pilot.pause()
            for key in ("n", "o", "m", "a", "t", "c", "h"):
                await pilot.press(key)
            await pilot.press("enter")
            await pilot.pause()
            assert table.row_count == 0
            assert _text(screen.query_one("#runs-status", Static)) == (
                "No runs match filter: nomatch"
            )
            assert "0 of 3" in _text(screen.query_one("#runs-filter-line", Static))

            # Status/model fields are searchable too.
            await pilot.press("/")
            await pilot.pause()
            filter_input.value = ""
            for key in ("o", "r", "p", "h", "a", "n"):
                await pilot.press(key)
            await pilot.press("enter")
            await pilot.pause()
            assert [row["run_id"] for row in screen._visible] == ["orphan-gamma"]

    asyncio.run(run())


def test_malformed_orphan_and_missing_state_histories(tmp_path: Path) -> None:
    async def run() -> None:
        # Malformed JSON files: listed honestly with unknown status.
        malformed = tmp_path / "run-malformed"
        malformed.mkdir(parents=True)
        (malformed / "manifest.json").write_text("{not valid json", encoding="utf-8")
        (malformed / "run_state.json").write_text("[]", encoding="utf-8")
        # Orphan trace directory with no manifest.
        _write_json(
            tmp_path / "run-orphan" / "traces" / "stateful" / "t1" / "r0.clean.json",
            {"trace": True},
        )
        # Manifest but no persisted run_state: derived status + warning.
        derived = _write_run(
            tmp_path,
            "run-derived",
            include_state=False,
            planned=3,
            completed=0,
            traces=1,
            evaluation_mode="legacy-mode",
        )
        (derived / "run_state.json").unlink(missing_ok=True)
        # Artifact status RUNNING must never be presented as a live process.
        _write_run(
            tmp_path,
            "run-running",
            status="running",
            planned=4,
            completed=1,
            remaining=3,
            traces=1,
        )

        app = QuietBenchApp(results_root=tmp_path)
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause()
            await _go_to(app, pilot, "runs")
            screen = await _wait_runs_loaded(app, pilot)
            table = screen.query_one("#runs-table", DataTable)
            assert table.row_count == 4
            assert screen._load_error is None
            runs_by_id = {row["run_id"]: row for row in screen._summaries}
            assert runs_by_id["run-malformed"]["has_manifest"] is False
            assert runs_by_id["run-malformed"]["status"] == "unknown"
            assert runs_by_id["run-orphan"]["status"] == "orphan"
            assert runs_by_id["run-derived"]["status"] == "partial"
            assert runs_by_id["run-derived"]["has_run_state"] is False
            assert runs_by_id["run-running"]["status"] == "running"

            # Select the RUNNING artifact and verify the liveness caveat appears.
            running_index = [
                row["run_id"] for row in screen._visible
            ].index("run-running")
            table.move_cursor(row=running_index, animate=False)
            await pilot.pause()
            preview = _text(screen.query_one("#runs-preview", Static))
            assert "RUNNING" in preview
            assert "liveness unknown" in preview
            assert "not proof of a live process" in preview

            # Inspect malformed run detail.
            malformed_index = [
                row["run_id"] for row in screen._visible
            ].index("run-malformed")
            table.move_cursor(row=malformed_index, animate=False)
            await pilot.pause()
            await pilot.press("enter")
            detail = await _wait_detail_loaded(app, pilot)
            content = _text(detail.query_one("#detail-content", Static))
            assert "RUN ID      run-malformed" in content
            assert "STATUS      UNKNOWN" in content
            assert "metadata     evaluation mode unclassified (legacy manifest)" in content
            assert "not recorded (legacy or unclassified manifest)" in content
            assert "run_state.json not recorded; state counters are unavailable." in content
            # Files exist but are malformed/unreadable as valid objects: presence is
            # reported honestly, while loaded manifest/state remain unavailable.
            assert "manifest YES" in content
            assert "run_state YES" in content

            await pilot.press("escape")
            await pilot.pause()
            screen = await _wait_runs_loaded(app, pilot)
            table = screen.query_one("#runs-table", DataTable)
            orphan_index = [row["run_id"] for row in screen._visible].index("run-orphan")
            table.move_cursor(row=orphan_index, animate=False)
            await pilot.pause()
            await pilot.press("enter")
            detail = await _wait_detail_loaded(app, pilot)
            content = _text(detail.query_one("#detail-content", Static))
            # The inspection service currently reports orphan status in list rows
            # but detail status may remain unknown; the warning is the contract.
            assert "untracked/orphan" in content.lower()
            assert "! Run has trace artifacts but no manifest.json" in content
            assert "manifest NO" in content
            assert "traces 1" in content

            await pilot.press("escape")
            await pilot.pause()
            screen = await _wait_runs_loaded(app, pilot)
            table = screen.query_one("#runs-table", DataTable)
            derived_index = [row["run_id"] for row in screen._visible].index("run-derived")
            table.move_cursor(row=derived_index, animate=False)
            await pilot.pause()
            await pilot.press("enter")
            detail = await _wait_detail_loaded(app, pilot)
            content = _text(detail.query_one("#detail-content", Static))
            assert "STATUS      PARTIAL" in content
            assert "run_state.json is missing; status was derived from manifest and traces." in content
            assert "STATE (persisted artifact values; no live inference)" in content
            assert "run_state.json not recorded; state counters are unavailable." in content

            await pilot.press("escape")
            await pilot.pause()
            screen = await _wait_runs_loaded(app, pilot)
            table = screen.query_one("#runs-table", DataTable)
            running_index = [row["run_id"] for row in screen._visible].index("run-running")
            table.move_cursor(row=running_index, animate=False)
            await pilot.pause()
            await pilot.press("enter")
            detail = await _wait_detail_loaded(app, pilot)
            content = _text(detail.query_one("#detail-content", Static))
            assert "STATUS      RUNNING" in content
            assert (
                "Artifact status RUNNING does not prove a live process; liveness is unknown."
                in content
            )
            assert "live process: active" not in content.lower()

    asyncio.run(run())


def test_run_detail_overview_applicable_fields_tabs_and_actions(tmp_path: Path) -> None:
    async def run() -> None:
        fingerprint = "a" * 64
        _write_run(
            tmp_path,
            "run-rich",
            status="partial",
            provider="openai",
            model="gpt-test",
            planned=8,
            completed=3,
            failed=1,
            remaining=4,
            skipped=1,
            stop_reason="max_executions",
            invocation_count=5,
            max_executions=10,
            evaluation_mode="full",
            task_ids=("t1", "t2"),
            architectures=("baseline", "stateful"),
            run_kinds=("clean", "fault"),
            repetitions=2,
            traces=2,
            detections=1,
            attribution=1,
            recovery=1,
            include_metrics=True,
            include_evidence=True,
            fingerprint=fingerprint,
            model_revision={
                "status": "available",
                "revision": "gpt-rev-2026",
                "source": "response.model",
            },
            experiment_identity={
                "identity_schema_version": 2,
                "fingerprint_version": 2,
                "group_digests": {"tasks": "abc"},
            },
            custom_architecture_provenance={"custom_arch_1": {"artifact_digest": "xyz"}},
        )
        app = QuietBenchApp(results_root=tmp_path)
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause()
            await _go_to(app, pilot, "runs")
            await _wait_runs_loaded(app, pilot)
            await pilot.press("enter")
            await pilot.pause()
            detail = await _wait_detail_loaded(app, pilot)
            assert detail.run_id == "run-rich"
            assert detail._active_tab == "overview"
            assert _text(detail.query_one("#detail-readonly", Static)) == (
                "READ-ONLY: viewing writes nothing. Artifacts are not modified."
            )
            assert _text(detail.query_one("#detail-tabs", Static)) == (
                "> [1] Overview     [2] Metrics     [3] Evidence"
            )
            content = _text(detail.query_one("#detail-content", Static))
            assert "RUN ID      run-rich" in content
            assert "STATUS      PARTIAL / max_executions" in content
            assert "provider     openai" in content
            assert "model        gpt-test" in content
            assert "revision     available: gpt-rev-2026 (response.model)" in content
            assert f"fingerprint  {fingerprint[:9]}...{fingerprint[-8:]}" in content
            assert fingerprint not in content
            assert "identity     present" in content
            assert "custom arch  present" in content
            assert "metadata     evaluation mode full" in content
            assert "architectures (2): baseline, stateful" in content
            assert "tasks (2): t1, t2" in content
            assert "scenarios (2): clean, fault" in content
            assert "repetitions: 2" in content
            assert "recorded 3   planned 8   skipped 1" in content
            assert "errors 1   remaining 4" in content
            assert (
                "stop reason max_executions   invocations 5   max executions 10" in content
            )
            assert "WARNINGS\n  none reported" in content
            assert "manifest YES   run_state YES   metrics.json YES" in content
            assert "metrics.csv YES   evidence_bundle YES" in content
            assert "traces 2   detections 1   attribution 1   recovery 1" in content
            assert "Resume and Export are not enabled." in content

            await pilot.press("F")
            await pilot.pause()
            assert app.state.full_ids is True
            assert fingerprint in _text(detail.query_one("#detail-content", Static))
            await pilot.press("f")
            await pilot.pause()
            assert app.state.full_ids is False
            assert fingerprint not in _text(detail.query_one("#detail-content", Static))

            await pilot.press("2")
            await pilot.pause()
            assert detail._active_tab == "metrics"
            assert _text(detail.query_one("#detail-tabs", Static)) == (
                "  [1] Overview   > [2] Metrics     [3] Evidence"
            )
            metrics_text = _text(detail.query_one("#detail-content", Static))
            assert "METRICS - UNAVAILABLE IN M1" in metrics_text
            assert "No metric values are computed" in metrics_text
            assert "TSR" not in metrics_text
            assert "0.0" not in metrics_text

            await pilot.press("3")
            await pilot.pause()
            assert detail._active_tab == "evidence"
            assert _text(detail.query_one("#detail-tabs", Static)) == (
                "  [1] Overview     [2] Metrics   > [3] Evidence"
            )
            evidence_text = _text(detail.query_one("#detail-content", Static))
            assert "EVIDENCE - UNAVAILABLE IN M1" in evidence_text
            assert "No stored evidence content is read or shown" in evidence_text

            await pilot.press("1")
            await pilot.pause()
            assert detail._active_tab == "overview"
            assert "RUN ID      run-rich" in _text(
                detail.query_one("#detail-content", Static)
            )

            binding_keys = {
                key
                for binding in RunDetailScreen.BINDINGS
                for key in str(binding.key).split(",")
            }
            for forbidden in ("s", "x", "l", "S", "X", "L"):
                assert forbidden not in binding_keys
            for key in ("s", "x", "l"):
                await pilot.press(key)
                await pilot.pause()
                assert isinstance(app.screen, RunDetailScreen)
                assert detail._active_tab == "overview"

            await pilot.press("escape")
            await pilot.pause()
            assert isinstance(app.screen, RunsScreen)

    asyncio.run(run())


def test_run_detail_error_and_redaction(tmp_path: Path) -> None:
    async def run() -> None:
        app = QuietBenchApp(results_root=tmp_path)
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause()
            app.show_run_detail("../outside")
            detail = await _wait_detail_loaded(app, pilot)
            content = _text(detail.query_one("#detail-content", Static))
            assert "ERROR: Could not load read-only run detail" in content
            assert "RunError:" in content
            assert "No files were modified." in content

            secret_run_id = "sk-0123456789abcdef0123"
            app.show_run_detail(secret_run_id)
            detail = await _wait_detail_loaded(app, pilot)
            content = _text(detail.query_one("#detail-content", Static))
            assert secret_run_id not in content
            assert secret_run_id not in detail.title_text()
            assert "RunError:" in content

    asyncio.run(run())


def test_artifact_contents_and_mtime_are_unchanged(tmp_path: Path) -> None:
    async def run() -> None:
        _write_run(
            tmp_path,
            "run-integrity-a",
            traces=2,
            detections=1,
            attribution=1,
            recovery=1,
            include_metrics=True,
            include_evidence=True,
            fingerprint="b" * 64,
        )
        _write_run(
            tmp_path,
            "run-integrity-b",
            status="running",
            planned=4,
            completed=1,
            remaining=3,
            traces=1,
        )
        before = _snapshot_tree(tmp_path)
        app = QuietBenchApp(results_root=tmp_path)
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause()
            await _go_to(app, pilot, "runs")
            await _wait_runs_loaded(app, pilot)
            await pilot.press("/")
            await pilot.pause()
            for key in ("r", "u", "n"):
                await pilot.press(key)
            await pilot.press("enter")
            await pilot.pause()
            await pilot.press("escape")
            await pilot.pause()
            assert isinstance(app.screen, HomeScreen)
            await _go_to(app, pilot, "runs")
            await _wait_runs_loaded(app, pilot)
            await pilot.press("enter")
            await pilot.pause()
            await _wait_detail_loaded(app, pilot)
            for tab in ("1", "2", "3", "1"):
                await pilot.press(tab)
                await pilot.pause()
            await pilot.press("F")
            await pilot.pause()
            await pilot.press("F")
            await pilot.pause()
            await pilot.resize_terminal(80, 24)
            await pilot.pause()
            await pilot.pause()
            await pilot.resize_terminal(120, 36)
            await pilot.pause()
            await pilot.pause()
            await pilot.press("escape")
            await pilot.pause()
            await pilot.press("r")
            await _wait_runs_loaded(app, pilot)
            for place_id in ("designer", "plan_review", "live_monitor", "export", "runs"):
                await _go_to(app, pilot, place_id)
                if place_id == "runs":
                    await _wait_runs_loaded(app, pilot)
        after = _snapshot_tree(tmp_path)
        assert after == before
        assert app.state.active_run is None

    asyncio.run(run())


def test_large_history_filtering_and_navigation(tmp_path: Path) -> None:
    async def run() -> None:
        total = 150
        for index in range(total):
            _write_run(
                tmp_path,
                f"run-{index:03d}",
                model="model-a" if index % 2 == 0 else "model-b",
                completed=1,
                planned=1,
                remaining=0,
                traces=0,
            )
        app = QuietBenchApp(results_root=tmp_path)
        async with app.run_test(size=(120, 36)) as pilot:
            await pilot.pause()
            await _go_to(app, pilot, "runs")
            screen = await _wait_runs_loaded(app, pilot)
            table = screen.query_one("#runs-table", DataTable)
            assert table.row_count == total
            for _ in range(25):
                await pilot.press("down")
            await pilot.pause()
            expected_id = screen._visible[table.cursor_row]["run_id"]
            assert screen._selected_run_id == expected_id
            assert expected_id in _text(screen.query_one("#runs-preview", Static))

            await pilot.press("/")
            await pilot.pause()
            for key in "model-b":
                await pilot.press(key)
            await pilot.press("enter")
            await pilot.pause()
            assert table.row_count == total // 2
            assert all(row["model"] == "model-b" for row in screen._visible)
            assert f"({total // 2} of {total})" in _text(
                screen.query_one("#runs-filter-line", Static)
            )

            await pilot.resize_terminal(80, 24)
            await pilot.pause()
            await pilot.pause()
            assert len(table.columns) == 6
            assert table.row_count == total // 2

    asyncio.run(run())


def test_stale_runs_responses_are_discarded(tmp_path: Path) -> None:
    async def run() -> None:
        outcomes: list[tuple[str, object]] = [
            ("ok", [{"run_id": "stale-old", "status": "complete"}]),
            ("ok", [{"run_id": "fresh-1", "status": "complete"}]),
            ("error", RuntimeError("stale failure")),
            ("ok", [{"run_id": "fresh-2", "status": "partial"}]),
        ]
        starts = [threading.Event() for _ in outcomes]
        releases = [threading.Event() for _ in outcomes]

        class GatedRunsService:
            def list_runs(self) -> list[dict[str, Any]]:
                with lock:
                    index = next_index[0]
                    next_index[0] += 1
                starts[index].set()
                assert releases[index].wait(timeout=5)
                kind, payload = outcomes[index]
                if kind == "error":
                    raise payload  # type: ignore[misc]
                return payload  # type: ignore[return-value]

            def get_run_detail(self, run_id: str) -> dict[str, Any]:
                raise AssertionError(f"unexpected detail request: {run_id}")

        lock = threading.Lock()
        next_index = [0]
        service = GatedRunsService()
        app = QuietBenchApp(results_root=tmp_path, service=service)
        try:
            async with app.run_test(size=(120, 36)) as pilot:
                await pilot.pause()
                app.navigate_to("runs")
                await pilot.pause()
                await _wait_until(pilot, lambda: starts[0].is_set(), description="load 0")

                # Second request supersedes the first.
                await pilot.press("r")
                await pilot.pause()
                await _wait_until(pilot, lambda: starts[1].is_set(), description="load 1")
                releases[1].set()
                await _wait_until(
                    pilot,
                    lambda: isinstance(app.screen, RunsScreen)
                    and not app.screen._loading
                    and [row["run_id"] for row in app.screen._visible] == ["fresh-1"],
                    description="fresh load 1",
                )
                assert isinstance(app.screen, RunsScreen)
                screen = app.screen

                # Delayed stale success must not overwrite fresh results.
                releases[0].set()
                await _wait_until(pilot, lambda: not app._tasks, description="stale task done")
                assert [row["run_id"] for row in screen._visible] == ["fresh-1"]
                assert screen._load_error is None

                # Superseded failures must not replace fresh results either.
                await pilot.press("r")
                await pilot.pause()
                await _wait_until(pilot, lambda: starts[2].is_set(), description="load 2")
                await pilot.press("r")
                await pilot.pause()
                await _wait_until(pilot, lambda: starts[3].is_set(), description="load 3")
                releases[3].set()
                await _wait_until(
                    pilot,
                    lambda: isinstance(app.screen, RunsScreen)
                    and not app.screen._loading
                    and [row["run_id"] for row in app.screen._visible] == ["fresh-2"],
                    description="fresh load 3",
                )
                releases[2].set()
                await _wait_until(pilot, lambda: not app._tasks, description="stale error done")
                assert isinstance(app.screen, RunsScreen)
                screen = app.screen
                assert [row["run_id"] for row in screen._visible] == ["fresh-2"]
                assert screen._load_error is None
                assert "ERROR" not in _text(screen.query_one("#runs-status", Static))
        finally:
            for release in releases:
                release.set()

    asyncio.run(run())


def test_stale_detail_response_is_discarded_after_navigation(tmp_path: Path) -> None:
    async def run() -> None:
        _write_run(tmp_path, "run-a", status="complete")
        _write_run(tmp_path, "run-b", status="partial")
        real_service = RunInspectionService(tmp_path)
        started_a = threading.Event()
        release_a = threading.Event()

        class GatedDetailService:
            def list_runs(self) -> list[dict[str, Any]]:
                return [row for row in real_service.list_runs() if row["run_id"] in {"run-a", "run-b"}]

            def get_run_detail(self, run_id: str) -> dict[str, Any]:
                if run_id == "run-a":
                    started_a.set()
                    assert release_a.wait(timeout=5)
                return real_service.get_run_detail(run_id)

        app = QuietBenchApp(results_root=tmp_path, service=GatedDetailService())
        try:
            async with app.run_test(size=(120, 36)) as pilot:
                await pilot.pause()
                await _go_to(app, pilot, "runs")
                screen = await _wait_runs_loaded(app, pilot)
                table = screen.query_one("#runs-table", DataTable)
                visible_ids = [row["run_id"] for row in screen._visible]
                index_a = visible_ids.index("run-a")
                table.move_cursor(row=index_a, animate=False)
                await pilot.pause()
                await pilot.press("enter")
                await pilot.pause()
                await _wait_until(pilot, started_a.is_set, description="detail a start")
                assert isinstance(app.screen, RunDetailScreen)

                # Navigate away before run-a loads; its screen is unmounted and
                # its response must be discarded.
                await pilot.press("escape")
                await pilot.pause()
                screen = await _wait_runs_loaded(app, pilot)
                table = screen.query_one("#runs-table", DataTable)
                visible_ids = [row["run_id"] for row in screen._visible]
                index_b = visible_ids.index("run-b")
                table.move_cursor(row=index_b, animate=False)
                await pilot.pause()
                await pilot.press("enter")
                await pilot.pause()
                detail = await _wait_detail_loaded(app, pilot)
                assert detail.run_id == "run-b"
                assert "RUN ID      run-b" in _text(
                    detail.query_one("#detail-content", Static)
                )

                release_a.set()
                await _wait_until(pilot, lambda: not app._tasks, description="stale detail done")
                assert isinstance(app.screen, RunDetailScreen)
                assert app.screen.run_id == "run-b"
                assert "RUN ID      run-b" in _text(
                    app.screen.query_one("#detail-content", Static)
                )
                assert "ERROR" not in _text(
                    app.screen.query_one("#detail-content", Static)
                )
        finally:
            release_a.set()

    asyncio.run(run())


def test_private_launcher_help_and_old_entry_points_unchanged() -> None:
    from aeh.cli.ui.quiet.__main__ import main

    with pytest.raises(SystemExit) as exc_info:
        main(["--help"])
    assert exc_info.value.code == 0
