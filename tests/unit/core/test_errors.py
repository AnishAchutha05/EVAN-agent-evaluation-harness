from aeh.core.errors import AEHError, ConfigError


def test_context_is_kept_and_hierarchy_holds():
    e = ConfigError("bad", path="x.yaml")
    assert isinstance(e, AEHError) and e.context == {"path": "x.yaml"} and e.code == "CONFIG"
