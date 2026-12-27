"""Resolved experiment metadata snapshots and resume compatibility helpers.

The metadata snapshot is derived directly from the resolved experiment
selection and the actual execution plan/preview used at experiment creation.
It is persisted additively in ``manifest.json`` and reused by reports and
exports so later consumers never have to reconstruct selection decisions from
raw YAML.
"""

from __future__ import annotations

import copy
import hashlib
import json
from collections.abc import Mapping
from typing import Any

from aeh.config.identity import (
	FINGERPRINT_VERSION_V2,
	IDENTITY_GROUP_NAMES,
	IDENTITY_SCHEMA_VERSION,
	LOCAL_PORT_IDENTITY_KEY,
	build_execution_identity,
	identity_group_digests,
)
from aeh.config.local_port import normalize_local_port_identity
from aeh.config.modes import (
	LEGACY_MODE_LABEL,
	MODE_PRESET_VERSION,
	ValueSource,
)
from aeh.config.selection import ResolvedExperimentSelection
from aeh.core.errors import ConfigError
from aeh.providers.revision import (
	compare_model_revision_provenance,
	initial_model_revision,
	known_model_revision_for_fingerprint,
	legacy_model_revision,
	normalize_model_revision,
)
from aeh.providers.settings import (
	DEFAULT_PROVIDER_RETRIES,
	DEFAULT_PROVIDER_RETRY_BACKOFF_S,
	DEFAULT_PROVIDER_TIMEOUT_S,
	PROVIDER_SETTING_FIELDS,
	ResolvedProviderSettings,
	normalize_provider_settings_values,
)

METADATA_SCHEMA_VERSION = 1
FINGERPRINT_VERSION_V1 = 1
FINGERPRINT_VERSION = FINGERPRINT_VERSION_V2
EXPLICIT_SOURCES = {ValueSource.CLI.value, ValueSource.YAML.value}

ARCHITECTURE_SCOPE_NOTE = (
	"Architecture comparison scope is independent of task/scenario benchmark "
	"coverage; selecting fewer architectures does not by itself reduce "
	"task/scenario benchmark coverage."
)


def _source_value(source: ValueSource) -> str:
	return source.value


def _warnings_as_dicts(preview: Any | None) -> list[dict[str, str]]:
	if preview is None:
		return []
	warnings = getattr(preview, "warnings", None) or []
	result: list[dict[str, str]] = []
	for warning in warnings:
		if isinstance(warning, Mapping):
			result.append(
				{
					"code": str(warning.get("code", "")),
					"metric": str(warning.get("metric", "")),
					"status": str(warning.get("status", "")),
					"message": str(warning.get("message", "")),
				}
			)
			continue
		result.append(
			{
				"code": str(getattr(warning, "code", "")),
				"metric": str(getattr(warning, "metric", "")),
				"status": str(getattr(warning, "status", "")),
				"message": str(getattr(warning, "message", "")),
			}
		)
	return result

def _provider_settings_for_metadata(
	provider_settings: Any | None,
	execution_settings_snapshot: Mapping[str, Any],
) -> ResolvedProviderSettings:
	if isinstance(provider_settings, ResolvedProviderSettings):
		return provider_settings
	if provider_settings is None:
		values = normalize_provider_settings_values(
			{"execution_settings": execution_settings_snapshot}
		)
		return ResolvedProviderSettings(
			timeout_s=float(values["timeout_s"]),
			retries=int(values["retries"]),
			retry_backoff_s=float(values["retry_backoff_s"]),
		)
	if isinstance(provider_settings, Mapping):
		values = normalize_provider_settings_values(
			{"provider_settings": provider_settings}
		)
		raw_sources = provider_settings.get("sources")
		if not isinstance(raw_sources, Mapping):
			raw_sources = provider_settings
		sources: dict[str, ValueSource] = {}
		for field_name in PROVIDER_SETTING_FIELDS:
			entry = raw_sources.get(field_name) if isinstance(raw_sources, Mapping) else None
			if isinstance(entry, Mapping):
				entry = entry.get("source")
			try:
				sources[field_name] = (
					entry if isinstance(entry, ValueSource) else ValueSource(str(entry))
				) if entry is not None else ValueSource.LEGACY_DEFAULT
			except ValueError:
				sources[field_name] = ValueSource.LEGACY_DEFAULT
		return ResolvedProviderSettings(
			timeout_s=float(values["timeout_s"]),
			retries=int(values["retries"]),
			retry_backoff_s=float(values["retry_backoff_s"]),
			sources=sources,
		)
	return ResolvedProviderSettings(
		timeout_s=float(provider_settings.timeout_s),
		retries=int(provider_settings.retries),
		retry_backoff_s=float(provider_settings.retry_backoff_s),
		sources=getattr(provider_settings, "sources", {}),
	)


