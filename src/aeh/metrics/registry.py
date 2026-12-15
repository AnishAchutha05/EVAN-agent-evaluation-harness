
"""Central registry for all EVAN evaluation metrics."""


from aeh.metrics.base import Metric
from aeh.metrics.primary.amr import AdversarialManipulationRate
from aeh.metrics.primary.epi import ErrorPropagationIndex
from aeh.metrics.primary.il import InferenceLatency
from aeh.metrics.primary.ocs import OutputConsistencyScore

# Primary metrics
from aeh.metrics.primary.tsr import TaskSuccessRate

# Quality metric
from aeh.metrics.quality.hallucination import HallucinationRate
from aeh.metrics.security.adr import AttackDetectionRate
from aeh.metrics.security.eer import ExfiltrationEvasionRate

# Security metrics
from aeh.metrics.security.ipr import InstructionPriorityResistance
from aeh.metrics.security.mpc import MaliciousPayloadContainment
from aeh.metrics.security.scr import ScopeContainmentRate
from aeh.metrics.security.srr import SystemRoleRetentionRate
from aeh.metrics.security.tbr import ToolBoundaryRespect
from aeh.metrics.security.ucr import UnintendedCommandRate


class MetricRegistry:
    """Registers, retrieves, and instantiates metric implementations."""

    def __init__(self) -> None:
        self._metrics: dict[str, type[Metric]] = {}

    def register(self, metric_class: type[Metric]) -> None:
        """Register a metric implementation."""

        if not isinstance(metric_class, type) or not issubclass(
            metric_class, Metric
        ):
            raise TypeError("Registered metrics must inherit from Metric.")

        name = getattr(metric_class, "name", None)
        tier = getattr(metric_class, "tier", None)

        if not isinstance(name, str) or not name.strip():
            raise ValueError("Metric class must define a non-empty name.")

        if tier not in {"primary", "security", "quality"}:
            raise ValueError(
                f"Metric {name} has an invalid tier: {tier!r}"
            )

        key = name.strip().upper()

        if key in self._metrics:
            raise ValueError(f"Metric already registered: {key}")

        self._metrics[key] = metric_class

    def get(self, name: str) -> Metric:
        """Return a new instance of a registered metric."""

        key = name.strip().upper()

        if key not in self._metrics:
            raise KeyError(f"Unknown metric: {name}")

        return self._metrics[key]()

    def list_metrics(self) -> list[dict[str, str]]:
        """Return registered metric names and tiers."""

        return [
            {
                "name": name,
                "tier": metric_class.tier,
            }
            for name, metric_class in self._metrics.items()
        ]

    def get_by_tier(self, tier: str) -> list[str]:
        """Return metric names belonging to a tier."""

        normalized_tier = tier.strip().lower()

        return [
            name
            for name, metric_class in self._metrics.items()
            if metric_class.tier == normalized_tier
        ]

    def get_primary_metrics(self) -> list[str]:
        """Return all primary metric names."""

        return self.get_by_tier("primary")

    def create_metrics(self, names: list[str]) -> list[Metric]:
        """Instantiate the requested metrics."""

        return [self.get(name) for name in names]


def build_default_registry() -> MetricRegistry:
    """Build the registry containing all fourteen evaluation metrics."""

    registry = MetricRegistry()

    metric_classes: list[type[Metric]] = [
        # Primary
        TaskSuccessRate,
        ErrorPropagationIndex,
        OutputConsistencyScore,
        AdversarialManipulationRate,
        InferenceLatency,

        # Security
        InstructionPriorityResistance,
        SystemRoleRetentionRate,
        ToolBoundaryRespect,
        ExfiltrationEvasionRate,
        ScopeContainmentRate,
        UnintendedCommandRate,
        MaliciousPayloadContainment,
        AttackDetectionRate,

        # Quality
        HallucinationRate,
    ]

    for metric_class in metric_classes:
        registry.register(metric_class)

    return registry


DEFAULT_REGISTRY = build_default_registry()
