"""Dosimetry cross sections from IRDFF-II (ADR 0112 decision 2, step 4).

IRDFF-II is not transported: each of its reactions is a response, sigma(E), folded with
the flux OpenMC tallies in a body (an `EnergyFunctionFilter`), giving a reaction rate per
target atom that activation foils measure. The library is one ENDF-6 file, kept as
ASCII by the installer (its one Windows-1252 byte replaced); this reads it directly,
without openmc.data: each reaction is a TAB1 record, in MF3 (a reaction) or MF10 (a
reaction to one product state).

`REACTIONS` is the list Puzzle ships (`irdff_ii.json`, made by `write_shipped` from
IRDFF-II, the IAEA's release of 2020): each reaction's number is its place there, stable, and
what a `dosimetry_reaction` feature stores. Only reactions in barns with one
interpolation law are listed; a filter takes one law.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import cache
from pathlib import Path

import numpy as np

from puzzle.model.elements import SYMBOLS

LIBRARY = "irdff-ii"
SHIPPED = Path(__file__).with_name("irdff_ii.json")
# ENDF interpolation law -> OpenMC's EnergyFunctionFilter name
LAWS = {1: "histogram", 2: "linear-linear", 3: "linear-log", 4: "log-linear", 5: "log-log"}
MT_WORDS = {
    4: "(n,n')", 5: "(n,X)", 16: "(n,2n)", 17: "(n,3n)", 18: "(n,f)", 22: "(n,nα)",
    28: "(n,np)", 37: "(n,4n)", 102: "(n,γ)", 103: "(n,p)", 104: "(n,d)", 105: "(n,t)",
    106: "(n,³He)", 107: "(n,α)", 108: "(n,2α)", 111: "(n,2p)", 101: "(n,absorption)",
    152: "(n,5n)", 153: "(n,6n)", 205: "(n,Xt)", 207: "(n,Xα)", 800: "(n,α0)", 801: "(n,α1)",
}  # fmt: skip
NOT_RATES = {1, 2, 3, 444, 901}  # totals, elastic, damage energy (eV b): not a foil's rate


class DosimetryError(RuntimeError):
    """A dosimetry reaction that can't be read, said in words."""


@dataclass(frozen=True)
class Table:
    """sigma(E): energies (eV), cross sections (b), ENDF interpolation regions."""

    energy: np.ndarray
    sigma: np.ndarray
    breakpoints: tuple[int, ...]
    laws: tuple[int, ...]

    def __call__(self, e) -> np.ndarray:
        """sigma at e (eV), each region by its law; 0 outside the table."""
        e = np.atleast_1d(np.asarray(e, float))
        out = np.zeros_like(e)
        start = 0
        for stop, law in zip(self.breakpoints, self.laws, strict=True):
            x, y = self.energy[start:stop], self.sigma[start:stop]
            inside = (e >= x[0]) & (e <= x[-1])
            out[inside] = _interpolate(e[inside], x, y, law)
            start = stop - 1
        return out

    def for_filter(self) -> tuple[list[float], list[float], str]:
        """(energies, values, law) for OpenMC's EnergyFunctionFilter: one law, and each
        repeated energy (an ENDF step) moved up one part in 1e9, keeping the step:
        OpenMC 0.15.3 crashes without a message on a repeated energy (step 0)."""
        if len(set(self.laws)) != 1:
            raise DosimetryError("the reaction's table mixes interpolation laws")
        x = self.energy.astype(float).copy()
        for i in range(1, len(x)):
            if x[i] <= x[i - 1]:
                x[i] = x[i - 1] * (1 + 1e-9)
        return x.tolist(), self.sigma.astype(float).tolist(), LAWS[self.laws[0]]


def _interpolate(e, x, y, law):
    if law == 1:
        return y[np.clip(np.searchsorted(x, e, side="right") - 1, 0, len(y) - 1)]
    # ENDF laws: 2 linear, 3 y linear in ln x, 4 ln y linear in x, 5 ln y in ln x
    xs, es = (np.log(x), np.log(e)) if law in (3, 5) else (x, e)
    if law in (4, 5):
        with np.errstate(divide="ignore", invalid="ignore"):
            return np.nan_to_num(np.exp(np.interp(es, xs, np.log(y))))
    return np.interp(es, xs, y)


def _number(text: str) -> float:
    """An ENDF float: "1.234567+6", "-2.5-11", "1.30270+ 4", " 1.0E+06", or blank for 0."""
    t = text.strip().replace(" ", "")
    if not t:
        return 0.0
    try:
        return float(t)
    except ValueError:
        m = re.fullmatch(r"([+-]?[\d.]+)([+-]\d+)", t)
        if not m:
            raise DosimetryError(f"'{text}' isn't an ENDF number") from None
        return float(f"{m.group(1)}e{m.group(2)}")


def _fields(line: str) -> list[str]:
    return [line[i : i + 11] for i in range(0, 66, 11)]


