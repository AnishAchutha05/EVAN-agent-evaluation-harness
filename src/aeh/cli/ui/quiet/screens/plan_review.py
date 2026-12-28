"""Plan Review: reviewed plan, workload confirmation tiers and guarded launch."""

from __future__ import annotations

import contextlib
import copy
from typing import Any

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.widgets import Button, Checkbox, Input, Static

from aeh.cli.ui.quiet.format import one_line, truncate
from aeh.cli.ui.quiet.plan import draft_signature, tier_ack_satisfied, workload_tier
from aeh.cli.ui.quiet.screens.base import QuietScreen


class PlanReviewScreen(QuietScreen):
    place_id = "plan_review"
    screen_label = "Plan Review"
    scroll_body = True
    BINDINGS = [  # noqa: RUF012
        Binding("ctrl+d", "toggle_details", "Details", show=False),
        Binding("escape", "back", "Designer", show=False),
    ]

    def __init__(self) -> None:
        super().__init__()
        self._show_full_details = False
        self._launch_submitting = False

    def compose_body(self) -> ComposeResult:
        yield Static(
            "PLAN REVIEW - launch requires a current preview and complete tier "
            "confirmation. Runs start only through the existing RunExecutionService.",
            id="plan-banner",
            classes="section-note",
            markup=False,
        )
        yield Static("", id="plan-status", classes="status-line", markup=False)
        yield Static("", id="plan-workload-top", classes="workload-box", markup=False)
        with Vertical(id="plan-confirm-box", classes="panel"):
            yield Static("CONFIRMATION (required by workload tier)", classes="section-title", markup=False)
            yield Static("", id="plan-tier", classes="section-note", markup=False)
            yield Checkbox("I have reviewed this plan and its workload tier.", id="ack-reviewed", value=False)
            yield Static("", id="plan-phrase-label", classes="field-label", markup=False)
            yield Input(id="ack-phrase", placeholder="required for Tier 2/3")
            with Horizontal(classes="button-row"):
                yield Button("Confirm review", id="btn-confirm-review", variant="primary")
                yield Button("Launch experiment", id="btn-launch", disabled=True)
                yield Button("Details (Ctrl+D)", id="btn-details")
                yield Button("Back to Designer", id="btn-back-designer")
        yield Static("", id="plan-confirm-state", classes="panel", markup=False)
        yield Static("", id="plan-summary", classes="panel", markup=False)

    def on_mount(self) -> None:
        super().on_mount()
        self._refresh_view()

    def footer_text(self, width: int) -> str:
        if width < 100:
            return "Tab Move  Space Toggle  Ctrl+D Details  Esc Designer  Ctrl+P  ?  q"
        return "Tab/Shift+Tab Move   Space Toggle   Ctrl+D Full details   Confirm review   Esc Designer   Ctrl+P/F2 Places   ? Help   q Quit"

    def _set_status(self, text: str, *, error: bool = False) -> None:
        widget = self.query_one("#plan-status", Static)
        widget.update(text)
        widget.set_class(error, "error")

    def _current_result(self) -> dict[str, Any] | None:
        preview = self.app.state.preview
        sig = draft_signature(self.app.state.draft)
        if preview.signature == sig and preview.status == "ready" and isinstance(preview.result, dict):
            return preview.result
        return None

    def _refresh_view(self) -> None:
        result = self._current_result()
        summary = self.query_one("#plan-summary", Static)
        top = self.query_one("#plan-workload-top", Static)
        confirm_box = self.query_one("#plan-confirm-box", Vertical)
        confirm_state = self.query_one("#plan-confirm-state", Static)

        if result is None:
            self._set_status("No current preview. Return to Designer and generate a fresh preview.", error=True)
            top.update("PREVIEW STATE: NOT CURRENT\nNo current workload summary available. Generate a fresh preview in Designer.")
            top.set_class(True, "status-warn")
            summary.update(
                "PLAN UNAVAILABLE\n\n"
                "Plan Review requires a current (non-stale) preview from Experiment Designer.\n"
                "No plan is shown because no current preview is available.\n\n"
                "Launch is blocked until a current preview is reviewed and confirmed."
            )
            confirm_box.display = False
            confirm_state.update("")
            return

        confirm_box.display = True
        self._set_status(
            "Current preview loaded. Complete the required confirmation to enable launch.",
            error=False,
        )
        plan = result.get("plan") if isinstance(result.get("plan"), dict) else {}
        pv = result.get("preview") if isinstance(result.get("preview"), dict) else {}
        sel = result.get("selection") if isinstance(result.get("selection"), dict) else {}
        warnings = result.get("warnings") if isinstance(result.get("warnings"), list) else []
        execs = result.get("execution_settings") if isinstance(result.get("execution_settings"), dict) else {}
        tier = workload_tier(result)

        provider = one_line(execs.get("provider")) if execs.get("provider") else "not set (config/default at execution time)"
        model = one_line(execs.get("model")) if execs.get("model") else "not set (config/default at execution time)"
        base_url = one_line(execs.get("base_url")) if execs.get("base_url") else "not set (config/provider default)"

        execs_v = tier.get("planned_task_executions")
        calls_v = tier.get("estimated_model_api_calls_upper_bound")
        execs_s = "unavailable" if execs_v is None else str(execs_v)
        calls_s = "unavailable" if calls_v is None else str(calls_v)
        warn_line = ("\nWARNING: " + str(tier["uncertainty_warning"])) if tier.get("uncertainty_warning") else ""
        top.update(
            "PREVIEW STATE: CURRENT\n"
            f"Planned executions: {execs_s}"
            f"   |   API-call upper bound: {calls_s}"
            f"   |   Tier: {tier['label']}\n"
            f"Mode: {one_line(sel.get('evaluation_mode','--'))}   |   Repetitions: {one_line(sel.get('repetitions','--'))}   |   Max cap: {one_line(plan.get('max_executions','none'))}"
            + warn_line
        )
        for cls in ("status-good", "status-warn", "status-bad", "status-info"):
            top.set_class(False, cls)
        top.set_class(True, "status-good")

        self.query_one("#plan-tier", Static).update(
            f"{tier['label']}\n"
            f"Planned executions: {execs_s} | API-call upper bound: {calls_s}\n"
            f"{tier['confirmation']}"
            + (("\n" + str(tier["uncertainty_warning"])) if tier.get("uncertainty_warning") else "")
            + "\n(UI safeguard only; not a research claim.)"
        )
        phrase = tier.get("required_phrase")
        phrase_label = self.query_one("#plan-phrase-label", Static)
        phrase_input = self.query_one("#ack-phrase", Input)
        if phrase is None:
            phrase_label.update("No confirmation phrase required for this tier.")
            phrase_input.placeholder = "(not required)"
            phrase_input.disabled = True
            phrase_input.value = ""
        else:
            phrase_label.update(f"Type exactly: {phrase}")
            phrase_input.placeholder = "(type exact phrase here)"
            phrase_input.disabled = False

        self.query_one("#ack-reviewed", Checkbox).value = bool(self.app.state.plan_acknowledged)
        if not phrase_input.disabled:
            phrase_input.value = self.app.state.plan_confirm_text

        # summary details (after confirmation controls)
        task_ids = sel.get("selected_task_ids", []) or []
        full = self._show_full_details
        task_mode = self.app.state.draft.task_selection_mode
        task_mode_label = "Explicit task IDs (manual selection)" if task_mode == "explicit" else "Default (mode/config selection)"
        lines: list[str] = []
        lines.append("REVIEWED PLAN DETAILS (from existing preview)")
        lines.append(f"Config: {one_line(result.get('config_path', self.app.state.draft.config_path))}")
        lines.append(f"Provider: {provider}")
        lines.append(f"Model: {model}")
        lines.append(f"Base URL: {base_url}")
        lines.append(f"Architectures ({len(sel.get('selected_architectures', []) or [])}): {', '.join(sel.get('selected_architectures', []) or []) or '--'}")
        lines.append(f"Scenarios ({len(sel.get('selected_run_kinds', []) or [])}): {', '.join(sel.get('selected_run_kinds', []) or []) or '--'}")
        lines.append(f"Task selection: {task_mode_label}")
        if full:
            lines.append(f"Resolved tasks ({len(task_ids)}): {', '.join(task_ids) if task_ids else '--'}")
        else:
            lines.append(f"Resolved tasks ({len(task_ids)}): {', '.join(task_ids[:10]) if task_ids else '--'}{' ... (Ctrl+D for full list)' if len(task_ids) > 10 else ''}")
        lines.append("")
        lines.append("ESTIMATE / WARNINGS")
        est = one_line(pv.get("estimation_note", "--"))
        lines.append("Estimate note: " + (est if full else truncate(est, 180)))
        if warnings:
            show = warnings if full else warnings[:8]
            for item in show:
                if isinstance(item, dict):
                    lines.append(f"  - [{one_line(item.get('metric','?'))}/{one_line(item.get('status','?'))}] {one_line(item.get('message',''))}")
                else:
                    lines.append(f"  - {one_line(item)}")
            if not full and len(warnings) > 8:
                lines.append(f"  ... {len(warnings)-8} more (Ctrl+D for full details)")
        else:
            lines.append("  Warnings: none")
        lines.append("")
        lines.append("LAUNCH")
        lines.append(
            "  Launch runs the reviewed plan through the existing RunExecutionService "
            "after tier confirmation."
        )
        lines.append(
            "  Opening this screen or confirming review alone does not start a run; "
            "launch revalidates the plan first."
        )
        summary.update("\n".join(lines))
        self._refresh_confirm_state()

    def _refresh_confirm_state(self) -> None:
        result = self._current_result()
        confirm_state = self.query_one("#plan-confirm-state", Static)
        try:
            launch_btn = self.query_one("#btn-launch", Button)
        except Exception:  # noqa: BLE001 - not mounted yet
            launch_btn = None
        if result is None:
            confirm_state.update("")
            if launch_btn is not None:
                launch_btn.disabled = True
            return
        tier = workload_tier(result)
        ack = self.query_one("#ack-reviewed", Checkbox).value
        typed = self.query_one("#ack-phrase", Input).value
        self.app.state.plan_acknowledged = ack
        self.app.state.plan_confirm_text = typed
        ok = tier_ack_satisfied(tier, acknowledged=ack, typed=typed)
        active = self.app.state.active_run
        run_is_live = active is not None and active.is_live
        if ok:
            if run_is_live:
                detail = (
                    "Review confirmed for this tier. Another run is already active; "
                    "wait for it to finish or cancel it before launching."
                )
            elif self._launch_submitting:
                detail = (
                    "Review confirmed for this tier. Revalidating the reviewed plan "
                    "before launch..."
                )
            else:
                detail = (
                    "Review confirmed for this tier. Launch is enabled for the "
                    "current preview."
                )
            confirm_state.update("CONFIRMATION: COMPLETE\n" + detail)
            confirm_state.set_class(True, "status-good")
            confirm_state.set_class(False, "status-warn")
        else:
            missing = []
            if not ack:
                missing.append("review checkbox")
            phrase = tier.get("required_phrase")
            if phrase and typed.strip() != phrase:
                missing.append(f"confirmation phrase '{phrase}'")
            lines = [
                "CONFIRMATION: INCOMPLETE",
                "Missing: " + ", ".join(missing) if missing else "",
                "Launch is blocked until confirmation is complete.",
            ]
            if run_is_live:
                lines.append(
                    "Another run is already active in this session; wait for it "
                    "to finish or cancel it before launching."
                )
            confirm_state.update("\n".join(line for line in lines if line))
            confirm_state.set_class(True, "status-warn")
            confirm_state.set_class(False, "status-good")
        if launch_btn is not None:
            launch_btn.disabled = (
                not ok or run_is_live or self._launch_submitting
            )

    def on_checkbox_changed(self, event: Checkbox.Changed) -> None:
        if event.checkbox.id == "ack-reviewed":
            self._refresh_confirm_state()

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id == "ack-phrase":
            self._refresh_confirm_state()

    def action_toggle_details(self) -> None:
        self._show_full_details = not self._show_full_details
        self._refresh_view()

    def _launch(self) -> None:
        if self._launch_submitting:
            return
        self._refresh_confirm_state()
        result = self._current_result()
        if result is None:
            self._set_status(
                "No current preview. Return to Designer and generate a fresh preview.",
                error=True,
            )
            return
        tier = workload_tier(result)
        ack = self.query_one("#ack-reviewed", Checkbox).value
        typed = self.query_one("#ack-phrase", Input).value
        if not tier_ack_satisfied(tier, acknowledged=ack, typed=typed):
            self._set_status(
                "Confirmation incomplete for selected workload tier. Launch is blocked.",
                error=True,
            )
            self._refresh_confirm_state()
            return
        self.app.state.plan_acknowledged = ack
        self.app.state.plan_confirm_text = typed
        draft_snapshot = copy.deepcopy(self.app.state.draft)

        def done(ok: bool, message: str) -> None:
            self._launch_submitting = False
            if not self.is_attached:
                return
            self._set_status(message, error=not ok)
            self._refresh_confirm_state()
            if ok:
                self.app.navigate_to("live_monitor")

        accepted = self.app.launch_reviewed_plan(draft_snapshot, result, done)
        if accepted:
            self._launch_submitting = True
            with contextlib.suppress(Exception):
                self.query_one("#btn-launch", Button).disabled = True
            self._set_status(
                "Revalidating reviewed plan before launch...", error=False
            )

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "btn-confirm-review":
            self._refresh_confirm_state()
            result = self._current_result()
            if result is None:
                return
            tier = workload_tier(result)
            ok = tier_ack_satisfied(
                tier,
                acknowledged=self.query_one("#ack-reviewed", Checkbox).value,
                typed=self.query_one("#ack-phrase", Input).value,
            )
            if ok:
                self._set_status(
                    "Plan review confirmed for this tier. Use Launch experiment to "
                    "revalidate and start.",
                    error=False,
                )
            else:
                self._set_status(
                    "Confirmation incomplete for selected workload tier.", error=True
                )
        elif event.button.id == "btn-launch":
            self._launch()
        elif event.button.id == "btn-back-designer":
            self.app.navigate_to("designer")
        elif event.button.id == "btn-details":
            self.action_toggle_details()

    def action_back(self) -> None:
        self.app.navigate_to("designer")
