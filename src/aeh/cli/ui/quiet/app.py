"""Quiet Bench Textual shell: inspection, preview, launch and live monitor."""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from textual.app import App
from textual.binding import Binding
from textual.screen import Screen

from aeh.cli.ui.quiet.format import (
    format_active_run_strip,
    redact,
)
from aeh.cli.ui.quiet.launch import (
    PlanChangedError,
    launch_kwargs_from_preview,
    preview_kwargs,
    previews_match,
)
from aeh.cli.ui.quiet.modals import (
    HelpModal,
    PlacesModal,
    QuietModal,
    QuitActiveRunModal,
)
from aeh.cli.ui.quiet.plan import (
    draft_signature,
    tier_ack_satisfied,
    workload_tier,
)
from aeh.cli.ui.quiet.screens import (
    DesignerScreen,
    ExportScreen,
    HomeScreen,
    LiveMonitorScreen,
    PlanReviewScreen,
    RunDetailScreen,
    RunsScreen,
)
from aeh.cli.ui.quiet.state import (
    PLACE_BY_ID,
    ActiveRunState,
    AsyncGate,
    DesignerDraft,
    UiState,
)
from aeh.cli.ui.quiet.widgets import ActiveRunStrip
from aeh.services.catalog import CatalogService
from aeh.services.experiments import ExperimentService
from aeh.services.inspection import RunInspectionService
from aeh.services.runs import RunExecutionService

THEME_PATH = Path(__file__).with_name("theme.tcss")


