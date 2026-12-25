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


def test_load_config_provider_fields(tmp_path: Path) -> None:
    p = tmp_path / "c.yaml"
    p.write_text(
        "tasks: tests/fixtures/tasks.json\n"
        "provider: lumina_edge\n"
        "model: local-model\n"
        "base_url: http://127.0.0.1:8080/v1\n",
        encoding="utf-8",
    )
    cfg = load_config(p)
    assert cfg["provider"] == "lumina_edge"
    assert cfg["model"] == "local-model"
    assert cfg["base_url"] == "http://127.0.0.1:8080/v1"


@pytest.mark.parametrize("key", ["provider", "model", "base_url"])
def test_load_config_rejects_empty_provider_fields(tmp_path: Path, key: str) -> None:
    p = tmp_path / "c.yaml"
    p.write_text(f"tasks: tests/fixtures/tasks.json\n{key}: '   '\n", encoding="utf-8")
    with pytest.raises(ConfigError) as exc:
        load_config(p)
    assert key in str(exc.value)