def _model_revision_for_metadata(
	model_revision: Any | None,
	execution_settings_snapshot: Mapping[str, Any],
) -> dict[str, Any]:
	if model_revision is not None:
		return normalize_model_revision(
			model_revision,
			provider=(
				str(execution_settings_snapshot.get("provider"))
				if execution_settings_snapshot.get("provider") is not None
				else None
			),
			model=(
				str(execution_settings_snapshot.get("model"))
				if execution_settings_snapshot.get("model") is not None
				else None
			),
		)
	provider = execution_settings_snapshot.get("provider")
	model = execution_settings_snapshot.get("model")
	return initial_model_revision(
		provider=str(provider) if provider is not None else None,
		model=str(model) if model is not None else None,
	)


def build_experiment_metadata(
	selection: ResolvedExperimentSelection,
	*,
	seed: int,
	task_file_sha256: str | None = None,
	preview: Any | None = None,
	planned_executions: int | None = None,
	execution_settings: Mapping[str, Any] | None = None,
	provider_settings: Any | None = None,
	config_path: str | None = None,
	model_revision: Any | None = None,
) -> dict[str, Any]:
	"""Build a JSON-serializable snapshot of the resolved experiment.

	All values come from the already-resolved selection/plan/preview used by
	the planner. Nothing is inferred by re-reading raw YAML here.
	"""

	tasks = tuple(selection.tasks)
	architectures = tuple(selection.architectures)
	run_kinds = [kind.value for kind in selection.run_kinds]
	selected_task_ids = [task.id for task in tasks]
	selected_task_categories = sorted({task.category for task in tasks})
	available_categories = list(selection.task_selection.available_categories)

	mode_source = _source_value(selection.mode_source)
	repetitions_source = _source_value(selection.source_for("repetitions"))
	task_limit_source = _source_value(selection.source_for("task_limit"))
	task_selection_source = _source_value(selection.task_selection.source)
	architecture_source = _source_value(selection.architecture_selection.source)
	scenario_source = _source_value(selection.scenario_selection.source)

	sources = {
		"evaluation_mode": mode_source,
		"repetitions": repetitions_source,
		"task_limit": task_limit_source,
		"task_selection": task_selection_source,
		"architectures": architecture_source,
		"run_kinds": scenario_source,
	}
	defaults_and_overrides = {
		"evaluation_mode": {
			"value": selection.mode_value,
			"source": mode_source,
		},
		"repetitions": {
			"value": selection.repetitions,
			"source": repetitions_source,
		},
		"task_limit": {
			"value": selection.settings.effective_task_limit,
			"source": task_limit_source,
		},
		"task_selection": {
			"value": selected_task_ids,
			"source": task_selection_source,
		},
		"architectures": {
			"value": list(architectures),
			"source": architecture_source,
		},
		"run_kinds": {
			"value": run_kinds,
			"source": scenario_source,
		},
	}
	explicit_overrides = [
		field
		for field, entry in defaults_and_overrides.items()
		if entry["source"] in EXPLICIT_SOURCES
	]
	applied_defaults = [
		field
		for field, entry in defaults_and_overrides.items()
		if entry["source"] not in EXPLICIT_SOURCES
	]

	settings_snapshot = dict(execution_settings or {})
	resolved_provider_settings = _provider_settings_for_metadata(
		provider_settings, settings_snapshot
	)
	provider_values = resolved_provider_settings.values()
	settings_snapshot.update(provider_values)
	provider_settings_sources = resolved_provider_settings.metadata_sources()
	model_revision_snapshot = _model_revision_for_metadata(
		model_revision, settings_snapshot
	)
	warnings = _warnings_as_dicts(preview)
	planned_count = (
		int(planned_executions)
		if planned_executions is not None
		else (
			int(preview.planned_task_executions)
			if preview is not None
			and getattr(preview, "planned_task_executions", None) is not None
			else None
		)
	)

	metadata: dict[str, Any] = {
		"schema_version": METADATA_SCHEMA_VERSION,
		"metadata_available": True,
		"evaluation_mode": selection.mode_value,
		"evaluation_mode_label": selection.mode_label,
		"evaluation_mode_advisory": selection.mode_advisory,
		"evaluation_mode_source": mode_source,
		"evaluation_mode_explicit": mode_source in EXPLICIT_SOURCES,
		"preset_version": selection.preset_version,
		"is_legacy": selection.is_legacy,
		"selected_task_ids": selected_task_ids,
		"selected_task_categories": selected_task_categories,
		"available_task_categories": available_categories,
		"task_selection_source": task_selection_source,
		"available_task_count": selection.task_selection.available_task_count,
		"selected_task_count": len(selected_task_ids),
		"task_coverage": selection.task_coverage,
		"task_limit_requested": selection.settings.requested_task_limit,
		"task_limit_effective": selection.settings.effective_task_limit,
		"task_limit_source": task_limit_source,
		"selected_architectures": list(architectures),
		"architecture_selection_source": architecture_source,
		"architecture_comparison_scope": {
			"selected_count": len(architectures),
			"architectures": list(architectures),
			"provenance": architecture_source,
			"independent_of_task_scenario_coverage": True,
			"note": ARCHITECTURE_SCOPE_NOTE,
		},
		"selected_run_kinds": run_kinds,
		"scenario_selection_source": scenario_source,
		"scenario_coverage": selection.scenario_coverage,
		"missing_run_kinds": [
			kind.value for kind in selection.scenario_selection.missing_run_kinds
		],
		"repetitions": selection.repetitions,
		"repetitions_source": repetitions_source,
		"seed": int(seed),
		"task_file_sha256": task_file_sha256,
		"execution_settings": settings_snapshot,
		"provider_settings": provider_values,
		"provider_settings_sources": provider_settings_sources,
		"timeout_s_source": provider_settings_sources["timeout_s"],
		"retries_source": provider_settings_sources["retries"],
		"retry_backoff_s_source": provider_settings_sources["retry_backoff_s"],
		"model_revision": model_revision_snapshot,
		"sources": sources,
		"defaults_and_overrides": defaults_and_overrides,
		"explicit_overrides": explicit_overrides,
		"applied_defaults": applied_defaults,
		"benchmark_scope": selection.benchmark_scope,
		"complete_benchmark_coverage": selection.is_complete_benchmark,
		"reduction_reasons": list(selection.reduction_reasons),
		"planned_executions": planned_count,
		"planned_metric_warnings": warnings,
		"config_path": config_path,
	}
	return metadata


