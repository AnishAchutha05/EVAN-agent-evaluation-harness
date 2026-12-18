
"""Metric tier selection for EVAN."""

from aeh.metrics.registry import DEFAULT_REGISTRY, MetricRegistry

VALID_TIERS = {"primary", "security", "quality", "all"}


def get_metric_names(
    selection: str = "primary",
    registry: MetricRegistry = DEFAULT_REGISTRY,
) -> list[str]:
    """Resolve a metric selection into metric names.

    Supported selections:
        primary  -> five primary metrics
        security -> primary + eight security metrics
        quality  -> primary + Hallucination Rate
        all      -> all fourteen metrics
        custom   -> primary + explicitly requested metrics

    Custom selections accept comma-separated metric identifiers.
    """

    if not isinstance(selection, str) or not selection.strip():
        raise ValueError("Metric selection must be a non-empty string.")

    normalized = selection.strip().lower()

    primary = registry.get_by_tier("primary")
    security = registry.get_by_tier("security")
    quality = registry.get_by_tier("quality")

    if normalized == "primary":
        return primary

    if normalized == "security":
        return primary + security

    if normalized == "quality":
        return primary + quality

    if normalized == "all":
        return primary + security + quality

    requested = [
        item.strip().upper()
        for item in selection.split(",")
        if item.strip()
    ]

    if not requested:
        raise ValueError("No valid metric identifiers were provided.")

    available = {
        item["name"].upper()
        for item in registry.list_metrics()
    }

    unknown = sorted(set(requested) - available)

    if unknown:
        raise ValueError(
            f"Unknown metric selection: {', '.join(unknown)}"
        )

    # Primary metrics remain enabled even for custom selections.
    return list(dict.fromkeys(primary + requested))


def get_metrics(
    selection: str = "primary",
    registry: MetricRegistry = DEFAULT_REGISTRY,
):
    """Instantiate the metrics selected for an evaluation."""

    names = get_metric_names(selection, registry)
    return registry.create_metrics(names)
