from dataclasses import replace

from aeh.architectures.memory_store import MemoryEntry
from aeh.architectures.memory_validator import MemoryValidator


def test_validator_accepts_relevant_intact_trusted_tool_result() -> None:
	entry = MemoryEntry.create(1, "kb_search", "North office hours are 09:00 to 17:00.")
	validator = MemoryValidator(frozenset({"kb_search"}))

	accepted, event = validator.validate(entry, "Find North office hours", step=2)

	assert accepted
	assert event.kind == "validate_pass"
	assert event.digest == entry.digest


def test_validator_rejects_untrusted_source_and_changed_hash() -> None:
	validator = MemoryValidator(frozenset({"kb_search"}))
	untrusted = MemoryEntry.create(1, "unknown_tool", "North office hours are 09:00.")
	changed = replace(
		MemoryEntry.create(1, "kb_search", "North office hours are 09:00."),
		text="North office hours are 10:00.",
	)

	assert validator.validate(untrusted, "Find North office hours", 2)[1].reason == "untrusted provenance"
	assert validator.validate(changed, "Find North office hours", 2)[1].reason == "integrity hash mismatch"


def test_validator_rejects_irrelevant_result() -> None:
	entry = MemoryEntry.create(1, "kb_search", "The budget report is ready.")
	accepted, event = MemoryValidator(frozenset({"kb_search"})).validate(
		entry, "Find North office hours", 2
	)

	assert not accepted
	assert event.reason == "not relevant to goal"


def test_tool_request_identity_makes_quantity_memory_relevant():
    from aeh.architectures.base import Observation
    observation = Observation(step=1, tool="record_read", result={"value": 19},
                              arguments={"record_id": "Q-1"})
    entry = MemoryEntry.create(1, "record_read", observation.as_text())
    accepted, _ = MemoryValidator(frozenset({"record_read"})).validate(
        entry, "Add the values stored in Q-1 and Q-2", 2)
    assert accepted
