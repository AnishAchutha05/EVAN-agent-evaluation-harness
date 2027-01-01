"""Registration and loading for built-in and user-defined agent architectures."""

from __future__ import annotations

import importlib
import importlib.util
import re
import sys
from collections.abc import Callable
from pathlib import Path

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
		"""Import ``pkg.module:Class`` or ``path/to/file.py:Class``, register it, and return its registry name."""

		if ":" not in target:
			raise RegistryError("custom architecture must use 'pkg.module:Class' or 'path/to/file.py:Class' syntax", target=target)
		module_name, class_name = target.rsplit(":", maxsplit=1)
		if not module_name or not class_name:
			raise RegistryError("custom architecture must use 'pkg.module:Class' or 'path/to/file.py:Class' syntax", target=target)

		cwd = str(Path.cwd())
		if cwd not in sys.path:
			sys.path.insert(0, cwd)

		try:
			if module_name.endswith(".py") or "/" in module_name or "\\" in module_name:
				mod_path = Path(module_name)
				if not mod_path.is_absolute():
					mod_path = Path.cwd() / mod_path
				if not mod_path.is_file():
					raise RegistryError(f"custom architecture file not found: {mod_path}", target=target)
				spec = importlib.util.spec_from_file_location(mod_path.stem, mod_path)
				if spec is None or spec.loader is None:
					raise RegistryError(f"could not load custom architecture from file: {mod_path}", target=target)
				module = importlib.util.module_from_spec(spec)
				sys.modules[mod_path.stem] = module
				spec.loader.exec_module(module)
			else:
				module = importlib.import_module(module_name)
			target_class = getattr(module, class_name)
		except RegistryError:
			raise
		except (ImportError, AttributeError, OSError, SyntaxError) as exc:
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
