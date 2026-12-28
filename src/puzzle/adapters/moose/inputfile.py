"""MOOSE's input (ADR 0111 step 2): `job.i` in its block format, `mesh.msh` (Gmsh, its
groups named G1, G2, ... so blocks and side sets have safe names) and `run.sh`.

One physics per input so far, as the single-physics adapters: static structural (small
strain, or finite strain under large deflection), steady and transient heat. Everything
SI. Stresses are projected in each element by MOOSE, written element by element
(`STRESS_FILE`) and averaged at the nodes by the reader; reactions saved from the
stress divergence's residual (`save_in`), as CalculiX's RF: the force the supports put
on the body. A study with frictional contact is written in mm, MPa and N instead, heat
and currents included (`Units`). Step 6: plasticity on MOOSE's classic system
(`ComputeMultipleInelasticStress`, incremental strain, its AD form), Neo-Hookean rubber
on its Lagrangian one (`new_system`, `cauchy_stress`), the loads of a nonlinear static
step ramped by t over (0, 1] (`load_increments`, `_ramp`). Modal steps a solve per mode
(`_modes`); structural transients through the Dynamic action, Newmark or HHT with
Rayleigh damping (`_newmark`), forces and pressures following amplitudes (`_amplitude`).
Body loads (gravity, linear acceleration, rotation) as `BodyForce` kernels on the
loaded body's block (`_body_loads`).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from puzzle.adapters.calculix.inp import reference_temperature
from puzzle.adapters.common import (
    InputError,
    body_load,
    body_load_on_material,
    check_contacts,
    check_dynamics,
    initial_temperature,
    rayleigh,
    refuse_expansion_tables,
    surface_area,
    thermal_tables,
    time_settings,
)
from puzzle.adapters.moose import flow, fsi, levelset, multiapp, phasefield, porous
from puzzle.mesh.med import safe_names, write_med
from puzzle.mesh.mesh import Mesh
from puzzle.model.schema import Amplitude, Component, Material, Project, Study

JOB = "job"
BODY = frozenset({"gravity", "acceleration", "rotation"})  # test_body_loads.py
SOLID = frozenset({"fixed", "displacement", "force", "pressure"}) | BODY
HEAT = frozenset({"temperature", "heat_flux", "convection"})
ELECTRIC = frozenset({"electric_potential", "ground"})
FLOW = flow.FEATURES  # Navier-Stokes (flow.py)
POROUS = porous.FEATURES  # Darcy flow in a porous medium (porous.py)
PHASE = phasefield.FEATURES  # a phase field (phasefield.py)
LEVEL = levelset.FEATURES  # a level set (levelset.py)
FEATURES = SOLID | HEAT | ELECTRIC | FLOW | POROUS | PHASE | LEVEL
AMPLITUDES = frozenset({"force", "pressure"})  # in structural transients: test_dynamics.py
# Physics MOOSE solves together, and the couplings joining each pair, one of which it needs
# (ADR 0111 step 4)
PAIRS = {frozenset({"solid_mechanics", "heat_transfer"}):
         ("thermal_expansion", "temperature_dependent_elasticity"),
         frozenset({"electric_currents", "heat_transfer"}): ("joule_heating",)}  # fmt: skip
# Young's modulus and Poisson's ratio from the material's temperature tables
SOFTENING = "temperature_dependent_elasticity"
# Biot's coupling of porous flow and the structure (`porous.write(mechanical=True)`)
POROELASTIC = "poroelasticity"
ELASTIC_TABLES = ("youngs_modulus", "poissons_ratio")
# The solvers that write the rubbers MOOSE can't (`neo_hookean`'s refusal)
OTHER_RUBBERS = {"mooney_rivlin": "CalculiX, Code_Aster and FEniCSx",
                 "yeoh": "CalculiX and FEniCSx (Code_Aster with C30 = 0)",
                 "ogden": "CalculiX", "arruda_boyce": "CalculiX and FEniCSx"}  # fmt: skip
OWN = {"solid_mechanics": SOLID, "heat_transfer": HEAT, "electric_currents": ELECTRIC,
       "fluid_flow": FLOW, "porous_flow": POROUS, "phase_field": PHASE,
       "level_set": LEVEL}  # fmt: skip
SECOND = {"tet10", "hex20", "hex27", "wedge15", "pyramid13", "tri6", "quad8", "quad9"}
SCHEMES = {"backward_euler": "implicit-euler", "bdf2": "bdf2", "crank_nicolson": "crank-nicolson"}
STRESS = ("xx", "yy", "zz", "xy", "yz", "xz")
# mortar contact, its multiplier the pressure, on tet4/tet10/hex8/hex20/hex27 (ADR 0111
# step 4: test_press_fit.py, test_hertz.py, test_contact_results.py)
CONTACTS = frozenset({"bonded_conformal", "frictionless", "frictional"})
GAP_SCALE = 1.0  # m: GapFluxModelSimple's min_gap, so its conductivity / gap is h
# a face is closed where the contact pressure passes this × the stiffest E (200 Pa on
# steel): an open gap's multiplier scatters below 1 Pa
CLOSED = 1e-9
# Newton's absolute floor under large deflection and where supports are held through the
# residual (`_held_by_residual`), × E × (the model's diagonal)²: 2e-5 N on the 100 mm
# steel bar (forces of 25 kN, converged residuals 2e-10), 8e-5 N on the 200 mm elastica
# strip (a 33 N load)
NEWTON_FLOOR = 1e-14
# a modal step's shift, −this × (the fastest wave speed / the model's diagonal)²: below
# every mode, so a free body's K − σM is regular and modes come in ascending order
KICK = 1e-6  # a structural transient's first step, in time steps (`_executioner`)
MODAL_SHIFT = 1e-2
MODE_FILE = "mode_{}"  # each mode's solve's file base (`inputfile.write`'s run.sh)
STRESS_FILE = "job_stress"  # the stresses element by element (`_solid`), `job_stress.e`
# MOOSE's mortar friction holds constants sized for engineering units: steel in Pa and m
# diverged at Newton's second iteration whatever c was (as did MOOSE's own 3D frictional
# test with its moduli scaled to steel's), and converged in seven in mm and MPa. A study
# with frictional contact writes the whole model so (forces stay in N: MPa mm² = N; heat
# and currents follow, `Units`) and the reader scales back (`moose.json` "scale").
MM, MPA = 1e3, 1e-6


@dataclass(frozen=True)
class Units:
    """The units written, per SI unit: `length` per m, `stress` per Pa (1, 1 in SI;
    1e3, 1e-6 in mm and MPa). Force is stress × length², energy force × length, seconds
    and kelvins unchanged, so in mm, N and s energy is mJ, power mW, mass tonnes. Volts
    are kept, so a current is power per volt."""

    length: float = 1.0
    stress: float = 1.0

    @property
    def conductivity(self) -> float:  # W/(m K): power / (length K)
        return self.stress * self.length**2

    @property
    def flux(self) -> float:  # W/m², and W/(m² K) for film and contact conductances
        return self.stress * self.length

    @property
    def density(self) -> float:  # kg/m³: mass is force s² / length
        return self.stress / self.length**2

    @property
    def specific_heat(self) -> float:  # J/(kg K)
        return self.length**2

    @property
    def electrical_conductivity(self) -> float:  # S/m: (power / volt) / (volt length)
        return self.stress * self.length**2


SI = Units()


def _number(x: float) -> str:
    return f"{x:.12g}"


class Hit:
    """MOOSE's block format, written one block at a time."""

    def __init__(self) -> None:
        self.lines: list[str] = []
        self.depth = 0

    def section(self, name: str) -> Hit:
        self.lines.append("  " * self.depth + f"[{name}]")
        self.depth += 1
        return self

    def close(self) -> Hit:
        self.depth -= 1
        self.lines.append("  " * self.depth + "[]")
        return self

    def set(self, **values) -> Hit:
        for key, value in values.items():
            if isinstance(value, bool):
                value = "true" if value else "false"
            elif isinstance(value, float):
                value = _number(value)
            elif isinstance(value, (list, tuple)):
                value = "'" + " ".join(_number(v) if isinstance(v, float) else str(v)
                                       for v in value) + "'"  # fmt: skip
            self.lines.append("  " * self.depth + f"{key} = {value}")
        return self

    def block(self, name: str, **values) -> Hit:
        return self.section(name).set(**values).close()

    def text(self) -> str:
        return "\n".join(self.lines) + "\n"


class Input:
    """A whole input file: each top-level block written once, whichever physics adds to
    it (HIT refuses a block given twice), in the order first asked for."""

    def __init__(self) -> None:
        self.parts: dict[str, Hit] = {}

    def __getitem__(self, top: str) -> Hit:
        if top not in self.parts:
            self.parts[top] = Hit()
            self.parts[top].depth = 1
        return self.parts[top]

    def text(self) -> str:
        lines: list[str] = []
        for top, part in self.parts.items():
            lines += [f"[{top}]", *part.lines, "[]"]
        return "\n".join(lines) + "\n"


def _order(mesh: Mesh) -> str:
    solid = [b for b in mesh.blocks if b.dim == 3]
    if not solid:
        raise InputError("MOOSE is written for 3D solid meshes so far", code="unsupported")
    return "SECOND" if all(b.element in SECOND for b in solid) else "FIRST"


def _properties(m: Material) -> dict[str, float]:
    return {k: q.to_si() for k, q in m.properties.items()}


def _need(m: Material, p: dict[str, float], *keys: str) -> list[float]:
    missing = [k for k in keys if k not in p]
    if missing:
        raise InputError(f"material '{m.name}' is missing {', '.join(missing)}")
    return [p[k] for k in keys]


