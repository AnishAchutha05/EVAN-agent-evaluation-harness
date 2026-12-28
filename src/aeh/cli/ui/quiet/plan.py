"""Pure UI helpers for M2 preview/plan review (no research logic)."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from aeh.cli.ui.quiet.state import DesignerDraft


def draft_signature(draft: DesignerDraft) -> str:
    """Stable signature for stale-preview invalidation."""
    payload = {
        "config_path": draft.config_path.strip(),
        "provider": draft.provider.strip(),
        "model": draft.model.strip(),
        "base_url": draft.base_url.strip(),
        "evaluation_mode": draft.evaluation_mode.strip(),
        "repetitions": draft.repetitions.strip(),
        "task_limit": draft.task_limit.strip(),
        "max_executions": draft.max_executions.strip(),
        "selected_architectures": list(draft.selected_architectures),
        "selected_run_kinds": list(draft.selected_run_kinds),
        "selected_task_ids": list(draft.selected_task_ids),
        "task_selection_mode": draft.task_selection_mode,
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))


def workload_tier(preview: Mapping[str, Any] | None) -> dict[str, Any]:
    """Presentation-only confirmation tier based on existing preview counts.

    This is a UI safeguard. It does not change planning, validation or metrics.
    Policy (explicit):
    - Tier 1 / Normal: fewer than 100 executions AND fewer than 500 estimated API calls.
    - Tier 2 / Large: at least 100 executions OR at least 500 estimated API calls,
      unless Tier 3 applies.
    - Tier 3 / Very large: at least 1,000 executions OR at least 5,000 estimated API calls.
    - Unavailable estimates: explicit uncertainty warning and stronger confirmation;
      never silently default to Normal.
    """
    plan = preview.get("plan") if isinstance(preview, Mapping) else None
    pv = preview.get("preview") if isinstance(preview, Mapping) else None
    plan_map = plan if isinstance(plan, Mapping) else {}
    pv_map = pv if isinstance(pv, Mapping) else {}
    executions = plan_map.get("total_executions")
    calls = pv_map.get("estimated_model_api_calls_upper_bound")
    exec_available = isinstance(executions, int) and not isinstance(executions, bool)
    calls_available = isinstance(calls, int) and not isinstance(calls, bool)
    exec_n: int | None = executions if exec_available else None
    calls_n: int | None = calls if calls_available else None

    unavailable = exec_n is None or calls_n is None
    uncertainty_warning = None
    if unavailable:
        missing = []
        if exec_n is None:
            missing.append("planned executions")
        if calls_n is None:
            missing.append("estimated API calls upper bound")
        uncertainty_warning = (
            "Workload estimate unavailable (" + ", ".join(missing) + "). "
            "Treat as uncertain; stronger confirmation required."
        )
        tier = 3
        label = "Tier 3 - Very large / uncertain workload"
        confirmation = (
            "Estimate unavailable. Review carefully and type REVIEW LARGE PLAN to acknowledge uncertainty."
        )
        required_phrase = "REVIEW LARGE PLAN"
    else:
        assert exec_n is not None and calls_n is not None
        if exec_n >= 1000 or calls_n >= 5000:
            tier = 3
            label = "Tier 3 - Very large workload"
            confirmation = "Review carefully and type REVIEW LARGE PLAN to acknowledge."
            required_phrase = "REVIEW LARGE PLAN"
        elif exec_n >= 100 or calls_n >= 500:
            tier = 2
            label = "Tier 2 - Large workload"
            confirmation = "Review carefully and type REVIEW to acknowledge."
            required_phrase = "REVIEW"
        else:
            # Normal: fewer than 100 executions AND fewer than 500 estimated API calls.
            tier = 1
            label = "Tier 1 - Normal workload"
            confirmation = "Review the plan summary before continuing."
            required_phrase = None

    return {
        "tier": tier,
        "label": label,
        "confirmation": confirmation,
        "required_phrase": required_phrase,
        "planned_task_executions": exec_n,
        "estimated_model_api_calls_upper_bound": calls_n,
        "estimate_unavailable": unavailable,
        "uncertainty_warning": uncertainty_warning,
    }


def tier_ack_satisfied(tier: Mapping[str, Any], *, acknowledged: bool, typed: str) -> bool:
    phrase = tier.get("required_phrase")
    if not acknowledged:
        return False
    if phrase is None:
        return True
    return typed.strip() == str(phrase)
