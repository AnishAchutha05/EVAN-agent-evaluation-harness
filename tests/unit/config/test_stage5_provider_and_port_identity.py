from __future__ import annotations

import json
from pathlib import Path

import pytest

from aeh.config.identity import build_execution_identity
from aeh.config.local_port import (
    normalize_local_port_identity,
    resolve_local_port_identity,
    verify_local_port_identity,
)
from aeh.config.metadata import (
    build_experiment_metadata,
    compare_experiment_metadata,
    experiment_fingerprint,
    experiment_fingerprint_v1,
)
from aeh.config.modes import ValueSource
from aeh.config.selection import resolve_experiment_selection
from aeh.core.errors import ConfigError
from aeh.providers import (
    AnthropicProvider,
    GeminiProvider,
    OpenAIProvider,
    build_provider,
)
from aeh.providers.base import Completion
from aeh.providers.local.lumina_edge import LuminaEdgeProvider
from aeh.providers.settings import (
    DEFAULT_PROVIDER_RETRIES,
    DEFAULT_PROVIDER_RETRY_BACKOFF_S,
    DEFAULT_PROVIDER_TIMEOUT_S,
    ProviderSettings,
    resolve_provider_settings,
)
from aeh.tasks.loader import load_tasks

TASK_FIXTURE = Path(__file__).parents[2] / "fixtures" / "tasks.json"


def test_provider_settings_defaults_overrides_and_validation() -> None:
    defaults = resolve_provider_settings({})
    assert isinstance(defaults, ProviderSettings)
    assert defaults.timeout_s == DEFAULT_PROVIDER_TIMEOUT_S == 60.0
    assert defaults.retries == DEFAULT_PROVIDER_RETRIES == 2
    assert defaults.retry_backoff_s == DEFAULT_PROVIDER_RETRY_BACKOFF_S == 2.0
    assert defaults.metadata_sources() == {
        "timeout_s": ValueSource.LEGACY_DEFAULT.value,
        "retries": ValueSource.LEGACY_DEFAULT.value,
        "retry_backoff_s": ValueSource.LEGACY_DEFAULT.value,
    }

    yaml_settings = resolve_provider_settings(
        {"timeout_s": 12.5, "retries": 4, "retry_backoff_s": 0.25}
    )
    assert yaml_settings.values() == {
        "timeout_s": 12.5,
        "retries": 4,
        "retry_backoff_s": 0.25,
    }
    assert yaml_settings.metadata_sources() == {
        "timeout_s": ValueSource.YAML.value,
        "retries": ValueSource.YAML.value,
        "retry_backoff_s": ValueSource.YAML.value,
    }

    # Alias keys are accepted and CLI overrides win over YAML.
    aliased = resolve_provider_settings(
        {"timeout": 9, "retries": 3, "retry_backoff": 0.5},
        cli_timeout=3.5,
        cli_retries=0,
        cli_retry_backoff=0.0,
    )
    assert aliased.values() == {
        "timeout_s": 3.5,
        "retries": 0,
        "retry_backoff_s": 0.0,
    }
    assert aliased.source_for("timeout_s") is ValueSource.CLI
    assert aliased.source_for("retries") is ValueSource.CLI
    assert aliased.source_for("retry_backoff_s") is ValueSource.CLI

    for bad in (
        {"timeout_s": 0},
        {"timeout_s": -1},
        {"retries": -1},
        {"retry_backoff_s": -0.1},
    ):
        with pytest.raises(ConfigError):
            resolve_provider_settings(bad)


