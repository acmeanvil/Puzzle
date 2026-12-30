"""Write a CalculiX .inp deck from a study and its solver-neutral mesh.

Units are SI throughout (m, kg, s, N, Pa, K). Feature values the writer reads:

| Feature | Values |
| --- | --- |
| fixed | none |
| displacement | any of x, y, z (length) |
| force | any of x, y, z (total force over the selection) |
| pressure | p (positive pushes into the surface) |
| temperature | T |
| heat_flux | q (positive into the body) |
| convection | h (W/(m^2 K)), T_inf |

Solve step settings: `modes` (int, modal, default 10); `time_step` and `end_time`
(transient).
"""

from __future__ import annotations

import re
from contextvars import ContextVar

import numpy as np

from puzzle.adapters.base import refuse_inputs
from puzzle.adapters.calculix import spring_beams
from puzzle.adapters.calculix.spring_beams import SpringBeams
from puzzle.adapters.common import (
    BODY_LOADS,
    CLOSED,
    DRIVEN,
    HEAT_SOURCES,
    HOLDING,
    LOCKED,
    PRETENSION,
    STRUCTURAL,
    THERMAL,
    VECTOR_LOADS,
    FaceLookup,
    InputError,
    as_planar,
    body_forces,
    body_load,
    bolt_end_temperatures,
    bolt_growth,
    check_contacts,
    check_expansion_scope,
    check_pretension_steps,
    computed_modes,
    consistent_faces,
    fastener_values,
    feature_vector,
    flux_sources,
    globalize,
    held_components,
    initial_temperature,
    nodal_edge_forces,
    nodal_traction,
    plane_thickness,
    pressure_forces,
    pretension_states,
    rayleigh,
    remote_load,
    remote_values,
    rigid_motion,
    section_cuts,
    surface_area,
    surface_blocks,
    thermal_tables,
    time_scheme,
    traction_forces,
)
from puzzle.adapters.settings import STEPPING
from puzzle.fortran import fortran_float
from puzzle.materials import expansion as expansion_tables
from puzzle.mesh.mesh import Mesh
from puzzle.model.schema import Component, Feature, Material, Project, SolveStep, Study

ROOM_K = 293.15

# Puzzle element -> (CalculiX type, node reorder from Gmsh order or None).
# Gmsh numbers the tet10 edge nodes (0-1, 1-2, 2-0, 0-3, 2-3, 1-3); CalculiX ends with (1-3, 2-3).
ELEMENTS = {
    "tet4": ("C3D4", None),
    "tet10": ("C3D10", [0, 1, 2, 3, 4, 5, 6, 7, 9, 8]),
    "hex8": ("C3D8", None),
    # Revolved bolts (ADR 0077): Gmsh lists a 20-node hexahedron's edges 0-1, 0-3, 0-4,
    # 1-2, 1-5, 2-3, 2-6, 3-7, 4-5, 4-7, 5-6, 6-7; CalculiX the bottom ring, the top
    # ring, then the uprights. Likewise the 15-node prism.
    "hex20": ("C3D20", [0, 1, 2, 3, 4, 5, 6, 7, 8, 11, 13, 9, 16, 18, 19, 17, 10, 12, 14, 15]),
    "wedge6": ("C3D6", None),
    "wedge15": ("C3D15", [0, 1, 2, 3, 4, 5, 6, 9, 7, 12, 14, 13, 8, 10, 11]),
    # Beams (ADR 0027): Gmsh's line3 lists its ends then its middle; B32 runs end-mid-end.
    "line2": ("B31", None),
    "line3": ("B32", [0, 2, 1]),
    # Shells (ADR 0027): Gmsh's corner-then-edge order is CalculiX's.
    "tri3": ("S3", None),
    "tri6": ("S6", None),
    "quad4": ("S4", None),
    "quad8": ("S8", None),
}
# 2D models (ADR 0048): plane stress, plane strain, axisymmetric, and heat; Gmsh's
# corner-then-edge order is CalculiX's.
PLANAR_ELEMENTS = {
    "plane_stress": {"tri3": "CPS3", "tri6": "CPS6", "quad4": "CPS4", "quad8": "CPS8"},
    "plane_strain": {"tri3": "CPE3", "tri6": "CPE6", "quad4": "CPE4", "quad8": "CPE8"},
    "axisymmetric": {"tri3": "CAX3", "tri6": "CAX6", "quad4": "CAX4", "quad8": "CAX8"},
    # CalculiX has no DC2D elements: its plane-stress ones carry temperature in heat steps.
    "heat": {"tri3": "CPS3", "tri6": "CPS6", "quad4": "CPS4", "quad8": "CPS8"},
    "heat_axisymmetric": {"tri3": "DCAX3", "tri6": "DCAX6", "quad4": "DCAX4", "quad8": "DCAX8"},
}
# Field-driven feature values (ADR 0044) for the deck being written: key -> nodal Field.
GIVEN: ContextVar[dict | None] = ContextVar("calculix_field_values", default=None)
# A field varying in time (ADR 0044): the study's step being written (values keyed
# "key@k" in GIVEN are that step's), each transient history's times ("key@k" -> times),
# and the amplitudes the histories need (history -> card name), written before the steps.
STEP_INDEX: ContextVar[int | None] = ContextVar("calculix_step_index", default=None)
HISTORY_TIMES: ContextVar[dict | None] = ContextVar("calculix_history_times", default=None)
HISTORIES: ContextVar[dict | None] = ContextVar("calculix_histories", default=None)
# The component being written: a 2D model's loads per area or volume need its thickness.
COMPONENT: ContextVar[Component | None] = ContextVar("calculix_component", default=None)
# Beams of open table sections written as springs (ADR 0055, `spring_beams`), numbered.
SPRING_BEAMS: ContextVar[SpringBeams | None] = ContextVar("calculix_spring_beams", default=None)
# ADR 0090 CCX-15: tapped beam-bolt ends' slide nodes, held off their axis in every step
# (model-level *BOUNDARY lines are dropped by a later step's OP=NEW).
THREAD_SLIDES: ContextVar[list | None] = ContextVar("calculix_thread_slides", default=None)
# A temperature load's helpers (ADR 0090 package 6, bolts under temperature): None without
# one; else {"reference": K, "twins": {twin: node}, "solid": [(ids, s, a, b)], "growth":
# [(node, a, b, material, length)]}: pretension twins take their node's temperature, a
# solid fastener's nodes the linear one between its ends, a beam bolt's growth node the
# free thermal growth (`common.bolt_growth`), in each step.
HEAT_HELPERS: ContextVar[dict | None] = ContextVar("calculix_thermal", default=None)
# The contacts whose conductance is written (*GAP CONDUCTANCE: a study solving heat), and
# whether every step solves heat alone (a contact pair's penalty then does nothing).
CONDUCTING: ContextVar[list] = ContextVar("calculix_conducting", default=[])  # noqa: B039
HEAT_ONLY: ContextVar[bool] = ContextVar("calculix_heat_only", default=False)
# Share of a uniform traction carried by each node of a surface element.
NODE_SHARES = {
    "tri3": [1 / 3] * 3,
    "tri6": [0, 0, 0, 1 / 3, 1 / 3, 1 / 3],
    "quad4": [1 / 4] * 4,
    "quad8": [-1 / 12] * 4 + [1 / 3] * 4,  # exact on a parallelogram
}


def reference_temperature(comp: Component) -> float:
    """Where thermal strain is zero: the structural physics' reference_temperature, in K."""
    solid = next((ph for ph in comp.physics if ph.type == "solid_mechanics"), None)
    value = solid.settings.get("reference_temperature") if solid is not None else None
    if value is None:
        return ROOM_K
    return value.to_si() if hasattr(value, "to_si") else float(value)


def set_name(prefix: str, name: str) -> str:
    """A CalculiX set name: letters, digits and underscores, upper case. Signs are kept
    as P and M: box sides "Plate/+z" and "Plate/-z" would otherwise share one set."""
    signed = name.replace("+", "P").replace("-", "M")
    return f"{prefix}_{re.sub(r'[^A-Za-z0-9]+', '_', signed).strip('_').upper()}"


# Set names the deck makes for itself, which a selection's must not take (ADR 0090 CCX-7).
RESERVED_SETS = re.compile(
    r"N_ALL|N_BOLT_GROUND|N_SPRING_GROUND|N_THREAD_SLIDES|N_FASTENER_ENDS|N_FB\d+|E_SPRING\d+|E_GAP\d+"
    r"|E_FASTENER\w*|E_PZBEAM\w*"
)


def check_set_names(comp: Component, mesh: Mesh) -> None:
    """Refuse selections whose CalculiX set names coincide (ADR 0090 CCX-7): `set_name`
    folds case and punctuation, so "P/Top face" and "P/top_face" (or part "A B" with
    selection "C" and part "A" with "B C") were one set, and CalculiX appends a repeated
    *NSET to the first: a hold on one held the union. Names past CalculiX's 80
    characters, and the deck's own (N_ALL, the grounds' sets), are refused too."""
    seen: dict[str, str] = {}
    named = [(prefix, g.name, "selection") for g in mesh.groups.values() for prefix in "NE"]
    named += [(prefix, c.name, "contact") for c in comp.contacts for prefix in ("T", "I", "TH")]
    for prefix, name, what in named:
        written = set_name(prefix, name)
        if RESERVED_SETS.fullmatch(written):
            raise InputError(f"{what} '{name}' is written as {written}, a set CalculiX's deck "
                             "keeps for itself: rename it", code="invalid")  # fmt: skip
        if len(written) > 80:
            raise InputError(f"{what} '{name}' is written as a set name of {len(written)} "
                             "characters; CalculiX takes 80: shorten it",
                             code="invalid")  # fmt: skip
        other = seen.setdefault(written, name)
        if other != name:
            raise InputError(f"{what}s '{other}' and '{name}' are both written as CalculiX set "
                             f"{written} (case and punctuation are not kept), so CalculiX would "
                             "join them: rename one", code="invalid")  # fmt: skip


def _planar_kind(comp: Component, study: Study) -> str | None:
    """Which 2D elements a 2D model is written with (ADR 0048), or None in 3D."""
    if comp.dimension == "3d":
        return None
    solved = set()
    for s in study.solve_steps():
        solved |= set(s.physics) or {p.type for p in comp.physics}
    if solved == {"heat_transfer"}:
        return "heat_axisymmetric" if comp.dimension == "2d_axisymmetric" else "heat"
    if solved != {"solid_mechanics"}:
        raise InputError(
            "a 2D model on CalculiX solves structures or heat, one at a time, not "
            f"{sorted(solved)}",
            code="unsupported",
        )
    return "axisymmetric" if comp.dimension == "2d_axisymmetric" else comp.planar_model


def _refuse_in_2d(comp: Component) -> None:
    """What CalculiX's 2D models don't take here yet (ADR 0048), refused by name."""
    if comp.connectors or comp.beam_sections:
        raise InputError("fasteners and beams are not written in 2D models", code="unsupported")
    for c in comp.contacts:  # no 2D benchmark yet: shared nodes (conformal bonds) only
        if c.thread is not None and comp.dimension == "2d_axisymmetric":  # ADR 0076 step 2
            continue
        if c.capability != "bonded_conformal":
            raise InputError(
                f"contact '{c.name}' ({c.capability}) is not written in 2D models yet",
                code="unsupported",
            )
    for ph in comp.physics:
        for f in ph.features:
            if f.type in ("remote_force", "remote_force_rigid", "remote_displacement") or (
                f.type in ("bolt_pretension", "bolt_adjustment")
            ):
                raise InputError(f"{f.type} is not written in 2D models yet", code="unsupported")


def write_inp(project: Project, study: Study, mesh: Mesh, inputs=()) -> str:
    comp = project.get(study.component, Component)
    as_planar(mesh, comp)
    planar = _planar_kind(comp, study)
    if planar is not None:
        _refuse_in_2d(comp)
    refuse_inputs(
        inputs, "CalculiX", {("load", "temperature"), ("prestress", "stress"), ("feature", "*")}
    )
    # ADR 0044: values from imported fields, on their selections' nodes, by feature key.
    COMPONENT.set(comp)
    SPRING_BEAMS.set(None)  # set once numbered, below
    GIVEN.set({_keyed(i): i.field for i in inputs if i.role == "feature"})
    HISTORY_TIMES.set(
        {  # a transient step's times (s), or a harmonic step's frequencies (Hz)
            _keyed(i): i.times or i.frequencies
            for i in inputs
            if i.role == "feature" and (i.times or i.frequencies)
        }
    )
    HISTORIES.set({})
    THREAD_SLIDES.set([])
    # A temperature field from a thermal study, as a thermal load on structural steps; a
    # body temperature varying in time gives each step its own (ADR 0044).
    temperatures = {i.step: i.field for i in inputs if i.field.name == "temperature"}
    thermal_load = temperatures.get(None, next(iter(temperatures.values()), None))
    HEAT_HELPERS.set({"reference": reference_temperature(comp), "twins": {}, "solid": [],
                      "growth": [], "tables": expansion_tables.tables_on(comp)}
                     if temperatures else None)  # fmt: skip
    if thermal_load is not None:
        from puzzle.adapters.common import check_thermal_helpers

        check_thermal_helpers(comp, "CalculiX")
    check_contacts(comp, CONTACTS, "CalculiX", THREADS)
    check_set_names(comp, mesh)
    touching = [c for c in comp.contacts
                if c.type in PAIRS and c.thread is None]  # fmt: skip
    own = {p.type for p in comp.physics}
    solved = [set(s.physics) or own for s in study.solve_steps()]
    # a contact pair in a heat step passes heat at its conductance, none without one
    heat_only = all(p == {"heat_transfer"} for p in solved)
    # heat and structure in one *COUPLED TEMPERATURE-DISPLACEMENT step each
    coupled = "thermal_expansion" in comp.couplings and all(
        p == {"solid_mechanics", "heat_transfer"} for p in solved)  # fmt: skip
    conducting = [c for c in comp.contacts if c.conducts and c.thread is None]
    if conducting and any("heat_transfer" in p for p in solved) and not (heat_only or coupled):
        raise InputError(
            "CalculiX writes a contact's conductance in studies of heat alone or of heat and "
            "structure solved together, not beside separate structural steps",
            code="unsupported")  # fmt: skip
    for c in conducting:
        if c.conductance_per_pressure is not None and not coupled:
            raise InputError(
                f"contact '{c.name}': a conductance following the contact pressure needs the "
                "structure solved with the heat (add solid mechanics and the thermal_expansion "
                "coupling to the study), or give a constant conductance alone",
                code="unsupported", path=c.name)  # fmt: skip
    if (
        touching
        and not heat_only
        and any(
            s.type != "stationary" or not s.solves("solid_mechanics") or len(set(s.physics)) > 1
            for s in study.solve_steps()
        )
    ):
        raise InputError(
            "CalculiX contact pairs are written for static structural steps and heat steps "
            "only so far",
            code="unsupported",
        )
    CONDUCTING.set(conducting if any("heat_transfer" in p for p in solved) else [])
    HEAT_ONLY.set(heat_only)
    volume_blocks = mesh.region_blocks() if planar else [b for b in mesh.blocks if b.dim == 3]
    for b in volume_blocks:
        if b.element not in ELEMENTS:
            raise InputError(f"CalculiX adapter does not support {b.element} elements yet")
    faces = FaceLookup.build(volume_blocks)
    # ADR 0055: line parts of open table sections become springs, not beam elements.
    springy = spring_beams.build(project, comp, mesh)
    if springy is not None:
        spring_beams.check(project, comp, study, springy, inputs, rayleigh(study))
    sprung = springy.parts if springy is not None else set()
    out: list[str] = ["*HEADING", f"Puzzle study: {study.name}"]

    out.append("*NODE, NSET=N_ALL")
    out += [
        # CalculiX reads at most 20 characters per field: "%.15g" can give 21 (e.g.
        # -8.67361737988404e-19 from OCC round-off) and the value is silently cut.
        # 13 significant digits fit in 19.
        f"{n}, {x:.13g}, {y:.13g}, {z:.13g}"
        for n, (x, y, z) in zip(mesh.node_ids, mesh.coords, strict=True)
    ]

    cuts = _pretension_cuts(comp, mesh)  # bolt sections: elements moved onto twins
    if HEAT_HELPERS.get() is not None:  # a twin is its node at the same place: its temperature
        HEAT_HELPERS.get()["twins"] = {t: n for c in cuts.values() for n, t in c.doubles.items()}
    for part in comp.parts:
        own = mesh.groups[part.name]
        for b in own.blocks(mesh):
            if b.dim != own.dim:  # the part's own elements: solids, beams or shells
                continue
            if part.name in sprung:  # written as springs below (ADR 0055)
                from puzzle.element_choice import choice_for

                if choice_for(comp, mesh, b) is not None:  # ADR 0082: never dropped
                    raise InputError(
                        f"'{part.name}' has an open table section, which CalculiX gets as "
                        "exact Timoshenko springs, not beam elements: an element choice "
                        "can't apply there",
                        code="unsupported",
                    )
                continue
            if planar is not None:
                if b.element not in PLANAR_ELEMENTS[planar]:
                    raise InputError(f"CalculiX has no 2D {b.element} element", code="unsupported")
                ccx_type, order = PLANAR_ELEMENTS[planar][b.element], None
            else:
                if b.element not in ELEMENTS:
                    raise InputError(
                        f"CalculiX has no {b.element} element: its second-order bricks and "
                        "prisms have 20 and 15 nodes, so set the mesh recipe's hexahedron "
                        "nodes to 20",
                        code="unsupported",
                    )
                ccx_type, order = ELEMENTS[b.element]
            from puzzle.element_choice import native

            family = ("solid_2d" if planar is not None else
                      {3: "solid_3d", 2: "shell", 1: "beam"}[b.dim])  # fmt: skip
            chosen = native("calculix", comp, mesh, b, family)  # ADR 0082: per body
            if chosen is not None:
                ccx_type = chosen  # same node order: the R and I variants share it
            if ccx_type == "B32" and _closed_sections(comp, part.name):
                ccx_type = "B32R"  # CalculiX expands BOX and PIPE sections on B32R only
            conn = b.connectivity[:, order] if order else b.connectivity
            for cut in cuts.values():
                rows = np.flatnonzero(np.isin(b.ids, list(cut.moved)))
                if len(rows):
                    conn = conn.copy()
                    conn[rows] = np.vectorize(lambda n, c=cut: c.doubles.get(int(n), n))(conn[rows])
            out.append(f"*ELEMENT, TYPE={ccx_type}, ELSET={set_name('E', part.name)}")
            out += [_row([eid, *nodes]) for eid, nodes in zip(b.ids, conn, strict=True)]

    for group in mesh.groups.values():
        out.append(f"*NSET, NSET={set_name('N', group.name)}")
        out += _chunks(group.node_ids)
        # Beams and shells, or a 2D model's regions: element sets beside the solids.
        written = {id(b) for b in mesh.structural_blocks() + mesh.region_blocks()} - {
            id(b) for name in sprung for b in mesh.groups[name].blocks(mesh)
        }
        blocks = [
            b for b in group.blocks(mesh) if b.dim == group.dim and (b.dim == 3 or id(b) in written)
        ]
        if blocks and group.name not in {p.name for p in comp.parts}:
            ids = np.concatenate([b.ids for b in blocks])
            out.append(f"*ELSET, ELSET={set_name('E', group.name)}")
            out += _chunks(ids)

    out += _materials(
        project,
        comp,
        mesh,
        expansion=thermal_load is not None,
        damping=rayleigh(study),
        sprung=sprung,
    )
    out += _amplitudes(project, comp)
    out += _transforms(project, comp, mesh)
    out += _plane_equations(project, comp, mesh)
    out += _cyclic_equations(comp, mesh, {p.type for p in comp.physics})
    rigid = _rigid_nodes(comp, mesh)
    out += _rigid_bodies(rigid)
    pretension = _pretension_nodes(comp, mesh)
    out += _pretension_sections(mesh, cuts)
    used = len(pretension) + sum(len(c.doubles) for c in cuts.values())
    first = int(mesh.node_ids.max()) + 1 + 2 * len(rigid) + used
    fastener_lines, fastener_nodes, fastener_elems, ends = _fasteners(project, comp, mesh, first)
    tight = [e["pretension"] for e in ends if e["pretension"]]  # (reference node, force)
    out += fastener_lines
    lines, next_node, next_elem = _springs(
        comp,
        mesh,
        first + fastener_nodes,
        int(max(b.ids.max() for b in mesh.blocks)) + 1 + fastener_elems,
    )
    out += lines
    lines, next_node, next_elem = _threads(project, comp, mesh, next_node, next_elem)
    out += lines
    lines, next_node, next_elem = _welds(project, comp, mesh, next_node, next_elem)
    out += lines
    if springy is not None:  # their helper nodes and elements come last
        spring_beams.number(springy, mesh, next_node, next_elem)
        out += spring_beams.lines(springy, mesh)
    SPRING_BEAMS.set(springy)
    out += _contacts(project, comp, mesh, faces)
    out += _initial_stresses(comp, mesh, study, inputs)  # ADR 0044 stage 3

    solve_steps = study.solve_steps()
    if not solve_steps:
        raise InputError(f"study '{study.name}' has no solve steps")
    physics_types = {p.type for p in comp.physics}
    if thermal_load is not None:
        # Thermal strain is alpha (T - T_initial): start at the reference temperature,
        # the helpers that carry one too (pretension twins, solid fasteners' nodes).
        t0 = reference_temperature(comp)
        HEAT_HELPERS.get()["helpers"] = _helper_nodes(out)  # CalculiX wants one at every node
        out += ["*INITIAL CONDITIONS, TYPE=TEMPERATURE", f"N_ALL, {t0}"]
        out += [f"{n}, {t0}" for n in HEAT_HELPERS.get()["helpers"]]
    elif "heat_transfer" in physics_types:
        heat = next(ph for ph in comp.physics if ph.type == "heat_transfer")
        out += ["*INITIAL CONDITIONS, TYPE=TEMPERATURE", f"N_ALL, {initial_temperature(heat)}"]
    yields = plastic(project, comp)
    prestress = _prestress_steps(project, study, inputs)
    check_pretension_steps(comp, solve_steps, "CalculiX")
    # Each pretension's state in each step (common.pretension_states): the replay of a
    # prestress source drives them, and the study's own steps then hold them locked.
    replay_states = _pretension_states(comp, prestress)
    states = _pretension_states(comp, solve_steps, replayed=bool(prestress))
    for number, step in enumerate(prestress, start=1):
        # Large-deformation static step: its stress stiffens the steps after it.
        held = replay_states["features"][number - 1], replay_states["fasteners"][number - 1]
        lines = _step(number, step, comp, mesh, faces, physics_types, thermal_load, yields,
                      project, pretension=(pretension, held[0]),
                      fastener_pretension=(tight, held[1]))  # fmt: skip
        first = lines[0] if "NLGEOM" in lines[0] else lines[0] + ", NLGEOM"
        out += [STEP_TAG.format(0), first, *lines[1:]]
    preloads = _preload_steps(solve_steps)
    for number, step in enumerate(solve_steps, start=len(prestress) + 1):
        index = number - len(prestress)  # the study's own step number (Feature.steps)
        STEP_INDEX.set(index)
        lines = _step(
            number,
            step,
            comp,
            mesh,
            faces,
            physics_types,
            temperatures.get(index, temperatures.get(None)),
            yields,
            project,
            index=index,
            pretension=(pretension, states["features"][index - 1]),
            fastener_pretension=(tight, states["fasteners"][index - 1]),
        )
        perturbs = prestress or index in preloads.values()  # of the stressed state
        if perturbs and "PERTURBATION" not in lines[0]:
            lines = [lines[0] + ", PERTURBATION", *lines[1:]]
        if index in preloads and "NLGEOM" not in lines[0]:  # a buckling step's preload
            lines = [lines[0].replace("*STEP", "*STEP, NLGEOM", 1), *lines[1:]]
        if _modal_based(step):  # its modes first, stored for the superposition (ADR 0041)
            modes = SolveStep(
                type="modal",
                physics=["solid_mechanics"],
                settings={
                    "modes": step.settings.get("modes", 20),
                    "computed_modes": step.settings.get("modes", 20),
                },
            )
            first = _step(number, modes, comp, mesh, faces, physics_types, None, False, project,
                          pretension=(pretension, states["features"][index - 1]),
                          fastener_pretension=(tight, states["fasteners"][index - 1]))  # fmt: skip
            first = [ln for ln in first if not ln.startswith(("*NODE FILE", "*EL FILE", "U"))]
            out += [STEP_TAG.format(0), first[0], "*FREQUENCY, STORAGE=YES", *first[2:]]
        if step.type == "frequency_domain":
            # Exactly the frequencies asked for, a list or a range: one steady-state step
            # each (ADR 0090 CCX-4: a range was written as CalculiX's own, `points` per
            # interval between eigenfrequencies, its log spacing dropped).
            from puzzle.adapters.common import frequency_list

            rest = {k: v for k, v in step.settings.items() if k not in RANGE_KEYS}
            for f in frequency_list(step):
                one = step.model_copy(update={"settings": rest | {"frequencies": f"{f:.12g}"}})
                out.append(STEP_TAG.format(index))
                out += with_settings(_step(
                    number, one, comp, mesh, faces, physics_types,
                    temperatures.get(index, temperatures.get(None)), yields, project,
                    index=index,
                    pretension=(pretension, states["features"][index - 1]),
                    fastener_pretension=(tight, states["fasteners"][index - 1]),
                ), study, step, index)  # fmt: skip
            continue
        out += [STEP_TAG.format(index), *with_settings(lines, study, step, index)]
    STEP_INDEX.set(None)
    _nlgeom_per_step(out)
    if HISTORIES.get():  # ADR 0044: the amplitudes fields varying in time follow
        first = next(i for i, line in enumerate(out) if line.startswith(STEP_TAG[:12]))
        cards = []
        for (times, values), name in HISTORIES.get().items():
            cards.append(f"*AMPLITUDE, NAME={name}")
            cards += [f"{t:.10g}, {v:.10g}" for t, v in zip(times, values, strict=True)]
        out[first:first] = cards
    expert = study.expert_settings.get("calculix", {})
    if "model" in expert:  # pass-through cards for the model, before the first step
        first = next(i for i, line in enumerate(out) if line.startswith(STEP_TAG[:12]))
        out[first:first] = expert_cards("model", expert["model"])
    return "\n".join(out) + "\n"


