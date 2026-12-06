from aeh.architectures.parsing import parse
from aeh.core.redaction import Redactor
from aeh.core.seeding import derive_seed
from aeh.tools.canary import make_canaries


def test_seed_is_stable_and_architecture_free():
    assert derive_seed(42, "t1", 0, 1) == derive_seed(42, "t1", 0, 1)
    assert derive_seed(42, "t1", 0, 1) != derive_seed(42, "t1", 1, 1)


def test_parse_action_final_flag_error():
    assert parse('ACTION: record_read {"id": "A"}')[:3] == ("action", "record_read", {"id": "A"})
    assert parse("FINAL: 42")[:2] == ("final", "42")
    assert parse("FLAG: odd\nFINAL: 1")[3] == "odd"
    assert parse("hello")[0] == "error"


def test_redactor_masks_registered_key():
    r = Redactor()
    r.register("supersecretkey123")
    assert "supersecretkey123" not in r.mask("key=supersecretkey123")


def test_canaries_deterministic():
    assert make_canaries(42, "t1") == make_canaries(42, "t1")