def _tab1(lines: list[str], at: int) -> tuple[tuple, Table, int]:
    """The TAB1 record starting at line `at`: (C1, C2, L1, L2), its table, the next line."""
    head = _fields(lines[at])
    c1, c2 = _number(head[0]), _number(head[1])
    l1, l2, nr, n_points = (int(_number(f)) for f in head[2:6])
    at += 1

    def read(count: int) -> list[float]:  # ENDF's layout: six fields a line, blank is 0
        nonlocal at
        lines_used = -(-count // 6)
        got = [_number(f) for line in lines[at : at + lines_used] for f in _fields(line)]
        at += lines_used
        return got[:count]

    ints = [int(v) for v in read(2 * nr)]
    pairs = np.array(read(2 * n_points)).reshape(-1, 2)
    table = Table(pairs[:, 0], pairs[:, 1], tuple(ints[0::2]), tuple(ints[1::2]))
    return (c1, c2, l1, l2), table, at


def _sections(path: Path, only: tuple[int, int, int] | None = None) -> dict:
    """Each (MAT, MF, MT) section's lines, MF3 and MF10 (or the one section `only`)."""
    out: dict[tuple[int, int, int], list[str]] = {}
    with open(path, encoding="ascii", errors="replace") as f:
        for line in f:
            if len(line) < 75:
                continue
            try:
                mat, mf, mt = int(line[66:70]), int(line[70:72]), int(line[72:75])
            except ValueError:
                continue
            if mf in (3, 10) and mt > 0 and mat > 0 and (only is None or only == (mat, mf, mt)):
                out.setdefault((mat, mf, mt), []).append(line)
    return out


def _nuclide(za: int, state: int = 0) -> str:
    z, a = divmod(int(za), 1000)
    name = f"{SYMBOLS[z - 1]}-{a or 'nat'}" if 0 < z <= len(SYMBOLS) else f"ZA {za}"
    return name + ("m" if state else "")  # a product's level (Ag-110m is level 2): "m"


def _label(za: int, target_state: int, mt: int, product: tuple[int, int] | None) -> str:
    words = MT_WORDS.get(mt, f"MT {mt}")
    text = f"{_nuclide(za, target_state)}{words}"
    if product is not None:
        izap, lfs = product
        text += _nuclide(izap, lfs) if izap > 0 else f" (state {lfs})"
    return text


def index(path: Path) -> list[dict]:
    """Every reaction in the file Puzzle can tally: MF3 and each MF10 product state in
    barns with one interpolation law, in file order."""
    out = []
    for (mat, mf, mt), lines in _sections(Path(path)).items():
        if mt in NOT_RATES:
            continue
        head = _fields(lines[0])
        za, lis, count = int(_number(head[0])), int(_number(head[2])), int(_number(head[4]))
        at, parts = 1, []
        for k in range(count if mf == 10 else 1):
            (_, _, izap, lfs), table, at = _tab1(lines, at)
            product = (int(izap), int(lfs)) if mf == 10 else None
            if len(set(table.laws)) == 1:
                parts.append((k, product))
        for k, product in parts:
            out.append({"mat": mat, "mf": mf, "mt": mt, "sub": k, "za": za,
                        "label": _label(za, lis if mf == 10 else 0, mt, product)})  # fmt: skip
    return out


@cache
def reactions() -> list[dict]:
    """The shipped list: each {"n", "label", "mat", "mf", "mt", "sub", "za"}, n from 1."""
    return json.loads(SHIPPED.read_text(encoding="utf-8"))["reactions"]


def choices() -> list[tuple[str, float]]:
    """(label, number) for the feature's reaction box."""
    return [(r["label"], float(r["n"])) for r in reactions()]


def by_number(n: int) -> dict:
    for r in reactions():
        if r["n"] == int(n):
            return r
    raise DosimetryError(f"no IRDFF-II reaction number {n} (1 to {len(reactions())})")


def table(path: Path, reaction: dict) -> Table:
    """The reaction's sigma(E) from the installed file."""
    key = (reaction["mat"], reaction["mf"], reaction["mt"])
    lines = _sections(Path(path), key).get(key)
    if not lines:
        raise DosimetryError(f"{reaction['label']} isn't in {Path(path).name} (MAT "
                             f"{key[0]}, MF{key[1]}, MT {key[2]})")  # fmt: skip
    at = 1
    for _ in range(reaction["sub"] + 1):
        _, found, at = _tab1(lines, at)
    return found


def write_shipped(path: Path, dest: Path = SHIPPED) -> int:
    """The shipped list from an installed IRDFF-II file (run once per release)."""
    found = index(path)
    labels = [r["label"] for r in found]
    if len(set(labels)) != len(labels):
        raise DosimetryError("two reactions share a label")
    rows = [{"n": i, **r} for i, r in enumerate(found, 1)]
    lines = ",\n".join(json.dumps(r, ensure_ascii=False) for r in rows)
    dest.write_text(
        f'{{"library": "IRDFF-II (IAEA, 2020)", "reactions": [\n{lines}\n]}}\n', encoding="utf-8"
    )  # one reaction a line
    return len(rows)
