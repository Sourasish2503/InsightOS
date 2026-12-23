"""Finds numbers in an answer that no tool returned.

Rounding is accepted (0.8424 -> 0.84), and so are percentages (84.2%) and
thousands or millions (16.8 million). It cannot tell whether a real number was
used for the wrong thing.
"""
from __future__ import annotations

import re

_NUMBER = re.compile(r"(?<![\w.])\d[\d,]*(?:\.\d+)?")
_SCALES = (1, 100, 1e-3, 1e-6)


def _values(text: str) -> list[tuple[str, float, int]]:
    out = []
    for m in _NUMBER.finditer(text):
        raw = m.group().rstrip(",")
        plain = raw.replace(",", "")
        out.append((raw, float(plain), len(plain.partition(".")[2])))
    return out


def unsupported_numbers(answer: str, evidence: str) -> list[str]:
    known = {v for _, v, _ in _values(evidence)}
    missing = []
    for raw, value, places in _values(answer):
        if value <= 10 and places == 0:
            continue  # list numbering and small counts
        tolerance = 0.5 * 10 ** -places + 1e-9
        if not any(abs(k * s - value) <= tolerance for k in known for s in _SCALES):
            if raw not in missing:
                missing.append(raw)
    return missing
