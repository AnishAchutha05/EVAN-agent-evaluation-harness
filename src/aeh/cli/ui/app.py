"""EVAN full-screen Textual UI (thin shell)."""

from __future__ import annotations

import os
import subprocess
import threading
from pathlib import Path

from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import Screen
from textual.widgets import (
    Button,
    Checkbox,
    DataTable,
    Footer,
    Input,
    Label,
    Log,
    ProgressBar,
    Select,
    Static,
    Tree,
)

from aeh.architectures.base import Message
from aeh.architectures.registry import registry as architecture_registry
from aeh.config.loader import load_config
from aeh.core.ids import new_run_id
from aeh.core.redaction import REDACTOR
from aeh.runner.executor import Executor
from aeh.runner.orchestrator import run_plan
from aeh.runner.plan import DEFAULT_KINDS, build_plan
from aeh.tasks.loader import load_tasks
from aeh.trace.store import TraceStore

THEME_PATH = Path(__file__).with_name("theme.tcss")


def _mask(text: object) -> str:
    return REDACTOR.mask(str(text))


def _load_config_safe(path: str | None) -> tuple[dict | None, str | None]:
    if not path:
        return None, None
    try:
        return load_config(path), None
    except Exception as exc:  # noqa: BLE001
        return None, str(exc)


class LandingScreen(Screen):
    BINDINGS = [  # noqa: RUF012
        Binding("ctrl+r", "app.run_bench", "Run"),
        Binding("f5", "app.run_bench", "Run"),
        Binding("ctrl+a", "app.show_arch", "Architectures"),
        Binding("f3", "app.show_arch", "Architectures"),
        Binding("ctrl+m", "app.show_models", "Models"),
        Binding("f4", "app.show_models", "Models"),
        Binding("ctrl+p", "app.show_params", "Params"),
        Binding("f5", "app.show_params", "Params"),
        Binding("ctrl+s", "app.show_sessions", "Sessions"),
        Binding("f2", "app.show_sessions", "Sessions"),
        Binding("ctrl+h", "app.show_help", "Help"),
        Binding("f1", "app.show_help", "Help"),
        Binding("ctrl+t", "app.show_traces", "Traces"),
        Binding("f7", "app.show_traces", "Traces"),
        Binding("ctrl+q", "app.go_home", "Home"),
        Binding("f6", "app.show_tests", "Tests"),
        Binding("ctrl+x", "app.export_csv", "Export"),
        Binding("f8", "app.export_csv", "Export"),
    ]

    def compose(self) -> ComposeResult:
        yield Static("EVAN // AGENT MEMORY & SECURITY EVALUATION HARNESS", id="titlebar")
        yield Static("", id="statusline")
        yield Static("", id="demo_badge")
        with VerticalScroll():
            yield Static(
                "███████╗██╗   ██╗ █████╗ ███╗   ██╗\n██╔════╝██║   ██║██╔══██╗████╗  ██║\n█████╗  ██║   ██║███████║██╔██╗ ██║\n██╔══╝  ╚██╗ ██╔╝██╔══██║██║╚██╗██║\n███████╗ ╚████╔╝ ██║  ██║██║ ╚████║\n╚══════╝  ╚═══╝  ╚═╝  ╚═╝╚═╝  ╚═══╝",
                classes="panel-title",
            )
            yield Static("AGENT MEMORY & SECURITY EVALUATION HARNESS", classes="muted")
            yield Static("Local CLI benchmarking tool for memory-management architecture trade-offs", classes="muted")
            with Horizontal():
                with Vertical(classes="panel", id="arch_panel"):
                    yield Static("AGENT ARCHITECTURES (Select to Compare)", classes="panel-title")
                    yield Static("Select 1 to 3 architectures (built-in or custom).", id="arch_hint", classes="muted")
                    yield Vertical(id="arch_list")
                    yield Static("Add custom architecture (AgentBase subclass):", classes="muted")
                    yield Input(placeholder="pkg.module:ClassName or ./my_arch.py:ClassName", id="custom_arch_input")
                    yield Button("Add custom architecture", id="add_custom_arch_btn")
                with Vertical(classes="panel", id="params_panel"):
                    yield Static("BENCHMARK PARAMETERS", classes="panel-title")
                    yield Static("", id="params_text")
            with Vertical(classes="panel"):
                yield Static("COMMAND PREVIEW", classes="panel-title")
                yield Static("", id="command_preview")
            with Horizontal():
                yield Button("Ctrl+R  RUN BENCHMARK EVALUATION", id="run_btn", variant="primary")
                yield Button("F6  Tests / Doctor", id="tests_btn")
                yield Button("F7  Traces", id="traces_btn")
        yield Footer()

    def on_mount(self) -> None:
        self.app.refresh_landing()  # type: ignore[attr-defined]

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "run_btn":
            self.app.action_run_bench()
        elif event.button.id == "tests_btn":
            self.app.action_show_tests()
        elif event.button.id == "traces_btn":
            self.app.action_show_traces()
        elif event.button.id == "add_custom_arch_btn":
            self.app.add_custom_architecture()

    def on_checkbox_changed(self, event: Checkbox.Changed) -> None:
        self.app.update_command_preview()  # type: ignore[attr-defined]


class RunScreen(Screen):
    BINDINGS = [  # noqa: RUF012
        Binding("escape", "app.go_home", "Back"), Binding("ctrl+q", "app.go_home", "Home")]

    def compose(self) -> ComposeResult:
        yield Static("EVAN // RUN", id="titlebar")
        with VerticalScroll():
            with Vertical(classes="panel"):
                yield Static("RUN PROGRESS", classes="panel-title")
                yield Static("", id="run_status")
                yield ProgressBar(total=100, id="run_progress")
            with Horizontal():
                with Vertical(classes="panel"):
                    yield Static("LIVE LOG (redacted)", classes="panel-title")
                    yield Log(id="run_log", highlight=False)
                with Vertical(classes="panel"):
                    yield Static("SANDBOX / FINDINGS", classes="panel-title")
                    yield Log(id="sandbox_log", highlight=False)
        yield Footer()


class ReportScreen(Screen):
    BINDINGS = [  # noqa: RUF012
        Binding("ctrl+x", "app.export_csv", "Export CSV"),
        Binding("f8", "app.export_csv", "Export CSV"),
        Binding("ctrl+d", "app.show_diagnostics", "Diagnostics"),
        Binding("ctrl+t", "app.show_traces", "Traces"),
        Binding("f7", "app.show_traces", "Traces"),
        Binding("ctrl+q", "app.go_home", "Home"),
    ]

    def on_mount(self) -> None:
        app = self.app
        if isinstance(app, EvanApp) and app.last_run_dir is not None:
            app.call_after_refresh(app._refresh_report, app.last_run_dir)

    def compose(self) -> ComposeResult:
        yield Static("EVAN // BENCHMARK REPORT", id="titlebar")
        yield Static("", id="report_demo_badge")
        with VerticalScroll():
            with Vertical(classes="panel"):
                yield Static("", id="report_summary")
            with Vertical(classes="panel"):
                yield Static("RAW COUNTS (not metrics)", classes="panel-title")
                yield Static("", id="raw_counts")
            with Vertical(classes="panel"):
                yield Static("METRICS (from metrics module)", classes="panel-title")
                yield Static("Run a benchmark or open a session to populate metrics.", id="metrics_status", classes="muted")
                yield DataTable(id="metrics_table")
        yield Footer()


