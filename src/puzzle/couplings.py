"""A component's couplings in words (ADR 0111): which of its physics are solved together
in one run, what passes between them, and which solvers do it. The Couplings form, the
tree's Couplings folder and the schematic's coupling wires all read this; no Qt here.

A coupling joins two physics (`schema.COUPLED_PHYSICS`, the one that drives first); it
is set by one Edit of the component's `couplings`, and the physics it needs are added in
the same batch when the component lacks them.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import get_args

from puzzle.model.schema import COUPLED_PHYSICS, Component, Coupling

# What each coupling does, in the user's words.
TEXT = {
    "thermal_expansion": "The temperature expands the material (α ΔT): thermal stress "
    "from a temperature solved in the same run",
    "temperature_dependent_elasticity": "The temperature changes the stiffness: Young's "
    "modulus and Poisson's ratio from the material's temperature tables, at the temperature "
    "solved in the same run",
    "joule_heating": "The current heats the conductor it flows through (σ |∇V|²)",
    "electromagnetic_force": "The magnetic field's Lorentz force loads the structure",
    "non_isothermal_flow": "The flow carries heat, and the temperature changes the flow",
    "poroelasticity": "The pore pressure pushes on the skeleton, and the skeleton's "
    "squeezing drives the fluid (Biot): consolidation, the settlement of a wet soil",
    "fluid_structure_interaction": "The flow's pressure and friction load the structure, "
    "and the structure's motion moves the fluid's boundary with it",
    "neutronics_feedback": "The neutrons and photons heat the bodies, and the bodies' "
    "temperature goes back into the transport (Doppler broadening): solved until both agree",
}
# The field that passes from the first physics to the second: a coupling wire's colour.
CARRIES = {
    "thermal_expansion": "temperature",
    "temperature_dependent_elasticity": "temperature",
    "joule_heating": "joule_heat",
    "electromagnetic_force": "lorentz_force_density",
    "non_isothermal_flow": "velocity",
    "poroelasticity": "pore_pressure",
    "fluid_structure_interaction": "pressure",
    "neutronics_feedback": "nuclear_heating",
}


@dataclass
class Option:
    name: str  # the coupling's key, "thermal_expansion"
    label: str  # "Thermal expansion"
    text: str  # what it does
    joins: tuple[str, str]  # the two physics, the driving one first
    chosen: bool = False
    missing: list[str] = field(default_factory=list)  # physics the component lacks
    solvers: list[str] = field(default_factory=list)  # solver keys that solve it together

    @property
    def possible(self) -> bool:
        return bool(self.solvers)


def _words(key: str) -> str:
    from puzzle.labels import label

    return label(key)


def solvers_for(name: str) -> list[str]:
    """The solvers whose capability matrix claims the coupling, in the registry's order."""
    from puzzle.adapters import available_adapters

    return [key for key, adapter in available_adapters().items()
            if name in adapter.capabilities.couplings]  # fmt: skip


def options(component: Component) -> list[Option]:
    """Every coupling, as the form lists it: chosen or not, the physics it would add,
    the solvers that solve it together (none: a transfer is the only way)."""
    present = {p.type for p in component.physics}
    out = []
    for name in get_args(Coupling):
        joins = COUPLED_PHYSICS[name]
        out.append(Option(name, _words(name), TEXT[name], joins,
                          chosen=name in component.couplings,
                          missing=[p for p in joins if p not in present],
                          solvers=solvers_for(name)))  # fmt: skip
    return out


def joining(first: str, second: str) -> list[str]:
    """Every coupling joining two physics, either way round (heat and structure have two:
    thermal expansion, temperature-dependent elasticity)."""
    return [name for name, joins in COUPLED_PHYSICS.items() if {first, second} == set(joins)]


def between(first: str, second: str) -> str | None:
    """The first coupling joining two physics, either way round; None when none does."""
    return next(iter(joining(first, second)), None)


def commands(component: Component, chosen: list[str]) -> list[dict]:
    """One batch making `chosen` the component's couplings: the physics a new one needs
    added first (with no features), then the list set. Empty when nothing changes."""
    chosen = [c for c in get_args(Coupling) if c in chosen]  # the form's order
    present = [p.type for p in component.physics]
    cmds: list[dict] = []
    ops: list[dict] = []
    for name in chosen:
        for physics in COUPLED_PHYSICS[name]:
            if physics not in present:
                present.append(physics)
                ops.append({"op": "append", "path": "physics", "value": {"type": physics}})
    if chosen != list(component.couplings):
        ops.append({"op": "set", "path": "couplings", "value": chosen})
    if ops:
        cmds.append({"command": "edit", "object": str(component.id), "ops": ops})
    return cmds


def describe(component: Component, name: str) -> dict[str, str]:
    """A coupling's Properties rows, readable names only."""
    from puzzle.labels import solver_label

    first, second = COUPLED_PHYSICS[name]
    solvers = solvers_for(name)
    present = {p.type for p in component.physics}
    missing = [_words(p) for p in (first, second) if p not in present]
    rows = {
        "Coupling": _words(name),
        "Joins": f"{_words(first)} → {_words(second)}",
        "What it does": TEXT[name],
        "Solved together by": ", ".join(solver_label(s) for s in solvers)
        or "no solver yet: pass the field on with a transfer",
        "Change": "Model → Physics and loads → Couplings…",
    }
    if missing:
        rows["Missing"] = f"{' and '.join(missing)}: add it, or the study is refused"
    return rows
