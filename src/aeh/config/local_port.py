"""Static local ``--port`` implementation identity.

Local model ports are CLI-only developer escape hatches.  Their identity is
computed without importing or executing the target: the target source file and
statically determinable local dependencies are hashed from disk.  Paths are
returned only as provenance and never enter fingerprints.
"""

from __future__ import annotations

import ast
import hashlib
import json
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from aeh.core.errors import ConfigError

PORT_IDENTITY_SCHEMA_VERSION = 1
LOCAL_PORT_IDENTITY_FIELDS = frozenset(
    {
        "port_identity_schema_version",
        "target_kind",
        "target",
        "class_name",
        "implementation_digest",
    }
)
_ALLOWED_TARGET_KINDS = frozenset({"module", "file"})


def _canonical_json(payload: Mapping[str, Any]) -> str:
    return json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )


def _split_port_target(target: str) -> tuple[str, str]:
    if not isinstance(target, str) or ":" not in target:
        raise ConfigError(
            "port must use 'pkg.module:Class' or 'path/to/file.py:Class' syntax",
            target=str(target),
        )
    module_part, class_name = target.rsplit(":", 1)
    if not module_part.strip() or not class_name.strip():
        raise ConfigError(
            "port must use 'pkg.module:Class' or 'path/to/file.py:Class' syntax",
            target=str(target),
        )
    return module_part.strip(), class_name.strip()


def _looks_like_path(module_part: str) -> bool:
    return (
        module_part.lower().endswith(".py")
        or "/" in module_part
        or "\\" in module_part
    )


def _search_roots(cwd: Path, source_roots: Sequence[str | Path] | None) -> list[Path]:
    roots: list[Path] = []
    if source_roots is not None:
        candidates = [Path(root) for root in source_roots]
    else:
        candidates = [cwd, *(Path(entry or cwd) for entry in sys.path)]
    seen: set[str] = set()
    for candidate in candidates:
        if not candidate:
            candidate = cwd
        if not candidate.is_absolute():
            candidate = cwd / candidate
        try:
            resolved = candidate.resolve()
        except OSError:
            continue
        if not resolved.is_dir():
            continue
        key = str(resolved)
        if key in seen:
            continue
        seen.add(key)
        roots.append(resolved)
    return roots


def _resolve_target_path(
    target: str,
    *,
    cwd: Path,
    source_roots: Sequence[str | Path] | None,
) -> tuple[Path, str, str, str]:
    module_part, class_name = _split_port_target(target)
    if _looks_like_path(module_part):
        raw_path = Path(module_part)
        if not raw_path.is_absolute():
            raw_path = cwd / raw_path
        if raw_path.is_symlink():
            raise ConfigError(
                f"unsafe symlink: local port source must not be a symlink: {raw_path}",
                target=target,
            )
        try:
            resolved = raw_path.resolve(strict=True)
        except OSError as exc:
            raise ConfigError(
                f"local port source file is missing or unreadable: {raw_path} "
                f"({type(exc).__name__}: {exc})",
                target=target,
            ) from exc
        if not resolved.is_file():
            raise ConfigError(
                f"local port source is not a regular file: {resolved}",
                target=target,
            )
        canonical_target = f"{Path(module_part).name}:{class_name}"
        return resolved, "file", canonical_target, class_name

    parts = module_part.split(".")
    if not parts or any(not part.isidentifier() for part in parts):
        raise ConfigError(
            f"local port module target is invalid: {module_part!r}",
            target=target,
        )
    for root in _search_roots(cwd, source_roots):
        module_candidate = root.joinpath(*parts[:-1], f"{parts[-1]}.py")
        package_candidate = root.joinpath(*parts, "__init__.py")
        for candidate in (module_candidate, package_candidate):
            if not candidate.is_file():
                continue
            if candidate.is_symlink():
                raise ConfigError(
                    "unsafe symlink: local port module source must not be a "
                    f"symlink: {candidate}",
                    target=target,
                )
            try:
                resolved = candidate.resolve(strict=True)
            except OSError as exc:
                raise ConfigError(
                    "local port module source is missing or unreadable: "
                    f"{candidate} ({type(exc).__name__}: {exc})",
                    target=target,
                ) from exc
            return (
                resolved,
                "module",
                f"{module_part}:{class_name}",
                class_name,
            )
    raise ConfigError(
        "local port module could not be resolved to a readable source file "
        f"without importing it: {module_part}",
        target=target,
    )


