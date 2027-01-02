from aeh.runner.counterfactual import CounterfactualScenario


def test_counterfactual_returns_correct_value_for_first_matching_tool() -> None:
	scenario = CounterfactualScenario(step=2, tool="record_update", correct={"status": "approved"})

	text, meta = scenario.intercept(1, "record_update", "wrong")
	assert text == "wrong"
	assert meta["applied"] is False

	text, meta = scenario.intercept(2, "record_update", '{"status": "approved"}')
	assert text == '{"status": "approved"}'
	assert meta["applied"] is True
	assert meta["scenario_type"] == "counterfactual"

	assert scenario.intercept(3, "record_update", "later result")[0] == "later result"


def test_counterfactual_never_reached_stays_unapplied() -> None:
	scenario = CounterfactualScenario(step=3, tool="calculator", correct=42)
	text, meta = scenario.intercept(1, "calculator", "41")

	assert text == "41"
	assert meta["applied"] is False
	assert scenario.applied_at is None


def test_counterfactual_preserves_an_unrelated_observation():
    scenario = CounterfactualScenario(2, "record_read", {"value": 23})
    text, meta = scenario.intercept(2, "record_read", '{"value": 19}')
    assert text == '{"value": 19}'
    assert meta["applied"] is False
    _, meta = scenario.intercept(3, "record_read", '{"value": 23}')
    assert meta["applied"] is True


def test_legacy_status_counterfactual_preserves_full_correct_record():
    scenario = CounterfactualScenario(2, "record_update", "approved")
    baseline = '{"status": "approved", "owner": "Mina", "amount": 100}'
    text, metadata = scenario.intercept(2, "record_update", baseline)
    assert metadata["applied"] is True
    assert text == baseline