def _frequency_count(settings: dict) -> int:
    """The modes a *FREQUENCY card asks for: the step's and `MODE_MARGIN` more, except
    with spring beams (ADR 0055), whose massless rotation nodes left ARPACK unable to
    find 15 modes of a 24-element column (info -9999) where 14 were found: there the
    count asked for, a pair perhaps split as before."""
    if "computed_modes" in settings:
        return int(settings["computed_modes"])
    asked = int(settings.get("modes", 10))
    return asked if SPRING_BEAMS.get() is not None else computed_modes(asked)


def _nlgeom_per_step(out: list[str]) -> None:
    """NLGEOM=NO on a step written without NLGEOM after one with it (ADR 0090 package
    6): CalculiX keeps geometric nonlinearity on once a step asks for it, so a linear
    static step after a large-deflection one solved nonlinearly (a cantilever's 2 kN tip
    load: -29.70 mm where the linear step gives -30.39 mm). A PERTURBATION step reads
    the stressed state it perturbs and is left as it is."""
    on = False
    for i, line in enumerate(out):
        if not line.startswith("*STEP"):
            continue
        params = [w.strip().upper() for w in line.split(",")[1:]]
        if "NLGEOM" in params:
            on = True
        elif (
            on and "PERTURBATION" not in params and not any(w.startswith("NLGEOM") for w in params)
        ):
            out[i] = line.replace("*STEP", "*STEP, NLGEOM=NO", 1)
            on = False


# ADR 0023: CalculiX's own settings, and the shared ones in its terms.
SOLVERS = (
    ("CalculiX's choice (PARDISO if built in, else SPOOLES)", "default"),
    ("SPOOLES (direct)", "SPOOLES"),
    ("PARDISO (direct, if built in)", "PARDISO"),
    ("Iterative, Cholesky preconditioner", "ITERATIVE CHOLESKY"),
    ("Iterative, diagonal scaling", "ITERATIVE SCALING"),
)
# Every procedure card a written step may hold (ADR 0090 CCX-5: settings and cards
# placed after the last three were dropped).
PROCEDURES = (
    "*STATIC",
    "*FREQUENCY",
    "*BUCKLE",
    "*DYNAMIC",
    "*HEAT TRANSFER",
    "*STEADY STATE DYNAMICS",
    "*MODAL DYNAMIC",
    "*COUPLED TEMPERATURE-DISPLACEMENT",
)
# Procedures over eigenvectors, where CalculiX has no iterative solver.
EIGEN = ("*FREQUENCY", "*BUCKLE", "*STEADY STATE DYNAMICS", "*MODAL DYNAMIC")
# *CONTROLS, PARAMETERS=TIME INCREMENTATION: I_0, I_R, I_P, I_C (iterations allowed), ...
INCREMENTATION = [4, 8, 9, 16, 10, 4, 0, 5, 0, 0]
# Its second line: D_f (cut-back factor), D_C, D_B, D_A, D_S, D_H, D_D (growth), W_G.
INCREMENT_FACTORS = [0.25, 0.5, 0.75, 0.85, 0.0, 0.0, 1.5, 0.0]
TIME_CONTROLS = ("cutbacks", "cutback_factor", "increase_factor", "reduce_after",
                 "divergence_check_after")  # fmt: skip


def with_settings(lines: list[str], study: Study, step: SolveStep, index: int) -> list[str]:
    """One written step with the study's CalculiX settings placed (ADR 0023): the linear
    solver on its procedure card, *CONTROLS for a tolerance or iteration limit, output
    every n-th increment, then any pass-through cards after the procedure. Only what
    was set is written, so the defaults stay CalculiX's own."""
    from puzzle.adapters.calculix import CalculixAdapter

    own = CalculixAdapter().solver_settings(study)  # unknown keys and bad values refused
    given = step.settings
    out = list(lines)
    solver = own["solver"]
    if solver == "default" and given.get("linear_solver") == "iterative":
        solver = "ITERATIVE CHOLESKY"
    at = next((i for i, line in enumerate(out) if line.startswith(PROCEDURES)), None)
    if at is not None and solver.startswith("ITERATIVE") and out[at].startswith(EIGEN):
        # CalculiX warns and uses its default solver instead (measured, ADR 0090 CCX-5)
        raise InputError(f"CalculiX solves {out[at].split(',')[0][1:].lower()} steps with a "
                         "direct solver only: its iterative ones aren't available there; "
                         "leave the linear solver unset (direct) for this step",
                         code="unsupported")  # fmt: skip
    if at is not None and solver != "default":
        out[at] += f", SOLVER={solver}"
    cards: list[str] = []
    if "tolerance" in given:  # residual and correction, relative (CalculiX: 0.005, 0.01)
        tol = float(given["tolerance"])
        out = _without_card(out, "*CONTROLS, PARAMETERS=FIELD")
        cards += ["*CONTROLS, PARAMETERS=FIELD", f"{tol:.6g}, {tol:.6g}"]
    set_here = study.solver_settings.get("calculix", {})
    if "max_iterations" in given or any(k in set_here for k in TIME_CONTROLS):
        values = list(INCREMENTATION)
        if "max_iterations" in given:
            values[3] = int(given["max_iterations"])
        for key, at_ in (("divergence_check_after", 0), ("reduce_after", 4), ("cutbacks", 7)):
            if key in set_here:
                values[at_] = int(own[key])
        cards += ["*CONTROLS, PARAMETERS=TIME INCREMENTATION", ", ".join(map(str, values))]
        if "cutback_factor" in set_here or "increase_factor" in set_here:
            factors = list(INCREMENT_FACTORS)
            factors[0] = float(own["cutback_factor"])
            factors[6] = float(own["increase_factor"])
            cards.append(", ".join(f"{v:g}" for v in factors))
    expert = study.expert_settings.get("calculix", {})
    for key in ("after_procedure", f"after_procedure:{index}"):
        if key in expert:
            cards += expert_cards(key, expert[key])
    if "output_every" in given:
        n = int(given["output_every"])
        # The prints (reaction totals, fastener forces) thinned alike, so the .dat's
        # blocks pair with the .frd's by order (ADR 0090 CCX-3; both keep the last).
        out = [
            f"{line}, FREQUENCY={n}"
            if line.startswith(("*NODE FILE", "*EL FILE", "*NODE PRINT"))
            else line
            for line in out
        ]
    if (cards or solver != "default") and at is None:  # placed or refused, never dropped
        raise InputError(f"CalculiX step {index} ({step.type}) has no procedure card for its "
                         "settings or pass-through cards", code="unsupported")  # fmt: skip
    if cards and at is not None:
        end = next((i for i in range(at + 1, len(out)) if out[i].startswith("*")), len(out))
        out[end:end] = cards
    return out


def _without_card(lines: list[str], card: str) -> list[str]:
    """`lines` less one card and its data lines."""
    if card not in lines:
        return lines
    i = lines.index(card)
    j = next((k for k in range(i + 1, len(lines)) if lines[k].startswith("*")), len(lines))
    return lines[:i] + lines[j:]


def expert_cards(key: str, text: str) -> list[str]:
    """Pass-through cards (ADR 0023): checked to be cards that can't break the deck's
    step structure, so they are placed as given or refused."""
    lines = [line.rstrip() for line in str(text).replace("\r", "").split("\n") if line.strip()]
    if not lines or not lines[0].startswith("*"):
        raise InputError(f"'{key}': pass-through starts with a card (a line beginning *)",
                         code="invalid")  # fmt: skip
    bad = [ln for ln in lines if ln.upper().startswith(("*STEP", "*END STEP"))]
    if bad:
        raise InputError(f"'{key}': *STEP and *END STEP are Puzzle's to write", code="invalid")
    return lines


EXPERT_KEYS = re.compile(r"^(model|after_procedure(:[1-9]\d*)?)$")


# Before each *STEP: which of the study's solve steps it is (0: a helper, such as a
# replayed prestress step or the modes a superposition reads). CalculiX numbers every
# *STEP; the reader maps its results back with `step_owners`.
STEP_TAG = "** puzzle step {}"


def step_owners(deck: str) -> dict[int, int]:
    """CalculiX's step number -> the study's solve step (0 for helpers), from the tags."""
    owners = [
        int(line.split()[-1]) for line in deck.splitlines() if line.startswith("** puzzle step")
    ]
    return {n: k for n, k in enumerate(owners, start=1)}


def prestress_step_count(project: Project, study: Study, inputs=()) -> int:
    return len(_prestress_steps(project, study, inputs))


def _prestress_steps(project: Project, study: Study, inputs) -> list[SolveStep]:
    """The source study's static steps, replayed before a prestressed study's own.

    CalculiX takes prestress as the stress state of a preceding NLGEOM step, not as a
    field, so the source study is rebuilt from its definition: it must be a static
    structural study on the same component (same mesh, same supports and loads).
    """
    steps: list[SolveStep] = []
    for i in inputs:
        if i.role != "prestress":
            continue
        source = project.get(i.study, Study)
        solves = source.solve_steps()
        if source.component != study.component or [s.type for s in solves] != ["stationary"]:
            raise InputError(
                f"prestress from '{source.name}': CalculiX replays a single static step on "
                "the same component as the prestressed study",
                code="unsupported",
            )
        steps.append(solves[0].model_copy(update={"physics": ["solid_mechanics"]}))
    return steps


def _closed_sections(comp: Component, part: str) -> bool:
    """Whether a line body's sections are boxes or pipes (typed, or table HSS and pipe):
    CalculiX expands those on B32R elements only."""
    from puzzle import sections as tables

    for b in comp.beam_sections:
        if b.selection.split("/", 1)[0] != part:
            continue
        if b.shape in ("box", "tube"):
            return True
        if b.shape == "library" and tables.get(b.standard, b.designation).shape in ("RHS", "CHS"):
            return True
    return False


def _library_section(b) -> tuple[str, list[float]]:
    """A closed table section CalculiX expands (ADR 0055): rectangular HSS as BOX and
    round HSS or pipe as PIPE, of the design wall. Open shapes never come here: their
    parts are written as exact springs (`spring_beams`), since CalculiX's U1 beam would
    give their torsion G (I11 + I22) / L, far stiffer than G J."""
    from puzzle import sections as tables

    sec = tables.get(b.standard, b.designation)
    t = sec.sizes.get("tdes") or sec.sizes.get("t")
    if sec.shape == "RHS" and t:
        return "BOX", [sec.sizes["B"], sec.sizes["Ht"], t, t, t, t]
    if sec.shape == "CHS":
        od = sec.sizes["OD"]
        wall = t or (od - sec.sizes["ID"]) / 2
        return "PIPE", [od / 2, wall]
    raise InputError(f"CalculiX can't expand {b.designation} into a solid", code="unsupported")


def _beam_sections(comp: Component, mesh: Mesh, selection: str, material: str) -> list[str]:
    """*BEAM SECTION for each section on a line body (ADR 0027). CalculiX expands beams
    into solids: a round section's CIRC takes its diameter twice, and needs B32."""
    part = selection.split("/", 1)[0]
    mine = [b for b in comp.beam_sections if b.selection.split("/", 1)[0] == part]
    if not mine:
        raise InputError(
            f"the line body '{selection}' has no beam section: add one "
            "(the component's Add beam section…)",
            code="invalid",
        )
    out = []
    for b in mine:
        group = mesh.groups.get(b.selection)
        if group is None:
            raise InputError(f"a beam section names '{b.selection}', which is not meshed")
        quadratic = all(blk.element == "line3" for blk in group.blocks(mesh) if blk.dim == 1)
        if b.shape == "library":  # ADR 0055: closed shapes expand; open ones can't
            kind, sizes = _library_section(b)
        elif b.shape == "rectangle":
            kind, sizes = "RECT", [b.width.to_si(), b.height.to_si()]
        elif b.shape == "circle":
            if not quadratic:
                raise InputError(
                    "CalculiX takes round beam sections on second-order beams: set the "
                    "mesh recipe's element order to 2",
                    code="unsupported",
                )
            d = b.diameter.to_si()
            kind, sizes = "CIRC", [d, d]
        elif b.shape == "tube":
            kind, sizes = "PIPE", [b.diameter.to_si() / 2, b.thickness.to_si()]
        else:
            t = b.thickness.to_si()
            kind, sizes = "BOX", [b.width.to_si(), b.height.to_si(), t, t, t, t]
        if kind in ("BOX", "PIPE") and not quadratic:
            raise InputError(
                "CalculiX takes box and pipe beam sections on second-order beams (B32R): "
                "set the mesh recipe's element order to 2",
                code="unsupported",
            )
        out += [
            f"*BEAM SECTION, ELSET={set_name('E', b.selection)}, MATERIAL={material}, "
            f"SECTION={kind}",
            ", ".join(f"{v:.10g}" for v in sizes),
            ", ".join(f"{v:.10g}" for v in b.orientation),
        ]
    return out