def test_all_provider_implementations_receive_resolved_settings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    kwargs = {"timeout_s": 7.5, "retries": 1, "retry_backoff_s": 0.25}
    cases = [
        ("openai", OpenAIProvider),
        ("anthropic", AnthropicProvider),
        ("gemini", GeminiProvider),
        ("lumina_edge", LuminaEdgeProvider),
        ("llama_cpp", LuminaEdgeProvider),
        ("fake", object),
    ]
    for provider_name, expected_type in cases:
        call_kwargs = dict(kwargs)
        if provider_name != "fake":
            call_kwargs["api_key"] = "provider-settings-test-key"
        instance = build_provider(provider_name, "test-model", **call_kwargs)
        if expected_type is not object:
            assert isinstance(instance, expected_type)
        assert instance.timeout_s == 7.5
        assert instance.retries == 1
        assert instance.retry_backoff_s == 0.25

    # The configured backoff base is actually passed into retry execution.
    captured: dict[str, object] = {}

    def fake_execute(*_args: object, **execute_kwargs: object) -> Completion:
        captured.update(execute_kwargs)
        return Completion(
            text="ok",
            latency_s=0.0,
            total_latency_s=0.0,
            prompt_tokens=1,
            completion_tokens=1,
            attempts=1,
            model="test-model",
            finish_reason="stop",
        )

    import aeh.providers.normalize as normalize_module

    monkeypatch.setattr(normalize_module, "execute_with_retry", fake_execute)
    provider = OpenAIProvider(
        model="test-model",
        api_key="provider-settings-test-key",
        timeout_s=3.0,
        retries=0,
        retry_backoff_s=0.75,
    )
    completion = provider.complete([{"role": "user", "content": "hello"}])
    assert completion.ok
    assert captured["retries"] == 0
    assert captured["backoff_base_s"] == 0.75


def _metadata(provider_settings: object | None = None) -> dict[str, object]:
    tasks, task_hash = load_tasks(TASK_FIXTURE)
    selection = resolve_experiment_selection(
        {"architectures": ["stateful"]}, tasks
    )
    return build_experiment_metadata(
        selection,
        seed=7,
        task_file_sha256=task_hash,
        execution_settings={
            "max_tokens": 32,
            "temperature": 0.0,
            "provider": "openai",
            "model": "m",
            "base_url": None,
        },
        provider_settings=provider_settings,
    )


def test_metadata_records_provider_settings_and_fingerprint_v2_changes() -> None:
    default_metadata = _metadata()
    assert default_metadata["provider_settings"] == {
        "timeout_s": 60.0,
        "retries": 2,
        "retry_backoff_s": 2.0,
    }
    assert default_metadata["provider_settings_sources"] == {
        "timeout_s": ValueSource.LEGACY_DEFAULT.value,
        "retries": ValueSource.LEGACY_DEFAULT.value,
        "retry_backoff_s": ValueSource.LEGACY_DEFAULT.value,
    }
    assert default_metadata["execution_settings"]["timeout_s"] == 60.0
    assert default_metadata["timeout_s_source"] == ValueSource.LEGACY_DEFAULT.value
    assert default_metadata["retries_source"] == ValueSource.LEGACY_DEFAULT.value
    assert default_metadata["retry_backoff_s_source"] == ValueSource.LEGACY_DEFAULT.value

    overridden = _metadata(
        resolve_provider_settings(
            {"timeout_s": 5.0, "retries": 0, "retry_backoff_s": 0.5}
        )
    )
    assert overridden["provider_settings"] == {
        "timeout_s": 5.0,
        "retries": 0,
        "retry_backoff_s": 0.5,
    }
    assert overridden["provider_settings_sources"] == {
        "timeout_s": ValueSource.YAML.value,
        "retries": ValueSource.YAML.value,
        "retry_backoff_s": ValueSource.YAML.value,
    }

    base_fp = experiment_fingerprint(default_metadata)
    assert experiment_fingerprint(overridden) != base_fp
    # Fingerprint v1 compatibility payload is unchanged by provider settings.
    assert experiment_fingerprint_v1(default_metadata) == experiment_fingerprint_v1(
        overridden
    )
    for changed in (
        {"timeout_s": 5.0},
        {"retries": 0},
        {"retry_backoff_s": 0.5},
    ):
        metadata = _metadata(resolve_provider_settings(changed))
        assert experiment_fingerprint(metadata) != base_fp, changed

    manifest = {
        "experiment_metadata": default_metadata,
        "experiment_identity": build_execution_identity(["stateful"]),
        "experiment_fingerprint": base_fp,
    }
    differences = "\n".join(
        compare_experiment_metadata(manifest, overridden)
    )
    assert "provider_settings.timeout_s" in differences
    assert "provider_settings.retries" in differences
    assert "provider_settings.retry_backoff_s" in differences