def compatibility_payload(metadata: Mapping[str, Any]) -> dict[str, Any]:
	"""Return only the fields that affect deterministic experiment identity."""

	settings = metadata.get("execution_settings")
	if not isinstance(settings, Mapping):
		settings = {}
	selected_settings = {
		key: settings.get(key)
		for key in ("max_tokens", "temperature", "provider", "model", "base_url")
	}
	return {
		"evaluation_mode": metadata.get("evaluation_mode"),
		"selected_task_ids": list(metadata.get("selected_task_ids") or []),
		"selected_architectures": list(metadata.get("selected_architectures") or []),
		"selected_run_kinds": list(metadata.get("selected_run_kinds") or []),
		"repetitions": metadata.get("repetitions"),
		"seed": metadata.get("seed"),
		"task_file_sha256": metadata.get("task_file_sha256"),
		"execution_settings": selected_settings,
	}


def compatibility_payload_v2(metadata: Mapping[str, Any]) -> dict[str, Any]:
	"""Return the v2 compatibility payload including provider settings.

	Known model revision provenance is included when available. Unavailable
	provenance is recorded explicitly in metadata but omitted from the
	fingerprint payload so unavailable revisions are never mistaken for a
	pinned revision and pre-provenance v2 manifests keep their fingerprints.
	"""

	payload = compatibility_payload(metadata)
	payload["provider_settings"] = normalize_provider_settings_values(metadata)
	known_revision = known_model_revision_for_fingerprint(metadata)
	if known_revision is not None:
		payload["model_revision"] = known_revision
	return payload


