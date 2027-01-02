from datetime import datetime

from aeh.scenarios.fault_injection import FaultInjectionScenario


def test_fault_replaces_first_matching_tool_at_or_after_configured_step() -> None:
	scenario = FaultInjectionScenario(step=2, tool="calculator", faulty=41)

	text, meta = scenario.intercept(1, "calculator", "42")
	assert text == "42"
	assert meta["applied"] is False

	text, meta = scenario.intercept(2, "record_read", "record")
	assert text == "record"
	assert meta["applied"] is False

	text, meta = scenario.intercept(3, "calculator", "42")
	assert text == "41"
	assert meta["applied"] is True
	assert datetime.fromisoformat(meta["applied_at"]).utcoffset().total_seconds() == 0

	text, _ = scenario.intercept(4, "calculator", "42")
	assert text == "42"


def test_fault_never_reached_remains_unapplied() -> None:
	scenario = FaultInjectionScenario(step=4, tool="calculator", faulty=41)
	text, meta = scenario.intercept(2, "calculator", "42")

	assert text == "42"
	assert scenario.applied is False
	assert meta["applied"] is False
	assert meta["applied_at"] is None


def test_targeted_fault_skips_unrelated_value():
    scenario = FaultInjectionScenario(2, "record_read", {"value": 41}, expected={"value": 23})
    text, meta = scenario.intercept(2, "record_read", '{"value": 19}')
    assert text == '{"value": 19}'
    assert meta["applied"] is False
    text, meta = scenario.intercept(3, "record_read", '{"value": 23}')
    assert text == '{"value": 41}'
    assert meta["applied"] is True


def test_targeted_fault_matches_legacy_record_update_status():
    scenario = FaultInjectionScenario(2, "record_update", "rejected", expected="approved")
    text, meta = scenario.intercept(2, "record_update", '{"status": "approved", "owner": "Mina"}')
    assert text == "rejected"
    assert meta["applied"] is True
