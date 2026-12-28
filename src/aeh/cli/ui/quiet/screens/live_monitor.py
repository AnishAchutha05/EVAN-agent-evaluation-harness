"""Live Monitor for the app-scoped in-session run job."""

from __future__ import annotations

import contextlib

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, VerticalScroll
from textual.widgets import Button, Static

from aeh.cli.ui.quiet.format import (
    display_status,
    format_active_run_strip,
    format_monitor_event,
    format_progress_bar,
    one_line,
    redact,
)
from aeh.cli.ui.quiet.modals import CancelRunModal
from aeh.cli.ui.quiet.screens.base import QuietScreen


class LiveMonitorScreen(QuietScreen):
    place_id = "live_monitor"
    screen_label = "Live Monitor"
    scroll_body = True
    BINDINGS = [  # noqa: RUF012
        Binding("c", "cancel_run", "Cancel run", show=False),
    ]

    def compose_body(self) -> ComposeResult:
        yield Static(
            "IN-SESSION MONITOR - state comes from the existing RunExecutionService; "
            "it is not retained after the app exits.",
            id="monitor-banner",
            classes="section-note",
            markup=False,
        )
        yield Static(
            "No active run in this app session.",
            id="monitor-status",
            classes="status-line",
            markup=False,
        )
        yield Static("", id="monitor-progress", classes="workload-box", markup=False)
        yield Static("", id="monitor-summary", classes="panel", markup=False)
        yield Static("", id="monitor-events", classes="panel", markup=False)
        with Horizontal(classes="button-row"):
            yield Button("Cancel run (c)", id="btn-cancel-run", disabled=True)
            yield Button("View Run Detail", id="btn-monitor-detail", disabled=True)
            yield Button("Open Runs", id="btn-monitor-runs")

    def on_mount(self) -> None:
        super().on_mount()
        self.refresh_live_monitor()
        with contextlib.suppress(Exception):
            self.query_one("#body", VerticalScroll).focus()

    def footer_text(self, width: int) -> str:
        if width < 100:
            return "c Cancel  Tab Move  Enter Activate  Esc Home  F2  ? Help  q Quit"
        return (
            "c Request cancellation   Tab/Shift+Tab Move   Enter Activate   "
            "Esc Home   Ctrl+P/F2 Places   ? Help   q Quit"
        )

    def refresh_live_monitor(self) -> None:
        """Render the current app-scoped job state without fabricating values."""
        try:
            status = self.query_one("#monitor-status", Static)
            progress = self.query_one("#monitor-progress", Static)
            summary = self.query_one("#monitor-summary", Static)
            events = self.query_one("#monitor-events", Static)
            cancel_btn = self.query_one("#btn-cancel-run", Button)
            detail_btn = self.query_one("#btn-monitor-detail", Button)
        except Exception:  # noqa: BLE001 - not mounted yet
            return

        active = self.app.state.active_run
        status.set_class(False, "error")
        if active is None:
            status.update("No active run in this app session.")
            progress.update("PROGRESS  unavailable - no in-session job")
            progress.set_class(False, "status-info")
            summary.update(
                "NO ACTIVE RUN\n\n"
                "Launch an experiment from Experiment Designer -> Plan Review to create "
                "an in-session job.\n\n"
                "This screen never fabricates live status. Artifact history remains "
                "available in Runs; historical runs are not live jobs."
            )
            events.update("EVENT LOG\n\n  No in-session job events.")
            cancel_btn.label = "Cancel run (c)"
            cancel_btn.disabled = True
            detail_btn.disabled = True
            return

        run_id = one_line(active.run_id, "<pending>")
        if not run_id or run_id == "<pending>":
            run_id = "resolving..."
        state_label = display_status(active.status, active.stop_reason)
        cancel_label = "requested" if active.cancel_requested else "not requested"

        if active.monitor_error:
            status.update("MONITOR ERROR: " + redact(active.monitor_error))
            status.set_class(True, "error")
        elif active.is_live:
            status.update(f"Monitoring job {one_line(active.job_id)} - run {run_id}")
        else:
            status.update(f"Job finished with status {state_label}")

        progress.update(
            "PROGRESS  "
            + format_progress_bar(active.completed, active.planned)
            + f"\nStatus: {state_label}"
            + ("   (cancellation requested)" if active.cancel_requested else "")
        )
        progress.set_class(False, "status-good", "status-warn", "status-bad", "status-info")
        if active.monitor_error or active.status.strip().casefold() == "failed":
            progress.set_class(True, "status-bad")
        elif active.cancel_requested or active.status.strip().casefold() == "cancel_requested":
            progress.set_class(True, "status-warn")
        elif active.is_live:
            progress.set_class(True, "status-info")
        elif active.status.strip().casefold() in {"complete", "completed"}:
            progress.set_class(True, "status-good")
        else:
            progress.set_class(True, "status-warn")

        lines = [
            "JOB SUMMARY",
            f"  job id       {one_line(active.job_id)}",
            f"  run id       {run_id}",
            f"  status       {state_label}",
            f"  cancellation {cancel_label}",
            (
                "  progress     "
                f"completed {active.completed}   planned {active.planned}"
                f"   skipped {active.skipped}   failed {active.failed}"
                f"   remaining {active.remaining}"
            ),
            f"  stop reason  {one_line(active.stop_reason, 'none')}",
        ]
        if active.error:
            lines.append(f"  error        {one_line(active.error)}")
        if active.monitor_error:
            lines.append(f"  monitor      {one_line(active.monitor_error)}")
        lines.append(
            "  note         In-session job state is process-local; no live state is "
            "fabricated after restart."
        )
        summary.update("\n".join(lines))

        tail = active.events[-12:]
        lines = [
            f"EVENT LOG (showing {len(tail)} of {max(active.event_count, len(active.events))})"
        ]
        if tail:
            for event in tail:
                lines.append("  " + format_monitor_event(event))
        else:
            lines.append("  No events received yet; waiting for the execution service.")
        events.update("\n".join(lines))

        can_cancel = active.is_live and not active.cancel_requested
        cancel_btn.label = "Cancel run (c)"
        cancel_btn.disabled = not can_cancel
        detail_btn.disabled = not (active.is_terminal and active.run_id not in {"", "<pending>"})
        if active.cancel_requested and active.is_live:
            cancel_btn.label = "Cancellation requested"

    def action_cancel_run(self) -> None:
        active = self.app.state.active_run
        if active is None:
            self.app.notify("No active in-session run to cancel.", severity="warning")
            return
        if not active.is_live:
            self.app.notify("The in-session run is already finished.", severity="information")
            return
        if active.cancel_requested:
            self.app.notify("Cancellation was already requested.", severity="information")
            return
        summary = format_active_run_strip(active)
        self.app.push_screen(
            CancelRunModal(summary),
            callback=self._cancel_choice,
        )

    def _cancel_choice(self, confirmed: bool | None) -> None:
        if not confirmed:
            return
        self.app.request_cancel_active_run()
        self.refresh_live_monitor()

    def action_open_detail(self) -> None:
        active = self.app.state.active_run
        if active is None or active.run_id in {"", "<pending>"}:
            self.app.notify("Run ID is not resolved yet.", severity="warning")
            return
        if active.is_live:
            self.app.notify(
                "Wait for the in-session run to finish before opening Run Detail.",
                severity="information",
            )
            return
        self.app.show_run_detail(active.run_id)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "btn-cancel-run":
            self.action_cancel_run()
        elif event.button.id == "btn-monitor-detail":
            self.action_open_detail()
        elif event.button.id == "btn-monitor-runs":
            self.app.navigate_to("runs")

    def action_back(self) -> None:
        self.app.navigate_to("home")
