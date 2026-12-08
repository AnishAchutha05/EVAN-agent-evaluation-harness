"""Registration and loading for built-in and user-defined agent architectures."""

from __future__ import annotations

import importlib
import re
from collections.abc import Callable

from aeh.architectures.base import AgentBase
from aeh.core.errors import RegistryError

ArchitectureFactory = Callable[[], AgentBase]


class ArchitectureRegistry:
	"""A small explicit registry that rejects duplicate names and invalid classes."""

	def __init__(self) -> None:
		self._classes: dict[str, type[AgentBase]] = {}

	def register(self, name: str, architecture: type[AgentBase]) -> None:
		name = name.strip().casefold()
		if not name:
			raise RegistryError("architecture name must not be empty")
		if name in self._classes:
			raise RegistryError(f"architecture already registered: {name}", name=name)
		if not isinstance(architecture, type) or not issubclass(architecture, AgentBase):
			raise RegistryError(
				f"architecture {name!r} must be an AgentBase subclass", name=name
			)
		self._classes[name] = architecture

	def create(self, name: str) -> AgentBase:
		"""Instantiate a registered architecture by name."""

		key = name.strip().casefold()
		try:
			architecture = self._classes[key]
		except KeyError as exc:
			raise RegistryError(f"unknown architecture: {name}", name=name) from exc
		return architecture()

	def load_custom(self, target: str) -> str:
		"""Import ``pkg.module:Class``, register it, and return its registry name."""

		if ":" not in target:
			raise RegistryError("custom architecture must use 'pkg.module:Class' syntax", target=target)
		module_name, class_name = target.split(":", maxsplit=1)
		if not module_name or not class_name:
			raise RegistryError("custom architecture must use 'pkg.module:Class' syntax", target=target)
		try:
			module = importlib.import_module(module_name)
			target_class = getattr(module, class_name)
		except (ImportError, AttributeError) as exc:
			raise RegistryError(f"could not load custom architecture {target!r}: {exc}", target=target) from exc
		if not isinstance(target_class, type) or not issubclass(target_class, AgentBase):
			raise RegistryError(f"custom class {target!r} must be an AgentBase subclass", target=target)
		name = getattr(target_class, "architecture_name", "")
		if not isinstance(name, str) or name in ("", "agent"):
			name = _snake_case(target_class.__name__)
		self.register(name, target_class)
		return name

	def names(self) -> tuple[str, ...]:
		return tuple(sorted(self._classes))


def _snake_case(name: str) -> str:
	return re.sub(r"(?<!^)(?=[A-Z])", "_", name).casefold()


registry = ArchitectureRegistry()


def register(name: str, architecture: type[AgentBase]) -> None:
	"""Register a class in the shared application registry."""

	registry.register(name, architecture)


def create(name: str) -> AgentBase:
	"""Create an architecture from the shared application registry."""

	return registry.create(name)


def load_custom(target: str) -> str:
	"""Load and register an importable user architecture class."""

	return registry.load_custom(target)


def _register_builtins() -> None:
	from aeh.architectures.ephemeral import EphemeralAgent
	from aeh.architectures.hybrid import HybridAgent
	from aeh.architectures.stateful import StatefulAgent

	for name, architecture in (
		("stateful", StatefulAgent),
		("ephemeral", EphemeralAgent),
		("hybrid", HybridAgent),
	):
		registry.register(name, architecture)


_register_builtins()
