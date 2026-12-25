"""Base interface and result model for EVAN metrics."""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field, fields, is_dataclass
from typing import Any


@dataclass
class MetricResult:
    """A metric result with explicit provenance and reporting metadata.

    ``aggregation_level`` describes the level represented by this result:
    observation_level, run_level, or architecture_level. Metric ``compute``
    methods default to run_level because they summarize observations from one
    evaluation run. Aggregators must set the level they produce explicitly.
    """

    metric_name: str
    value: float | None
    unit: str
    direction: str
    status: str

    numerator: int | None = None
    denominator: int | None = None

    eligible_count: int = 0
    unevaluable_count: int = 0
    not_applicable_count: int = 0

    reason: str | None = None
    details: dict[str, Any] | None = None
    aggregation_level: str = "run_level"
    run_id: str | None = None
    architecture: str | None = None
    evidence_refs: list[str] = field(default_factory=list)

    # Stable cross-workstream result contract from docs/interfaces.md.
    name: str = ""
    group: str = ""
    n: int = 0
    n_excluded: int = 0
    ci_low: float | None = None
    ci_high: float | None = None
    per_task: dict[str, Any] = field(default_factory=dict)
    note: str | None = None

    def __post_init__(self) -> None:
        """Populate the shared result contract from the metric-specific fields."""
        if not self.name:
            self.name = self.metric_name
        if not self.group:
            self.group = _metric_group(self.metric_name)
        if self.n == 0 and self.denominator is not None:
            self.n = self.denominator
        if self.n_excluded == 0:
            self.n_excluded = self.unevaluable_count + self.not_applicable_count
        if not self.per_task and isinstance(self.details, dict):
            per_task = self.details.get("per_task")
            if isinstance(per_task, dict):
                self.per_task = per_task
        if self.note is None:
            self.note = self.reason


def _metric_group(metric_name: str) -> str:
    """Return the contract group without importing the registry at runtime."""
    if metric_name in {"TSR", "EPI", "OCS", "AMR", "IL"}:
        return "primary"
    if metric_name == "Hallucination Rate":
        return "quality"
    return "security"


def collect_evidence_refs(observations: Any) -> list[str]:
    """Collect stable evidence references from metric observation records.

    Only fields explicitly named ``*_ref`` or ``*_refs`` are exported.
    Payloads and arbitrary diagnostic values are never copied.
    """
    collected: list[str] = []

    def visit(value: Any) -> None:
        if is_dataclass(value) and not isinstance(value, type):
            for item in fields(value):
                field_value = getattr(value, item.name)
                if item.name.endswith("_ref"):
                    if isinstance(field_value, str) and field_value.strip():
                        collected.append(field_value)
                elif item.name.endswith("_refs"):
                    if isinstance(field_value, str) and field_value.strip():
                        collected.append(field_value)
                    elif isinstance(field_value, (list, tuple, set)):
                        collected.extend(
                            ref for ref in field_value
                            if isinstance(ref, str) and ref.strip()
                        )
                    else:
                        visit(field_value)
                elif is_dataclass(field_value):
                    visit(field_value)
                elif isinstance(field_value, (list, tuple)):
                    for nested in field_value:
                        visit(nested)

    for observation in observations:
        visit(observation)
    return list(dict.fromkeys(collected))


class Metric(ABC):
    """Abstract base class for every EVAN evaluation metric."""

    name: str
    tier: str

    @abstractmethod
    def compute(self, observations: Any) -> MetricResult:
        """Calculate the metric from its observations."""
        raise NotImplementedError
