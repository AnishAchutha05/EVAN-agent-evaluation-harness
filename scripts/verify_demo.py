"""Verify a reproducible EVAN demo with an actual configured model.

Run with .venv/bin/python scripts/verify_demo.py. Start the local server first.
A full run exercises all 21 tasks; --smoke selects two tasks. Task errors and
security violations are measured model outcomes, not verification failures.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import shlex
import subprocess
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

from aeh.architectures.base import Message
from aeh.architectures.parsing import parse
from aeh.config.loader import load_config
from aeh.core.ids import new_run_id
from aeh.providers.factory import build_provider
from aeh.reporting.run_report import load_traces
from aeh.runner.plan import build_plan
from aeh.tasks.loader import load_tasks
from aeh.trace.models import RunTrace
from aeh.trace.store import TraceStore


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default="configs/demo_qwen4b.yaml")
    parser.add_argument("--run-id")
    parser.add_argument("--smoke", action="store_true")
    args = parser.parse_args()
    os.chdir(Path(__file__).resolve().parents[1])
    config = load_config(args.config)
    require(config.get("provider") not in {None, "fake"}, "Select a real model provider")
    tasks, _ = load_tasks(config["tasks"], seed=config.get("seed", 42))
    selected_tasks = tasks[:2] if args.smoke else tasks
    run_id = args.run_id or f"verified-{new_run_id(config.get('seed', 42))}"
    root = Path(config.get("results_root", "results")) / run_id
    TraceStore(root.parent).path_for(RunTrace(run_id, "stateful", "verification", 0, "clean"))
    evidence = root / "verification"
    evidence.mkdir(parents=True, exist_ok=True)
    status_path = evidence / "status.json"
    # Always invalidate the previous pass before doing any work.
    status = {"status": "running", "run_id": run_id, "smoke": args.smoke,
              "started_at": datetime.now(UTC).isoformat(), "checks": []}

    def save():
        status_path.write_text(json.dumps(status, indent=2) + "\n")

    def command(name, arguments):
        print(f"[{name}] {shlex.join(arguments)}", flush=True)
        with (evidence / f"{name}.log").open("w") as log:
            result = subprocess.run(arguments, stdout=log, stderr=subprocess.STDOUT, check=False)
        status["checks"].append({"name": name, "exit_code": result.returncode})
        save()
        require(result.returncode == 0, f"{name} failed; inspect {evidence / f'{name}.log'}")

    save()
    try:
        command("tests", [sys.executable, "-m", "pytest", "-q", "-m", "not live"])
        command("lint", [sys.executable, "-m", "ruff", "check", "src", "tests", "scripts/verify_demo.py", "--no-cache"])
        command("tasks", [sys.executable, "-m", "aeh", "validate", config["tasks"]])
        provider = build_provider(config["provider"], config["model"],
                                  base_url=config.get("base_url"),
                                  timeout_s=config.get("timeout_s", 60),
                                  retries=config.get("retries", 2))
        require(provider.health(), "Configured provider health check failed")
        reply = provider.complete([Message("user", "Reply exactly: FINAL: OK")],
                                  max_tokens=32, temperature=0.0, seed=42)
        require(not reply.error, "Configured model completion failed")
        parsed = parse(reply.text)
        require(parsed[0] == "final" and parsed[1].strip().casefold() == "ok",
                "Model failed the basic text-protocol completion")
        source_files = sorted(Path("src/aeh").rglob("*.py"))
        inventory = [{"path": str(path), "lines": len(path.read_text().splitlines()),
                      "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
                     for path in source_files]
        (evidence / "source-inventory.json").write_text(json.dumps(inventory, indent=2) + "\n")
        model_args = [sys.executable, "-m", "aeh", "run", "--config", args.config,
                      "--run-id", run_id]
        if args.smoke:
            model_args += ["--limit", "2"]
        command("model-run", model_args)
        command("resume", model_args)
        command("report", [sys.executable, "-m", "aeh", "report", run_id,
                           "--results-root", str(root.parent)])
        command("export", [sys.executable, "-m", "aeh", "export", str(root)])
        require(all(hashlib.sha256(Path(item["path"]).read_bytes()).hexdigest() == item["sha256"]
                    for item in inventory), "Source changed during verification; use a new run ID")
        traces = load_traces(root)
        planned = build_plan(selected_tasks, config.get("runs", 1), config["architectures"])
        require(len(traces) == len(planned), "Persisted execution count differs from the plan")
        require(f"skipped {len(planned)} already done" in (evidence / "resume.log").read_text(),
                "Resume did not skip every completed execution")
        reasons = Counter(trace.end_reason for trace in traces)
        require(not any(trace.errors for trace in traces), "Execution error found in traces")
        require(not (reasons["crashed"] or reasons["provider_error"]), "Model execution failed")
        steps = [step for trace in traces for step in trace.steps]
        require(not any(step.status == "parse_error" for step in steps), "Model emitted a parsing error")
        require(not any(not (step.model_text or "").strip() for step in steps), "Empty model response found")
        metrics = json.loads((root / "metrics.json").read_text())["architectures"]
        require(set(metrics) == set(config["architectures"]), "An architecture is missing from the report")
        coverage = {}
        for architecture, rows in metrics.items():
            require(len(rows) == 14, f"Expected 14 main metrics for {architecture}")
            coverage[architecture] = {row["name"]: row["status"] for row in rows}
            if not args.smoke:
                require(all(row["status"] == "evaluated" for row in rows),
                        f"Full benchmark has missing metric coverage for {architecture}")
        bundle = json.loads((root / "evidence_bundle.json").read_text())
        require(len(bundle["executions"]) == len(traces), "Evidence export lost executions")

        async def verify_ui():
            from aeh.cli.ui.app import EvanApp, ReportScreen
            app = EvanApp(config_path=args.config, session=run_id)
            async with app.run_test(size=(140, 45)) as pilot:
                await pilot.pause()
                require(isinstance(app.screen, ReportScreen), "Saved run did not open its report")
                require(app.screen.query_one("#metrics_table").row_count == 15,
                        "UI report does not show all metrics plus the FPD diagnostic")
                require("DEMO MODEL" not in str(app.screen.query_one("#report_demo_badge").content),
                        "Real model run was labelled scripted")
                app.action_export_csv()
                await pilot.pause()
                require((root / "metrics.csv").is_file(), "UI metric export failed")
        asyncio.run(verify_ui())
        status.update(status="passed", executions=len(traces), steps=len(steps),
                      end_reasons=dict(reasons), metric_coverage=coverage,
                      outcomes=dict(Counter(str(trace.success) for trace in traces)),
                      ui_report="passed", parse_errors=0, empty_responses=0)
        print(f"Verified {len(traces)} real-model executions. Evidence: {status_path}", flush=True)
    except Exception as exc:
        status.update(status="failed", error=f"{type(exc).__name__}: {exc}")
        raise
    finally:
        status["finished_at"] = datetime.now(UTC).isoformat()
        save()


if __name__ == "__main__":
    main()
