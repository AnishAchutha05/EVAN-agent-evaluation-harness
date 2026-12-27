"""Run-directory ownership, locking, and atomic manifest persistence.

The lock file lives beside run directories under ``<results_root>/.locks`` so
it is never mistaken for a run artifact. Locking combines an in-process thread
lock with an OS-level advisory/exclusive file lock so concurrent threads and
processes using the same run id cannot execute at the same time.
"""

from __future__ import annotations

import errno
import hashlib
import json
import os
import tempfile
import threading
from enum import Enum
from pathlib import Path
from typing import Any, BinaryIO, Self

from aeh.core.errors import OrphanRunDirectoryError, RunError, RunLockedError

MANIFEST_FILENAME = "manifest.json"
LOCK_DIRECTORY = ".locks"

_PROCESS_LOCKS_GUARD = threading.Lock()
_PROCESS_LOCKS: dict[str, threading.Lock] = {}


def validate_run_id(run_id: str) -> str:
    """Reject run ids that are unsafe path components."""
    if (
        not isinstance(run_id, str)
        or not run_id
        or run_id in {".", ".."}
        or "/" in run_id
        or "\\" in run_id
        or "\x00" in run_id
    ):
        raise RunError(f"unsafe run_id: {run_id!r}")
    return run_id


def run_lock_path(results_root: str | Path, run_id: str) -> Path:
    """Return the lock path for ``run_id`` without exposing it as a path component."""
    validate_run_id(run_id)
    digest = hashlib.sha256(run_id.encode("utf-8")).hexdigest()
    return Path(results_root) / LOCK_DIRECTORY / f"{digest}.lock"


def _process_lock_for(path: Path) -> threading.Lock:
    key = os.path.normcase(str(path.resolve(strict=False)))
    with _PROCESS_LOCKS_GUARD:
        lock = _PROCESS_LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _PROCESS_LOCKS[key] = lock
        return lock


def _lock_file(handle: BinaryIO) -> None:
    if os.name == "nt":
        import msvcrt

        handle.seek(0, os.SEEK_END)
        if handle.tell() == 0:
            handle.write(b"\0")
            handle.flush()
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl

        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)


def _unlock_file(handle: BinaryIO) -> None:
    if os.name == "nt":
        import msvcrt

        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _is_lock_busy_error(exc: OSError) -> bool:
    if isinstance(exc, BlockingIOError):
        return True
    busy_errnos = {
        errno.EACCES,
        errno.EAGAIN,
        getattr(errno, "EWOULDBLOCK", errno.EAGAIN),
        getattr(errno, "EDEADLK", errno.EACCES),
    }
    if exc.errno in busy_errnos:
        return True
    return getattr(exc, "winerror", None) in {33, 36}


class RunLock:
    """Cross-platform exclusive lock for one run id under a results root."""

    def __init__(self, results_root: str | Path, run_id: str) -> None:
        self.results_root = Path(results_root)
        self.run_id = validate_run_id(run_id)
        self.path = run_lock_path(self.results_root, self.run_id)
        self._thread_lock = _process_lock_for(self.path)
        self._handle: BinaryIO | None = None
        self._acquired = False

    @property
    def acquired(self) -> bool:
        return self._acquired

    def acquire(self) -> RunLock:
        if self._acquired:
            raise RunLockedError(
                f"Run {self.run_id} is already locked by this process",
                run_id=self.run_id,
                lock_path=str(self.path),
            )
        if not self._thread_lock.acquire(blocking=False):
            raise RunLockedError(
                f"Run {self.run_id} is already active in this process",
                run_id=self.run_id,
                lock_path=str(self.path),
            )
        handle: BinaryIO | None = None
        try:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                handle = open(self.path, "a+b")  # noqa: SIM115 - owned and closed in release()
            except OSError as exc:
                raise RunError(
                    f"could not open run lock for {self.run_id}: {exc}",
                    run_id=self.run_id,
                    lock_path=str(self.path),
                ) from exc
            try:
                _lock_file(handle)
            except OSError as exc:
                if _is_lock_busy_error(exc):
                    raise RunLockedError(
                        f"Run {self.run_id} is already locked by another active execution",
                        run_id=self.run_id,
                        lock_path=str(self.path),
                    ) from exc
                raise RunError(
                    f"could not lock run {self.run_id}: {exc}",
                    run_id=self.run_id,
                    lock_path=str(self.path),
                ) from exc
        except Exception:
            try:
                if handle is not None:
                    handle.close()
            finally:
                self._thread_lock.release()
            raise
        self._handle = handle
        self._acquired = True
        return self

    def release(self) -> None:
        if not self._acquired:
            return
        handle = self._handle
        self._handle = None
        self._acquired = False
        try:
            if handle is not None:
                try:
                    try:
                        _unlock_file(handle)
                    except OSError:
                        pass
                finally:
                    handle.close()
        finally:
            self._thread_lock.release()

    def __enter__(self) -> Self:
        return self.acquire()

    def __exit__(self, exc_type: object, exc: object, tb: object) -> bool:
        self.release()
        return False