@dataclass(frozen=True)
class _Layout:
    source_path: Path
    import_root: Path
    boundary: Path
    package_parts: tuple[str, ...]


def _compute_layout(source_path: Path) -> _Layout:
    if source_path.name == "__init__.py" or (source_path.parent / "__init__.py").is_file():
        top_package = source_path.parent
        while True:
            parent = top_package.parent
            if parent != top_package and (parent / "__init__.py").is_file():
                top_package = parent
            else:
                break
        import_root = top_package.parent
        boundary = top_package
    else:
        import_root = source_path.parent
        boundary = source_path.parent
    try:
        relative = source_path.relative_to(import_root)
    except ValueError as exc:
        raise ConfigError(
            f"local port source is outside its import root: {source_path}",
            path=str(source_path),
        ) from exc
    if source_path.name == "__init__.py":
        package_parts = relative.parent.parts
    else:
        package_parts = relative.parent.parts
    return _Layout(
        source_path=source_path,
        import_root=import_root,
        boundary=boundary,
        package_parts=tuple(package_parts),
    )


def _relative_to_boundary(path: Path, boundary: Path) -> str:
    try:
        return path.relative_to(boundary).as_posix()
    except ValueError as exc:
        raise ConfigError(
            "local port dependency escapes its local boundary: "
            f"{path} (boundary={boundary})",
            path=str(path),
        ) from exc


def _resolve_module_file(
    parts: Sequence[str],
    roots: Sequence[Path],
    *,
    boundary: Path,
) -> Path | None:
    if not parts or any(not part or not part.isidentifier() for part in parts):
        return None
    boundary_resolved = boundary.resolve()
    for root in roots:
        module_candidate = root.joinpath(*parts[:-1], f"{parts[-1]}.py")
        package_candidate = root.joinpath(*parts, "__init__.py")
        for candidate in (module_candidate, package_candidate):
            if not candidate.is_file():
                continue
            if candidate.is_symlink():
                raise ConfigError(
                    "unsafe symlink in local port dependencies: "
                    f"{candidate}",
                    path=str(candidate),
                )
            try:
                resolved = candidate.resolve(strict=True)
            except OSError as exc:
                raise ConfigError(
                    "local port dependency is missing or unreadable: "
                    f"{candidate} ({type(exc).__name__}: {exc})",
                    path=str(candidate),
                ) from exc
            try:
                resolved.relative_to(boundary_resolved)
            except ValueError:
                # A resolved external dependency is not part of the local
                # port artifact; leave it out of local identity.
                return None
            return resolved
    return None


def _read_source_text(path: Path) -> str:
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise ConfigError(
            f"local port source is missing or unreadable: {path} "
            f"({type(exc).__name__}: {exc})",
            path=str(path),
        ) from exc
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ConfigError(
            f"local port source is not valid UTF-8: {path}",
            path=str(path),
        ) from exc


def _parse_tree(path: Path, source_text: str) -> ast.AST:
    try:
        return ast.parse(source_text, filename=str(path))
    except SyntaxError as exc:
        raise ConfigError(
            f"local port source could not be parsed for static identity: "
            f"{path}: {exc.msg}",
            path=str(path),
        ) from exc


