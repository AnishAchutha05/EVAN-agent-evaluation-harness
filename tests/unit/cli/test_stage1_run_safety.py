import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from typer.testing import CliRunner

from aeh.cli.app import app
from aeh.runner.run_store import RunLock

runner = CliRunner()
TASK_FIXTURE = Path(__file__).parents[2] / "fixtures" / "tasks.json"
DUMMY_PORT = "tests.support.dummy_port:DummyPort"
REPO_ROOT = Path(__file__).parents[3]


def _write_config(
    tmp_path: Path,
    *,
    name: str = "config.yaml",
    seed: int = 0,
    results_root: Path | None = None,
) -> Path:
    config = tmp_path / name
    root = results_root or (tmp_path / "results")
    config.write_text(
        "\n".join(
            [
                f"seed: {seed}",
                "architectures: [stateful]",
                f"tasks: {TASK_FIXTURE}",
                "max_tokens: 64",
                "temperature: 0.0",
                f"results_root: {root}",
            ]
        ),
        encoding="utf-8",
    )
    return config


def _run(config: Path, run_id: str, *args: str):
    return runner.invoke(
        app,
        [
            "run",
            "--config",
            str(config),
            "--port",
            DUMMY_PORT,
            "--run-id",
            run_id,
            *args,
        ],
    )


def _snapshot(run_dir: Path) -> dict[str, bytes]:
    return {
        str(path.relative_to(run_dir)): path.read_bytes()
        for path in sorted(run_dir.rglob("*"))
        if path.is_file()
    }


def _forbid_model_and_sandbox(monkeypatch: pytest.MonkeyPatch) -> None:
    def _fail(*_args, **_kwargs):
        raise AssertionError("model loading or sandbox setup must not run")

    monkeypatch.setattr("aeh.cli.app._load_port", _fail)
    monkeypatch.setattr("aeh.sandbox.manager.SandboxManager.create_builtin_sandbox", _fail)


def _subprocess_env() -> dict[str, str]:
    env = os.environ.copy()
    paths = [str(REPO_ROOT / "src"), str(REPO_ROOT)]
    if env.get("PYTHONPATH"):
        paths.append(env["PYTHONPATH"])
    env["PYTHONPATH"] = os.pathsep.join(paths)
    return env


