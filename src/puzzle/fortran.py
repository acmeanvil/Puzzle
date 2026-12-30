"""Numbers as Fortran solvers print them."""

from __future__ import annotations

import re

_NO_E = re.compile(r"([+-]?\d*\.?\d+|[+-]?\d+\.)([+-]\d{3})")


def fortran_float(text: str) -> float:
    """`text` as a float, also when a three-digit exponent has pushed out its E
    (`-4.101371-105`, Fortran's edit descriptor when the field is too narrow) or the
    exponent is marked D. ValueError when it is no number."""
    text = text.strip()
    try:
        return float(text)
    except ValueError:
        m = _NO_E.fullmatch(text)
        if m:
            return float(f"{m[1]}e{m[2]}")
        return float(text.replace("D", "E").replace("d", "e"))
