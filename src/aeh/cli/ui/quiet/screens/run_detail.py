"""Read-only Run Detail screen for M1 (Overview only)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import VerticalScroll
from textual.widgets import Static

from aeh.cli.ui.quiet.format import (
    build_overview_lines,
    one_line,
    redact,
    short_id,
)
from aeh.cli.ui.quiet.screens.base import QuietScreen
from aeh.cli.ui.quiet.widgets import ActiveRunStrip

METRICS_UNAVAILABLE = (
    "METRICS - UNAVAILABLE IN M1\n\n"
    "Read-only metric results are not enabled in this build.\n"
    "No metric values are computed, inferred or shown, and FPD is not shown.\n\n"
    "A future approved milestone will add per-architecture selection without "
    "invented aggregate values.\n\n"
    "No files are written from this screen."
)

EVIDENCE_UNAVAILABLE = (
    "EVIDENCE - UNAVAILABLE IN M1\n\n"
    "Read-only evidence access is not enabled in this build.\n"
    "No stored evidence content is read or shown; only artifact presence and "
    "counts appear in Overview.\n\n"
    "No reconciliation or artifact repair is performed.\n\n"
    "No files are written from this screen."
)

NO_RUN_SELECTED = (
    "NO RUN SELECTED\n\n"
    "Open Runs with Ctrl+P and press Enter on a run to inspect it read-only.\n\n"
    "No metrics, evidence, live status or actions are fabricated here."
)


class RunDetailScreen(QuietScreen):
    place_id = "run_detail"
    screen_label = "Run Detail"
    BINDINGS = [  # noqa: RUF012
        Binding("1", "show_overview", "Overview", show=False),
        Binding("2", "show_metrics", "Metrics", show=False),
        Binding("3", "show_evidence", "Evidence", show=False),
        Binding("f", "toggle_full_ids", "Full IDs", show=False),
        Binding("F", "toggle_full_ids", "Full IDs", show=False),
        Binding("escape", "back", "Runs", show=False),
    ]

    def __init__(self, run_id: str | None = None) -> None:
        super().__init__()
        self.run_id = run_id
        self._detail: dict[str, Any] | None = None
        self._loading = bool(run_id)
        self._error: str | None = None
        self._active_tab = "overview"
        self._load_key = f"detail:{id(self)}"

    def title_text(self) -> str:
        if self.run_id is None:
            return "EVAN / Run Detail"
        width = self.app.size.width if hasattr(self, "app") and self.app else 120
        display_id = one_line(self.run_id)
        run_part = (
            display_id
            if len(display_id) <= max(12, width - 42)
            else short_id(display_id, max(10, width - 42))
        )
        tab_label = {
            "overview": "Overview",
            "metrics": "Metrics",
            "evidence": "Evidence",
        }[self._active_tab]
        return f"EVAN / Runs / {run_part} / {tab_label}"

    def footer_text(self, width: int) -> str:
        if self.run_id is None:
            if width < 100:
                return "Esc Home  F2 Places  ? Help  q Quit"
            return "Esc Home   Ctrl+P/F2 Places   ? Help   q Quit"
        if width < 100:
            return (
                "1-3 Tabs  F Full ID  PgUp/Dn Scroll  Esc Runs  "
                "F2/Ctrl+P  ? Help  q Quit"
            )
        return (
            "1 Overview  2 Metrics  3 Evidence   F Full IDs   PgUp/PgDn Scroll   "
            "Esc Runs   Ctrl+P Places   ? Help   q Quit"
        )

    def compose(self) -> ComposeResult:
        yield Static(
            self.title_text(),
            id="titlebar",
            classes="quiet-title",
            markup=False,
        )
        yield ActiveRunStrip()
        yield Static(
            "READ-ONLY: viewing writes nothing. Artifacts are not modified.",
            id="detail-readonly",
            classes="readonly-banner",
            markup=False,
        )
        yield Static("", id="detail-tabs", classes="tabs-line", markup=False)
        with VerticalScroll(id="detail-body", classes="quiet-body-scroll"):
            yield Static("", id="detail-status", classes="status-line", markup=False)
            yield Static("", id="detail-content", classes="detail-content", markup=False)
        yield Static(
            self.footer_text(self.app.size.width),
            id="footer-hints",
            classes="quiet-footer",
            markup=False,
        )

    def on_mount(self) -> None:
        self.refresh_chrome()
        self._refresh_detail()
        if self.run_id is not None:
            self._load_detail()
        self.query_one("#detail-body", VerticalScroll).focus()

    def on_unmount(self) -> None:
        self.app.async_gate.invalidate(self._load_key)

    def handle_resize(self) -> None:
        self._refresh_detail()

    def _load_detail(self) -> None:
        self._loading = True
        self._error = None
        self._detail = None
        self._refresh_detail()
        run_id = self.run_id
        if run_id is None:
            return
        self.app.background(
            self._load_key,
            lambda: self.app.inspection_service.get_run_detail(run_id),
            self._on_loaded,
            self._on_error,
        )

    def _on_loaded(self, detail: object) -> None:
        if not self.is_attached:
            return
        if not isinstance(detail, Mapping):
            self._on_error(TypeError("run detail service returned a non-mapping result"))
            return
        self._detail = dict(detail)
        self._loading = False
        self._error = None
        self._refresh_detail()

    def _on_error(self, exc: BaseException) -> None:
        if not self.is_attached:
            return
        self._detail = None
        self._loading = False
        self._error = f"{type(exc).__name__}: {exc}"
        self._refresh_detail()

    def refresh_chrome(self) -> None:
        super().refresh_chrome()
        try:
            tabs = self.query_one("#detail-tabs", Static)
        except Exception:  # noqa: BLE001 - not mounted yet
            return
        if self.run_id is None:
            tabs.update("")
            return
        labels = (
            ("overview", "1", "Overview"),
            ("metrics", "2", "Metrics"),
            ("evidence", "3", "Evidence"),
        )
        parts = [
            f"{'>' if tab == self._active_tab else ' '} [{key}] {label}"
            for tab, key, label in labels
        ]
        tabs.update("   ".join(parts))

    def _refresh_detail(self) -> None:
        try:
            status = self.query_one("#detail-status", Static)
            content = self.query_one("#detail-content", Static)
        except Exception:  # noqa: BLE001 - not mounted yet
            return
        status.set_class(False, "error")
        if self.run_id is None:
            status.update("")
            content.update(NO_RUN_SELECTED)
            return
        if self._active_tab == "metrics":
            if self._error:
                status.update("ERROR: " + redact(self._error))
                status.set_class(True, "error")
                content.update("")
            elif self._loading:
                status.update("Loading run detail...")
                content.update("")
            else:
                status.update("")
                content.update(METRICS_UNAVAILABLE)
            return
        if self._active_tab == "evidence":
            if self._error:
                status.update("ERROR: " + redact(self._error))
                status.set_class(True, "error")
                content.update("")
            elif self._loading:
                status.update("Loading run detail...")
                content.update("")
            else:
                status.update("")
                content.update(EVIDENCE_UNAVAILABLE)
            return
        if self._error is not None:
            status.update("")
            content.update(
                "ERROR: Could not load read-only run detail for "
                + one_line(self.run_id)
                + "\n\n"
                + redact(self._error)
                + "\n\nNo files were modified. Press Esc to return to Runs."
            )
            return
        if self._loading or self._detail is None:
            status.update("Loading run detail...")
            content.update("")
            return
        status.update("")
        compact = self.app.size.width < 100
        lines = build_overview_lines(
            self._detail,
            compact=compact,
            full_ids=self.app.state.full_ids,
        )
        content.update("\n".join(lines))

    def action_show_overview(self) -> None:
        self._show_tab("overview")

    def action_show_metrics(self) -> None:
        self._show_tab("metrics")

    def action_show_evidence(self) -> None:
        self._show_tab("evidence")

    def _show_tab(self, tab: str) -> None:
        self._active_tab = tab
        self.refresh_chrome()
        self._refresh_detail()
        self.query_one("#detail-body", VerticalScroll).focus()

    def action_toggle_full_ids(self) -> None:
        self.app.state.full_ids = not self.app.state.full_ids
        self._refresh_detail()

    def action_back(self) -> None:
        if self.run_id is None:
            self.app.navigate_to("home")
        else:
            self.app.navigate_to("runs")