def write(project: Project, study: Study, mesh: Mesh, workdir: Path, step, processes: int = 1,
          coupling=None, velocity=None) -> Path:  # fmt: skip
    """`coupling`: the study's `coupled.Side` in a coupled study (`multiapp.py`);
    `velocity`: a flow study's velocity transferred to a level set (`levelset.py`)."""
    comp = project.get(study.component, Component)
    if mesh.planar:
        raise InputError("2D models aren't written for MOOSE yet", code="unsupported")
    solved = set(step.physics) or {ph.type for ph in comp.physics}
    if coupling is not None:
        multiapp.check(coupling, solved, step)
    unknown = solved - set(OWN)
    if unknown:
        raise InputError(f"MOOSE doesn't solve {', '.join(sorted(unknown))} yet",
                         code="unsupported")  # fmt: skip
    together = fsi.is_fsi(comp, solved)  # the fluid and the structure in one solve
    if together and solved != {"fluid_flow", "solid_mechanics"}:
        raise InputError("MOOSE solves fluid–structure interaction without other physics so "
                         "far", code="unsupported")  # fmt: skip
    if "fluid_flow" in solved and not together and not solved <= {"fluid_flow",
                                                                   "heat_transfer"}:  # fmt: skip
        raise InputError("MOOSE solves flow alone, with heat carried in it, or with the "
                         "structure through the fluid–structure interaction coupling",
                         code="unsupported")  # fmt: skip
    if "phase_field" in solved and solved != {"phase_field"}:
        raise InputError("MOOSE solves a phase field alone so far", code="unsupported")
    if "level_set" in solved and solved != {"level_set"}:
        raise InputError("MOOSE solves a level set alone, its velocity typed or a flow "
                         "study's by a transfer, so far", code="unsupported")  # fmt: skip
    if velocity is not None and solved != {"level_set"}:
        raise InputError("MOOSE takes a transferred velocity into a level set alone",
                         code="unsupported")  # fmt: skip
    poro = "porous_flow" in solved and len(solved) > 1
    if poro and (solved != {"porous_flow", "solid_mechanics"}
                 or POROELASTIC not in comp.couplings):  # fmt: skip
        raise InputError("MOOSE solves porous flow alone, or with the structure through the "
                         "poroelasticity coupling, so far", code="unsupported")  # fmt: skip
    if (
        len(solved) > 1 and "fluid_flow" not in solved and not poro
    ):  # joined to the heat by a coupling
        for other in solved - {"heat_transfer"}:
            joins = PAIRS.get(frozenset({other, "heat_transfer"}), ())
            if "heat_transfer" not in solved or not set(joins) & set(comp.couplings):
                raise InputError(
                    f"MOOSE solves {', '.join(sorted(solved))} together only through their "
                    "couplings (thermal expansion or temperature-dependent elasticity with "
                    "heat, Joule heating with currents): add them, or solve each in its own "
                    "study", code="unsupported")  # fmt: skip
    both = {"solid_mechanics", "heat_transfer"} <= solved
    coupled = both and "thermal_expansion" in comp.couplings
    # or the temperature from a heat study coupled with this one (ADR 0111, MultiApps)
    coupled = coupled or (coupling is not None and any(
        e.field == "body_temperature" for _, e in coupling.takes))  # fmt: skip
    softened = both and SOFTENING in comp.couplings
    joule = {"electric_currents", "heat_transfer"} <= solved
    features = [f for ph in comp.physics if ph.type in solved for f in ph.features]
    allowed = set().union(*(OWN[p] for p in solved))
    for f in features:
        if f.type not in allowed:
            raise InputError(f"MOOSE doesn't write {f.type} yet", code="unsupported")
        follows = f.type in AMPLITUDES and step.type == "transient"
        if f.axes is not None or (f.amplitude is not None and not follows):
            raise InputError(f"MOOSE writes {f.type} without local axes, and an amplitude "
                             f"only on {', '.join(sorted(AMPLITUDES))} in transient steps, "
                             "so far", code="unsupported")  # fmt: skip
    touching = _touching(comp) if "solid_mechanics" in solved else []
    friction = any(c.type == "frictional" for c in touching)
    _check_held_sources(touching, features, mesh)
    length, stress = (MM, MPA) if friction else (1.0, 1.0)
    units = Units(length, stress)
    # heat across an interface at h (ADR 0111): any contact with a conductance
    conducting = [c for c in comp.contacts if c.conducts and c.thread is None
                  ] if "heat_transfer" in solved else []  # fmt: skip
    # a contact's pressure from a structure study coupled with this one (ADR 0111)
    pressed = multiapp.pressures(coupling) if coupling is not None else {}
    for c in conducting:
        if (c.conductance_per_pressure is not None and "solid_mechanics" not in solved
                and c.source not in pressed):  # fmt: skip
            raise InputError(
                f"contact '{c.name}': a conductance following the contact pressure needs the "
                "structure solved with the heat (add solid mechanics and the thermal_expansion "
                "coupling to the study), or give a constant conductance alone",
                code="unsupported", path=c.name)  # fmt: skip
    # a bond is written only as a conductance (meshed apart); conformal ones share nodes
    check_contacts(SimpleNamespace(contacts=[c for c in comp.contacts if not (
        c.type == "bonded" and c in conducting and "solid_mechanics" not in solved)]),
        CONTACTS, "MOOSE")  # fmt: skip
    if coupling is not None:
        multiapp.held(coupling, features)
    # a level set's starting bodies are read by Puzzle (`levelset.initial`), not MOOSE:
    # left out, they never overlap the material's block
    groups = list(dict.fromkeys([a.selection for a in comp.materials]
                                + [f.selection for f in features
                                   if f.type != "initially_inside"]
                                + [s for c in (*touching, *conducting)
                                   for s in (c.source, c.target)]
                                + (coupling.selections() if coupling else [])))  # fmt: skip
    for g in groups:
        if g not in mesh.groups:
            raise InputError(f"no selection '{g}' in the mesh")
    names = safe_names(groups)
    workdir.mkdir(parents=True, exist_ok=True)
    write_med(mesh, workdir / "mesh.msh", {g: names[g] for g in groups})
    # each node's body, so the reader tells apart nodes of touching bodies at one place
    body = np.full(len(mesh.node_ids), -1, dtype=np.int64)
    row = {int(n): i for i, n in enumerate(mesh.node_ids)}
    # beside a fluid, the structure's bodies alone: its stresses averaged over them, and
    # the nodes the two share (the interface) the structure's
    bodies = list(dict.fromkeys(a.selection for a in (
        fsi.bodies(project, comp)[1] if together else comp.materials)))  # fmt: skip
    for b, sel in enumerate(bodies):
        body[[row[int(n)] for n in mesh.groups[sel].node_ids]] = b
    fluid = "fluid_flow" in solved and not together
    cells = {}
    if fluid or "porous_flow" in solved:  # cell values (a flow's, the Darcy velocity)
        cells["cell_ids"], cells["cell_centres"] = flow.centres(mesh)
    if together:  # the fluid's nodes, where its velocity and pressure are
        cells["fluid_nodes"] = np.unique(np.concatenate(
            [mesh.groups[a.selection].node_ids for a in fsi.bodies(project, comp)[0]]))  # fmt: skip
    np.savez(
        workdir / "nodes.npz",
        ids=mesh.node_ids,
        coords=mesh.coords,
        body=body,
        bodies=np.array([names[s] for s in bodies]),
        **{
            f"contact_c{i}": np.asarray(mesh.groups[c.source].node_ids)
            for i, c in enumerate(touching, start=1)
        },
        **cells,  # a flow's cells, matched by centre (`output._cells`)
    )  # each contact's source nodes

    inp = Input()
    inp["Mesh"].block("file", type="FileMeshGenerator", file="mesh.msh")
    if together or (fluid and step.type == "transient"):
        # MOOSE's finite-element flow (`fsi.py`): beside the structure, or in time alone
        if fluid and solved != {"fluid_flow"}:
            raise InputError("MOOSE solves flow in time without heat so far",
                             code="unsupported")  # fmt: skip
        info = fsi.write(inp, project, comp, step, mesh, names, features,
                         _structural_bcs if together else None)  # fmt: skip
        if step.type == "transient" and step.settings.get("time_scheme", "backward_euler") \
                not in ("backward_euler", "bdf2"):  # fmt: skip
            raise InputError("MOOSE's finite-element flow steps in time by backward Euler or "
                             "BDF2", code="unsupported")  # fmt: skip
        floor = info.pop("floor")
        if together:
            size = float(np.linalg.norm(np.ptp(mesh.coords, axis=0)))
            stiffest = max(_young(project.get(a.material, Material))
                           for a in fsi.bodies(project, comp)[1])  # fmt: skip
            floor = max(floor, NEWTON_FLOOR * stiffest * size**2)
        _executioner(inp["Executioner"], step, True, absolute=floor,
                     settings=_settings(study, step, []))  # fmt: skip
        if together:
            inp["Debug"].set(show_var_residual_norms=True)
        return _finish(inp, study, workdir, step, solved, processes, info=info)
    if fluid:
        if not flow.write(inp, project, comp, step, mesh, names, heat="heat_transfer" in solved):
            _executioner(inp["Executioner"], step, True, settings=_settings(study, step, []))
        return _finish(inp, study, workdir, step, solved, processes, flow=True)
    if "phase_field" in solved:
        info = phasefield.write(inp, comp, step, [f for f in features if f.type in PHASE],
                                names, _order(mesh))  # fmt: skip
        hilliard = info["phase_field"] == "cahn_hilliard"
        volume = float(np.prod(np.ptp(mesh.coords, axis=0)))  # the floor's scale
        # Cahn-Hilliard's two equations are in J and m³/s: MOOSE's scaling balances them
        # (`balanced`), or Newton's relative test sees only the first
        _executioner(inp["Executioner"], step, True, balanced=hilliard,
                     absolute=phasefield.floor(volume, time_settings(step)[0]), least=0.0,
                     settings=_settings(study, step, []))  # fmt: skip
        return _finish(inp, study, workdir, step, solved, processes, info=info)
    if "level_set" in solved:
        info = levelset.write(inp, workdir, project, comp, step,
                              [f for f in features if f.type in LEVEL], names, mesh,
                              _order(mesh), velocity=velocity)  # fmt: skip
        volume = float(np.prod(np.ptp(mesh.coords, axis=0)))  # the floor's scale
        _executioner(inp["Executioner"], step, False,
                     absolute=levelset.floor(volume, time_settings(step)[0]), least=0.0,
                     settings=_settings(study, step, []))  # fmt: skip
        return _finish(inp, study, workdir, step, solved, processes, info=info)
    if "porous_flow" in solved:
        porous.write(inp, project, comp, step, [f for f in features if f.type in POROUS],
                     names, _order(mesh), mechanical=poro)  # fmt: skip
        if poro:
            _poro_solid(inp, project, comp, step, [f for f in features if f.type in SOLID],
                        mesh, names, _order(mesh))  # fmt: skip
        _executioner(inp["Executioner"], step, False, settings=_settings(study, step, []),
                     linear=poro)  # fmt: skip
        return _finish(inp, study, workdir, step, solved, processes, porous=True)
    if length != 1.0:
        inp["Mesh"].block("scaled", type="TransformGenerator", input="file", transform="SCALE",
                          vector_value=f"'{length} {length} {length}'")  # fmt: skip
    order = _order(mesh)
    large = False
    bodies_only = [names[s] for s in bodies] if (touching or conducting) else None
    if "heat_transfer" in solved:
        # beside the structure, conduction on the undeformed mesh under small strain (MOOSE's
        # HeatConduction takes the deformed one when there are displacements)
        moving = (bool(step.settings.get("geometric_nonlinearity", False))
                  if "solid_mechanics" in solved else None)  # fmt: skip
        _heat(inp, project, comp, step, [f for f in features if f.type in HEAT], names, order,
              bodies_only, displaced=moving, units=units)  # fmt: skip
    if "electric_currents" in solved:
        own = [f for ph in comp.physics if ph.type == "electric_currents" for f in ph.features]
        _currents(inp, project, comp, own, names, order, joule=joule, units=units)
    increments = load_increments(project, comp, step, solved)
    # a static structure coupled with a transient heat study: solved at each of its times,
    # which are its increments (a path-dependent material's too)
    pace = multiapp.paced(project, coupling, step) if "solid_mechanics" in solved else None
    if pace is not None:
        increments = 1
    modes = 0
    if step.type == "modal":
        modes = _modes(inp, project, comp, step, solved, features, touching, mesh, names,
                       order)  # fmt: skip
    elif "solid_mechanics" in solved:
        large = _solid(inp, project, comp, step, [f for f in features if f.type in SOLID],
                       mesh, names, order, thermal=coupled, length=length,
                       stress=stress, ramped=increments > 1, softened=softened)  # fmt: skip
        _contacts(inp, project, comp, touching, mesh, names, stress / length)
    stiffest = max((_young(project.get(a.material, Material)) for a in comp.materials),
                   default=0.0)  # fmt: skip
    ends = _gap_heat(inp, conducting, touching, names, order, displaced=large,
                     closed_above=CLOSED * stiffest * stress, units=units,
                     pressures=pressed)  # fmt: skip
    # A floor in newtons from the model's stiffness, as Code_Aster's RESI_GLOB_MAXI
    # (comm._criterion), where the relative test is out of reach: with supports held
    # through the residual an increment's first residual is their mismatch in metres; and
    # under large deflection a small increment's is its share of the load (the elastica's
    # first: 1.6 N, Newton stalled at 2.5e-8 of it against 1e-8)
    size = float(np.linalg.norm(np.ptp(mesh.coords, axis=0))) * length
    # and in a transient: inertia scales the system by rho / (beta dt^2), and a ramp's
    # small first residual left round-off out of the relative test's reach (3.5e-9 N
    # stalled on, until the run's timeout)
    dynamic = step.type == "transient" and "solid_mechanics" in solved
    floored = "solid_mechanics" in solved and (large or dynamic
                                               or _held_by_residual(project, comp))  # fmt: skip
    floor = NEWTON_FLOOR * stiffest * stress * size**2 if floored else None
    if coupling is not None:  # one physics (multiapp.check): a pass may start at round-off
        if length != 1.0:
            raise InputError("MOOSE doesn't pass the structure between studies beside "
                             "frictional contact yet", code="unsupported")  # fmt: skip
        if "heat_transfer" in solved:
            k = max(_properties(project.get(a.material, Material)).get(
                "thermal_conductivity", 0.0) for a in comp.materials)  # fmt: skip
            floor = multiapp.floor(k, size)
        else:
            floor = max(floor or 0.0, multiapp.structure_floor(stiffest, size))
        for k_, e in coupling.gives:  # the structure's contact multiplier, by its face
            if e.field == "contact_pressure":
                mech = next((i for i, c in enumerate(touching, start=1)
                             if c.source == e.selection), None)  # fmt: skip
                if mech is None:
                    raise InputError(f"no contact of the structure on '{e.selection}' to give "
                                     "its pressure", code="invalid_input",
                                     path=e.selection)  # fmt: skip
                ends[str(k_)] = {"variable": f"c{mech}_normal_lm",
                                 "block": f"c{mech}_secondary_subdomain"}  # fmt: skip
    if not modes:
        _executioner(inp["Executioner"], pace or step,
                     large or bool(touching) or increments > 1 or (dynamic and floored),
                     contact=bool(touching), friction=friction,
                     balanced=friction and len(solved) > 1, increments=increments,
                     absolute=floor, newmark=dynamic,
                     settings=_settings(study, step, touching),
                     vector="disp_x disp_y disp_z" if "solid_mechanics" in solved
                     else "",
                     judge=(inp, _multipliers(touching), CLOSED * stiffest * stress)
                     if touching else None)  # fmt: skip
    if len(solved) > 1 and not modes:  # each physics' residual, for the Solution panel
        inp["Debug"].set(show_var_residual_norms=True)
    exchanged = (multiapp.write(inp, coupling, names, order, step, floor, frozenset(solved),
                                reference=reference_temperature(comp) if coupled else None,
                                ends=ends)
                 if coupling else {})  # fmt: skip
    return _finish(inp, study, workdir, step, solved, processes, modes=modes, info={
        **exchanged,
        # a step per increment or, paced by a heat study, per time (its value the time)
        "stepped": increments > 1 or pace is not None,
        # the structural transient's first, tiny step (`_executioner`), dropped
        "kick": KICK * time_settings(step)[0] if dynamic else 0.0,
        "scale": {"length": length, "stress": stress},
        # each contact's multipliers, read back on its source's nodes
        "contacts": [{"name": f"c{i}",
                      "friction": float(c.friction or 0.0) if c.type == "frictional" else 0.0,
                      "source": names[c.source]}
                     for i, c in enumerate(touching, start=1)]})  # fmt: skip


