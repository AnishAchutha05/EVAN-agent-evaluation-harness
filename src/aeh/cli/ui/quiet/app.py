"""Quiet Bench Textual shell (M1: read-only Runs and Run Detail Overview)."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from pathlib import Path
from typing import Any

from textual.app import App
from textual.binding import Binding
from textual.screen import Screen

from aeh.cli.ui.quiet.modals import HelpModal, PlacesModal, QuietModal
from aeh.cli.ui.quiet.screens import (
    DesignerScreen,
    ExportScreen,
    HomeScreen,
    LiveMonitorScreen,
    PlanReviewScreen,
    RunDetailScreen,
    RunsScreen,
)
from aeh.cli.ui.quiet.state import PLACE_BY_ID, AsyncGate, UiState
from aeh.services.catalog import CatalogService
from aeh.services.experiments import ExperimentService
from aeh.services.inspection import RunInspectionService

THEME_PATH = Path(__file__).with_name("theme.tcss")


class QuietBenchApp(App[None]):
    """Quiet, keyboard-first shell. Nothing here writes artifacts."""

    CSS_PATH = THEME_PATH
    TITLE = "EVAN"
    SUB_TITLE = "Quiet Bench"
    ENABLE_COMMAND_PALETTE = False
    BINDINGS = [  # noqa: RUF012
        Binding("ctrl+p", "open_places", "Places", show=False),
        Binding("question_mark", "show_help", "Help", show=False),
        Binding("q", "quit_app", "Quit", show=False),
    ]

    def __init__(
        self,
        results_root: str | Path = "results",
        *,
        service: Any | None = None,
    ) -> None:
        super().__init__()
        self.results_root = Path(results_root)
        self.state = UiState(results_root=self.results_root)
        self.async_gate = AsyncGate()
        self.inspection_service = (
            service if service is not None else RunInspectionService(self.results_root)
        )
        self.catalog_service = CatalogService()
        self.experiment_service = ExperimentService()
        self._tasks: set[asyncio.Task[Any]] = set()

    def get_default_screen(self) -> Screen[None]:
        return HomeScreen()

    def on_mount(self) -> None:
        # Textual's default-mode screen starts without a result callback, which
        # switch_screen() expects when it replaces the top screen.
        if not getattr(self.screen, "_result_callbacks", None):
            self.screen._push_result_callback(self.screen, None)

    def background(
        self,
        key: str,
        operation: Callable[[], Any],
        on_success: Callable[[Any], None],
        on_error: Callable[[BaseException], None],
    ) -> None:
        """Run blocking service work off the UI loop and discard stale results."""

        token = self.async_gate.issue(key)

        async def runner() -> None:
            try:
                result = await asyncio.to_thread(operation)
            except Exception as exc:  # noqa: BLE001 - surfaced as UI error state
                if self.async_gate.is_current(key, token):
                    on_error(exc)
            else:
                if self.async_gate.is_current(key, token):
                    on_success(result)

        task = asyncio.create_task(runner())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def navigate_to(self, place_id: str, run_id: str | None = None) -> None:
        if place_id not in PLACE_BY_ID:
            return
        screen: Screen[None]
        if place_id == "home":
            screen = HomeScreen()
        elif place_id == "designer":
            screen = DesignerScreen()
        elif place_id == "runs":
            screen = RunsScreen()
        elif place_id == "run_detail":
            selected = run_id if run_id is not None else self.state.selected_run_id
            screen = RunDetailScreen(selected)
        elif place_id == "plan_review":
            screen = PlanReviewScreen()
        elif place_id == "live_monitor":
            screen = LiveMonitorScreen()
        else:
            screen = ExportScreen()
        self.switch_screen(screen)

    def show_run_detail(self, run_id: str) -> None:
        self.state.selected_run_id = run_id
        self.navigate_to("run_detail", run_id)

    def action_open_places(self) -> None:
        if isinstance(self.screen, QuietModal):
            return
        current = getattr(self.screen, "place_id", None)
        self.push_screen(
            PlacesModal(current_place=current),
            callback=self._place_selected,
        )

    def _place_selected(self, place_id: str | None) -> None:
        if place_id is None:
            return
        self.navigate_to(place_id)

    def action_show_help(self) -> None:
        if isinstance(self.screen, QuietModal):
            return
        self.push_screen(HelpModal())

    def action_quit_app(self) -> None:
        self.exit()

    def on_unmount(self) -> None:
        self.async_gate.invalidate_all()
        for task in list(self._tasks):
            task.cancel()