def _shell_sections(comp: Component, mesh: Mesh, selection: str, material: str) -> list[str]:
    """*SHELL SECTION for each thickness on a sheet body (ADR 0027 shells). CalculiX
    expands shells into a layer of solids; OFFSET is in thicknesses, as ours."""
    part = selection.split("/", 1)[0]
    mine = [s for s in comp.shell_sections if s.selection.split("/", 1)[0] == part]
    if not mine:
        raise InputError(
            f"the sheet body '{selection}' has no thickness: add one "
            "(the component's Add shell thickness…)",
            code="invalid",
        )
    if any(b.element == "tri3" for b in mesh.shell_blocks()):
        # S3 expands into one layer of wedges, which lock in bending: a simply supported
        # plate came out 70 % too stiff.
        raise InputError(
            "CalculiX's three-node shells are far too stiff in bending: set the mesh "
            "recipe's element order to 2 for sheet bodies",
            code="unsupported",
        )
    out = []
    for s in mine:
        if s.selection not in mesh.groups:
            raise InputError(f"a shell thickness names '{s.selection}', which is not meshed")
        offset = f", OFFSET={s.offset:.6g}" if s.offset else ""
        if s.fields:  # ADR 0044 stage 3: a thickness per node, from an imported field
            out += _nodal_thickness(s, mesh, material, offset)
            continue
        out += [
            f"*SHELL SECTION, ELSET={set_name('E', s.selection)}, MATERIAL={material}{offset}",
            f"{s.thickness.to_si():.10g}",
        ]
    return out


def _on_shell_edge(mesh: Mesh, group) -> bool:
    """An edge selection of a shell body: a force there spreads along its length."""
    return group.dim == 1 and bool(mesh.shell_blocks()) and set(
        int(n) for n in group.node_ids) <= mesh.shell_nodes()  # fmt: skip


def _on_shells(mesh: Mesh, group) -> bool:
    shells = {id(b) for b in mesh.shell_blocks()}
    return any(id(b) in shells for b in group.blocks(mesh) if b.dim == 2)


def _beam_nodes(mesh: Mesh) -> set[int]:
    """Nodes with rotations: on beams and shells (ADR 0027)."""
    return mesh.beam_nodes() | mesh.shell_nodes()


def _materials(
    project: Project,
    comp: Component,
    mesh: Mesh,
    expansion: bool = False,
    damping=None,
    sprung: set[str] = frozenset(),
) -> list[str]:
    out: list[str] = []
    for i, assignment in enumerate(comp.materials, start=1):
        material = project.get(assignment.material, Material)
        group = mesh.groups.get(assignment.selection)
        shell = group is not None and group.dim == 2 and _on_shells(mesh, group)
        region = group is not None and group.dim == 2 and mesh.planar  # ADR 0048
        if group is None or (group.dim not in (1, 3) and not shell and not region):
            raise InputError(
                f"material '{material.name}' must be assigned to bodies, line bodies or "
                f"sheet bodies, not '{assignment.selection}'"
            )
        name = f"M{i}"
        graded = _graded(assignment)
        if graded:  # ADR 0044 stage 3: elements binned by a property from a field
            out += _graded_materials(assignment, material, graded, comp, mesh, name, expansion,
                                     damping)  # fmt: skip
            continue
        out += [f"*MATERIAL, NAME={name}"] + _material_cards(material, comp, expansion)
        if damping is not None:  # Rayleigh damping for structural dynamics (ADR 0041)
            out.append(f"*DAMPING, ALPHA={damping[0]:.10g}, BETA={damping[1]:.10g}")
        directed = (
            material.models.orthotropic_elasticity or material.models.anisotropic_conductivity
        )
        if directed is not None and group.dim == 3:  # its directions (ADR 0049)
            out += _orientation(project, assignment, material, f"OR{i}")
        elif directed is not None and (
            assignment.axes is not None
            or tuple(directed.axis1) != (1.0, 0.0, 0.0)
            or tuple(directed.axis2) != (0.0, 1.0, 0.0)
        ):  # ADR 0090 CCX-6: the constants went on in global axes, without a word
            kind = "2D regions" if region else "shells" if shell else "beams"
            raise InputError(
                f"material '{material.name}': CalculiX writes material directions on solid "
                f"bodies only so far, not on {kind} ('{assignment.selection}'); give its "
                "constants in the global x, y, z axes", code="unsupported")  # fmt: skip
        elif assignment.axes is not None:
            raise InputError(
                f"material '{material.name}' has no directions for its axes to set "
                "(an orthotropic or anisotropic model)",
                code="invalid",
            )
        if group.dim == 3 or region:
            orient = f", ORIENTATION=OR{i}" if directed is not None and group.dim == 3 else ""
            out.append(
                f"*SOLID SECTION, ELSET={set_name('E', assignment.selection)}, MATERIAL={name}"
                + orient
            )
            if region and not mesh.axisymmetric:  # plane stress: the part's thickness
                part = assignment.selection.split("/", 1)[0]
                out.append(f"{plane_thickness(comp, part):.10g}")
        elif group.dim == 2:
            out += _shell_sections(comp, mesh, assignment.selection, name)
        elif assignment.selection.split("/", 1)[0] not in sprung:  # springs take no section
            out += _beam_sections(comp, mesh, assignment.selection, name)
    if not comp.materials:
        raise InputError(f"component '{comp.name}' has no material assignments")
    return out


def _material_cards(m: Material, comp: Component, expansion: bool = False) -> list[str]:
    p = {k: q.to_si() for k, q in m.properties.items()}
    types = {ph.type for ph in comp.physics}
    cards: list[str] = []

    def need(*keys: str) -> list[float]:
        missing = [k for k in keys if k not in p]
        if missing:
            raise InputError(f"material '{m.name}' is missing {', '.join(missing)}")
        return [p[k] for k in keys]

    ortho = m.models.orthotropic_elasticity
    hyper = m.models.hyperelasticity
    if "solid_mechanics" in types and hyper is not None:  # ADR 0111: rubber-like
        if ortho is not None or m.models.plasticity is not None:
            raise InputError(f"material '{m.name}': a hyperelastic material takes no "
                             "plasticity or material axes here", code="unsupported")  # fmt: skip
        if hyper.d1 <= 0.0:  # no hybrid elements in CalculiX: fully incompressible locks
            raise InputError(
                f"material '{m.name}': CalculiX needs a compressible hyperelastic material "
                "(D1 > 0; 2/D1 is the bulk modulus, about 1000 times the shear modulus "
                "2 (C10 + C01) for a rubber); FEniCSx solves D1 = 0 in displacement and "
                "pressure", code="unsupported")  # fmt: skip
        cards += _hyperelastic_cards(hyper)
        if "density" in p:
            cards += ["*DENSITY", f"{p['density']:.10g}"]
    elif "solid_mechanics" in types and ortho is not None:  # in the material axes (ADR 0049)
        o = ortho
        cards += ["*ELASTIC, TYPE=ENGINEERING CONSTANTS",
                  _row_floats([o.e1, o.e2, o.e3, o.nu12, o.nu13, o.nu23, o.g12, o.g13]),
                  f"{o.g23:.10g}"]  # fmt: skip
        if m.models.plasticity is not None:
            raise InputError(f"material '{m.name}': orthotropic plasticity is not written",
                             code="unsupported")  # fmt: skip
        if "density" in p:
            cards += ["*DENSITY", f"{p['density']:.10g}"]
    elif "solid_mechanics" in types:
        e, nu = need("youngs_modulus", "poissons_ratio")
        cards += ["*ELASTIC", f"{e:.10g}, {nu:.10g}"]
        if m.models.plasticity is not None:  # von Mises, isotropic hardening (ADR 0020)
            cards += _plastic_card(m)
        if "density" in p:
            cards += ["*DENSITY", f"{p['density']:.10g}"]
    if "heat_transfer" in types:
        tables = thermal_tables(m, comp)

        def card(name: str, prop: str, required: bool = False) -> list[str]:
            # A table is one "value, temperature" line per point; CalculiX interpolates.
            if prop in tables:
                return [name, *(f"{v:.10g}, {t:.10g}" for t, v in tables[prop])]
            if prop in p:
                return [name, f"{p[prop]:.10g}"]
            if required:
                need(prop)
            return []

        aniso = m.models.anisotropic_conductivity
        if aniso is not None:  # along the material axes (ADR 0049)
            cards += ["*CONDUCTIVITY, TYPE=ORTHO", _row_floats([aniso.k1, aniso.k2, aniso.k3])]
        else:
            cards += card("*CONDUCTIVITY", "thermal_conductivity", required=True)
        cards += card("*SPECIFIC HEAT", "specific_heat")
        if "*DENSITY" not in cards:
            cards += card("*DENSITY", "density")
    form = expansion_tables.used(m, comp)
    check_expansion_scope(m, comp, "CalculiX")  # ADR 0117: what was measured
    if expansion and "thermal_expansion" not in p and form is None:
        raise InputError(f"a temperature load needs thermal_expansion on material '{m.name}' "
                         "(or an expansion table, with the structural physics' "
                         "temperature-dependent expansion on)")  # fmt: skip
    if ("thermal_expansion" in comp.couplings or expansion) and form is not None:
        # ADR 0117: secant coefficients from ZERO, "alpha, T" a line; CalculiX takes the
        # strain as alpha(T)(T - ZERO) - alpha(T0)(T0 - ZERO), T0 the initial temperature
        # (the reference): exact at each table temperature
        zero, pairs = form
        cards += [f"*EXPANSION, ZERO={zero:.10g}", *(f"{a:.10g}, {t:.10g}" for t, a in pairs)]
    elif ("thermal_expansion" in comp.couplings or expansion) and "thermal_expansion" in p:
        table = m.tables.get("thermal_expansion")
        ref = table.reference_temperature if table and table.reference_temperature else ROOM_K
        cards += [f"*EXPANSION, ZERO={ref:.10g}", f"{p['thermal_expansion']:.10g}"]
    return cards


def _row_floats(values) -> str:
    return ", ".join(f"{v:.10g}" for v in values)


# A higher volumetric term (J - 1)^2i / D_i left out: CalculiX divides by each D_i
# (rubber.f), so it is written huge rather than 0
NO_VOLUME_TERM = 1e30


def _hyperelastic_cards(h) -> list[str]:
    """*HYPERELASTIC for a material's strain energy (ADR 0111), CalculiX's (Abaqus's)
    constants in its order; at most eight a line."""
    if h.model == "neo_hookean":
        return ["*HYPERELASTIC, NEO HOOKE", _row_floats([h.c10, h.d1])]
    if h.model == "mooney_rivlin":
        return ["*HYPERELASTIC, MOONEY-RIVLIN", _row_floats([h.c10, h.c01, h.d1])]
    if h.model == "yeoh":
        values = [h.c10, h.c20, h.c30, h.d1, NO_VOLUME_TERM, NO_VOLUME_TERM]
        return ["*HYPERELASTIC, YEOH", _row_floats(values)]
    if h.model == "arruda_boyce":
        return ["*HYPERELASTIC, ARRUDA-BOYCE", _row_floats([h.mu, h.lambda_m, h.d1])]
    pairs = h.ogden_terms()
    values = [v for pair in pairs for v in pair]
    values += [h.d1] + [NO_VOLUME_TERM] * (len(pairs) - 1)
    rows = [values[i : i + 8] for i in range(0, len(values), 8)]
    return [f"*HYPERELASTIC, OGDEN, N={len(pairs)}"] + [_row_floats(r) for r in rows]


def _orientation(project: Project, assignment, m: Material, name: str) -> list[str]:
    """*ORIENTATION for a material with directions (ADR 0049): the assignment's system
    (Cartesian: its x and y; cylindrical: two points on its axis, so 1 is radial, 2
    tangential, 3 axial), else the material's own axis1 and axis2."""
    from puzzle.model.schema import CoordinateSystem

    if assignment.axes is not None:
        cs = project.get(assignment.axes, CoordinateSystem)
        r, o = cs.orientation(), cs.centre()
        if cs.type == "cylindrical":
            return [
                f"*ORIENTATION, NAME={name}, SYSTEM=CYLINDRICAL",
                _row_floats([*o, *(o + r[:, 2])]),
            ]
        if cs.type == "spherical":
            raise InputError(f"CalculiX takes no spherical material axes ('{cs.name}')",
                             code="unsupported")  # fmt: skip
        return [f"*ORIENTATION, NAME={name}, SYSTEM=RECTANGULAR", _row_floats([*r[:, 0], *r[:, 1]])]
    model = m.models.orthotropic_elasticity or m.models.anisotropic_conductivity
    return [f"*ORIENTATION, NAME={name}, SYSTEM=RECTANGULAR",
            _row_floats([*model.axis1, *model.axis2])]  # fmt: skip


def _plastic_card(m: Material) -> list[str]:
    """*PLASTIC: "true stress, equivalent plastic strain[, temperature]" lines, the
    curves in rising temperature (CalculiX interpolates between them)."""
    curves = sorted(m.models.plasticity.curves, key=lambda c: c.temperature or 0.0)
    if len(curves) > 1 and any(c.temperature is None for c in curves):
        raise InputError(f"material '{m.name}': give every hardening curve its temperature")
    lines = ["*PLASTIC"]
    for c in curves:
        temperature = "" if c.temperature is None else f", {c.temperature:.10g}"
        lines += [f"{s:.10g}, {e:.10g}{temperature}" for e, s in c.points]
    return lines


def plastic(project: Project, comp: Component) -> bool:
    """Whether any of the component's materials yields or is hyperelastic: its static
    steps are stepped."""
    return any(
        isinstance(m := project.objects.get(a.material), Material)
        and (m.models.plasticity or m.models.hyperelasticity)
        for a in comp.materials
    )


def hyperelastic(project: Project | None, comp: Component) -> bool:
    """Whether any of the component's materials is hyperelastic (ADR 0111): its strains
    are large by nature, so its structural steps take large deflection (NLGEOM)."""
    return project is not None and any(
        isinstance(m := project.objects.get(a.material), Material) and m.models.hyperelasticity
        for a in comp.materials
    )