def _finish(inp: Input, study, workdir: Path, step, solved, processes: int, modes: int = 0,
            info: dict | None = None, **more) -> Path:  # fmt: skip
    """The outputs, the pass-through, `job.i`, `run.sh` and `moose.json` (what the reader
    needs: `info` and `more` over the physics, step and modes)."""
    inp["Outputs"].set(exodus=True, csv=True, print_linear_residuals=False)
    text = inp.text()
    expert = study.expert_settings.get("moose", {})
    if expert:  # ADR 0023: placed in the input, or refused; never dropped
        from puzzle.adapters.moose.expert import apply

        text = apply(text, expert)
    (workdir / f"{JOB}.i").write_text(text, encoding="utf-8", newline="\n")
    run = ["set -e"]
    exe = f"combined-opt -i {JOB}.i --color off"
    # a mode's shape per solve: MOOSE writes the active eigenvector alone (the
    # maintainer's choice, 2026-12-06: every mode's shape at n solves' cost)
    runs = ([f"{exe} Problem/active_eigen_index={k} Outputs/file_base={MODE_FILE.format(k)}"
             for k in range(modes)] if modes else [exe])  # fmt: skip
    run += [f"mpiexec -n {processes} {r}" if processes > 1 else r for r in runs]
    (workdir / "run.sh").write_text("\n".join(run) + "\n", encoding="utf-8", newline="\n")
    record = {"physics": sorted(solved), "step": step.type, "modes": modes, **(info or {}),
              **more}  # fmt: skip
    (workdir / "moose.json").write_text(json.dumps(record), encoding="utf-8")
    return workdir / "run.sh"


def load_increments(project, comp, step, solved) -> int:
    """How many pseudo-time increments a static step's loads go in over (ADR 0111 step 6):
    the step's `increments`, else ten for a material whose answer depends on the path
    (plasticity), one that stiffens and softens far from its start (hyperelasticity) or a
    large deflection, as CalculiX's ramp; one (a single solve) otherwise."""
    if step.type != "stationary" or "solid_mechanics" not in solved:
        return 1
    if step.settings.get("increments") is not None:
        n = int(step.settings["increments"])
        if n < 1:
            raise InputError("increments is 1 or more", code="invalid")
        return n
    models = [project.get(a.material, Material).models for a in comp.materials]
    path = any(m.plasticity is not None or m.hyperelasticity is not None for m in models)
    large = bool(step.settings.get("geometric_nonlinearity", False))
    return 10 if path or large else 1


