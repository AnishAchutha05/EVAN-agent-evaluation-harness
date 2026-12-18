from pathlib import Path

import pytest

from aeh.config.loader import load_config
from aeh.core.errors import ConfigError


def test_load_config_ok(tmp_path: Path) -> None:
    p = tmp_path / "c.yaml"
    p.write_text("seed: 0\nruns: 1\ntasks: tests/fixtures/tasks.json\n", encoding="utf-8")
    cfg = load_config(p)
    assert cfg["seed"] == 0
    assert cfg["tasks"] == "tests/fixtures/tasks.json"


def test_load_config_unknown_key_names_key(tmp_path: Path) -> None:
    p = tmp_path / "c.yaml"
    p.write_text("seed: 0\nruns: 1\ntasks: x.json\nbogus: true\n", encoding="utf-8")
    with pytest.raises(ConfigError) as exc:
        load_config(p)
    assert "bogus" in str(exc.value)
    assert "unknown config key" in str(exc.value)


def test_load_config_missing_required_key_names_key(tmp_path: Path) -> None:
    p = tmp_path / "c.yaml"
    p.write_text("seed: 0\nruns: 1\n", encoding="utf-8")
    with pytest.raises(ConfigError) as exc:
        load_config(p)
    assert "tasks" in str(exc.value)
    assert "missing required config key" in str(exc.value)