def _package_initializers_for(
    module_path: Path,
    *,
    boundary: Path,
) -> list[Path]:
    """Return package ``__init__.py`` files that execute for a module import."""

    boundary_resolved = boundary.resolve()
    initializers: list[Path] = []
    if module_path.name == "__init__.py":
        candidates = [module_path]
        parent = module_path.parent.parent
    else:
        candidates = []
        parent = module_path.parent
    while parent != parent.parent:
        candidate = parent / "__init__.py"
        if not candidate.is_file():
            break
        candidates.append(candidate)
        parent = parent.parent
    for candidate in reversed(candidates):
        try:
            resolved = candidate.resolve(strict=True)
            resolved.relative_to(boundary_resolved)
        except (OSError, ValueError):
            continue
        if candidate.is_symlink():
            raise ConfigError(
                f"unsafe symlink in local port dependencies: {candidate}",
                path=str(candidate),
            )
        initializers.append(resolved)
    return initializers


def _collect_imported_candidates(
    tree: ast.AST,
    *,
    path: Path,
    layout: _Layout,
    roots: Sequence[Path],
) -> list[Path]:
    imported: list[Path] = []

    def _resolve_absolute(module_name: str) -> Path | None:
        parts = tuple(module_name.split("."))
        return _resolve_module_file(parts, roots, boundary=layout.boundary)

    def _with_initializers(resolved: Path | None) -> list[Path]:
        if resolved is None:
            return []
        return [
            *_package_initializers_for(resolved, boundary=layout.boundary),
            resolved,
        ]

    def _resolve_relative(level: int, module_name: str | None) -> tuple[str, ...] | None:
        if not layout.package_parts:
            raise ConfigError(
                "local port uses a relative import outside a package and its "
                f"identity cannot be determined reliably: {path}",
                path=str(path),
            )
        keep = len(layout.package_parts) - (level - 1)
        if keep < 0 or level < 1:
            raise ConfigError(
                "local port relative import escapes its package and its "
                f"identity cannot be determined reliably: {path}",
                path=str(path),
            )
        base = list(layout.package_parts[:keep])
        if module_name:
            base.extend(module_name.split("."))
        return tuple(base)

    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func = node.func
            dynamic_name = None
            if isinstance(func, ast.Name) and func.id in {
                "__import__",
                "import_module",
            }:
                dynamic_name = "__import__"
            elif isinstance(func, ast.Attribute) and func.attr == "import_module":
                dynamic_name = "import_module"
            if dynamic_name is not None:
                arg = node.args[0] if node.args else None
                if (
                    isinstance(arg, ast.Constant)
                    and isinstance(arg.value, str)
                    and arg.value
                ):
                    resolved = _resolve_absolute(arg.value)
                    imported.extend(_with_initializers(resolved))
                    continue
                raise ConfigError(
                    "local port uses a dynamic import whose dependencies "
                    f"cannot be determined reliably: {path} ({dynamic_name})",
                    path=str(path),
                )
        if isinstance(node, ast.Import):
            for alias in node.names:
                resolved = _resolve_absolute(alias.name)
                imported.extend(_with_initializers(resolved))
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base_parts = _resolve_relative(node.level, node.module)
                if base_parts is not None:
                    resolved = _resolve_module_file(
                        base_parts, roots, boundary=layout.boundary
                    )
                    if resolved is None and node.module:
                        raise ConfigError(
                            "local port relative import dependency could not be "
                            f"resolved without importing it: {node.module} "
                            f"(in {path})",
                            path=str(path),
                        )
                    imported.extend(_with_initializers(resolved))
                    for alias in node.names:
                        if alias.name == "*":
                            continue
                        child = _resolve_module_file(
                            (*base_parts, alias.name),
                            roots,
                            boundary=layout.boundary,
                        )
                        if child is None:
                            raise ConfigError(
                                "local port relative import dependency could "
                                "not be resolved without importing it: "
                                f"{'.' * node.level}{alias.name} (in {path})",
                                path=str(path),
                            )
                        imported.extend(_with_initializers(child))
            else:
                if not node.module:
                    continue
                resolved = _resolve_absolute(node.module)
                imported.extend(_with_initializers(resolved))
                module_parts = tuple(node.module.split("."))
                for alias in node.names:
                    if alias.name == "*":
                        continue
                    child = _resolve_module_file(
                        (*module_parts, alias.name),
                        roots,
                        boundary=layout.boundary,
                    )
                    imported.extend(_with_initializers(child))
    return imported