def _executioner(ex: Hit, step, nonlinear: bool, contact: bool = False,
                 friction: bool = False, balanced: bool = False,
                 increments: int = 1, absolute: float | None = None,
                 newmark: bool = False, settings: dict | None = None,
                 linear: bool = False, least: float = 1e-12,
                 vector: str = "", judge: tuple | None = None) -> None:  # fmt: skip
    """Steady, or Transient (`newmark`: a structure's own Newmark steps it, through the
    Dynamic action's aux kernels, so no time scheme is written). Contact: Newton
    without a line search, which fights the complementarity's kinks. Friction: MOOSE's
    mortar friction reads the slip velocity, which a Steady executioner refuses, so a
    static step is one pseudo-time step of 1 s (the velocity is then the slip).
    `balanced`: friction beside heat, its equations in mW and the structure's in N; the
    stack expanding against friction chattered 50 iterations without MOOSE's automatic
    scaling and converged in 17 with it. `settings`: the study's, as `_settings` gives
    them (only those set), over these defaults. `linear`: one linear solve per step, no
    Newton test (poroelasticity: newtons and m³/s in one residual, whose relative test
    stalled at round-off once the consolidation slowed, and no one floor fits both).
    `least`: the absolute floor's least value (a phase field's residuals in SI are far
    below the default 1e-12: `phasefield.floor`). `vector`: the displacements, scaled by
    one factor under automatic scaling: scaled apart, the heated stack pressed on a
    frictional contact diverged on GitHub's Linux mesh (DIVERGED_BREAKDOWN, 50 iterations)
    and converged in 10 grouped. Scaled beside contact, the factors weigh the residual
    half (`resid_vs_jac_scaling_param`): on the Jacobian alone the same case's first
    Newton step came out 1.3e7 on GitHub's AMD EPYC 7763 machines (1.4e6 on its Intel
    and EPYC 9V74 ones) and never converged, and heat across a frictional contact stalled
    at 3e-3 N on every one of them; weighed, both converged in 7 to 10 iterations on all
    (2026-12-27; MUMPS' pivot threshold at 0.1 had mended the first only). `judge`: (the input,
    the contacts' multipliers, the pressure below which a face is open), for
    `_contact_convergence`."""
    settings = settings or {}
    if linear and {"nl_rel_tol", "nl_max_its"} & set(settings):
        raise InputError("MOOSE solves poroelasticity linearly, one solve per step: a "
                         "tolerance or iteration limit would do nothing there",
                         code="unsupported")  # fmt: skip
    transient = step.type == "transient"
    stepped = increments > 1 and not transient
    ex.set(type="Transient" if transient or friction or stepped else "Steady")
    if stepped:  # the loads ramped by t over (0, 1]; a failed increment is cut back
        dt = 1.0 / increments
        ex.set(scheme="implicit-euler", dt=dt, end_time=1.0, dtmin=dt / 1e3)
    elif friction and not transient:
        # no cut-backs: the loads are the same at any time, so a smaller step is no easier
        ex.set(scheme="implicit-euler", dt=1.0, end_time=1.0, num_steps=1, dtmin=1.0)
    if transient and newmark:  # time_scheme is heat's: Newmark here, as on the others
        dt, end, n = time_settings(step)
        # MOOSE starts from zero acceleration (Elmer's lag after a sudden load: 1.66 % of
        # the peak against CalculiX's 1.32 %); a first step of KICK dt, on which u stays
        # ~0, gives M a = F(0) - K u(0), the start CalculiX, Code_Aster and FEniCSx take
        times = [KICK * dt] + [k * dt for k in range(1, n)] + [end]
        ex.set(end_time=end, dtmin=KICK * dt / 10)
        ex.block("TimeStepper", type="TimeSequenceStepper", time_sequence=times)
    elif transient:
        dt, end, _n = time_settings(step)
        scheme = step.settings.get("time_scheme", "backward_euler")
        if scheme not in SCHEMES:
            raise InputError(f"MOOSE writes {', '.join(SCHEMES)} time schemes, not {scheme}",
                             code="unsupported")  # fmt: skip
        ex.set(scheme=SCHEMES[scheme], dt=dt, end_time=end, dtmin=dt / 1e6)
    if settings.get("iterative"):  # GMRES on BoomerAMG, as MOOSE's own large models
        petsc = {"petsc_options_iname": "'-ksp_type -pc_type -pc_hypre_type'",
                 "petsc_options_value": "'gmres hypre boomeramg'"}  # fmt: skip
    else:
        petsc = {"petsc_options_iname": "'-pc_type -pc_factor_mat_solver_type'",
                 "petsc_options_value": "'lu mumps'"}  # fmt: skip
    newton = {"nl_rel_tol": settings.get("nl_rel_tol", 1e-8),
              "nl_abs_tol": max(least, absolute or 0.0),
              "nl_max_its": settings.get("nl_max_its", 50 if nonlinear else 10)}  # fmt: skip
    ex.set(solve_type="LINEAR" if linear else "NEWTON", **petsc,
           l_tol=settings.get("l_tol", 1e-10))  # fmt: skip
    if judge is not None and not linear:
        _contact_convergence(ex, *judge, newton)
    else:
        ex.set(**newton)
    if contact or nonlinear:
        # contact's kinks; and under large deflection PETSc's backtracking cut each Newton
        # step to a sliver (a follower-loaded cantilever: 0.1 % a step for 50 iterations;
        # five iterations to 1e-9 without it)
        ex.set(line_search="none")
    scaled = settings.get("automatic_scaling", balanced)
    if "automatic_scaling" in settings or balanced:
        ex.set(automatic_scaling=scaled)
    if scaled and vector:
        ex.set(scaling_group_variables=f"'{vector}'")
    if scaled and contact:  # the residual's sizes weigh in beside the Jacobian's
        ex.set(resid_vs_jac_scaling_param=0.5)


def _contact_convergence(ex: Hit, inp: Input, multipliers: list[str], open_below: float,
                         newton: dict) -> None:  # fmt: skip
    """Newton judged with the contacts' multipliers apart: converged by MOOSE's usual
    test, or when the rest of the residual has passed the relative test and the
    multipliers' is below `open_below`. A multiplier's residual is min(lambda, c g~)
    (`ComputeWeightedGapLMMechanicalContact`), so on an open face it is the pressure
    itself; on second-order faces a standard multiplier's corner weights integrate to
    nearly nothing, and on GitHub's Linux mesh of the open gap (faces 10 um apart, the
    heat jump test) they flipped about 1e-4 Pa from node to node for 50 iterations, the
    temperature at 4e-13 and the displacements at 1e-22. `open_below` is the pressure
    the gap's heat flag calls open (`CLOSED` x the stiffest E), so nothing the results
    read is left unconverged."""
    ex.set(nonlinear_convergence="newton")
    conv = inp["Convergence"]
    conv.block("standard", type="DefaultNonlinearConvergence", **newton)
    names = [f"lm{k}" for k in range(len(multipliers))]
    lm = "sqrt(" + " + ".join(f"{n}*{n}" for n in names) + ")"
    conv.block("newton", type="ParsedConvergence",
               symbol_names=["standard", "r", "r0", *names],
               symbol_values=["standard", "residual_now", "residual_first",
                              *[f"residual_{m}" for m in multipliers]],
               convergence_expression=f"'standard | (sqrt(max(r*r - {lm}^2, 0)) < "
                                      f"{_number(newton['nl_rel_tol'])} * r0 & "
                                      f"{lm} < {_number(open_below)})'",
               divergence_expression="standard")  # fmt: skip
    pps = inp["Postprocessors"]
    where = {"execute_on": "NONLINEAR_CONVERGENCE", "outputs": "none"}
    pps.block("residual_now", type="Residual", residual_type="CURRENT", **where)
    pps.block("residual_first", type="Residual", residual_type="INITIAL", **where)
    for m in multipliers:  # deprecated; DiscreteVariableResidualNorm l_2 never converged
        pps.block(f"residual_{m}", type="VariableResidual", variable=m, **where)


def _settings(study, step, touching) -> dict:
    """The study's settings MOOSE writes (ADR 0023), only those set, so defaults never
    move results: the shared `tolerance` (Newton's nl_rel_tol), `max_iterations`
    (nl_max_its) and `linear_solver` (iterative: GMRES on BoomerAMG; refused beside
    contact, whose saddle-point systems AMG doesn't take), and MOOSE's own
    `linear_tolerance` (l_tol) and `automatic_scaling`."""
    from puzzle.adapters.moose import MooseAdapter

    out: dict = {}
    given = step.settings
    if given.get("tolerance") is not None:
        out["nl_rel_tol"] = float(given["tolerance"])
    if given.get("max_iterations") is not None:
        out["nl_max_its"] = int(given["max_iterations"])
    if given.get("linear_solver") == "iterative":
        if touching:
            raise InputError("MOOSE solves contact with the direct linear solver: its "
                             "saddle-point systems stall an iterative one",
                             code="unsupported")  # fmt: skip
        out["iterative"] = True
    MooseAdapter().solver_settings(study)  # unknown keys and bad values refused
    own = study.solver_settings.get("moose", {})
    if own.get("linear_tolerance") is not None:
        out["l_tol"] = float(own["linear_tolerance"])
    if own.get("automatic_scaling") is not None:
        out["automatic_scaling"] = bool(own["automatic_scaling"])
    return out


def _ramp(inp: Input, name: str, value: float) -> str:
    """A function `value` × t: a load going in over a stepped static step's pseudo-time."""
    functions = inp["Functions"]
    if f"  [{name}]" not in functions.lines:  # one block each (HIT refuses a repeat)
        functions.block(name, type="ParsedFunction", expression=f"'{_number(value)}*t'")
    return name


def _amplitude(inp: Input, project, f, name: str, value: float) -> str:
    """A load following its amplitude in a transient step (ADR 0037): the amplitude's
    points as a PiecewiseLinear of t, scaled by `value` (held at its end values outside
    them, as Puzzle's `Amplitude.at`)."""
    amp = project.get(f.amplitude, Amplitude)
    inp["Functions"].block(name, type="PiecewiseLinear", x=[float(t) for t, _v in amp.points],
                           y=[float(v) for _t, v in amp.points],
                           scale_factor=_number(value))  # fmt: skip
    return name


def _newmark(project, comp, step, lagrangian: bool, thermal: bool) -> dict:
    """A structural transient's Dynamic action settings (ADR 0041; the maintainer's
    choice, 2026-12-06: direct only): Newmark's average acceleration, or HHT with
    `hht_alpha` (in [-1/3, 0], CalculiX's sign) and the β = (1 - α)²/4, γ = 1/2 - α that
    go with it, which MOOSE leaves to the input; Rayleigh damping C = α M + β K as its
    mass and stiffness damping coefficients (eta, zeta). The modal method and a modal
    damping ratio have no modes here and are refused."""
    check_dynamics(step, "MOOSE", modal=False)
    if step.settings.get("method", "direct") == "modal":
        raise InputError("MOOSE solves structural dynamics directly: set method to direct",
                         code="unsupported")  # fmt: skip
    if lagrangian:
        raise InputError("MOOSE doesn't write hyperelastic materials in a transient step yet",
                         code="unsupported")  # fmt: skip
    if thermal:
        raise InputError("MOOSE solves heat and structure together in static steps so far",
                         code="unsupported")  # fmt: skip
    if _touching(comp):
        raise InputError("MOOSE doesn't write contact in a transient step yet: bond the parts "
                         "conformally, or use CalculiX", code="unsupported")  # fmt: skip
    alpha = float(step.settings.get("hht_alpha", 0.0))
    if not -1 / 3 <= alpha <= 0:
        raise InputError("hht_alpha is between -1/3 and 0", code="invalid")
    mass, stiffness = rayleigh(SimpleNamespace(solve_steps=lambda: [step])) or (0.0, 0.0)
    return {"newmark_beta": _number((1 - alpha) ** 2 / 4), "newmark_gamma": _number(0.5 - alpha),
            "hht_alpha": _number(alpha), "mass_damping_coefficient": _number(mass),
            "stiffness_damping_coefficient": _number(stiffness)}  # fmt: skip


