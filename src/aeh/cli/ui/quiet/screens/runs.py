"""Read-only artifact-backed run history screen."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.widgets import DataTable, Input, Static

from aeh.cli.ui.quiet.format import (
    display_identifier,
    display_status,
    fmt_count,
    format_updated,
    one_line,
    redact,
    short_id,
    status_is_running,
    truncate,
    yes_no,
)
from aeh.cli.ui.quiet.screens.base import QuietScreen


class RunsScreen(QuietScreen):
    place_id = "runs"
    screen_label = "Runs"
    scroll_body = False
    BINDINGS = [  # noqa: RUF012
        Binding("slash", "start_filter", "Filter", show=False),
        Binding("r", "reload", "Rescan", show=False),
        Binding("escape", "back", "Home", show=False),
    ]

    def __init__(self) -> None:
        super().__init__()
        self._summaries: list[dict[str, Any]] = []
        self._visible: list[dict[str, Any]] = []
        self._selected_run_id: str | None = None
        self._loading = True
        self._load_error: str | None = None
        self._filter_open = False
        self._filter_before_edit = ""
        self._setting_filter = False
        self._load_key = f"runs:{id(self)}"

    def compose_body(self) -> ComposeResult:
        yield Static(
            "ARTIFACT-BACKED HISTORY - opening a run does not update it",
            id="runs-banner",
            classes="section-note",
            markup=False,
        )
        yield Static(
            "Scanning run artifacts...",
            id="runs-status",
            classes="status-line",
            markup=False,
        )
        filter_input = Input(
            placeholder="Filter by run id, status, mode or model",
            id="runs-filter",
            select_on_focus=False,
        )
        filter_input.display = False
        yield filter_input
        yield Static(
            "Filter: none    / change filter",
            id="runs-filter-line",
            classes="section-note",
            markup=False,
        )
        yield DataTable(
            id="runs-table",
            cursor_type="row",
            show_row_labels=False,
            zebra_stripes=False,
        )
        yield Static("", id="runs-preview", classes="selected-preview", markup=False)
        yield Static("", id="runs-note", classes="section-note", markup=False)

    def on_mount(self) -> None:
        super().on_mount()
        self._update_static_labels()
        table = self.query_one("#runs-table", DataTable)
        table.can_focus = True
        self._configure_columns()
        self._reload()

    def on_unmount(self) -> None:
        self.app.async_gate.invalidate(self._load_key)

    def _update_static_labels(self) -> None:
        compact = self.app.size.width < 100
        try:
            banner = self.query_one("#runs-banner", Static)
            note = self.query_one("#runs-note", Static)
        except Exception:  # noqa: BLE001 - not mounted yet
            return
        if compact:
            banner.update("ARTIFACT-BACKED HISTORY - read-only")
            note.update(
                "REC=recorded; ERR=errors. RUNNING artifact does not prove a live process."
            )
        else:
            banner.update(
                "ARTIFACT-BACKED HISTORY - opening a run does not update it"
            )
            note.update(
                "REC = recorded completed count from stored state; "
                "ERR = recorded error entries, not necessarily failed executions.\n"
                "Artifact status RUNNING does not prove a live process. "
                "Live job state is not retained after the app exits."
            )

    def handle_resize(self) -> None:
        self._update_static_labels()
        self._render_table()

    def footer_text(self, width: int) -> str:
        if width < 100:
            return "Enter Open  / Filter  r Rescan  Esc Home  Ctrl+P  ? Help  q Quit"
        return (
            "Enter Open read-only   / Filter   r Rescan   Esc Home   "
            "Ctrl+P Places   ? Help   q Quit"
        )

    def _reload(self) -> None:
        self._loading = True
        self._load_error = None
        self._summaries = []
        self._visible = []
        self._selected_run_id = None
        table = self.query_one("#runs-table", DataTable)
        table.clear(columns=True)
        table.disabled = True
        self._configure_columns()
        self._set_status("Scanning run artifacts...", error=False)
        filter_input = self.query_one("#runs-filter", Input)
        filter_input.disabled = True
        self._update_filter_line()
        self._set_preview("")
        self.app.background(
            self._load_key,
            self.app.inspection_service.list_runs,
            self._on_loaded,
            self._on_error,
        )

    def action_reload(self) -> None:
        if self._filter_open:
            return
        self._reload()

    def _on_loaded(self, rows: object) -> None:
        if not self.is_attached:
            return
        if not isinstance(rows, list):
            self._on_error(TypeError("run inspection returned a non-list result"))
            return
        self._summaries = [row for row in rows if isinstance(row, Mapping)]
        self._loading = False
        self._load_error = None
        table = self.query_one("#runs-table", DataTable)
        table.disabled = False
        self.query_one("#runs-filter", Input).disabled = False
        if not self._summaries:
            self._set_status(
                f"No runs found under {redact(self._results_root_label())}",
                error=False,
            )
        else:
            self._set_status("", error=False)
        self._render_table()
        if not self._filter_open and table.is_attached:
            table.focus()

    def _on_error(self, exc: BaseException) -> None:
        if not self.is_attached:
            return
        self._loading = False
        self._summaries = []
        self._visible = []
        self._load_error = f"{type(exc).__name__}: {exc}"
        table = self.query_one("#runs-table", DataTable)
        table.clear(columns=True)
        table.disabled = True
        self.query_one("#runs-filter", Input).disabled = True
        self._set_status(
            "ERROR: Could not read run history: " + redact(self._load_error),
            error=True,
        )
        self._update_filter_line()
        self._set_preview("")

    def _results_root_label(self) -> str:
        return str(self.app.state.results_root)

    def _set_status(self, text: str, *, error: bool) -> None:
        status = self.query_one("#runs-status", Static)
        status.update(one_line(text, "") if text else "")
        status.set_class(error, "error")

    def _set_preview(self, text: str) -> None:
        self.query_one("#runs-preview", Static).update(text)

    def _configure_columns(self) -> None:
        table = self.query_one("#runs-table", DataTable)
        compact = self.app.size.width < 100
        table.clear(columns=True)
        if compact:
            columns = (
                ("RUN ID", 16),
                ("STATUS", 18),
                ("REC", 4),
                ("PLAN", 4),
                ("ERR", 4),
                ("UPDATED", 11),
            )
        else:
            columns = (
                ("RUN ID", 20),
                ("STATUS", 18),
                ("MODE", 9),
                ("MODEL", 20),
                ("REC", 5),
                ("PLAN", 5),
                ("ERR", 4),
                ("LEFT", 5),
                ("UPDATED", 11),
            )
        for label, width in columns:
            table.add_column(Text(label), width=width)

    def _filtered(self) -> list[dict[str, Any]]:
        query = self.app.state.runs_filter.strip().casefold()
        if not query:
            return list(self._summaries)

        def haystack(row: Mapping[str, Any]) -> str:
            fields = (
                row.get("run_id"),
                row.get("status"),
                row.get("stop_reason"),
                row.get("evaluation_mode"),
                row.get("provider"),
                row.get("model"),
            )
            return " ".join(one_line(value, "") for value in fields).casefold()

        return [row for row in self._summaries if query in haystack(row)]

    def _render_table(self) -> None:
        try:
            table = self.query_one("#runs-table", DataTable)
        except Exception:  # noqa: BLE001 - not mounted yet
            return
        if self._loading or self._load_error is not None:
            self._update_filter_line()
            return
        previous_selection = self._selected_run_id
        self._visible = self._filtered()
        compact = self.app.size.width < 100
        expected_columns = 6 if compact else 9
        if len(table.columns) != expected_columns:
            self._configure_columns()
        table.clear()
        for row in self._visible:
            run_id = row.get("run_id")
            status = display_status(
                row.get("status"),
                row.get("stop_reason"),
                compact=True,
            )
            rec = fmt_count(row.get("completed"))
            plan = fmt_count(row.get("planned"))
            err = fmt_count(row.get("failed"))
            updated = format_updated(row.get("updated_at"))
            if compact:
                cells = (
                    display_identifier(run_id, full=False, width=16),
                    truncate(one_line(status), 18),
                    rec,
                    plan,
                    err,
                    updated,
                )
            else:
                mode = truncate(one_line(row.get("evaluation_mode")), 9)
                provider = one_line(row.get("provider"), "")
                model = one_line(row.get("model"), "")
                if provider and model:
                    model_text = f"{provider}/{model}"
                else:
                    model_text = model or provider or "--"
                left = fmt_count(row.get("remaining"))
                cells = (
                    display_identifier(run_id, full=False, width=20),
                    truncate(one_line(status), 18),
                    mode,
                    truncate(model_text, 20),
                    rec,
                    plan,
                    err,
                    left,
                    updated,
                )
            table.add_row(*(Text(cell) for cell in cells))

        selected_index = 0
        if previous_selection is not None:
            for index, row in enumerate(self._visible):
                if row.get("run_id") == previous_selection:
                    selected_index = index
                    break
        if self._visible:
            table.move_cursor(row=selected_index, animate=False)
            self._show_preview(self._visible[selected_index])
        else:
            self._selected_run_id = None
            self._set_preview("")
            if self._summaries and self.app.state.runs_filter.strip():
                self._set_status(
                    "No runs match filter: "
                    + short_id(self.app.state.runs_filter.strip(), 30),
                    error=False,
                )
            elif self._summaries:
                self._set_status("", error=False)
        self._update_filter_line()

    def _update_filter_line(self) -> None:
        try:
            line = self.query_one("#runs-filter-line", Static)
        except Exception:  # noqa: BLE001 - not mounted yet
            return
        query = self.app.state.runs_filter.strip()
        if not query:
            line.update("Filter: none    / change filter")
            return
        count = len(self._visible) if not self._loading else 0
        total = len(self._summaries)
        line.update(
            "Filter: "
            + truncate(redact(query), max(10, self.app.size.width - 36))
            + f"  ({count} of {total})   / change"
        )

    def _show_preview(self, summary: Mapping[str, Any]) -> None:
        run_id = summary.get("run_id")
        self._selected_run_id = str(run_id) if run_id is not None else None
        self.app.state.selected_run_id = self._selected_run_id
        status = display_status(
            summary.get("status"),
            summary.get("stop_reason"),
            compact=True,
        )
        compact = self.app.size.width < 100
        lines: list[str] = []
        if compact:
            lines.append(
                "Selected: "
                + display_identifier(run_id, full=False, width=24)
                + "  "
                + truncate(one_line(status), 18)
                + "  manifest "
                + yes_no(summary.get("has_manifest"))
                + "  run_state "
                + yes_no(summary.get("has_run_state"))
            )
        else:
            provider = one_line(summary.get("provider"), "")
            model = one_line(summary.get("model"), "")
            model_text = f"{provider}/{model}" if provider and model else (model or provider)
            lines.append(
                "Selected: "
                + one_line(run_id)
                + "   status "
                + status
                + "   manifest "
                + yes_no(summary.get("has_manifest"))
                + "   run_state "
                + yes_no(summary.get("has_run_state"))
                + "   tasks "
                + fmt_count(summary.get("task_count"))
            )
            lines.append(
                "  mode "
                + one_line(summary.get("evaluation_mode"))
                + "   model "
                + one_line(model_text)
                + "   updated "
                + format_updated(summary.get("updated_at"))
            )
        if status_is_running(summary.get("status")):
            lines.append("  Artifact status RUNNING: liveness unknown (not proof of a live process)")
        self._set_preview("\n".join(lines))

    def on_data_table_row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        if event.data_table.id != "runs-table":
            return
        row_index = event.cursor_row
        if 0 <= row_index < len(self._visible):
            self._show_preview(self._visible[row_index])

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        if event.data_table.id != "runs-table":
            return
        row_index = event.cursor_row
        if 0 <= row_index < len(self._visible):
            self._open_summary(self._visible[row_index])

    def action_open_selected(self) -> None:
        try:
            table = self.query_one("#runs-table", DataTable)
        except Exception:  # noqa: BLE001
            return
        row_index = table.cursor_row
        if 0 <= row_index < len(self._visible):
            self._open_summary(self._visible[row_index])

    def _open_summary(self, summary: Mapping[str, Any]) -> None:
        run_id = summary.get("run_id")
        if run_id is None:
            return
        self.app.state.selected_run_id = str(run_id)
        self.app.show_run_detail(str(run_id))

    def action_start_filter(self) -> None:
        if self._loading or self._load_error is not None or not self._summaries:
            return
        if self._filter_open:
            self.query_one("#runs-filter", Input).focus()
            return
        self._filter_before_edit = self.app.state.runs_filter
        self._filter_open = True
        filter_input = self.query_one("#runs-filter", Input)
        self._setting_filter = True
        try:
            filter_input.value = self.app.state.runs_filter
        finally:
            self._setting_filter = False
        filter_input.display = True
        self.query_one("#runs-filter-line", Static).display = False
        filter_input.focus()
        filter_input.cursor_position = len(filter_input.value)
        if filter_input.value:
            filter_input.select_all()

    def action_apply_filter(self) -> None:
        if not self._filter_open:
            return
        self._filter_open = False
        filter_input = self.query_one("#runs-filter", Input)
        filter_input.display = False
        self.query_one("#runs-filter-line", Static).display = True
        self._render_table()
        table = self.query_one("#runs-table", DataTable)
        if table.is_attached:
            table.focus()

    def action_cancel_filter(self) -> None:
        if not self._filter_open:
            return
        self._filter_open = False
        filter_input = self.query_one("#runs-filter", Input)
        self._setting_filter = True
        try:
            filter_input.value = self._filter_before_edit
        finally:
            self._setting_filter = False
        self.app.state.runs_filter = self._filter_before_edit
        filter_input.display = False
        self.query_one("#runs-filter-line", Static).display = True
        self._render_table()
        table = self.query_one("#runs-table", DataTable)
        if table.is_attached:
            table.focus()

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id != "runs-filter":
            return
        if self._setting_filter:
            return
        self.app.state.runs_filter = event.value
        self._render_table()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id != "runs-filter":
            return
        self.action_apply_filter()

    def on_key(self, event: object) -> None:
        key = getattr(event, "key", None)
        if self._filter_open and key == "escape":
            self.action_cancel_filter()
            stop = getattr(event, "stop", None)
            if callable(stop):
                stop()
            return
        if self._filter_open and key == "enter":
            self.action_apply_filter()
            stop = getattr(event, "stop", None)
            if callable(stop):
                stop()

    def action_back(self) -> None:
        if self._filter_open:
            self.action_cancel_filter()
            return
        self.app.navigate_to("home")
