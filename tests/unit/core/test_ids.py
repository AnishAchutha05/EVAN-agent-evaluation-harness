from aeh.core.ids import call_id, exec_id, new_run_id, step_id


def test_ids_are_deterministic_and_unique_per_part():
    a = exec_id("R", "stateful", "t1", 0, "clean")
    assert a == exec_id("R", "stateful", "t1", 0, "clean")
    assert a != exec_id("R", "hybrid", "t1", 0, "clean")
    assert step_id(a, 2) == a + ":s2" and call_id(a, 2) == a + ":s2:call"


def test_run_ids_differ():
    assert new_run_id(42) != new_run_id(42)
