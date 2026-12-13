"""Cracks as one edit and their results per front (ADR 0111): what MCP `crack_add` /
`crack_results` and the GUI's Model → Cracks share, so both make the same crack and
read the same numbers."""

from __future__ import annotations

from typing import Any

from puzzle.errors import PuzzleError
from puzzle.model.schema import Component, Crack

COLUMNS = ("K_I", "K_II", "K_III", "G", "G_outer")


def made(comp: Component, values: dict[str, Any]) -> Crack:
    """A crack from its fields (lengths as Quantities or SI numbers), or `PuzzleError`
    code `invalid` in words: a part it isn't in, a zero normal, an axis along it."""
    from pydantic import ValidationError

    if values.get("part") not in [p.name for p in comp.parts]:
        raise PuzzleError(f"{comp.name} has no part '{values.get('part')}'", code="not_found")
    try:
        return Crack(**values)
    except ValidationError as e:
        reasons = "; ".join(err["msg"].removeprefix("Value error, ") for err in e.errors())
        raise PuzzleError(f"not a crack: {reasons}", code="invalid") from e


def set_ops(comp: Component, crack: Crack | None = None, *, replacing: str | None = None,
            removing: str | None = None) -> list[dict]:  # fmt: skip
    """The one edit op setting the component's cracks: `crack` added, or in place of the
    one named `replacing` (or of its own name), or the one named `removing` taken away."""
    gone = {n for n in (replacing, removing) if n}
    if crack is not None:
        gone.add(crack.name)
    if removing and removing not in [c.name for c in comp.cracks]:
        raise PuzzleError(f"{comp.name} has no crack '{removing}'", code="not_found")
    kept, placed = [], False
    for c in comp.cracks:
        if c.name in gone:
            if crack is not None and not placed:  # an edited crack keeps its place (its
                kept.append(crack)  # number in the results follows the order)
                placed = True
            continue
        kept.append(c)
    if crack is not None and not placed:
        kept.append(crack)
    return [{"op": "set", "path": "cracks", "value": [c.model_dump(mode="json") for c in kept]}]


def fronts(names: list[str], results, crack: str | None = None,
           points: bool = False) -> list[dict]:  # fmt: skip
    """Per crack and front of a run's `crack_front` field: its points, and each column's
    mean, least and greatest (SI: Pa·√m, J/m²); `points` adds every point along it.
    `names` are the component's cracks in order (the field numbers them from 1)."""
    import numpy as np

    f = results.last("crack_front")
    if f is None:
        raise PuzzleError("this run has no crack results", code="not_found")
    cols = {c: np.asarray(f.values[:, i]) for i, c in enumerate(f.components)}
    out = []
    for k in sorted(set(cols["crack"].astype(int))):
        label = names[k - 1] if k - 1 < len(names) else str(k)
        if crack is not None and crack != label:
            continue
        for front in sorted(set(cols["front"][cols["crack"] == k].astype(int))):
            mine = (cols["crack"] == k) & (cols["front"] == front)
            entry: dict[str, Any] = {"crack": label, "front": int(front),
                                     "points": int(mine.sum())}  # fmt: skip
            for c in COLUMNS:
                v = cols[c][mine]
                entry[c] = {"mean": float(v.mean()), "min": float(v.min()),
                            "max": float(v.max())}  # fmt: skip
            if points:
                order = np.flatnonzero(mine)[np.argsort(cols["s"][mine], kind="stable")]
                entry["along"] = [{c: float(cols[c][i]) for c in f.components
                                   if c not in ("crack", "front")} for i in order]  # fmt: skip
            out.append(entry)
    return out