def neo_hookean(m: Material, stress: float = 1.0) -> dict[str, float]:
    """MOOSE's compressible Neo-Hookean (W = mu/2 (I1 - 3) - mu ln J + lambda/2 ln^2 J)
    from Puzzle's C10 and D1 (W = C10 (I1bar - 3) + (J - 1)^2 / D1, CalculiX's and
    Code_Aster's): the same small-strain shear modulus mu = 2 C10 and bulk modulus
    K = 2 / D1, lambda = K - 2 mu / 3. The volumetric parts differ away from J = 1, which
    a nearly incompressible rubber never goes far from. The other forms have no material
    in MOOSE (ADR 0111, "Other rubbers on MOOSE, not written"), and D1 = 0
    (incompressible) no compressible form."""
    h = m.models.hyperelasticity
    if h.model != "neo_hookean" or h.c01:
        raise InputError(f"material '{m.name}': MOOSE writes Neo-Hookean hyperelasticity, "
                         f"not {h.label()} (written by "
                         f"{OTHER_RUBBERS.get(h.model, 'CalculiX')})",
                         code="unsupported")  # fmt: skip
    if h.d1 <= 0:
        raise InputError(f"material '{m.name}': MOOSE's Neo-Hookean needs D1 above zero "
                         "(a compressible material)", code="invalid")  # fmt: skip
    mu = 2 * h.c10
    return {"mu": mu * stress, "lambda": (2 / h.d1 - 2 * mu / 3) * stress}


def _hardening(inp: Input, m: Material, name: str, stress: float = 1.0) -> dict:
    """IsotropicPlasticityStressUpdate's yield and hardening from the hardening curve: the
    flow stress against the equivalent plastic strain as a PiecewiseLinear function (MOOSE
    hardens by it less the yield stress); one point is perfectly plastic. One curve only:
    temperature-dependent curves aren't written yet."""
    curves = m.models.plasticity.curves
    if len(curves) > 1:
        raise InputError(f"material '{m.name}': MOOSE writes one hardening curve, not "
                         "curves by temperature, so far", code="unsupported")  # fmt: skip
    points = curves[0].points
    yield_stress = points[0][1] * stress
    if len(points) == 1:
        return {"yield_stress": yield_stress, "hardening_constant": 0.0}
    inp["Functions"].block(name, type="PiecewiseLinear",
                           x=[float(e) for e, _s in points],
                           y=[float(s * stress) for _e, s in points])  # fmt: skip
    return {"yield_stress": yield_stress, "hardening_function": name}


def _modes(inp: Input, project, comp, step, solved, features, touching, mesh, names,
           order) -> int:  # fmt: skip
    """A modal step (ADR 0111 step 2, as MOOSE's own modal_analysis test): K u = ω² M u
    by SLEPc's Krylov-Schur in shift-invert, the mass a consistent ρ u·v kernel tagged
    `eigen` per body, held components zero in both matrices (DirichletBC and
    EigenDirichletBC; a prescribed displacement is held at zero, as on the other
    solvers). The shift is negative, −`MODAL_SHIFT` (c / diagonal)², so K − σM is never
    singular, a free body's included, and modes come in ascending order. Loads do
    nothing in a modal step and are left out. Returns the modes asked for."""
    if solved != {"solid_mechanics"}:
        raise InputError("MOOSE writes modal steps of solid mechanics alone",
                         code="unsupported")  # fmt: skip
    if touching:
        raise InputError("MOOSE doesn't write contact in a modal step: bond the parts "
                         "conformally, or use CalculiX", code="unsupported")  # fmt: skip
    modes = int(step.settings.get("modes", 10))
    if modes < 1:
        raise InputError("modes is 1 or more", code="invalid")
    axes = ("x", "y", "z")
    inp["GlobalParams"].set(displacements="'disp_x disp_y disp_z'")
    for a in axes:
        inp["Variables"].block(f"disp_{a}", order=order, family="LAGRANGE")
    quasi = inp["Physics"].section("SolidMechanics").section("QuasiStatic").section("all")
    quasi.set(block=[names[a.selection] for a in comp.materials], strain="SMALL",
              add_variables=False)  # fmt: skip
    quasi.close().close().close()
    materials, kernels = inp["Materials"], inp["Kernels"]
    fastest = 0.0
    for i, a in enumerate(comp.materials, start=1):
        m = project.get(a.material, Material)
        if m.models.used():
            raise InputError(f"material '{m.name}': MOOSE's modal steps take elastic "
                             "materials", code="unsupported")  # fmt: skip
        p = _properties(m)
        e, nu, rho = _need(m, p, "youngs_modulus", "poissons_ratio", "density")
        fastest = max(fastest, (e / rho) ** 0.5)
        where = names[a.selection]
        materials.block(f"elasticity{i}", type="ComputeIsotropicElasticityTensor", block=where,
                        youngs_modulus=e, poissons_ratio=nu)  # fmt: skip
        materials.block(f"stress{i}", type="ComputeLinearElasticStress", block=where)
        for a_ in axes:  # MOOSE's eigen kernels carry a minus sign: B = rho
            kernels.block(f"mass{i}_{a_}", type="ADCoefReaction", variable=f"disp_{a_}",
                          block=where, coefficient=-rho,
                          extra_vector_tags="eigen")  # fmt: skip
    bcs = inp["BCs"]
    for k, f in enumerate(features, start=1):
        held = (axes if f.type == "fixed" else [a for a in axes if a in f.values]
                if f.type == "displacement" else [])  # fmt: skip
        for a in held:
            bcs.block(f"bc{k}_{a}", type="DirichletBC", variable=f"disp_{a}",
                      boundary=names[f.selection], value=0.0)  # fmt: skip
            bcs.block(f"bc{k}_{a}_eigen", type="EigenDirichletBC", variable=f"disp_{a}",
                      boundary=names[f.selection])  # fmt: skip
    size = float(np.linalg.norm(np.ptp(mesh.coords, axis=0)))
    shift = -MODAL_SHIFT * (fastest / size) ** 2
    inp["Executioner"].set(type="Eigenvalue", solve_type="KRYLOVSCHUR",
                           which_eigen_pairs="TARGET_MAGNITUDE", n_eigen_pairs=modes,
                           n_basis_vectors=max(2 * modes + 1, 20), eigen_tol=1e-10,
                           petsc_options_iname="'-st_type -eps_target -st_pc_type "
                                               "-st_pc_factor_mat_solver_type'",
                           petsc_options_value=f"'sinvert {_number(shift)} lu mumps'")  # fmt: skip
    inp["Problem"].set(type="EigenProblem")
    inp["VectorPostprocessors"].block("omega_squared", type="Eigenvalues",
                                      execute_on="TIMESTEP_END")  # fmt: skip
    return modes


def _young(m: Material) -> float:
    """A material's stiffness for sizing tolerances: its Young's modulus, a rubber's bulk
    modulus 2/D1 (round-off follows it: the rubber bar squashed to 0.7 stalled at 3e-10 N,
    above a floor from its small-strain E, 6 C10, 670 times smaller); 0 when it has none."""
    h = m.models.hyperelasticity
    if h is not None:
        return 2 / h.d1 if h.d1 > 0 else 3 * h.shear_modulus()
    return _properties(m).get("youngs_modulus", 0.0)


def _held_by_residual(project, comp) -> bool:
    """Supports held through the residual rather than put in before Newton's first
    iteration (MOOSE's preset): for plastic and hyperelastic materials. Preset, a moved
    face stretched only the elements touching it: the plastic bar's yielded at once and
    Newton took 37 iterations in an elastic increment, then cut back at yield; the rubber
    bar's cut back to 4e-4 of the stretch. Held so, the first iteration is the whole
    model's predictor."""
    return any(m.models.plasticity is not None or m.models.hyperelasticity is not None
               for m in (project.get(a.material, Material) for a in comp.materials))  # fmt: skip


def _accumulated(inp: Input, plastic_blocks: list[str], order: str, ad: str = "") -> None:
    """The accumulated equivalent plastic strain (CalculiX's PEEQ) at the nodes: the
    plasticity's own `effective_plastic_strain` into an element variable, projected onto
    a nodal one (a nodal aux kernel can't read a material property, and the action's
    output of that name declares the property a second time)."""
    aux = inp["AuxVariables"]
    aux.block("plastic_strain_element", order="FIRST", family="MONOMIAL")
    aux.block("effective_plastic_strain", order=order, family="LAGRANGE")
    kernels = inp["AuxKernels"]
    kernels.block("plastic_strain_element", type=f"{ad}MaterialRealAux",
                  variable="plastic_strain_element", property="effective_plastic_strain",
                  block=plastic_blocks)  # fmt: skip
    kernels.block("effective_plastic_strain", type="ProjectionAux",
                  variable="effective_plastic_strain", v="plastic_strain_element")  # fmt: skip


def _elastic_curve(m: Material, key: str) -> list[tuple[float, float]]:
    """A material's table of `key` as (T in K, SI value); [] without one. Held constant
    beyond its ends, as every table (`common.thermal_tables`)."""
    from puzzle.model.schema import Quantity

    table = m.tables.get(key)
    if table is None or len(table.curve()) < 2:
        return []
    scale = Quantity(value=1.0, unit=table.unit).to_si()
    return [(t, v * scale) for t, v in table.curve()]


def _check_softened(assigned, nonlinear: bool) -> None:
    """Temperature-dependent elasticity is written where the stress is total, C(T) :
    (eps - eps_th): small strain and elastic. An incremental stress (plasticity, large
    deflection) adds C(T) : d eps to the old stress, which misses the change of C, and a
    hyperelastic material has no E; and with no table the coupling would do nothing."""
    if nonlinear:
        raise InputError(
            "temperature-dependent elasticity is written for elastic materials under small "
            "deflection so far (not with plasticity, hyperelasticity or large deflection)",
            code="unsupported")  # fmt: skip
    if not any(_elastic_curve(m, k) for _a, m in assigned for k in ELASTIC_TABLES):
        raise InputError(
            "temperature-dependent elasticity: no material here has a Young's modulus or "
            "Poisson's ratio table; add one, or remove the coupling", code="invalid")  # fmt: skip


