from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from aeh.core.errors import RunError, RunLockedError
from aeh.services.runs import RunExecutionService

TASK_FIXTURE = Path(__file__).parents[2] / "fixtures" / "tasks.json"


def _write_config(tmp_path: Path, *, runs: int = 1, kinds: list[str] | None = None) -> Path:
    config = {
        "seed": 7,
        "runs": runs,
        "tasks": str(TASK_FIXTURE),
        "architectures": ["stateful"],
        "run_kinds": kinds or ["clean"],
        "max_tokens": 32,
        "temperature": 0.0,
        "provider": "fake",
        "model": "fake-model",
    }
    path = tmp_path / "config.yaml"
    path.write_text(json.dumps(config), encoding="utf-8")
    return path


def _wait_for_terminal(service: RunExecutionService, job_id: str, timeout_s: float = 10.0) -> dict:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        job = service.get_job(job_id)
        assert job is not None
        if job["status"] in {"complete", "completed", "failed", "cancelled", "interrupted", "partial"}:
            return job
        time.sleep(0.05)
    raise AssertionError(f"job did not finish: {service.get_job(job_id)}")


def test_run_sync_executes_and_persists_state(tmp_path: Path) -> None:
    config = _write_config(tmp_path)
    service = RunExecutionService(results_root=tmp_path / "results")

    job = service.run_sync(
        config_path=config,
        provider="fake",
        model="fake-model",
        run_id="sync-run",
        limit=1,
    )

    assert job["status"] == "complete"
    assert job["run_id"] == "sync-run"
    assert job["planned"] == 1
    assert job["completed"] == 1
    assert job["failed"] == 0
    assert job["remaining"] == 0
    assert job["result"]["run_id"] == "sync-run"

    run_dir = tmp_path / "results" / "sync-run"
    assert (run_dir / "manifest.json").is_file()
    assert (run_dir / "run_state.json").is_file()
    assert list((run_dir / "traces").rglob("run*.json"))


def test_background_execution_and_progress_subscription(tmp_path: Path) -> None:
    config = _write_config(tmp_path, runs=1, kinds=["clean", "fault"])
    service = RunExecutionService(results_root=tmp_path / "results")

    started = service.start_run(
        config_path=config,
        provider="fake",
        model="fake-model",
        run_id="bg-run",
        background=True,
    )
    sub = service.subscribe(started["job_id"])
    job = _wait_for_terminal(service, started["job_id"])
    assert job["status"] == "complete"
    assert job["planned"] == 6

    events = []
    while True:
        event = sub.poll(timeout=0.1)
        if event is None:
            break
        events.append(event)
    sub.close()

    types = [e.get("type") for e in events]
    assert "job.queued" in types
    assert "job.started" in types
    assert "run.progress" in types
    assert "job.finished" in types


def test_resume_compatible_run_skips_completed_work(tmp_path: Path) -> None:
    config = _write_config(tmp_path, runs=1, kinds=["clean", "fault"])
    service = RunExecutionService(results_root=tmp_path / "results")

    first = service.run_sync(
        config_path=config,
        provider="fake",
        model="fake-model",
        run_id="resume-run",
        max_executions=1,
    )
    assert first["status"] in {"partial", "cancelled"}
    assert first["completed"] == 1
    assert first["remaining"] == 5

    second = service.run_sync(
        config_path=config,
        provider="fake",
        model="fake-model",
        run_id="resume-run",
    )
    assert second["status"] == "complete"
    assert second["completed"] == 6
    # existing trace should have been skipped
    assert second["skipped"] >= 1


def test_incompatible_resume_is_rejected(tmp_path: Path) -> None:
    config = _write_config(tmp_path, runs=1, kinds=["clean", "fault"])
    service = RunExecutionService(results_root=tmp_path / "results")

    first = service.run_sync(
        config_path=config,
        provider="fake",
        model="fake-model",
        run_id="mismatch-run",
        max_executions=1,
    )
    assert first["completed"] == 1
    assert first["remaining"] == 5

    with pytest.raises(RunError, match="incompatible experiment configuration"):
        service.run_sync(
            config_path=config,
            provider="fake",
            model="fake-model",
            run_id="mismatch-run",
            run_kinds=["clean"],  # different selection
        )


def test_duplicate_run_protection_via_lock(tmp_path: Path) -> None:
    config = _write_config(tmp_path, runs=1, kinds=["clean", "fault"])
    service = RunExecutionService(results_root=tmp_path / "results")

    from aeh.runner.run_store import RunLock

    lock = RunLock(tmp_path / "results", "locked-run")
    lock.acquire()
    try:
        with pytest.raises(RunLockedError):
            service.run_sync(
                config_path=config,
                provider="fake",
                model="fake-model",
                run_id="locked-run",
            )
    finally:
        lock.release()


def test_cooperative_cancellation_stops_between_executions(tmp_path: Path) -> None:
    config = _write_config(tmp_path, runs=2, kinds=["clean", "fault"])
    service = RunExecutionService(results_root=tmp_path / "results")

    # Slow provider so we can cancel between plan executions.
    original_build = service.provider_service.build_provider

    def slow_build(*args, **kwargs):
        model = original_build(*args, **kwargs)
        real = model.complete

        def delayed(request):
            time.sleep(0.3)
            return real(request)

        model.complete = delayed  # type: ignore[method-assign]
        return model

    service.provider_service.build_provider = slow_build  # type: ignore[method-assign]

    started = service.start_run(
        config_path=config,
        provider="fake",
        model="fake-model",
        run_id="cancel-run",
        background=True,
        sleep_s=0.0,
    )

    # Wait until first progress event, then request cancellation.
    deadline = time.time() + 15
    saw_progress = False
    while time.time() < deadline:
        job = service.get_job(started["job_id"])
        assert job is not None
        if job["completed"] >= 1:
            service.cancel_job(started["job_id"])
            saw_progress = True
            break
        time.sleep(0.02)
    assert saw_progress

    job = _wait_for_terminal(service, started["job_id"], timeout_s=15)
    assert job["status"] == "cancelled"
    assert job["stop_reason"] == "cancelled"
    assert job["completed"] >= 1
    assert job["remaining"] >= 1

    # Lock must be released after cancellation.
    from aeh.runner.run_store import RunLock

    lock = RunLock(tmp_path / "results", "cancel-run")
    lock.acquire()
    lock.release()


def test_error_handling_and_cleanup(tmp_path: Path) -> None:
    config = _write_config(tmp_path)
    service = RunExecutionService(results_root=tmp_path / "results")

    secret = "test-secret-value-1234567890abcd"
    def boom(*args, **kwargs):
        raise RuntimeError(f"boom {secret}")

    service.provider_service.build_provider = boom  # type: ignore[method-assign]

    with pytest.raises(RuntimeError, match="boom"):
        service.run_sync(
            config_path=config,
            provider="fake",
            model="fake-model",
            run_id="error-run",
        )

    job = next(item for item in service.list_jobs() if item["run_id"] == "error-run")
    assert job["status"] == "failed"
    assert job["error"]
    assert secret not in (job["error"] or "")

    # Lock must be released after failure.
    from aeh.runner.run_store import RunLock

    lock = RunLock(tmp_path / "results", "error-run")
    lock.acquire()
    lock.release()
