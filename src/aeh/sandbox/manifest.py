from __future__ import annotations

import json
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import yaml

from aeh.core.errors import ConfigError
from aeh.sandbox.artifact import compute_custom_architecture_artifact_digest

MANIFEST_NAMES = ('aeh.architecture.yaml', 'aeh.architecture.yml', 'aeh.architecture.json')
REQUIRED_FIELDS = {'architecture_id', 'name', 'version', 'entrypoint', 'api_version'}
ALLOWED_FIELDS = REQUIRED_FIELDS | {'description', 'capabilities', 'python'}


@dataclass(frozen=True)
class ArchitectureManifest:
    architecture_id: str
    name: str
    version: str
    description: str
    entrypoint: str  # relative python file path + class, e.g. 'my_arch.py:MyCustomAgent'
    api_version: str
    capabilities: dict[str, Any] = field(default_factory=dict)
    python: dict[str, Any] = field(default_factory=dict)
    manifest_path: str = ''
    artifact_digest: str = ''

    def to_dict(self) -> dict[str, Any]:
        return {
            'architecture_id': self.architecture_id,
            'name': self.name,
            'version': self.version,
            'description': self.description,
            'entrypoint': self.entrypoint,
            'api_version': self.api_version,
            'capabilities': self.capabilities,
            'python': self.python,
            'manifest_path': self.manifest_path,
            'artifact_digest': self.artifact_digest,
        }


def _load_raw(path: Path) -> dict[str, Any]:
    try:
        text = path.read_text(encoding='utf-8')
    except OSError as exc:
        raise ConfigError(f'manifest could not be read: {exc}', path=str(path)) from exc
    try:
        if path.suffix.lower() == '.json':
            data = json.loads(text)
        else:
            data = yaml.safe_load(text) or {}
    except Exception as exc:
        raise ConfigError(f'manifest is not valid: {exc}', path=str(path)) from exc
    if not isinstance(data, dict):
        raise ConfigError('manifest root must be a mapping', path=str(path))
    return data


def load_manifest(path: str | Path) -> ArchitectureManifest:
    source = Path(path)
    if source.is_symlink():
        raise ConfigError(
            'unsafe symlink: architecture manifest must not be a symlink',
            path=str(source),
        )
    if source.is_dir():
        for name in MANIFEST_NAMES:
            candidate = source / name
            if candidate.is_symlink():
                raise ConfigError(
                    'unsafe symlink: architecture manifest must not be a symlink',
                    path=str(candidate),
                )
            if candidate.is_file():
                source = candidate
                break
        else:
            raise ConfigError(
                f'no architecture manifest found in directory (expected one of: {", ".join(MANIFEST_NAMES)})',
                path=str(path),
            )
    data = _load_raw(source)
    unknown = sorted(str(k) for k in data if str(k) not in ALLOWED_FIELDS)
    if unknown:
        raise ConfigError(f'unknown manifest field(s): {", ".join(unknown)}', path=str(source), keys=unknown)
    missing = sorted(k for k in REQUIRED_FIELDS if k not in data or not str(data[k]).strip())
    if missing:
        raise ConfigError(f'missing required manifest field(s): {", ".join(missing)}', path=str(source), keys=missing)
    for key in ('architecture_id', 'name', 'version', 'entrypoint', 'api_version'):
        if not isinstance(data.get(key), str) or not str(data.get(key)).strip():
            raise ConfigError(f"manifest field '{key}' must be a non-empty string", path=str(source), key=key)
    api_version = str(data['api_version']).strip()
    if api_version != '1':
        raise ConfigError(f"unsupported api_version {api_version!r} (supported: '1')", path=str(source), key='api_version')
    caps = data.get('capabilities', {}) or {}
    if not isinstance(caps, dict):
        raise ConfigError("manifest field 'capabilities' must be a mapping", path=str(source), key='capabilities')
    python = data.get('python', {}) or {}
    if not isinstance(python, dict):
        raise ConfigError("manifest field 'python' must be a mapping", path=str(source), key='python')
    entrypoint = str(data['entrypoint']).strip()
    if ':' not in entrypoint:
        raise ConfigError("manifest field 'entrypoint' must be 'relative_file.py:ClassName'", path=str(source), key='entrypoint')
    file_part, class_part = entrypoint.rsplit(':', 1)
    if not file_part.strip() or not class_part.strip():
        raise ConfigError("manifest field 'entrypoint' must be 'relative_file.py:ClassName'", path=str(source), key='entrypoint')
    if not file_part.endswith('.py'):
        raise ConfigError("manifest entrypoint file must be a .py file (relative to manifest)", path=str(source), key='entrypoint')
    # resolve entrypoint file existence statically (no import)
    ep_path = (source.parent / file_part).resolve()
    if not ep_path.is_file():
        raise ConfigError(f'entrypoint file not found: {ep_path}', path=str(source), key='entrypoint')
    # ensure entrypoint stays within manifest directory
    try:
        ep_path.relative_to(source.parent.resolve())
    except ValueError as exc:
        raise ConfigError('entrypoint file must be within the manifest directory', path=str(source), key='entrypoint') from exc
    manifest = ArchitectureManifest(
        architecture_id=str(data['architecture_id']).strip(),
        name=str(data['name']).strip(),
        version=str(data['version']).strip(),
        description=str(data.get('description', '') or '').strip(),
        entrypoint=entrypoint,
        api_version=api_version,
        capabilities=dict(caps),
        python=dict(python),
        manifest_path=str(source.resolve()),
    )
    digest = compute_custom_architecture_artifact_digest(manifest)
    return replace(manifest, artifact_digest=digest)


def discover_manifests(root: str | Path) -> list[ArchitectureManifest]:
    base = Path(root)
    if not base.exists():
        return []
    manifests: list[ArchitectureManifest] = []
    seen_ids: set[str] = set()
    for name in MANIFEST_NAMES:
        for path in sorted(base.rglob(name)):
            manifest = load_manifest(path)
            if manifest.architecture_id in seen_ids:
                raise ConfigError(
                    f'duplicate architecture_id {manifest.architecture_id!r}',
                    path=str(path),
                    key='architecture_id',
                )
            seen_ids.add(manifest.architecture_id)
            manifests.append(manifest)
    return manifests