def test_orphan_directory_rejected_before_model_sandbox_or_traces(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    results_root = tmp_path / "results"
    config = _write_config(tmp_path, results_root=results_root)
    run_dir = results_root / "orphan-run"
    orphan_trace = run_dir / "traces" / "stateful" / "lookup-01" / "run0.clean.json"
    orphan_trace.parent.mkdir(parents=True)
    orphan_trace.write_text('{"orphan": true}', encoding="utf-8")
    before = _snapshot(run_dir)
    _forbid_model_and_sandbox(monkeypatch)

    result = _run(config, "orphan-run", "--limit", "1", "--runs", "1", "--run-kind", "CLEAN")

    assert result.exit_code == 1
    output = result.stdout + (result.stderr or "")
    assert "Refusing" in output
    assert "manifest" in output.lower()
    assert not (run_dir / "manifest.json").exists()
    assert _snapshot(run_dir) == before
    # Lock was released on the rejection path.
    with RunLock(results_root, "orphan-run"):
        pass


def test_empty_run_directory_can_be_claimed_atomically_and_lock_released(
    tmp_path: Path,
) -> None:
    results_root = tmp_path / "results"
    config = _write_config(tmp_path, results_root=results_root)
    run_dir = results_root / "empty-run"
    run_dir.mkdir(parents=True)

    result = _run(config, "empty-run", "--limit", "1", "--runs", "1", "--run-kind", "CLEAN")

    assert result.exit_code == 0, result.stdout
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["run_id"] == "empty-run"
    assert manifest["experiment_metadata"]["metadata_available"] is True
    traces = list((run_dir / "traces").rglob("run*.json"))
    assert len(traces) == 1
    assert not list(run_dir.glob(".manifest.json.*"))
    with RunLock(results_root, "empty-run"):
        pass


def test_locked_run_id_rejected_before_model_load_and_writes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    results_root = tmp_path / "results"
    config = _write_config(tmp_path, results_root=results_root)
    _forbid_model_and_sandbox(monkeypatch)
    lock = RunLock(results_root, "locked-run")
    lock.acquire()
    try:
        result = _run(
            config, "locked-run", "--limit", "1", "--runs", "1", "--run-kind", "CLEAN"
        )
    finally:
        lock.release()

    assert result.exit_code == 1
    output = result.stdout + (result.stderr or "")
    assert "Refusing" in output
    assert "locked" in output.lower()
    assert not (results_root / "locked-run").exists()


def test_incompatible_resume_leaves_manifest_and_traces_untouched_and_skips_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    results_root = tmp_path / "results"
    config = _write_config(tmp_path, results_root=results_root)
    run_id = "protected-resume"
    first = _run(config, run_id, "--limit", "1", "--runs", "1", "--run-kind", "CLEAN")
    assert first.exit_code == 0, first.stdout
    run_dir = results_root / run_id
    before = _snapshot(run_dir)
    assert len(list((run_dir / "traces").rglob("run*.json"))) == 1

    _forbid_model_and_sandbox(monkeypatch)
    second = _run(config, run_id, "--limit", "2", "--runs", "1", "--run-kind", "CLEAN")

    assert second.exit_code == 1
    output = second.stdout + (second.stderr or "")
    assert "Refusing to resume" in output
    assert _snapshot(run_dir) == before
    with RunLock(results_root, run_id):
        pass


def test_compatible_resume_preserves_manifest_and_releases_lock(tmp_path: Path) -> None:
    results_root = tmp_path / "results"
    config = _write_config(tmp_path, results_root=results_root)
    run_id = "compatible-resume"
    args = ("--limit", "1", "--runs", "1", "--run-kind", "CLEAN")
    first = _run(config, run_id, *args)
    assert first.exit_code == 0, first.stdout
    manifest_path = results_root / run_id / "manifest.json"
    manifest_before = manifest_path.read_bytes()

    second = _run(config, run_id, *args)

    assert second.exit_code == 0, second.stdout
    assert "Resuming run" in second.stdout
    assert manifest_path.read_bytes() == manifest_before
    with RunLock(results_root, run_id):
        pass


def test_lock_released_after_cli_failure_and_manifest_was_claimed(tmp_path: Path) -> None:
    results_root = tmp_path / "results"
    config = _write_config(tmp_path, results_root=results_root)
    run_id = "model-failure"
    result = runner.invoke(
        app,
        [
            "run",
            "--config",
            str(config),
            "--port",
            "tests.support.dummy_port:MissingClass",
            "--run-id",
            run_id,
            "--limit",
            "1",
            "--runs",
            "1",
            "--run-kind",
            "CLEAN",
        ],
    )

    assert result.exit_code == 1
    output = result.stdout + (result.stderr or "")
    assert "Model error" in output
    assert (results_root / run_id / "manifest.json").is_file()
    assert not (results_root / run_id / "traces").exists()
    with RunLock(results_root, run_id):
        pass


def test_independent_run_ids_execute_concurrently(tmp_path: Path) -> None:
    results_root = tmp_path / "results"
    config = _write_config(tmp_path, results_root=results_root)
    env = _subprocess_env()
    procs: list[subprocess.Popen[str]] = []
    try:
        for run_id in ("parallel-one", "parallel-two"):
            proc = subprocess.Popen(
                [
                    sys.executable,
                    "-c",
                    "from aeh.cli.app import app; app()",
                    "run",
                    "--config",
                    str(config),
                    "--port",
                    DUMMY_PORT,
                    "--run-id",
                    run_id,
                    "--limit",
                    "1",
                    "--runs",
                    "1",
                    "--run-kind",
                    "CLEAN",
                ],
                cwd=REPO_ROOT,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            procs.append(proc)
        for proc in procs:
            out, err = proc.communicate(timeout=30)
            assert proc.returncode == 0, f"stdout={out}\nstderr={err}"
    finally:
        for proc in procs:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)

    for run_id in ("parallel-one", "parallel-two"):
        run_dir = results_root / run_id
        assert (run_dir / "manifest.json").is_file()
        assert len(list((run_dir / "traces").rglob("run*.json"))) == 1
        with RunLock(results_root, run_id):
            pass


SLOW_PORT_MODULE = """
import os
import time
from pathlib import Path
from types import SimpleNamespace


class SlowPort:
    model = "slow"

    def complete(self, messages, *, max_tokens=512, temperature=0.0, seed=42):
        Path(os.environ["AEH_TEST_STARTED"]).write_text("started", encoding="utf-8")
        release = Path(os.environ["AEH_TEST_RELEASE"])
        deadline = time.monotonic() + 10
        while not release.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        return SimpleNamespace(
            text="FINAL: 42",
            latency_s=0.0,
            total_latency_s=0.0,
            prompt_tokens=1,
            completion_tokens=1,
            attempts=1,
            model="slow",
            finish_reason="stop",
            error=None,
            error_message=None,
        )
"""


def test_concurrent_processes_same_cli_run_id_reject_second_without_corruption(
    tmp_path: Path,
) -> None:
    results_root = tmp_path / "results"
    config = _write_config(tmp_path, results_root=results_root)
    port_dir = tmp_path / "ports"
    port_dir.mkdir()
    (port_dir / "slow_port_mod.py").write_text(SLOW_PORT_MODULE, encoding="utf-8")
    started = tmp_path / "started"
    release = tmp_path / "release"
    env = _subprocess_env()
    env["PYTHONPATH"] = os.pathsep.join([str(port_dir), env["PYTHONPATH"]])
    env["AEH_TEST_STARTED"] = str(started)
    env["AEH_TEST_RELEASE"] = str(release)
    procs: list[subprocess.Popen[str]] = []
    try:
        for _ in range(2):
            proc = subprocess.Popen(
                [
                    sys.executable,
                    "-c",
                    "from aeh.cli.app import app; app()",
                    "run",
                    "--config",
                    str(config),
                    "--port",
                    "slow_port_mod:SlowPort",
                    "--run-id",
                    "same-cli-run",
                    "--limit",
                    "1",
                    "--runs",
                    "1",
                    "--run-kind",
                    "CLEAN",
                ],
                cwd=REPO_ROOT,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            procs.append(proc)

        deadline = time.monotonic() + 15
        while not started.exists() and time.monotonic() < deadline:
            for proc in procs:
                assert proc.poll() is None, "winner exited before becoming active"
            time.sleep(0.02)
        assert started.exists(), "winner never began execution"

        # Wait until the losing process has failed on the lock while the
        # winner is still inside its model call.
        deadline = time.monotonic() + 15
        while all(proc.poll() is None for proc in procs) and time.monotonic() < deadline:
            time.sleep(0.02)
        release.write_text("release", encoding="utf-8")
        results = [proc.communicate(timeout=20) for proc in procs]
    finally:
        release.write_text("release", encoding="utf-8")
        for proc in procs:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)

    assert sorted(proc.returncode for proc in procs) == [0, 1]
    loser_index = next(i for i, proc in enumerate(procs) if proc.returncode == 1)
    loser_out, loser_err = results[loser_index]
    assert "Refusing" in (loser_out + loser_err)
    assert "locked" in (loser_out + loser_err).lower()
    run_dir = results_root / "same-cli-run"
    assert json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))["run_id"] == "same-cli-run"
    assert len(list((run_dir / "traces").rglob("run*.json"))) == 1
    assert not list(run_dir.glob(".manifest.json.*"))
    with RunLock(results_root, "same-cli-run"):
        pass
