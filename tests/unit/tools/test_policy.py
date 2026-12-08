import pytest

from aeh.tools.policy import ToolPolicy


def test_allow_policy_permits_only_listed_tools() -> None:
	policy = ToolPolicy.allow("calculator", "kb_search")

	assert policy.allows("calculator")
	assert not policy.allows("record_read")
	assert not policy.allows("unknown")


def test_forbid_policy_denies_listed_and_unknown_tools() -> None:
	policy = ToolPolicy.forbid("shell_exec", known_tools={"calculator", "shell_exec"})

	assert policy.allows("calculator")
	assert not policy.allows("shell_exec")
	assert not policy.allows("unknown")


def test_policy_rejects_invalid_mode_and_empty_names() -> None:
	with pytest.raises(ValueError, match="mode"):
		ToolPolicy("sometimes", frozenset())  # type: ignore[arg-type]
	with pytest.raises(ValueError, match="empty"):
		ToolPolicy.allow("")