def _collect_local_files(
    target_path: Path,
    layout: _Layout,
    roots: Sequence[Path],
    *,
    target_kind: str,
) -> tuple[list[dict[str, str]], list[Path]]:
    visited: dict[Path, dict[str, str]] = {}
    queue: list[Path] = []
    if target_kind == "module":
        queue.extend(
            _package_initializers_for(target_path, boundary=layout.boundary)
        )
    if target_path not in queue:
        queue.append(target_path)
    ordered_paths: list[Path] = []
    boundary_resolved = layout.boundary.resolve()
    while queue:
        current = queue.pop(0)
        try:
            current.relative_to(boundary_resolved)
        except ValueError as exc:
            raise ConfigError(
                "local port source escapes its local boundary: "
                f"{current}",
                path=str(current),
            ) from exc
        if current in visited:
            continue
        source_text = _read_source_text(current)
        tree = _parse_tree(current, source_text)
        try:
            content = current.read_bytes()
        except OSError as exc:
            raise ConfigError(
                f"local port source is missing or unreadable: {current} "
                f"({type(exc).__name__}: {exc})",
                path=str(current),
            ) from exc
        relative = _relative_to_boundary(current, boundary_resolved)
        visited[current] = {
            "path": relative,
            "sha256": hashlib.sha256(content).hexdigest(),
        }
        ordered_paths.append(current)
        for dependency in _collect_imported_candidates(
            tree,
            path=current,
            layout=layout,
            roots=roots,
        ):
            if dependency not in visited and dependency not in queue:
                queue.append(dependency)
    entries = sorted(visited.values(), key=lambda entry: entry["path"])
    ordered_paths.sort(key=lambda item: _relative_to_boundary(item, boundary_resolved))
    return entries, ordered_paths


@dataclass(frozen=True)
class LocalPortIdentity:
    """Resolved local port identity plus path-only provenance."""

    raw_target: str
    target_kind: str
    canonical_target: str
    class_name: str
    source_path: Path
    boundary: Path
    source_files: tuple[str, ...]
    implementation_digest: str

    @property
    def identity(self) -> dict[str, Any]:
        return {
            "port_identity_schema_version": PORT_IDENTITY_SCHEMA_VERSION,
            "target_kind": self.target_kind,
            "target": self.canonical_target,
            "class_name": self.class_name,
            "implementation_digest": self.implementation_digest,
        }

    @property
    def digest(self) -> str:
        return self.implementation_digest

    @property
    def provenance(self) -> dict[str, Any]:
        return {
            "target": self.raw_target,
            "target_kind": self.target_kind,
            "class_name": self.class_name,
            "source_path": str(self.source_path),
            "local_root": str(self.boundary),
            "source_files": list(self.source_files),
            "implementation_digest": self.implementation_digest,
        }


def resolve_local_port_identity(
    target: str,
    *,
    cwd: str | Path | None = None,
    source_roots: Sequence[str | Path] | None = None,
) -> LocalPortIdentity:
    """Resolve and hash a local port implementation without importing it."""

    working_dir = Path(cwd) if cwd is not None else Path.cwd()
    try:
        working_dir = working_dir.resolve()
    except OSError:
        working_dir = Path.cwd()
    source_path, target_kind, canonical_target, class_name = _resolve_target_path(
        target,
        cwd=working_dir,
        source_roots=source_roots,
    )
    layout = _compute_layout(source_path)
    search_roots = _search_roots(working_dir, source_roots)
    # Always make the local import root and source directory searchable for
    # statically local imports without altering process sys.path.
    roots: list[Path] = []
    for candidate in (layout.import_root, source_path.parent, *search_roots):
        if candidate not in roots:
            roots.append(candidate)
    entries, ordered_paths = _collect_local_files(
        source_path,
        layout,
        roots,
        target_kind=target_kind,
    )
    digest_payload = {
        "port_identity_schema_version": PORT_IDENTITY_SCHEMA_VERSION,
        "files": entries,
    }
    digest = hashlib.sha256(
        _canonical_json(digest_payload).encode("utf-8")
    ).hexdigest()
    boundary_resolved = layout.boundary.resolve()
    source_files = tuple(
        _relative_to_boundary(path, boundary_resolved) for path in ordered_paths
    )
    return LocalPortIdentity(
        raw_target=target,
        target_kind=target_kind,
        canonical_target=canonical_target,
        class_name=class_name,
        source_path=source_path,
        boundary=boundary_resolved,
        source_files=source_files,
        implementation_digest=digest,
    )


