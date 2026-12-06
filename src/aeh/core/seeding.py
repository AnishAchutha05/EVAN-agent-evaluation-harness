"""Deterministic seeds. A seed depends on (task, run, step), NEVER on the architecture,
so every architecture gets identical randomness for the same trial."""
import hashlib


def derive_seed(base: int, *parts) -> int:
    h = hashlib.sha256("|".join([str(base), *map(str, parts)]).encode()).digest()
    return int.from_bytes(h[:4], "big")