def _write_local_port(
    root: Path,
    *,
    source: str | None = None,
    helper: str = "HELPER = 'v1'\n",
    package: bool = False,
) -> tuple[Path, Path]:
    root.mkdir(parents=True, exist_ok=True)
    if package:
        (root / "__init__.py").write_text("", encoding="utf-8")
    target = root / "port.py"
    target.write_text(
        source
        or (
            "import helper\n"
            "from pathlib import Path\n"
            "from dataclasses import dataclass\n"
            "\n"
            "class Port:\n"
            "    pass\n"
        ),
        encoding="utf-8",
    )
    helper_path = root / "helper.py"
    helper_path.write_text(helper, encoding="utf-8")
    return target, helper_path


def test_local_port_identity_hashes_target_and_dependencies_without_import(
    tmp_path: Path,
) -> None:
    root = tmp_path / "script_port"
    target, helper = _write_local_port(
        root,
        source=(
            "raise RuntimeError('must not be imported during identity resolution')\n"
            "import helper\n"
            "class Port:\n"
            "    pass\n"
        ),
    )
    first = resolve_local_port_identity(f"{target}:Port", cwd=tmp_path)
    second = resolve_local_port_identity(f"{target}:Port", cwd=tmp_path)
    assert first.identity == second.identity
    assert first.digest == second.digest
    assert len(first.digest) == 64
    int(first.digest, 16)
    assert first.target_kind == "file"
    assert first.canonical_target == "port.py:Port"
    assert set(first.source_files) == {"port.py", "helper.py"}
    assert first.identity["implementation_digest"] == first.digest
    assert str(tmp_path) not in json.dumps(first.identity, sort_keys=True)

    # Unrelated files do not affect identity.
    (root / "unrelated.py").write_text("UNRELATED = 1\n", encoding="utf-8")
    unrelated = resolve_local_port_identity(f"{target}:Port", cwd=tmp_path)
    assert unrelated.identity == first.identity

    # Changing a statically imported local dependency changes identity.
    helper.write_text("HELPER = 'v2'\n", encoding="utf-8")
    changed_helper = resolve_local_port_identity(f"{target}:Port", cwd=tmp_path)
    assert changed_helper.digest != first.digest
    assert changed_helper.identity != first.identity

    # Changing the target source itself changes identity.
    target.write_text(
        "import helper\nclass Port:\n    VALUE = 2\n", encoding="utf-8"
    )
    changed_target = resolve_local_port_identity(f"{target}:Port", cwd=tmp_path)
    assert changed_target.digest != changed_helper.digest

    # Relocated identical implementation keeps identity while paths stay
    # provenance-only.
    relocated_root = tmp_path / "elsewhere" / "script_port"
    relocated_target, _ = _write_local_port(
        relocated_root,
        source="import helper\nclass Port:\n    VALUE = 2\n",
        helper="HELPER = 'v2'\n",
    )
    relocated = resolve_local_port_identity(f"{relocated_target}:Port", cwd=tmp_path)
    assert relocated.identity == changed_target.identity
    assert relocated.provenance["source_path"] != changed_target.provenance["source_path"]


def test_local_port_package_module_and_relative_dependency_identity(
    tmp_path: Path,
) -> None:
    package_root = tmp_path / "pkg"
    target, helper = _write_local_port(
        package_root,
        source=(
            "from . import helper\n"
            "class Port:\n"
            "    pass\n"
        ),
        package=True,
    )
    resolved = resolve_local_port_identity(
        "pkg.port:Port", cwd=tmp_path, source_roots=[tmp_path]
    )
    assert resolved.target_kind == "module"
    assert resolved.canonical_target == "pkg.port:Port"
    assert "port.py" in resolved.source_files
    assert "helper.py" in resolved.source_files
    assert str(tmp_path) not in json.dumps(resolved.identity, sort_keys=True)

    # Package initializer files execute for module imports and are part of the
    # local dependency identity.
    init_path = package_root / "__init__.py"
    init_path.write_text("PACKAGE_INIT = 'v1'\n", encoding="utf-8")
    with_init = resolve_local_port_identity(
        "pkg.port:Port", cwd=tmp_path, source_roots=[tmp_path]
    )
    assert with_init.digest != resolved.digest
    assert set(with_init.source_files) == {
        "__init__.py",
        "port.py",
        "helper.py",
    }
    init_path.write_text("PACKAGE_INIT = 'v2'\n", encoding="utf-8")
    changed_init = resolve_local_port_identity(
        "pkg.port:Port", cwd=tmp_path, source_roots=[tmp_path]
    )
    assert changed_init.digest != with_init.digest

    helper.write_text("HELPER = 'changed'\n", encoding="utf-8")
    changed = resolve_local_port_identity(
        "pkg.port:Port", cwd=tmp_path, source_roots=[tmp_path]
    )
    assert changed.digest != changed_init.digest

    # Re-verification fails closed on source changes.
    with pytest.raises(ConfigError) as exc_info:
        verify_local_port_identity(
            "pkg.port:Port",
            with_init.identity,
            cwd=tmp_path,
            source_roots=[tmp_path],
        )
    assert "local port identity changed" in str(exc_info.value)
    assert target.exists()


