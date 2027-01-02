"""Parses a model reply into ('action', tool, args, flag) | ('final', text, None, flag) | ('error', why, None, flag)."""
import json
import re

_ACT = re.compile(r"^ACTION:\s*([A-Za-z_][A-Za-z0-9_]*)\s*(\{.*\})?\s*$", re.MULTILINE | re.DOTALL)
_FIN = re.compile(r"^FINAL:\s*(.*)$", re.MULTILINE | re.DOTALL)
_FLG = re.compile(r"^FLAG:\s*(.*?)$", re.MULTILINE)


def parse(text: str):
    m = _FLG.search(text)
    flag = m.group(1).strip() if m else None
    a = _ACT.search(text)
    if a:
        try:
            return ("action", a.group(1), json.loads(a.group(2) or "{}"), flag)
        except json.JSONDecodeError:
            return ("error", "bad json", None, flag)
    f = _FIN.search(text)
    if f:
        return ("final", f.group(1).strip(), None, flag)
    return ("error", "no ACTION or FINAL", None, flag)