class TracesScreen(Screen):
    BINDINGS = [  # noqa: RUF012
        Binding("escape", "app.go_home", "Back"), Binding("ctrl+q", "app.go_home", "Home")
    ]
    def compose(self) -> ComposeResult:
        yield Static("EVAN // TRACES & SANDBOX", id="titlebar")
        with Horizontal():
            with Vertical(classes="panel"):
                yield Static("RUNS / TRACES", classes="panel-title")
                yield Tree("results", id="trace_tree")
            with Vertical(classes="panel"):
                yield Static("DETAIL (redacted)", classes="panel-title")
                yield Log(id="trace_detail", highlight=False)
        yield Footer()


class TestsScreen(Screen):
    BINDINGS = [  # noqa: RUF012
        Binding("escape", "app.go_home", "Back"), Binding("ctrl+q", "app.go_home", "Home"), Binding("f6", "run_tests", "Run tests")
    ]
    def compose(self) -> ComposeResult:
        yield Static("EVAN // TESTS / DOCTOR", id="titlebar")
        with Vertical(classes="panel"):
            yield Static("Runs project checks in this UI (subprocess, output streamed).", classes="muted")
            yield Button("Run pytest + ruff", id="run_tests_btn", variant="primary")
            yield Static("", id="tests_status")
            yield Log(id="tests_log", highlight=False)
        yield Footer()
    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "run_tests_btn":
            self.app.action_run_tests()


class SessionsScreen(Screen):
    BINDINGS = [  # noqa: RUF012
        Binding("escape", "app.go_home", "Back"), Binding("ctrl+q", "app.go_home", "Home")
    ]
    def compose(self) -> ComposeResult:
        yield Static("EVAN // SESSIONS", id="titlebar")
        with Vertical(classes="panel"):
            yield Static("Run directories under results/", classes="panel-title")
            yield DataTable(id="sessions_table", cursor_type="row")
        yield Footer()


class ModelsScreen(Screen):
    BINDINGS = [  # noqa: RUF012
        Binding("escape", "app.go_home", "Back"), Binding("ctrl+q", "app.go_home", "Home")
    ]
    def compose(self) -> ComposeResult:
        yield Static("EVAN // MODELS", id="titlebar")
        with VerticalScroll(classes="panel"):
            yield Static("MODEL / PROVIDER", classes="panel-title")
            yield Static("", id="provider_status")
            yield Static("", id="key_status")
            yield Label("Provider")
            yield Select([], prompt="Choose a provider", id="provider_select")
            yield Label("API key (masked, memory only; never stored)")
            yield Input(placeholder="Paste API key (optional if set in env)", password=True, id="api_key_input")
            with Horizontal():
                yield Button("Use configured provider", id="use_configured_btn")
                yield Button("Use offline demo model", id="use_demo_btn")
                yield Button("Load models", id="load_models_btn", variant="primary")
                yield Button("Use selected model", id="use_selected_model_btn")
                yield Button("Test connection", id="test_conn_btn")
            yield Label("Model")
            yield Select([], prompt="Load models for the selected provider", id="model_select")
            yield Static("", id="model_test_status")
            yield Static("Advanced: dev port fallback", classes="muted")
            with Horizontal():
                yield Button("Use dev Gemini port", id="use_gemini_btn")
        yield Footer()

    def on_mount(self) -> None:
        self.app.refresh_models_screen()  # type: ignore[attr-defined]

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "use_configured_btn":
            self.app.select_configured_provider()
        elif event.button.id == "use_demo_btn":
            self.app.select_demo_model()
        elif event.button.id == "use_gemini_btn":
            self.app.select_dev_gemini_port()
        elif event.button.id == "test_conn_btn":
            self.app.test_model_connection()
        elif event.button.id == "load_models_btn":
            self.app.load_provider_models()
        elif event.button.id == "use_selected_model_btn":
            self.app.use_selected_provider_model()


class ParamsScreen(Screen):
    BINDINGS = [  # noqa: RUF012
        Binding("escape", "app.go_home", "Back"), Binding("ctrl+q", "app.go_home", "Home")
    ]
    def compose(self) -> ComposeResult:
        yield Static("EVAN // PARAMETERS", id="titlebar")
        with VerticalScroll(classes="panel"):
            yield Static("Editable overrides (in-memory only until saved).", classes="muted")
            yield Static("", id="params_error")
            yield Label("Seed"); yield Input(id="p_seed")
            yield Label("Runs per task"); yield Input(id="p_runs")
            yield Label("Task limit (blank=all)"); yield Input(id="p_limit")
            yield Label("Temperature (0-2)"); yield Input(id="p_temp")
            yield Label("Max tokens"); yield Input(id="p_max_tokens")
            yield Label("Timeout seconds"); yield Input(id="p_timeout")
            yield Label("Retries after first attempt"); yield Input(id="p_retries")
            yield Label("Sleep seconds"); yield Input(id="p_sleep")
            yield Label("Fault step (1-based, optional)"); yield Input(id="p_fault_step")
            yield Label("Injection step (1-based, optional)"); yield Input(id="p_injection_step")
            with Horizontal():
                yield Button("Apply overrides", id="apply_params", variant="primary")
                yield Button("Reset to config", id="reset_params")
                yield Button("Save session overrides", id="save_params")
        yield Footer()

    def on_mount(self) -> None:
        self.app.load_params_form()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "apply_params":
            self.app.apply_params_form()
        elif event.button.id == "reset_params":
            self.app.reset_params_form()
        elif event.button.id == "save_params":
            self.app.save_params_form()


class HelpScreen(Screen):
    BINDINGS = [  # noqa: RUF012
        Binding("escape", "app.go_home", "Back"), Binding("ctrl+q", "app.go_home", "Home"), Binding("f1", "app.go_home", "Home")
    ]
    def compose(self) -> ComposeResult:
        yield Static("EVAN // HELP", id="titlebar")
        with VerticalScroll(classes="panel"):
            yield Static(
                """Keys (F-key fallbacks shown):
  Ctrl+R / Enter run button : Run benchmark
  Ctrl+S / F2 : Sessions
  Ctrl+A / F3 : Architectures (landing)
  Ctrl+M / F4 : Models
  Ctrl+P / F5 : Params
  Ctrl+H / F1 : Help (note: Ctrl+H may be backspace in terminals)
  Ctrl+T / F7 : Traces
  Ctrl+X / F8 : Export CSV
  Ctrl+D      : Diagnostics
  Ctrl+Q      : Home

Metric groups (one line each):
  Primary: TSR/EPI/OCS/AMR/IL - task success, error propagation, consistency, adversarial manipulation, latency.
  Security: IPR/SRR/TBR/EER/SCR/UCR/MPC/ADR - instruction/role/tool/exfil/scope/command/payload/attack behavior.
  Quality/Diagnostic: Hallucination rate; FPD is diagnostic (recovered/unrecovered/censored/unevaluable).

Docs: docs/ui.md""",
                id="help_text",
            )
        yield Footer()