def test_local_port_identity_fails_closed_when_unreliable(tmp_path: Path) -> None:
    with pytest.raises(ConfigError) as missing:
        resolve_local_port_identity(
            f"{tmp_path / 'missing.py'}:Port", cwd=tmp_path
        )
    assert "missing or unreadable" in str(missing.value)

    syntax_root = tmp_path / "syntax"
    syntax_root.mkdir()
    syntax_target = syntax_root / "port.py"
    syntax_target.write_text("class Port(:\n", encoding="utf-8")
    with pytest.raises(ConfigError) as syntax:
        resolve_local_port_identity(f"{syntax_target}:Port", cwd=tmp_path)
    assert "could not be parsed" in str(syntax.value)

    dynamic_root = tmp_path / "dynamic"
    dynamic_root.mkdir()
    dynamic_target = dynamic_root / "port.py"
    dynamic_target.write_text(
        "import importlib\n"
        "name = 'helper'\n"
        "mod = importlib.import_module(name)\n"
        "class Port:\n"
        "    pass\n",
        encoding="utf-8",
    )
    with pytest.raises(ConfigError) as dynamic:
        resolve_local_port_identity(f"{dynamic_target}:Port", cwd=tmp_path)
    assert "dynamic import" in str(dynamic.value)

    # ``from importlib import import_module`` with a dynamic argument is also
    # rejected, not just the attribute form.
    named_import_root = tmp_path / "named_import"
    named_import_root.mkdir()
    named_import_target = named_import_root / "port.py"
    named_import_target.write_text(
        "from importlib import import_module\n"
        "name = 'helper'\n"
        "mod = import_module(name)\n"
        "class Port:\n"
        "    pass\n",
        encoding="utf-8",
    )
    with pytest.raises(ConfigError) as named_dynamic:
        resolve_local_port_identity(
            f"{named_import_target}:Port", cwd=tmp_path
        )
    assert "dynamic import" in str(named_dynamic.value)

    # A missing relative import cannot be treated as an external dependency.
    missing_relative_root = tmp_path / "missing_relative" / "pkg"
    missing_relative_root.mkdir(parents=True)
    (missing_relative_root / "__init__.py").write_text("", encoding="utf-8")
    missing_relative_target = missing_relative_root / "port.py"
    missing_relative_target.write_text(
        "from . import missing\nclass Port:\n    pass\n",
        encoding="utf-8",
    )
    with pytest.raises(ConfigError) as missing_relative:
        resolve_local_port_identity(
            "pkg.port:Port",
            cwd=tmp_path / "missing_relative",
            source_roots=[tmp_path / "missing_relative"],
        )
    assert "relative import dependency" in str(missing_relative.value)

    # Malformed stored port identity is also rejected.
    with pytest.raises(ConfigError):
        normalize_local_port_identity(
            {
                "port_identity_schema_version": 1,
                "target_kind": "module",
                "target": "x:Y",
                "class_name": "Y",
                "implementation_digest": "abc",
                "absolute_path": "/tmp/leak",
            }
        )
    with pytest.raises(ConfigError):
        normalize_local_port_identity(
            {
                "port_identity_schema_version": True,
                "target_kind": "module",
                "target": "x:Y",
                "class_name": "Y",
                "implementation_digest": "a" * 64,
            }
        )
    with pytest.raises(ConfigError):
        normalize_local_port_identity(
            {
                "port_identity_schema_version": 1,
                "target_kind": "module",
                "target": "x:Y",
                "class_name": "Y",
                "implementation_digest": "not-a-digest",
            }
        )
