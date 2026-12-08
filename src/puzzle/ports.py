"""A component's electromagnetic ports in Palace's numbering (ADR 0111): what MCP `ports`
lists and the edits it makes. No Qt here.

Lumped, wave and Floquet ports are numbered together, 1, 2, ..., in the order of the
electromagnetic-waves physics' features: the numbers the S-parameters ("2-1"), the
Touchstone file's columns and the view's "Port n" labels use (`post.symbols`).
"""

from __future__ import annotations

from typing import Any

from puzzle.errors import PuzzleError
from puzzle.model import catalog
from puzzle.model.schema import Component, Quantity

PHYSICS = "electromagnetic_waves"
KINDS = ("lumped_port", "wave_port", "floquet_port")


def _physics_index(component: Component) -> int | None:
    return next((i for i, p in enumerate(component.physics) if p.type == PHYSICS), None)


def listed(component: Component) -> list[dict[str, Any]]:
    """Each port: its number, kind, selection, whether it is excited, and its values as
    typed ({"value", "unit"})."""
    from puzzle.labels import label

    i = _physics_index(component)
    if i is None:
        return []
    out = []
    for f in component.physics[i].features:
        if f.type not in KINDS:
            continue
        excited = f.values.get("excited")
        out.append({
            "number": len(out) + 1,
            "type": f.type,
            "kind": label(f.type),
            "selection": f.selection,
            "excited": bool(excited and excited.value),
            "values": {k: {"value": q.value, "unit": q.unit} for k, q in f.values.items()},
        })  # fmt: skip
    return out


def _quantity(name: str, given: Any, default: tuple[float, str]) -> Quantity:
    if isinstance(given, dict):
        if "value" not in given:
            raise PuzzleError(f"{name}: give {{'value': ..., 'unit': ...}}", code="invalid")
        return Quantity(value=float(given["value"]), unit=str(given.get("unit", default[1])))
    if isinstance(given, bool):
        return Quantity(value=1.0 if given else 0.0, unit=default[1])
    try:
        return Quantity(value=float(given), unit=default[1])
    except (TypeError, ValueError):
        raise PuzzleError(f"{name}: a number, not {given!r}", code="invalid") from None


def add_ops(component: Component, added: list[dict[str, Any]]) -> list[dict]:
    """The edit ops adding ports, each {type, selection, values}: the catalog's defaults
    with `values` over them (a bare number is in the catalog's unit; `excited` may be
    true/false). The physics is added with them when the component lacks it."""
    features = []
    for port in added:
        if not isinstance(port, dict) or "selection" not in port:
            raise PuzzleError("each port to add is {type, selection, values}", code="invalid")
        features.append(_feature(port.get("type", "lumped_port"), port["selection"],
                                 port.get("values")))  # fmt: skip
    if not features:
        return []
    i = _physics_index(component)
    if i is None:
        return [{"op": "append", "path": "physics",
                 "value": {"type": PHYSICS, "features": features}}]  # fmt: skip
    return [{"op": "append", "path": f"physics.{i}.features", "value": f} for f in features]


def _feature(kind: str, selection: str, values: dict[str, Any] | None) -> dict:
    if kind not in KINDS:
        raise PuzzleError(f"a port is one of {', '.join(KINDS)}, not {kind!r}", code="invalid")
    spec = catalog.spec(PHYSICS, kind)
    assert spec is not None
    values = dict(values or {})
    unknown = sorted(set(values) - set(spec.values))
    if unknown:
        raise PuzzleError(f"{kind} has no value {', '.join(unknown)}; its values are "
                          f"{', '.join(spec.values)}", code="invalid")  # fmt: skip
    feature = spec.feature(selection)
    feature.values.update({k: _quantity(k, v, spec.values[k]) for k, v in values.items()})
    return feature.model_dump(mode="json", exclude_defaults=True)


def remove_ops(component: Component, numbers: list[int]) -> list[dict]:
    """The edit ops removing ports by number, the highest first so the paths hold."""
    i = _physics_index(component)
    where = []
    if i is not None:
        where = [j for j, f in enumerate(component.physics[i].features) if f.type in KINDS]
    bad = [n for n in numbers if not 1 <= n <= len(where)]
    if bad:
        raise PuzzleError(f"{component.name} has ports 1 to {len(where)}, not "
                          f"{', '.join(map(str, bad))}", code="not_found")  # fmt: skip
    return [{"op": "remove", "path": f"physics.{i}.features.{where[n - 1]}"}
            for n in sorted(set(numbers), reverse=True)]  # fmt: skip