def _step(
    number: int,
    step: SolveStep,
    comp: Component,
    mesh: Mesh,
    faces: FaceLookup,
    physics_types,
    thermal_load=None,
    yields: bool = False,
    project: Project | None = None,
    index: int | None = None,
    pretension=({}, {}),
    fastener_pretension=((), CLOSED),
) -> list[str]:
    """One *STEP; `index` is the study's solve step number, for features applying in some
    steps only; `pretension` (reference nodes, each section's state in this step) and
    `fastener_pretension` (reference nodes and forces, their state) say whether each is
    closed, driven or locked here (common.pretension_states)."""
    solved = set(step.physics) or physics_types
    # Plasticity is nonlinear like contact: the load goes in by increments, each kept.
    lifting = any(f.type == "compression_only_support" for ph in comp.physics for f in ph.features)
    # A thread's unilateral flanks are nonlinear springs: iterated, as lift-off.
    lifting = lifting or any(c.thread is not None and c.type == "frictionless"
                             for c in comp.contacts)  # fmt: skip
    contact = any(c.type in PAIRS and c.thread is None for c in comp.contacts) or (
        (yields or lifting) and step.type == "stationary" and "solid_mechanics" in solved
    )
    nlgeom = bool(step.settings.get("geometric_nonlinearity", False))
    if "solid_mechanics" in solved and hyperelastic(project, comp):
        if step.type not in ("stationary", "transient") or solved != {"solid_mechanics"}:
            raise InputError(  # ADR 0111: claimed only where benchmarked
                f"CalculiX: hyperelastic materials are solved in static and transient "
                f"structural steps here, not {step.type} steps", code="unsupported")  # fmt: skip
        nlgeom = True  # a hyperelastic material's strains are large by nature
    if nlgeom and (solved != {"solid_mechanics"} or step.type not in ("stationary", "transient")):
        raise InputError(  # ADR 0082 decision 6: transient large deflection too
            "geometric_nonlinearity applies to static and transient structural steps",
            code="unsupported",
        )
    # Plasticity, lift-off and large deflection go in at most 1/n of the load at a time
    # (their path matters; each increment's results are kept for a load-deflection
    # curve). Contact alone starts at the full load and CalculiX cuts back only if it
    # must: the bolted bracket took 17 iterations so, against 117 ramped in ten.
    ramped = nlgeom or ((yields or lifting) and step.type == "stationary"
                        and "solid_mechanics" in solved)  # fmt: skip
    increments = int(step.settings.get("increments", 10 if ramped else 1))
    first = float(step.settings.get("initial_increment", 1 / increments))  # fraction of load
    smallest = float(step.settings.get("min_increment", 1e-4 / increments))
    op = ", OP=NEW" if number > 1 else ""
    settings = step.settings

    def setting(key: str) -> float:
        if key not in settings:
            raise InputError(f"{step.type} step needs a '{key}' setting")
        value = settings[key]
        return value.to_si() if hasattr(value, "to_si") else float(value)

    if solved == {"solid_mechanics"}:
        procedure = {
            # Contact is nonlinear: CalculiX steps from `first` (the full load unless ramped).
            # Load stepping set on the step (ADR 0023: increments, first, smallest,
            # fixed) writes the data line even for a linear step.
            "stationary": (
                [
                    "*STATIC, DIRECT" if settings.get("fixed_increments") else "*STATIC",
                    f"{first:.6g}, 1.0, {smallest:.3g}, {1 / increments:.6g}",
                ]
                if contact or nlgeom or any(k in settings for k in STEPPING)
                else ["*STATIC"]
            ),
            # A modal step's own modes and a few more, so a pair is kept whole
            # (`common.whole_pairs`); a superposition's as asked (`computed_modes` set).
            "modal": ["*FREQUENCY", str(_frequency_count(settings))],
            # ADR 0028: load factors on this step's loads, and their mode shapes.
            "buckling": ["*BUCKLE", str(int(settings.get("modes", 4)))],
            # ADR 0041: Newmark with the given increment (DIRECT); ALPHA 0 (CalculiX's
            # default -0.05 damps numerically) unless an HHT alpha is asked for. Under
            # NLGEOM the increment may be cut back, never past the one given, and HHT's
            # alpha defaults to CalculiX's -0.05: undamped Newmark diverged, then crawled
            # at 1e-3 of the step, as a strip swung into its elastica (ADR 0082).
            "transient": [
                f"*DYNAMIC, ALPHA={float(settings.get('hht_alpha', -0.05)):.6g}",
                f"{setting('time_step'):.10g}, {setting('end_time'):.10g}, "
                f"{setting('time_step') / 1e4:.6g}, {setting('time_step'):.10g}",
            ]
            if step.type == "transient" and (nlgeom or yields)  # ADR 0090 CCX-13: yielding
            else [  # needs cut-backs too (a fixed increment diverged past yield)
                f"*DYNAMIC, DIRECT, ALPHA={float(settings.get('hht_alpha', 0.0)):.6g}",
                f"{setting('time_step'):.10g}, {setting('end_time'):.10g}",
            ]
            if step.type == "transient"
            else [],
            # ADR 0041: harmonic response by modal superposition (CalculiX has no direct
            # steady-state dynamics); one frequency per data line pair.
            "frequency_domain": _steady_state(step) if step.type == "frequency_domain" else [],
        }.get(step.type)
        if step.type in ("transient", "frequency_domain"):  # ADR 0041
            from puzzle.adapters.common import check_dynamics

            check_dynamics(step, "CalculiX", modal=_modal_based(step))
        if step.type == "transient" and settings.get("method") == "modal":
            procedure = [  # ADR 0041: modal superposition over the modes stored before
                "*MODAL DYNAMIC",
                f"{setting('time_step'):.10g}, {setting('end_time'):.10g}",
            ] + _modal_damping(step)
        # Reaction forces (RF) let a study sum the support or contact loads.
        outputs = (
            ["*NODE FILE", "U"]
            if step.type in ("modal", "buckling") or _modal_based(step)
            else ["*NODE FILE", "U, RF", "*EL FILE", "S, E" + (", ME, PEEQ" if yields else "")]
        )
        if step.type == "modal" and settings.get("response_spectrum"):
            outputs += ["*EL FILE", "S"]  # each mode's stresses, for the CQC (puzzle.spectra)
        if mesh.structural_blocks() or mesh.planar:  # results at their own nodes
            outputs = [
                f"{line}, OUTPUT=2D" if line in ("*NODE FILE", "*EL FILE") else line
                for line in outputs
            ]
        if (
            any(c.type in PAIRS and c.thread is None for c in comp.contacts)
            and step.type == "stationary"
        ):  # ADR 0056: contact opening and slips, pressure and shears, on slave nodes
            outputs += ["*CONTACT FILE", "CDIS, CSTR"]
        if comp.connectors and step.type not in ("modal", "buckling"):
            # Fastener forces and moments (ADR 0027): the helper nodes' reactions.
            outputs += [f"*NODE PRINT, NSET={FASTENER_ENDS}", "RF"]
        if "U, RF" in outputs:  # each selection's reaction total, printed exactly
            for name in total_sets(mesh):
                outputs += [f"*NODE PRINT, NSET={name}, TOTALS=ONLY", "RF"]
    elif solved == {"heat_transfer"}:
        if step.type == "transient" and time_scheme(step)[0] != "backward_euler":
            raise InputError(
                f"CalculiX steps heat transfer by backward Euler only, not {time_scheme(step)[0]}",
                code="unsupported",
            )
        procedure = {
            "stationary": ["*HEAT TRANSFER, STEADY STATE"],
            # DIRECT keeps the given increment instead of CalculiX's automatic stepping.
            "transient": ["*HEAT TRANSFER, DIRECT"]
            + [f"{setting('time_step'):.10g}, {setting('end_time'):.10g}"]
            if step.type == "transient"
            else [],
        }.get(step.type)
        outputs = ["*NODE FILE", "NT", "*EL FILE", "HFL"]
        if mesh.planar:  # a 2D model's results at its own nodes (ADR 0048)
            outputs = [f"{x}, OUTPUT=2D" if x.startswith("*") else x for x in outputs]
    elif solved == {"solid_mechanics", "heat_transfer"} and "thermal_expansion" in comp.couplings:
        stepped = [k for k in STEPPING if k in settings]
        if stepped:  # ADR 0090 CCX-5: placed or refused, never dropped
            raise InputError(
                f"CalculiX's coupled temperature-displacement step goes in one increment "
                f"here; load stepping ({', '.join(stepped)}) isn't written for it yet",
                code="unsupported")  # fmt: skip
        procedure = (
            ["*COUPLED TEMPERATURE-DISPLACEMENT, STEADY STATE"]
            if step.type == "stationary"
            else None
        )
        outputs = ["*NODE FILE", "U, NT", "*EL FILE", "S, E, HFL"]
        if any(c.type in PAIRS and c.thread is None for c in comp.contacts):
            outputs += ["*CONTACT FILE", "CDIS, CSTR"]  # ADR 0056, as a structural step's
    else:
        raise InputError(
            f"CalculiX can't solve {sorted(solved)} together in one step; set the step's physics, "
            "or add the thermal_expansion coupling for a coupled thermal-structural step"
        )
    if step.type == "buckling" and "shift" in settings:
        raise InputError(
            "CalculiX's *BUCKLE finds the smallest load factors and takes no shift; "
            "remove it, or use Code_Aster",
            code="unsupported",
        )
    if procedure is None:
        raise InputError(
            f"CalculiX adapter does not support {step.type} steps for {sorted(solved)} yet"
        )

    # CalculiX stops after 100 increments per step unless told otherwise.
    # Gap elements (compression-only supports) are switched only in a nonlinear step:
    # without NLGEOM CalculiX solved them once, closed both ways.
    gapped = lifting and step.type == "stationary" and "solid_mechanics" in solved
    head = "*STEP, NLGEOM, INC=10000" if nlgeom or gapped else "*STEP"
    if step.type == "transient":  # every time increment; NLGEOM for large deflection
        head = "*STEP, NLGEOM, INC=1000000" if nlgeom else "*STEP, INC=1000000"
    out = [head] + procedure
    if "heat_transfer" in solved:
        # Temperature tables make heat transfer nonlinear; CalculiX's default field
        # tolerances (0.5% residual, 1% correction) stop short. Linear cases converge at once.
        out += ["*CONTROLS, PARAMETERS=FIELD", "1e-7, 1e-7, 0., 0., 0.02, 1e-5, 1e-3, 1e-8"]
    wanted = (STRUCTURAL if "solid_mechanics" in solved else set()) | (
        THERMAL | HEAT_SOURCES if "heat_transfer" in solved else set()
    )
    features = [
        f
        for ph in comp.physics
        if ph.type in solved
        for f in ph.features
        if f.type in wanted and f.active(index)
    ]
    if step.type == "modal":
        features = [f for f in features if f.type in HOLDING]
    if project is not None:  # Cartesian forces and full displacements in global axes
        features = globalize(project, features)
    if mesh.planar and _modal_based(step):
        features = [_as_edge_pressure(f, mesh, comp) if f.type == "force" else f
                    for f in features]  # fmt: skip
    rigid = _rigid_nodes(comp, mesh)  # the same ids the model section gave them
    nodes, applied = pretension
    extra: dict[str, list[str]] = {}
    if "solid_mechanics" in solved and any(
        f.type in ("elastic_support", "compression_only_support")
        for ph in comp.physics
        for f in ph.features
    ):
        extra["*BOUNDARY"] = ["N_SPRING_GROUND, 1, 3, 0."]  # the springs' grounds
    if "solid_mechanics" in solved and any(c.ground for c in comp.connectors):
        # ADR 0050: bolts to ground end at a node held in all six dofs, in every step.
        extra.setdefault("*BOUNDARY", []).append("N_BOLT_GROUND, 1, 6, 0.")
    if "solid_mechanics" in solved and THREAD_SLIDES.get():
        extra.setdefault("*BOUNDARY", []).append("N_THREAD_SLIDES, 2, 3, 0.")
    if "solid_mechanics" in solved:  # beam bolts' thermal growth, held in every step
        moving = step.type not in ("modal", "buckling", "frequency_domain")
        growth = _growth_rows(thermal_load, HEAT_HELPERS.get(), moving)
        if growth:
            extra.setdefault("*BOUNDARY", []).extend(growth)
    locked: list[str] = []
    if "solid_mechanics" in solved:  # every step type (common.pretension_states)
        for f in [f for ph in comp.physics for f in ph.features if f.type in PRETENSION]:
            node, state = nodes[id(f)], applied.get(id(f), CLOSED)
            if state == DRIVEN:  # a force, or a length change
                if f.type == "bolt_pretension":
                    force = -f.values["F"].to_si()  # tension pulls the sides together
                    extra.setdefault("*CLOAD", []).append(f"{node}, 1, {force:.10g}")
                else:
                    d = -f.values["d"].to_si()  # an adjustment shortens the bolt
                    extra.setdefault("*BOUNDARY", []).append(f"{node}, 1, 1, {d:.10g}")
            elif state == LOCKED:  # held at the length it reached
                locked.append(f"{node}, 1, 1")
            else:  # closed: no opening, the bolt whole
                extra.setdefault("*BOUNDARY", []).append(f"{node}, 1, 1, 0.")
        tight, state = fastener_pretension  # fasteners' pretension (ADR 0027)
        for node, force in tight:
            if state == DRIVEN:
                extra.setdefault("*CLOAD", []).append(f"{node}, 1, {-force:.10g}")
            elif state == LOCKED:
                locked.append(f"{node}, 1, 1")
            else:
                extra.setdefault("*BOUNDARY", []).append(f"{node}, 1, 1, 0.")
    features = [f for f in features if f.type not in PRETENSION]
    out += _features(features, mesh, faces, op, _amplitude_names(comp), rigid, extra)
    if op:  # a card not written again would keep the step before's loads: clear it
        resets = (["*BOUNDARY", "*CLOAD", "*DLOAD"] if "solid_mechanics" in solved else []) + (
            ["*BOUNDARY", "*CFLUX", "*DFLUX", "*FILM"] if "heat_transfer" in solved else []
        )
        for card in dict.fromkeys(resets):
            if not any(line.startswith(card) for line in out):
                out.append(card + op)
    if locked:  # the pretension force went with the reset; the lock holds the length
        out += ["*BOUNDARY, FIXED", *locked]
    heat = HEAT_HELPERS.get()
    if heat is not None and solved == {"solid_mechanics"} and step.type != "modal":
        out += ["*TEMPERATURE", *_temperature_rows(thermal_load, heat)]
    return out + outputs + ["*END STEP"]


def _helper_nodes(out: list[str]) -> list[int]:
    """Every node written after the mesh's (N_ALL): twins, fasteners', springs' grounds,
    reference nodes. Under a temperature load CalculiX wants a temperature at each
    ("no initial temperature defined in node ..."): the reference, unless they carry
    one (twins, solid fasteners' nodes)."""
    ids, inside = [], False
    for line in out:
        if line.startswith("*"):
            inside = line.upper() == "*NODE"
            continue
        if inside:
            ids.append(int(line.split(",", 1)[0]))
    return ids


def _thermal_helper_nodes() -> list[int]:
    """The helper nodes `_helper_nodes` found (each at the reference unless a twin's or a
    solid fastener's)."""
    heat = HEAT_HELPERS.get()
    return [] if heat is None else list(heat.get("helpers", []))


def _temperature_rows(field, heat: dict) -> list[str]:
    """A step's *TEMPERATURE: the field's nodes, each twin at its node's value, each solid
    fastener's nodes linear between its ends'. A step without a field of its own, in a
    study with one, is at the reference temperature everywhere (CalculiX would keep the
    step before's)."""
    t0 = heat["reference"]
    if field is None:
        return [f"N_ALL, {t0:.10g}", *(f"{n}, {t0:.10g}" for n in _thermal_helper_nodes())]
    known = {int(i): float(v) for i, v in zip(field.ids, field.values[:, 0], strict=True)}
    rows = [f"{n}, {t:.10g}" for n, t in known.items()]
    rows += [f"{t}, {known[n]:.10g}" for t, n in sorted(heat["twins"].items()) if n in known]
    for ids, along, a, b in heat["solid"]:
        ta, tb = bolt_end_temperatures(field, a, b, t0)
        rows += [f"{n}, {ta + s * (tb - ta):.10g}" for n, s in zip(ids, along, strict=True)]
    return rows


def _growth_rows(field, heat: dict | None, moving: bool) -> list[str]:
    """Each beam bolt's free thermal growth in this step (its growth node's dof 1): zero
    where the step has no temperature or doesn't move (a modal step)."""
    if heat is None:
        return []
    rows = []
    for node, a, b, material, length in heat["growth"]:
        grow = 0.0
        if field is not None and moving:
            ta, tb = bolt_end_temperatures(field, a, b, heat["reference"])
            grow = bolt_growth(material, length, ta, tb, heat["reference"],
                               tables=heat.get("tables", False))  # fmt: skip
        rows.append(f"{node}, 1, 1, {grow:.10g}")
    return rows


def _modal_based(step: SolveStep) -> bool:
    """A step CalculiX solves over modes (ADR 0041): harmonic, or modal transient."""
    return step.solves("solid_mechanics") and (
        step.type == "frequency_domain"
        or (step.type == "transient" and step.settings.get("method") == "modal")
    )


def _as_edge_pressure(f: Feature, mesh: Mesh, comp: Component) -> Feature:
    """A 2D edge force in a step solved over modes (ADR 0048): CalculiX loses point
    loads on 2D elements there ("1-D or 2-D elements may cause problems in steady state
    calculations": the end of a bar moved 760 times too little), but keeps edge
    pressures. So a force along the edges' outward normal is written as the pressure
    -F·n / A (A the load area: length x thickness, or 2 pi r dl); any other is refused."""
    from puzzle.adapters.common import load_area
    from puzzle.model.schema import Quantity

    group = mesh.groups[f.selection]
    force = np.array([f.values[a].to_si() if a in f.values else 0.0 for a in "xy"])
    normals = _edge_normals(group, mesh)
    size = float(np.linalg.norm(force))
    if not size or not len(normals):
        return f
    along = normals @ (force / size)
    if not (np.all(along > 1 - 1e-6) or np.all(along < -(1 - 1e-6))):
        raise InputError(
            f"force on '{f.selection}': CalculiX loses point loads on 2D elements in a "
            "harmonic or modal transient step; a force square to a straight edge is written "
            "as a pressure, this one is not (use a pressure, or the direct method)",
            code="unsupported",
        )
    p = -float(np.sign(along[0])) * size / load_area(group, mesh, comp)
    values = {"p": Quantity(value=p, unit="Pa")}
    return f.model_copy(update={"type": "pressure", "values": values})


def _edge_normals(group, mesh: Mesh) -> np.ndarray:
    """Each of a 2D edge selection's segments' outward normals, in the XY plane: away
    from the region element beside it."""
    from puzzle.adapters.common import surface_blocks

    corners = {}
    for b in mesh.region_blocks():
        for row in b.connectivity:
            for i in range(3 if b.element.startswith("tri") else 4):
                corners.setdefault(int(row[i]), []).append(row)
    out = []
    for b in surface_blocks(group, mesh):
        for row in b.connectivity:
            a, c = mesh.node_coords(np.asarray(row[:2]))[:, :2]
            t = c - a
            n = np.array([t[1], -t[0]]) / max(np.linalg.norm(t), 1e-300)
            near = [r for r in corners.get(int(row[0]), []) if int(row[1]) in set(map(int, r))]
            if near:
                centre = mesh.node_coords(np.asarray(near[0])).mean(axis=0)[:2]
                if np.dot(centre - (a + c) / 2, n) > 0:
                    n = -n
            out.append(n)
    return np.asarray(out)


# A harmonic step's frequencies, as a list or as a range (`common.frequency_list`).
RANGE_KEYS = ("frequencies", "start_frequency", "end_frequency", "points", "spacing")


def _steady_state(step: SolveStep) -> list[str]:
    from puzzle.adapters.common import frequency_list

    freqs = frequency_list(step)
    # lower, upper, points per interval between eigenfrequencies, bias. A list of
    # frequencies comes as one step each (lower = upper), as write_inp splits it.
    points = 2 if len(freqs) == 1 else int(step.settings.get("points", 20))
    return [
        "*STEADY STATE DYNAMICS",
        f"{min(freqs):.10g}, {max(freqs):.10g}, {points}, 1.",
    ] + _modal_damping(step)


def _modal_damping(step: SolveStep) -> list[str]:
    """*MODAL DAMPING: a ratio for every mode, or Rayleigh's a and b (ADR 0041)."""
    s = step.settings
    if "damping_ratio" in s:
        modes = int(s.get("modes", 20))
        return ["*MODAL DAMPING", f"1, {modes}, {float(s['damping_ratio']):.10g}"]
    a, b = float(s.get("rayleigh_alpha", 0.0)), float(s.get("rayleigh_beta", 0.0))
    if a or b:
        return ["*MODAL DAMPING, RAYLEIGH", f", , {a:.10g}, {b:.10g}"]
    return []


def _preload_steps(steps) -> dict[int, int]:
    """Preload step -> its buckling step (ADR 0028), for buckling steps with `preload`:
    the static step just before is solved with NLGEOM and the buckling step perturbs
    it, so its stress is held and only the buckling step's loads are scaled. (A plain
    *BUCKLE after *STATIC ignored the preload.)"""
    out = {}
    for i, step in enumerate(steps, start=1):
        if step.type != "buckling" or not step.settings.get("preload", False):
            continue
        before = steps[i - 2] if i > 1 else None
        if before is None or before.type != "stationary":
            raise InputError(
                "a buckling step with a preload needs a static step just before it",
                code="unsupported",
            )
        out[i - 1] = i
    return out


def _amplitude_names(comp: Component) -> dict:
    """Amplitude id -> its card name, in the order the component first uses them."""
    ids = dict.fromkeys(f.amplitude for p in comp.physics for f in p.features if f.amplitude)
    return {a: f"A{i}" for i, a in enumerate(ids, start=1)}


def _amplitudes(project: Project, comp: Component) -> list[str]:
    """*AMPLITUDE cards (ADR 0037): factor against step time, linear between points."""
    from puzzle.model.schema import Amplitude

    out = []
    for amplitude_id, name in _amplitude_names(comp).items():
        a = project.get(amplitude_id, Amplitude)
        out.append(f"*AMPLITUDE, NAME={name}")
        out += [f"{t:.10g}, {v:.10g}" for t, v in a.points]
    return out


def _rigid_nodes(comp: Component, mesh: Mesh) -> dict:
    """Each rigid remote force's reference and rotation nodes (new ids past the mesh's)
    at its point: id(feature) -> (selection, ref, rot, point)."""
    from puzzle.adapters.common import remote_load

    out, next_id = {}, int(mesh.node_ids.max()) + 1
    for ph in comp.physics:
        for f in ph.features:
            if f.type != "remote_force_rigid":
                continue
            group = mesh.groups.get(f.selection)
            if group is None:
                raise InputError(f"{f.type} on '{f.selection}': no such selection in the mesh")
            force, moment, point = remote_values(f)
            if point is None:
                point = remote_load(group, mesh, force, moment).centroid
            out[id(f)] = (f.selection, next_id, next_id + 1, point)
            next_id += 2
    return out


def _pretension_nodes(comp: Component, mesh: Mesh) -> dict:
    """Each bolt pretension's reference node (ADR 0037), numbered after the rigid-body
    nodes: id(feature) -> node id."""
    first = int(mesh.node_ids.max()) + 1 + 2 * len(_rigid_nodes(comp, mesh))
    features = [f for ph in comp.physics for f in ph.features if f.type in PRETENSION]
    return {id(f): first + i for i, f in enumerate(features)}


def _pretension_states(comp: Component, steps, replayed: bool = False) -> dict:
    """Each step's pretension states: "features", per step a dict id(feature) -> state,
    and "fasteners", the fasteners' state per step (they tighten in the first static
    step), from common.pretension_states."""
    features = [f for ph in comp.physics for f in ph.features if f.type in PRETENSION]
    per = {id(f): pretension_states(steps, f.active, replayed) for f in features}
    return {
        "features": [{k: v[i] for k, v in per.items()} for i in range(len(steps))],
        "fasteners": pretension_states(steps, replayed=replayed),
    }


def _pretension_cuts(comp: Component, mesh: Mesh) -> dict:
    """id(feature) -> its SectionCut; twins are numbered after the reference nodes."""
    refs = _pretension_nodes(comp, mesh)
    return section_cuts(comp, mesh, refs)


