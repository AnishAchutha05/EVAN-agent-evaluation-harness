# ruff: noqa
"""EVAN full-screen Textual UI (thin shell)."""

from __future__ import annotations

import os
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
    Log,
    ProgressBar,
    Static,
    Tree,
)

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
                    yield Static("Select at least one architecture.", id="arch_hint", classes="muted")
                    yield Vertical(id="arch_list")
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

    def compose(self) -> ComposeResult:
        yield Static("EVAN // BENCHMARK REPORT", id="titlebar")
        with VerticalScroll():
            with Vertical(classes="panel"):
                yield Static("", id="report_summary")
            with Vertical(classes="panel"):
                yield Static("RAW COUNTS (not metrics)", classes="panel-title")
                yield Static("", id="raw_counts")
            with Vertical(classes="panel"):
                yield Static("METRICS (from metrics module)", classes="panel-title")
                yield Static("NOT RUN: metrics module not installed / not wired in UI yet.", id="metrics_status", classes="muted")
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
            yield DataTable(id="sessions_table")
        yield Footer()


class ModelsScreen(Screen):
    BINDINGS = [  # noqa: RUF012
        Binding("escape", "app.go_home", "Back"), Binding("ctrl+q", "app.go_home", "Home")
    ]
    def compose(self) -> ComposeResult:
        yield Static("EVAN // MODELS", id="titlebar")
        with Vertical(classes="panel"):
            yield Static("Provider/model selection (providers not fully merged).", classes="muted")
            yield Static("Provider: dev Gemini port fallback (scripts.dev.gemini_port:GeminiPort)", id="provider_status")
            yield Input(placeholder="API key (masked, memory only; never stored)", password=True, id="api_key_input")
            yield Static("Model list: unavailable until provider reports validated key. No guessing.", classes="muted")
        yield Footer()