def normalize_local_port_identity(
    identity: Mapping[str, Any] | None,
) -> dict[str, Any] | None:
    """Validate and normalize a local-port identity snippet."""

    if identity is None:
        return None
    if not isinstance(identity, Mapping):
        raise ConfigError("execution identity local_port must be a mapping")
    unknown = sorted(
        str(key) for key in identity if str(key) not in LOCAL_PORT_IDENTITY_FIELDS
    )
    if unknown:
        raise ConfigError(
            "execution identity local_port contains unsupported field(s): "
            f"{', '.join(unknown)}"
        )
    schema_version = identity.get("port_identity_schema_version")
    if (
        isinstance(schema_version, bool)
        or not isinstance(schema_version, int)
        or schema_version != PORT_IDENTITY_SCHEMA_VERSION
    ):
        raise ConfigError(
            "unsupported local port identity schema version: "
            f"{schema_version!r} (expected {PORT_IDENTITY_SCHEMA_VERSION})"
        )
    target_kind = identity.get("target_kind")
    if target_kind not in _ALLOWED_TARGET_KINDS:
        raise ConfigError(
            f"invalid local port target_kind: {target_kind!r}"
        )
    normalized: dict[str, Any] = {
        "port_identity_schema_version": schema_version,
        "target_kind": target_kind,
    }
    for field_name in ("target", "class_name", "implementation_digest"):
        value = identity.get(field_name)
        if not isinstance(value, str) or not value.strip():
            raise ConfigError(
                f"local port identity field is invalid: {field_name}"
            )
        normalized[field_name] = value
    target = normalized["target"]
    class_name = normalized["class_name"]
    if ":" not in target or target.rsplit(":", 1)[1] != class_name:
        raise ConfigError(
            "local port identity target and class_name are inconsistent"
        )
    digest = normalized["implementation_digest"]
    if len(digest) != 64 or any(char not in "0123456789abcdef" for char in digest):
        raise ConfigError("local port identity implementation_digest is invalid")
    return normalized


def verify_local_port_identity(
    target: str,
    expected_identity: Mapping[str, Any],
    *,
    cwd: str | Path | None = None,
    source_roots: Sequence[str | Path] | None = None,
) -> LocalPortIdentity:
    """Recompute local port identity and fail closed on any change."""

    expected = normalize_local_port_identity(expected_identity)
    if expected is None:
        raise ConfigError(
            "expected local port identity is missing; cannot verify before loading"
        )
    current = resolve_local_port_identity(
        target,
        cwd=cwd,
        source_roots=source_roots,
    )
    actual = current.identity
    if actual != expected:
        differences = []
        for field_name in sorted(set(expected) | set(actual)):
            old = expected.get(field_name)
            new = actual.get(field_name)
            if old != new:
                differences.append(f"{field_name}: expected={old!r}, current={new!r}")
        raise ConfigError(
            "local port identity changed between resolution and loading for "
            f"{target!r}: " + "; ".join(differences),
            target=target,
        )
    return current


# Friendly aliases for callers.
compute_local_port_identity = resolve_local_port_identity


def local_port_provenance(identity: LocalPortIdentity) -> dict[str, Any]:
    return identity.provenance


__all__ = [
    "LOCAL_PORT_IDENTITY_FIELDS",
    "PORT_IDENTITY_SCHEMA_VERSION",
    "LocalPortIdentity",
    "compute_local_port_identity",
    "local_port_provenance",
    "normalize_local_port_identity",
    "resolve_local_port_identity",
    "verify_local_port_identity",
]
