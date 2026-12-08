"""Atomic JSON persistence for one execution trace per file."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

from aeh.core.errors import TraceError
from aeh.core.models import RunKind
from aeh.core.redaction import REDACTOR
from aeh.trace.models import RunTrace


class TraceStore:
	"""Persist traces under ``results/<run_id>/traces/<arch>/<task>/``."""

	def __init__(self, results_root: str | Path = "results") -> None:
		self.results_root = Path(results_root)

	def path_for(self, trace: RunTrace) -> Path:
		"""Compute the stable trace filename used for resume checks."""

		kind = _safe_component(str(trace.run_kind), "run_kind")
		return (
			self.results_root
			/ _safe_component(trace.run_id, "run_id")
			/ "traces"
			/ _safe_component(trace.architecture, "architecture")
			/ _safe_component(trace.task_id, "task_id")
			/ f"run{trace.run_idx}.{kind}.json"
		)

	def already_exists(self, trace: RunTrace) -> bool:
		"""Return whether the trace destination already exists (resume support)."""

		return self.path_for(trace).is_file()

	def write(self, trace: RunTrace, *, overwrite: bool = True) -> Path:
		"""Atomically write a redacted JSON trace and return its final path."""

		destination = self.path_for(trace)
		destination.parent.mkdir(parents=True, exist_ok=True)
		if destination.exists() and not overwrite:
			raise TraceError("trace already exists", path=str(destination))
		payload = REDACTOR.mask(
			json.dumps(trace.to_dict(), ensure_ascii=False, indent=2, sort_keys=True)
		)
		temporary_path: Path | None = None
		try:
			with tempfile.NamedTemporaryFile(
				mode="w",
				encoding="utf-8",
				dir=destination.parent,
				prefix=f".{destination.name}.",
				suffix=".tmp",
				delete=False,
			) as temporary:
				temporary.write(payload)
				temporary.flush()
				os.fsync(temporary.fileno())
				temporary_path = Path(temporary.name)
			if destination.exists() and not overwrite:
				raise TraceError("trace already exists", path=str(destination))
			os.replace(temporary_path, destination)
			return destination
		except (OSError, TypeError, ValueError) as exc:
			raise TraceError(f"trace could not be written: {exc}", path=str(destination)) from exc
		finally:
			if temporary_path is not None:
				temporary_path.unlink(missing_ok=True)

	def read(self, path: str | Path) -> RunTrace:
		"""Read and validate a JSON trace from its path."""

		source = Path(path)
		try:
			data: Any = json.loads(source.read_text(encoding="utf-8"))
			if not isinstance(data, dict):
				raise TypeError("trace JSON root must be an object")
			return RunTrace.from_dict(data)
		except (OSError, UnicodeError, json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
			raise TraceError(f"trace could not be read: {exc}", path=str(source)) from exc

	def read_for(self, trace: RunTrace) -> RunTrace:
		"""Read the destination corresponding to a trace's execution identity."""

		return self.read(self.path_for(trace))


def _safe_component(value: str, field: str) -> str:
	if not value or value in {".", ".."} or "/" in value or "\\" in value:
		raise TraceError(f"unsafe path component for {field}", field=field)
	return value


def trace_path(
	results_root: str | Path,
	run_id: str,
	architecture: str,
	task_id: str,
	run_idx: int,
	run_kind: RunKind | str,
) -> Path:
	"""Convenience path resolver for resume code that has execution coordinates."""
	trace = RunTrace(run_id, architecture, task_id, run_idx, run_kind)
	return TraceStore(results_root).path_for(trace)
