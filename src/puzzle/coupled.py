"""Coupled studies (ADR 0111, MultiApps): two studies, each on its own component and
mesh, solved together, fields crossing between them each iteration until both agree.

The first study leads: running either runs the lead (`solve._study_run`), which writes
the other's input first (`Side`, `partner` its folder), then its own with what crosses,
and runs both as one job (MOOSE: the lead the main application, the other a
sub-application, a fixed-point iteration per solve). Each study keeps its own results,
stored under its own run key, which covers the pair (`graph.run_hashes`).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from puzzle.model.schema import CoupledStudy, Exchange, Project, Study

PARTNER = "partner"  # the other study's input folder, inside the lead's


@dataclass(frozen=True)
class Side:
    """One study's part in a coupled study, for its adapter's writer: what it hands on
    (`gives`) and takes (`takes`), each exchange by its index in the coupled study (so
    both inputs name it alike), and for the lead the other study's input folder."""

    coupled: CoupledStudy
    study: Study
    lead: bool
    gives: list[tuple[int, Exchange]] = field(default_factory=list)
    takes: list[tuple[int, Exchange]] = field(default_factory=list)
    partner: Path | None = None  # the lead's: the other study's written input folder

    def selections(self) -> list[str]:
        """Its faces the exchanges use."""
        return list(dict.fromkeys([e.selection for _, e in self.gives]
                                  + [e.target_selection for _, e in self.takes]))  # fmt: skip


def of(project: Project, study_id) -> CoupledStudy | None:
    """The coupled study a study is in, if any."""
    found = project.coupled_with(study_id)
    return found[0] if found else None


def side(coupled: CoupledStudy, study: Study, partner: Path | None = None) -> Side:
    indexed = list(enumerate(coupled.exchanges, start=1))
    return Side(
        coupled,
        study,
        lead=coupled.studies[0] == study.id,
        gives=[(k, e) for k, e in indexed if e.source == study.id],
        takes=[(k, e) for k, e in indexed if e.target == study.id],
        partner=partner,
    )


def partner_of(coupled: CoupledStudy, study_id):
    return next(s for s in coupled.studies if s != study_id)


def _effusivity(project: Project, study: Study, steady: bool) -> float:
    """The least k sqrt(rho c) (k alone for a steady study) among the study's materials:
    how strongly its side holds the joint's temperature."""
    from puzzle.model.schema import Component, Material

    comp = project.get(study.component, Component)
    out = []
    for a in comp.materials:
        p = {k: q.to_si() for k, q in project.get(a.material, Material).properties.items()}
        k = p.get("thermal_conductivity", 0.0)
        out.append(
            k if steady else (k * p.get("density", 1.0) * p.get("specific_heat", 1.0)) ** 0.5
        )
    return min(out, default=0.0)


def heat_joint(project: Project, first: Study, first_face: str, second: Study,
               second_face: str, name: str = "") -> dict:  # fmt: skip
    """A coupled study's data for heat across a joint between two studies' faces: one side
    takes the other's temperature, the other the heat crossing. The side taking the
    temperature is the less effusive (k sqrt(rho c); k when steady): in time a pass then
    shrinks the mismatch by the ratio of the two, where the other way round it would grow.
    Steady, the ratio is of how stiffly each side holds the joint, which its other
    conditions decide as much as k (a cooled side holds it harder): the coupled study's
    relaxation (0.5) covers either way round up to three times."""
    steady = all(s.type == "stationary" for s in first.solve_steps())
    held, giving = (first, second)
    held_face, giving_face = first_face, second_face
    if _effusivity(project, first, steady) > _effusivity(project, second, steady):
        held, giving, held_face, giving_face = second, first, second_face, first_face
    exchanges = [
        Exchange(source=giving.id, target=held.id, field="temperature", selection=giving_face,
                 target_selection=held_face),
        Exchange(source=held.id, target=giving.id, field="heat_flux", selection=held_face,
                 target_selection=giving_face),
    ]  # fmt: skip
    return {
        "name": name or f"{first.name} with {second.name}",
        "studies": [str(first.id), str(second.id)],
        "exchanges": [e.model_dump(mode="json") for e in exchanges],
    }


def solves(project: Project, study: Study) -> set[str]:
    """The physics a study's (first) solve step solves: its own list, else its component's."""
    from puzzle.model.schema import Component

    steps = study.solve_steps()
    if steps and steps[0].physics:
        return set(steps[0].physics)
    comp = project.objects.get(study.component)
    return {ph.type for ph in comp.physics} if isinstance(comp, Component) else set()


HEAT, STRUCTURE = {"heat_transfer"}, {"solid_mechanics"}


def is_thermal_stress(project: Project, first: Study, second: Study) -> bool:
    """One study solves heat alone and the other the structure alone."""
    return sorted(map(frozenset, (solves(project, first), solves(project, second))),
                  key=sorted) == sorted(map(frozenset, (HEAT, STRUCTURE)), key=sorted)  # fmt: skip


