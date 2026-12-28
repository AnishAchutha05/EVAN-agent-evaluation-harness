"""Experiment Designer (M2): draft + existing-service preview, no launch."""

from __future__ import annotations

from typing import Any

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.widgets import Button, Input, Select, SelectionList, Static
from textual.widgets.selection_list import Selection

from aeh.cli.ui.quiet.format import one_line, redact, truncate
from aeh.cli.ui.quiet.plan import draft_signature, workload_tier
from aeh.cli.ui.quiet.screens.base import QuietScreen
from aeh.services.catalog import CatalogService
from aeh.services.experiments import ExperimentService


class DesignerScreen(QuietScreen):
    place_id = "designer"
    screen_label = "Experiment Designer"
    scroll_body = True
    BINDINGS = [  # noqa: RUF012
        Binding("ctrl+r", "preview", "Preview", show=False),
        Binding("ctrl+g", "open_plan_review", "Plan Review", show=False),
        Binding("ctrl+d", "toggle_details", "Details", show=False),
        Binding("escape", "back", "Home", show=False),
    ]

    def __init__(self) -> None:
        super().__init__()
        self._loading = True
        self._load_error: str | None = None
        self._catalog: CatalogService = CatalogService()
        self._experiments: ExperimentService = ExperimentService()
        self._task_catalog: dict[str, Any] | None = None
        self._arch_options: list[dict[str, Any]] = []
        self._kind_options: list[dict[str, Any]] = []
        self._mode_options: list[dict[str, Any]] = []
        self._preview_key = f"designer-preview:{id(self)}"
        self._catalog_key = f"designer-catalog:{id(self)}"
        self._suppress_change = False
        self._show_full_details = False

    def compose_body(self) -> ComposeResult:
        yield Static(
            "DRAFT ONLY - no launch, no inference, no artifact writes. Preview uses existing validation/planning.",
            id="designer-banner",
            classes="section-note",
            markup=False,
        )
        yield Static("Loading catalogs...", id="designer-status", classes="status-line", markup=False)
        yield Static("", id="workload-summary", classes="workload-box", markup=False)

        with Horizontal(id="designer-columns"):
            with Vertical(id="designer-left"):  # noqa: SIM117
                with Vertical(classes="panel compact-inputs"):
                    yield Static("CONFIGURATION", classes="section-title", markup=False)
                    yield Static("Config path", classes="field-label", markup=False)
                    yield Input(id="cfg-config-path")
                    yield Static("Provider override (optional)", classes="field-label", markup=False)
                    yield Input(id="cfg-provider", placeholder="blank = config/default")
                    yield Static("Model override (optional)", classes="field-label", markup=False)
                    yield Input(id="cfg-model", placeholder="blank = config/default")
                    yield Static("Base URL override (optional)", classes="field-label", markup=False)
                    yield Input(id="cfg-base-url", placeholder="blank = config/default")
                    yield Static("Evaluation mode (catalog)", classes="field-label", markup=False)
                    yield Select([], id="cfg-mode", prompt="Config/default (legacy when unset)", allow_blank=True)
                    yield Static("Repetitions", classes="field-label", markup=False)
                    yield Input(id="cfg-runs", placeholder="blank = mode/config default")
                    yield Static("Task limit", classes="field-label", markup=False)
                    yield Input(id="cfg-limit", placeholder="blank = mode/config default")
                    yield Static("Max executions cap (optional)", classes="field-label", markup=False)
                    yield Input(id="cfg-max-executions", placeholder="blank = no cap")

            with Vertical(id="designer-right"):
                with Vertical(classes="panel"):
                    yield Static("ARCHITECTURES (select 1-3)", classes="section-title", markup=False)
                    yield SelectionList[str](id="sel-architectures")
                with Vertical(classes="panel"):
                    yield Static("SCENARIOS / RUN KINDS", classes="section-title", markup=False)
                    yield SelectionList[str](id="sel-run-kinds")
                with Vertical(classes="panel"):
                    yield Static("TASKS", classes="section-title", markup=False)
                    yield Static("Task selection mode", classes="field-label", markup=False)
                    yield Select([("Default (mode/config selection)", "default"), ("Explicit task IDs (manual)", "explicit")], id="cfg-task-mode", allow_blank=False, value="default")
                    yield Static("When explicit: select task IDs below. Empty explicit selection is invalid (not treated as default).", classes="section-note", markup=False)
                    yield SelectionList[str](id="sel-tasks")

        with Horizontal(classes="button-row"):
            yield Button("Preview plan (Ctrl+R)", id="btn-preview", variant="primary")
            yield Button("Open Plan Review (Ctrl+G)", id="btn-plan-review")
            yield Button("Details (Ctrl+D)", id="btn-details")
            yield Button("Reload catalogs", id="btn-reload-catalogs")

        yield Static("", id="preview-status", classes="status-line", markup=False)
        yield Static("No preview yet.", id="preview-summary", classes="panel", markup=False)

    def on_mount(self) -> None:
        super().on_mount()
        self._apply_layout()
        self._load_catalogs()

    def handle_resize(self) -> None:
        self._apply_layout()

    def _apply_layout(self) -> None:
        try:
            cols = self.query_one("#designer-columns", Horizontal)
        except Exception:  # noqa: BLE001
            return
        stacked = self.app.size.width < 110
        cols.set_class(stacked, "stacked")
        for wid in ("#designer-left", "#designer-right"):
            for node in self.query(wid):
                node.set_class(stacked, "stacked")

    def on_unmount(self) -> None:
        self.app.async_gate.invalidate(self._catalog_key)
        self.app.async_gate.invalidate(self._preview_key)

    def _draft(self):
        return self.app.state.draft

    def footer_text(self, width: int) -> str:
        if width < 100:
            return "Tab Move  Space Toggle  Ctrl+R Preview  Ctrl+G Review  Ctrl+D Details  Esc Home"
        return "Tab/Shift+Tab Move   Space Toggle   Ctrl+R Preview   Ctrl+G Plan Review   Ctrl+D Full details   Esc Home   Ctrl+P Places   ? Help   q Quit"

    def _set_status(self, text: str, *, error: bool = False) -> None:
        widget = self.query_one("#designer-status", Static)
        widget.update(text)
        widget.set_class(error, "error")

    def _set_preview_status(self, text: str, *, state: str = "") -> None:
        widget = self.query_one("#preview-status", Static)
        widget.update(text)
        for cls in ("status-good", "status-warn", "status-bad", "status-info"):
            widget.set_class(False, cls)
        if state:
            widget.set_class(True, state)

    def _load_catalogs(self) -> None:
        self._loading = True
        self._load_error = None
        self._set_status("Loading catalogs...", error=False)
        self.query_one("#btn-preview", Button).disabled = True
        self.query_one("#btn-plan-review", Button).disabled = True

        def work() -> dict[str, Any]:
            draft = self._draft()
            config_path = draft.config_path.strip() or "configs/pilot.yaml"
            cfg = self._experiments.load_config(config_path)
            tasks_path = cfg.get("tasks")
            if not isinstance(tasks_path, str) or not tasks_path.strip():
                raise ValueError("config has no tasks path")
            task_catalog = self._catalog.load_task_catalog(tasks_path)
            return {
                "config": cfg,
                "task_catalog": task_catalog,
                "architectures": self._catalog.list_architectures(),
                "run_kinds": self._catalog.list_run_kinds(),
                "evaluation_modes": self._catalog.list_evaluation_modes(),
            }

        self.app.background(self._catalog_key, work, self._on_catalogs_loaded, self._on_catalogs_error)

    def _on_catalogs_error(self, exc: BaseException) -> None:
        if not self.is_attached:
            return
        self._loading = False
        self._load_error = f"{type(exc).__name__}: {exc}"
        self._set_status("ERROR: " + redact(self._load_error), error=True)
        self.query_one("#btn-preview", Button).disabled = False
        self.query_one("#btn-reload-catalogs", Button).disabled = False

    def _on_catalogs_loaded(self, payload: object) -> None:
        if not self.is_attached or not isinstance(payload, dict):
            if self.is_attached:
                self._on_catalogs_error(TypeError("invalid catalog payload"))
            return
        self._loading = False
        self._load_error = None
        self._task_catalog = payload.get("task_catalog") if isinstance(payload.get("task_catalog"), dict) else None
        self._arch_options = [x for x in payload.get("architectures", []) if isinstance(x, dict)]
        self._kind_options = [x for x in payload.get("run_kinds", []) if isinstance(x, dict)]
        self._mode_options = [x for x in payload.get("evaluation_modes", []) if isinstance(x, dict)]
        self._populate_form()
        self._set_status("Catalogs loaded. Edit draft and press Ctrl+R for preview.", error=False)
        self.query_one("#btn-preview", Button).disabled = False
        self.query_one("#btn-reload-catalogs", Button).disabled = False
        self._refresh_preview_summary()

    def _populate_form(self) -> None:
        draft = self._draft()
        self._suppress_change = True
        try:
            self.query_one("#cfg-config-path", Input).value = draft.config_path
            self.query_one("#cfg-provider", Input).value = draft.provider
            self.query_one("#cfg-model", Input).value = draft.model
            self.query_one("#cfg-base-url", Input).value = draft.base_url
            mode_select = self.query_one("#cfg-mode", Select)
            mode_options = [("(config/default)", "")]
            for item in self._mode_options:
                mid = str(item.get("id", ""))
                label = str(item.get("label", mid))
                mode_options.append((f"{mid} - {label}", mid))
            mode_select.set_options(mode_options)
            mode_select.value = draft.evaluation_mode if draft.evaluation_mode in {v for _, v in mode_options} else ""
            self.query_one("#cfg-runs", Input).value = draft.repetitions
            self.query_one("#cfg-limit", Input).value = draft.task_limit
            self.query_one("#cfg-max-executions", Input).value = draft.max_executions

            arch = self.query_one("#sel-architectures", SelectionList)
            arch.clear_options()
            for item in self._arch_options:
                name = str(item.get("id", ""))
                arch.add_option(Selection(name, name, initial_state=name in draft.selected_architectures))

            kinds = self.query_one("#sel-run-kinds", SelectionList)
            kinds.clear_options()
            for item in self._kind_options:
                name = str(item.get("id", ""))
                kinds.add_option(Selection(name, name, initial_state=name in draft.selected_run_kinds))

            tasks_sel = self.query_one("#sel-tasks", SelectionList)
            tasks_sel.clear_options()
            task_items = []
            if isinstance(self._task_catalog, dict):
                task_items = self._task_catalog.get("tasks", [])
            for item in task_items:
                if not isinstance(item, dict):
                    continue
                tid = str(item.get("id", ""))
                label = f"{tid} [{item.get('category','?')}] {one_line(item.get('title',''))}"
                tasks_sel.add_option(Selection(label, tid, initial_state=tid in draft.selected_task_ids))

            mode_sel = self.query_one("#cfg-task-mode", Select)
            mode_sel.value = draft.task_selection_mode if draft.task_selection_mode in ("default", "explicit") else "default"
            tasks_sel.disabled = mode_sel.value != "explicit" 
        finally:
            self._suppress_change = False

    def _sync_draft_from_form(self) -> None:
        draft = self._draft()
        draft.config_path = self.query_one("#cfg-config-path", Input).value
        draft.provider = self.query_one("#cfg-provider", Input).value
        draft.model = self.query_one("#cfg-model", Input).value
        draft.base_url = self.query_one("#cfg-base-url", Input).value
        mode_val = self.query_one("#cfg-mode", Select).value
        draft.evaluation_mode = "" if mode_val is Select.BLANK else str(mode_val)
        draft.repetitions = self.query_one("#cfg-runs", Input).value
        draft.task_limit = self.query_one("#cfg-limit", Input).value
        draft.max_executions = self.query_one("#cfg-max-executions", Input).value
        draft.selected_architectures = [str(v) for v in self.query_one("#sel-architectures", SelectionList).selected]
        draft.selected_run_kinds = [str(v) for v in self.query_one("#sel-run-kinds", SelectionList).selected]
        draft.selected_task_ids = [str(v) for v in self.query_one("#sel-tasks", SelectionList).selected]
        task_mode = self.query_one("#cfg-task-mode", Select).value
        draft.task_selection_mode = "explicit" if task_mode == "explicit" else "default"
        self.query_one("#sel-tasks", SelectionList).disabled = draft.task_selection_mode != "explicit"

    def _mark_preview_stale(self) -> None:
        self.app.state.plan_acknowledged = False
        self.app.state.plan_confirm_text = ""
        self._refresh_preview_summary()

    def on_input_changed(self, event: Input.Changed) -> None:
        if self._suppress_change or self._loading or not self.is_attached:
            return
        if event.input.id and event.input.id.startswith("cfg-"):
            self._sync_draft_from_form()
            self._mark_preview_stale()

    def on_select_changed(self, event: Select.Changed) -> None:
        if self._suppress_change or self._loading or not self.is_attached:
            return
        if event.select.id in {"cfg-mode", "cfg-task-mode"}:
            self._sync_draft_from_form()
            self._mark_preview_stale()

    def on_selection_list_selected_changed(self, _event: SelectionList.SelectedChanged) -> None:
        if self._suppress_change or self._loading or not self.is_attached:
            return
        self._sync_draft_from_form()
        self._mark_preview_stale()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "btn-preview":
            self.action_preview()
        elif event.button.id == "btn-plan-review":
            self.action_open_plan_review()
        elif event.button.id == "btn-reload-catalogs":
            self._load_catalogs()
        elif event.button.id == "btn-details":
            self.action_toggle_details()

    def action_toggle_details(self) -> None:
        self._show_full_details = not self._show_full_details
        self._refresh_preview_summary()

    def action_preview(self) -> None:
        if self._loading:
            return
        self._sync_draft_from_form()
        draft = self._draft()
        sig = draft_signature(draft)
        self.app.state.preview.signature = sig
        self.app.state.preview.status = "loading"
        self.app.state.preview.error = None
        self.app.state.plan_acknowledged = False
        self.app.state.plan_confirm_text = ""
        self._set_preview_status("COMPUTING - running existing validation/planning...", state="status-info")
        self._refresh_preview_summary()
        self.query_one("#btn-plan-review", Button).disabled = True

        def work() -> dict[str, Any]:
            return self._build_preview(draft)

        def ok(result: object) -> None:
            if not self.is_attached or sig != draft_signature(self._draft()):
                return
            if not isinstance(result, dict):
                self._preview_error(sig, TypeError("preview returned invalid payload"))
                return
            self.app.state.preview.status = "ready"
            self.app.state.preview.result = result
            self.app.state.preview.error = None
            self.app.state.preview.signature = sig
            self._set_preview_status("CURRENT - preview matches current draft.", state="status-good")
            self._refresh_preview_summary()
            self.query_one("#btn-plan-review", Button).disabled = False

        def err(exc: BaseException) -> None:
            if not self.is_attached or sig != draft_signature(self._draft()):
                return
            self._preview_error(sig, exc)

        self.app.background(self._preview_key, work, ok, err)

    def _preview_error(self, sig: str, exc: BaseException) -> None:
        self.app.state.preview.status = "error"
        self.app.state.preview.error = f"{type(exc).__name__}: {exc}"
        self.app.state.preview.signature = sig
        self.app.state.preview.result = None
        self._set_preview_status("ERROR - preview failed. " + redact(self.app.state.preview.error or ""), state="status-bad")
        self._refresh_preview_summary()
        self.query_one("#btn-plan-review", Button).disabled = True

    def _build_preview(self, draft: Any) -> dict[str, Any]:
        config_path = draft.config_path.strip() or "configs/pilot.yaml"
        mode = draft.evaluation_mode.strip() or None
        repetitions = self._parse_optional_int(draft.repetitions, "repetitions", allow_zero=False)
        limit = self._parse_optional_int(draft.task_limit, "task limit", allow_zero=False)
        max_exec = self._parse_optional_int(draft.max_executions, "max executions", allow_zero=True)
        selected_arches = list(draft.selected_architectures)
        selected_kinds = list(draft.selected_run_kinds)
        selected_tasks = list(draft.selected_task_ids)
        task_mode = draft.task_selection_mode

        if task_mode == "explicit" and not selected_tasks:
            raise ValueError(
                "explicit task selection is empty; select at least one task or switch to Default (mode/config selection)"
            )

        kwargs: dict[str, Any] = {
            "config_path": config_path,
            "cli_mode": mode,
            "cli_runs": repetitions,
            "cli_limit": limit,
            "cli_architectures": selected_arches or None,
            "cli_task_ids": selected_tasks if task_mode == "explicit" else None,
            "cli_run_kinds": selected_kinds or None,
            "provider": draft.provider.strip() or None,
            "model": draft.model.strip() or None,
            "base_url": draft.base_url.strip() or None,
            "max_executions": max_exec,
        }
        return self._experiments.preview(**kwargs)

    def _parse_optional_int(self, value: str, name: str, *, allow_zero: bool) -> int | None:
        raw = value.strip()
        if not raw:
            return None
        try:
            parsed = int(raw)
        except ValueError as exc:
            raise ValueError(f"{name} must be an integer") from exc
        if allow_zero:
            if parsed < 0:
                raise ValueError(f"{name} must be >= 0")
        elif parsed < 1:
            raise ValueError(f"{name} must be >= 1")
        return parsed

    def _preview_state(self) -> tuple[str, str]:
        preview = self.app.state.preview
        sig = draft_signature(self._draft())
        if preview.status == "loading" and preview.signature == sig:
            return ("COMPUTING", "status-info")
        if preview.status == "error" and preview.signature == sig:
            return ("ERROR", "status-bad")
        if preview.status == "ready" and preview.signature == sig and isinstance(preview.result, dict):
            return ("CURRENT", "status-good")
        if preview.result is not None and preview.signature != sig:
            return ("STALE", "status-warn")
        return ("NOT GENERATED", "status-warn")

    def _refresh_preview_summary(self) -> None:
        try:
            summary = self.query_one("#preview-summary", Static)
            review_btn = self.query_one("#btn-plan-review", Button)
            workload = self.query_one("#workload-summary", Static)
        except Exception:  # noqa: BLE001
            return
        state, state_cls = self._preview_state()
        preview = self.app.state.preview
        result = preview.result if isinstance(preview.result, dict) else None
        tier = workload_tier(result) if result else None

        # persistent top workload box
        lines: list[str] = []
        lines.append(f"PREVIEW STATE: {state}   (Ctrl+D full details: {'on' if self._show_full_details else 'off'})")
        if state == "STALE":
            lines.append("Draft changed since last preview. Values below are from the previous preview and are NOT current.")
        elif state == "NOT GENERATED":
            lines.append("No preview generated for this draft.")
        elif state == "COMPUTING":
            lines.append("Computing preview from existing validation/planning...")
        elif state == "ERROR":
            err = redact(preview.error or "preview failed")
            lines.append("Preview failed; no current workload estimate.")
            lines.append("Error: " + err)
        elif state == "CURRENT":
            lines.append("Preview matches current draft.")

        if result and tier:
            stale_prefix = "STALE " if state == "STALE" else ""
            execs_v = tier.get("planned_task_executions")
            calls_v = tier.get("estimated_model_api_calls_upper_bound")
            execs_s = "unavailable" if execs_v is None else str(execs_v)
            calls_s = "unavailable" if calls_v is None else str(calls_v)
            lines.append(
                f"{stale_prefix}Planned executions: {execs_s}"
                f"   |   {stale_prefix}API-call upper bound: {calls_s}"
                f"   |   {stale_prefix}Tier: {tier['label']}"
            )
            if tier.get("uncertainty_warning"):
                lines.append("WARNING: " + str(tier["uncertainty_warning"]))
        else:
            lines.append("Planned executions: --   |   API-call upper bound: --   |   Tier: --")
        workload.update("\n".join(lines))
        for cls in ("status-good", "status-warn", "status-bad", "status-info"):
            workload.set_class(False, cls)
        workload.set_class(True, state_cls)

        # buttons/state
        review_btn.disabled = state != "CURRENT"
        if state == "COMPUTING":
            self._set_preview_status("COMPUTING - running existing validation/planning...", state="status-info")
        elif state == "ERROR":
            self._set_preview_status("ERROR - " + redact(preview.error or "preview failed"), state="status-bad")
        elif state == "STALE":
            self._set_preview_status("STALE - draft changed. Re-run Ctrl+R before Plan Review.", state="status-warn")
        elif state == "CURRENT":
            self._set_preview_status("CURRENT - preview matches current draft.", state="status-good")
        else:
            self._set_preview_status("NOT GENERATED - press Ctrl+R to compute preview.", state="status-warn")

        # detail summary
        if not result:
            if state == "ERROR":
                err = redact(preview.error or "unknown error")
                summary.update("PREVIEW STATE: ERROR\n\n" + err + "\n\nFix the input and press Ctrl+R to retry. No workload estimate is available.")
            else:
                summary.update(
                    "No preview yet.\n\nSelect configuration/tasks/architectures/scenarios, then press Ctrl+R.\n"
                    "Plan Review opens only after a current, valid preview."
                )
            return

        plan = result.get("plan") if isinstance(result.get("plan"), dict) else {}
        pv = result.get("preview") if isinstance(result.get("preview"), dict) else {}
        sel = result.get("selection") if isinstance(result.get("selection"), dict) else {}
        warnings = result.get("warnings") if isinstance(result.get("warnings"), list) else []
        tier = workload_tier(result)
        task_ids = sel.get("selected_task_ids", []) or []
        full = self._show_full_details
        lines = []
        lines.append(f"{state} PREVIEW")
        task_mode = self._draft().task_selection_mode
        task_mode_label = "explicit (manual)" if task_mode == "explicit" else "default (mode/config)"
        lines.append(f"Mode: {one_line(sel.get('evaluation_mode', '--'))}")
        lines.append(f"Architectures: {', '.join(sel.get('selected_architectures', []) or []) or '--'}")
        lines.append(f"Scenarios: {', '.join(sel.get('selected_run_kinds', []) or []) or '--'}")
        lines.append(f"Repetitions: {one_line(sel.get('repetitions', '--'))}")
        lines.append(f"Task selection: {task_mode_label}")
        lines.append(f"Resolved tasks ({len(task_ids)}): {', '.join(task_ids) if full else ', '.join(task_ids[:8]) + (' ...' if len(task_ids) > 8 else '')}")
        lines.append("")
        lines.append("WORKLOAD (existing planner/preview)")
        lines.append(f"  planned task executions: {one_line(plan.get('total_executions', pv.get('planned_task_executions', '--')))}")
        lines.append(f"  max executions cap: {one_line(plan.get('max_executions', 'none'))}")
        lines.append(f"  estimated model/API calls (upper bound): {one_line(pv.get('estimated_model_api_calls_upper_bound', '--'))}")
        est = one_line(pv.get('estimation_note', '--'))
        lines.append("  estimate note: " + (est if full else truncate(est, 140)))
        lines.append(f"  tier: {tier['label']} ({tier['confirmation']})")
        lines.append("")
        lines.append(f"WARNINGS ({len(warnings)})")
        if warnings:
            show = warnings if full else warnings[:5]
            for item in show:
                if isinstance(item, dict):
                    lines.append(f"  - [{one_line(item.get('metric','?'))}/{one_line(item.get('status','?'))}] {one_line(item.get('message',''))}")
                else:
                    lines.append(f"  - {one_line(item)}")
            if not full and len(warnings) > 5:
                lines.append(f"  ... {len(warnings)-5} more (Ctrl+D for full details)")
        else:
            lines.append("  none")
        if state == "STALE":
            lines.append("")
            lines.append("Stale values shown for reference only. Re-run Preview before Plan Review.")
        elif state == "CURRENT":
            lines.append("")
            lines.append("Plan Review available (launch still disabled).")
        summary.update("\n".join(lines))

    def action_open_plan_review(self) -> None:
        self._sync_draft_from_form()
        if self._preview_state()[0] != "CURRENT":
            self._set_preview_status("STALE/NO PREVIEW - run Ctrl+R before Plan Review.", state="status-warn")
            self._refresh_preview_summary()
            return
        self.app.navigate_to("plan_review")
