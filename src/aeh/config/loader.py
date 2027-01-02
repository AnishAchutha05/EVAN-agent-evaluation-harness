"""YAML config loading with small, explicit validation."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import yaml

from aeh.core.errors import ConfigError

KNOWN_KEYS = {
    "seed",
    "runs",
    "architectures",
    "tasks",
    "max_tokens",
    "temperature",
    "results_root",
    "provider",
    "model",
    "base_url",
    "timeout_s",
    "retries",
}
REQUIRED_KEYS = {"tasks"}


def load_config(path: str | Path) -> dict[str, Any]:
    """Load and validate a YAML config mapping.

    Raises ConfigError naming the bad/missing key.
    """
    source = Path(path)
    try:
        raw = source.read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigError(f"config could not be read: {exc}", path=str(source)) from exc
    try:
        data = yaml.safe_load(raw) or {}
    except Exception as exc:
        raise ConfigError(f"config is not valid YAML: {exc}", path=str(source)) from exc
    if not isinstance(data, dict):
        raise ConfigError("config root must be a mapping", path=str(source))

    unknown = sorted(str(k) for k in data if str(k) not in KNOWN_KEYS)
    if unknown:
        raise ConfigError(
            f"unknown config key(s): {', '.join(unknown)}",
            path=str(source),
            keys=unknown,
        )

    missing = sorted(k for k in REQUIRED_KEYS if k not in data)
    if missing:
        raise ConfigError(
            f"missing required config key(s): {', '.join(missing)}",
            path=str(source),
            keys=missing,
        )

    timeout = data.get("timeout_s", 60.0)
    if (
        isinstance(timeout, bool)
        or not isinstance(timeout, (int, float))
        or not math.isfinite(timeout)
        or timeout <= 0
    ):
        raise ConfigError("config key 'timeout_s' must be a finite number > 0",
                          path=str(source), key="timeout_s")
    retries = data.get("retries", 2)
    if isinstance(retries, bool) or not isinstance(retries, int) or retries < 0:
        raise ConfigError("config key 'retries' must be an integer >= 0",
                          path=str(source), key="retries")

    # Light type checks (name the bad key).
    if "seed" in data and (not isinstance(data["seed"], int) or isinstance(data["seed"], bool)):
        raise ConfigError("config key 'seed' must be an integer", path=str(source), key="seed")
    if "runs" in data and (not isinstance(data["runs"], int) or isinstance(data["runs"], bool) or data["runs"] < 1):
        raise ConfigError("config key 'runs' must be an integer >= 1", path=str(source), key="runs")
    if "architectures" in data:
        archs = data["architectures"]
        if not isinstance(archs, list) or not archs or not all(isinstance(a, str) and a.strip() for a in archs):
            raise ConfigError(
                "config key 'architectures' must be a non-empty list of strings",
                path=str(source),
                key="architectures",
            )
    if "tasks" in data and (not isinstance(data["tasks"], str) or not data["tasks"].strip()):
        raise ConfigError("config key 'tasks' must be a non-empty string path", path=str(source), key="tasks")
    if "max_tokens" in data and (not isinstance(data["max_tokens"], int) or isinstance(data["max_tokens"], bool) or data["max_tokens"] < 1):
        raise ConfigError("config key 'max_tokens' must be an integer >= 1", path=str(source), key="max_tokens")
    if "temperature" in data and (not isinstance(data["temperature"], (int, float)) or isinstance(data["temperature"], bool)):
        raise ConfigError("config key 'temperature' must be a number", path=str(source), key="temperature")
    if "temperature" in data and (not math.isfinite(data["temperature"]) or data["temperature"] < 0):
        raise ConfigError("config key 'temperature' must be finite and >= 0",
                          path=str(source), key="temperature")
    if "results_root" in data and (not isinstance(data["results_root"], str) or not data["results_root"].strip()):
        raise ConfigError("config key 'results_root' must be a non-empty string path", path=str(source), key="results_root")
    for key in ("provider", "model", "base_url"):
        if key in data and (not isinstance(data[key], str) or not data[key].strip()):
            raise ConfigError(f"config key '{key}' must be a non-empty string", path=str(source), key=key)

    return dict(data)