def _solid(inp: Input, project, comp, step, features, mesh, names, order,
           thermal: bool = False, length: float = 1.0, stress: float = 1.0,
           ramped: bool = False, softened: bool = False) -> bool:  # fmt: skip
    """The structure; `thermal`: its strain less alpha (T - T_ref) from the temperature
    solved beside it (ADR 0111 step 4, thermal expansion); `softened`: E and nu from the
    materials' temperature tables at that temperature (temperature-dependent elasticity).
    `length` and `stress`: the units written per metre and per pascal (`MM`, `MPA`).
    `ramped`: the loads and prescribed displacements grow with the pseudo-time t
    (`load_increments`). True when nonlinear."""
    if step.type not in ("stationary", "transient"):
        raise InputError(f"MOOSE writes static and transient structural steps so far, not "
                         f"{step.type}", code="unsupported")  # fmt: skip
    dynamic = step.type == "transient"
    assigned = [(a, project.get(a.material, Material)) for a in comp.materials]
    for _a, m in assigned:
        if [k for k in m.models.used() if k not in ("hyperelasticity", "plasticity")]:
            raise InputError(f"material '{m.name}': MOOSE writes elastic, plastic and "
                             "Neo-Hookean materials so far", code="unsupported")  # fmt: skip
    # hyperelasticity: MOOSE's Lagrangian system (new_system), its stress from F, always
    # large deflection (as CalculiX's NLGEOM with *HYPERELASTIC)
    lagrangian = any(m.models.hyperelasticity is not None for _a, m in assigned)
    plastic = any(m.models.plasticity is not None for _a, m in assigned)
    if lagrangian and thermal:
        raise InputError("MOOSE doesn't write thermal expansion of a hyperelastic material "
                         "yet", code="unsupported")  # fmt: skip
    if lagrangian and plastic:
        raise InputError("MOOSE doesn't write hyperelastic and plastic materials in one "
                         "model yet", code="unsupported")  # fmt: skip
    if dynamic:
        newmark = _newmark(project, comp, step, lagrangian, thermal)
    large = lagrangian or bool(step.settings.get("geometric_nonlinearity", False))
    if softened:
        _check_softened(assigned, plastic or lagrangian or large)
    axes = ("x", "y", "z")
    inp["GlobalParams"].set(displacements="'disp_x disp_y disp_z'")
    for a in axes:
        inp["Variables"].block(f"disp_{a}", order=order, family="LAGRANGE")
        inp["AuxVariables"].block(f"force_{a}", order=order, family="LAGRANGE")
        if dynamic:  # the action's Newmark aux kernels fill them; it doesn't add them
            for kind in ("vel", "accel"):
                inp["AuxVariables"].block(f"{kind}_{a}", order=order, family="LAGRANGE")
    # structural dynamics (ADR 0041): the Dynamic action is QuasiStatic's with inertia
    quasi = inp["Physics"].section("SolidMechanics").section("Dynamic" if dynamic
                                                             else "QuasiStatic")  # fmt: skip
    if lagrangian:  # its Cauchy stress is `cauchy_stress` (`stress` is the old system's)
        quasi.set(new_system=True, formulation="TOTAL")
    quasi.section("all")
    # on the bodies alone: contact adds lower-dimensional blocks with no material
    quasi.set(block=[names[a.selection] for a in comp.materials])
    prefix = "cauchy_stress" if lagrangian else "stress"
    outputs = [f"{prefix}_{c}" for c in STRESS]
    if plastic:  # the accumulated one is read from the plasticity itself (`_accumulated`)
        outputs += [f"plastic_strain_{c}" for c in STRESS]
    # Each element's own L2 projection of its stresses (MONOMIAL of the mesh's order, an
    # aux variable: no unknowns added), written element by element (`STRESS_FILE`,
    # discontinuous) and averaged at the nodes by the reader over the bodies' elements
    # alone. Exodus's nodal average had counted contact's lower-dimensional elements, where
    # the variable is zero: a press fit's bore hoop stress read half. A nodal (LAGRANGE)
    # projection was right but solved with the displacements, three times the unknowns
    # and a second Newton iteration: 17 s a step on the damped elastica (2026-12-07)
    quasi.set(strain="FINITE" if large else "SMALL", add_variables=False,
              save_in="'force_x force_y force_z'",
              generate_output="'" + " ".join(outputs) + "'",
              material_output_family="MONOMIAL", material_output_order=order)  # fmt: skip
    inp["Outputs"].block("stresses", type="Exodus", discontinuous=True,
                         file_base=STRESS_FILE, show="'" + " ".join(outputs) + "'")  # fmt: skip
    # plasticity's return mapping takes strain increments: small strain written incremental
    incremental = plastic and not large
    if incremental:
        quasi.set(incremental=True)
    if thermal:
        quasi.set(eigenstrain_names="thermal_eigenstrain")
    if dynamic:
        quasi.set(**newmark)
    # plasticity through MOOSE's AD system: its hand-written radial-return tangent left
    # Newton on the elastic slope past yield (a force-pulled bar, H/E = 0.0025: the
    # residual fell 0.25 % an iteration and the step was cut back to nothing; with AD, 22
    # iterations for the whole pull)
    ad = "AD" if plastic else ""
    if ad:
        quasi.set(use_automatic_differentiation=True)
    elif thermal or softened:
        # the stress's dependence on T in the Jacobian (d eps_th / dT, dC/dT): without
        # it Newton saw only the temperature's own block, and MOOSE warned "Missing
        # coupled variables {temperature}" once per displacement kernel
        quasi.set(temperature="temperature")
    quasi.close().close().close()
    materials = inp["Materials"]
    reference = reference_temperature(comp) if thermal else None
    for i, (a, m) in enumerate(assigned, start=1):
        p = _properties(m)
        if dynamic:  # the action's inertia reads the property `density`
            (rho,) = _need(m, p, "density")
            materials.block(f"density{i}", type=f"{ad}GenericConstantMaterial",
                            block=names[a.selection], prop_names="density",
                            prop_values=rho)  # fmt: skip
        if m.models.hyperelasticity is not None:
            materials.block(f"stress{i}", type="ComputeNeoHookeanStress",
                            block=names[a.selection], large_kinematics=True,
                            **neo_hookean(m, stress))  # fmt: skip
            continue
        e, nu = _need(m, p, "youngs_modulus", "poissons_ratio")
        where = names[a.selection]
        if softened:  # C(T): read where the stress is total, C(T) : (eps - eps_th)
            props = {}
            for key, value, scale in (("youngs_modulus", e, stress), ("poissons_ratio", nu, 1.0)):
                curve = _elastic_curve(m, key) or [(0.0, value), (1.0, value)]
                props[key] = f"{key}{i}"
                materials.block(f"{key}{i}", type="PiecewiseLinearInterpolationMaterial",
                                block=where, property=f"{key}{i}", variable="temperature",
                                x=[float(t) for t, _ in curve],
                                y=[float(v * scale) for _, v in curve])  # fmt: skip
            materials.block(f"elasticity{i}", type="ComputeVariableIsotropicElasticityTensor",
                            block=where, args="temperature", **props)  # fmt: skip
        else:
            materials.block(f"elasticity{i}", type=f"{ad}ComputeIsotropicElasticityTensor",
                            block=where, youngs_modulus=e * stress,
                            poissons_ratio=nu)  # fmt: skip
        if m.models.plasticity is not None:
            materials.block(f"plasticity{i}", type=f"{ad}IsotropicPlasticityStressUpdate",
                            block=where, **_hardening(inp, m, f"hardening{i}", stress))  # fmt: skip
            materials.block(f"stress{i}", type=f"{ad}ComputeMultipleInelasticStress", block=where,
                            inelastic_models=f"plasticity{i}")  # fmt: skip
        else:
            kind = ("ComputeStVenantKirchhoffStress" if lagrangian
                    else "ComputeFiniteStrainElasticStress" if large or incremental
                    else "ComputeLinearElasticStress")  # fmt: skip
            materials.block(f"stress{i}", type=ad + kind, block=where,
                            **({"large_kinematics": True} if lagrangian else {}))  # fmt: skip
            if plastic:  # no plastic strain here, so the outputs cover every body
                materials.block(f"elastic{i}", type=f"{ad}GenericConstantRankTwoTensor",
                                block=where, tensor_name="plastic_strain",
                                tensor_values="'0 0 0 0 0 0 0 0 0'")  # fmt: skip
        if thermal:  # alpha is Puzzle's secant coefficient from the reference temperature
            refuse_expansion_tables(m, comp, "MOOSE")  # ADR 0117
            (alpha,) = _need(m, p, "thermal_expansion")
            materials.block(f"expansion{i}", type=f"{ad}ComputeThermalExpansionEigenstrain",
                            block=names[a.selection], temperature="temperature",
                            thermal_expansion_coeff=alpha, stress_free_temperature=reference,
                            eigenstrain_name="thermal_eigenstrain")  # fmt: skip
    if plastic:
        _accumulated(inp, [names[a.selection] for a, m in assigned
                           if m.models.plasticity is not None], order, ad)  # fmt: skip
    _structural_bcs(inp, project, comp, features, mesh, names, length, stress, ramped, large)
    _body_loads(inp, project, comp, [f for f in features if f.type in BODY], names, length,
                stress, ramped)  # fmt: skip
    return large


def _structural_bcs(
    inp: Input,
    project,
    comp,
    features,
    mesh,
    names,
    length: float = 1.0,
    stress: float = 1.0,
    ramped: bool = False,
    large: bool = False,
) -> None:
    """Supports, prescribed displacements, forces and pressures (`_solid`, `_poro_solid`)."""
    axes = ("x", "y", "z")
    hold = {"preset": False} if _held_by_residual(project, comp) else {}
    bcs = inp["BCs"]
    for k, f in enumerate(features, start=1):
        where = names[f.selection]
        if f.type == "fixed":
            for a in axes:
                bcs.block(f"bc{k}_{a}", type="DirichletBC", variable=f"disp_{a}",
                          boundary=where, value=0.0, **hold)  # fmt: skip
        elif f.type == "displacement":
            for a in axes:
                if a in f.values:
                    value = f.values[a].to_si() * length
                    if ramped and value:
                        bcs.block(f"bc{k}_{a}", type="FunctionDirichletBC",
                                  variable=f"disp_{a}", boundary=where,
                                  function=_ramp(inp, f"bc{k}_{a}", value), **hold)  # fmt: skip
                    else:
                        bcs.block(f"bc{k}_{a}", type="DirichletBC", variable=f"disp_{a}",
                                  boundary=where, value=value, **hold)  # fmt: skip
        elif f.type == "force":  # spread as a traction over the face's area
            area = surface_area(mesh.groups[f.selection], mesh)
            for a in axes:
                value = f.values[a].to_si() if a in f.values else 0.0
                if value and f.amplitude is not None:
                    bcs.block(f"bc{k}_{a}", type="FunctionNeumannBC", variable=f"disp_{a}",
                              boundary=where,
                              function=_amplitude(inp, project, f, f"bc{k}_{a}",
                                                  value / area * stress))  # fmt: skip
                elif value and ramped:
                    bcs.block(f"bc{k}_{a}", type="FunctionNeumannBC", variable=f"disp_{a}",
                              boundary=where,
                              function=_ramp(inp, f"bc{k}_{a}", value / area * stress))  # fmt: skip
                elif value:
                    bcs.block(f"bc{k}_{a}", type="NeumannBC", variable=f"disp_{a}",
                              boundary=where, value=value / area * stress)  # fmt: skip
    pressures = [(k, f) for k, f in enumerate(features, start=1) if f.type == "pressure"]
    if pressures:  # the Pressure action: one BC per displacement, against the outward normal
        bcs.section("Pressure")
        for k, f in pressures:
            ramp = ({"function": _amplitude(inp, project, f, f"p{k}", 1.0)}
                    if f.amplitude is not None
                    else {"function": _ramp(inp, "ramp", 1.0)} if ramped else {})  # fmt: skip
            bcs.block(f"p{k}", boundary=names[f.selection],
                      factor=f.values["p"].to_si() * stress, use_displaced_mesh=large,
                      **ramp)  # fmt: skip
        bcs.close()