def _canonical_fingerprint_json(payload: Mapping[str, Any]) -> str:
	return json.dumps(
		payload,
		ensure_ascii=False,
		sort_keys=True,
		separators=(",", ":"),
		default=str,
	)


def experiment_fingerprint_v1(metadata: Mapping[str, Any]) -> str:
	"""Preserved fingerprint v1 algorithm for reading/verifying old manifests."""

	payload = {
		"fingerprint_version": FINGERPRINT_VERSION_V1,
		"compatibility": compatibility_payload(metadata),
	}
	canonical = _canonical_fingerprint_json(payload)
	return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _normalized_identity(
	metadata: Mapping[str, Any],
	identity: Mapping[str, Any] | None,
) -> dict[str, Any]:
	if identity is None:
		selected = metadata.get("selected_architectures")
		if not isinstance(selected, (list, tuple)):
			selected = []
		return build_execution_identity(
			[str(item) for item in selected],
		)
	if not isinstance(identity, Mapping):
		raise ConfigError("execution identity must be a mapping")
	schema_version = identity.get("identity_schema_version")
	if schema_version != IDENTITY_SCHEMA_VERSION:
		raise ConfigError(
			f"unsupported identity_schema_version: {schema_version!r} "
			f"(expected {IDENTITY_SCHEMA_VERSION})"
		)
	fingerprint_version = identity.get("fingerprint_version")
	if fingerprint_version != FINGERPRINT_VERSION_V2:
		raise ConfigError(
			f"unsupported identity fingerprint_version: {fingerprint_version!r} "
			f"(expected {FINGERPRINT_VERSION_V2})"
		)
	normalized: dict[str, Any] = {
		"identity_schema_version": schema_version,
		"fingerprint_version": fingerprint_version,
		"group_digests": identity_group_digests(identity),
	}
	raw_custom = identity.get("custom_architectures")
	if raw_custom is not None:
		if not isinstance(raw_custom, Mapping):
			raise ConfigError(
				"execution identity custom_architectures must be a mapping"
			)
		custom: dict[str, dict[str, str]] = {}
		for architecture_id, entry in raw_custom.items():
			if not isinstance(architecture_id, str) or not architecture_id.strip():
				raise ConfigError(
					"execution identity contains an invalid custom architecture id"
				)
			if not isinstance(entry, Mapping):
				raise ConfigError(
					"custom architecture identity entry must be a mapping: "
					f"{architecture_id}",
					architecture_id=architecture_id,
				)
			unknown = sorted(
				str(key)
				for key in entry
				if str(key) != "artifact_digest"
			)
			if unknown:
				raise ConfigError(
					"custom architecture identity entry contains unsupported "
					f"field(s): {', '.join(unknown)}",
					architecture_id=architecture_id,
				)
			digest = entry.get("artifact_digest")
			if not isinstance(digest, str) or not digest.strip():
				raise ConfigError(
					"custom architecture artifact digest is invalid: "
					f"{architecture_id}",
					architecture_id=architecture_id,
				)
			custom[architecture_id] = {"artifact_digest": digest}
		if custom:
			normalized["custom_architectures"] = custom
	raw_local_port = identity.get(LOCAL_PORT_IDENTITY_KEY)
	if raw_local_port is not None:
		normalized_local_port = normalize_local_port_identity(raw_local_port)
		if normalized_local_port is not None:
			normalized[LOCAL_PORT_IDENTITY_KEY] = normalized_local_port
	return normalized