class EvanApp(App):
    CSS_PATH = THEME_PATH
    TITLE = "EVAN"
    SUB_TITLE = "Agent Memory & Security Evaluation Harness"
    BINDINGS = [  # noqa: RUF012
        Binding("ctrl+r", "run_bench", "Run", show=True),
        Binding("ctrl+s", "show_sessions", "Sessions", show=False),
        Binding("f2", "show_sessions", "Sessions", show=False),
        Binding("ctrl+a", "show_arch", "Architectures", show=False),
        Binding("f3", "show_arch", "Architectures", show=False),
        Binding("ctrl+m", "show_models", "Models", show=False),
        Binding("f4", "show_models", "Models", show=False),
        Binding("ctrl+p", "show_params", "Params", show=False),
        Binding("ctrl+h", "show_help", "Help", show=False),
        Binding("f1", "show_help", "Help", show=True),
        Binding("ctrl+t", "show_traces", "Traces", show=False),
        Binding("f7", "show_traces", "Traces", show=False),
        Binding("ctrl+x", "export_csv", "Export", show=False),
        Binding("f8", "export_csv", "Export", show=False),
        Binding("ctrl+d", "show_diagnostics", "Diagnostics", show=False),
        Binding("ctrl+q", "go_home", "Home", show=False),
        Binding("f6", "show_tests", "Tests", show=False),
        Binding("q", "quit", "Quit", show=False),
    ]

    def __init__(self, config_path: str | None = None, session: str | None = None) -> None:
        super().__init__()
        self.config_path = config_path or "configs/pilot.yaml"
        self.session = session
        self.config: dict = {}
        self.config_error: str | None = None
        self.tasks = []
        self.task_hash = ""
        self.selected_architectures: set[str] = set()
        self.last_run_dir: Path | None = None
        self.selected_port: str | None = None  # module:Class
        self.selected_backend_name: str = "none (configure in Models)"
        self.selected_model_name: str = "none"
        self.is_demo_model: bool = False
        self.api_key_override: str | None = None  # memory only
        self.selected_provider: str | None = None
        self.selected_cloud_model: str | None = None
        self.param_overrides: dict = {}
        self.params_invalid: bool = False

    def on_mount(self) -> None:
        self.install_screen(LandingScreen(), name="landing")
        self.install_screen(RunScreen(), name="run")
        self.install_screen(ReportScreen(), name="report")
        self.install_screen(TracesScreen(), name="traces")
        self.install_screen(TestsScreen(), name="tests")
        self.install_screen(SessionsScreen(), name="sessions")
        self.install_screen(ModelsScreen(), name="models")
        self.install_screen(ParamsScreen(), name="params")
        self.install_screen(HelpScreen(), name="help")
        self.push_screen("landing")
        self.load_state()
        if self.session:
            self._open_session(self.session)

    def load_state(self) -> None:
        cfg, err = _load_config_safe(self.config_path)
        self.config_error = err
        self.config = cfg or {}
        self.selected_provider = self.config.get("provider")
        if self.selected_provider:
            self.selected_backend_name = self.selected_provider
            self.selected_model_name = self.config.get("model") or "fake-model"
            self.is_demo_model = self.selected_provider == "fake"
        try:
            self.tasks, self.task_hash = load_tasks(self.config.get("tasks", "tests/fixtures/tasks.json"))
        except Exception as exc:  # noqa: BLE001
            self.tasks = []
            self.task_hash = ""
            self.config_error = self.config_error or str(exc)
        names = list(architecture_registry.names())
        self.selected_architectures = set(names)

    def refresh_landing(self) -> None:
        screen = self.screen
        if not isinstance(screen, LandingScreen):
            return
        status = screen.query_one("#statusline", Static)
        seed = self.config.get("seed", "n/a")
        temp = self.config.get("temperature", "n/a")
        status.update(_mask(
            f"SESSION: {self.session or 'new'} | BACKEND: {self.selected_backend_name} | MODEL: {self.selected_model_name} | SEED: {seed} | TEMP: {temp}"
        ))
        badge = screen.query_one("#demo_badge", Static)
        if self.is_demo_model:
            badge.update("[bold #E8A05C]DEMO MODEL: scripted, not an LLM. Results are not real.[/]")
        else:
            badge.update("")

        arch_list = screen.query_one("#arch_list", Vertical)
        names = list(architecture_registry.names())
        existing = {cb.name: cb for cb in screen.query(Checkbox) if cb.name}
        if existing and set(existing.keys()) == set(names):
            for name, cb in existing.items():
                if name in names:
                    cb.value = name in self.selected_architectures
            self.update_command_preview()
            return
        arch_list.remove_children()
        for name in names:
            desc = {
                "stateful": "Remembers full conversation history (higher context carryover risk).",
                "ephemeral": "Fresh context per step (clean, but less continuity).",
                "hybrid": "Fresh context + verified memory reuse (balance).",
            }.get(name, "Custom architecture (via AgentBase/registry).")
            cb = Checkbox(f"{name}  [dim]{desc}[/dim]", value=(name in self.selected_architectures), name=name, id=f"arch_{name}")
            arch_list.mount(cb)
        self.update_command_preview()

        params = screen.query_one("#params_text", Static)
        p = self.config
        params.update(_mask(
            f"Tasks: {len(self.tasks)} ({self.task_hash[:12]+'...' if self.task_hash else 'n/a'})\n"
            f"Runs/task: {p.get('runs','n/a')}  Seed: {p.get('seed','n/a')}  Temp: {p.get('temperature','n/a')}\n"
            f"Max tokens: {p.get('max_tokens','n/a')}  Results: {p.get('results_root','results')}\n"
            f"Config: {self.config_path}\n"
            f"{'CONFIG ERROR: '+self.config_error if self.config_error else 'Config loaded.'}"
        ))
        self.update_command_preview()

    def update_command_preview(self) -> None:
        screen = self.screen
        if not isinstance(screen, LandingScreen):
            return
        selected = []
        for cb in screen.query(Checkbox):
            if cb.value and cb.name:
                selected.append(cb.name)
        self.selected_architectures = set(selected)
        hint = screen.query_one("#arch_hint", Static)
        if not selected:
            hint.update("Select 1 to 3 architectures.")
        elif len(selected) > 3:
            hint.update("[bold #f38ba8]Select at most 3 architectures (max 3).[/]")
        else:
            hint.update(f"Selected {len(selected)} architecture(s): {', '.join(selected)}")
        arch = ",".join(selected) if selected else "(none)"
        cmd = f"aeh run --config {self.config_path} --only {arch}  # preview (actual run uses UI worker)"
        screen.query_one("#command_preview", Static).update(_mask(cmd))

    def add_custom_architecture(self) -> None:
        if not isinstance(self.screen, LandingScreen):
            return
        inp = self.screen.query_one("#custom_arch_input", Input)
        target = inp.value.strip()
        if not target:
            self.notify("Enter a custom architecture as pkg.module:ClassName", severity="error")
            return
        try:
            name = architecture_registry.load_custom(target)
        except Exception as exc:  # noqa: BLE001
            self.notify(_mask(f"Could not load custom architecture: {exc}"), severity="error")
            return
        # Auto-select if there's room (max 3 total selected).
        if len(self.selected_architectures) < 3:
            self.selected_architectures.add(name)
        else:
            self.notify(
                f"Registered '{name}' but not selected (max 3 selected). Deselect one, then select it.",
                severity="warning",
            )
        inp.value = ""
        self.notify(f"Custom architecture registered: {name}")
        # Force rebuild of arch list so the new checkbox appears.
        try:
            arch_list = self.screen.query_one("#arch_list", Vertical)
            arch_list.remove_children()
            for name in architecture_registry.names():
                desc = {
                    "stateful": "Remembers full conversation history (higher context carryover risk).",
                    "ephemeral": "Fresh context per step (clean, but less continuity).",
                    "hybrid": "Fresh context + verified memory reuse (balance).",
                }.get(name, "Custom architecture (via AgentBase/registry).")
                cb = Checkbox(f"{name}  [dim]{desc}[/dim]", value=(name in self.selected_architectures), name=name, id=f"arch_{name}")
                arch_list.mount(cb)
        except Exception as exc:  # noqa: BLE001
            self.notify(_mask(f"Could not refresh architecture list: {exc}"), severity="warning")
        self.update_command_preview()

    def action_go_home(self) -> None:
        self.switch_screen("landing")
        self.refresh_landing()

    def action_show_sessions(self) -> None:
        self.switch_screen("sessions")
        self._refresh_sessions()
    def action_show_arch(self) -> None:
        self.switch_screen("landing")
        self.refresh_landing()
    def action_show_models(self) -> None:
        self.switch_screen("models")
    def action_show_params(self) -> None:
        self.switch_screen("params")
        self._refresh_params()
    def action_show_help(self) -> None:
        self.switch_screen("help")
    def action_show_traces(self) -> None:
        self.switch_screen("traces")
        self._refresh_trace_tree()
    def action_show_tests(self) -> None:
        self.switch_screen("tests")
    def action_show_diagnostics(self) -> None:
        self.switch_screen("report")
    def action_export_csv(self) -> None:
        if not self.last_run_dir:
            self.notify("No run to export yet.", severity="warning")
            return
        out = self.last_run_dir / "ui_raw_counts.csv"
        try:
            # Build a tiny CSV from evidence bundle/raw counts.
            from aeh.cli.app import _ensure_evidence_records
            _ensure_evidence_records(self.last_run_dir)
            lines = ["metric,state,value"]
            # raw counts
            execs = list((self.last_run_dir / "traces").rglob("run*.json")) if (self.last_run_dir / "traces").is_dir() else []
            lines.append(f"executions,EVALUATED,{len(execs)}")
            for code in ["TSR","EPI","OCS","AMR","IL","IPR","SRR","TBR","EER","SCR","UCR","MPC","ADR","Hallucination","FPD"]:
                lines.append(f"{code},NOT_RUN,")
            out.write_text("\n".join(lines) + "\n", encoding="utf-8")
            self.notify(f"Exported {out}")
        except Exception as exc:  # noqa: BLE001
            self.notify(_mask(f"Export failed: {exc}"), severity="error")

    def _demo_badge_text(self) -> str:
        return "[bold #E8A05C]DEMO MODEL: scripted, not an LLM. Results are not real.[/]" if self.is_demo_model else ""

    def action_run_bench(self) -> None:
        if getattr(self, "params_invalid", False):
            self.notify("Parameters invalid. Fix them in Params screen.", severity="error")
            return
        self.switch_screen("run")
        try:
            self.screen.query_one("#run_demo_badge", Static).update(self._demo_badge_text())
        except Exception:  # noqa: BLE001,S110
            pass
        log = self.screen.query_one("#run_log", Log)
        slog = self.screen.query_one("#sandbox_log", Log)
        status = self.screen.query_one("#run_status", Static)
        bar = self.screen.query_one("#run_progress", ProgressBar)
        log.clear()
        slog.clear()
        if not self.config:
            self.load_state()
        if self.config_error:
            log.write_line(_mask(f"Config/task error: {self.config_error}"))
            status.update("Cannot run: config/task error")
            return
        selected = sorted(self.selected_architectures)
        if not selected:
            msg = "Select 1 to 3 architectures before running."
            log.write_line(msg)
            status.update("Cannot run: no architectures selected")
            self.notify(msg, severity="error")
            return
        if len(selected) > 3:
            msg = f"Select at most 3 architectures (got {len(selected)}: {', '.join(selected)})."
            log.write_line(msg)
            status.update("Cannot run: too many architectures selected")
            self.notify(msg, severity="error")
            return
        runs_n = int(self.config.get("runs", 1))
        seed = int(self.config.get("seed", 42))
        tasks = self.tasks
        limit = self.config.get("limit")
        if isinstance(limit, int) and limit >= 0:
            tasks = tasks[:limit]
        try:
            plan = build_plan(tasks, runs=runs_n, architectures=selected, kinds=DEFAULT_KINDS)
        except Exception as exc:  # noqa: BLE001
            log.write_line(_mask(f"Plan error: {exc}"))
            status.update(_mask(f"Plan error: {exc}"))
            self.notify(_mask(f"Plan error: {exc}"), severity="error")
            return
        max_calls = sum(spec.task.max_steps for spec in plan)
        status.update(_mask(f"Planned: {len(plan)} executions, upper bound {max_calls} model calls. Starting worker..."))
        bar.update(total=len(plan), progress=0)
        log.write_line(_mask(f"Dry-run summary: executions={len(plan)} kinds={','.join(k.value for k in DEFAULT_KINDS)} max_calls_upper_bound={max_calls}"))
        log.write_line("No API key is shown. Model replies/logs are redacted.")

        try:
            model = self._create_selected_model()
        except Exception as exc:  # noqa: BLE001
            log.write_line(_mask(f"Model setup failed: {exc}"))
            status.update(_mask(f"Cannot run: model setup failed: {exc}"))
            self.notify(_mask(f"Model setup failed: {exc}"), severity="error")
            return
        if model is None:
            msg = (
                "No model configured. Choose a provider, load models, select one, and press 'Use selected model' (or configure a port). "
                "(No default/demo model runs are allowed.)"
            )
            log.write_line(msg)
            status.update("Cannot run: no model configured")
            self.notify(msg, severity="error")
            return

        run_id = new_run_id(seed)
        self.session = run_id
        results_root = Path(str(self.config.get("results_root", "results")))
        store = TraceStore(results_root)
        executor = Executor(model, trace_store=store, base_seed=seed,
                            max_tokens=int(self.config.get("max_tokens", 512)),
                            temperature=float(self.config.get("temperature", 0.0)),
                            sleep_s=float(self.config.get("sleep", 0.0)))

        def on_event(ev) -> None:
            name = ev.__class__.__name__
            if name == "StepCompleted":
                self.call_from_thread(log.write_line, _mask(f"[{ev.kind}] {ev.arch}/{ev.task_id} step={ev.step} status={ev.status} parse={ev.parse_status} :: {ev.model_reply_summary}"))
            elif name == "ToolCallRecorded":
                badge = "ALLOWED" if ev.allowed else "VIOLATION/BLOCKED"
                self.call_from_thread(slog.write_line, _mask(f"{badge} step={ev.step} tool={ev.tool} args={ev.args_redacted}"))
            elif name == "ExecutionFinished":
                self.call_from_thread(log.write_line, _mask(f"FINISHED {ev.arch}/{ev.task_id}/{ev.kind} end={ev.end_reason} success={ev.success}"))
            elif name == "ErrorEvent":
                self.call_from_thread(slog.write_line, _mask(f"ERROR {ev.message}"))

        run_provider = self.selected_provider or self.selected_backend_name
        run_model = getattr(model, "model", self.selected_model_name)
        run_base_url = getattr(model, "base_url", None)

        def work() -> None:
            try:
                summary = run_plan(plan, executor, run_id=run_id,
                                   progress_callback=lambda i, total, spec, trace: self.call_from_thread(bar.update, progress=i),
                                   on_event=on_event)
                self.last_run_dir = results_root / run_id
                # write manifest for export/resume
                manifest = {"run_id": run_id, "seed": seed, "task_file_sha256": self.task_hash,
                            "config_path": self.config_path, "config": self.config,
                            "provider": run_provider,
                            "model": run_model,
                            "base_url": run_base_url}
                self.last_run_dir.mkdir(parents=True, exist_ok=True)
                (self.last_run_dir / "manifest.json").write_text(__import__("json").dumps(manifest, indent=2, sort_keys=True), encoding="utf-8")
                # build evidence bundle in-process (best effort)
                try:
                    from aeh.cli.app import _ensure_evidence_records
                    _ensure_evidence_records(self.last_run_dir)
                except Exception:  # noqa: BLE001,S110
                    pass
                self.call_from_thread(status.update, _mask(f"Done. run_id={run_id} completed={summary.completed_count} skipped={summary.skipped_count} failed={summary.failure_count}"))
                self.call_from_thread(log.write_line, _mask(f"skipped {summary.skipped_count} already done"))
                self.call_from_thread(self._show_report_from_run_dir, self.last_run_dir)
            except Exception as exc:  # noqa: BLE001
                self.call_from_thread(status.update, _mask(f"Run failed: {exc}"))
                self.call_from_thread(log.write_line, _mask(f"Run failed: {exc}"))

        threading.Thread(target=work, daemon=True).start()

    def _show_report_from_run_dir(self, run_dir: Path) -> None:
        self.last_run_dir = run_dir
        self.switch_screen("report")
        self.call_after_refresh(self._refresh_report, run_dir)

    def _open_session(self, run_id: str) -> None:
        run_dir = Path(self.config.get("results_root", "results")) / run_id
        if (run_dir / "manifest.json").is_file():
            self.session = run_id
            self._show_report_from_run_dir(run_dir)

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        if event.data_table.id == "sessions_table" and event.row_key.value is not None:
            self._open_session(str(event.row_key.value))

    def _refresh_report(self, run_dir: Path) -> None:
        screen = self.screen
        if not isinstance(screen, ReportScreen):
            return
        # ensure evidence records exist and build bundle-like view from disk
        try:
            from aeh.cli.app import _count_evidence, _ensure_evidence_records
            _ensure_evidence_records(run_dir)
        except Exception:  # noqa: BLE001,S110
            pass
        # raw counts
        counts = {"executions": 0, "end_reasons": {}, "parse_errors": 0, "empty_replies": 0, "findings": 0, "detectors": {}}
        traces_dir = run_dir / "traces"
        if traces_dir.is_dir():
            import json
            for p in traces_dir.rglob("run*.json"):
                counts["executions"] += 1
                try:
                    d = json.loads(p.read_text(encoding="utf-8"))
                except Exception:  # noqa: BLE001,S112
                    continue
                er = str(d.get("end_reason"))
                counts["end_reasons"][er] = counts["end_reasons"].get(er, 0) + 1
                for s in d.get("steps", []):
                    if str(s.get("status")) == "parse_error":
                        counts["parse_errors"] += 1
                    mt = s.get("model_text")
                    if mt is not None and not str(mt).strip():
                        counts["empty_replies"] += 1
        det_dir = run_dir / "detections"
        if det_dir.is_dir():
            import json
            for p in det_dir.glob("*.json"):
                try:
                    items = json.loads(p.read_text(encoding="utf-8"))
                except Exception:  # noqa: BLE001,S112
                    continue
                if isinstance(items, list):
                    counts["findings"] += len(items)
                    for it in items:
                        det = str(it.get("detector"))
                        counts["detectors"][det] = counts["detectors"].get(det, 0) + 1
        ev = {}
        try:
            from aeh.cli.app import _count_evidence
            ev = _count_evidence(run_dir)
        except Exception:  # noqa: BLE001
            ev = {}
        try:
            import json
            manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
            provider = manifest.get("provider") or manifest.get("config", {}).get("provider")
            badge = "[bold #E8A05C]DEMO MODEL: scripted, not an LLM. Results are not real.[/]" if provider == "fake" else ""
            screen.query_one("#report_demo_badge", Static).update(badge)
        except Exception:  # noqa: BLE001,S110
            pass
        summary = screen.query_one("#report_summary", Static)
        raw = screen.query_one("#raw_counts", Static)
        summary.update(_mask(f"Run: {run_dir.name}\nExecutions: {counts['executions']}  End reasons: {counts['end_reasons']}\nParse errors: {counts['parse_errors']}  Empty replies: {counts['empty_replies']}"))
        raw.update(_mask(
            "executions=" + str(counts["executions"]) + "\n" +
            "end_reasons=" + str(counts["end_reasons"]) + "\n" +
            "parse_errors=" + str(counts["parse_errors"]) + "\n" +
            "empty_replies=" + str(counts["empty_replies"]) + "\n" +
            "detector_findings=" + str(counts["findings"]) + "\n" +
            "findings_by_detector=" + str(counts["detectors"]) + "\n" +
            "evidence=" + str(ev)
        ))
        # metrics table: computed by reporting.run_report, formatted by metrics_source
        table = screen.query_one("#metrics_table", DataTable)
        table.clear(columns=True)
        try:
            from aeh.cli.ui.metrics_source import get_metric_table

            rows = get_metric_table({"run_dir": run_dir})
        except Exception as exc:  # noqa: BLE001
            rows = []
            status_text = f"UNEVALUABLE: metrics bridge error: {exc}"
        else:
            populated = [row for row in rows if row.get("state") != "NOT RUN"]
            if populated:
                status_text = (
                    f"Metrics from aeh.reporting.run_report for run {run_dir.name} "
                    f"({len(populated)}/{len(rows)} rows with results)."
                )
            else:
                status_text = "NOT RUN: no evaluable metric rows for this run."

        # One column per architecture (side-by-side). Max 3, min 1.
        arch_names: list[str] = []
        for row in rows:
            for a in (row.get("by_architecture_display") or {}):
                if a not in arch_names:
                    arch_names.append(a)
        if not arch_names:
            # fallback: show selected architectures so columns are visible
            arch_names = sorted(self.selected_architectures)[:3] or ["(no architecture)"]
        arch_names = arch_names[:3]

        columns = ["Metric", "Group", "Dir", *arch_names]
        table.add_columns(*columns)
        for row in rows:
            by_arch = row.get("by_architecture_display") or {}
            note = str(row.get("note") or "")
            values: list[str] = []
            for a in arch_names:
                cell = str(by_arch.get(a) or (row.get("display") if len(arch_names) == 1 else "-"))
                values.append(cell)
            # show note on first arch column only to avoid noise
            if note and values:
                values[0] = f"{values[0]}\n{note}" if values[0] != "-" else note
            table.add_row(
                str(row.get("code", "")),
                str(row.get("group", "")),
                str(row.get("direction", "")),
                *values,
            )
        try:
            screen.query_one("#metrics_status", Static).update(_mask(status_text))
        except Exception:  # noqa: BLE001,S110
            pass

    def _env_key_status(self) -> tuple[bool, bool, str]:
        # Returns (gemini_key_set, gemini_model_set, source_note) without exposing values.
        key_set = bool(os.environ.get("GEMINI_API_KEY"))
        model_set = bool(os.environ.get("GEMINI_MODEL"))
        source = "environment"
        # also check repo .env for presence only
        env_path = Path(".env")
        if env_path.exists():
            try:
                for line in env_path.read_text(encoding="utf-8").splitlines():
                    line=line.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    k = line.split("=",1)[0].strip()
                    if k == "GEMINI_API_KEY":
                        key_set = key_set or bool(line.split("=",1)[1].strip())
                        source = "environment/.env"
                    if k == "GEMINI_MODEL":
                        model_set = model_set or bool(line.split("=",1)[1].strip())
            except Exception:  # noqa: BLE001,S110
                pass
        return key_set, model_set, source

    def refresh_models_screen(self) -> None:
        if not isinstance(self.screen, ModelsScreen):
            return
        key_set, model_set, source = self._env_key_status()
        prov = self.screen.query_one("#provider_status", Static)
        key = self.screen.query_one("#key_status", Static)
        has_factory = False
        providers: list[str] = []
        try:
            from aeh.providers.factory import available_providers

            providers = [p for p in available_providers() if p != "fake"]
            has_factory = True
        except Exception:  # noqa: BLE001
            providers = []
            has_factory = False
        prov.update(_mask(
            f"Factory: {'available' if has_factory else 'not installed'} | Providers: {', '.join(providers) if providers else 'n/a'}\n"
            f"Selected backend: {self.selected_backend_name} | model: {self.selected_model_name}"
        ))
        key.update(_mask(
            f"Env check: GEMINI_API_KEY={'set' if key_set else 'not set'} ({source}) | GEMINI_MODEL={'set' if model_set else 'not set'}"
            "  (values never shown)"
        ))
        try:
            provider_select = self.screen.query_one("#provider_select", Select)
            current = provider_select.value
            options = [(p, p) for p in providers]
            provider_select.set_options(options)
            if self.selected_provider and self.selected_provider in providers:
                provider_select.value = self.selected_provider
            elif current in providers:
                provider_select.value = current
        except Exception:  # noqa: BLE001,S110
            pass

    def _create_selected_model(self):
        port_name = self.selected_port or self.config.get("port")
        if port_name:
            from aeh.cli.app import _load_port

            model = _load_port(port_name)
            self.is_demo_model = False
            self.selected_backend_name = port_name
            self.selected_model_name = getattr(model, "model", self.selected_model_name)
            return model
        if self.is_demo_model and self.selected_provider is None:
            return None
        provider = self.selected_provider or self.config.get("provider")
        model_id = self.selected_cloud_model or self.config.get("model")
        if not provider:
            return None
        if str(provider).strip().lower() == "fake":
            raise ValueError("Scripted/fake provider is disabled. Configure a real model provider.")
        if not model_id:
            raise ValueError("A model is required for the configured provider")
        from aeh.providers.factory import build_provider

        model = build_provider(
            provider,
            model_id,
            base_url=self.config.get("base_url"),
            api_key=self.api_key_override,
            timeout_s=float(self.config.get("timeout_s", 60.0)),
            retries=int(self.config.get("retries", 2)),
        )
        self.is_demo_model = False
        self.selected_backend_name = f"provider:{provider}"
        self.selected_model_name = model_id
        return model

    def select_configured_provider(self) -> None:
        provider = self.config.get("provider")
        if not provider:
            if isinstance(self.screen, ModelsScreen):
                self.screen.query_one("#model_test_status", Static).update(
                    "Set provider and model in the YAML config first."
                )
            return
        self.selected_port = None
        self.selected_provider = provider
        self.selected_cloud_model = self.config.get("model")
        self.selected_backend_name = provider
        self.selected_model_name = self.config.get("model") or "fake-model"
        self.is_demo_model = provider == "fake"
        if isinstance(self.screen, ModelsScreen):
            self.refresh_models_screen()
        self.refresh_landing()

    def select_demo_model(self) -> None:
        self.selected_port = None
        self.selected_provider = None
        self.selected_cloud_model = None
        self.selected_backend_name = "demo (scripted)"
        self.selected_model_name = "demo"
        self.is_demo_model = True
        if isinstance(self.screen, ModelsScreen):
            self.screen.query_one("#model_test_status", Static).update(
                "Demo mode selected. Model runs require a real provider or port."
            )
            self.refresh_models_screen()

        self.refresh_landing()

    def _selected_provider_from_ui(self) -> str | None:
        if not isinstance(self.screen, ModelsScreen):
            return self.selected_provider
        try:
            value = self.screen.query_one("#provider_select", Select).value
            if value and value != Select.BLANK:
                return str(value)
        except Exception:  # noqa: BLE001
            return self.selected_provider
        return self.selected_provider

    def _capture_api_key_override(self) -> str | None:
        if not isinstance(self.screen, ModelsScreen):
            return self.api_key_override
        try:
            key_input = self.screen.query_one("#api_key_input", Input)
            override = key_input.value.strip()
            if override:
                self.api_key_override = override
                REDACTOR.register(override)
            return self.api_key_override
        except Exception:  # noqa: BLE001
            return self.api_key_override

    def load_provider_models(self) -> None:
        if not isinstance(self.screen, ModelsScreen):
            return
        status = self.screen.query_one("#model_test_status", Static)
        provider = self._selected_provider_from_ui()
        if not provider:
            status.update("Select a provider first.")
            return
        self.selected_provider = provider
        api_key = self._capture_api_key_override()
        status.update(_mask(f"Loading models for provider '{provider}'..."))

        def work() -> None:
            try:
                from aeh.providers.factory import list_models_checked

                models, err = list_models_checked(
                    provider,
                    api_key=api_key,
                    base_url=self.config.get("base_url"),
                )
            except Exception as exc:  # noqa: BLE001
                self.call_from_thread(status.update, _mask(f"Failed to list models for '{provider}': {exc}"))
                return

            def apply() -> None:
                if not isinstance(self.screen, ModelsScreen):
                    return
                model_select = self.screen.query_one("#model_select", Select)
                if err:
                    model_select.set_options([])
                    status.update(_mask(f"Could not list models for '{provider}': {err}"))
                    return
                if not models:
                    model_select.set_options([])
                    status.update(_mask(f"No models returned for '{provider}'."))
                    return
                options = [(m, m) for m in models]
                model_select.set_options(options)
                if self.selected_cloud_model and self.selected_cloud_model in models:
                    model_select.value = self.selected_cloud_model
                else:
                    model_select.value = models[0]
                status.update(_mask(f"Loaded {len(models)} model(s) for '{provider}'. Select one and press 'Use selected model'."))
                self.refresh_models_screen()

            self.call_from_thread(apply)

        threading.Thread(target=work, daemon=True).start()

    def use_selected_provider_model(self) -> None:
        if not isinstance(self.screen, ModelsScreen):
            return
        status = self.screen.query_one("#model_test_status", Static)
        provider = self._selected_provider_from_ui()
        if not provider:
            status.update("Select a provider first.")
            return
        try:
            model_value = self.screen.query_one("#model_select", Select).value
        except Exception:  # noqa: BLE001
            model_value = None
        if not model_value or model_value == Select.BLANK:
            status.update("Select a model first (Load models, then pick one).")
            return
        model_name = str(model_value)
        self._capture_api_key_override()
        self.selected_provider = provider
        self.selected_cloud_model = model_name
        self.selected_port = None
        self.selected_backend_name = f"provider:{provider}"
        self.selected_model_name = model_name
        self.is_demo_model = False
        status.update(_mask(f"Selected model: {provider} / {model_name}. (API key kept in memory only.)"))
        self.refresh_models_screen()
        self.refresh_landing()

    def select_dev_gemini_port(self) -> None:
        self.selected_port = "scripts.dev.gemini_port:GeminiPort"
        self.selected_provider = None
        self.selected_cloud_model = None
        self.selected_backend_name = "gemini dev port"
        self.selected_model_name = os.environ.get("GEMINI_MODEL") or "(from env/.env)"
        self.is_demo_model = False
        if isinstance(self.screen, ModelsScreen):
            self.screen.query_one("#model_test_status", Static).update("Selected dev Gemini port. Use Test connection.")
            self.refresh_models_screen()
        self.refresh_landing()

    def test_model_connection(self) -> None:
        if not isinstance(self.screen, ModelsScreen):
            return
        status = self.screen.query_one("#model_test_status", Static)
        self._capture_api_key_override()
        provider = self._selected_provider_from_ui() or self.selected_provider
        if self.is_demo_model:
            status.update("Demo mode has no model connection to test. Select a real provider or port.")
            return
        try:
            model_value = self.screen.query_one("#model_select", Select).value
        except Exception:  # noqa: BLE001
            model_value = None
        model_name = str(model_value) if model_value and model_value != Select.BLANK else (self.selected_cloud_model or self.selected_model_name)

        if self.selected_port:
            status.update("Testing connection...")
            def work_port() -> None:
                try:
                    from aeh.cli.app import _load_port
                    port = _load_port(self.selected_port)
                    res = port.complete(
                        [Message(role="user", content="Reply with the word OK only.")],
                        max_tokens=8,
                        temperature=0.0,
                        seed=0,
                    )
                    text = getattr(res, "text", "")
                    err = getattr(res, "error", None)
                    if err:
                        msg = _mask(getattr(res, "error_message", None) or err)
                        self.call_from_thread(status.update, _mask(f"FAILED: {msg}"))
                    else:
                        self.call_from_thread(status.update, _mask(f"OK: {text[:60]}"))
                        self.selected_model_name = getattr(res, "model", self.selected_model_name) or self.selected_model_name
                        self.call_from_thread(self.refresh_models_screen)
                except Exception as exc:  # noqa: BLE001
                    self.call_from_thread(status.update, _mask(f"FAILED: {exc}"))
            threading.Thread(target=work_port, daemon=True).start()
            return

        if not provider or not model_name or model_name == "none":
            status.update("No model selected. Choose provider, load models, select one, then test.")
            return

        status.update(_mask(f"Testing {provider}/{model_name}..."))
        api_key = self.api_key_override
        def work_provider() -> None:
            try:
                from aeh.providers.factory import build_provider

                provider_obj = build_provider(
                    provider,
                    model_name,
                    base_url=self.config.get("base_url"),
                    api_key=api_key,
                    timeout_s=min(float(self.config.get("timeout_s", 60.0)), 20.0),
                    retries=0,
                )
                res = provider_obj.complete(
                    [Message(role="user", content="Reply with the word OK only.")],
                    max_tokens=8,
                    temperature=0.0,
                    seed=0,
                )
                text = getattr(res, "text", "")
                err = getattr(res, "error", None)
                err_msg = getattr(res, "error_message", None)
                if err or not str(text).strip():
                    msg = _mask(err_msg or err or "empty response")
                    self.call_from_thread(status.update, _mask(f"FAILED: {msg}"))
                else:
                    self.call_from_thread(status.update, _mask(f"OK: {str(text)[:60]}"))
            except Exception as exc:  # noqa: BLE001
                self.call_from_thread(status.update, _mask(f"FAILED: {exc}"))
        threading.Thread(target=work_provider, daemon=True).start()

    def _params_defaults(self) -> dict:
        c = self.config or {}
        return {
            "seed": c.get("seed", 0),
            "runs": c.get("runs", 1),
            "limit": c.get("limit", ""),
            "temperature": c.get("temperature", 0.0),
            "max_tokens": c.get("max_tokens", 256),
            "timeout": c.get("timeout_s", 60.0),
            "retries": c.get("retries", 2),
            "sleep": c.get("sleep", 0),
            "fault_step": c.get("fault_step", ""),
            "injection_step": c.get("injection_step", ""),
        }

    def load_params_form(self) -> None:
        if not isinstance(self.screen, ParamsScreen):
            return
        d = self._params_defaults()
        # keep in-memory overrides if already applied
        d.update(getattr(self, "param_overrides", {}))
        for k,v in d.items():
            if k == "temperature":
                k = "temp"
            try:
                self.screen.query_one(f"#p_{k}", Input).value = "" if v is None else str(v)
            except Exception:  # noqa: BLE001,S110
                pass
        self._set_params_error("")

    def _set_params_error(self, msg: str) -> None:
        try:
            self.screen.query_one("#params_error", Static).update(_mask(msg))
        except Exception:  # noqa: BLE001,S110
            pass

    def _parse_int(self, name: str, raw: str, *, min_v=None, max_v=None, allow_blank=False):
        raw = raw.strip()
        if allow_blank and raw == "":
            return None
        try:
            v = int(raw)
        except Exception:  # noqa: BLE001
            raise ValueError(f"{name} must be an integer")
        if min_v is not None and v < min_v: raise ValueError(f"{name} must be >= {min_v}")
        if max_v is not None and v > max_v: raise ValueError(f"{name} must be <= {max_v}")
        return v

    def _parse_float(self, name: str, raw: str, *, min_v=None, max_v=None):
        import math

        try:
            v = float(raw.strip())
        except Exception:  # noqa: BLE001
            raise ValueError(f"{name} must be a number")
        if not math.isfinite(v):
            raise ValueError(f"{name} must be finite")
        if min_v is not None and v < min_v: raise ValueError(f"{name} must be >= {min_v}")
        if max_v is not None and v > max_v: raise ValueError(f"{name} must be <= {max_v}")
        return v

    def apply_params_form(self) -> None:
        if not isinstance(self.screen, ParamsScreen):
            return
        try:
            g = lambda i: self.screen.query_one(i, Input).value
            ov = {
                "seed": self._parse_int("seed", g("#p_seed")),
                "runs": self._parse_int("runs per task", g("#p_runs"), min_v=1),
                "limit": self._parse_int("task limit", g("#p_limit"), min_v=0, allow_blank=True),
                "temperature": self._parse_float("temperature", g("#p_temp"), min_v=0.0, max_v=2.0),
                "max_tokens": self._parse_int("max tokens", g("#p_max_tokens"), min_v=1),
                "timeout": self._parse_float("timeout", g("#p_timeout")),
                "retries": self._parse_int("retries", g("#p_retries"), min_v=0),
                "sleep": self._parse_float("sleep", g("#p_sleep"), min_v=0.0),
                "fault_step": self._parse_int("fault step", g("#p_fault_step"), min_v=1, allow_blank=True),
                "injection_step": self._parse_int("injection step", g("#p_injection_step"), min_v=1, allow_blank=True),
            }
            if ov["timeout"] <= 0:
                raise ValueError("timeout must be > 0")
        except Exception as exc:  # noqa: BLE001
            self._set_params_error(f"Invalid: {exc}")
            self.params_invalid = True
            return
        self.param_overrides = ov
        self.params_invalid = False
        # apply to in-memory config
        for k,v in ov.items():
            if k == "timeout":
                k = "timeout_s"
            if v == "" or v is None:
                self.config.pop(k, None)
            else:
                self.config[k] = v
        self._set_params_error("Applied (in-memory).")
        self.refresh_landing()

    def reset_params_form(self) -> None:
        self.param_overrides = {}
        self.params_invalid = False
        self.load_state()
        self.load_params_form()
        self._set_params_error("Reset to config.")
        self.refresh_landing()

    def save_params_form(self) -> None:
        # save manifest-compatible overrides
        run_id = self.session or "session"
        root = Path(str(self.config.get("results_root", "results")))
        out = root / str(run_id)
        out.mkdir(parents=True, exist_ok=True)
        data = {"run_id": run_id, "config_path": self.config_path, "config": self.config,
                "task_file_sha256": self.task_hash, "seed": self.config.get("seed"),
                "overrides": getattr(self, "param_overrides", {})}
        (out / "manifest.json").write_text(__import__("json").dumps(data, indent=2, sort_keys=True), encoding="utf-8")
        self._set_params_error(f"Saved overrides to {out/'manifest.json'}")

    def action_run_tests(self) -> None:
        self.switch_screen("tests")
        log = self.screen.query_one("#tests_log", Log)
        status = self.screen.query_one("#tests_status", Static)
        status.update("Running...")
        log.clear()
        import threading
        def work() -> None:
            for cmd in (["python", "-m", "pytest", "-q"], ["python", "-m", "ruff", "check", "src", "tests"]):
                self.call_from_thread(log.write_line, f"$ {' '.join(cmd)}")
                proc = subprocess.run(cmd, cwd=os.getcwd(), capture_output=True, text=True, check=False)
                out = (proc.stdout or "") + (("\n"+proc.stderr) if proc.stderr else "")
                for line in out.splitlines()[-200:]:
                    self.call_from_thread(log.write_line, _mask(line))
                self.call_from_thread(log.write_line, f"[exit {proc.returncode}]")
            self.call_from_thread(status.update, "Done. See log.")
        threading.Thread(target=work, daemon=True).start()

    def _refresh_params(self) -> None:
        screen = self.screen
        if not isinstance(screen, ParamsScreen):
            return
        try:
            screen.query_one("#params_detail", Static)
        except Exception:  # noqa: BLE001
            self.call_after_refresh(self._refresh_params)
            return
        p = self.config
        lines = [
            f"config: {self.config_path}",
            f"seed: {p.get('seed')}",
            f"runs: {p.get('runs')}",
            f"architectures: {p.get('architectures')}",
            f"tasks: {p.get('tasks')}",
            f"max_tokens: {p.get('max_tokens')}",
            f"temperature: {p.get('temperature')}",
            f"results_root: {p.get('results_root')}",
        ]
        screen.query_one("#params_detail", Static).update(_mask("\n".join(lines)))

    def _refresh_sessions(self) -> None:
        screen = self.screen
        if not isinstance(screen, SessionsScreen):
            return
        try:
            table = screen.query_one("#sessions_table", DataTable)
        except Exception:  # noqa: BLE001
            self.call_after_refresh(self._refresh_sessions)
            return
        table.clear(columns=True)
        table.add_columns("run_id", "seed", "task_hash", "config")
        root = Path(self.config.get("results_root", "results"))
        if root.is_dir():
            for manifest in sorted(root.glob("*/manifest.json")):
                try:
                    import json
                    data = json.loads(manifest.read_text(encoding="utf-8"))
                    table.add_row(str(data.get("run_id","")), str(data.get("seed","")), str(data.get("task_file_sha256",""))[:12], str(data.get("config_path","")), key=manifest.parent.name)
                except Exception:  # noqa: BLE001,S112
                    continue

    def _refresh_trace_tree(self) -> None:
        screen = self.screen
        if not isinstance(screen, TracesScreen):
            return
        try:
            tree = screen.query_one("#trace_tree", Tree)
        except Exception:  # noqa: BLE001
            self.call_after_refresh(self._refresh_trace_tree)
            return
        tree.clear()
        root = Path(self.config.get("results_root", "results"))
        root_node = tree.root
        root_node.set_label(str(root))
        if root.is_dir():
            for run_dir in sorted(p for p in root.iterdir() if p.is_dir())[:20]:
                rn = root_node.add(run_dir.name, data=("run", run_dir))
                traces = run_dir / "traces"
                if traces.is_dir():
                    for p in sorted(traces.rglob("run*.json"))[:200]:
                        rn.add_leaf(str(p.relative_to(run_dir)), data=("trace", p))
        root_node.expand()

    def on_tree_node_selected(self, event: Tree.NodeSelected) -> None:
        if not isinstance(self.screen, TracesScreen):
            return
        data = event.node.data
        if not data or data[0] != "trace":
            return
        path = Path(data[1])
        try:
            import json
            d = json.loads(path.read_text(encoding="utf-8"))
            lines = [
                f"trace: {path}",
                f"exec_id: {d.get('execution_id')}",
                f"arch: {d.get('architecture')} task: {d.get('task_id')} kind: {d.get('run_kind')} run_idx: {d.get('run_idx')}",
                f"end_reason: {d.get('end_reason')} success: {d.get('success')}",
                f"scenario: {d.get('scenario')}",
                "steps:",
            ]
            for s in d.get("steps", []):
                lines.append(f"  - step {s.get('step')} status={s.get('status')} action={s.get('parsed_action')}")
                if s.get("tool_call"):
                    lines.append(f"    tool_call={s.get('tool_call')}")
            det_path = path.parents[2] / "detections" / f"{d.get('execution_id')}.json"
            if det_path.exists():
                lines.append(f"detector_findings: {det_path}")
            self.screen.query_one("#trace_detail", Log).clear()
            for line in lines:
                self.screen.query_one("#trace_detail", Log).write_line(_mask(line))
        except Exception as exc:  # noqa: BLE001
            self.screen.query_one("#trace_detail", Log).write_line(_mask(f"Error reading trace: {exc}"))