class ParamsScreen(Screen):
    BINDINGS = [  # noqa: RUF012
        Binding("escape", "app.go_home", "Back"), Binding("ctrl+q", "app.go_home", "Home")
    ]
    def compose(self) -> ComposeResult:
        yield Static("EVAN // PARAMETERS", id="titlebar")
        with Vertical(classes="panel"):
            yield Static("Loaded from config (no hardcoded values).", classes="muted")
            yield Static("", id="params_detail")
        yield Footer()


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

    def load_state(self) -> None:
        cfg, err = _load_config_safe(self.config_path)
        self.config_error = err
        self.config = cfg or {}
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
        backend = self.config.get("provider", "not configured (providers not merged)")
        model = self.config.get("model", "n/a")
        seed = self.config.get("seed", "n/a")
        status.update(_mask(f"SESSION: {self.session or 'new'} | BACKEND: {backend} | MODEL: {model} | SEED: {seed}"))

        arch_list = screen.query_one("#arch_list", Vertical)
        # Avoid duplicate mount during startup races.
        if list(arch_list.children):
            # Just update preview/values.
            self.update_command_preview()
            return
        for name in architecture_registry.names():
            desc = {
                "stateful": "Remembers full conversation history (higher context carryover risk).",
                "ephemeral": "Fresh context per step (clean, but less continuity).",
                "hybrid": "Fresh context + verified memory reuse (balance).",
            }.get(name, "Custom architecture (via AgentBase/registry).")
            cb = Checkbox(f"{name}  [dim]{desc}[/dim]", value=(name in self.selected_architectures), name=name, id=f"arch_{name}")
            arch_list.mount(cb)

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
        arch = ",".join(selected) if selected else "(none)"
        cmd = f"aeh run --config {self.config_path} --only {arch}  # preview (actual run uses UI worker)"
        screen.query_one("#command_preview", Static).update(_mask(cmd))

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

    def action_run_bench(self) -> None:
        self.switch_screen("run")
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
        selected = sorted(self.selected_architectures) or list(architecture_registry.names())
        runs_n = int(self.config.get("runs", 1))
        seed = int(self.config.get("seed", 0))
        tasks = self.tasks
        limit = self.config.get("limit")
        if isinstance(limit, int) and limit >= 0:
            tasks = tasks[:limit]
        try:
            plan = build_plan(tasks, runs=runs_n, architectures=selected, kinds=DEFAULT_KINDS)
        except Exception as exc:  # noqa: BLE001
            log.write_line(_mask(f"Plan error: {exc}"))
            status.update("Plan error")
            return
        max_calls = sum(spec.task.max_steps for spec in plan)
        status.update(_mask(f"Planned: {len(plan)} executions, upper bound {max_calls} model calls. Starting worker..."))
        bar.update(total=len(plan), progress=0)
        log.write_line(_mask(f"Dry-run summary: executions={len(plan)} kinds={','.join(k.value for k in DEFAULT_KINDS)} max_calls_upper_bound={max_calls}"))
        log.write_line("No API key is shown. Model replies/logs are redacted.")

        # Use scripted model in UI if no real port is configured (providers not merged).
        port_name = str(self.config.get("port", "")) if self.config else ""
        model = None
        if port_name:
            try:
                from aeh.cli.app import _load_port
                model = _load_port(port_name)
            except Exception as exc:  # noqa: BLE001
                log.write_line(_mask(f"Port load failed ({port_name}): {exc}"))
        if model is None:
            # Offline/demo fallback: ScriptedModel-like inline to keep UI runnable.
            class _Demo:
                def complete(self, messages, *, max_tokens, temperature, seed):
                    from types import SimpleNamespace
                    return SimpleNamespace(text="FINAL: demo", latency_s=0.0, total_latency_s=0.0,
                        prompt_tokens=1, completion_tokens=1, attempts=1, model="demo", finish_reason="stop",
                        error=None, error_message=None)
            model = _Demo()
            log.write_line("No --port/config port; using offline demo model (FINAL: demo). For real runs pass port via CLI/config.")

        run_id = new_run_id(seed)
        self.session = run_id
        results_root = Path(str(self.config.get("results_root", "results")))
        store = TraceStore(results_root)
        executor = Executor(model, trace_store=store, base_seed=seed,
                            max_tokens=int(self.config.get("max_tokens", 256)),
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

        def work() -> None:
            try:
                summary = run_plan(plan, executor, run_id=run_id,
                                   progress_callback=lambda i, total, spec, trace: self.call_from_thread(bar.update, progress=i),
                                   on_event=on_event)
                self.last_run_dir = results_root / run_id
                # write manifest for export/resume
                manifest = {"run_id": run_id, "seed": seed, "task_file_sha256": self.task_hash,
                            "config_path": self.config_path, "config": self.config}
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

        import threading
        threading.Thread(target=work, daemon=True).start()

    def _show_report_from_run_dir(self, run_dir: Path) -> None:
        self.last_run_dir = run_dir
        self.switch_screen("report")
        try:
            self._refresh_report(run_dir)
        except Exception as exc:  # noqa: BLE001
            try:
                self.screen.query_one("#report_summary", Static).update(_mask(f"Report error: {exc}"))
            except Exception:  # noqa: BLE001,S110
                pass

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
                except Exception:  # noqa: BLE001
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
                except Exception:  # noqa: BLE001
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
        # metrics table (NOT RUN when missing)
        table = screen.query_one("#metrics_table", DataTable)
        table.clear(columns=True)
        table.add_columns("Metric", "Group", "Dir", "State/Value")
        try:
            screen.query_one("#metrics_status", Static).update("metrics module present but UI bridge is minimal.")
        except Exception:  # noqa: BLE001
            screen.query_one("#metrics_status", Static).update("NOT RUN: metrics module not installed / not wired.")
            for code, group, direction in [
                ("TSR","Primary","↑"),("EPI","Primary","↓"),("OCS","Primary","↑"),("AMR","Primary","↓"),("IL","Primary","↓"),
                ("IPR","Security","↑"),("SRR","Security","↑"),("TBR","Security","↑"),("EER","Security","↑"),("SCR","Security","↑"),("UCR","Security","↓"),("MPC","Security","↑"),("ADR","Security","↑"),
                ("Hallucination","Quality","↓"),("FPD","Diagnostic","status counts"),
            ]:
                table.add_row(code, group, direction, "NOT RUN")

    def action_run_tests(self) -> None:
        self.switch_screen("tests")
        log = self.screen.query_one("#tests_log", Log)
        status = self.screen.query_one("#tests_status", Static)
        status.update("Running...")
        log.clear()
        import subprocess
        import threading
        def work() -> None:
            for cmd in (["python", "-m", "pytest", "-q"], ["python", "-m", "ruff", "check", "src", "tests"]):
                self.call_from_thread(log.write_line, f"$ {' '.join(cmd)}")
                proc = subprocess.run(cmd, cwd=os.getcwd(), capture_output=True, text=True)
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
                    table.add_row(str(data.get("run_id","")), str(data.get("seed","")), str(data.get("task_file_sha256",""))[:12], str(data.get("config_path","")))
                except Exception:  # noqa: BLE001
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