def experiment_fingerprint(
	metadata: Mapping[str, Any],
	*,
	identity: Mapping[str, Any] | None = None,
) -> str:
	"""Compute the deterministic v2 fingerprint for resume/identity checks.

	The v2 fingerprint commits to the existing compatibility payload plus the
	explicit execution identity schema version and group digests. When an
	identity snapshot is not supplied it is built for the selected built-in
	architectures from the declared source files (failing closed when any
	required file is missing or unreadable).
	"""

	identity_payload = _normalized_identity(metadata, identity)
	payload = {
		"fingerprint_version": FINGERPRINT_VERSION_V2,
		"identity_schema_version": identity_payload["identity_schema_version"],
		"compatibility": compatibility_payload_v2(metadata),
		"group_digests": identity_payload["group_digests"],
	}
	if "custom_architectures" in identity_payload:
		payload["custom_architectures"] = identity_payload["custom_architectures"]
	if LOCAL_PORT_IDENTITY_KEY in identity_payload:
		payload[LOCAL_PORT_IDENTITY_KEY] = identity_payload[LOCAL_PORT_IDENTITY_KEY]
	canonical = _canonical_fingerprint_json(payload)
	return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def manifest_fingerprint_version(manifest: Mapping[str, Any] | None) -> int | None:
	"""Return the fingerprint version recorded by a manifest when identifiable."""

	if not isinstance(manifest, Mapping):
		return None
	identity = manifest.get("experiment_identity")
	if isinstance(identity, Mapping):
		version = identity.get("fingerprint_version")
		if isinstance(version, int) and not isinstance(version, bool):
			return version
	top_version = manifest.get("fingerprint_version")
	if isinstance(top_version, int) and not isinstance(top_version, bool):
		return top_version
	stored_metadata = manifest.get("experiment_metadata")
	stored_fingerprint = manifest.get("experiment_fingerprint")
	if (
		isinstance(stored_metadata, Mapping)
		and isinstance(stored_fingerprint, str)
		and stored_fingerprint.strip()
	):
		try:
			legacy_fingerprint = experiment_fingerprint_v1(stored_metadata)
		except Exception:  # noqa: BLE001 - malformed metadata cannot define a version
			return None
		if stored_fingerprint == legacy_fingerprint:
			return FINGERPRINT_VERSION_V1
	return None


def verify_manifest_fingerprint(manifest: Mapping[str, Any] | None) -> bool:
	"""Verify a manifest's stored fingerprint using its declared version.

	v1 manifests remain verifiable with the preserved v1 algorithm. v2
	manifests require their stored identity snapshot and fail closed if any
	required source identity file cannot be read.
	"""

	if not isinstance(manifest, Mapping):
		return False
	stored_metadata = manifest.get("experiment_metadata")
	stored_fingerprint = manifest.get("experiment_fingerprint")
	if not isinstance(stored_metadata, Mapping) or not isinstance(
		stored_fingerprint, str
	) or not stored_fingerprint.strip():
		return False
	version = manifest_fingerprint_version(manifest)
	if version == FINGERPRINT_VERSION_V1:
		return stored_fingerprint == experiment_fingerprint_v1(stored_metadata)
	if version == FINGERPRINT_VERSION_V2:
		identity = manifest.get("experiment_identity")
		if not isinstance(identity, Mapping):
			return False
		try:
			return stored_fingerprint == experiment_fingerprint(
				stored_metadata, identity=identity
			)
		except ConfigError:
			return False
	return False


