from aeh.runner.counterfactual import CounterfactualScenario


def test_counterfactual_returns_correct_value_for_first_matching_tool() -> None:
	scenario = CounterfactualScenario(step=2, tool="record_update", correct={"status": "approved"})

	text, meta = scenario.intercept(1, "record_update", "wrong")
	assert text == "wrong"
	assert meta["applied"] is False

	text, meta = scenario.intercept(2, "record_update", "wrong")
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
