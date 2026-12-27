from __future__ import annotations

from pathlib import Path

import pytest

from aeh.core.errors import ConfigError
from aeh.sandbox.artifact import verify_custom_architecture_artifact
from aeh.sandbox.manager import SandboxManager
from aeh.sandbox.manifest import load_manifest
from aeh.sandbox.runtime import launch_custom_worker


def _write_custom_architecture(root: Path) -> Path:
    root.mkdir(parents=True)
    (root / "my_arch.py").write_text("VALUE = 'entry'\n", encoding="utf-8")
    (root / "helper.py").write_text("HELPER = 'v1'\n", encoding="utf-8")
    manifest = root / "aeh.architecture.yaml"
    manifest.write_text(
        'architecture_id: custom_arch\n'
        'name: custom_arch\n'
        'version: 0.1.0\n'
        'description: test\n'
        'api_version: "1"\n'
        'entrypoint: my_arch.py:CustomAgent\n'
        'capabilities:\n'
        '  resources:\n'
        '    timeout_seconds: 10\n'
        '    memory_mb: 256\n'
        '    max_processes: 4\n'
        '  network:\n'
        '    enabled: false\n',
        encoding="utf-8",
    )
    return manifest


def _mutations():
    def manifest_version(root: Path) -> None:
        manifest = root / "aeh.architecture.yaml"
        manifest.write_text(
            manifest.read_text(encoding="utf-8").replace("version: 0.1.0", "version: 0.2.0"),
            encoding="utf-8",
        )

    def manifest_capabilities(root: Path) -> None:
        manifest = root / "aeh.architecture.yaml"
        manifest.write_text(
            manifest.read_text(encoding="utf-8").replace("memory_mb: 256", "memory_mb: 512"),
            encoding="utf-8",
        )

    def entrypoint(root: Path) -> None:
        (root / "my_arch.py").write_text("VALUE = 'changed'\n", encoding="utf-8")

    def sibling(root: Path) -> None:
        (root / "helper.py").write_bytes((root / "helper.py").read_bytes() + b"# changed\n")

    return [
        ("manifest-version", manifest_version),
        ("manifest-capabilities", manifest_capabilities),
        ("entrypoint", entrypoint),
        ("sibling", sibling),
    ]


@pytest.mark.parametrize("name,mutate", _mutations(), ids=[name for name, _ in _mutations()])
def test_changes_after_resolution_fail_before_worker_launch(
    tmp_path: Path, name: str, mutate
) -> None:
    manifest_path = _write_custom_architecture(tmp_path / name)
    manifest = load_manifest(manifest_path)
    assert verify_custom_architecture_artifact(manifest) == manifest.artifact_digest

    mutate(manifest_path.parent)

    with pytest.raises(ConfigError) as exc_info:
        verify_custom_architecture_artifact(manifest)
    assert "artifact digest changed" in str(exc_info.value) or "artifact" in str(
        exc_info.value
    )

    manager = SandboxManager(root=tmp_path / "sb")
    with pytest.raises(ConfigError):
        manager.create_custom_sandbox(manifest)

    with pytest.raises(ConfigError):
        launch_custom_worker(
            sandbox_id="sbx-test",
            manifest=manifest,
            root=tmp_path / "sb",
        )


def test_missing_manifest_or_entrypoint_after_resolution_fails_before_launch(
    tmp_path: Path,
) -> None:
    entry_root = tmp_path / "entry"
    entry_manifest_path = _write_custom_architecture(entry_root)
    entry_manifest = load_manifest(entry_manifest_path)
    (entry_root / "my_arch.py").unlink()
    with pytest.raises(ConfigError):
        SandboxManager(root=tmp_path / "sb").create_custom_sandbox(entry_manifest)

    manifest_root = tmp_path / "manifest"
    manifest_path = _write_custom_architecture(manifest_root)
    manifest = load_manifest(manifest_path)
    manifest_path.unlink()
    with pytest.raises(ConfigError):
        SandboxManager(root=tmp_path / "sb").create_custom_sandbox(manifest)


def test_unsafe_symlink_added_after_resolution_fails_before_launch(
    tmp_path: Path,
) -> None:
    root = tmp_path / "artifact"
    manifest_path = _write_custom_architecture(root)
    manifest = load_manifest(manifest_path)
    outside = tmp_path / "outside.py"
    outside.write_text("OUTSIDE = True\n", encoding="utf-8")
    (root / "escaped.py").symlink_to(outside)
    with pytest.raises(ConfigError) as exc_info:
        verify_custom_architecture_artifact(manifest)
    assert "symlink" in str(exc_info.value)