def legacy_metadata_from_manifest(
	manifest: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
	"""Return an honest unclassified metadata snapshot for legacy manifests."""

	data = manifest if isinstance(manifest, Mapping) else {}
	return {
		"schema_version": METADATA_SCHEMA_VERSION,
		"metadata_available": False,
		"evaluation_mode": "unclassified",
		"evaluation_mode_label": LEGACY_MODE_LABEL,
		"evaluation_mode_advisory": None,
		"evaluation_mode_source": ValueSource.LEGACY_DEFAULT.value,
		"evaluation_mode_explicit": False,
		"preset_version": MODE_PRESET_VERSION,
		"is_legacy": True,
		"selected_task_ids": [],
		"selected_task_categories": [],
		"available_task_categories": [],
		"task_selection_source": None,
		"available_task_count": None,
		"selected_task_count": None,
		"task_coverage": None,
		"task_limit_requested": None,
		"task_limit_effective": None,
		"task_limit_source": None,
		"selected_architectures": [],
		"architecture_selection_source": None,
		"architecture_comparison_scope": {
			"selected_count": 0,
			"architectures": [],
			"provenance": None,
			"independent_of_task_scenario_coverage": True,
			"note": ARCHITECTURE_SCOPE_NOTE,
		},
		"selected_run_kinds": [],
		"scenario_selection_source": None,
		"scenario_coverage": None,
		"missing_run_kinds": [],
		"repetitions": None,
		"repetitions_source": None,
		"seed": data.get("seed"),
		"task_file_sha256": data.get("task_file_sha256"),
		"execution_settings": {},
		"provider_settings": {
			"timeout_s": DEFAULT_PROVIDER_TIMEOUT_S,
			"retries": DEFAULT_PROVIDER_RETRIES,
			"retry_backoff_s": DEFAULT_PROVIDER_RETRY_BACKOFF_S,
		},
		"provider_settings_sources": {
			"timeout_s": ValueSource.LEGACY_DEFAULT.value,
			"retries": ValueSource.LEGACY_DEFAULT.value,
			"retry_backoff_s": ValueSource.LEGACY_DEFAULT.value,
		},
		"model_revision": legacy_model_revision(),
		"sources": {"evaluation_mode": ValueSource.LEGACY_DEFAULT.value},
		"defaults_and_overrides": {},
		"explicit_overrides": [],
		"applied_defaults": ["evaluation_mode"],
		"benchmark_scope": "legacy_unclassified",
		"complete_benchmark_coverage": False,
		"reduction_reasons": ["legacy configuration is unclassified"],
		"planned_executions": None,
		"planned_metric_warnings": [],
		"config_path": data.get("config_path"),
	}


def metadata_from_manifest(manifest: Mapping[str, Any] | None) -> dict[str, Any]:
	"""Return stored resolved metadata, or an unclassified legacy snapshot."""

	if isinstance(manifest, Mapping):
		stored = manifest.get("experiment_metadata")
		if isinstance(stored, Mapping) and stored.get("evaluation_mode"):
			return copy.deepcopy(dict(stored))
	return legacy_metadata_from_manifest(manifest)


def _format_value(value: Any) -> str:
	if isinstance(value, (list, tuple)):
		return "[" + ", ".join(str(item) for item in value) + "]"
	return repr(value)


def compare_experiment_metadata(
	existing_manifest: Mapping[str, Any] | None,
	requested_metadata: Mapping[str, Any],
	*,
	requested_fingerprint: str | None = None,
	requested_identity: Mapping[str, Any] | None = None,
) -> list[str]:
	"""Return human-readable incompatibilities between a manifest and a request.

	An empty list means the existing manifest describes the same resolved
	experiment and execution identity and may be resumed. Legacy manifests and
	fingerprint v1 manifests are rejected fail-closed on resume.
	"""

	manifest = existing_manifest if isinstance(existing_manifest, Mapping) else {}
	existing_metadata = manifest.get("experiment_metadata")
	existing_fingerprint = manifest.get("experiment_fingerprint")
	if not isinstance(existing_metadata, Mapping) or not isinstance(
		existing_fingerprint, str
	) or not existing_fingerprint.strip():
		return [
			(
				"legacy manifest is missing resolved experiment metadata or "
				"fingerprint; cannot verify selection compatibility"
			)
		]

	version = manifest_fingerprint_version(manifest)
	if version == FINGERPRINT_VERSION_V1:
		return [
			(
				"manifest uses fingerprint v1 without execution identity; "
				"resume is rejected fail-closed because v1 manifests cannot "
				"verify current execution identity"
			)
		]
	if version is not None and version != FINGERPRINT_VERSION_V2:
		return [
			(
				f"unsupported experiment fingerprint version {version}; "
				"cannot verify execution identity"
			)
		]

	existing_identity = manifest.get("experiment_identity")
	normalized_existing_identity: dict[str, Any] | None = None
	if existing_identity is not None:
		if not isinstance(existing_identity, Mapping):
			return [
				"manifest experiment_identity is malformed; cannot verify execution identity"
			]
		schema_version = existing_identity.get("identity_schema_version")
		if schema_version != IDENTITY_SCHEMA_VERSION:
			return [
				(
					f"unsupported identity_schema_version: manifest="
					f"{_format_value(schema_version)}, requested={IDENTITY_SCHEMA_VERSION}"
				)
			]
		try:
			normalized_existing_identity = _normalized_identity(
				existing_metadata, existing_identity
			)
			stored_groups = identity_group_digests(existing_identity)
		except ConfigError as exc:
			return [f"manifest experiment_identity is invalid: {exc}"]
		missing_groups = [
			name for name in IDENTITY_GROUP_NAMES if name not in stored_groups
		]
		unexpected_groups = sorted(
			name for name in stored_groups if name not in IDENTITY_GROUP_NAMES
		)
		if missing_groups or unexpected_groups:
			return [
				(
					"manifest experiment_identity does not match identity schema "
					f"groups: missing={_format_value(missing_groups)}, "
					f"unexpected={_format_value(unexpected_groups)}"
				)
			]

	requested_identity_payload = _normalized_identity(
		requested_metadata, requested_identity
	)
	computed_requested_fingerprint = experiment_fingerprint(
		requested_metadata, identity=requested_identity_payload
	)
	if requested_fingerprint is None:
		requested_fingerprint = computed_requested_fingerprint
	elif requested_fingerprint != computed_requested_fingerprint:
		return [
			(
				"requested experiment_fingerprint does not match the requested "
				"resolved metadata and execution identity"
			)
		]

	try:
		if isinstance(existing_identity, Mapping):
			stored_consistent = (
				experiment_fingerprint(existing_metadata, identity=existing_identity)
				== existing_fingerprint
			)
		else:
			stored_consistent = (
				experiment_fingerprint(existing_metadata) == existing_fingerprint
			)
	except ConfigError:
		return [
			(
				"manifest fingerprint could not be verified against the current "
				"execution identity (fail-closed)"
			)
		]
	if not stored_consistent:
		return [
			(
				"experiment_fingerprint does not match the manifest metadata or "
				"execution identity (stored manifest may be inconsistent)"
			)
		]

	if existing_fingerprint == requested_fingerprint:
		return []

	differences: list[str] = []
	differences.extend(
		compare_model_revision_provenance(
			existing_metadata, requested_metadata
		)
	)
	existing_payload = compatibility_payload_v2(existing_metadata)
	requested_payload = compatibility_payload_v2(requested_metadata)
	labels = {
		"evaluation_mode": "evaluation_mode",
		"selected_task_ids": "selected_task_ids",
		"selected_architectures": "selected_architectures",
		"selected_run_kinds": "selected_run_kinds",
		"repetitions": "repetitions",
		"seed": "seed",
		"task_file_sha256": "task_file_sha256",
		"execution_settings": "execution_settings",
		"provider_settings": "provider_settings",
	}
	for key, label in labels.items():
		old = existing_payload.get(key)
		new = requested_payload.get(key)
		if key == "execution_settings":
			old_settings = old if isinstance(old, Mapping) else {}
			new_settings = new if isinstance(new, Mapping) else {}
			for setting_key in (
				"max_tokens",
				"temperature",
				"provider",
				"model",
				"base_url",
			):
				old_value = old_settings.get(setting_key)
				new_value = new_settings.get(setting_key)
				if old_value != new_value:
					differences.append(
						f"execution_settings.{setting_key}: "
						f"manifest={_format_value(old_value)}, "
						f"requested={_format_value(new_value)}"
					)
			continue
		if key == "provider_settings":
			old_provider = old if isinstance(old, Mapping) else {}
			new_provider = new if isinstance(new, Mapping) else {}
			for setting_key in PROVIDER_SETTING_FIELDS:
				old_value = old_provider.get(setting_key)
				new_value = new_provider.get(setting_key)
				if old_value != new_value:
					differences.append(
						f"provider_settings.{setting_key}: "
						f"manifest={_format_value(old_value)}, "
						f"requested={_format_value(new_value)}"
					)
			continue
		if old != new:
			differences.append(
				f"{label}: manifest={_format_value(old)}, "
				f"requested={_format_value(new)}"
			)

	if isinstance(existing_identity, Mapping):
		existing_groups = identity_group_digests(existing_identity)
		requested_groups = identity_group_digests(requested_identity_payload)
		for group_name in sorted(set(existing_groups) | set(requested_groups)):
			old_digest = existing_groups.get(group_name)
			new_digest = requested_groups.get(group_name)
			if old_digest != new_digest:
				differences.append(
					f"identity.group_digests.{group_name}: "
					f"manifest={_format_value(old_digest)}, "
					f"requested={_format_value(new_digest)}"
				)
		existing_custom = (
			(normalized_existing_identity or {}).get("custom_architectures") or {}
		)
		requested_custom = requested_identity_payload.get(
			"custom_architectures"
		) or {}
		for architecture_id in sorted(
			set(existing_custom) | set(requested_custom)
		):
			old_digest = (
				existing_custom.get(architecture_id) or {}
			).get("artifact_digest")
			new_digest = (
				requested_custom.get(architecture_id) or {}
			).get("artifact_digest")
			if old_digest != new_digest:
				differences.append(
					f"identity.custom_architectures.{architecture_id}.artifact_digest: "
					f"manifest={_format_value(old_digest)}, "
					f"requested={_format_value(new_digest)}"
				)
		existing_port = (normalized_existing_identity or {}).get(LOCAL_PORT_IDENTITY_KEY) or {}
		requested_port = requested_identity_payload.get(LOCAL_PORT_IDENTITY_KEY) or {}
		for field_name in sorted(set(existing_port) | set(requested_port)):
			old_value = existing_port.get(field_name)
			new_value = requested_port.get(field_name)
			if old_value != new_value:
				differences.append(
					f"identity.local_port.{field_name}: "
					f"manifest={_format_value(old_value)}, "
					f"requested={_format_value(new_value)}"
				)
	else:
		differences.append(
			f"execution_identity: manifest=none, "
			f"requested={_format_value(requested_identity_payload)}"
		)

	if not differences:
		differences.append(
			"experiment_fingerprint does not match the requested resolved "
			"experiment (stored metadata may be inconsistent)"
		)
	return differences


__all__ = [
	"ARCHITECTURE_SCOPE_NOTE",
	"FINGERPRINT_VERSION",
	"FINGERPRINT_VERSION_V1",
	"FINGERPRINT_VERSION_V2",
	"IDENTITY_SCHEMA_VERSION",
	"METADATA_SCHEMA_VERSION",
	"build_experiment_metadata",
	"compare_experiment_metadata",
	"compatibility_payload",
	"compatibility_payload_v2",
	"experiment_fingerprint",
	"experiment_fingerprint_v1",
	"legacy_metadata_from_manifest",
	"manifest_fingerprint_version",
	"metadata_from_manifest",
	"verify_manifest_fingerprint",
]
