"""Plain-text formatting helpers for Quiet Bench.

These helpers only shape values returned by existing services. They do not
calculate metrics, infer artifact state or write anything.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any

from aeh.cli.ui.quiet.state import ActiveRunState
from aeh.core.redaction import REDACTOR


def redact(value: object) -> str:
    return REDACTOR.mask(str(value))


def one_line(value: object, default: str = "--") -> str:
    if value is None:
        return default
    text = " ".join(redact(value).split())
    return text or default


def truncate(text: str, width: int, ellipsis: str = "...") -> str:
    if width <= 0:
        return ""
    if len(text) <= width:
        return text
    if width <= len(ellipsis):
        return text[:width]
    return text[: width - len(ellipsis)] + ellipsis


def short_id(value: object, width: int = 12) -> str:
    text = one_line(value)
    if text == "--":
        return text
    if len(text) <= width:
        return text
    if width <= 3:
        return truncate(text, width)
    head = (width - 3 + 1) // 2
    tail = width - 3 - head
    return text[:head] + "..." + (text[-tail:] if tail else "")


def display_identifier(value: object, *, full: bool, width: int = 12) -> str:
    if value is None or str(value).strip() == "":
        return "--"
    return one_line(value) if full else short_id(value, width)


def yes_no(value: object) -> str:
    if value is None:
        return "--"
    return "YES" if bool(value) else "NO"


def fmt_count(value: object) -> str:
    if isinstance(value, bool) or not isinstance(value, int):
        return "--"
    return str(value)


def format_updated(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        return "--"
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return truncate(one_line(value), 16)
    return parsed.strftime("%m-%d %H:%M")


def status_is_running(status: object) -> bool:
    return isinstance(status, str) and status.strip().casefold() == "running"


def display_status(status: object, stop_reason: object = None, *, compact: bool = True) -> str:
    status_text = one_line(status, "unknown").upper()
    reason = one_line(stop_reason, "") if stop_reason is not None else ""
    if not reason:
        return status_text
    if compact:
        return f"{status_text}/{reason}"
    return f"{status_text} / {reason}"


def _mapping(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _text_or(value: object, default: str) -> str:
    if value is None:
        return default
    text = one_line(value)
    return default if text == "--" else text


def provider_model(manifest: object, metadata: object) -> tuple[str, str]:
    manifest_map = _mapping(manifest)
    metadata_map = _mapping(metadata)
    execution_settings = _mapping(metadata_map.get("execution_settings"))
    provider = execution_settings.get("provider")
    if provider is None:
        provider = manifest_map.get("provider")
    model = execution_settings.get("model")
    if model is None:
        model = manifest_map.get("model")
    return _text_or(provider, "not recorded"), _text_or(model, "not recorded")


def revision_label(manifest: object, metadata: object) -> str:
    manifest_map = _mapping(manifest)
    metadata_map = _mapping(metadata)
    candidate = manifest_map.get("model_revision_provenance")
    if not isinstance(candidate, Mapping):
        candidate = metadata_map.get("model_revision")
    if not isinstance(candidate, Mapping):
        return "not recorded"
    status = one_line(candidate.get("status"), "").casefold()
    if status == "available":
        revision = _text_or(candidate.get("revision"), "not recorded")
        source = _text_or(candidate.get("source"), "")
        return f"available: {revision}" + (f" ({source})" if source else "")
    if status == "unavailable":
        reason = _text_or(candidate.get("reason"), "reason not recorded")
        return f"unavailable: {reason}"
    return "not recorded"


def selected_list(metadata: object, key: str) -> list[str] | None:
    metadata_map = _mapping(metadata)
    if metadata_map.get("metadata_available") is False:
        return None
    raw = metadata_map.get(key)
    if not isinstance(raw, (list, tuple)):
        return None
    return [one_line(item) for item in raw]


def selected_task_count(metadata: object) -> int | None:
    metadata_map = _mapping(metadata)
    if metadata_map.get("metadata_available") is False:
        return None
    raw_count = metadata_map.get("selected_task_count")
    if isinstance(raw_count, int) and not isinstance(raw_count, bool):
        return raw_count
    tasks = selected_list(metadata, "selected_task_ids")
    return len(tasks) if tasks is not None else None


def evaluation_mode_label(metadata: object) -> str:
    metadata_map = _mapping(metadata)
    if metadata_map.get("metadata_available") is False:
        mode = _text_or(metadata_map.get("evaluation_mode"), "unclassified")
        return f"{mode} (legacy manifest)"
    return _text_or(metadata_map.get("evaluation_mode"), "not recorded")


def presence_label(value: object) -> str:
    if value is None:
        return "not recorded"
    if isinstance(value, (Mapping, list, tuple)):
        return "present" if len(value) > 0 else "not recorded"
    return "present" if bool(value) else "not recorded"


def build_overview_lines(
    detail: Mapping[str, Any],
    *,
    compact: bool,
    full_ids: bool,
) -> list[str]:
    """Format an existing RunInspectionService detail payload for display."""

    manifest = detail.get("manifest")
    manifest_map = _mapping(manifest)
    run_state = detail.get("run_state")
    state_map = _mapping(run_state) if isinstance(run_state, Mapping) else None
    metadata = _mapping(detail.get("experiment_metadata"))
    artifacts = _mapping(detail.get("artifacts"))
    warnings = detail.get("warnings")
    warning_list = warnings if isinstance(warnings, list) else []

    run_id = one_line(detail.get("run_id"))
    status = one_line(detail.get("status"), "unknown")
    stop_reason = state_map.get("stop_reason") if state_map is not None else None
    provider, model = provider_model(manifest, metadata)

    lines: list[str] = []
    lines.append(f"RUN ID      {run_id}")
    lines.append(f"STATUS      {display_status(status, stop_reason, compact=compact)}")
    if status_is_running(status):
        lines.append(
            "NOTE        Artifact status RUNNING does not prove a live process; liveness is unknown."
        )

    lines.append("")
    lines.append("IDENTITY AND PROVENANCE")
    lines.append(f"  provider     {provider}")
    lines.append(f"  model        {model}")
    lines.append(f"  revision     {revision_label(manifest, metadata)}")
    fingerprint = manifest_map.get("experiment_fingerprint")
    fingerprint_text = (
        display_identifier(fingerprint, full=full_ids, width=20)
        if fingerprint is not None
        else "not recorded"
    )
    lines.append(f"  fingerprint  {fingerprint_text}")
    lines.append(
        "  identity     "
        + presence_label(manifest_map.get("experiment_identity") if manifest else None)
    )
    lines.append(
        "  custom arch  "
        + presence_label(
            manifest_map.get("custom_architecture_provenance") if manifest else None
        )
    )
    lines.append(f"  metadata     evaluation mode {evaluation_mode_label(metadata)}")

    lines.append("")
    lines.append("CONFIGURATION FROM MANIFEST")
    if metadata.get("metadata_available") is False:
        lines.append("  not recorded (legacy or unclassified manifest)")
    else:
        architectures = selected_list(metadata, "selected_architectures")
        tasks = selected_list(metadata, "selected_task_ids")
        scenarios = selected_list(metadata, "selected_run_kinds")
        repetitions = metadata.get("repetitions")
        arch_count = len(architectures) if architectures is not None else None
        task_count = selected_task_count(metadata)
        scenario_count = len(scenarios) if scenarios is not None else None
        if compact:
            lines.append(
                "  architectures "
                + fmt_count(arch_count)
                + "   tasks "
                + fmt_count(task_count)
                + "   scenarios "
                + fmt_count(scenario_count)
                + "   repetitions "
                + fmt_count(repetitions)
            )
        else:
            lines.append(
                f"  architectures ({fmt_count(arch_count)}): "
                + (", ".join(architectures) if architectures else "--")
            )
            lines.append(
                f"  tasks ({fmt_count(task_count)}): "
                + (", ".join(tasks) if tasks else "--")
            )
            lines.append(
                f"  scenarios ({fmt_count(scenario_count)}): "
                + (", ".join(scenarios) if scenarios else "--")
            )
            lines.append(f"  repetitions: {fmt_count(repetitions)}")

    lines.append("")
    lines.append("STATE (persisted artifact values; no live inference)")
    if state_map is None:
        lines.append("  run_state.json not recorded; state counters are unavailable.")
    else:
        lines.append(
            "  recorded "
            + fmt_count(state_map.get("completed"))
            + "   planned "
            + fmt_count(state_map.get("planned"))
            + "   skipped "
            + fmt_count(state_map.get("skipped"))
        )
        lines.append(
            "  errors "
            + fmt_count(state_map.get("failed"))
            + "   remaining "
            + fmt_count(state_map.get("remaining"))
        )
        lines.append(
            "  stop reason "
            + one_line(state_map.get("stop_reason"), "none")
            + "   invocations "
            + fmt_count(state_map.get("invocation_count"))
            + "   max executions "
            + fmt_count(state_map.get("max_executions"))
        )

    lines.append("")
    lines.append("WARNINGS")
    if warning_list:
        for warning in warning_list:
            lines.append(f"  ! {one_line(warning)}")
    else:
        lines.append("  none reported")

    lines.append("")
    lines.append("ARTIFACTS (presence and counts only)")
    lines.append(
        "  manifest "
        + yes_no(artifacts.get("manifest"))
        + "   run_state "
        + yes_no(artifacts.get("run_state"))
        + "   metrics.json "
        + yes_no(artifacts.get("metrics_json"))
    )
    lines.append(
        "  metrics.csv "
        + yes_no(artifacts.get("metrics_csv"))
        + "   evidence_bundle "
        + yes_no(artifacts.get("evidence_bundle"))
    )
    lines.append(
        "  traces "
        + fmt_count(artifacts.get("trace_count"))
        + "   detections "
        + fmt_count(artifacts.get("detection_count"))
        + "   attribution "
        + fmt_count(artifacts.get("attribution_count"))
        + "   recovery "
        + fmt_count(artifacts.get("recovery_count"))
    )

    lines.append("")
    lines.append("UNAVAILABLE IN M1")
    lines.append("  Resume and Export are not enabled. Metrics and Evidence views are not enabled.")
    lines.append("  No launch, inference check or artifact write is available from this screen.")
    return lines


def _resolved_run_id(active: ActiveRunState) -> str:
    raw = one_line(active.run_id, "<pending>")
    if not raw or raw == "<pending>":
        return "resolving..."
    return raw


def format_active_run_strip(active: ActiveRunState) -> str:
    """Format truthful in-session job state for the persistent strip."""
    prefix = "ACTIVE RUN" if active.is_live else "LAST RUN"
    run_label = short_id(_resolved_run_id(active), 24)
    status = display_status(active.status, active.stop_reason)
    if active.cancel_requested and active.is_live and "CANCEL" not in status.upper():
        status += " / cancellation requested"
    planned = str(active.planned) if active.planned > 0 else "--"
    handled = str(active.completed)
    parts = [f"{prefix} {run_label}", f"STATUS {status}", f"{handled}/{planned} done"]
    if active.is_live:
        if active.remaining:
            parts.append(f"{active.remaining} left")
    elif active.failed:
        parts.append(f"{active.failed} failed")
    return "  |  ".join(parts)


def format_progress_bar(completed: object, planned: object, width: int = 24) -> str:
    """Render a text progress bar without changing service counters."""
    if (
        isinstance(planned, bool)
        or not isinstance(planned, int)
        or planned <= 0
        or isinstance(completed, bool)
        or not isinstance(completed, int)
    ):
        return "[?] planned total not available"
    clamped = max(0, min(completed, planned))
    filled = round((clamped / planned) * width)
    bar = "#" * filled + "." * (width - filled)
    percent = round((clamped / planned) * 100)
    return f"[{bar}] {clamped}/{planned} ({percent}%)"


def format_monitor_event(event: Mapping[str, Any]) -> str:
    """Format one RunExecutionService event using safe, redacted fields only."""
    kind = one_line(event.get("type"), "event")
    if kind == "job.queued":
        return "Job queued"
    if kind == "job.started":
        return "Job started"
    if kind == "job.cancel_requested":
        return "Cancellation requested; stops between executions"
    if kind == "job.finished":
        status = one_line(event.get("status"), "unknown")
        return f"Job finished: {status}"
    if kind == "job.failed":
        return "Job failed: " + one_line(event.get("error"), "unknown error")
    if kind == "job.interrupted":
        return "Job interrupted"
    if kind == "run.resolved":
        return (
            "Run resolved: "
            + one_line(event.get("run_id"))
            + " (planned "
            + one_line(event.get("planned"))
            + ")"
        )
    if kind in {"run.manifest_created", "run.resumed"}:
        action = "Manifest created" if kind == "run.manifest_created" else "Run resumed"
        return f"{action}: {one_line(event.get('run_id'))}"
    if kind == "run.progress":
        parts = [
            f"Progress {fmt_count(event.get('index'))}/{fmt_count(event.get('total'))}",
            f"task {one_line(event.get('task_id'))}",
            f"arch {one_line(event.get('architecture'))}",
        ]
        if event.get("run_idx") is not None:
            parts.append(f"run {one_line(event.get('run_idx'))}")
        parts.append(f"kind {one_line(event.get('run_kind'))}")
        return "  ".join(parts)
    if kind == "run.event":
        nested = event.get("event")
        if not isinstance(nested, Mapping):
            return "Run event"
        event_type = one_line(nested.get("event_type"), "event")
        detail_parts: list[str] = []
        for key in ("arch", "task_id", "run_idx", "kind", "step", "status", "tool", "allowed", "violation", "detector", "severity", "end_reason", "success"):
            if key not in nested:
                continue
            value = nested.get(key)
            if isinstance(value, bool):
                text = "yes" if value else "no"
            elif value is None:
                text = "none"
            else:
                text = one_line(value)
            detail_parts.append(f"{key} {text}")
        if event_type == "ErrorEvent" and nested.get("message") is not None:
            detail_parts.append("message " + truncate(one_line(nested.get("message")), 120))
        detail = "  ".join(detail_parts)
        return f"Event {event_type}" + (f": {detail}" if detail else "")
    return f"Event {kind}"
