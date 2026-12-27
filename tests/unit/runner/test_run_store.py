import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from aeh.core.errors import OrphanRunDirectoryError, RunError, RunLockedError
from aeh.runner import run_store
from aeh.runner.run_store import (
    RunDirectoryKind,
    RunLock,
    create_manifest_atomic,
    inspect_run_directory,
)

REPO_ROOT = Path(__file__).parents[3]


def _env() -> dict[str, str]:
    env = os.environ.copy()
    paths = [str(REPO_ROOT / "src"), str(REPO_ROOT)]
    if env.get("PYTHONPATH"):
        paths.append(env["PYTHONPATH"])
    env["PYTHONPATH"] = os.pathsep.join(paths)
    return env


def _wait_for(predicate, proc: subprocess.Popen[str] | None = None, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        if proc is not None and proc.poll() is not None:
            out, err = proc.communicate(timeout=1)
            raise AssertionError(
                f"worker exited early rc={proc.returncode}\nstdout={out}\nstderr={err}"
            )
        time.sleep(0.01)
    raise AssertionError("timed out waiting for worker state")


def test_concurrent_threads_same_run_id_exactly_one_acquires(tmp_path: Path) -> None:
    barrier = threading.Barrier(2)
    release_winner = threading.Event()
    outcomes: list[str] = []
    errors: list[BaseException] = []

    def worker() -> None:
        try:
            barrier.wait(timeout=5)
            lock = RunLock(tmp_path / "results", "same-run")
            try:
                lock.acquire()
            except RunLockedError:
                outcomes.append("busy")
                release_winner.set()
            else:
                outcomes.append("acquired")
                release_winner.wait(timeout=5)
                lock.release()
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)
            release_winner.set()

    threads = [threading.Thread(target=worker) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
    assert not any(thread.is_alive() for thread in threads)
    assert not errors
    assert sorted(outcomes) == ["acquired", "busy"]

    # Lock is released and reusable after both threads finish.
    with RunLock(tmp_path / "results", "same-run"):
        pass


def test_lock_busy_and_release_after_exception(tmp_path: Path) -> None:
    root = tmp_path / "results"
    first = RunLock(root, "run-a")
    first.acquire()
    try:
        second = RunLock(root, "run-a")
        with pytest.raises(RunLockedError):
            second.acquire()
        # Lock files stay outside the run artifact directory.
        assert (root / ".locks").is_dir()
        assert not (root / "run-a").exists()
    finally:
        first.release()
    first.release()  # release is idempotent

    with pytest.raises(RuntimeError), RunLock(root, "run-a"):
        raise RuntimeError("boom")
    with RunLock(root, "run-a"):
        pass


def test_independent_run_ids_and_roots_do_not_block_each_other(tmp_path: Path) -> None:
    lock_a = RunLock(tmp_path / "root-a", "run-a")
    lock_b = RunLock(tmp_path / "root-a", "run-b")
    lock_c = RunLock(tmp_path / "root-b", "run-a")
    try:
        lock_a.acquire()
        lock_b.acquire()
        lock_c.acquire()
    finally:
        lock_a.release()
        lock_b.release()
        lock_c.release()


EXCLUSIVE_WORKER = """
import sys
import time
from pathlib import Path
from aeh.core.errors import RunLockedError
from aeh.runner.run_store import RunLock

root, run_id, go, started, result, done = sys.argv[1:7]
Path(started).write_text("started", encoding="utf-8")
while not Path(go).exists():
    time.sleep(0.01)
lock = RunLock(root, run_id)
try:
    lock.acquire()
except RunLockedError:
    Path(result).write_text("busy", encoding="utf-8")
else:
    Path(result).write_text("acquired", encoding="utf-8")
    deadline = time.monotonic() + 10
    while not Path(done).exists() and time.monotonic() < deadline:
        time.sleep(0.01)
    lock.release()
"""


def test_concurrent_processes_same_run_id_exactly_one_wins(tmp_path: Path) -> None:
    root = tmp_path / "results"
    shared = tmp_path / "sync"
    shared.mkdir()
    go = shared / "go"
    done = shared / "done"
    procs: list[subprocess.Popen[str]] = []
    try:
        for index in (1, 2):
            proc = subprocess.Popen(
                [
                    sys.executable,
                    "-c",
                    EXCLUSIVE_WORKER,
                    str(root),
                    "same-process-run",
                    str(go),
                    str(shared / f"started-{index}"),
                    str(shared / f"result-{index}"),
                    str(done),
                ],
                cwd=REPO_ROOT,
                env=_env(),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            procs.append(proc)
        _wait_for(
            lambda: all((shared / f"started-{i}").exists() for i in (1, 2)),
        )
        go.write_text("go", encoding="utf-8")
        _wait_for(
            lambda: all((shared / f"result-{i}").exists() for i in (1, 2)),
        )
        results = sorted(
            (shared / f"result-{i}").read_text(encoding="utf-8") for i in (1, 2)
        )
        assert results == ["acquired", "busy"]
        done.write_text("done", encoding="utf-8")
        for proc in procs:
            out, err = proc.communicate(timeout=10)
            assert proc.returncode == 0, f"stdout={out}\nstderr={err}"
    finally:
        done.write_text("done", encoding="utf-8")
        for proc in procs:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)


HOLD_WORKER = """
import sys
import time
from pathlib import Path
from aeh.runner.run_store import RunLock

root, run_id, ready = sys.argv[1:4]
lock = RunLock(root, run_id)
lock.acquire()
Path(ready).write_text("ready", encoding="utf-8")
time.sleep(60)
"""


def test_process_termination_releases_lock(tmp_path: Path) -> None:
    root = tmp_path / "results"
    ready = tmp_path / "ready"
    proc = subprocess.Popen(
        [sys.executable, "-c", HOLD_WORKER, str(root), "killed-run", str(ready)],
        cwd=REPO_ROOT,
        env=_env(),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        _wait_for(lambda: ready.exists(), proc=proc)
        with pytest.raises(RunLockedError):
            RunLock(root, "killed-run").acquire()
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
        with RunLock(root, "killed-run"):
            pass
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)


def test_inspect_run_directory_classifies_and_rejects_orphans(tmp_path: Path) -> None:
    run_dir = tmp_path / "results" / "run-1"
    assert inspect_run_directory(run_dir) is RunDirectoryKind.NEW

    run_dir.mkdir(parents=True)
    assert inspect_run_directory(run_dir) is RunDirectoryKind.EMPTY

    (run_dir / "orphan.txt").write_text("artifact", encoding="utf-8")
    with pytest.raises(OrphanRunDirectoryError) as raised:
        inspect_run_directory(run_dir)
    assert "manifest.json" in str(raised.value)
    assert raised.value.context["entries"] == ["orphan.txt"]

    (run_dir / "manifest.json").write_text("{}", encoding="utf-8")
    assert inspect_run_directory(run_dir) is RunDirectoryKind.EXISTING

    file_path = tmp_path / "not-a-directory"
    file_path.write_text("x", encoding="utf-8")
    with pytest.raises(RunError):
        inspect_run_directory(file_path)

    bad_manifest = tmp_path / "results" / "run-2"
    bad_manifest.mkdir(parents=True)
    (bad_manifest / "manifest.json").mkdir()
    with pytest.raises(RunError):
        inspect_run_directory(bad_manifest)


def test_create_manifest_atomic_writes_without_overwrite_or_temp_leak(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run_dir = tmp_path / "results" / "atomic-run"
    manifest = {"run_id": "atomic-run", "seed": 7, "nested": {"b": 2, "a": 1}}
    destination = create_manifest_atomic(run_dir, manifest)
    assert destination == run_dir / "manifest.json"
    assert json.loads(destination.read_text(encoding="utf-8")) == manifest
    assert sorted(p.name for p in run_dir.iterdir()) == ["manifest.json"]
    original_bytes = destination.read_bytes()

    with pytest.raises(RunError):
        create_manifest_atomic(run_dir, {"run_id": "changed"})
    assert destination.read_bytes() == original_bytes

    failed_dir = tmp_path / "results" / "failed-run"
    monkeypatch.setattr(run_store.os, "replace", lambda *a, **k: (_ for _ in ()).throw(OSError("boom")))
    with pytest.raises(RunError):
        create_manifest_atomic(failed_dir, {"run_id": "failed"})
    assert not (failed_dir / "manifest.json").exists()
    assert list(failed_dir.iterdir()) == []