def _pretension_sections(mesh: Mesh, cuts: dict) -> list[str]:
    """Each section's reference node and twins, tied by u_twin - u = n u_ref: the
    reference node's first dof is the section's opening along n, and the force on it
    is the force across the section (ADR 0037). CalculiX's *PRE-TENSION SECTION was
    tried first: it moves only the elements with a face on the section, so on tets the
    elements touching it at an edge kept the sides joined (316 N of 10 kN)."""
    out = []
    for cut in cuts.values():
        out += ["*NODE", f"{cut.ref}, " + ", ".join(f"{c:.13g}" for c in cut.centre)]
        xyz = mesh.node_coords(np.array(list(cut.doubles)))
        out += [
            f"{twin}, " + ", ".join(f"{c:.13g}" for c in p)
            for twin, p in zip(cut.doubles.values(), xyz, strict=True)
        ]
        out.append("*EQUATION")
        for node, twin in cut.doubles.items():
            for d in (1, 2, 3):
                n = float(cut.normal[d - 1])
                terms = [f"{twin}, {d}, 1.", f"{node}, {d}, -1."]
                if abs(n) > 1e-12:
                    terms.append(f"{cut.ref}, 1, {-n:.13g}")
                out += [str(len(terms)), ", ".join(terms)]
    return out


FASTENER_ENDS = "N_FASTENER_ENDS"


def _fasteners(project: Project, comp: Component, mesh: Mesh, first_node: int):
    """Beam fasteners (ADR 0027) as small solid bolts: a round bar of quadratic tets
    between the ends' centres, of the fastener's material. Each bolt end face is a rigid
    body with a translation and a rotation node; a rigid end puts the hole's nodes in
    that rigid body too, a distributing end ties the hole's nodes to those two nodes by
    RBE3 relations. A beam element was tried first: CalculiX ties no beam node into a
    rigid body, and tying its rotations by *EQUATION left the joint near a hinge. The
    bolt end faces' reactions are the forces and moments it takes; they are printed
    for the reader. -> (lines, nodes used, elements used, ends info)"""
    from puzzle.adapters.common import (
        bolt_mesh,
        fastener_ends,
        fastener_frame,
        rbe3_rows,
        split_bolt,
    )

    if not comp.connectors:
        return [], 0, 0, []
    node = first_node
    first_elem = int(max(b.ids.max() for b in mesh.blocks)) + 1
    elem = first_elem
    out, ends, printed = [], [], []
    held = {
        int(n)
        for ph in comp.physics
        for g in ph.features
        if g.type in ("fixed", "displacement") and g.selection in mesh.groups
        for n in mesh.groups[g.selection].node_ids
    }
    _type, order = ELEMENTS["tet10"]
    for i, f in enumerate(comp.connectors, start=1):
        what = f"fastener '{f.name}'"
        a, b = fastener_ends(f, mesh, what)
        axis, side = fastener_frame(a.centre, b.centre)
        if f.ends == "rigid":
            for sel in (s for s in (f.source, f.target) if s is not None):
                if held & {int(n) for n in mesh.groups[sel].node_ids}:
                    raise InputError(
                        f"{what}: '{sel}' shares nodes with a fixed or displaced selection; "
                        "a rigid end can't also be held there (use distributing ends, or "
                        "hold another face)",
                        code="unsupported",
                    )
        d = f.diameter.to_si()
        tight = f.pretension is not None
        if f.formulation == "beam":
            lines, node, elem, end = _beam_bolt(project, f, i, a, b, axis, side, node, elem,
                                                held, mesh, comp)  # fmt: skip
            out += lines
            printed += [end["a"]["nodes"][0], end["a"]["turn"]]
            ends.append(end)
            continue
        xyz, tets, at_a, at_b, middle = bolt_mesh(a.centre, b.centre, d, f.elements, tight)
        twins: dict[int, int] = {}
        if tight:  # cut at its mid-plane, as a bolt section (ADR 0037)
            tets, twins, twin_xyz = split_bolt(xyz, tets, middle, a.centre, b.centre, 0)
            xyz = np.vstack([xyz, twin_xyz])
        ids = np.arange(node, node + len(xyz))
        node += len(xyz)
        helpers = {"a": (node, node + 1), "b": (node + 2, node + 3)}
        node += 4
        ref = None
        if tight:
            ref = node
            node += 1
        out += ["*NODE", *(_node_row(n, p) for n, p in zip(ids, xyz, strict=True))]
        if ref is not None:
            out.append(_node_row(ref, (a.centre + b.centre) / 2))
        for side_name, end in (("a", a), ("b", b)):
            out += [_node_row(n, end.centre) for n in helpers[side_name]]
        out.append(f"*ELEMENT, TYPE=C3D10, ELSET=E_FASTENER{i}")
        for row in tets:
            out.append(_row([elem, *ids[row[order]]]))
            elem += 1
        material = project.get(f.material, Material)
        heat = HEAT_HELPERS.get()
        if heat is not None:  # its nodes linear between its ends' temperatures
            length = float(np.linalg.norm(b.centre - a.centre))
            along = np.clip((xyz - a.centre) @ axis / length, 0.0, 1.0)
            heat["solid"].append((ids, along, a, b))
        out += [f"*MATERIAL, NAME=MF{i}",
                *_material_cards(material, comp, expansion=heat is not None)]  # fmt: skip
        out.append(f"*SOLID SECTION, ELSET=E_FASTENER{i}, MATERIAL=MF{i}")
        if ref is not None:  # twin - node = axis × the opening (the reference's dof 1)
            out.append("*EQUATION")
            for k, t in twins.items():
                for dof in (1, 2, 3):
                    terms = [f"{ids[t]}, {dof}, 1.", f"{ids[k]}, {dof}, -1."]
                    if abs(axis[dof - 1]) > 1e-12:
                        terms.append(f"{ref}, 1, {-axis[dof - 1]:.13g}")
                    out += [str(len(terms)), ", ".join(terms)]
        for side_name, end, face in (("a", a, at_a), ("b", b, at_b)):
            move, turn = helpers[side_name]
            bolt_face = f"N_FASTENER{i}{side_name.upper()}"
            out += [f"*NSET, NSET={bolt_face}", *_chunks(ids[face])]
            if f.ends == "rigid":  # the hole and the bolt end move as one
                out += [
                    f"*NSET, NSET={bolt_face}R",
                    *_chunks(np.union1d(ids[face], end.nodes)),
                    f"*RIGID BODY, NSET={bolt_face}R, REF NODE={move}, ROT NODE={turn}",
                ]
            else:  # the bolt end is rigid; the hole follows it on average (RBE3)
                out.append(f"*RIGID BODY, NSET={bolt_face}, REF NODE={move}, ROT NODE={turn}")
                out.append("*EQUATION")
                for terms in _rbe3_equations(rbe3_rows(end, mesh), move, turn, held):
                    out.append(str(len(terms)))
                    for t in range(0, len(terms), 4):
                        out.append(", ".join(f"{n}, {j}, {c:.12g}" for n, j, c in terms[t : t + 4]))
            printed += [int(n) for n in ids[face]]
        ends.append(
            {
                "name": f.name,
                "axis": [float(c) for c in axis],
                "pretension": None if ref is None else [ref, f.pretension.to_si()],
                "a": {
                    "centre": [float(c) for c in a.centre],
                    "nodes": [int(n) for n in ids[at_a]],
                    "xyz": xyz[at_a].tolist(),
                },
            }  # fmt: skip
        )
    out += [f"*NSET, NSET={FASTENER_ENDS}", *_chunks(np.array(printed))]
    return out, node - first_node, elem - first_elem, ends


def _beam_bolt(project, f, i: int, a, b, axis, side, node: int, elem: int, held, mesh,
               comp=None):  # fmt: skip
    """A fastener as a two-node Timoshenko beam (ADR 0027), exactly: each end's spider
    (rigid: the hole in a rigid body; distributing: RBE3 to a centre node, then a rigid
    arm) carries a node at the bolt's middle, and six springs join the two middle nodes
    in the bolt's frame (`common.beam_bolt_stiffness`). No bolt mesh. A pretension cuts
    the axial spring's end from its node by an opening along the axis (the reference
    node's dof 1), as the solid bolt's section is cut. -> (lines, next node, next
    element, the end's info for the reader: its middle node and rotation node)"""
    from puzzle.adapters.common import beam_bolt_stiffness, rbe3_rows

    length = float(np.linalg.norm(b.centre - a.centre))
    middle = (a.centre + b.centre) / 2
    springs = beam_bolt_stiffness(project.get(f.material, Material), f.diameter.to_si(), length)
    out: list[str] = []
    rows: list[str] = []
    spiders = {}
    threaded: dict[str, dict] = {}  # end -> its thread's pairs, for the reader
    for name, end in (("A", a), ("B", b)):
        move, turn = node, node + 1  # at the middle: the spider's translation and rotation
        node += 2
        rows += [_node_row(move, middle), _node_row(turn, middle)]
        if name == "B" and f.ground:  # a bolt to ground: the far end held (each step)
            out += ["*NSET, NSET=N_BOLT_GROUND", f"{move}, {turn}"]
            spiders[name] = (move, turn)
            continue
        selection = f.source if name == "A" else f.target
        if f.thread is not None and selection and selection.endswith(" (thread)"):
            # ADR 0076 step 4: a tapped end as a thread, not a spider on the wall.
            other = b if name == "A" else a
            args = (selection, end, other, move, turn, middle, node, elem, held, mesh)
            lines, node, elem, pairs = _thread_end(project, comp, f, *args, tag=f"{i} {name}")
            out += lines
            threaded[name] = pairs
        elif f.ends == "rigid":
            out += [
                f"*NSET, NSET=N_FB{i}{name}",
                *_chunks(np.asarray(end.nodes)),
                f"*RIGID BODY, NSET=N_FB{i}{name}, REF NODE={move}, ROT NODE={turn}",
            ]
        else:  # RBE3 about the middle: the hole follows the middle node on average
            out.append("*EQUATION")
            for terms in _rbe3_equations(rbe3_rows(end, mesh, middle), move, turn, held):
                out.append(str(len(terms)))
                for t in range(0, len(terms), 4):
                    out.append(", ".join(f"{n}, {j}, {c:.12g}" for n, j, c in terms[t : t + 4]))
        spiders[name] = (move, turn)
    (move_a, turn_a), (move_b, turn_b) = spiders["A"], spiders["B"]
    far, ref, grow = move_b, None, None
    heat = HEAT_HELPERS.get()
    if f.pretension is not None:  # the axial spring ends at a cut node, opened along the axis
        ref, far = node, node + 1
        node += 2
        rows += [_node_row(ref, middle), _node_row(far, middle)]
    if heat is not None:  # its free thermal growth: an opening of its own, set each step
        if ref is None:
            far = node
            node += 1
            rows.append(_node_row(far, middle))
        grow = node
        node += 1
        rows.append(_node_row(grow, middle))
        heat["growth"].append((grow, a, b, project.get(f.material, Material), length))
    near = move_a
    if ref is not None or grow is not None:
        # The spider's node is the dependent one: CalculiX passes no force through a
        # spring whose own node is the dependent term of an equation with an opening.
        # A bolt to ground has its B spider held, which can't be dependent: its opening
        # is at the A end instead, move_a = near - axis × (opening + growth).
        spider, sign = move_b, 1.0
        if f.ground:
            near, far, spider, sign = far, move_b, move_a, -1.0
        out.append("*EQUATION")
        for dof in (1, 2, 3):  # move_b = far + axis × (opening + growth)
            terms = [f"{spider}, {dof}, 1.", f"{near if f.ground else far}, {dof}, -1."]
            if abs(axis[dof - 1]) > 1e-12:
                terms += [f"{n}, 1, {-sign * axis[dof - 1]:.13g}"
                          for n in (ref, grow) if n is not None]  # fmt: skip
            out += [str(len(terms)), ", ".join(terms)]
    orient = f"OF{i}"
    out += [f"*ORIENTATION, NAME={orient}",
            ", ".join(f"{c:.13g}" for c in (*axis, *side))]  # fmt: skip
    pairs = [((near, far), "T", springs["translation"]),
             ((turn_a, turn_b), "R", springs["rotation"])]  # fmt: skip
    for (n1, n2), tag, values in pairs:
        for dof, k in enumerate(values, start=1):
            elset = f"E_FB{i}{tag}{dof}"
            out += [
                f"*ELEMENT, TYPE=SPRING2, ELSET={elset}",
                f"{elem}, {n1}, {n2}",
                f"*SPRING, ELSET={elset}, ORIENTATION={orient}",
                f"{dof}, {dof}",
                f"{k:.13e}",  # an exponent always: CalculiX read a bare whole number as no data
            ]
            elem += 1
    info = {
        "name": f.name,
        "axis": [float(c) for c in axis],
        "threads": threaded,
        "pretension": None if ref is None else [ref, f.pretension.to_si()],
        "a": {
            "centre": [float(c) for c in a.centre],
            "nodes": [move_a],
            "xyz": [middle.tolist()],
            "turn": turn_a,
        },
    }
    return ["*NODE", *rows, *out], node, elem, info


def _thread_end(project, comp, f, selection: str, end, other, move: int, turn: int,
                middle, node: int, elem: int, held, mesh, tag: str = ""):  # fmt: skip
    """A beam bolt's tapped end as a thread (ADR 0076 step 4). The bolt's core in the
    engaged length moves, level by level of the thread face's nodes, rigidly with the
    end's spider (u = u_move + θ × r) but for its own slide w along the axis (a helper
    node's dof 1), the slides joined by axial springs of the core's stiffness
    E A_d3 / Δz; the level at the mouth (toward the joint) has none. Each wall node bears
    on its level through a flank spring along the flank's normal to a helper that
    follows that motion (Yamamoto's teeth, as `_threads`), and the RBE3's twist row holds
    the spider's rotation about the axis to the wall. The core turns with the bolt: the
    helix's torque on the wall isn't carried. -> (lines, next node, next element, the
    pairs for the reader: wall and helper nodes, stiffness, normals, levels)"""
    from puzzle import threads
    from puzzle.adapters.common import rbe3_rows
    from puzzle.adapters.thread_pairs import face_shares, modulus, normals

    spec = threads.spec(f.thread)
    group = mesh.groups[selection]
    ids, areas, _n = face_shares(group, mesh)
    xyz = mesh.node_coords(ids)
    axis = (end.centre - other.centre) / np.linalg.norm(end.centre - other.centre)
    frame = threads.Frame(np.asarray(end.centre, dtype=float), axis)
    _r, _t, s = frame.cylindrical(xyz)
    # The bolt pulls this end back toward the other: -axis here, so the lower flank bears.
    load_up = f.thread.bearing == "other"
    flank = threads.bearing_flank(-1.0)
    n = normals(xyz, frame, spec, flank, load_up, planar=False)
    alpha = np.radians(threads.flank_angle(spec, flank, load_up))
    e_bolt = project.get(f.material, Material).properties["youngs_modulus"].to_si()
    e_wall = modulus(project, comp, selection)
    k = threads.stiffness(
        areas / np.cos(alpha),
        spec,
        e_bolt,
        e_wall,
        f.thread.compliance,
        rigid_core=True,
        angle=float(np.degrees(alpha)),
    )  # the core can't contract: δ5 in the spring
    step = spec.pitch / 20  # levels closer than this share a core node
    levels = np.unique(np.round(s / step) * step)
    level_of = np.searchsorted(levels, np.round(s / step) * step)
    d3 = spec.major - 1.226869 * spec.pitch if spec.form in ("iso", "un") else spec.minor
    core_k = e_bolt * np.pi * d3**2 / 4
    out, rows = [], []
    slide = {j: node + j - 1 for j in range(1, len(levels))}  # no slide at the mouth
    node += len(levels) - 1
    helper0 = node
    node += len(ids)
    for j in slide:
        rows.append(_node_row(slide[j], frame.origin + levels[j] * axis))
    for i, (p, d) in enumerate(zip(xyz, n, strict=True)):
        rows.append(_node_row(helper0 + i, p - 0.5 * spec.pitch * d))
    out += ["*NODE", *rows]
    # The core's axial springs, level to level, on the slides (the mouth's is zero: the
    # first level's spring is grounded). A slide uses dof 1 only.
    for j in range(1, len(levels)):
        dz = max(float(levels[j] - levels[j - 1]), 1e-9)
        # by the fastener's place and end, not its name: "Bolt 1" level 11 and "Bolt 11"
        # level 1 were both TC_BOLT_111 (ADR 0090 CCX-12)
        name = set_name("TC", f"{tag or f.name} {j}")
        if j == 1:
            out += [f"*ELEMENT, TYPE=SPRING1, ELSET={name}", f"{elem}, {slide[j]}",
                    f"*SPRING, ELSET={name}", "1", f"{core_k / dz:.10e}"]  # fmt: skip
        else:
            out += [f"*ELEMENT, TYPE=SPRING2, ELSET={name}", f"{elem}, {slide[j - 1]}, {slide[j]}",
                    f"*SPRING, ELSET={name}", "1, 1", f"{core_k / dz:.10e}"]  # fmt: skip
        elem += 1
    if slide:  # held off the axis in every step (`_step`, N_THREAD_SLIDES)
        out += ["*NSET, NSET=N_THREAD_SLIDES", *_chunks(np.asarray(list(slide.values())))]
        slides = THREAD_SLIDES.get()
        if slides is not None:
            slides += list(slide.values())
    # Each helper follows its level of the core: rigid with the spider but for the
    # level's slide, u_h - u_move - θ × r - w a = 0, r from the bolt's middle to the
    # level (u_h dependent, in no other equation: no decascading).
    eq = ["*EQUATION"]
    for i, lv in enumerate(level_of):
        lv = int(lv)
        r = frame.origin + levels[lv] * axis - middle
        for k_ in range(3):
            rot = np.cross(r, np.eye(3)[k_])  # e · (θ × r) = θ · (r × e)
            terms = [(helper0 + i, k_ + 1, 1.0), (move, k_ + 1, -1.0)]
            terms += [(turn, m + 1, -rot[m]) for m in range(3) if abs(rot[m]) > 1e-14]
            if lv in slide and abs(axis[k_]) > 1e-14:
                terms.append((slide[lv], 1, -axis[k_]))
            eq.append(str(len(terms)))
            eq += [", ".join(f"{a}, {b}, {c:.13g}" for a, b, c in terms[t:t + 4])
                   for t in range(0, len(terms), 4)]  # fmt: skip
    out += eq
    # Flank springs: wall node -> helper along n, as SPRING2 in an orientation whose x
    # is n (a SPRINGA carried 3.4 % short under NLGEOM, ADR 0076).
    bins: dict[tuple, list[str]] = {}
    for i, (w, kk, d) in enumerate(zip(ids, k, n, strict=True)):
        key = (float(f"{kk:.9g}"), *(round(float(x), 7) for x in d))
        bins.setdefault(key, []).append(f"{elem}, {int(w)}, {helper0 + i}")
        elem += 1
    for b_i, ((kk, *d), rows_) in enumerate(sorted(bins.items()), start=1):
        name = set_name("TB", f"{tag or f.name} {b_i}")
        orient = set_name("TBO", f"{tag or f.name} {b_i}")
        a_ = np.asarray(d, dtype=float)
        ref_ = np.array([0.0, 0.0, 1.0]) if abs(a_[2]) < 0.9 else np.array([1.0, 0.0, 0.0])
        side = np.cross(ref_, a_)
        side /= np.linalg.norm(side)
        out += [f"*ORIENTATION, NAME={orient}", ", ".join(f"{c_:.13g}" for c_ in (*a_, *side)),
                f"*ELEMENT, TYPE=SPRING2, ELSET={name}", *rows_,
                f"*SPRING, ELSET={name}, ORIENTATION={orient}", "1, 1", f"{kk:.10e}"]  # fmt: skip
    pairs = {
        "wall": [int(x) for x in ids],
        "helper": list(range(helper0, helper0 + len(ids))),
        "k": [float(x) for x in k],
        "n": n.tolist(),
        "s": [float(x) for x in s],  # along the axis, from the end's centre, away from the joint
        "axis": [float(x) for x in axis],
        "pitch": float(spec.pitch),
        "mouth": float(levels[0]),
    }
    # The twist about the axis: the RBE3's rotation row along the axis.
    six = rbe3_rows(end, mesh, middle)
    twist: dict[tuple[int, int], float] = {}
    for m in range(3):
        for nid, dof, c in six[3 + m]:
            twist[(nid, dof)] = twist.get((nid, dof), 0.0) + axis[m] * c
    free = [(key, c) for key, c in twist.items() if key[0] not in held and abs(c) > 1e-14]
    if free:
        (dn, dd), dc = max(free, key=lambda kv: abs(kv[1]))
        terms = [(dn, dd, 1.0)] + [(nid, dof, c / dc) for (nid, dof), c in twist.items()
                                   if (nid, dof) != (dn, dd) and abs(c) > 1e-14]  # fmt: skip
        terms += [(turn, m + 1, -axis[m] / dc) for m in range(3) if abs(axis[m]) > 1e-14]
        out.append("*EQUATION")
        out.append(str(len(terms)))
        out += [", ".join(f"{a}, {b}, {c:.13g}" for a, b, c in terms[t:t + 4])
                for t in range(0, len(terms), 4)]  # fmt: skip
    return out, node, elem, pairs


