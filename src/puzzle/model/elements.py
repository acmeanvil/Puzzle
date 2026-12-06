"""Chemical elements and nuclide names, for material compositions (ADR 0112 decision 3).

A composition names an element ("Fe": natural isotopic abundances) or a nuclide ("Fe56",
"U235", a metastable state "Am242_m1", OpenMC's spelling). Nothing here imports Puzzle.
"""

from __future__ import annotations

import re

SYMBOLS = (  # noqa: SIM905 - the periodic table reads better as text
    "H He Li Be B C N O F Ne Na Mg Al Si P S Cl Ar K Ca Sc Ti V Cr Mn Fe Co Ni Cu Zn Ga Ge "
    "As Se Br Kr Rb Sr Y Zr Nb Mo Tc Ru Rh Pd Ag Cd In Sn Sb Te I Xe Cs Ba La Ce Pr Nd Pm Sm "
    "Eu Gd Tb Dy Ho Er Tm Yb Lu Hf Ta W Re Os Ir Pt Au Hg Tl Pb Bi Po At Rn Fr Ra Ac Th Pa U "
    "Np Pu Am Cm Bk Cf Es Fm Md No Lr Rf Db Sg Bh Hs Mt Ds Rg Cn Nh Fl Mc Lv Ts Og"
).split()
Z = {s: i for i, s in enumerate(SYMBOLS, 1)}

_NAME = re.compile(r"^([A-Z][a-z]?)(\d{1,3})?(_m\d)?$")


def parse(name: str) -> tuple[str, int | None, int]:
    """(element symbol, mass number or None for the element, metastable state) of a
    component's name; ValueError, in words, for anything else."""
    m = _NAME.match(name.strip())
    if not m or m.group(1) not in Z:
        raise ValueError(f"'{name}' is neither an element (Fe) nor a nuclide (Fe56, U235, "
                         f"Am242_m1)")  # fmt: skip
    symbol, mass, meta = m.group(1), m.group(2), m.group(3)
    if mass is None and meta:
        raise ValueError(f"'{name}': a metastable state needs its mass number (Am242_m1)")
    if mass is not None and int(mass) < Z[symbol]:
        raise ValueError(f"'{name}': mass number below the atomic number ({Z[symbol]})")
    return symbol, (int(mass) if mass else None), (int(meta[2:]) if meta else 0)


def is_element(name: str) -> bool:
    return parse(name)[1] is None