def thermal_stress(project: Project, first: Study, second: Study, name: str = "") -> dict:
    """A coupled study's data for a heat study and a structure study on the same bodies
    (their components alike, or one component solved a physics per study): the structure
    takes the heat's temperature through each of its bodies the heat study also has
    (thermal expansion), and the heat takes the structure's pressure on each contact
    whose conductance follows it (`conductance_per_pressure`). The heat study leads, so
    the relaxation is on its temperature, as in a heat joint."""
    from puzzle.model.schema import Component

    heat, solid = (first, second) if solves(project, first) == HEAT else (second, first)
    hc, sc = project.get(heat.component, Component), project.get(solid.component, Component)
    theirs = set(project.selection_names(hc))
    exchanges = [
        Exchange(source=heat.id, target=solid.id, field="body_temperature",
                 selection=body, target_selection=body)
        for body in dict.fromkeys(a.selection for a in sc.materials)
        if body in theirs
    ]  # fmt: skip
    pressed = {c.source for c in sc.contacts}
    exchanges += [
        Exchange(source=solid.id, target=heat.id, field="contact_pressure",
                 selection=c.source, target_selection=c.source)
        for c in hc.contacts
        if c.conductance_per_pressure is not None and c.source in pressed
    ]  # fmt: skip
    return {
        "name": name or f"{heat.name} with {solid.name}",
        "studies": [str(heat.id), str(solid.id)],
        "exchanges": [e.model_dump(mode="json") for e in exchanges],
        # the temperature moves the pressure, so h, only a little: unrelaxed, a pass
        # shrinks the change by far more than 0.5, which relaxing at 0.5 holds it to
        # (the pressed stack with expansion: 0.52 a pass at 0.5, past 15 passes; at 1,
        # five passes to 1e-8)
        "relaxation": 1.0,
    }


def paced(project: Project, first: Study, second: Study) -> bool:
    """A heat study stepping in time with a structure study whose step is static: the
    structure is solved at each of the heat's times (quasi-static: thermal transients are
    far slower than the structure's own periods), so the two step types differ."""
    if not is_thermal_stress(project, first, second):
        return False
    heat, solid = (first, second) if solves(project, first) == HEAT else (second, first)
    h, s = heat.solve_steps(), solid.solve_steps()
    return bool(h and s) and h[0].type == "transient" and s[0].type == "stationary"


def make(project: Project, first: Study, first_face: str, second: Study, second_face: str,
         name: str = "") -> dict:  # fmt: skip
    """The coupled study two studies make: a heat study and a structure study coupled
    through their bodies (`thermal_stress`, faces unused), else heat across a joint
    between the faces given (`heat_joint`)."""
    if is_thermal_stress(project, first, second):
        return thermal_stress(project, first, second, name)
    return heat_joint(project, first, first_face, second, second_face, name)


def check(project: Project, coupled: CoupledStudy, capabilities: dict) -> list[str]:
    """Whether the pair can be solved together: one solver that exchanges what crosses
    (`capabilities`: solver name -> Capabilities), one solve step each, of one type, at
    one time step (or a static structure `paced` by a transient heat study); no sweeps or
    shoot-outs (each point or solver would be a pair)."""
    studies = [project.get(s, Study) for s in coupled.studies]
    name = f"coupled study '{coupled.name}'"
    out = []
    solvers = {s.solver for s in studies}
    if len(solvers) > 1:
        out.append(f"{name}: its studies run on {', '.join(sorted(solvers))}; one solver "
                   "solves both")  # fmt: skip
    for s in studies:
        caps = capabilities.get(s.solver)
        wanted = {e.field for e in coupled.exchanges}
        if caps is None or not wanted <= caps.exchanges:
            out.append(f"{name}: {s.solver} doesn't pass {', '.join(sorted(wanted))} between "
                       "studies; MOOSE does (temperature and heat flux across a joint, a "
                       "body's temperature and a contact's pressure between heat and the "
                       "structure)")  # fmt: skip
        if s.sweeps() or s.shootout is not None:
            out.append(f"{name}: study '{s.name}' is swept or a shoot-out; a coupled study "
                       "solves one pair")  # fmt: skip
        if len(s.solve_steps()) != 1:
            out.append(f"{name}: study '{s.name}' has {len(s.solve_steps())} solve steps; "
                       "each coupled study has one")  # fmt: skip
    steps = [s.solve_steps()[0] for s in studies if len(s.solve_steps()) == 1]
    if len(steps) == 2:
        a, b = steps
        if paced(project, *studies):
            pass  # a static structure solved at each of a transient heat study's times
        elif a.type != b.type:
            out.append(f"{name}: one study is {a.type}, the other {b.type}; both step alike")
        elif a.type == "transient":
            from puzzle.adapters.common import time_settings

            if time_settings(a)[:2] != time_settings(b)[:2]:
                out.append(f"{name}: its studies' time steps and end times differ; they "
                           "march together")  # fmt: skip
        elif a.type != "stationary":
            out.append(f"{name}: {a.type} steps aren't solved together; steady or transient")
    return out