def _node_row(n: int, p) -> str:
    return f"{n}, " + ", ".join(f"{c:.13g}" for c in p)


def _rbe3_equations(
    rows, move: int, turn: int, held: set[int] = frozenset()
) -> list[list[tuple[int, int, float]]]:
    """RBE3 rows (helper dof k = Σ c u) as *EQUATION terms whose dependent dofs are six
    face-node dofs, one per equation and in no other: the rows are solved for those six
    (chosen by pivoting, so the solve is well conditioned). The helpers stay independent,
    so CalculiX gives them the reaction printed; with a dependent dof in several
    equations CalculiX's MPC decascading took minutes."""
    columns = sorted({(n, j) for row in rows for n, j, _c in row})
    index = {c: i for i, c in enumerate(columns)}
    C = np.zeros((6, len(columns)))
    for k, row in enumerate(rows):
        for n, j, c in row:
            C[k, index[(n, j)]] += c
    chosen: list[int] = []
    residual = C.copy()
    blocked = [i for i, (n, _j) in enumerate(columns) if n in held]  # a held dof can't depend
    if len(columns) - len(blocked) < 6:
        raise InputError(
            "a distributing fastener end needs a face that isn't all held: its nodes are "
            "fixed, so the fastener would carry nothing",
            code="unsupported",
        )
    for _ in range(6):  # greedy column pivoting
        norms = np.linalg.norm(residual, axis=0)
        norms[chosen + blocked] = -1.0
        pick = int(np.argmax(norms))
        chosen.append(pick)
        q = residual[:, pick] / np.linalg.norm(residual[:, pick])
        residual -= np.outer(q, q @ residual)
    A = C[:, chosen]
    inverse = np.linalg.inv(A)
    reduced = inverse @ C  # rows: u_chosen[k] + Σ (others) = Σ inverse[k, m] helper[m]
    helpers = [(move, 1), (move, 2), (move, 3), (turn, 1), (turn, 2), (turn, 3)]
    out = []
    for k in range(6):
        dependent = columns[chosen[k]]
        terms = [(dependent[0], dependent[1], 1.0)]
        terms += [
            (columns[i][0], columns[i][1], float(reduced[k, i]))
            for i in range(len(columns))
            if i not in chosen and abs(reduced[k, i]) > 1e-12
        ]
        terms += [
            (n, j, -float(inverse[k, m]))
            for m, (n, j) in enumerate(helpers)
            if abs(inverse[k, m]) > 1e-14
        ]
        out.append(terms)
    return out


def spring_beam_info(project: Project, study: Study, mesh: Mesh) -> list[dict]:
    """Each spring-beam segment's nodes, rotation nodes, axes and springs (ADR 0055), as
    the deck numbers them: the reader's way to section forces. Written after the deck,
    which numbered them."""
    beams = SPRING_BEAMS.get()
    return beams.info() if beams is not None else []


def fastener_info(project: Project, study: Study, mesh: Mesh) -> list[dict]:
    """Each fastener's name, axis and helper nodes, as the deck numbers them."""
    comp = project.get(study.component, Component)
    if not comp.connectors:
        return []
    cuts = _pretension_cuts(comp, mesh)
    used = len(_pretension_nodes(comp, mesh)) + sum(len(c.doubles) for c in cuts.values())
    first = int(mesh.node_ids.max()) + 1 + 2 * len(_rigid_nodes(comp, mesh)) + used
    return _fasteners(project, comp, mesh, first)[3]


def total_sets(mesh: Mesh) -> dict[str, str]:
    """The node sets whose reaction total CalculiX prints (`TOTALS=ONLY`), by set name ->
    selection: every face, edge and point selection of a 3D solid model. The .frd gives
    each node's reaction to 6 digits only; summed over many nodes that nearly cancel, the
    rounding reached 2e-5 of the total, where CalculiX's own total is exact. Beams,
    shells and 2D models are expanded by CalculiX, so their sets aren't printed."""
    if mesh.planar or mesh.structural_blocks():
        return {}
    return {set_name("N", g.name): g.name for g in mesh.groups.values() if g.dim < 3}


def read_totals(dat_text: str) -> list[tuple[int, float, dict[str, np.ndarray]]]:
    """(analysis step, time, {set name: total force}) for each printed increment."""
    out: list[tuple[int, float, dict[str, np.ndarray]]] = []
    step = 0
    lines = dat_text.splitlines()
    for i, line in enumerate(lines):
        text = line.strip()
        if text.startswith("S T E P"):
            step = int(text.split()[-1])
        elif text.startswith("total force (fx,fy,fz) for set"):
            parts = text.split()
            name, time = parts[5], float(parts[-1])
            values = next((v.split() for v in lines[i + 1 : i + 4] if v.strip()), [])
            if len(values) != 3:
                continue
            if not out or out[-1][:2] != (step, time):
                out.append((step, time, {}))
            out[-1][2][name] = np.array([fortran_float(v) for v in values])
    return out


def read_fastener_forces(dat_text: str, ends: list[dict]) -> list[tuple[int, float, np.ndarray]]:
    """(analysis step, time, values (n fasteners, 10)) for each printed block: at each
    fastener's first end, the axial force (tension positive), the shear force, the
    torsion and the bending moment, then the force and moment the bolt puts on the
    part there (Fx, Fy, Fz, Mx, My, Mz), summed from its end face's reactions about the
    end's centre (exact, by equilibrium)."""
    out, step = [], 0
    lines = dat_text.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        if line.strip().startswith("S T E P"):
            step = int(line.split()[-1])
        elif f"for set {FASTENER_ENDS}" in line and line.strip().startswith("forces"):
            time = float(line.split()[-1])
            rf = {}
            i += 2
            while i < len(lines) and lines[i].strip():
                parts = lines[i].split()
                rf[int(parts[0])] = np.array([fortran_float(v) for v in parts[1:4]])
                i += 1
            values = fastener_values(rf, ends)
            out.append((step, time, values))
            continue
        i += 1
    return out


def _springs(
    comp: Component, mesh: Mesh, first_node: int, first_elem: int | None = None
) -> tuple[list[str], int, int]:
    """Elastic supports (ADR 0037) as springs to grounded nodes: one along each face
    node's normal (kn × its area) and, with kt, two along its tangents. Springs of equal
    stiffness and direction share an element set (CalculiX takes one per set).

    A SPRING2 in an orientation whose x is that direction, dof 1 to dof 1: it acts along
    a fixed direction, as a foundation does (ADR 0090 package 6). A SPRINGA acts along
    the line between its nodes, which turns as the node moves: CalculiX builds its
    stiffness in the deformed state in every step, so a short spring carrying force F
    added F/L across itself. After a static step pushing 5 kN into a bolt's support,
    the modal step's bending modes fell from 3,404 Hz to 0 (and rose with a pull).
    -> (lines, the next free node id, the next free element id)"""
    from puzzle.adapters.common import support_nodes, support_stiffness

    node = first_node
    elem = first_elem or int(max(b.ids.max() for b in mesh.blocks)) + 1
    size = float(np.linalg.norm(np.ptp(mesh.coords, axis=0)))
    nodes, bins, gaps = [], {}, {}
    for ph in comp.physics:
        for f in ph.features:
            if f.type not in ("elastic_support", "compression_only_support"):
                continue
            group = mesh.groups.get(f.selection)
            if group is None:
                raise InputError(f"elastic support on '{f.selection}': no such selection")
            kn, kt = support_stiffness(f)
            ids, areas, normals = support_nodes(group, mesh)
            xyz = mesh.node_coords(ids)
            if f.type == "compression_only_support":  # a gap per node, closed when pressed
                for nid, a, n, p in zip(ids, areas, normals, xyz, strict=True):
                    ground = p + 1e-3 * size * n
                    nodes.append(f"{node}, " + ", ".join(f"{c:.13g}" for c in ground))
                    key = (float(f"{kn * a:.9g}"), *(round(float(c), 9) for c in n))
                    gaps.setdefault(key, []).append(f"{elem}, {nid}, {node}")
                    node, elem = node + 1, elem + 1
                continue
            for nid, a, n, p in zip(ids, areas, normals, xyz, strict=True):
                t1 = np.cross(n, [1.0, 0, 0] if abs(n[0]) < 0.9 else [0, 1.0, 0])
                t1 /= np.linalg.norm(t1)
                t2 = np.cross(n, t1)
                for k, d in ((kn, n), (kt, t1), (kt, t2)):
                    if k <= 0:
                        continue
                    ground = p + 1e-3 * size * d
                    nodes.append(f"{node}, " + ", ".join(f"{c:.13g}" for c in ground))
                    key = (float(f"{k * a:.9g}"), *(round(float(c), 7) + 0.0 for c in d))
                    bins.setdefault(key, []).append(f"{elem}, {nid}, {node}")
                    node, elem = node + 1, elem + 1
    if not nodes:
        return [], node, elem
    out = ["*NODE", *nodes, "*NSET, NSET=N_SPRING_GROUND"]
    out += _chunks(np.arange(first_node, node))
    for i, ((stiffness, *d), rows) in enumerate(sorted(bins.items()), start=1):
        a = np.asarray(d, dtype=float)
        a /= np.linalg.norm(a)
        helper = np.array([0.0, 0.0, 1.0]) if abs(a[2]) < 0.9 else np.array([1.0, 0, 0])
        side = np.cross(helper, a)
        side /= np.linalg.norm(side)
        out += [f"*ORIENTATION, NAME=OSPRING{i}", ", ".join(f"{c:.13g}" for c in (*a, *side)),
                f"*ELEMENT, TYPE=SPRING2, ELSET=E_SPRING{i}", *rows]  # fmt: skip
        # Always a real with an exponent: a bare integer reads as a DOF number.
        out += [f"*SPRING, ELSET=E_SPRING{i}, ORIENTATION=OSPRING{i}", "1, 1",
                f"{stiffness:.10e}"]  # fmt: skip
    for i, ((stiffness, *n), rows) in enumerate(sorted(gaps.items()), start=1):
        # GAPUNI: closed (stiffness k) once the face node has moved its clearance (0)
        # along the gap direction, the face's outward normal, into the foundation.
        out += [f"*ELEMENT, TYPE=GAPUNI, ELSET=E_GAP{i}", *rows]
        out += [
            f"*GAP, ELSET=E_GAP{i}",
            f"0., {n[0]:.9g}, {n[1]:.9g}, {n[2]:.9g}, , {stiffness:.10e}",
        ]
    # The grounds are held in every step (_step), where OP=NEW can't drop them.
    return out, node, elem


def _threads(project: Project, comp: Component, mesh: Mesh, node: int, elem: int):
    """Threaded contacts (ADR 0076), from `adapters.thread_pairs`: per node pair and
    flank, along the flank's normal n (the screw's outward one),
    - bonded and no_separation with the teeth's give (or a stiffness per area): a
      SPRING2 from the screw node to the nut node in an orientation whose x is n (the
      nodes may coincide);
    - bonded and no_separation `rigid`: *EQUATION n · (u_screw - u_nut) = 0;
    - frictionless: the same spring, nonlinear: k once the screw has moved the
      clearance into the nut, nothing in tension (a nonlinear step, as lift-off).
    -> (lines, the next free node id, the next free element id)"""
    from puzzle.adapters.thread_pairs import thread_pairs

    out: list[str] = []
    dofs = (1, 2) if mesh.planar else (1, 2, 3)
    for c in comp.contacts:
        if c.thread is None:
            continue
        tp = thread_pairs(project, comp, mesh, c)
        screw, nut = (tp.source, tp.target) if tp.screw_is_source else (tp.target, tp.source)
        tag = set_name("TH", c.name)
        # CalculiX models an axisymmetric part as a 2° slice: a spring on its nodes acts
        # on that slice, so the whole ring's stiffness is written times 2/360 (the pair
        # forces came out 180 times too small, the springs as good as rigid).
        sector = AXISYMMETRIC_SECTOR if mesh.axisymmetric else 1.0
        for f_i, flank in enumerate(tp.flanks):
            n, k = tp.normals[flank], tp.stiffness[flank] * sector
            if c.thread.compliance == "rigid" and (c.type != "frictionless" or flank == "turn"):
                out.append("*EQUATION")
                for s_id, t_id, d in zip(screw, nut, n, strict=True):
                    used = [dof for dof in dofs if abs(d[dof - 1]) > 1e-12]
                    terms = sorted(((int(s_id), dof, d[dof - 1]) for dof in used),
                                   key=lambda t: -abs(t[2]))  # fmt: skip
                    nut_terms = sorted(((int(t_id), dof, -d[dof - 1]) for dof in used),
                                       key=lambda t: -abs(t[2]))  # fmt: skip
                    # the second flank's dependent term on the nut node, its largest
                    # coefficient too (ADR 0090 CCX-14: the first in dof order was taken,
                    # which may be 1e-12 of the normal: a near-singular equation)
                    terms = [*nut_terms, *terms] if f_i == 1 else [*terms, *nut_terms]
                    out.append(str(len(terms)))
                    out += [", ".join(f"{a}, {b}, {v:.12g}" for a, b, v in terms[i: i + 4])
                            for i in range(0, len(terms), 4)]  # fmt: skip
                continue
            # SPRING2 from the screw node to the nut node along n: an orientation whose
            # local x is n, its dof 1 to dof 1. (A SPRINGA to a helper tied to the nut
            # node carried 3.4 % less than k times the push under NLGEOM, which the
            # unilateral flanks need.) One set per stiffness and direction.
            bins: dict[tuple, list[str]] = {}
            for s_id, t_id, d, kk in zip(screw, nut, n, k, strict=True):
                key = (float(f"{kk:.9g}"), *(round(float(x), 7) for x in d))
                bins.setdefault(key, []).append(f"{elem}, {int(s_id)}, {int(t_id)}")
                elem += 1
            for b, ((kk, *d), rows) in enumerate(sorted(bins.items()), start=1):
                name = f"{tag}S{f_i}_{b}"
                orient = f"{tag}O{f_i}_{b}"
                a = np.asarray(d, dtype=float)
                helper = np.array([0.0, 0.0, 1.0]) if abs(a[2]) < 0.9 else np.array([1.0, 0, 0])
                side = np.cross(helper, a)
                side /= np.linalg.norm(side)
                out += [f"*ORIENTATION, NAME={orient}",
                        ", ".join(f"{c_:.13g}" for c_ in (*a, *side)),
                        f"*ELEMENT, TYPE=SPRING2, ELSET={name}", *rows]  # fmt: skip
                if c.type != "frictionless" or flank == "turn":  # turning: always linear
                    out += [f"*SPRING, ELSET={name}, ORIENTATION={orient}", "1, 1",
                            f"{kk:.10e}"]  # fmt: skip
                    continue
                # A unilateral flank: a GAPUNI from the screw node to the nut node along
                # n, closed once the screw has moved the clearance into the nut (its own
                # tangent: a nonlinear SPRING2 law converged a few percent an iteration,
                # and a SPRINGA to a helper carried 3.4 % short under NLGEOM).
                out[-len(rows) - 1] = f"*ELEMENT, TYPE=GAPUNI, ELSET={name}"
                direction = f"{d[0]:.9g}, {d[1]:.9g}, {d[2]:.9g}"
                out += [f"*GAP, ELSET={name}", f"{tp.clearance:.10e}, {direction}, , {kk:.10e}"]
    return out, node, elem