def _poro_solid(inp: Input, project, comp, step, features, mesh, names, order) -> None:
    """The skeleton beside porous flow (the `poroelasticity` coupling): small strain,
    linear elastic, its stress the effective one (sigma' = sigma + alpha p I, tension
    positive). PorousFlow's action adds the stress divergence and the coupling terms
    itself (`porous.write`), so MOOSE's SolidMechanics action, which adds its own, is not
    written; its stresses are projected here per element, as `_solid`'s, for the reader's
    average (`output._averaged`). No reactions: the action's kernels take no save_in."""
    if step.type not in ("stationary", "transient"):
        raise InputError(f"MOOSE's poroelasticity is static or transient (consolidation), "
                         f"not {step.type}", code="unsupported")  # fmt: skip
    if step.settings.get("geometric_nonlinearity"):
        raise InputError("MOOSE's poroelasticity is small strain so far", code="unsupported")
    loads = [f.type for f in features if f.type in BODY]
    if loads:
        raise InputError(f"MOOSE's poroelasticity doesn't take {', '.join(sorted(set(loads)))} "
                         "yet (its fluid has no gravity either: the pressure is above "
                         "hydrostatic)", code="unsupported")  # fmt: skip
    if _touching(comp):
        raise InputError("MOOSE's poroelasticity doesn't take contacts yet", code="unsupported")
    axes = ("x", "y", "z")
    inp["GlobalParams"].set(displacements="'disp_x disp_y disp_z'")
    for a in axes:
        inp["Variables"].block(f"disp_{a}", order=order, family="LAGRANGE")
    materials = inp["Materials"]
    for i, a in enumerate(comp.materials, start=1):
        m = project.get(a.material, Material)
        if m.models.used():
            raise InputError(f"material '{m.name}': MOOSE's poroelasticity is linear elastic "
                             "so far", code="unsupported")  # fmt: skip
        e, nu = _need(m, _properties(m), "youngs_modulus", "poissons_ratio")
        where = names[a.selection]
        materials.block(f"elasticity{i}", type="ComputeIsotropicElasticityTensor",
                        block=where, youngs_modulus=e, poissons_ratio=nu)  # fmt: skip
        materials.block(f"strain{i}", type="ComputeSmallStrain", block=where)
        materials.block(f"stress{i}", type="ComputeLinearElasticStress", block=where)
    outputs = [f"stress_{c}" for c in STRESS]
    for c in STRESS:
        index = {"x": 0, "y": 1, "z": 2}
        inp["AuxVariables"].block(f"stress_{c}", order=order, family="MONOMIAL")
        inp["AuxKernels"].block(f"stress_{c}", type="RankTwoAux", variable=f"stress_{c}",
                                rank_two_tensor="stress", index_i=index[c[0]],
                                index_j=index[c[1]],
                                execute_on="'initial timestep_end'")  # fmt: skip
    inp["Outputs"].block("stresses", type="Exodus", discontinuous=True,
                         file_base=STRESS_FILE, show="'" + " ".join(outputs) + "'")  # fmt: skip
    _structural_bcs(inp, project, comp, features, mesh, names)


def _body_loads(inp: Input, project, comp, loads, names, length: float, stress: float,
                ramped: bool) -> None:  # fmt: skip
    """Gravity, linear acceleration (b = −a) and rotation (centrifugal, ρ ω² times the
    distance from the axis, on the undeformed positions) as a `BodyForce` kernel per
    displacement on the loaded body's block, in force per volume: N/m³ written as
    stress/length (N/mm³ under `MM`, `MPA`). The body must be one a material is on, since
    the mesh's blocks are those (`common.body_load_on_material`); its density is that
    material's. Ramped by t with the other loads in a stepped static step."""
    if not loads:
        return
    kernels = inp["Kernels"]
    density = {a.selection: project.get(a.material, Material) for a in comp.materials}
    for k, f in enumerate(loads, start=1):
        body_load_on_material(comp, f, "MOOSE")
        m = density[f.selection]
        (rho,) = _need(m, _properties(m), "density")
        b = body_load(f)
        where = names[f.selection]
        if b.uniform is not None:
            for a, g in zip("xyz", b.uniform, strict=True):
                if not g:
                    continue
                extra = {"function": _ramp(inp, "ramp", 1.0)} if ramped else {}
                kernels.block(f"body{k}_{a}", type="BodyForce", variable=f"disp_{a}",
                              block=where, value=_number(rho * g * stress / length),
                              **extra)  # fmt: skip
            continue
        if not b.omega:
            continue
        n = np.asarray(b.axis, float)
        c = np.asarray(b.centre, float) * length
        r = [f"({x} - {_number(ci)})" for x, ci in zip("xyz", c, strict=True)]
        along = " + ".join(f"{_number(ni)}*{ri}" for ni, ri in zip(n, r, strict=True) if ni)
        for i, a in enumerate("xyz"):  # the distance from the axis' a component
            term = r[i] + (f" - {_number(n[i])}*({along})" if n[i] and along else "")
            name = f"spin{k}_{a}"
            inp["Functions"].block(name, type="ParsedFunction",
                                   expression=f"'({term}){'*t' if ramped else ''}'")  # fmt: skip
            kernels.block(f"body{k}_{a}", type="BodyForce", variable=f"disp_{a}", block=where,
                          value=_number(rho * b.omega**2 * stress / length**2),
                          function=name)  # fmt: skip


def _check_held_sources(touching, features, mesh: Mesh) -> None:
    """A frictional contact's source nodes can't also be held: the tangential multiplier
    and the support then say the same thing, and Newton's matrix went singular (the
    stack's cap on its symmetry planes: 3e16 at the third iteration, whatever c_tangential
    or line search; converged in 10 without them). Frictionless ones take it (the stack's
    benchmarks hold them so). As Code_Aster's friction (`comm._check_friction`)."""
    held = [f for f in features if f.type in ("fixed", "displacement")]
    for c in touching:
        if c.type != "frictional":
            continue
        source = mesh.groups[c.source].node_ids
        clash = [f.selection for f in held
                 if np.intersect1d(source, mesh.groups[f.selection].node_ids).size]  # fmt: skip
        if clash:
            raise InputError(
                f"contact '{c.name}': its source face {c.source} shares nodes with supports "
                f"on {', '.join(dict.fromkeys(clash))}; with friction MOOSE can't hold a node "
                "by both. Hold those parts away from the interface, swap source and target, "
                "or run the study on CalculiX",
                code="unsupported", path=c.name, details={"conflicts": clash})  # fmt: skip


def _touching(comp) -> list:
    """The frictionless and frictional contacts MOOSE writes (bonded ones are meshed
    conformally: shared nodes, nothing to write)."""
    return [c for c in comp.contacts if c.type in ("frictionless", "frictional")
            and c.thread is None]  # fmt: skip


def _contacts(inp: Input, project, comp, touching, mesh, names, scale: float = 1.0) -> None:
    """Mortar contact (ADR 0111 step 4) on first- and second-order tetrahedra and
    hexahedra (the press fit and the stack on each): the source face secondary, the
    target primary; the normal Lagrange multiplier is the contact pressure at the
    source's nodes, read back as `contact_pressure`. The complementarity's scale
    c_normal turns a gap into a pressure: E over the source face's element size, so both
    terms are alike (`scale`: Pa/m to the units written). Friction: Coulomb's with the
    same scale on the slip."""
    if not touching:
        return
    from puzzle.contact_check import nonconforming, surface

    # dual multipliers on first-order faces (MOOSE's advice for 3D); standard ones on
    # second-order faces, where the dual basis never converged on six-node triangles
    dual = _order(mesh) == "FIRST"
    for c in touching:  # a zone growing along a line chattered on tet10 (Hertz: 19
        # Newton iterations, the residual 1e12..7e12); the press fit and stack didn't
        if not dual and (line := nonconforming(c, mesh)) is not None:
            raise InputError(
                f"contact '{c.name}': its source face ({c.source}) is curved and meets its "
                "target along a line or at a point (as a cylinder or ball on a plate); "
                "MOOSE's contact converges on such faces only on a first-order mesh: set "
                "the mesh recipe's element order to 1 (and refine the contact), or run the "
                "study on CalculiX", code="unsupported", details=line)  # fmt: skip

    stiffest = scale * max(_properties(project.get(a.material, Material)).get("youngs_modulus",
                           0.0) for a in comp.materials)  # fmt: skip
    block = inp["Contact"]
    for i, c in enumerate(touching, start=1):
        face = surface(mesh, c.source)
        size = float(np.median(face.sizes)) if face is not None and len(face.sizes) else 1e-3
        block.section(f"c{i}").set(
            primary=names[c.target], secondary=names[c.source], formulation="mortar",
            model="coulomb" if c.type == "frictional" else "frictionless",
            c_normal=stiffest / size, use_dual=dual)  # fmt: skip
        if c.type == "frictional":
            block.set(friction_coefficient=float(c.friction), c_tangential=stiffest / size)
        block.close()