class QuietBenchApp(App[None]):
    """Quiet, keyboard-first shell. Preview and inspection stay read-only."""

    CSS_PATH = THEME_PATH
    TITLE = "EVAN"
    SUB_TITLE = "Quiet Bench"
    ENABLE_COMMAND_PALETTE = False
    BINDINGS = [  # noqa: RUF012
        Binding("ctrl+p", "open_places", "Places", show=False),
        Binding("f2", "open_places", "Places", show=False),
        Binding("question_mark", "show_help", "Help", show=False),
        Binding("q", "quit_app", "Quit", show=False),
    ]

    def __init__(
        self,
        results_root: str | Path = "results",
        *,
        service: Any | None = None,
        run_service: Any | None = None,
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
        self.run_service = (
            run_service
            if run_service is not None
            else RunExecutionService(
                results_root=self.results_root,
                experiment_service=self.experiment_service,
            )
        )
        self._tasks: set[asyncio.Task[Any]] = set()
        self._launching = False
        self._cancel_pending_job_id: str | None = None
        self._monitor_task: asyncio.Task[Any] | None = None
        self._subscription: Any | None = None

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

    # ------------------------------------------------------------------
    # App-scoped active run state and truthful views
    # ------------------------------------------------------------------

    def apply_active_run_strip(self, strip: ActiveRunStrip) -> None:
        active = self.state.active_run
        if active is None:
            strip.clear_active()
            return
        width = max(10, self.size.width - 2)
        strip.set_active(format_active_run_strip(active), width=width)

    def refresh_active_run_views(self) -> None:
        with contextlib.suppress(Exception):
            strip = self.screen.query_one("#active-run-strip", ActiveRunStrip)
            self.apply_active_run_strip(strip)
        if isinstance(self.screen, LiveMonitorScreen):
            self.screen.refresh_live_monitor()
        elif getattr(self.screen, "place_id", None) == "plan_review":
            with contextlib.suppress(Exception):
                self.screen._refresh_confirm_state()  # type: ignore[attr-defined]

    def _close_subscription(self) -> None:
        subscription = self._subscription
        self._subscription = None
        if subscription is not None:
            with contextlib.suppress(Exception):
                subscription.close()

    def _begin_monitoring(self, job: Mapping[str, Any]) -> None:
        job_id = str(job.get("job_id") or "")
        if not job_id:
            return
        previous = self._monitor_task
        if previous is not None and not previous.done():
            previous.cancel()
        self._close_subscription()
        active = ActiveRunState(job_id=job_id)
        active.apply_snapshot(job)
        self.state.active_run = active
        try:
            subscription = self.run_service.subscribe(job_id, after=0)
        except Exception as exc:  # noqa: BLE001 - monitor error is shown truthfully
            active.monitor_error = redact(f"{type(exc).__name__}: {exc}")
            self._monitor_task = None
            self.refresh_active_run_views()
            return
        self._subscription = subscription
        task = asyncio.create_task(self._monitor_job(active, subscription))
        self._monitor_task = task
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        self.refresh_active_run_views()

    def _poll_subscription(
        self, subscription: Any, job_id: str
    ) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        event = subscription.poll(timeout=0.1)
        snapshot = self.run_service.get_job(job_id)
        return event, snapshot

    async def _monitor_job(self, active: ActiveRunState, subscription: Any) -> None:
        try:
            while self.state.active_run is active:
                try:
                    event, snapshot = await asyncio.to_thread(
                        self._poll_subscription, subscription, active.job_id
                    )
                except asyncio.CancelledError:
                    raise
                except Exception as exc:  # noqa: BLE001 - surfaced in monitor
                    active.monitor_error = redact(f"{type(exc).__name__}: {exc}")
                    self.refresh_active_run_views()
                    break
                if isinstance(snapshot, Mapping):
                    active.apply_snapshot(snapshot)
                if event is not None:
                    active.apply_event(event)
                self.refresh_active_run_views()
                if isinstance(snapshot, Mapping) and active.is_terminal and event is None:
                    break
        finally:
            with contextlib.suppress(Exception):
                subscription.close()
            if self._subscription is subscription:
                self._subscription = None

    def launch_reviewed_plan(
        self,
        draft: DesignerDraft,
        reviewed: Mapping[str, Any],
        on_complete: Callable[[bool, str], None],
    ) -> bool:
        """Revalidate a reviewed plan off-loop, then launch via RunExecutionService."""
        if self._launching:
            on_complete(False, "A launch is already in progress. Wait for it to resolve.")
            return False
        active = self.state.active_run
        if active is not None and active.is_live:
            on_complete(
                False,
                "A run is already active in this session. Wait for it to finish "
                "or cancel it before launching another.",
            )
            return False
        preview = self.state.preview
        current = preview.result
        self_sig = draft_signature(self.state.draft)
        if (
            preview.status != "ready"
            or preview.signature != self_sig
            or not isinstance(current, dict)
            or draft_signature(draft) != self_sig
        ):
            on_complete(
                False,
                "No current preview for this draft. Return to Designer, run Preview, "
                "and review the plan again.",
            )
            return False
        if not previews_match(reviewed, current):
            on_complete(
                False,
                "Reviewed plan no longer matches the current preview. Re-run Preview "
                "and review again.",
            )
            return False
        tier = workload_tier(current)
        if not tier_ack_satisfied(
            tier,
            acknowledged=self.state.plan_acknowledged,
            typed=self.state.plan_confirm_text,
        ):
            on_complete(
                False,
                "Confirmation is incomplete for the selected workload tier. "
                "Complete the required confirmation before launching.",
            )
            return False

        try:
            preview_args = preview_kwargs(draft)
        except Exception as exc:  # noqa: BLE001 - surfaced as launch error
            on_complete(
                False,
                "Launch blocked: " + redact(f"{type(exc).__name__}: {exc}"),
            )
            return False
        self._launching = True
        reviewed_copy = dict(reviewed)

        def revalidate() -> dict[str, Any]:
            fresh = self.experiment_service.preview(**preview_args)
            if not isinstance(fresh, dict) or not previews_match(reviewed_copy, fresh):
                raise PlanChangedError(
                    "Preview changed during launch revalidation. Re-run Preview and "
                    "review the updated plan before launching."
                )
            return fresh

        def validated(_fresh: object) -> None:
            if draft_signature(self.state.draft) != self_sig:
                self._launching = False
                on_complete(
                    False,
                    "Draft changed before launch. Re-run Preview and review again.",
                )
                return
            current_now = self.state.preview
            active_now = self.state.active_run
            if active_now is not None and active_now.is_live:
                self._launching = False
                on_complete(
                    False,
                    "A run is already active in this session. Wait for it to finish or cancel it.",
                )
                return
            if (
                current_now.status != "ready"
                or current_now.signature != self_sig
                or not isinstance(current_now.result, dict)
                or not previews_match(reviewed_copy, current_now.result)
            ):
                self._launching = False
                on_complete(
                    False,
                    "Preview changed before launch. Re-run Preview and review again.",
                )
                return
            tier_now = workload_tier(current_now.result)
            if not tier_ack_satisfied(
                tier_now,
                acknowledged=self.state.plan_acknowledged,
                typed=self.state.plan_confirm_text,
            ):
                self._launching = False
                on_complete(
                    False,
                    "Confirmation is no longer complete. Re-confirm before launching.",
                )
                return
            launch_args = launch_kwargs_from_preview(preview_args)

            def start() -> dict[str, Any]:
                return self.run_service.start_run(background=True, **launch_args)

            def started(job: object) -> None:
                self._launching = False
                if not isinstance(job, dict) or not job.get("job_id"):
                    on_complete(
                        False,
                        "Launch failed: execution service returned no job identifier.",
                    )
                    return
                self._begin_monitoring(job)
                on_complete(
                    True,
                    f"Run queued (job {redact(str(job['job_id'])[:12])}). "
                    "Monitoring in Live Monitor.",
                )

            def start_error(exc: BaseException) -> None:
                self._launching = False
                on_complete(
                    False,
                    f"Launch failed: {redact(f'{type(exc).__name__}: {exc}')}",
                )

            self.background("run-launch-start", start, started, start_error)

        def revalidate_error(exc: BaseException) -> None:
            self._launching = False
            message = f"{type(exc).__name__}: {exc}"
            on_complete(False, "Launch blocked: " + redact(message))

        self.background("run-launch", revalidate, validated, revalidate_error)
        return True

    def request_cancel_active_run(self) -> None:
        active = self.state.active_run
        if active is None or not active.is_live or active.cancel_requested:
            return
        job_id = active.job_id
        if self._cancel_pending_job_id == job_id:
            return
        self._cancel_pending_job_id = job_id

        def work() -> dict[str, Any]:
            return self.run_service.cancel_job(job_id)

        def ok(job: object) -> None:
            if self._cancel_pending_job_id == job_id:
                self._cancel_pending_job_id = None
            current = self.state.active_run
            if current is not None and current.job_id == job_id and isinstance(job, Mapping):
                current.apply_snapshot(job)
                self.refresh_active_run_views()

        def err(exc: BaseException) -> None:
            if self._cancel_pending_job_id == job_id:
                self._cancel_pending_job_id = None
            current = self.state.active_run
            if current is not None and current.job_id == job_id:
                current.monitor_error = redact(f"cancel failed: {type(exc).__name__}: {exc}")
                self.refresh_active_run_views()

        self.background("run-cancel", work, ok, err)

    def action_quit_app(self) -> None:
        if isinstance(self.screen, QuietModal):
            return
        active = self.state.active_run
        if active is not None and active.is_live:
            self.push_screen(
                QuitActiveRunModal(format_active_run_strip(active)),
                callback=self._quit_choice,
            )
            return
        self._exit_now()

    def _quit_choice(self, confirmed: bool | None) -> None:
        if confirmed:
            self._exit_now()

    def _exit_now(self) -> None:
        active = self.state.active_run
        if active is not None and active.is_live:
            with contextlib.suppress(Exception):
                self.run_service.cancel_job(active.job_id)
        self._close_subscription()
        self.exit()

    def on_unmount(self) -> None:
        self.async_gate.invalidate_all()
        self._close_subscription()
        for task in list(self._tasks):
            task.cancel()
        active = self.state.active_run
        if active is not None and active.is_live:
            with contextlib.suppress(Exception):
                self.run_service.cancel_job(active.job_id)