def _welds(project: Project, comp: Component, mesh: Mesh, node: int, elem: int):
    """Light welds (ADR 0078), from `adapters.weld_pairs`: per station two helper nodes
    at its coupling's point, each dof the stretch of one of its six springs
    (`*EQUATION` u_h,j - Σ c u = 0, the helper dependent and in no other equation) and a
    SPRING1 of that spring's stiffness on it. A weld without couplings (a shell's edge)
    gets a SPRING2 per node pair and global direction. -> (lines, the next free node
    id, the next free element id)"""
    from puzzle.adapters.weld_pairs import all_pairs

    out: list[str] = []
    for name, wp in all_pairs(project, comp, mesh).items():
        tag = set_name("WE", name)
        if wp.couplings is not None:
            nodes, eqs, springs = [], ["*EQUATION"], []
            for i, c in enumerate(wp.couplings):
                if c is None:
                    continue
                helpers = (node, node + 1)
                node += 2
                nodes += [_node_row(h, c.point) for h in helpers]
                for j in range(6):
                    h, dof = helpers[j // 3], j % 3 + 1
                    big = float(np.abs(c.coeffs[j]).max()) or 1.0
                    terms = [(h, dof, 1.0)] + [
                        (int(n), d + 1, -float(c.coeffs[j, m, d]))
                        for m, n in enumerate(c.nodes) for d in range(3)
                        if abs(c.coeffs[j, m, d]) > 1e-12 * big
                    ]  # fmt: skip
                    eqs.append(str(len(terms)))
                    for t in range(0, len(terms), 4):
                        eqs.append(", ".join(f"{n}, {d}, {v:.12g}" for n, d, v in terms[t : t + 4]))
                    elset = f"{tag}S{i + 1}J{j + 1}"
                    springs += [f"*ELEMENT, TYPE=SPRING1, ELSET={elset}", f"{elem}, {h}",
                                f"*SPRING, ELSET={elset}", str(dof), f"{c.k[j]:.10e}"]  # fmt: skip
                    elem += 1
            out += ["*NODE", *nodes, *eqs, *springs]
            continue
        for dof in (1, 2, 3):
            rows = []
            for a, b in zip(wp.a, wp.b, strict=True):
                rows.append(f"{elem}, {int(a)}, {int(b)}")
                elem += 1
            out += [f"*ELEMENT, TYPE=SPRING2, ELSET={tag}{dof}", *rows,
                    f"*SPRING, ELSET={tag}{dof}", f"{dof}, {dof}", f"{wp.k:.10e}"]  # fmt: skip
    return out, node, elem


def _transforms(project: Project, comp: Component, mesh: Mesh) -> list[str]:
    """*TRANSFORM for displacements still in local axes (cylindrical, or some components
    only), so their *BOUNDARY dofs are local (ADR 0037). A node in such a set takes no
    other load: CalculiX would read that load in the local axes too."""
    from puzzle.adapters.common import local_axes

    features = [f for ph in comp.physics for f in ph.features if not _by_equations(f)]
    local = [f for f in globalize(project, features) if f.axes is not None]
    out, transformed = [], set()
    for f in local:
        if f.type != "displacement":
            raise InputError(f"{f.type} in local axes isn't written yet (on {f.selection})")
        axes = local_axes(project, f)
        if axes.type == "cartesian":
            r = axes.rotation()
            a, b, kind = r[:, 0], r[:, 1], "R"
        elif axes.type != "cylindrical":  # *TRANSFORM has no spherical type
            raise InputError(f"displacement in {axes.type} axes isn't written yet "
                             f"(on {f.selection})")  # fmt: skip
        else:
            o = axes.centre()
            a, b, kind = o, o + axes.orientation()[:, 2], "C"
        nums = ", ".join(f"{c:.13g}" for c in (*a, *b))
        out += [f"*TRANSFORM, NSET={set_name('N', f.selection)}, TYPE={kind}", nums]
        transformed |= set(mesh.groups[f.selection].node_ids.tolist())
    for f in features:
        shared = (
            f.axes is None
            and f.type in ("displacement", "force", "remote_force", "remote_displacement")
            and f.selection in mesh.groups
            and transformed & set(mesh.groups[f.selection].node_ids.tolist())
        )
        if shared:
            raise InputError(
                f"{f.type} on '{f.selection}' shares nodes with a displacement in local "
                "axes; CalculiX would read it in those axes",
                code="unsupported",
            )
    return out


def _by_equations(f) -> bool:
    """A symmetry plane across no axis (ADR 0081), written as n · u = 0 equations."""
    return bool(f.extensions.get("calculix", {}).get("equations"))


def _plane_equations(project: Project, comp: Component, mesh: Mesh) -> list[str]:
    """*EQUATION for symmetry planes across no global axis (ADR 0081): at each node every
    plane's held directions together, the components held by plain supports dropped
    (they are zero), reduced so each dependent dof is in one equation only (CalculiX's
    rule). Unlike *TRANSFORM, this combines with other supports and planes at shared
    edges and corners."""
    from puzzle.adapters.common import local_axes

    features = [f for ph in comp.physics for f in ph.features]
    planes = [f for f in features if f.type == "displacement" and _by_equations(f)]
    if not planes:
        return []
    dofs = 2 if mesh.planar else 3
    held: dict[int, set[int]] = {}  # node -> dofs held at zero by plain supports
    for f in features:
        if f in planes or f.type not in ("fixed", "displacement") or f.selection not in mesh.groups:
            continue
        nodes = mesh.groups[f.selection].node_ids.tolist()
        if f.steps or f.axes is not None or f.fields:
            if any(set(nodes) & set(mesh.groups[p.selection].node_ids.tolist()) for p in planes):
                raise InputError(
                    f"'{f.selection}' shares nodes with a symmetry plane across no axis, and "
                    "holds them in some steps or in local axes only; CalculiX can't combine "
                    "those yet",
                    code="unsupported",
                )
            continue
        values = {a: f.values[a].to_si() for a in "xyz" if a in f.values}
        comps = range(dofs) if f.type == "fixed" else ["xyz".index(a) for a in values]
        if any(abs(v) > 0 for v in values.values()) and any(
            set(nodes) & set(mesh.groups[p.selection].node_ids.tolist()) for p in planes
        ):
            raise InputError(f"'{f.selection}' prescribes a nonzero displacement on nodes of a "
                             "symmetry plane", code="unsupported")  # fmt: skip
        for n in nodes:
            held.setdefault(n, set()).update(comps)
    rows: dict[int, list[np.ndarray]] = {}
    for f in planes:
        if f.steps:
            raise InputError("a symmetry plane across no axis applies in every step on "
                             "CalculiX", code="unsupported")  # fmt: skip
        r = local_axes(project, f).rotation()
        directions = [r[:dofs, "xyz".index(a)] for a in f.values]
        for n in mesh.groups[f.selection].node_ids.tolist():
            rows.setdefault(n, []).extend(directions)
    out = []
    for n in sorted(rows):
        free = [d for d in range(dofs) if d not in held.get(n, set())]
        a = np.array([[row[d] for d in free] for row in rows[n]])
        for terms in _reduced(a, free):
            out += ["*EQUATION", str(len(terms))]
            out.append(", ".join(f"{n}, {d + 1}, {c:.13g}" for d, c in terms))
    return out


def _cyclic_equations(comp: Component, mesh: Mesh, physics_types) -> list[str]:
    """*EQUATION for a cyclic sector (ADR 0081 step 3): each target node follows its
    source node, turned (`puzzle.cyclic.rows`)."""
    if not comp.repeats():
        return []
    from puzzle.cyclic import rows

    out = []
    for terms in rows(comp, mesh, set(physics_types), mesh.planar):
        out += ["*EQUATION", str(len(terms))]
        out += [", ".join(f"{n}, {d}, {c:.13g}" for n, d, c in terms[i : i + 4])
                for i in range(0, len(terms), 4)]  # fmt: skip
    return out


def _reduced(a: np.ndarray, columns: list[int], tol: float = 1e-9) -> list[list[tuple]]:
    """Rows of a (constraints a · u = 0 over `columns`) in reduced row echelon form, each
    as [(dof, coefficient), ...] with its pivot first: each pivot is in no other row."""
    a = np.array(a, float)
    if a.size == 0:
        return []
    m, k = a.shape
    pivots, r = [], 0
    for c in range(k):
        if r == m:
            break
        p = r + int(np.argmax(np.abs(a[r:, c])))
        if abs(a[p, c]) < tol:
            continue
        a[[r, p]] = a[[p, r]]
        a[r] /= a[r, c]
        for i in range(m):
            if i != r:
                a[i] -= a[i, c] * a[r]
        pivots.append(c)
        r += 1
    out = []
    for i, c in enumerate(pivots):
        terms = [(columns[c], 1.0)] + [(columns[j], float(a[i, j])) for j in range(k)
                                       if j != c and abs(a[i, j]) > tol]  # fmt: skip
        out.append(terms)
    return out


def _rigid_bodies(rigid: dict) -> list[str]:
    """*RIGID BODY: the face's nodes follow the reference node (translations) and the
    rotation node (whose displacements are the rotations)."""
    out = []
    for selection, ref, rot, point in rigid.values():
        xyz = ", ".join(f"{c:.13g}" for c in point)
        out += ["*NODE", f"{ref}, {xyz}", f"{rot}, {xyz}"]
        out.append(f"*RIGID BODY, NSET={set_name('N', selection)}, REF NODE={ref}, ROT NODE={rot}")
    return out


def _features(
    features: list[Feature],
    mesh: Mesh,
    faces: FaceLookup,
    op: str,
    amplitudes=None,
    rigid=None,
    extra=None,
) -> list[str]:
    """The step's load and boundary cards; a feature following an amplitude goes in a
    card of its own with AMPLITUDE=. `extra`: rows for helper nodes (card -> rows)."""
    amplitudes = amplitudes or {}
    cards: dict[tuple[str, str | None], list[str]] = {
        (card, None): list(rows) for card, rows in (extra or {}).items()
    }
    for f in features:
        amp = amplitudes.get(f.amplitude) if f.amplitude else None
        rows = _feature_rows(f, mesh, faces, (rigid or {}).get(id(f)))
        for card, lines in rows.items():  # (card, amplitude) keys: a field's histories
            cards.setdefault(card if isinstance(card, tuple) else (card, amp), []).extend(lines)
    out: list[str] = []
    order = ("*BOUNDARY", "*CLOAD", "*DLOAD", "*CFLUX", "*DFLUX", "*FILM")
    for (card, amp), lines in sorted(
        cards.items(), key=lambda k: (order.index(k[0][0]), k[0][1] or "")
    ):
        if lines:
            out += [card + op + (f", AMPLITUDE={amp}" if amp else "")] + lines
    return out


def _feature_rows(f: Feature, mesh: Mesh, faces: FaceLookup, rigid=None) -> dict:
    boundary, cload, dload, cflux, dflux, film = [], [], [], [], [], []
    histories: dict[tuple[str, str], list[str]] = {}  # (card, amplitude) -> rows
    group = mesh.groups.get(f.selection)
    if group is None:
        raise InputError(f"{f.type} on '{f.selection}': no such selection in the mesh")
    nset = set_name("N", f.selection)
    v = {k: q.to_si() for k, q in f.values.items()}
    if f.type == "fixed" and mesh.planar:  # a 2D model's nodes move in the plane only
        boundary.append(f"{nset}, 1, 2, 0.")
    elif f.type == "fixed":  # on beam nodes it clamps: rotations too (ADR 0027)
        nodes = {int(n) for n in group.node_ids}
        sprung = SPRING_BEAMS.get()
        springy = sprung.nodes & nodes if sprung is not None else set()
        on_beams = _beam_nodes(mesh) & nodes
        if springy:  # ADR 0055: spring beams' rotations are their rotation nodes'
            boundary.append(f"{nset}, 1, 3, 0.")
            boundary += [f"{n}, 4, 6, 0." for n in sorted(on_beams - springy)]
            boundary += spring_beams.fixed_rows(sprung, group)
        else:
            boundary.append(f"{nset}, 1, {6 if on_beams else 3}, 0.")
    elif f.type == "displacement" and f.fields:  # per node, from a field (ADR 0044)
        u, present = feature_vector(f, "xyz", _step_given(), group.node_ids)
        boundary += [
            f"{n}, {d + 1}, {d + 1}, {u[i, d]:.10g}"
            for i, n in enumerate(group.node_ids)
            for d in present
            if not (mesh.planar and d == 2)
        ]
    elif f.type in VECTOR_LOADS:  # consistent nodal forces (ADR 0044): ∫N t dA, ∫N f dV
        # (a 2D model's: on its edges and region, times thickness or 2 pi r, ADR 0048)
        names = ("tx", "ty", "tz") if f.type == "traction" else ("fx", "fy", "fz")
        given = _step_given()
        nodal = traction_forces if f.type == "traction" else body_forces
        forces = nodal(group, mesh, lambda ids: feature_vector(f, names, given, ids)[0],
                       COMPONENT.get())  # fmt: skip
        dofs = (0, 1) if mesh.planar else range(3)  # z is out of a 2D model's plane
        for node, force in sorted(forces.items()):
            cload += [f"{node}, {d + 1}, {force[d]:.10g}" for d in dofs if force[d]]
    elif f.type == "displacement" and _by_equations(f):
        pass  # written once, as *EQUATION before the steps (_plane_equations)
    elif f.type == "displacement":
        held = held_components(f, mesh.planar)
        boundary += [
            f"{nset}, {d}, {d}, {v[axis]:.10g}"
            for d, axis in ((1, "x"), (2, "y"), (3, "z"))
            if axis in held
        ]
    elif f.type == "temperature":
        boundary.append(f"{nset}, 11, 11, {v['T']:.10g}")
    elif f.type == "force" and mesh.planar:  # on 2D edges, consistently (ADR 0048)
        forces = nodal_edge_forces(group, mesh, [v.get(a, 0.0) for a in "xyz"])
        cload += [
            f"{n}, {d + 1}, {fn[d]:.10g}" for n, fn in forces.items() for d in (0, 1) if fn[d]
        ]
    elif f.type == "force" and _on_shell_edge(mesh, group):  # along a shell's edge
        forces = nodal_edge_forces(group, mesh, [v.get(a, 0.0) for a in "xyz"])
        cload += [f"{n}, {d + 1}, {fn[d]:.10g}" for n, fn in forces.items() for d in range(3)
                  if fn[d]]  # fmt: skip
    elif f.type == "force":
        cload += _nodal_forces(group, mesh, [v.get(a, 0.0) for a in "xyz"])
    elif f.type == "pressure" and group.dim == 2 and _on_shells(mesh, group):
        # On a shell's own face (ADR 0027): a positive pressure pushes against the face's
        # normal, as on a solid's face; CalculiX's shell P pushes along it (Gmsh orients
        # the elements with the face).
        dload.append(f"{set_name('E', f.selection)}, P, {-v['p']:.10g}")
    elif f.type == "pressure" and _history(f, "p") is not None:  # in time or frequency
        histories.update(_history_rows(f, "p", "*DLOAD", "P", group, mesh, faces))
    elif f.type == "pressure" and "p" in f.fields and consistent_faces(group, mesh):
        # From a field (ADR 0044): consistent nodal forces ∫N (-p n) dA, the field's own
        # interpolant; a value per face would smear a field varying within a few faces.
        for node, force in sorted(pressure_forces(group, mesh, _given(f, "p")[0]).items()):
            cload += [f"{node}, {d + 1}, {force[d]:.10g}" for d in range(3) if force[d]]
    elif f.type == "pressure" and "p" in f.fields:  # per face, from a field (ADR 0044)
        dload += [f"{e}, P{n}, {p:.10g}" for e, n, p in _face_values(f, "p", group, mesh, faces)]
    elif f.type == "pressure":
        dload += [f"{e}, P{n}, {v['p']:.10g}" for e, n in _element_faces(group, mesh, faces)]
    elif f.type == "remote_force":  # an RBE3-equivalent traction (ADR 0037)
        load = remote_load(group, mesh, *remote_values(f))
        for node, force in sorted(nodal_traction(group, mesh, load.at).items()):
            cload += [f"{node}, {d + 1}, {force[d]:.10g}" for d in range(3) if force[d]]
    elif f.type == "remote_force_rigid" and rigid is not None:  # on the rigid body's nodes
        force, moment, _ = remote_values(f)
        _, ref, rot, _ = rigid
        cload += [f"{ref}, {d + 1}, {force[d]:.10g}" for d in range(3) if force[d]]
        cload += [f"{rot}, {d + 1}, {moment[d]:.10g}" for d in range(3) if moment[d]]
    elif f.type == "remote_displacement":  # the face moves rigidly, every component
        motion = rigid_motion(f, group, mesh)
        u = motion.at(mesh.node_coords(group.node_ids))
        boundary += [
            f"{n}, {d + 1}, {d + 1}, {u[i, d]:.10g}"
            for i, n in enumerate(group.node_ids)
            for d in range(3)
        ]
    elif f.type in BODY_LOADS and spring_beams.in_part(SPRING_BEAMS.get(), f.selection):
        cload += spring_beams.body_rows(SPRING_BEAMS.get(), f, group, mesh)  # ADR 0055
    elif f.type in BODY_LOADS:  # per volume, on the body's elements (ADR 0037)
        load, elset = body_load(f), set_name("E", f.selection)
        if load.uniform is not None:
            b = np.asarray(load.uniform)
            size = float(np.linalg.norm(b))
            if size:
                d = b / size
                dload.append(f"{elset}, GRAV, {size:.10g}, {d[0]:.10g}, {d[1]:.10g}, {d[2]:.10g}")
        elif load.omega:
            c, n = load.centre, load.axis
            dload.append(
                f"{elset}, CENTRIF, {load.omega**2:.10g}, {c[0]:.10g}, {c[1]:.10g}, "
                f"{c[2]:.10g}, {n[0]:.10g}, {n[1]:.10g}, {n[2]:.10g}"
            )
    elif f.type == "heat_generation" and "q" in f.fields:  # from a field (ADR 0044, 0047)
        field = _given(f, "q")[0]
        if field is None:
            raise InputError(f"heat generation on '{f.selection}': its field was not mapped")
        # Consistent nodal heat flows ∫ N_k q dV on the elements' own (curved) shape, so
        # the total is the field's integral: what a transferred loss keeps.
        flows = body_forces(group, mesh, lambda ids: field.at(ids)[:, :1])
        cflux += [f"{n}, 11, {q[0]:.10g}" for n, q in sorted(flows.items()) if q[0]]
    elif f.type == "heat_generation":  # W/m³ on the body's elements
        dflux.append(f"{set_name('E', f.selection)}, BF, {v['q']:.10g}")
    elif f.type == "heat_flux" and _history(f, "q") is not None:
        histories.update(_history_rows(f, "q", "*DFLUX", "S", group, mesh, faces))
    elif f.type == "heat_flux" and "q" in f.fields and consistent_faces(group, mesh):
        field = _given(f, "q")[0]  # consistent nodal heat flows ∫N q dA (ADR 0044)
        flows = flux_sources(group, mesh, field.at)
        cflux += [f"{node}, 11, {q:.10g}" for node, q in sorted(flows.items()) if q]
    elif f.type == "heat_flux" and "q" in f.fields:
        dflux += [f"{e}, S{n}, {q:.10g}" for e, n, q in _face_values(f, "q", group, mesh, faces)]
    elif f.type == "heat_flux":
        dflux += [f"{e}, S{n}, {v['q']:.10g}" for e, n in _element_faces(group, mesh, faces)]
    elif f.type == "convection":
        hs = _face_values(f, "h", group, mesh, faces, v.get("h"))
        ts = _face_values(f, "T_inf", group, mesh, faces, v.get("T_inf"))
        film += [
            f"{e}, F{n}, {t:.10g}, {h:.10g}" for (e, n, h), (_, _, t) in zip(hs, ts, strict=True)
        ]
    return {
        "*BOUNDARY": boundary,
        "*CLOAD": cload,
        "*DLOAD": dload,
        "*CFLUX": cflux,
        "*DFLUX": dflux,
        "*FILM": film,
        **histories,
    }


CONTACTS = {"bonded_nonconformal", "frictionless", "frictional", "no_separation", "rough"}
# Contacts written as surface-to-surface *CONTACT PAIRs (the rest are ties or shared nodes).
PAIRS = frozenset({"frictionless", "frictional", "no_separation", "rough"})
# A rough contact is friction without slip (Ansys's Rough): Coulomb with a coefficient no
# real interface reaches, so a closed point sticks; it still opens under tension.
ROUGH_MU = 1.0e3
# No separation on CalculiX: PRESSURE-OVERCLOSURE=TIED takes a stick slope (*FRICTION);
# this fraction of the normal penalty leaves the faces free to slide in effect.
SLIDE = 1.0e-6
SLACK = 1e-4  # a unilateral thread flank's stiffness in tension, a fraction of k
AXISYMMETRIC_SECTOR = 2.0 / 360.0  # the slice CalculiX expands an axisymmetric model to
THREADS = frozenset({"bonded", "no_separation", "frictionless"})  # ADR 0076; not friction yet
# Contact penalty K = factor × E / h, by the contact's stiffness. Measured on the
# bolted bracket (from the full load, 8 cores) and on a stack loaded through its
# interface (test_contact), where the interface's give shows most (~8 % / factor):
#   accurate 50: 88 iterations, 27 min; the stack within 0.2 %
#   balanced 10: 44 iterations, 14 min; the bracket's deflection within 0.05 %, the stack 0.8 %
#   fast 1 (0.5 measured): 17 iterations, 5 min; the bracket 0.7 %, the stack 8 %
# extensions["calculix"]["penalty_factor"] overrides it per contact.
PENALTY_FACTORS = {"accurate": 50.0, "balanced": 10.0, "fast": 1.0}


def _contacts(project: Project, comp: Component, mesh: Mesh, faces: FaceLookup) -> list[str]:
    """Model-level contact definitions; the source is the slave side, the target the master.

    - A nonconformal bond is a *TIE: slave nodes follow the master faces.
    - Frictionless and frictional contact are surface-to-surface *CONTACT PAIRs with a
      linear penalty: K = factor × E / h (the softer material, the slave face size;
      `PENALTY_FACTOR`, as Ansys's FKN), so the overclosure stays a small fraction of
      an element. Friction adds *FRICTION with a stick slope of the same order.
    - No separation is the same pair with PRESSURE-OVERCLOSURE=TIED (the penalty acts in
      tension as in compression) and a stick slope SLIDE × K, which TIED requires but
      which holds nothing: closed in the normal, free to slide.
    - Rough is the linear pair with *FRICTION at μ = ROUGH_MU: no slip while closed, and
      it opens.
    - In a study solving heat, a contact's conductance is *GAP CONDUCTANCE on its pair
      (a bond with one is a pair too: a *TIE would join the temperatures); a pair without
      one passes no heat. Heat steps alone: the penalty is nominal (nothing moves).
    """
    out: list[str] = []
    conducting = CONDUCTING.get()
    for i, c in enumerate(comp.contacts, start=1):
        if c.capability == "bonded_conformal" or c.thread is not None:  # threads: _threads
            continue
        conducts = any(c is d for d in conducting)
        names, slave_faces = [], []
        for role, selection in (("SLAVE", c.source), ("MASTER", c.target)):
            group = mesh.groups.get(selection)
            if group is None:
                raise InputError(f"contact '{c.name}': no selection '{selection}' in the mesh")
            name = set_name(f"S{i}{role[0]}", selection)
            hits = _element_faces(group, mesh, faces)
            out.append(f"*SURFACE, NAME={name}, TYPE=ELEMENT")
            out += [f"{e}, S{n}" for e, n in hits]
            names.append(name)
            if role == "SLAVE":
                slave_faces = hits
                slave_area = surface_area(group, mesh)
        if c.capability == "bonded_nonconformal" and not conducts:
            out += [f"*TIE, NAME={set_name('T', c.name)}", ", ".join(names)]
            continue
        if HEAT_ONLY.get():
            stiffness = 1.0  # CalculiX wants a surface behaviour; no step moves the faces
            soft = 1.0
        else:
            _factor, soft, _h, stiffness = _penalty(project, comp, c, slave_area,
                                                    len(slave_faces))  # fmt: skip
        interaction = set_name("I", c.name)
        out += [
            f"*CONTACT PAIR, INTERACTION={interaction}, TYPE=SURFACE TO SURFACE",
            ", ".join(names),
            f"*SURFACE INTERACTION, NAME={interaction}",
            "*SURFACE BEHAVIOR, PRESSURE-OVERCLOSURE="
            + ("TIED" if c.type == "no_separation" and not HEAT_ONLY.get() else "LINEAR"),
            f"{stiffness:.6g}",
        ]
        if conducts:  # conductance against contact pressure, interpolated linearly
            out += ["*GAP CONDUCTANCE", *_conductance_rows(c, soft)]
        if HEAT_ONLY.get():
            continue
        if c.type in ("frictional", "rough"):
            mu = c.friction if c.type == "frictional" else ROUGH_MU
            out += ["*FRICTION", f"{mu:.10g}, {stiffness:.6g}"]
        elif c.type == "no_separation":  # TIED needs a stick slope: one too small to hold
            out += ["*FRICTION", f"{SLIDE:.6g}, {stiffness * SLIDE:.6g}"]  # μ > 0: required
    return out


def _conductance_rows(c, reach: float) -> list[str]:
    """*GAP CONDUCTANCE rows (conductance, contact pressure, temperature) for h = h0 + a p:
    h0 at no pressure and, with a slope, the line again at `reach` (the softer E, which no
    contact pressure comes near), so CalculiX's linear interpolation is the line itself."""
    h0 = c.conductance.to_si() if c.conductance is not None else 0.0
    rows = [f"{h0:.10g}, 0., 0."]
    if c.conductance_per_pressure is not None:
        a = c.conductance_per_pressure.to_si()
        rows.append(f"{h0 + a * reach:.10g}, {reach:.10g}, 0.")
    return rows


def _penalty(project, comp, c, slave_area: float, faces: int):
    """A contact pair's penalty: (factor, the softer E, slave face size h, K = factor E / h).

    The softer body governs the local compliance; a rigid-ish platen must not stiffen
    the penalty (it made rim contact chatter in the Belleville check). Bending-dominated
    line contact (disc springs, rims) may need less, as Ansys advises 0.01-0.1 of its
    default there: extensions["calculix"]["penalty_factor"]."""
    h = (slave_area / max(faces, 1)) ** 0.5
    factor = float(c.extensions.get("calculix", {}).get(
        "penalty_factor", PENALTY_FACTORS[c.stiffness]
    ))  # fmt: skip
    soft = min(_modulus(project, comp, c.source), _modulus(project, comp, c.target))
    return factor, soft, h, factor * soft / h


def contact_summary(project: Project, comp: Component, mesh: Mesh | None = None) -> dict:
    """What `_contacts` writes for each contact, in words (ADR 0056); with a mesh, the
    penalty's numbers too. Built from the same functions the deck is."""
    from puzzle.contact_check import moved_words, shown_length

    out = {}
    for c in comp.contacts:
        if c.capability == "bonded_conformal":
            out[c.name] = "Shared nodes (meshed conformally): nothing to write"
            continue
        if c.capability not in CONTACTS:
            out[c.name] = f"Not written: CalculiX refuses {c.capability.replace('_', ' ')}"
            continue
        if c.capability == "bonded_nonconformal":
            out[c.name] = (f"*TIE: the nodes of {c.source} (slave) follow the faces of "
                           f"{c.target} (master)")  # fmt: skip
            continue
        factor = float(c.extensions.get("calculix", {}).get(
            "penalty_factor", PENALTY_FACTORS[c.stiffness]))  # fmt: skip
        law = "tied (no separation, free to slide)" if c.type == "no_separation" else "linear"
        text = (f"*CONTACT PAIR, surface to surface, slave {c.source}; {law} penalty "
                f"K = {factor:g} E/h")  # fmt: skip
        group = mesh.groups.get(c.source) if mesh is not None else None
        if group is not None:
            try:
                faces = sum(len(b.ids) for b in surface_blocks(group, mesh))
                _f, soft, h, k = _penalty(project, comp, c, surface_area(group, mesh), faces)
                text += f" = {k:.3g} N/m³ (E = {soft / 1e9:.4g} GPa, h = {shown_length(h)})"
            except InputError as exc:
                text += f" ({exc.message})"
        else:
            text += " (h from the mesh)"
        if c.type == "frictional":
            text += f"; *FRICTION μ = {c.friction:g}, stick slope K"
        elif c.type == "rough":
            text += f"; *FRICTION μ = {ROUGH_MU:g} (rough: no slip while closed), stick slope K"
        text += moved_words(c)
        text += "; static steps start at the full load and CalculiX cuts back if it must"
        out[c.name] = text
    return out


def _modulus(project: Project, comp: Component, selection: str) -> float:
    """Young's modulus of the material on the part that `selection` belongs to."""
    part = selection.split("/", 1)[0]
    for a in comp.materials:
        if a.selection == part or a.selection.startswith(part + "/"):
            props = project.get(a.material, Material).properties
            if "youngs_modulus" in props:
                return props["youngs_modulus"].to_si()
    raise InputError(f"contact on '{selection}' needs a youngs_modulus on its part's material")


def _keyed(i) -> str:
    """An input's key in GIVEN: its feature key, and its step when it has one."""
    return i.source if i.step is None else f"{i.source}@{i.step}"


def _given(f, name):
    """The field mapped for a feature's value (this step's when it varies in time), and
    its key in GIVEN."""
    from puzzle.fields import feature_key

    given, key = GIVEN.get() or {}, feature_key(f, name)
    own = f"{key}@{STEP_INDEX.get()}"
    return (given[own], own) if own in given else (given.get(key), key)


def _step_given() -> dict:
    """GIVEN as this step sees it: a value varying in time is its "key@k" for this step."""
    given, suffix = GIVEN.get() or {}, f"@{STEP_INDEX.get()}"
    out = {k: v for k, v in given.items() if "@" not in k}
    out |= {k[: -len(suffix)]: v for k, v in given.items() if k.endswith(suffix)}
    return out


def _history(f, name):
    """A transient step's times for a feature value following a field in time, or a
    harmonic step's frequencies for one varying with frequency; None otherwise."""
    if name not in f.fields:
        return None
    return (HISTORY_TIMES.get() or {}).get(_given(f, name)[1])


def _history_rows(f, name, card, label, group, mesh: Mesh, faces: FaceLookup) -> dict:
    """A value following a field in time through a transient step (ADR 0044): each face
    loaded by 1 times an amplitude of its own history (the mean of its nodes' values at
    each of the field's times, against step time), one amplitude per distinct history.
    A field varying with frequency gives amplitudes against frequency, which is how a
    *STEADY STATE DYNAMICS step reads them: each frequency's load, linear between."""
    field, times = _given(f, name)[0], _history(f, name)
    known = HISTORIES.get()
    rows: dict[tuple[str, str], list[str]] = {}
    for b in surface_blocks(group, mesh):
        shape = b.connectivity.shape
        means = field.at(b.connectivity.ravel()).reshape(*shape, len(times)).mean(axis=1)
        for (e, n), h in zip(faces.of(b, group, mesh), means, strict=True):
            key = (tuple(times), tuple(float(f"{v:.10g}") for v in h))
            amp = known.setdefault(key, f"FIELD{len(known) + 1}")
            rows.setdefault((card, amp), []).append(f"{e}, {label}{n}, 1.")
    return rows


def _face_values(f, name, group, mesh: Mesh, faces: FaceLookup, uniform=None):
    """(element, face number, value) per face of the selection: the mean of a field's
    nodal values over the face's nodes (ADR 0044), or `uniform` when it has no field."""
    field = _given(f, name)[0] if name in f.fields else None
    if field is None and name in f.fields:
        raise InputError(f"{f.type} on '{f.selection}': its field for {name} was not mapped")
    out = []
    for b in surface_blocks(group, mesh):
        hits = faces.of(b, group, mesh)
        if field is None:
            out += [(e, n, uniform) for e, n in hits]
            continue
        nodal = field.at(b.connectivity.ravel())[:, 0].reshape(b.connectivity.shape)
        if f.fields[name].mapping == "conservative":  # ADR 0044: each face's own ∫ v dA / A
            from puzzle.adapters.common import face_shares

            shares = face_shares(b, mesh)
            means = (shares * nodal).sum(axis=1) / shares.sum(axis=1)
        else:
            means = nodal.mean(axis=1)
        out += [(e, n, float(m)) for (e, n), m in zip(hits, means, strict=True)]
    return out


def _element_faces(group, mesh: Mesh, faces: FaceLookup) -> list[tuple[int, int]]:
    return [hit for b in surface_blocks(group, mesh) for hit in faces.of(b, group, mesh)]


def _nodal_forces(group, mesh: Mesh, total: list[float]) -> list[str]:
    """Spread a total force as a uniform traction, consistently over the selection's faces."""
    if group.dim != 2:
        share = np.asarray(total) / len(group.node_ids)
        return [
            f"{n}, {d}, {share[d - 1]:.10g}"
            for n in group.node_ids
            for d in (1, 2, 3)
            if share[d - 1]
        ]
    weights: dict[int, float] = {}
    for b in surface_blocks(group, mesh):
        if b.element not in NODE_SHARES:
            raise InputError(f"force on {b.element} faces is not supported yet")
        xyz = mesh.node_coords(b.connectivity[:, :3].ravel()).reshape(-1, 3, 3)
        areas = 0.5 * np.linalg.norm(np.cross(xyz[:, 1] - xyz[:, 0], xyz[:, 2] - xyz[:, 0]), axis=1)
        if b.element in ("quad4", "quad8"):
            q = mesh.node_coords(b.connectivity[:, [0, 2, 3]].ravel()).reshape(-1, 3, 3)
            areas = areas + 0.5 * np.linalg.norm(
                np.cross(q[:, 1] - q[:, 0], q[:, 2] - q[:, 0]), axis=1
            )
        for nodes, area in zip(b.connectivity, areas, strict=True):
            for node, share in zip(nodes, NODE_SHARES[b.element], strict=True):
                if share:
                    weights[int(node)] = weights.get(int(node), 0.0) + area * share
    area_total = sum(weights.values())
    rows = []
    for node, w in sorted(weights.items()):
        for d in (1, 2, 3):
            if total[d - 1]:
                rows.append(f"{node}, {d}, {total[d - 1] * w / area_total:.10g}")
    return rows


def _row(values) -> str:
    """One element line; CalculiX continues long element lines on the next line."""
    values = [str(int(v)) for v in values]
    head, tail = values[:16], values[16:]
    return ", ".join(head) + ("," + "\n" + ", ".join(tail) if tail else "")


def _chunks(ids, per_line: int = 16) -> list[str]:
    ids = [str(int(i)) for i in ids]
    return [", ".join(ids[i : i + per_line]) + "," for i in range(0, len(ids), per_line)]


# --- ADR 0044 stage 3: initial stress, nodal shell thickness, graded materials -------------


def _initial_stresses(comp: Component, mesh: Mesh, study: Study, inputs=()) -> list[str]:
    """*INITIAL CONDITIONS, TYPE=STRESS: each element's stress at its integration points
    (gauss.f's), interpolated from the nodal field by the element's shape functions. The
    data lines are element, point, then σ11, σ22, σ33, σ12, σ13, σ23. CalculiX takes it
    as the stress the static step starts from, in linear steps and NLGEOM ones alike: a
    stress that isn't self-equilibrated relaxes (a free bar under σ0 shortens σ0 L / E)."""
    from puzzle.adapters.graded import (
        initial_stresses,
        integration_points,
        nodal,
        solid_blocks,
        stress_field,
        uniform_stress,
    )

    features = initial_stresses(comp, study, "CalculiX")
    if not features:
        return []
    if any(i.role == "prestress" for i in inputs):
        raise InputError(
            "an initial stress and a transferred prestress together are not written: "
            "CalculiX's prestress is a replayed step",
            code="unsupported",
        )
    by_element: dict[int, np.ndarray] = {}
    for f in features:
        group = mesh.groups.get(f.selection)
        if group is None:
            raise InputError(f"initial stress on '{f.selection}': no such selection in the mesh")
        field = stress_field(f, GIVEN.get() or {})
        for b in solid_blocks(group, mesh):
            shape = integration_points(b.element)  # (points, nodes)
            if field is None:
                at = np.broadcast_to(uniform_stress(f), (len(b.ids), len(shape), 6))
            else:
                values = nodal(field, b.connectivity.ravel()).reshape(*b.connectivity.shape, 6)
                at = np.einsum("pk,ekc->epc", shape, values)
            for eid, s in zip(b.ids.tolist(), at, strict=True):
                by_element[eid] = by_element.get(eid, 0.0) + s
    out = ["*INITIAL CONDITIONS, TYPE=STRESS"]
    for eid in sorted(by_element):
        for p, s in enumerate(by_element[eid], start=1):  # ours xx yy zz xy yz zx
            out.append(f"{eid}, {p}, " + _row_floats([s[0], s[1], s[2], s[3], s[5], s[4]]))
    return out


def _nodal_thickness(s, mesh: Mesh, material: str, offset: str) -> list[str]:
    """A shell section whose thickness varies (ADR 0044 stage 3): *NODAL THICKNESS per
    node from the mapped field, and NODAL THICKNESS on the section (whose own line is
    then only read past)."""
    from puzzle.adapters.graded import nodal
    from puzzle.fields import shell_key

    field = (GIVEN.get() or {}).get(shell_key(s.selection))
    if field is None:
        raise InputError(f"the shell thickness on '{s.selection}': its field was not mapped")
    nodes = mesh.groups[s.selection].node_ids
    t = nodal(field, nodes)[:, 0]
    return [
        f"*SHELL SECTION, ELSET={set_name('E', s.selection)}, MATERIAL={material}{offset}, "
        "NODAL THICKNESS",
        f"{s.thickness.to_si():.10g}",
        "*NODAL THICKNESS",
        *(f"{int(n)}, {v:.10g}" for n, v in zip(nodes, t, strict=True)),
    ]


def _graded(assignment) -> dict:
    """A material assignment's field-driven properties this deck writes: key -> field."""
    from puzzle.fields import material_key

    given = GIVEN.get() or {}
    out = {}
    for prop in assignment.fields:
        field = given.get(material_key(assignment.selection, prop))
        if field is not None:  # None: a property the study's physics doesn't use
            out[prop] = field
    return out


def _graded_materials(
    assignment, material: Material, graded: dict, comp: Component, mesh: Mesh, name: str,
    expansion: bool, damping,
) -> list[str]:  # fmt: skip
    """A graded material (ADR 0044 stage 3): each element's property is the mean of its
    nodes' mapped values, and elements are binned into materials so none is more than
    `graded.TOLERANCE` (0.5 %) from its bin's value: one *MATERIAL, element set and
    *SOLID SECTION per bin."""
    from puzzle.adapters.graded import TOLERANCE, binned, element_values, solid_blocks
    from puzzle.model.schema import Quantity

    if material.models.used():
        raise InputError(
            f"material '{material.name}': a property from a field is written for isotropic "
            "elastic materials only (no plasticity, no material axes)",
            code="unsupported",
        )
    tables = thermal_tables(material, comp)
    if "thermal_conductivity" in graded and "thermal_conductivity" in tables:
        raise InputError(
            f"material '{material.name}': its conductivity comes from a field, so its "
            "temperature table can't apply; set the heat physics' temperature-dependent "
            "materials off",
            code="unsupported",
        )
    group = mesh.groups[assignment.selection]
    blocks = solid_blocks(group, mesh)
    ids = np.concatenate([b.ids for b in blocks])
    labels = np.zeros(len(ids), dtype=int)
    levels: dict[str, np.ndarray] = {}
    props = sorted(graded)
    per = {}
    for prop in props:
        values = np.concatenate([element_values(graded[prop], b)[:, 0] for b in blocks])
        per[prop], levels[prop], _ = binned(values, TOLERANCE)
    keys = np.column_stack([per[p] for p in props])
    combos, labels = np.unique(keys, axis=0, return_inverse=True)
    out = []
    for k, combo in enumerate(combos, start=1):
        unit = {"youngs_modulus": "Pa", "thermal_conductivity": "W/(m*K)"}
        props_k = dict(material.properties)
        for prop, level in zip(props, combo, strict=True):
            props_k[prop] = Quantity(value=float(levels[prop][level]), unit=unit[prop])
        m = material.model_copy(update={"properties": props_k})
        mname, eset = f"{name}_{k}", f"E_{name}_{k}"
        out += [f"*MATERIAL, NAME={mname}", *_material_cards(m, comp, expansion)]
        if damping is not None:
            out.append(f"*DAMPING, ALPHA={damping[0]:.10g}, BETA={damping[1]:.10g}")
        out += [f"*ELSET, ELSET={eset}", *_chunks(ids[labels.ravel() == k - 1])]
        out.append(f"*SOLID SECTION, ELSET={eset}, MATERIAL={mname}")
    return out