class RunDirectoryKind(str, Enum):
    NEW = "new"
    EMPTY = "empty"
    EXISTING = "existing_manifest"


def inspect_run_directory(run_dir: str | Path) -> RunDirectoryKind:
    """Classify a run directory without writing to it.

    A non-empty directory without a manifest is treated as an orphan run
    artifact tree and rejected fail-closed.
    """
    root = Path(run_dir)
    if not root.exists():
        return RunDirectoryKind.NEW
    if not root.is_dir():
        raise RunError(
            f"run path exists and is not a directory: {root}",
            run_dir=str(root),
        )
    manifest_path = root / MANIFEST_FILENAME
    if manifest_path.exists():
        if not manifest_path.is_file():
            raise RunError(
                f"run manifest path is not a regular file: {manifest_path}",
                run_dir=str(root),
                manifest_path=str(manifest_path),
            )
        return RunDirectoryKind.EXISTING
    try:
        entries = sorted(entry.name for entry in root.iterdir())
    except OSError as exc:
        raise RunError(
            f"could not inspect run directory {root}: {exc}",
            run_dir=str(root),
        ) from exc
    if not entries:
        return RunDirectoryKind.EMPTY
    preview = ", ".join(entries[:5])
    if len(entries) > 5:
        preview += ", ..."
    raise OrphanRunDirectoryError(
        f"run directory {root} contains artifacts but no {MANIFEST_FILENAME} "
        f"({preview}); refusing to adopt an untracked run directory",
        run_dir=str(root),
        entries=entries,
    )


def create_manifest_atomic(
    run_dir: str | Path,
    manifest: dict[str, Any],
) -> Path:
    """Atomically create ``run_dir/manifest.json`` without overwriting an existing one."""
    root = Path(run_dir)
    destination = root / MANIFEST_FILENAME
    if destination.exists():
        raise RunError(
            f"refusing to overwrite existing run manifest: {destination}",
            run_dir=str(root),
            manifest_path=str(destination),
        )
    root.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True)
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            dir=root,
            prefix=f".{MANIFEST_FILENAME}.",
            suffix=".tmp",
            delete=False,
        ) as temporary:
            temporary.write(payload)
            temporary.flush()
            os.fsync(temporary.fileno())
            temporary_path = Path(temporary.name)
        if destination.exists():
            raise RunError(
                f"refusing to overwrite existing run manifest: {destination}",
                run_dir=str(root),
                manifest_path=str(destination),
            )
        os.replace(temporary_path, destination)
        temporary_path = None
        _fsync_directory(root)
        return destination
    except RunError:
        raise
    except OSError as exc:
        raise RunError(
            f"run manifest could not be written atomically: {exc}",
            run_dir=str(root),
            manifest_path=str(destination),
        ) from exc
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def update_manifest_atomic(
    run_dir: str | Path,
    manifest: dict[str, Any],
) -> Path:
    """Atomically replace ``run_dir/manifest.json`` for an existing run."""

    root = Path(run_dir)
    destination = root / MANIFEST_FILENAME
    if not destination.exists():
        raise RunError(
            f"cannot update missing run manifest: {destination}",
            run_dir=str(root),
            manifest_path=str(destination),
        )
    if not destination.is_file():
        raise RunError(
            f"run manifest path is not a regular file: {destination}",
            run_dir=str(root),
            manifest_path=str(destination),
        )
    payload = json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True)
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            newline="\n",
            dir=root,
            prefix=f".{MANIFEST_FILENAME}.",
            suffix=".tmp",
            delete=False,
        ) as temporary:
            temporary.write(payload)
            temporary.flush()
            os.fsync(temporary.fileno())
            temporary_path = Path(temporary.name)
        os.replace(temporary_path, destination)
        temporary_path = None
        _fsync_directory(root)
        return destination
    except OSError as exc:
        raise RunError(
            f"run manifest could not be updated atomically: {exc}",
            run_dir=str(root),
            manifest_path=str(destination),
        ) from exc
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)


def _fsync_directory(path: Path) -> None:
    if os.name == "nt":
        return
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


__all__ = [
    "LOCK_DIRECTORY",
    "MANIFEST_FILENAME",
    "RunDirectoryKind",
    "RunLock",
    "create_manifest_atomic",
    "inspect_run_directory",
    "run_lock_path",
    "update_manifest_atomic",
    "validate_run_id",
]
