"""Material groups (ADR 0020, amended 2026-12-25 for ADR 0091 item 3).

Every library and project material carries a group in `info["group"]` (and a type in
`info["type"]`): "Carbon Steel", "Stainless Steel", "Aluminum", "Gas". The checks that
follow a material's kind read it: Shigley's endurance estimate for steels
(`fatigue_tool.is_steel`), a weld's code by its base metals
(`weld_strength.base_metals`), a member's code (`frames.design.code_for`). A material
filed under no group (a project made before groups were asked for, a material an agent
made) is told by its name instead, by the rules here, and is the problem
`material_group` until it is given one.

The rules are kept narrow: a name says a kind only when a word in it does ("stainless",
"aluminium", "ASTM A193"); an alloy number alone ("7075") says nothing, since it could
be several metals'.
"""

from __future__ import annotations

import re

# (pattern, type, group), first match wins: the narrower kinds of steel before steel.
RULES: list[tuple[str, str, str]] = [
    (
        r"\bfiller\b|\belectrode\b|^E(?:\d{2,3}XX|\d{2}T-\d|\d{3,4}L?)\b|^ER\d",
        "Metal",
        "Filler metal",
    ),
    (
        r"\bA193\b|\bA320\b|\bA307\b|\bA449\b|\bA354\b|\bF3125\b|\bA325\b|\bA490\b|\bJ429\b"
        r"|\b898-1\b|\bF1554\b|\bF593\b|\bfastener",
        "Metal",
        "Fastener",
    ),
    (r"electrical steel|silicon steel", "Metal", "Electrical Steel"),
    (r"eurofer|reduced.activation|\bF82H\b", "Metal", "Reduced-activation Steel"),
    (r"stainless|duplex|austenitic|\bAISI 3\d\d|\b(?:304|316)L?\b", "Metal", "Stainless Steel"),
    # names that say a kind the checks below would misfile: no group from the name
    (r"tool steel|maraging|\bH13\b|\bD2 steel\b", "", ""),
    (r"low.alloy|chromoly|\b4140\b|\b4340\b", "Metal", "Low Alloy Steel"),
    (
        r"\bsteel\b|\bA(?:36|992|572|500|53|588|514|516)\b|\bS(?:235|275|355|460)\b",
        "Metal",
        "Carbon Steel",
    ),
    (r"cast iron|ductile iron|gr[ae]y iron", "Metal", "Cast Iron"),
    # before aluminium: aluminium bronze is a copper alloy, aluminium oxide a ceramic
    (r"copper|brass|bronze", "Metal", "Copper"),
    (r"glass|alumina|\boxide\b|zirconia|silicon carbide|ceramic", "Ceramic", "Ceramic"),
    (r"alumin(?:i)?um|\bAA ?\d{4}\b|\bAl[- ]?\d{4}\b", "Metal", "Aluminum"),
    (r"titanium|\bTi-?6Al", "Metal", "Titanium"),
    (r"nickel|inconel|hastelloy|monel", "Metal", "Nickel"),
    (r"magnesium", "Metal", "Magnesium"),
    (r"vacuum|\bvoid\b", "Void", "Void"),
    (r"molten salt|\bflibe\b|\bflinak\b", "Fluid", "Molten Salt"),
    (r"\bwater\b|\boil\b|glycol", "Fluid", "Liquid"),
    (
        r"\bair\b|helium|nitrogen|argon|\bneon\b|hydrogen|oxygen|carbon dioxide|\bgas\b|steam",
        "Fluid",
        "Gas",
    ),
    (r"rubber|elastomer|silicone|neoprene|\bEPDM\b", "Polymer", "Elastomer"),
    (
        r"\bPTFE\b|nylon|polyethylene|polypropylene|\bABS\b|\bPEEK\b|\bPVC\b|polycarbonate"
        r"|acetal|\bPOM\b",
        "Polymer",
        "Plastic, Unfilled",
    ),
    (r"concrete", "Ceramic", "Concrete"),
]
_COMPILED = [(re.compile(p, re.IGNORECASE), t, g) for p, t, g in RULES]


def from_name(name: str) -> tuple[str, str] | None:
    """(type, group) a material's name says, or None when it says none."""
    for pattern, typ, group in _COMPILED:
        if pattern.search(name or ""):
            return (typ, group) if group else None
    return None


def own_group(material) -> str:
    """The group the material is filed under ("" for none), a Material or an entry."""
    info = material.get("info") if isinstance(material, dict) else getattr(material, "info", None)
    return (info or {}).get("group", "") or ""


def group_of(material) -> str:
    """The group the checks read: the material's own, else the one its name says, else
    "" (unknown kind)."""
    group = own_group(material)
    if group:
        return group
    name = material.get("name", "") if isinstance(material, dict) else material.name
    found = from_name(name or "")
    return found[1] if found else ""


def filled(entry: dict) -> dict:
    """A library entry with its type and group filled from its name where it has none
    (an import), left as it was where it has one or its name says nothing."""
    if own_group(entry) or entry.get("parent") or entry.get("removed"):
        return entry  # a variant takes its family's
    found = from_name(entry.get("name", ""))
    if found is None:
        return entry
    info = dict(entry.get("info") or {})
    info.setdefault("type", found[0])
    info["group"] = found[1]
    return {**entry, "info": info}


def known(project=None) -> dict[str, str]:
    """Every group in the library (and the project's materials), with its type: what
    the builder offers in its Group dropdown."""
    from puzzle.materials import _library

    out: dict[str, str] = {}
    for e in _library().values():
        info = e.get("info") or {}
        if info.get("group"):
            out.setdefault(info["group"], info.get("type") or "Other")
    if project is not None:
        from puzzle.model.schema import Material

        for m in project.of_type(Material):
            if m.info.get("group"):
                out.setdefault(m.info["group"], m.info.get("type") or "Other")
    for _, typ, group in RULES:
        out.setdefault(group, typ)
    return dict(sorted(out.items(), key=lambda kv: kv[0].lower()))


def type_for(group: str, project=None) -> str:
    """The type a group is filed under: the library's, else the rules', else what the
    group's own name says, else "Other"."""
    groups = known(project)
    if group in groups:
        return groups[group]
    found = from_name(group)
    return found[0] if found else "Other"


def problems(project) -> list:
    """`material_group` for each project material filed under no group: a warning (runs
    go ahead), saying what its name makes the checks take it for."""
    from puzzle.errors import Problem
    from puzzle.model.schema import Material

    out = []
    for m in project.of_type(Material):
        if own_group(m):
            continue
        found = from_name(m.name)
        said = (f"the checks take it for {found[1]} from its name" if found
                else "the checks that follow a material's kind can't tell what it is")  # fmt: skip
        out.append(Problem("material_group", m.name, f"material '{m.name}' has no group: "
                           f"{said}; give it one (Materials → Set group…)",
                           {"inferred": found[1] if found else None}))  # fmt: skip
    return out