def _multipliers(touching) -> list[str]:
    """Each contact's Lagrange multipliers, as MOOSE's Contact action names them."""
    out = []
    for i, c in enumerate(touching, start=1):
        out.append(f"c{i}_normal_lm")
        if c.type == "frictional":
            out += [f"c{i}_tangential_lm", f"c{i}_tangential_3d_lm"]
    return out


def _gap_heat(inp: Input, conducting, touching, names, order, displaced=False,
              closed_above=0.0, units: Units = SI,
              pressures: dict | None = None) -> dict:  # fmt: skip
    """Heat across each contact with a conductance h (ADR 0111): MOOSE's mortar
    `ModularGapConductanceConstraint`, a multiplier (the flux) on the source's face, with
    `GapFluxModelSimple` at k = h in a study of heat alone, plus
    `GapFluxModelPressureDependentConduction` for the part following the contact pressure
    (the structure solved beside it). With the structure, h passes only where the faces
    touch, as CalculiX's: the same pressure model fed a flag, 1 where the pressure passes
    `closed_above`. The faces' lower-dimensional blocks are the mechanical contact's where
    there is one, else made from the face sets. `pressures`: a contact source face's
    pressure variable taken from a structure study (ADR 0111, MultiApps), made here on the
    gap's block; returns those exchanges' ends (`multiapp.write`)."""
    ends: dict = {}
    if not conducting:
        return ends
    # on the undeformed faces, as the conduction is under small strain (the deformed ones
    # gave +1e-4 from the faces' Poisson growth); deformed under large deflection. MOOSE
    # wants the constraint and its models on one mesh, so it is said on each.
    where = {"use_displaced_mesh": bool(displaced)}
    mesh, last = inp["Mesh"], "file"
    for i, c in enumerate(conducting, start=1):
        mech = next((j for j, t in enumerate(touching, start=1) if t is c), None)
        if mech is not None:
            subdomains = {"secondary": f"c{mech}_secondary_subdomain",
                          "primary": f"c{mech}_primary_subdomain"}  # fmt: skip
        else:
            subdomains = {}
            for side, face, at in (("secondary", c.source, 0), ("primary", c.target, 1)):
                subdomains[side] = f"gap{i}_{side}"
                mesh.block(f"gap{i}_{side}", type="LowerDBlockFromSidesetGenerator",
                           input=last, sidesets=names[face], new_block_id=20000 + 2 * i + at,
                           new_block_name=subdomains[side])  # fmt: skip
                last = f"gap{i}_{side}"
        inp["Variables"].block(f"gap{i}_flux", order=order, family="LAGRANGE",
                               block=subdomains["secondary"])  # fmt: skip
        pressure = f"c{mech}_normal_lm" if mech is not None else None
        taken = (pressures or {}).get(c.source)
        if taken is not None:  # set by the coupled study's transfer each pass
            pressure = taken
            inp["AuxVariables"].block(taken, order=order, family="LAGRANGE",
                                      block=subdomains["secondary"])  # fmt: skip
            ends[taken.removeprefix("in")] = {"variable": taken,
                                              "block": subdomains["secondary"]}  # fmt: skip
        models = []  # MOOSE sums the fluxes of the models listed
        pressed = dict(temperature="temperature", primary_conductivity=1.0,
                       secondary_conductivity=1.0, primary_hardness=1.0,
                       secondary_hardness=1.0, boundary=names[c.target], **where)  # fmt: skip
        if c.conductance is not None and pressure is not None:
            # s k_h P / H_h ΔT with k = H = 1, s = h and P the flag: h ΔT where touching
            flag = f"gap{i}_closed"
            inp["AuxVariables"].block(flag, order=order, family="LAGRANGE",
                                      block=subdomains["secondary"])  # fmt: skip
            inp["AuxKernels"].block(
                flag, type="ParsedAux", variable=flag, coupled_variables=pressure,
                expression=[f"if({pressure}>{_number(closed_above)},1,0)"],
                execute_on=["linear", "nonlinear", "timestep_end"])  # fmt: skip
            models.append(f"gap{i}_touching")
            inp["UserObjects"].block(
                f"gap{i}_touching", type="GapFluxModelPressureDependentConduction",
                contact_pressure=flag, scaling_coefficient=c.conductance.to_si() * units.flux,
                **pressed)  # fmt: skip
        elif c.conductance is not None:
            # its flux is k ΔT / max(gap, min_gap), k a gas's conductivity: with min_gap
            # 1 m past any gap between touching faces, k = h × 1 m gives h ΔT
            models.append(f"gap{i}")
            gap = GAP_SCALE * units.length
            inp["UserObjects"].block(f"gap{i}", type="GapFluxModelSimple",
                                     temperature="temperature",
                                     k=c.conductance.to_si() * units.flux * gap, min_gap=gap,
                                     boundary=names[c.target], **where)  # fmt: skip
        if c.conductance_per_pressure is not None:
            # s k_h p / H_h ΔT (harmonic means; zero where p <= 0): k = H = 1 leaves s p ΔT,
            # p the mechanical contact's normal multiplier
            models.append(f"gap{i}_pressed")
            inp["UserObjects"].block(
                f"gap{i}_pressed", type="GapFluxModelPressureDependentConduction",
                contact_pressure=pressure,
                scaling_coefficient=c.conductance_per_pressure.to_si() * units.flux
                / units.stress, **pressed)  # fmt: skip
        inp["Constraints"].block(
            f"gap{i}", type="ModularGapConductanceConstraint", variable=f"gap{i}_flux",
            secondary_variable="temperature", gap_flux_models=models,
            primary_boundary=names[c.target], primary_subdomain=subdomains["primary"],
            secondary_boundary=names[c.source],
            secondary_subdomain=subdomains["secondary"], **where)  # fmt: skip
    # the multipliers live on faces with no kernel or material of their own
    inp["Problem"].set(kernel_coverage_check=False, material_coverage_check=False)
    return ends


def _heat(inp: Input, project, comp, step, features, names, order, block=None,
          displaced: bool | None = None, units: Units = SI) -> None:  # fmt: skip
    """Conduction; `block`: the bodies, when contact adds lower-dimensional blocks;
    `displaced`: on the deformed mesh or not, said when there are displacements."""
    heat = next(ph for ph in comp.physics if ph.type == "heat_transfer")
    transient = step.type == "transient"
    if step.type not in ("stationary", "transient"):
        raise InputError(f"MOOSE writes steady and transient heat so far, not {step.type}",
                         code="unsupported")  # fmt: skip
    where = {"block": block} if block else {}
    inp["Variables"].block("temperature", order=order, family="LAGRANGE",
                           initial_condition=initial_temperature(heat), **where)  # fmt: skip
    kernels = inp["Kernels"]
    on = {} if displaced is None else {"use_displaced_mesh": displaced}
    kernels.block("conduction", type="HeatConduction", variable="temperature", **where, **on)
    if transient:
        kernels.block("storage", type="HeatConductionTimeDerivative", variable="temperature",
                      **where, **on)  # fmt: skip
    materials = inp["Materials"]
    for i, a in enumerate(comp.materials, start=1):
        m = project.get(a.material, Material)
        if thermal_tables(m, comp):
            raise InputError(
                f"material '{m.name}': MOOSE takes single values so far; set the physics' "
                "temperature_dependent_materials to false", code="unsupported")  # fmt: skip
        if m.models.anisotropic_conductivity is not None:
            raise InputError(f"material '{m.name}': anisotropic conductivity isn't written "
                             "for MOOSE yet", code="unsupported")  # fmt: skip
        p = _properties(m)
        (k,) = _need(m, p, "thermal_conductivity")
        values = {"thermal_conductivity": k * units.conductivity}
        if transient:
            rho, cp = _need(m, p, "density", "specific_heat")
            values["specific_heat"] = cp * units.specific_heat
            materials.block(f"density{i}", type="GenericConstantMaterial",
                            block=names[a.selection], prop_names="density",
                            prop_values=rho * units.density)  # fmt: skip
        materials.block(f"conduction{i}", type="HeatConductionMaterial",
                        block=names[a.selection], **values)  # fmt: skip
    bcs = inp["BCs"]
    for k, f in enumerate(features, start=1):
        where = names[f.selection]
        if f.type == "temperature":
            bcs.block(f"t{k}", type="DirichletBC", variable="temperature", boundary=where,
                      value=f.values["T"].to_si())  # fmt: skip
        elif f.type == "heat_flux":  # into the body: k dT/dn (outward) = q
            bcs.block(f"t{k}", type="NeumannBC", variable="temperature", boundary=where,
                      value=f.values["q"].to_si() * units.flux)  # fmt: skip
        elif f.type == "convection":
            bcs.block(f"t{k}", type="ConvectiveHeatFluxBC", variable="temperature",
                      boundary=where, T_infinity=f.values["T_inf"].to_si(),
                      heat_transfer_coefficient=f.values["h"].to_si() * units.flux)  # fmt: skip


def _currents(inp: Input, project, comp, features, names, order, joule: bool,
              units: Units = SI) -> None:  # fmt: skip
    """Direct current: div(sigma grad V) = 0 in the conductors; `joule`: sigma |grad V|^2
    heats the temperature solved beside it (ADR 0111 step 4)."""
    inp["Variables"].block("potential", order=order, family="LAGRANGE")
    kernels = inp["Kernels"]
    kernels.block("current", type="ADMatDiffusion", variable="potential",
                  diffusivity="electrical_conductivity")  # fmt: skip
    if joule:
        kernels.block("joule", type="ADJouleHeatingSource", variable="temperature",
                      elec="potential")  # fmt: skip
    materials = inp["Materials"]
    for i, a in enumerate(comp.materials, start=1):
        m = project.get(a.material, Material)
        (sigma,) = _need(m, _properties(m), "electrical_conductivity")
        materials.block(f"electric{i}", type="ADGenericConstantMaterial",
                        block=names[a.selection], prop_names="electrical_conductivity",
                        prop_values=sigma * units.electrical_conductivity)  # fmt: skip
    bcs = inp["BCs"]
    for k, f in enumerate(features, start=1):
        value = 0.0 if f.type == "ground" else f.values["V"].to_si() if "V" in f.values else 0.0
        bcs.block(f"e{k}", type="DirichletBC", variable="potential",
                  boundary=names[f.selection], value=value)  # fmt: skip
