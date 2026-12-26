"""Mesh helpers shared by solver adapters."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

import numpy as np

from puzzle.errors import PuzzleError
from puzzle.mesh.mesh import CellBlock, Group, Mesh

# Volume element faces as corner positions (Gmsh corner order), numbered the way
# CalculiX numbers them (S1, S2, ...). Other solvers only use the parent element.
FACES = {
    "tet4": [(0, 1, 2), (0, 3, 1), (1, 3, 2), (2, 3, 0)],
    "tet10": [(0, 1, 2), (0, 3, 1), (1, 3, 2), (2, 3, 0)],
    "hex8": [(0, 1, 2, 3), (4, 7, 6, 5), (0, 4, 5, 1), (1, 5, 6, 2), (2, 6, 7, 3), (3, 7, 4, 0)],
    "hex20": [(0, 1, 2, 3), (4, 7, 6, 5), (0, 4, 5, 1), (1, 5, 6, 2), (2, 6, 7, 3), (3, 7, 4, 0)],
    "wedge6": [(0, 1, 2), (3, 4, 5), (0, 1, 4, 3), (1, 2, 5, 4), (2, 0, 3, 5)],
    "wedge15": [(0, 1, 2), (3, 4, 5), (0, 1, 4, 3), (1, 2, 5, 4), (2, 0, 3, 5)],
    # Lagrange bricks and prisms (27 and 18 nodes): their corners as the others'.
    "hex27": [(0, 1, 2, 3), (4, 7, 6, 5), (0, 4, 5, 1), (1, 5, 6, 2), (2, 6, 7, 3), (3, 7, 4, 0)],
    "wedge18": [(0, 1, 2), (3, 4, 5), (0, 1, 4, 3), (1, 2, 5, 4), (2, 0, 3, 5)],
    # 2D elements' faces are their edges (ADR 0048), numbered as CalculiX and Abaqus do.
    "tri3": [(0, 1), (1, 2), (2, 0)],
    "tri6": [(0, 1), (1, 2), (2, 0)],
    "quad4": [(0, 1), (1, 2), (2, 3), (3, 0)],
    "quad8": [(0, 1), (1, 2), (2, 3), (3, 0)],
    "quad9": [(0, 1), (1, 2), (2, 3), (3, 0)],
}

BODY_LOADS = {"gravity", "acceleration", "rotation"}  # ADR 0037: on bodies, per volume
REMOTE = {"remote_force", "remote_force_rigid", "remote_displacement"}  # ADR 0037: on faces
PRETENSION = {"bolt_pretension", "bolt_adjustment"}  # ADR 0037: on a section face
# ADR 0044 stage 2: a force per volume (no density) and a force per area, uniform or
# from imported fields.
VECTOR_LOADS = {"body_force", "traction"}
STRUCTURAL = (
    {"fixed", "displacement", "force", "pressure", "elastic_support", "compression_only_support"}
    | BODY_LOADS
    | REMOTE
    | PRETENSION
    | VECTOR_LOADS
)
HOLDING = ("fixed", "displacement", "remote_displacement")  # kept as constraints in modal
# What a modal step keeps besides the constraints: stiffness, never dropped (ADR 0090
# ELMER-3: Elmer's modal filter took the foundation away, and the free body's modes came
# back; tests/integration/test_elastic_support.py's bouncing block on all four)
STIFFNESS = (*HOLDING, "elastic_support")
THERMAL = {"temperature", "heat_flux", "convection"}
HEAT_SOURCES = {"heat_generation"}  # ADR 0047: per volume, on bodies (the FE solvers)
FLUID = {"velocity_inlet", "mass_flow_inlet", "pressure_outlet", "wall", "symmetry"}
ELECTROSTATIC = {"electric_potential", "ground", "surface_charge"}
CURRENTS = {"electric_potential", "ground"}  # direct current (ADR 0111)
MAGNETIC = {
    "coil_current",
    "stranded_coil",
    "coil_start",
    "coil_end",
    "magnetic_insulation",
    "magnetic_symmetry",
}  # ADR 0047


ROOM_K = 293.15


def initial_temperature(physics) -> float:
    """The `initial_temperature` setting of a heat-transfer physics, in K (default 20 °C)."""
    value = physics.settings.get("initial_temperature") if physics is not None else None
    if value is None:
        return ROOM_K
    if isinstance(value, dict):  # a quantity as stored in settings: {"value", "unit"}
        from puzzle.model.schema import Quantity

        value = Quantity(**value)
    return value.to_si() if hasattr(value, "to_si") else float(value)


THERMAL_TABLES = ("thermal_conductivity", "specific_heat", "density")


def thermal_tables(material, component) -> dict[str, list[tuple[float, float]]]:
    """Temperature tables to write for a heat-transfer solve: property -> [(T in K, SI value)].

    A material's tables are used when the component solves heat transfer, unless its
    physics sets `temperature_dependent_materials = false`; properties without a table
    keep their single value. Tables are held constant beyond their ends.
    """
    heat = next((ph for ph in component.physics if ph.type == "heat_transfer"), None)
    if heat is None or not heat.settings.get("temperature_dependent_materials", True):
        return {}
    from puzzle.model.schema import Quantity

    out = {}
    for prop in THERMAL_TABLES:
        table = material.tables.get(prop)
        if table is None or len(table.curve()) < 2:
            continue
        scale = Quantity(value=1.0, unit=table.unit).to_si()  # table values are in its unit
        out[prop] = [(t, v * scale) for t, v in table.curve()]
    return out


def time_settings(step) -> tuple[float, float, int]:
    """(time_step, end_time, number of steps) of a transient solve step, in s."""
    try:
        dt, end = (step.settings[k] for k in ("time_step", "end_time"))
    except KeyError as missing:
        raise InputError(f"a transient step needs a {missing} setting") from None
    dt = dt.to_si() if hasattr(dt, "to_si") else float(dt)
    end = end.to_si() if hasattr(end, "to_si") else float(end)
    if dt <= 0 or end <= 0:
        raise InputError("time_step and end_time must be positive")
    return dt, end, max(1, round(end / dt))


def check_contacts(component, implemented: set[str], solver: str, threads=frozenset()) -> None:
    """Refuse contacts this adapter doesn't write yet.

    Conformal bonded contacts need nothing from a solver (the parts share nodes), so
    they are always accepted. Anything else unwritten would leave the parts unconnected.
    A threaded contact (ADR 0076) is written only where `threads` holds its type: never
    as a plain tie or contact pair, which would drop the flanks.
    """
    for c in component.contacts:
        if c.thread is not None:
            if c.type not in threads:
                raise InputError(
                    f"the {solver} adapter does not write a threaded {c.type} contact "
                    f"('{c.name}') yet",
                    code="unsupported",
                    path=c.name,
                )
            continue
        if c.capability != "bonded_conformal" and c.capability not in implemented:
            raise InputError(
                f"the {solver} adapter does not write {c.capability} contact ('{c.name}') yet",
                code="unsupported",
                path=c.name,
            )


def solves_heat(component, study) -> bool:
    """Whether any of the study's solve steps solves heat (a step listing no physics
    solves all of the component's)."""
    own = {p.type for p in component.physics}
    return any("heat_transfer" in (set(s.physics) or own) for s in study.solve_steps())


def refuse_conductance(component, study, solver: str) -> None:
    """Refuse a contact's conductance (ADR 0111) in a study solving heat where this
    adapter doesn't write it; outside heat it means nothing and is left alone."""
    held = [c.name for c in component.contacts if c.conducts]
    if held and solves_heat(component, study):
        raise InputError(
            f"the {solver} adapter does not write a contact's conductance yet "
            f"({', '.join(held)}); CalculiX and MOOSE do",
            code="unsupported",
            path=held[0],
        )


def refuse_line_bodies(mesh, solver: str) -> None:
    """Refuse beams and shells (line and sheet bodies, ADR 0027) where the adapter
    writes solids only: their elements would otherwise be dropped from the model."""
    what = [w for w, blocks in (("beams (line bodies)", mesh.beam_blocks()),
            ("shells (sheet bodies)", mesh.shell_blocks())) if blocks]  # fmt: skip
    if what:
        raise InputError(
            f"the {solver} adapter does not write {' or '.join(what)} yet; "
            "CalculiX and Code_Aster do",
            code="unsupported",
        )


def refuse_large_deflection(steps, solver: str) -> None:
    """Refuse geometric_nonlinearity where the adapter only writes small-deflection statics."""
    if any(s.settings.get("geometric_nonlinearity") for s in steps):
        raise InputError(
            f"the {solver} adapter does not run geometrically nonlinear steps yet; "
            "CalculiX and Code_Aster do",
            code="unsupported",
        )


def rayleigh(study) -> tuple[float, float] | None:
    """Rayleigh damping (ADR 0041): C = α M + β K, from a structural transient or
    harmonic step's `rayleigh_alpha` (1/s) and `rayleigh_beta` (s); None when no step
    asks for it. One pair per study: solvers take it with the material."""
    pairs = {
        (float(s.settings.get("rayleigh_alpha", 0.0)), float(s.settings.get("rayleigh_beta", 0.0)))
        for s in study.solve_steps()
        if s.type in ("transient", "frequency_domain") and s.solves("solid_mechanics")
    }
    pairs.discard((0.0, 0.0))
    if len(pairs) > 1:
        raise InputError(
            "the steps of one study must share their Rayleigh damping", code="unsupported"
        )
    return pairs.pop() if pairs else None


def check_dynamics(step, solver: str, modal: bool) -> None:
    """What a structural transient or harmonic step asks that this solver can't do here
    (ADR 0041): refused with the reason, never ignored. `modal`: the step is solved by
    modal superposition here."""
    s = step.settings
    if s.get("method", "direct") not in ("direct", "modal"):
        raise InputError(f"method is direct or modal, not '{s['method']}'", code="invalid")
    if "damping_ratio" in s and not modal:
        raise InputError(
            f"a modal damping ratio needs modal superposition: set method to modal, or give "
            f"Rayleigh damping (rayleigh_alpha, rayleigh_beta) for {solver}'s direct solve",
            code="unsupported",
        )


# Modal steps (ADR 0090 package 6): a count that ends inside a pair of equal modes (a
# round bar's two bending directions) returned half the pair from CalculiX, a shape of
# its own choosing in that pair's plane, and failed Code_Aster's Sturm check (five
# modes where four were found). CalculiX and Code_Aster compute MODE_MARGIN more, and
# `whole_pairs` keeps the count asked for plus any mode within PAIR_TOL of the last
# kept: a pair is returned whole or not at all. PAIR_TOL is Code_Aster's own search
# band about a computed frequency (twice its default PREC_SHIFT of 0.25 %).
MODE_MARGIN = 3
PAIR_TOL = 5e-3


MARGINED = frozenset({"calculix", "code_aster"})  # the adapters computing the margin


def computed_modes(asked: int) -> int:
    """How many modes CalculiX and Code_Aster are asked for, to return `asked` whole."""
    return asked + MODE_MARGIN


def whole_pairs(results, study) -> None:
    """Each modal step's modes cut to the count asked for, its last pair kept whole
    (`MODE_MARGIN`), on the solvers that computed the margin (others are left as they
    answered). Modes past the count that aren't a kept mode's partner go."""
    if study.solver not in MARGINED:
        return
    steps = study.solve_steps()
    by_step: dict[int, list] = {}
    for s in results.steps:
        index = s.index
        if (s.mode is not None and 1 <= index <= len(steps) and steps[index - 1].type == "modal"
                and s.kind == "modal"):  # fmt: skip
            by_step.setdefault(index, []).append(s)
    dropped = set()
    for index, modes in by_step.items():
        asked = int(steps[index - 1].settings.get("modes", 10))
        modes = sorted(modes, key=lambda s: (s.value, s.mode))
        kept = modes[:asked]
        for s in modes[asked:]:
            if not kept or abs(s.value - kept[-1].value) > PAIR_TOL * abs(kept[-1].value):
                break
            kept.append(s)
        dropped |= {id(s) for s in modes if s not in kept}
    results.steps = [s for s in results.steps if id(s) not in dropped]


def frequency_list(step) -> list[float]:
    """A harmonic step's frequencies in Hz (ADR 0041): `frequencies` as text ("50, 100,
    200"), or `start_frequency` to `end_frequency` in `points` steps, `spacing` linear
    or log."""
    s = step.settings
    if "frequencies" in s:
        try:
            values = [
                float(f) for f in str(s["frequencies"]).replace(";", ",").split(",") if f.strip()
            ]
        except ValueError as exc:
            raise InputError(
                "frequencies: numbers in Hz, e.g. 50, 100, 200", code="invalid"
            ) from exc
    else:
        missing = [k for k in ("start_frequency", "end_frequency") if k not in s]
        if missing:
            raise InputError(
                f"a harmonic step needs {' and '.join(missing)} (Hz), or a frequencies list",
                code="invalid",
            )
        lo, hi, n = float(s["start_frequency"]), float(s["end_frequency"]), int(s.get("points", 20))
        if s.get("spacing", "linear") == "log":
            if lo <= 0:
                raise InputError("log spacing needs a start frequency above zero", code="invalid")
            values = np.geomspace(lo, hi, n).tolist()
        else:
            values = np.linspace(lo, hi, n).tolist()
    if not values or min(values) <= 0:
        raise InputError("harmonic frequencies must be above zero", code="invalid")
    return sorted(values)


def harmonic_fields(name: str, ids, real, imag, components, location="node"):
    """A complex field as three stored fields (ADR 0041): `<name>` drawn at the instant
    the largest component peaks (so the deformed view shows the response, even at a
    resonance where the real part is near zero), `<name>_amplitude` (|value| per
    component) and `<name>_phase` (degrees)."""
    from puzzle.results.model import Field

    z = np.asarray(real, float) + 1j * np.asarray(imag, float)
    peak = np.unravel_index(int(np.argmax(np.abs(z))), z.shape)
    shown = np.real(z * np.exp(-1j * np.angle(z[peak]))) if z.size else np.real(z)
    return [
        Field(name, location, list(components), np.asarray(ids), shown),
        Field(f"{name}_amplitude", location, list(components), np.asarray(ids), np.abs(z)),
        Field(
            f"{name}_phase", location, list(components), np.asarray(ids), np.degrees(np.angle(z))
        ),
    ]


TIME_SCHEMES = ("backward_euler", "crank_nicolson", "bdf2", "theta")


def time_scheme(step) -> tuple[str, float | None]:
    """A transient step's time scheme and, for theta schemes, its theta.

    The default is backward Euler on every solver, so shoot-outs compare like with
    like (theta = 1; crank_nicolson is theta = 0.5; "theta" takes a `theta` setting).
    """
    name = str(step.settings.get("time_scheme", "backward_euler"))
    if name not in TIME_SCHEMES:
        raise InputError(
            f"unknown time_scheme '{name}'",
            code="invalid",
            details={"time_schemes": list(TIME_SCHEMES)},
        )
    if name == "theta":
        theta = step.settings.get("theta")
        if theta is None:
            raise InputError("time_scheme 'theta' needs a theta setting (0.5 to 1)")
        theta = float(theta)
        if not 0.5 <= theta <= 1.0:
            raise InputError("theta must be between 0.5 and 1 (unconditionally stable)")
        return name, theta
    return name, {"backward_euler": 1.0, "crank_nicolson": 0.5}.get(name)


class InputError(PuzzleError, ValueError):
    """The study can't be written for this solver; the message says why."""

    code = "invalid_input"


@dataclass
class FaceLookup:
    """Which volume element face each surface element sits on.

    A face inside the mesh (two bodies sharing nodes) has two parents. The one in the
    selection's own part is taken (ADR 0090 COMMON-3: the last element written won,
    which put a pressure, film or contact face on the other body and turned its
    outward normal round); one still in doubt is refused, never guessed.

    Faces are kept as arrays (BE-17: a frozenset per element face in a dict was 2 s and
    gigabytes at 400k tetrahedra): per corner count, each face's corners sorted, the
    rows sorted, and a face found by binary search."""

    def __init__(self, tables: dict[int, tuple]) -> None:
        # corners -> (sorted keys as one void column, element ids, face numbers,
        # entity index, insertion order), all sorted by key then insertion
        self.tables = tables
        self.entities: list[tuple[int, int]] = []

    @classmethod
    def build(cls, blocks: Iterable[CellBlock]) -> FaceLookup:
        parts: dict[int, list] = {}
        entities: list[tuple[int, int]] = []
        order = 0
        for b in blocks:
            if b.element not in FACES:
                raise InputError(f"{b.element} elements are not supported yet")
            if b.entity not in entities:
                entities.append(b.entity)
            ent = entities.index(b.entity)
            for face_no, corners in enumerate(FACES[b.element], start=1):
                keys = np.sort(np.asarray(b.connectivity)[:, corners].astype(np.int64), axis=1)
                n = len(keys)
                # a face whose corners repeat is the set of the distinct ones
                width = keys.shape[1]
                if width > 1 and n and (np.diff(keys, axis=1) == 0).any():
                    rows = [np.unique(r) for r in keys]
                    for r, eid in zip(rows, b.ids, strict=True):
                        parts.setdefault(len(r), []).append(
                            (r[None, :], np.array([eid]), np.array([face_no]),
                             np.array([ent]), np.array([order])))  # fmt: skip
                        order += 1
                    continue
                parts.setdefault(width, []).append(
                    (keys, np.asarray(b.ids, np.int64), np.full(n, face_no),
                     np.full(n, ent), order + np.arange(n)))  # fmt: skip
                order += n
        tables = {}
        for width, chunks in parts.items():
            keys = np.concatenate([c[0] for c in chunks])
            ids, faces, ents, seq = (np.concatenate([c[k] for c in chunks]) for k in (1, 2, 3, 4))
            void = _rows_as_void(keys)
            ix = np.lexsort((seq, void))
            tables[width] = (void[ix], ids[ix], faces[ix], ents[ix])
        out = cls(tables)
        out.entities = entities
        return out

    def _hits(self, row: np.ndarray) -> list[tuple[int, int, tuple[int, int]]]:
        """Every parent of the face with these corners, in the order written."""
        key = np.unique(row.astype(np.int64))
        table = self.tables.get(len(key))
        if table is None:
            return []
        void, ids, faces, ents = table
        k = _rows_as_void(key[None, :])[0]
        lo, hi = np.searchsorted(void, k, "left"), np.searchsorted(void, k, "right")
        return [(int(ids[i]), int(faces[i]), self.entities[int(ents[i])]) for i in range(lo, hi)]

    def of(
        self, surface: CellBlock, group: Group | None = None, mesh: Mesh | None = None,
        strict: bool = True,
    ) -> list[tuple[int, int]]:  # fmt: skip
        """(parent element id, face number) for each element of a surface block; where a
        face has two parents, the one in `group`'s part (its name's first segment)."""
        corners = {"tri": 3, "lin": 2}.get(surface.element[:3], 4)
        own = None
        if group is not None and mesh is not None:
            part = mesh.groups.get(group.name.split("/")[0])
            own = set(part.entities) if part is not None and part is not group else None
        rows = np.asarray(surface.connectivity)[:, :corners].astype(np.int64)
        if not len(rows):
            return []
        keys = np.sort(rows, axis=1)
        table = self.tables.get(corners)
        plain = table is not None and not (np.diff(keys, axis=1) == 0).any()
        if plain:  # the usual case, all at once: each face's first and last parent
            void, ids, faces, ents = table
            k = _rows_as_void(keys)
            lo, hi = np.searchsorted(void, k, "left"), np.searchsorted(void, k, "right")
            if (hi == lo).any():
                raise InputError("a surface element does not lie on any volume element face")
            single = hi - lo == 1
            out = list(zip(ids[hi - 1].tolist(), faces[hi - 1].tolist(), strict=True))
            for n in np.flatnonzero(~single):
                out[n] = self._choose(self._hits(rows[n]), own, group, strict)
            return out
        return [self._choose(self._hits(r), own, group, strict) for r in rows]

    @staticmethod
    def _choose(hits, own, group, strict) -> tuple[int, int]:
        if not hits:
            raise InputError("a surface element does not lie on any volume element face")
        if len(hits) > 1 and own is not None:
            hits = [h for h in hits if h[2] in own] or hits
        if len(hits) > 1 and strict and len({h[2] for h in hits}) > 1:
            where = f"'{group.name}'" if group is not None else "a selection"
            raise InputError(
                f"{where} has a face inside the model, between two bodies of one part "
                "sharing nodes: which side it loads is not known. Select the face on "
                "one body (or switch off Share faces), or use a contact there",
                code="ambiguous",
            )
        return hits[-1][:2]


def _rows_as_void(keys: np.ndarray) -> np.ndarray:
    """Each row of an integer array as one opaque value, to sort and search rows."""
    keys = np.ascontiguousarray(keys, np.int64)
    return keys.view(np.dtype((np.void, keys.dtype.itemsize * keys.shape[1]))).ravel()


SELECTION_KINDS = ("body", "boundary", "edge", "point")
# What a catalog entity is, as a selection kind (ADR 0090 FENICS-1).
_ENTITY_KINDS = {"body": "body", "face": "boundary", "edge": "edge", "vertex": "point"}


def selection_kind(group: Group, mesh: Mesh) -> str:
    """A selection's kind against the model: its bodies (regions in 2D), their boundary
    (faces; edges in 2D), or below it (edges, points). Kinds follow the dimension of the
    model, so a 2D model's edge selection is a boundary, as a 3D one's face is."""
    model = 2 if mesh.planar else 3
    # a sheet's edge is its boundary, as a solid's face is (a load spread along it)
    if (group.dim == 1 and not mesh.planar and mesh.shell_blocks()
            and set(group.node_ids.tolist()) <= mesh.shell_nodes()):  # fmt: skip
        return "boundary"
    return {model: "body", model - 1: "boundary"}.get(
        group.dim, "point" if group.dim == 0 else "edge"
    )


def _kind_words(kind: str, mesh: Mesh) -> str:
    if kind == "boundary":
        return "an edge" if mesh.planar else "a face"
    return {"body": "a region" if mesh.planar else "a body", "edge": "an edge",
            "point": "a point"}[kind]  # fmt: skip


def check_selection_kinds(
    features: Iterable, mesh: Mesh, solver: str, accepts: dict[str, Iterable[str]]
) -> None:
    """Refuse a feature on a kind of selection this solver doesn't write (ADR 0090
    pattern 2, "written or refused"): a face condition looked up among the facets holds
    nothing on an edge or a point, without a word. `accepts` names, per feature type, the
    kinds the adapter applies; the rest take their catalog entity's kind only. Loads on
    bodies are left to the adapters: a line or sheet part's body is an edge or a face."""
    from puzzle.model.catalog import CATALOG

    entity = {s.type: s.entity for specs in CATALOG.values() for s in specs}
    label = {s.type: s.label for specs in CATALOG.values() for s in specs}
    for f in features:
        group = mesh.groups.get(f.selection) if f.selection else None
        if group is None:
            continue
        if f.type not in entity or entity[f.type] == "body":
            continue
        allowed = {_ENTITY_KINDS[entity[f.type]], *accepts.get(f.type, ())}
        kind = selection_kind(group, mesh)
        if kind not in allowed:
            wanted = " or ".join(_kind_words(k, mesh) for k in SELECTION_KINDS if k in allowed)
            raise InputError(
                f"{solver} doesn't apply {label.get(f.type, f.type)} to {_kind_words(kind, mesh)}"
                f" selection ('{f.selection}'): use {wanted} selection",
                code="unsupported",
                details={"feature": f.type, "selection": f.selection, "kind": kind},
            )


def check_thermal_helpers(comp, solver: str) -> None:
    """Refuse a temperature load on joints that don't expand yet (ADR 0090 CCX-2,
    ASTER-1): a threaded contact's flank springs, a beam bolt's tapped thread end (its
    core and flank springs) and a line weld's couplings take no thermal strain, so the
    joint's forces would be wrong. Bolts (beam, solid or modelled) and pretension
    sections are built under temperature (ADR 0090 package 6, `bolt_end_temperatures`,
    `bolt_growth`); these are on ADR 0091's list."""
    what = []
    threads = [c.name for c in comp.contacts if c.thread is not None]
    if threads:
        what.append(f"the threaded contact '{threads[0]}'")
    tapped = [f.name for f in comp.connectors if f.thread is not None
              and any(s and s.endswith(" (thread)") for s in (f.source, f.target))]  # fmt: skip
    if tapped:
        what.append(f"the tapped thread end of bolt '{tapped[0]}'")
    welds = [w.name for w in getattr(comp, "welds", []) if w.formulation == "line"]
    if welds:
        what.append(f"the weld '{welds[0]}'")
    if what:
        raise InputError(
            f"{solver} doesn't expand {' or '.join(what)} under a temperature load yet (its "
            "springs take no thermal strain), so the joint's forces would be wrong: solve "
            "the thermal load without it, use a smooth (untapped) bolt end, or model the "
            "thread or weld as solids", code="unsupported", details={"joints": what})  # fmt: skip
    # Rigid spiders don't grow with the faces they hold: a heated sleeve's end faces held
    # rigid gained 13.6 % of the preload in a joint of one material, where none is due; a
    # solid fastener's rigid end faces lost 7.4 % (measured, CalculiX). Refused.
    stiff = [(f.name, "rigid ends") for f in comp.connectors if f.ends == "rigid"]
    stiff += [(f.name, "the solid formulation (rigid end faces)") for f in comp.connectors
              if f.formulation == "solid"]  # fmt: skip
    if stiff:
        name, why = stiff[0]
        raise InputError(
            f"{solver} doesn't take a temperature load on bolt '{name}' with {why}: rigid "
            "spiders don't expand with the faces they hold, so the bolt force would be wrong "
            "(13.6 % of the preload in a joint of one material). Use distributing ends and "
            "the beam formulation, or a modelled bolt", code="unsupported",
            details={"joints": [name]})  # fmt: skip


def bolt_end_temperatures(field, a, b, reference: float) -> tuple[float, float]:
    """A fastener's temperature at its two ends (K): each end face's area-weighted mean
    of the field's nodal values (a node the field doesn't reach at `reference`). A bolt
    to ground has one face: its temperature is the whole bolt's. The bolt between is
    taken linear in its length, its ends' temperatures those of the faces it bears on,
    since a beam bolt has no nodes of its own for a field to reach."""

    def mean(end) -> float:
        if field is None or not len(end.nodes):
            return reference
        known = {int(i): float(v) for i, v in zip(field.ids, field.values[:, 0], strict=True)}
        values = np.array([known.get(int(n), reference) for n in end.nodes])
        return float((end.weights * values).sum() / end.weights.sum())

    ta = mean(a)
    tb = mean(b) if len(b.nodes) else ta
    return ta, tb


def bolt_growth(material, length: float, ta: float, tb: float, reference: float,
                tables: bool = False) -> float:  # fmt: skip
    """A fastener's free thermal growth (m): its strain from `reference` averaged along
    it, with T linear from `ta` to `tb`, times L: alpha L ((ta + tb) / 2 - T_ref) for a
    single (mean) coefficient; with `tables` (the structural physics'
    temperature-dependent expansion, ADR 0117) the secant form both adapters write for
    its solids, averaged exactly (`materials.expansion.mean_strain`)."""
    from puzzle.materials import expansion

    form = expansion.secant(material) if tables else None
    if form is None and "thermal_expansion" not in material.properties:
        raise InputError(f"a temperature load needs thermal_expansion on the bolt's material "
                         f"'{material.name}'")  # fmt: skip
    return length * expansion.mean_strain(material, ta, tb, reference, tables=tables)


def refuse_expansion_tables(material, component, solver: str) -> None:
    """ADR 0117: an expansion table (integrated strain or mean coefficients) with the
    structural physics' temperature-dependent expansion on is written by CalculiX and
    Code_Aster; an adapter that writes a single coefficient refuses it, never drops it."""
    from puzzle.materials import expansion

    if expansion.used(material, component) is not None:
        raise InputError(
            f"{solver} writes a single expansion coefficient, and material "
            f"'{material.name}' gives an expansion table with temperature-dependent "
            "expansion on: run it on CalculiX or Code_Aster, or turn the setting off to use "
            "its single value", code="unsupported",
            details={"material": material.name})  # fmt: skip


def check_expansion_scope(material, component, solver: str) -> None:
    """ADR 0117 step 1 benchmarked expansion tables on elastic solids and beam bolts
    only: a table in use beside plasticity or on shells is refused until measured."""
    from puzzle.materials import expansion

    if expansion.used(material, component) is None:
        return
    models = getattr(material, "models", None)
    beside = []
    if models is not None and models.plasticity is not None:
        beside.append("plasticity")
    if component.shell_sections:
        beside.append("shells")
    if beside:
        raise InputError(
            f"{solver}: material '{material.name}' gives an expansion table, which is "
            f"benchmarked on elastic solids and beam bolts only, not with "
            f"{' or '.join(beside)}: turn temperature-dependent expansion off to use its "
            "single value", code="unsupported",
            details={"material": material.name, "with": beside})  # fmt: skip


def check_labels(labels: dict[str, str], solver: str) -> None:
    """A CFD solver's boundary names (patches, zones) made from selections must stay
    distinct: `A/B C` and `A_B_C` both became `A_B_C`, one condition silently taking the
    other's faces (ADR 0090, the CFD review's "to check")."""
    seen: dict[str, str] = {}
    for selection, label in labels.items():
        if label in seen and seen[label] != selection:
            raise InputError(
                f"{solver} names boundaries by selection, and '{seen[label]}' and "
                f"'{selection}' both become '{label}': rename one",
                code="invalid",
                details={"selections": [seen[label], selection], "label": label},
            )
        seen[label] = selection


def check_inlet_temperatures(flow_features, thermal_features, solver: str) -> None:
    """Heat in a flow needs the temperature it comes in at (ADR 0090 OF-3): OpenFOAM
    took 293.15 K without a word and Code_Saturne failed inside the solver, so both
    refuse a velocity inlet with no temperature on its face."""
    given = {f.selection for f in thermal_features if f.type == "temperature"}
    bare = [f.selection for f in flow_features
            if f.type == "velocity_inlet" and f.selection not in given]  # fmt: skip
    if bare:
        raise InputError(
            f"{solver} solves heat transfer in the flow from the inlet's temperature, and "
            f"the velocity inlet '{bare[0]}' has none: add a temperature on it in "
            "heat_transfer", code="invalid_input",
            details={"selection": bare[0]})  # fmt: skip


def surface_blocks(group: Group, mesh: Mesh) -> list[CellBlock]:
    """A face selection's surface elements; a 2D model's edge selection's line elements."""
    dim = 1 if mesh.planar else 2
    blocks = [b for b in group.blocks(mesh) if b.dim == dim]
    if not blocks:
        kind = "an edge" if mesh.planar else "a face"
        raise InputError(f"'{group.name}' must be {kind} selection for surface loads")
    return blocks


def surface_area(group: Group, mesh: Mesh) -> float:
    """Total area of a face selection, on the faces' own geometry: curved second-order
    triangles as the solver integrates them (a force spread as F / A then sums to F;
    flat triangles' area is a little high around a hole, 0.2 % on an M8 clearance hole),
    flat ones (and quads) from their corners."""
    blocks = surface_blocks(group, mesh)
    if blocks and all(b.element in FACE_ELEMENTS for b in blocks):
        # curved 8- and 9-node quadrilaterals too: their corners alone left a hexahedral
        # cylinder's end 0.84 % short, and Code_Aster's force F / A that much over F
        return sum(float(da.sum()) for *_, da in _quadrature(group, mesh))
    area = 0.0
    for b in blocks:
        if b.element.startswith("quad"):
            # Two triangles per (planar) quad: corners 0-1-2 and 0-2-3.
            q = mesh.node_coords(b.connectivity[:, :4].ravel()).reshape(-1, 4, 3)
            for tri in (q[:, [0, 1, 2]], q[:, [0, 2, 3]]):
                area += float(
                    0.5
                    * np.linalg.norm(
                        np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0]), axis=1
                    ).sum()
                )
            continue
        if not b.element.startswith("tri"):
            raise InputError(f"area of {b.element} faces is not supported yet")
        xyz = mesh.node_coords(b.connectivity[:, :3].ravel()).reshape(-1, 3, 3)
        area += float(
            0.5
            * np.linalg.norm(np.cross(xyz[:, 1] - xyz[:, 0], xyz[:, 2] - xyz[:, 0]), axis=1).sum()
        )
    return area


# --- 2D models (ADR 0048) ----------------------------------------------------------------

AXISYMMETRIC = "2d_axisymmetric"


def as_planar(mesh: Mesh, component) -> Mesh:
    """Mark a mesh as the component's 2D model (or not), whatever loaded it: a mesh
    read back from the results store carries no flags."""
    mesh.planar = component.dimension != "3d"
    mesh.axisymmetric = component.dimension == AXISYMMETRIC
    return mesh


def nodal_edge_forces(group: Group, mesh: Mesh, total) -> dict[int, np.ndarray]:
    """A total force on a 2D edge selection as nodal forces, consistently: each node's
    share of the traction's integral, weighted by 2 pi r on an axisymmetric model (a
    part's thickness is the same along its edges, so it cancels)."""
    gauss = np.array([-np.sqrt(3 / 5), 0.0, np.sqrt(3 / 5)])
    gw = np.array([5 / 9, 8 / 9, 5 / 9])
    shares: dict[int, float] = {}
    for b in group.blocks(mesh):
        if b.dim != 1:
            continue
        xyz = mesh.node_coords(b.connectivity.ravel()).reshape(len(b.ids), -1, 3)
        if b.element == "line3":
            shape = np.stack([gauss * (gauss - 1) / 2, gauss * (gauss + 1) / 2, 1 - gauss**2])
            slope = np.stack([gauss - 0.5, gauss + 0.5, -2 * gauss])
        else:
            shape = np.stack([(1 - gauss) / 2, (1 + gauss) / 2])
            slope = np.stack([-0.5 * np.ones(3), 0.5 * np.ones(3)])
        points = np.einsum("kg,ekc->egc", shape, xyz)
        w = np.linalg.norm(np.einsum("kg,ekc->egc", slope, xyz), axis=2) * gw
        if mesh.axisymmetric:
            w = w * 2 * np.pi * np.abs(points[..., 0])
        per_node = np.einsum("kg,eg->ek", shape, w)
        for nodes, row in zip(b.connectivity, per_node, strict=True):
            for n, share in zip(nodes, row, strict=True):
                shares[int(n)] = shares.get(int(n), 0.0) + float(share)
    if not shares:
        raise InputError(f"'{group.name}' must be an edge selection for a force in 2D")
    whole = sum(shares.values())
    total = np.asarray(total, dtype=float)
    return {n: total * s / whole for n, s in sorted(shares.items())}


def plane_thickness(component, part: str) -> float:
    """A planar part's thickness in m: its thickness section in plane stress (required),
    1 m of depth in plane strain."""
    if component.planar_model == "plane_strain":
        return 1.0
    for s in component.shell_sections:
        if s.selection == part or s.selection.split("/", 1)[0] == part:
            return s.thickness.to_si()
    raise InputError(
        f"a plane-stress part needs its thickness: part '{part}' has none (Add thickness…)",
        code="invalid_input",
        path=part,
    )


def check_planar_heat_thickness(component, solver: str) -> None:
    """Refuse plane-stress heat across parts of different thickness where the solver's
    heat equation has no thickness: the flux through a joint is k t dT/dx, so with
    thicknesses 1 and 2 mm the joint of a strip held at 100 and 0 °C is at 33.3 °C, and
    those solvers gave 50 °C (ADR 0090 package 7, to-check 4). One thickness cancels."""
    if component.dimension != "2d_planar" or component.planar_model == "plane_strain":
        return
    parts = {p.name for p in component.parts}
    found = {
        s.selection.split("/", 1)[0]: s.thickness.to_si()
        for s in component.shell_sections
        if s.selection.split("/", 1)[0] in parts
    }
    if len(set(found.values())) > 1:
        raise InputError(
            f"{solver}'s planar heat equation takes no thickness, so parts of different "
            f"thickness ({', '.join(sorted(found))}) are refused: the heat through a joint "
            "depends on it. Give them one thickness, or solve on CalculiX or FEniCSx",
            code="unsupported",
        )


def edge_weights(group: Group, mesh: Mesh, component) -> list[tuple[np.ndarray, np.ndarray]]:
    """A 2D edge selection's Gauss points: (points (n, 3), weights (n,)) per line block,
    the weight being what a traction there acts on: dl x thickness (plane stress), dl
    per metre (plane strain), 2 pi r dl (axisymmetric, the whole revolution)."""
    gauss = np.array([-np.sqrt(3 / 5), 0.0, np.sqrt(3 / 5)])
    gw = np.array([5 / 9, 8 / 9, 5 / 9])
    part = group.name.split("/", 1)[0]
    axi = component.dimension == AXISYMMETRIC
    out = []
    for b in group.blocks(mesh):
        if b.dim != 1:
            continue
        xyz = mesh.node_coords(b.connectivity.ravel()).reshape(len(b.ids), -1, 3)
        if b.element == "line3":  # Gmsh: ends 0, 1, then the middle 2
            shape = np.stack([gauss * (gauss - 1) / 2, gauss * (gauss + 1) / 2, 1 - gauss**2])
            slope = np.stack([gauss - 0.5, gauss + 0.5, -2 * gauss])
        else:
            shape = np.stack([(1 - gauss) / 2, (1 + gauss) / 2])
            slope = np.stack([-0.5 * np.ones(3), 0.5 * np.ones(3)])
        points = np.einsum("kg,ekc->egc", shape, xyz)
        dl = np.linalg.norm(np.einsum("kg,ekc->egc", slope, xyz), axis=2) * gw
        if axi:
            w = 2 * np.pi * np.abs(points[..., 0]) * dl
        else:
            w = dl * (plane_thickness(component, part) if part in _parts(component) else 1.0)
        out.append((points.reshape(-1, 3), w.ravel()))
    return out


def _parts(component) -> set[str]:
    return {p.name for p in component.parts}


def load_area(group: Group, mesh: Mesh, component) -> float:
    """What a force on a selection spreads over: a face's area in 3D, a 2D edge's
    length times its thickness (or 2 pi r dl, axisymmetric)."""
    if component.dimension == "3d" or group.dim != 1:
        return surface_area(group, mesh)
    return float(sum(w.sum() for _, w in edge_weights(group, mesh, component)))


def match_points(
    points: np.ndarray,
    reference: np.ndarray,
    ids: np.ndarray,
    rel_tol: float = 1e-5,
    labels: tuple[np.ndarray, np.ndarray] | None = None,
) -> np.ndarray:
    """For each point, the id of the reference point at the same place.

    Solvers write coordinates with less precision than Puzzle keeps (EnSight uses
    float32), so points match within `rel_tol` of the model size. A grid hash checks
    the neighbouring cells too, so values near a cell edge still match.

    A point at two reference points' one place (parts touching with no contact keep
    their own nodes) is refused: position can't tell which is which, and giving both
    the last one's id had left one node without a value (ADR 0090 COMMON-1). Map those
    by id instead, or give `labels` (each point's and each reference point's body, as
    integers): twins in different bodies are then told apart by their body (MOOSE's
    Exodus numbers nodes its own way, and contacts touch along lines).
    """
    size = float(np.linalg.norm(reference.max(axis=0) - reference.min(axis=0))) or 1.0
    tol = rel_tol * size
    twin = 1e-9 * size  # coincident to round-off, far below any element's size
    grid: dict[tuple[int, int, int], list[int]] = {}
    keys = np.floor(reference / tol).astype(np.int64)
    for i, k in enumerate(map(tuple, keys)):
        grid.setdefault(k, []).append(i)
    out = np.empty(len(points), dtype=np.int64)
    offsets = [(a, b, c) for a in (-1, 0, 1) for b in (-1, 0, 1) for c in (-1, 0, 1)]
    for j, p in enumerate(points):
        k = np.floor(p / tol).astype(np.int64)
        best, best_d, near = -1, tol, []
        for o in offsets:
            for i in grid.get((k[0] + o[0], k[1] + o[1], k[2] + o[2]), ()):
                d = float(np.linalg.norm(reference[i] - p))
                if d <= tol:
                    near.append(i)
                if d <= best_d:
                    best, best_d = i, d
        if best < 0:
            raise InputError(f"result point {p} matches no mesh entity")
        twins = [i for i in near if np.linalg.norm(reference[i] - reference[best]) <= twin]
        if len(twins) > 1 and labels is not None:
            own = [i for i in twins if labels[1][i] == labels[0][j]]
            if len(own) == 1:
                twins, best = own, own[0]
        if len(twins) > 1:
            raise InputError(
                f"result point {p} lies on {len(twins)} mesh entities at one place (parts "
                "touching with no contact between them?); its value can't be given to one "
                "of them by position",
                code="unsupported",
                details={"point": [float(c) for c in p]},
            )
        out[j] = ids[best]
    return out


def hydraulic_diameter(group, mesh: Mesh) -> float:
    """4 A / P of a face selection: its area over its outline (edges used once)."""
    from collections import Counter

    edges: Counter = Counter()
    for b in surface_blocks(group, mesh):
        corners = b.connectivity[:, : (3 if b.element.startswith("tri") else 4)]
        for row in corners:
            for a, c in zip(row, np.roll(row, -1), strict=True):
                edges[(min(a, c), max(a, c))] += 1
    outline = [e for e, n in edges.items() if n == 1]
    ends = mesh.node_coords(np.array(outline).ravel()).reshape(-1, 2, 3)
    perimeter = float(np.linalg.norm(ends[:, 1] - ends[:, 0], axis=1).sum())
    return 4 * surface_area(group, mesh) / perimeter


def plastic_strain_tensor(strain, stress, elastic: list[tuple[float, float, list[int]]]):
    """The plastic strain tensor from the mechanical strain (total less thermal) and the
    stress, for solvers that write only the equivalent plastic strain (CalculiX):
    ep = e - [(1 + nu) s - nu tr(s) I]/E, exact for small strains. `elastic`: (E, nu,
    node ids) per plastic material; a node shared by two materials takes the last, and
    a node of none (an elastic body) has none: zero, as Code_Aster's EPSP (ADR 0090
    COMMON-2: NaN there before). Components xx, yy, zz, xy, yz, zx (tensor shear)."""
    import numpy as np

    from puzzle.results.model import Field

    ids = strain.ids
    s = stress.at(ids)
    e = strain.values
    young = np.full(len(ids), np.nan)
    poisson = np.full(len(ids), np.nan)
    where = {int(n): i for i, n in enumerate(ids)}
    for E, nu, nodes in elastic:
        index = [where[n] for n in nodes if n in where]
        young[index], poisson[index] = E, nu
    trace = s[:, 0] + s[:, 1] + s[:, 2]
    elastic_strain = (1 + poisson)[:, None] * s / young[:, None]
    elastic_strain[:, :3] -= (poisson * trace / young)[:, None]
    values = e - elastic_strain
    values[np.isnan(young)] = 0.0  # no plastic material there
    return Field(
        name="plastic_strain",
        location=strain.location,
        components=list(strain.components),
        ids=ids,
        values=values,
    )


@dataclass(frozen=True)
class BodyLoad:
    """A body load (ADR 0037) as a force per volume rho * b: uniform (gravity, or the
    inertia −a of a linear acceleration) or centrifugal about an axis."""

    uniform: tuple[float, float, float] | None  # b, m/s^2 (force density = rho * b)
    omega: float = 0.0  # rad/s
    centre: tuple[float, float, float] = (0.0, 0.0, 0.0)  # a point on the axis, m
    axis: tuple[float, float, float] = (0.0, 0.0, 1.0)  # unit vector

    def at(self, xyz: np.ndarray) -> np.ndarray:
        """b at points (n, 3): the uniform field, or omega^2 times the distance from the
        axis, outward."""
        if self.uniform is not None:
            return np.tile(np.asarray(self.uniform), (len(xyz), 1))
        d = np.asarray(xyz) - np.asarray(self.centre)
        n = np.asarray(self.axis)
        return self.omega**2 * (d - np.outer(d @ n, n))


def body_load(f) -> BodyLoad:
    """The feature's body load, in SI."""
    v = {k: q.to_si() for k, q in f.values.items()}
    if f.type == "gravity":
        return BodyLoad(tuple(v.get(f"g{a}", 0.0) for a in "xyz"))
    if f.type == "acceleration":  # the body's inertia resists it: b = −a
        return BodyLoad(tuple(0.0 - v.get(f"a{a}", 0.0) for a in "xyz"))  # no −0
    if f.type == "rotation":
        given = any(f"n{a}" in v for a in "xyz")  # no axis given: about z, as the catalog
        axis = np.array([v.get(f"n{a}", 0.0) for a in "xyz"]) if given else np.array([0, 0, 1.0])
        if not np.linalg.norm(axis):
            raise InputError(f"rotation on '{f.selection}': its axis has no direction")
        return BodyLoad(
            None,
            v.get("omega", 0.0),
            tuple(v.get(f"{a}0", 0.0) for a in "xyz"),
            tuple(axis / np.linalg.norm(axis)),
        )
    raise InputError(f"'{f.type}' is not a body load")


def body_load_on_material(comp, f, solver: str) -> None:
    """Solvers that assign loads per material body (Elmer, FEniCSx) need a body load on
    a selection a material is assigned to."""
    if f.selection not in {a.selection for a in comp.materials}:
        raise InputError(
            f"{solver} applies a {f.type} load to a body with a material: '{f.selection}' "
            "has none (use the material's body selection)",
            code="unsupported",
        )


# --- remote loads (ADR 0037) -------------------------------------------------------------

# A 6-point rule on the reference triangle, exact to degree 4: (xi, eta, weight).
_TRI_RULE = [
    (0.445948490915965, 0.445948490915965, 0.223381589678011),
    (0.108103018168070, 0.445948490915965, 0.223381589678011),
    (0.445948490915965, 0.108103018168070, 0.223381589678011),
    (0.091576213509771, 0.091576213509771, 0.109951743655322),
    (0.816847572980459, 0.091576213509771, 0.109951743655322),
    (0.091576213509771, 0.816847572980459, 0.109951743655322),
]


# 3 x 3 Gauss points on the reference square [-1, 1]², exact to degree 5.
_G = (-0.774596669241483, 0.0, 0.774596669241483)
_GW = (5 / 9, 8 / 9, 5 / 9)
_QUAD_RULE = [(a, b, wa * wb) for a, wa in zip(_G, _GW, strict=True)
              for b, wb in zip(_G, _GW, strict=True)]  # fmt: skip
FACE_ELEMENTS = ("tri3", "tri6", "quad4", "quad8", "quad9")


def _face_rule(element: str):
    """(xi, eta, weight) with the reference area folded into the weight: triangles'
    half, the square's whole."""
    if element.startswith("quad"):
        return _QUAD_RULE
    return [(x, e, 0.5 * w) for x, e, w in _TRI_RULE]


def _quad_shape(element: str, xi: float, eta: float):
    """Gmsh-ordered quadrilateral shape functions on [-1, 1]²: quad4 (corners), quad8
    (serendipity: corners, then mid-edges 0-1, 1-2, 2-3, 3-0) or quad9 (and the
    centre), with their derivatives in xi and eta."""
    cx = np.array([-1.0, 1.0, 1.0, -1.0])
    cy = np.array([-1.0, -1.0, 1.0, 1.0])
    if element == "quad4":
        n = 0.25 * (1 + cx * xi) * (1 + cy * eta)
        return n, 0.25 * cx * (1 + cy * eta), 0.25 * cy * (1 + cx * xi)
    if element == "quad8":
        n_c = 0.25 * (1 + cx * xi) * (1 + cy * eta) * (cx * xi + cy * eta - 1)
        dx_c = 0.25 * cx * (1 + cy * eta) * (2 * cx * xi + cy * eta)
        dy_c = 0.25 * cy * (1 + cx * xi) * (cx * xi + 2 * cy * eta)
        # Mid-edges: (0, -1), (1, 0), (0, 1), (-1, 0).
        n_m = np.array(
            [
                0.5 * (1 - xi**2) * (1 - eta),
                0.5 * (1 + xi) * (1 - eta**2),
                0.5 * (1 - xi**2) * (1 + eta),
                0.5 * (1 - xi) * (1 - eta**2),
            ]
        )
        dx_m = np.array([-xi * (1 - eta), 0.5 * (1 - eta**2), -xi * (1 + eta), -0.5 * (1 - eta**2)])
        dy_m = np.array([-0.5 * (1 - xi**2), -eta * (1 + xi), 0.5 * (1 - xi**2),
                         -eta * (1 - xi)])  # fmt: skip
        return (np.concatenate([n_c, n_m]), np.concatenate([dx_c, dx_m]),
                np.concatenate([dy_c, dy_m]))  # fmt: skip

    def lagrange(t):  # 1D quadratic at -1, 1, 0 and their derivatives
        return (np.array([0.5 * t * (t - 1), 0.5 * t * (t + 1), 1 - t * t]),
                np.array([t - 0.5, t + 0.5, -2 * t]))  # fmt: skip

    (lx, dlx), (ly, dly) = lagrange(xi), lagrange(eta)
    # Gmsh's quad9: corners, mid-edges as quad8's, then the centre, as (i, j) in 1D index.
    ij = [(0, 0), (1, 0), (1, 1), (0, 1), (2, 0), (1, 2), (2, 1), (0, 2), (2, 2)]
    return (np.array([lx[i] * ly[j] for i, j in ij]), np.array([dlx[i] * ly[j] for i, j in ij]),
            np.array([lx[i] * dly[j] for i, j in ij]))  # fmt: skip


def _shape(element: str, xi: float, eta: float):
    """Gmsh-ordered shape functions of a face and their derivatives in xi and eta:
    (N, dN/dxi, dN/deta); tri3 or tri6 (corners, then mid-edges), or a quadrilateral
    (`_quad_shape`)."""
    if element.startswith("quad"):
        return _quad_shape(element, xi, eta)
    z = 1.0 - xi - eta
    if element == "tri3":
        return np.array([z, xi, eta]), np.array([-1.0, 1, 0]), np.array([-1.0, 0, 1])
    n = np.array(
        [z * (2 * z - 1), xi * (2 * xi - 1), eta * (2 * eta - 1), 4 * z * xi, 4 * xi * eta,
         4 * eta * z]
    )  # fmt: skip
    dxi = np.array([1 - 4 * z, 4 * xi - 1, 0.0, 4 * (z - xi), 4 * eta, -4 * eta])
    deta = np.array([1 - 4 * z, 0.0, 4 * eta - 1, -4 * xi, 4 * xi, 4 * (z - eta)])
    return n, dxi, deta


def _quadrature(group, mesh: Mesh):
    """Quadrature over the selection's faces on their own (curved) geometry: for each
    block and point, (connectivity, N, positions (ne, 3), areas dA (ne,))."""
    blocks = surface_blocks(group, mesh)
    if not blocks:
        raise InputError("a remote load needs a face selection")
    for b in blocks:
        if b.element not in FACE_ELEMENTS:
            raise InputError(f"a remote load on {b.element} faces is not supported yet")
        nodes = mesh.node_coords(b.connectivity.ravel()).reshape(len(b.connectivity), -1, 3)
        for xi, eta, w in _face_rule(b.element):
            n, dxi, deta = _shape(b.element, xi, eta)
            x = np.einsum("k,eki->ei", n, nodes)
            jac = np.cross(np.einsum("k,eki->ei", dxi, nodes), np.einsum("k,eki->ei", deta, nodes))
            yield b.connectivity, n, x, w * np.linalg.norm(jac, axis=1)


def _face_properties(group, mesh: Mesh):
    """Area, centroid and the second-moment tensor ∫ r rᵀ dA about the centroid."""
    pts = list(_quadrature(group, mesh))
    area = sum(float(da.sum()) for *_, da in pts)
    centroid = sum((x * da[:, None]).sum(axis=0) for _, _, x, da in pts) / area
    rr = sum(np.einsum("ei,ej,e->ij", x - centroid, x - centroid, da) for _, _, x, da in pts)
    return area, centroid, rr


@dataclass(frozen=True)
class RemoteLoad:
    """A force and moment at a point, spread over a face as a distributing coupling
    (RBE3, area-weighted) spreads them: the linear traction
        t(x) = F/A + (K M_c) x (x - c),
    with c the face's centroid, A its area, M_c the moment about c (M + (p - c) x F) and
    K the inverse of the face's polar second-moment tensor  ∫ (|r|² I - r rᵀ) dA, all
    on the faces' own curved geometry. Its resultant is F and its moment about c is M_c,
    exactly."""

    centroid: np.ndarray
    area: float
    uniform: np.ndarray  # F / A
    twist: np.ndarray  # K M_c

    def at(self, xyz) -> np.ndarray:
        r = np.asarray(xyz, float) - self.centroid
        return self.uniform + np.cross(self.twist, r)


def remote_load(group, mesh: Mesh, force, moment, point=None) -> RemoteLoad:
    """The traction that carries `force` and `moment` (at `point`; None: the centroid)."""
    area, centroid, rr = _face_properties(group, mesh)
    polar = np.trace(rr) * np.eye(3) - rr
    force = np.asarray(force, float)
    m_c = np.asarray(moment, float)
    if point is not None:
        m_c = m_c + np.cross(np.asarray(point, float) - centroid, force)
    twist = np.linalg.pinv(polar) @ m_c  # pinv: a straight edge has no twist about itself
    return RemoteLoad(centroid, area, force / area, twist)


def nodal_traction(group, mesh: Mesh, traction) -> dict[int, np.ndarray]:
    """Consistent nodal forces ∫ N_k t dA of a traction field `traction(xyz) -> (n, 3)`
    over the selection's faces (tri3, tri6), node id -> force."""
    out: dict[int, np.ndarray] = {}
    for conn, n, x, da in _quadrature(group, mesh):
        t = traction(x) * da[:, None]
        for k, column in enumerate(conn.T):
            for nid, f in zip(column, n[k] * t, strict=True):
                out[int(nid)] = out.get(int(nid), 0.0) + f
    return out


def pressure_forces(group, mesh: Mesh, pressure) -> dict[int, np.ndarray]:
    """Consistent nodal forces of a pressure varying over a face selection (ADR 0044):
    ∫ N_k (-p n) dA, p interpolated from its nodal values (`pressure`, a nodal Field)
    with the faces' own shape functions, n the outward normal (away from the solid each
    face bounds). For solvers that take no per-face pressure."""
    solids = [b for b in mesh.blocks if b.dim == 3]
    faces = FaceLookup.build(solids)
    centre_of = {}
    for b in solids:
        corners = mesh.node_coords(b.connectivity[:, :4].ravel()).reshape(len(b.ids), 4, 3)
        centre_of.update(zip(b.ids.tolist(), corners.mean(axis=1), strict=True))
    out: dict[int, np.ndarray] = {}
    for b in surface_blocks(group, mesh):
        if b.element not in ("tri3", "tri6"):
            raise InputError(f"a varying pressure on {b.element} faces is not supported yet")
        parents = [centre_of[e] for e, _ in faces.of(b, group, mesh)]
        nodes = mesh.node_coords(b.connectivity.ravel()).reshape(len(b.connectivity), -1, 3)
        p_nodes = pressure.at(b.connectivity.ravel())[:, 0].reshape(b.connectivity.shape)
        middle = nodes[:, :3].mean(axis=1)
        for xi, eta, w in _TRI_RULE:
            n, dxi, deta = _shape(b.element, xi, eta)
            jac = np.cross(np.einsum("k,eki->ei", dxi, nodes), np.einsum("k,eki->ei", deta, nodes))
            # Outward: away from the parent element's centre.
            outward = np.einsum("ei,ei->e", jac, middle - np.asarray(parents)) >= 0
            jac = np.where(outward[:, None], jac, -jac)
            p = p_nodes @ n
            t = -p[:, None] * jac * (0.5 * w)  # -p n dA, |jac| dA/2 folded in
            for k, column in enumerate(b.connectivity.T):
                for nid, f in zip(column, n[k] * t, strict=True):
                    out[int(nid)] = out.get(int(nid), 0.0) + f
    return out


# --- vector loads from nodal values (ADR 0044 stage 2) -----------------------------------


def _tet_rule(n: int = 4):
    """A collapsed Gauss rule on the reference tetrahedron (xi, eta, zeta, weight): n
    points a direction, exact to degree 2n - 1 (quadratic shape functions times a
    quadratic field and a curved element's Jacobian, with n = 4)."""
    g, w = np.polynomial.legendre.leggauss(n)
    g, w = (g + 1) / 2, w / 2
    out = []
    for a, wa in zip(g, w, strict=True):
        for b, wb in zip(g, w, strict=True):
            for c, wc in zip(g, w, strict=True):
                xi, eta, zeta = a, b * (1 - a), c * (1 - a) * (1 - b)
                out.append((xi, eta, zeta, wa * wb * wc * (1 - a) ** 2 * (1 - b)))
    return out


_TET_RULE = _tet_rule()


def _tet_shape(element: str, xi: float, eta: float, zeta: float):
    """Gmsh-ordered shape functions of a tet4 or tet10 and their derivatives (3, k) in
    xi, eta, zeta; tet10's edge nodes are (0-1, 1-2, 2-0, 0-3, 2-3, 1-3)."""
    lam = np.array([1.0 - xi - eta - zeta, xi, eta, zeta])
    dlam = np.array([[-1.0, 1, 0, 0], [-1.0, 0, 1, 0], [-1.0, 0, 0, 1]])  # d lam / d(xi..)
    if element == "tet4":
        return lam, dlam
    edges = [(0, 1), (1, 2), (2, 0), (0, 3), (2, 3), (1, 3)]
    n = np.concatenate([lam * (2 * lam - 1), [4 * lam[i] * lam[j] for i, j in edges]])
    dn = np.concatenate(
        [dlam * (4 * lam - 1), np.stack([4 * (dlam[:, i] * lam[j] + lam[i] * dlam[:, j])
                                         for i, j in edges], axis=1)], axis=1,
    )  # fmt: skip
    return n, dn


def _volume_quadrature(group, mesh: Mesh):
    """Quadrature over a body selection's volume elements (tet4, tet10): for each block
    and point, (connectivity, N, volumes dV (ne,))."""
    blocks = [b for b in group.blocks(mesh) if b.dim == 3]
    if not blocks:
        raise InputError(f"'{group.name}' must be a body selection for a load per volume")
    for b in blocks:
        if b.element not in ("tet4", "tet10"):
            raise InputError(f"a load per volume on {b.element} elements is not supported yet")
        nodes = mesh.node_coords(b.connectivity.ravel()).reshape(len(b.connectivity), -1, 3)
        for xi, eta, zeta, w in _TET_RULE:
            n, dn = _tet_shape(b.element, xi, eta, zeta)
            jac = np.einsum("dk,eki->eid", dn, nodes)  # (ne, 3 xyz, 3 ref)
            yield b.connectivity, n, w * np.abs(np.linalg.det(jac))


def _consistent(points, at) -> dict[int, np.ndarray]:
    """∑ ∫ N_k v dΩ per node k, v interpolated from its nodal values `at(ids)` ((m, c))
    with the elements' own shape functions."""
    out: dict[int, np.ndarray] = {}
    for conn, n, dw in points:
        nodal = np.asarray(at(conn.ravel()), float).reshape(*conn.shape, -1)
        v = np.einsum("k,ekc->ec", n, nodal) * dw[:, None]
        for k, column in enumerate(conn.T):
            for nid, f in zip(column, n[k] * v, strict=True):
                out[int(nid)] = out.get(int(nid), 0.0) + f
    return out


def _face_points(group, mesh: Mesh):
    for conn, n, _x, da in _quadrature(group, mesh):
        yield conn, n, da


def planar_depth(component, selection: str, per_unit: bool = False):
    """What a 2D model's (ADR 0048) loads act on beside dl or dA, as a function of the
    points (n, 3): the part's thickness (plane stress), 1 m (plane strain) or 2 pi r
    (axisymmetric, the whole revolution), as CalculiX takes forces. `per_unit` gives
    Code_Aster's instead: per metre of depth (C_PLAN, D_PLAN) and per radian (AXIS)."""
    if component.dimension == AXISYMMETRIC:
        scale = 1.0 if per_unit else 2 * np.pi
        return lambda x: scale * np.abs(x[..., 0])
    part = selection.split("/", 1)[0]
    t = 1.0 if per_unit or part not in _parts(component) else plane_thickness(component, part)
    return lambda x: np.full(x.shape[:-1], t)


_GAUSS3 = ((-np.sqrt(3 / 5), 5 / 9), (0.0, 8 / 9), (np.sqrt(3 / 5), 5 / 9))


def _line_shape(element: str, s: float):
    """Gmsh-ordered shape functions of a line2 or line3 (ends 0, 1, then the middle 2)
    and their derivatives in s (-1..1)."""
    if element == "line3":
        return (np.array([s * (s - 1) / 2, s * (s + 1) / 2, 1 - s * s]),
                np.array([s - 0.5, s + 0.5, -2 * s]))  # fmt: skip
    return np.array([(1 - s) / 2, (1 + s) / 2]), np.array([-0.5, 0.5])


def _edge_points(group, mesh: Mesh, depth):
    """Quadrature over a 2D model's edge selection (line2, line3), each point weighted
    by dl x `depth(points)`: (connectivity, N, weights (ne,)) per block and point."""
    blocks = [b for b in group.blocks(mesh) if b.dim == 1]
    if not blocks:
        raise InputError(f"'{group.name}' must be an edge selection for a load on edges")
    for b in blocks:
        if b.element not in ("line2", "line3"):
            raise InputError(f"a load on {b.element} edges is not supported", code="unsupported")
        nodes = mesh.node_coords(b.connectivity.ravel()).reshape(len(b.connectivity), -1, 3)
        for s, w in _GAUSS3:
            n, dn = _line_shape(b.element, s)
            x = np.einsum("k,eki->ei", n, nodes)
            dl = np.linalg.norm(np.einsum("k,eki->ei", dn, nodes), axis=1)
            yield b.connectivity, n, w * dl * depth(x)


def _region_points(group, mesh: Mesh, depth):
    """Quadrature over a 2D model's region selection (tri3, tri6 in the XY plane), each
    point weighted by dA x `depth(points)`: (connectivity, N, weights (ne,))."""
    blocks = [b for b in group.blocks(mesh) if b.dim == 2]
    if not blocks:
        raise InputError(f"'{group.name}' must be a face (region) selection for a load per volume")
    for b in blocks:
        if b.element not in ("tri3", "tri6"):
            raise InputError(f"a load per volume on {b.element} elements is not supported yet",
                             code="unsupported")  # fmt: skip
        nodes = mesh.node_coords(b.connectivity.ravel()).reshape(len(b.connectivity), -1, 3)
        for xi, eta, w in _TRI_RULE:
            n, dxi, deta = _shape(b.element, xi, eta)
            x = np.einsum("k,eki->ei", n, nodes)
            jac = np.cross(np.einsum("k,eki->ei", dxi, nodes), np.einsum("k,eki->ei", deta, nodes))
            yield b.connectivity, n, 0.5 * w * np.linalg.norm(jac, axis=1) * depth(x)


def _planar_depth(group, mesh: Mesh, component, per_unit: bool):
    if component is None:
        raise InputError(f"a load on '{group.name}' in a 2D model needs its component")
    return planar_depth(component, group.name, per_unit)


def traction_forces(group, mesh: Mesh, at, component=None, per_unit=False) -> dict[int, np.ndarray]:
    """Consistent nodal forces ∫ N_k t dA of a traction (force per area) given at the
    face selection's nodes (`at(ids) -> (m, 3)`), interpolated with the faces' own shape
    functions on their curved geometry (ADR 0044). On a 2D model's edges, ∫ N_k t dl
    times `planar_depth` (thickness, or 2 pi r: CalculiX's whole forces; `per_unit`:
    Code_Aster's per metre or per radian)."""
    if mesh.planar:
        depth = _planar_depth(group, mesh, component, per_unit)
        return _consistent(_edge_points(group, mesh, depth), at)
    return _consistent(_face_points(group, mesh), at)


def flux_sources(group, mesh: Mesh, at) -> dict[int, float]:
    """Consistent nodal heat flows ∫ N_k q dA (W) of a heat flux given at the face
    selection's nodes (`at(ids) -> (m, 1)`), interpolated with the faces' own shape
    functions on their curved geometry (ADR 0044): the field's own interpolant, where a
    value per face would smear it."""
    if mesh.planar:
        raise InputError("a heat flux field on a 2D model's edges is written per face",
                         code="unsupported")  # fmt: skip
    return {n: float(q[0]) for n, q in _consistent(_face_points(group, mesh), at).items()}


def consistent_faces(group, mesh: Mesh) -> bool:
    """Whether a face selection's nodal loads can be integrated (3D, triangle faces)."""
    return not mesh.planar and all(
        b.element in ("tri3", "tri6") for b in surface_blocks(group, mesh)
    )


def body_forces(group, mesh: Mesh, at, component=None, per_unit=False) -> dict[int, np.ndarray]:
    """Consistent nodal forces ∫ N_k f dV of a force per volume given at the body
    selection's nodes (`at(ids) -> (m, 3)`), interpolated with the elements' shape
    functions (ADR 0044). Unlike gravity, no density: f is the force density itself. In
    a 2D model, ∫ N_k f dA over its region times `planar_depth`, as `traction_forces`."""
    if mesh.planar:
        depth = _planar_depth(group, mesh, component, per_unit)
        return _consistent(_region_points(group, mesh, depth), at)
    return _consistent(_volume_quadrature(group, mesh), at)


def face_shares(block: CellBlock, mesh: Mesh) -> np.ndarray:
    """∫ N_k dA per face and node (ne, k) of a tri3/tri6 surface block, on the faces'
    curved geometry: ∑_k share p_k is the face's exact ∫ p dA of the interpolated p."""
    if block.element not in ("tri3", "tri6"):
        raise InputError(f"a conservative value on {block.element} faces is not supported yet")
    nodes = mesh.node_coords(block.connectivity.ravel()).reshape(len(block.connectivity), -1, 3)
    out = np.zeros(block.connectivity.shape)
    for xi, eta, w in _TRI_RULE:
        n, dxi, deta = _shape(block.element, xi, eta)
        jac = np.cross(np.einsum("k,eki->ei", dxi, nodes), np.einsum("k,eki->ei", deta, nodes))
        out += np.outer(0.5 * w * np.linalg.norm(jac, axis=1), n)
    return out


def node_weights(group, mesh: Mesh, entity: str) -> dict[int, float]:
    """Each node's share ∫ N_k dA (entity "face") or ∫ N_k dV ("body") of the selection:
    a nodal field's integral is ∑ w_k v_k, exactly as the consistent forces sum
    (quadratic elements give corners a zero (faces) or negative (volumes) share)."""
    if mesh.planar:
        raise InputError(
            "conservative mapping in a 2D model is not written yet: map linearly",
            code="unsupported",
        )
    points = _face_points(group, mesh) if entity == "face" else _volume_quadrature(group, mesh)
    return {k: float(v[0]) for k, v in _consistent(points, lambda ids: np.ones(len(ids))).items()}


def feature_vector(f, components, given: dict, ids) -> tuple[np.ndarray, list[int]]:
    """A vector feature's values at nodes `ids` ((m, 3), SI) and which components it
    sets: each from its imported field's mapped input (ADR 0044, `given` by
    `fields.feature_key`) or its uniform value; a component it doesn't set is zero."""
    from puzzle.fields import feature_key

    ids = np.asarray(ids)
    out, present = np.zeros((len(ids), 3)), []
    for d, name in enumerate(components):
        if name in f.fields:
            field = given.get(feature_key(f, name))
            if field is None:
                raise InputError(
                    f"{f.type} on '{f.selection}': its field for {name} was not mapped"
                )
            out[:, d] = field.at(ids)[:, 0]
        elif name in f.values:
            out[:, d] = f.values[name].to_si()
        else:
            continue
        present.append(d)
    return out, present


def remote_values(f) -> tuple[np.ndarray, np.ndarray, np.ndarray | None]:
    """A remote force feature's force, moment and point (None: the face centroid)."""
    v = {k: q.to_si() for k, q in f.values.items()}
    force = np.array([v.get(f"F{a}", 0.0) for a in "xyz"])
    moment = np.array([v.get(f"M{a}", 0.0) for a in "xyz"])
    point = np.array([v[f"p{a}"] for a in "xyz"]) if all(f"p{a}" in v for a in "xyz") else None
    return force, moment, point


@dataclass(frozen=True)
class RigidMotion:
    """A prescribed rigid motion of a face: u(x) = u0 + theta x (x - p), small rotations."""

    u0: np.ndarray
    theta: np.ndarray
    point: np.ndarray

    def at(self, xyz) -> np.ndarray:
        return self.u0 + np.cross(self.theta, np.asarray(xyz, float) - self.point)


def rigid_motion(f, group, mesh: Mesh) -> RigidMotion:
    """A remote displacement: every component prescribed (missing ones are zero), about
    its point (default: the face's centroid)."""
    v = {k: q.to_si() for k, q in f.values.items()}
    if all(f"p{a}" in v for a in "xyz"):
        point = np.array([v[f"p{a}"] for a in "xyz"])
    else:
        point = _face_properties(group, mesh)[1]
    return RigidMotion(
        np.array([v.get(f"u{a}", 0.0) for a in "xyz"]),
        np.array([v.get(f"r{a}", 0.0) for a in "xyz"]),
        point,
    )


# --- elastic supports (ADR 0037) -----------------------------------------------------------


def held_components(f, planar: bool = False) -> list[str]:
    """A prescribed displacement's components (x, y, z; x and y in a 2D model). One that
    names none holds nothing, which is refused, never written (ADR 0090 package 6:
    Code_Aster's DDL_IMPO came out `_F(GROUP_MA='G1', )`, a syntax error in the solve,
    and CalculiX and a 2D Code_Aster model wrote nothing)."""
    axes = "xy" if planar else "xyz"
    held = [a for a in axes if a in f.values]
    if not held:
        raise InputError(f"displacement on '{f.selection}' gives no component: set "
                         f"{' or '.join(axes)} (a fixed support holds them all)",
                         code="invalid")  # fmt: skip
    return held


def support_stiffness(f) -> tuple[float, float]:
    """An elastic support's normal and tangential stiffness per area (N/m³). One with
    neither is refused: it would hold nothing (CalculiX then held a node set it never
    wrote), and a value under another name is a mistake to say, not to ignore."""
    v = {k: q.to_si() for k, q in f.values.items()}
    unknown = sorted(set(v) - {"kn", "kt"})
    if unknown:
        raise InputError(f"{f.type} on '{f.selection}': its values are kn and kt (per area), "
                         f"not {', '.join(unknown)}")  # fmt: skip
    kn, kt = v.get("kn", 0.0), v.get("kt", 0.0)
    if kn <= 0 and kt <= 0:
        raise InputError(f"{f.type} on '{f.selection}' has no stiffness: give kn or kt")
    return kn, kt


def _parent_centres(group, mesh: Mesh) -> dict[tuple, np.ndarray]:
    """Each face element's connectivity row -> the centre of the solid element it bounds
    (in the selection's own part, `FaceLookup.of`); a sheet's faces have none."""
    solids = [b for b in mesh.blocks if b.dim == 3 and b.element in FACES]
    if not solids or mesh.planar:
        return {}

    def whole():  # the same for every group of this mesh: kept on it (`Mesh.kept`)
        centres = {}
        for b in solids:
            nodes = mesh.node_coords(b.connectivity.ravel()).reshape(*b.connectivity.shape, 3)
            centres.update(zip(b.ids.tolist(), nodes.mean(axis=1), strict=True))
        return FaceLookup.build(solids), centres

    over = (mesh.coords, mesh.node_ids, *(a for b in solids for a in (b.connectivity, b.ids)))
    faces, centre_of = mesh.kept("solid faces", over, whole)
    out = {}
    for b in surface_blocks(group, mesh):
        try:
            parents = faces.of(b, group, mesh)
        except InputError as exc:
            if exc.code == "ambiguous":
                raise
            continue  # a sheet's faces: no solid behind them
        for row, (eid, _) in zip(b.connectivity.tolist(), parents, strict=True):
            out[tuple(row)] = centre_of[eid]
    return out


def support_nodes(group, mesh: Mesh):
    """Each face node's share of the area and its normal, for springs to ground. Shares
    are ∫N dA, as consistent loads are, so a uniform state is exact (on tri6 faces that
    puts them on the mid-edge nodes; corners have none). Normals are area-weighted and
    point out of the solid each face bounds, away from its parent element's centre
    (ADR 0090 COMMON-1: away from the model's centre, a bore's or a channel's inner
    face got the normal into the solid, and a compression-only support held in
    tension). A sheet's faces, which bound no solid, keep the element normal turned
    away from the model's centre: the foundation is on that side.
    -> (node ids, areas, unit normals (n, 3))

    A group of points (weak springs, ADR 0080) is per node: each counts 1 m², along x."""
    if group.dim == 0:
        ids = np.asarray(group.node_ids, dtype=np.int64)
        return ids, np.ones(len(ids)), np.tile([1.0, 0.0, 0.0], (len(ids), 1))
    centre = mesh.coords.mean(axis=0)
    inside = _parent_centres(group, mesh)  # face's nodes -> its solid element's centre
    share: dict[int, float] = {}
    normal: dict[int, np.ndarray] = {}
    for conn, n, _x, da in _quadrature(group, mesh):
        # Normal from the corner triangle (the same for every quadrature point).
        corners = mesh.node_coords(conn[:, :3].ravel()).reshape(-1, 3, 3)
        nrm = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
        nrm /= np.maximum(np.linalg.norm(nrm, axis=1, keepdims=True), 1e-300)
        away = np.array([inside.get(tuple(row), centre) for row in conn.tolist()])
        flip = np.einsum("ij,ij->i", nrm, corners.mean(axis=1) - away) < 0
        nrm[flip] *= -1
        weights = n
        for k, column in enumerate(conn.T):
            for nid, w, a, d in zip(column, np.full(len(da), weights[k]), da, nrm, strict=True):
                share[int(nid)] = share.get(int(nid), 0.0) + w * a
                normal[int(nid)] = normal.get(int(nid), 0.0) + w * a * d
    ids = np.array([i for i in sorted(share) if share[i] > 1e-12 * max(share.values())])
    areas = np.array([share[i] for i in ids])
    normals = np.array([normal[i] for i in ids])
    normals /= np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-300)
    return ids, areas, normals


# --- local axes (ADR 0037) -----------------------------------------------------------------


def local_axes(project, f):
    """The feature's CoordinateSystem, or None for global axes."""
    if f.axes is None:
        return None
    from puzzle.model.schema import CoordinateSystem

    return project.get(f.axes, CoordinateSystem)


def global_force(project, f) -> list[float]:
    """A force feature's total in global components (its axes must be Cartesian)."""
    v = [f.values[a].to_si() if a in f.values else 0.0 for a in "xyz"]
    axes = local_axes(project, f)
    if axes is None:
        return v
    if axes.type != "cartesian":
        raise InputError(f"a force in {axes.type} axes isn't defined (on {f.selection})")
    return (axes.rotation() @ np.asarray(v)).tolist()


def global_displacement(project, f, xyz) -> np.ndarray:
    """A fully prescribed displacement in local axes, in global components at points."""
    axes = local_axes(project, f)
    local = [f.values[a].to_si() for a in "xyz"]
    return axes.to_global(local, xyz)


def globalize(project, features):
    """Features with Cartesian local axes in global components where that is a constant
    vector: forces, and displacements prescribing x, y and z. The rest keep their axes
    (cylindrical, or some components only) for the adapter to write."""
    from puzzle.model.schema import Quantity

    out = []
    for f in features:
        axes = local_axes(project, f)
        full = all(a in f.values for a in "xyz")
        if (
            axes is not None
            and axes.type == "cartesian"
            and (f.type == "force" or (f.type == "displacement" and full))
        ):
            local = [f.values[a].to_si() if a in f.values else 0.0 for a in "xyz"]
            unit = "N" if f.type == "force" else "m"
            g = axes.rotation() @ np.asarray(local)
            values = {a: Quantity(value=float(v), unit=unit) for a, v in zip("xyz", g, strict=True)}
            f = f.model_copy(update={"values": values, "axes": None})
        elif (
            axes is not None and axes.type == "cartesian" and f.type in ("gravity", "acceleration")
        ):
            # ADR 0049 step 5: a body load's vector given in the system's axes.
            keys = [f"{f.type[0]}{a}" for a in "xyz"]  # gx, gy, gz or ax, ay, az
            local = [f.values[k].to_si() if k in f.values else 0.0 for k in keys]
            g = axes.rotation() @ np.asarray(local)
            values = {
                k: Quantity(value=float(v), unit="m/s^2") for k, v in zip(keys, g, strict=True)
            }
            f = f.model_copy(update={"values": values, "axes": None})
        elif (
            axes is not None and axes.type in ("cartesian", "cylindrical") and f.type == "rotation"
        ):
            # About the system's z axis, through its origin (ADR 0049 step 5).
            centre, axis = axes.centre(), axes.orientation()[:, 2]
            values = dict(f.values)
            values.update(
                {
                    f"{a}0": Quantity(value=float(c), unit="m")
                    for a, c in zip("xyz", centre, strict=True)
                }
            )
            values.update(
                {
                    f"n{a}": Quantity(value=float(c), unit="dimensionless")
                    for a, c in zip("xyz", axis, strict=True)
                }
            )
            f = f.model_copy(update={"values": values, "axes": None})
        out.append(f)
    return out


def cylindrical_expressions(axes, local, coords: tuple[str, str, str]) -> list[str]:
    """The global components of a vector given radially, tangentially and axially in
    cylindrical axes, as expressions in the coordinate names `coords` (for solvers that
    take formulas: Code_Aster's X, Y, Z; Elmer's tx(0), tx(1), tx(2))."""
    a = axes.orientation()[:, 2]
    o = axes.centre()
    ur, ut, uz = (float(v) for v in local)
    d = [f"({c}-({o[i]:.12g}))" for i, c in enumerate(coords)]
    dot = "+".join(f"{d[i]}*({a[i]:.12g})" for i in range(3))
    p = [f"({d[i]}-({dot})*({a[i]:.12g}))" for i in range(3)]
    norm = "sqrt(" + "+".join(f"{q}*{q}" for q in p) + ")"
    er = [f"({q}/{norm})" for q in p]
    et = [
        f"(({a[1]:.12g})*{er[2]}-({a[2]:.12g})*{er[1]})",
        f"(({a[2]:.12g})*{er[0]}-({a[0]:.12g})*{er[2]})",
        f"(({a[0]:.12g})*{er[1]}-({a[1]:.12g})*{er[0]})",
    ]
    return [f"{ur:.12g}*{er[i]}+{ut:.12g}*{et[i]}+{uz:.12g}*({a[i]:.12g})" for i in range(3)]


@dataclass
class SectionCut:
    """A bolt's pretension section cut through the mesh (ADR 0037): `doubles` maps each
    section node to its twin, which the elements on the normal's side (`moved`) use
    instead; `ref` is the reference node whose first dof is the section's opening."""

    ref: int
    normal: np.ndarray
    centre: np.ndarray
    doubles: dict[int, int]
    moved: set[int]


# A pretension section's state in a solve step (ADR 0090 CCX-9, CCX-10, ASTER-5), one
# definition for every adapter and step type:
# - closed: no cut at all in effect, the twins tied with no opening (the bolt whole, as
#   if it had no pretension);
# - driven: the preload applied (a force across the section, or its shortening);
# - locked: held at the opening the drive reached.
# A pretension is driven in the first static structural step it is active in, closed in
# the steps before (or in every step when there is none), locked in every step after:
# modal, buckling, harmonic, transient and perturbation steps alike. A preload is never
# a harmonic or a dynamic step load; a transient that would have to drive one (no static
# step before it) is refused, so the preload is not dropped.
CLOSED, DRIVEN, LOCKED = "closed", "driven", "locked"


def pretension_drive(steps, active=lambda k: True) -> int | None:
    """The solve step (1, 2, ...) a pretension is driven in: the first static step
    solving solid mechanics it is `active` in, or None."""
    for k, s in enumerate(steps, start=1):
        if s.type == "stationary" and s.solves("solid_mechanics") and active(k):
            return k
    return None


def pretension_states(steps, active=lambda k: True, replayed: bool = False) -> list[str]:
    """Each solve step's state of one pretension section (see above). `replayed`: a
    prestress replay drove it before the study's own steps (CalculiX's prestress), so
    every own step holds it locked."""
    if replayed:
        return [LOCKED] * len(steps)
    drive = pretension_drive(steps, active)
    return [CLOSED if drive is None or k < drive else DRIVEN if k == drive else LOCKED
            for k in range(1, len(steps) + 1)]  # fmt: skip


def check_pretension_steps(comp, steps, solver: str) -> None:
    """Refuse a pretension that a transient step would have to drive (no static step
    before it): its preload would be a sudden step load in the dynamics, or dropped."""
    from puzzle.adapters.base import PRETENSION_FEATURES

    tight = [(f"the pretension on '{f.selection}'", f.active)
             for p in comp.physics if p.type == "solid_mechanics"
             for f in p.features if f.type in PRETENSION_FEATURES]  # fmt: skip
    tight += [(f"fastener '{c.name}''s pretension", lambda k: True)
              for c in comp.connectors if c.pretension is not None]  # fmt: skip
    for what, active in tight:
        states = pretension_states(steps, active)
        for k, (s, state) in enumerate(zip(steps, states, strict=True), start=1):
            if s.type in ("transient", "explicit") and state == CLOSED and active(k):
                raise InputError(
                    f"{solver}: {what} is tightened in a static step and locked after it; "
                    f"solve step {k} is a {s.type} step with no static step before it: put "
                    "a static step that tightens the bolts first",
                    code="unsupported",
                )


def section_cuts(comp, mesh: Mesh, refs: dict) -> dict:
    """id(feature) -> SectionCut for each pretension feature; `refs` gives each its
    reference node id, and twins are numbered after the largest of them."""
    next_id = max(refs.values(), default=0) + 1
    cuts = {}
    for f in [f for ph in comp.physics for f in ph.features if f.type in PRETENSION]:
        group = mesh.groups.get(f.selection)
        if group is None:
            raise InputError(f"bolt pretension on '{f.selection}': no such selection")
        if group.dim != 2:
            raise InputError(f"bolt pretension on '{f.selection}': pick the section face")
        section = {int(n) for n in group.node_ids}
        normal = section_normal(group, mesh)
        centre = mesh.node_coords(group.node_ids).mean(axis=0)
        moved = set()
        for b in mesh.blocks:
            if b.dim != 3:
                continue
            touching = np.isin(b.connectivity, list(section)).any(axis=1)
            for eid, row in zip(b.ids[touching], b.connectivity[touching], strict=True):
                if (mesh.node_coords(row).mean(axis=0) - centre) @ normal > 0:
                    moved.add(int(eid))
        if not moved:
            raise InputError(f"bolt pretension on '{f.selection}': no elements beside it")
        doubles = {n: next_id + i for i, n in enumerate(sorted(section))}
        next_id += len(doubles)
        cuts[id(f)] = SectionCut(refs[id(f)], normal, centre, doubles, moved)
    return cuts


def section_normal(group, mesh: Mesh) -> np.ndarray:
    """A flat section's unit normal (either way round)."""
    tri = [
        mesh.node_coords(b.connectivity[:, :3].ravel()).reshape(-1, 3, 3)
        for b in surface_blocks(group, mesh)
    ]
    xyz = np.concatenate(tri)
    each = np.cross(xyz[:, 1] - xyz[:, 0], xyz[:, 2] - xyz[:, 0])
    each /= np.linalg.norm(each, axis=1, keepdims=True)
    each[each @ each[0] < 0] *= -1  # one orientation
    n = each.mean(axis=0)
    n /= np.linalg.norm(n)
    if (each @ n).min() < 1 - 1e-8:
        raise InputError("a pretension section must be flat (a plane cut through the bolt)")
    return n


def mark_mesh_nodes(input_file, mesh: Mesh) -> None:
    """Leave the mesh's largest node id beside the input, so results at helper nodes
    added past it (rigid bodies, springs' grounds, pretension twins) can be dropped."""
    input_file.with_suffix(".meshnodes").write_text(str(int(mesh.node_ids.max())), encoding="utf-8")


def drop_helper_nodes(results, input_file):
    """Results without the helper nodes `mark_mesh_nodes` recorded (ADR 0037)."""
    last = input_file.with_suffix(".meshnodes")
    if not last.exists():
        return results
    top = int(last.read_text(encoding="utf-8"))
    for step in results.steps:
        for name, f in list(step.fields.items()):
            if f.location == "node" and f.ids.size and f.ids.max() > top:
                keep = f.ids <= top
                if not keep.any():  # only on helpers (a beam bolt's beam forces): gone
                    del step.fields[name]
                    continue
                step.fields[name] = type(f)(
                    f.name, f.location, f.components, f.ids[keep], f.values[keep]
                )
    return results


# --- beam fasteners (ADR 0027) -------------------------------------------------------------


@dataclass
class FastenerEnd:
    """Where a fastener meets a selection: its centre (a hole face's is on its axis), and
    the selection's nodes with their weights (∫N dA over the faces, summing to 1)."""

    centre: np.ndarray
    nodes: np.ndarray
    weights: np.ndarray


def fastener_end(selection: str, mesh: Mesh, what: str) -> FastenerEnd:
    group = mesh.groups.get(selection)
    if group is None:
        raise InputError(f"{what}: no selection '{selection}' in the mesh")
    if group.dim != 2:
        raise InputError(f"{what}: '{selection}' must be a face selection (a hole's face)")
    ids, areas, _normals = support_nodes(group, mesh)
    weights = areas / areas.sum()
    centre = weights @ mesh.node_coords(ids)
    return FastenerEnd(centre, ids, weights)


def fastener_ends(f, mesh: Mesh, what: str | None = None) -> tuple[FastenerEnd, FastenerEnd]:
    """A fastener's two ends: its selections', or for a bolt to ground (ADR 0050) its
    hole's end and a fixed point `ground_length` (default 2 d) along the hole's axis,
    on the side `ground_direction` points to. The axis is square to the hole wall's
    normals, so a short hole and a long one give it alike."""
    what = what or f"fastener '{f.name}'"
    a = fastener_end(f.source, mesh, what)
    if not f.ground:
        return a, fastener_end(f.target, mesh, what)
    _ids, areas, normals = support_nodes(mesh.groups[f.source], mesh)
    axis = np.linalg.svd(areas[:, None] * normals, full_matrices=False)[2][-1]
    toward = np.asarray(f.ground_direction, float)
    if axis @ toward < 0:
        axis = -axis
    if abs(axis @ toward) < 1e-6 * np.linalg.norm(toward):
        raise InputError(f"{what}: its ground direction lies across the hole, not along it")
    d = f.diameter.to_si() if f.diameter is not None else 0.01
    length = f.ground_length.to_si() if f.ground_length is not None else 2 * d
    return a, FastenerEnd(a.centre + length * axis, np.zeros(0, np.int64), np.zeros(0))


def fastener_selections(fasteners) -> list[str]:
    """Every end selection of these fasteners (a bolt to ground has one)."""
    return [s for f in fasteners for s in (f.source, f.target) if s is not None]


def rbe3_rows(end: FastenerEnd, mesh: Mesh, about=None) -> list[list[tuple[int, int, float]]]:
    """A distributing (RBE3) end's relations, one row per dof of the reference point:
    its translation is the weighted mean of the nodes' (dofs 1-3), its rotation the
    least-squares rotation of the nodes about the centre (dofs 4-6), so rigid motions
    are exact and it adds no stiffness. Row k: [(node, dof, coefficient)] with
    reference dof k = Σ coefficient × u(node, dof). `about`: a reference point
    elsewhere (a beam bolt's middle), whose translation adds θ × (about − centre)."""
    r = mesh.node_coords(end.nodes) - end.centre
    w = end.weights
    inertia = (w * (r * r).sum(axis=1)).sum() * np.eye(3) - (w[:, None] * r).T @ r
    if np.linalg.cond(inertia) > 1e12:
        raise InputError("a distributing end needs nodes spread over a face, not on a line")
    inv = np.linalg.inv(inertia)
    rows: list[list[tuple[int, int, float]]] = []
    for k in range(3):
        rows.append([(int(n), k + 1, float(wi)) for n, wi in zip(end.nodes, w, strict=True)])
    for k in range(3):
        row = []
        for n, wi, ri in zip(end.nodes, w, r, strict=True):
            # θ = I⁻¹ Σ w r × u; (r × u)_m = Σ_j skew(r)_mj u_j
            skew = np.array([[0, -ri[2], ri[1]], [ri[2], 0, -ri[0]], [-ri[1], ri[0], 0]])
            coef = wi * (inv[k] @ skew)
            row += [(int(n), j + 1, float(c)) for j, c in enumerate(coef) if abs(c) > 1e-14]
        rows.append(row)
    if about is not None:  # u_p = ū + θ × d = ū − skew(d) θ, d = about − centre
        d = np.asarray(about, float) - end.centre
        skew = np.array([[0, -d[2], d[1]], [d[2], 0, -d[0]], [-d[1], d[0], 0]])
        for k in range(3):
            merged: dict[tuple[int, int], float] = {(n, j): c for n, j, c in rows[k]}
            for m in range(3):
                if abs(skew[k, m]) > 0:
                    for n, j, c in rows[3 + m]:
                        merged[(n, j)] = merged.get((n, j), 0.0) - skew[k, m] * c
            rows[k] = [(n, j, c) for (n, j), c in merged.items() if abs(c) > 1e-14]
    return rows


def fastener_frame(a: np.ndarray, b: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The unit axis from a to b, and a unit direction square to it (the section's 1-axis)."""
    axis = b - a
    length = np.linalg.norm(axis)
    if length < 1e-12:
        raise InputError("a fastener's two ends are at the same point")
    axis /= length
    side = np.cross(axis, [0.0, 0.0, 1.0] if abs(axis[2]) < 0.9 else [1.0, 0.0, 0.0])
    return axis, side / np.linalg.norm(side)


def bolt_mesh(a: np.ndarray, b: np.ndarray, diameter: float, layers: int = 1, split=False):
    """A fastener as a small solid (ADR 0027): a round bar of quadratic tets from a to b,
    in two halves sharing a mid-plane when `split` (a pretension section). -> (coordinates
    (n, 3), tet10 connectivity in Gmsh order (0-based), the indices of the nodes on the
    face at a, at b, and on the mid-plane (empty unless split))."""
    import gmsh

    from puzzle.geometry.session import gmsh_session

    length = float(np.linalg.norm(b - a))
    with gmsh_session("fastener"):
        if split:
            mid = (a + b) / 2
            one = gmsh.model.occ.addCylinder(*a, *(mid - a), diameter / 2)
            two = gmsh.model.occ.addCylinder(*mid, *(b - mid), diameter / 2)
            gmsh.model.occ.fragment([(3, one)], [(3, two)])
        else:
            gmsh.model.occ.addCylinder(*a, *(b - a), diameter / 2)
        gmsh.model.occ.synchronize()
        size = min(diameter / 3, length / max(layers, 1) / (4 if split else 2))
        gmsh.option.setNumber("Mesh.MeshSizeMax", size)
        gmsh.option.setNumber("Mesh.MeshSizeFromCurvature", 12)
        gmsh.model.mesh.generate(3)
        gmsh.model.mesh.setOrder(2)
        ids, xyz, _ = gmsh.model.mesh.getNodes()
        types, _tags, nodes = gmsh.model.mesh.getElements(3)
    ids = np.asarray(ids, dtype=np.int64)
    xyz = np.asarray(xyz).reshape(-1, 3)
    index = {int(n): i for i, n in enumerate(ids)}
    conn = np.concatenate([np.asarray(n) for t, n in zip(types, nodes, strict=True) if t == 11])
    tets = np.array([index[int(n)] for n in conn], dtype=np.int64).reshape(-1, 10)
    axis = (b - a) / length
    along = (xyz - a) @ axis
    tol = 1e-9 * max(length, diameter)
    middle = np.flatnonzero(np.abs(along - length / 2) < tol) if split else np.array([], int)
    return xyz, tets, np.flatnonzero(along < tol), np.flatnonzero(along > length - tol), middle


def split_bolt(xyz: np.ndarray, tets: np.ndarray, middle: np.ndarray, a, b, first_id: int):
    """Cut a split bolt at its mid-plane for a pretension: the mid-plane nodes get twins
    (ids from `first_id`), which the tets of the half towards b use. -> (tets with twins
    as indices past the bolt's own nodes, {node index: twin index}, twin coordinates)."""
    axis = (b - a) / np.linalg.norm(b - a)
    centre = (a + b) / 2
    twin = {int(m): len(xyz) + k for k, m in enumerate(middle)}
    out = tets.copy()
    beyond = (xyz[tets[:, :4]].mean(axis=1) - centre) @ axis > 0
    for row in np.flatnonzero(beyond):
        out[row] = [twin.get(int(n), n) for n in tets[row]]
    return out, twin, xyz[middle]


FASTENER_COMPONENTS = [
    "axial", "shear", "torsion", "bending", "Fx", "Fy", "Fz", "Mx", "My", "Mz",
]  # fmt: skip


def fastener_values(reactions: dict, ends: list[dict]) -> np.ndarray:
    """Each fastener's forces at its first end (n, 10; FASTENER_COMPONENTS) from the
    reactions on its bolt's end-face nodes (node -> vector): a reaction is the bolt
    elements' resisting force, so the bolt pulls on the part with the opposite. Summed
    about the end's centre: exact, by equilibrium. Axial is positive in tension."""
    values = []
    for e in ends:
        axis, end = np.asarray(e["axis"]), e["a"]
        arm = np.asarray(end["xyz"]) - np.asarray(end["centre"])
        forces = -np.array([reactions.get(n, np.zeros(3)) for n in end["nodes"]])
        force, moment = forces.sum(axis=0), np.cross(arm, forces).sum(axis=0)
        if end.get("turn") is not None:  # a beam bolt's rotation node carries its moment
            moment = moment - np.asarray(reactions.get(end["turn"], np.zeros(3)))
        along, twist = float(force @ axis), float(moment @ axis)
        values.append(
            [
                along,
                float(np.linalg.norm(force - along * axis)),
                twist,
                float(np.linalg.norm(moment - twist * axis)),
                *force,
                *moment,
            ]
        )
    return np.array(values)


def check_rigid_ends(fasteners, mesh: Mesh, held: set[int] | None = None) -> None:
    """A rigid end can't take nodes a fixed or displaced selection holds: the solver
    would see one dof held twice. Refused with the fix."""
    if held is None:
        return
    for f in fasteners:
        if f.ends != "rigid":
            continue
        for sel in (s for s in (f.source, f.target) if s is not None):
            group = mesh.groups.get(sel)
            if group is not None and held & {int(n) for n in group.node_ids}:
                raise InputError(
                    f"fastener '{f.name}': '{sel}' shares nodes with a fixed or displaced "
                    "selection; a rigid end can't also be held there (use distributing "
                    "ends, or hold another face)",
                    code="unsupported",
                )


def timoshenko_springs(
    e: float,
    g: float,
    a: float,
    i1: float,
    i2: float,
    j: float,
    a1: float,
    a2: float,
    length: float,
) -> dict:
    """A uniform straight two-node Timoshenko beam written as its exact equivalent: rigid
    arms from each end to the middle and six springs there (ADR 0027, 0055). Force and
    moment uncouple at the middle (the elastic centre), so the arms and springs give the
    12 x 12 stiffness term for term:
    - axial EA/L and torsion GJ/L,
    - bending EI1/L about the first axis (y) and EI2/L about the second (z),
    - shear 12EI / (L³ (1 + Φ)), Φ = 12EI / (G A_s L²): along y with I2 and the shear
      area A1 (along y), along z with I1 and A2.
    -> the springs in the beam's frame (x along it, y the section's first axis):
    {"translation": (kx, ky, kz), "rotation": (rx, ry, rz)}."""

    def shear(i: float, area: float) -> float:
        phi = 12 * e * i / (g * area * length**2)
        return 12 * e * i / (length**3 * (1 + phi))

    return {
        "translation": (e * a / length, shear(i2, a1), shear(i1, a2)),
        "rotation": (g * j / length, e * i1 / length, e * i2 / length),
    }


def beam_bolt_stiffness(material, diameter: float, length: float) -> dict:
    """A round bolt as a two-node Timoshenko beam (`timoshenko_springs`), its shear area
    κA with κ = 6(1 + ν) / (7 + 6ν), the round section's shear factor (Cowper)."""
    e = material.properties["youngs_modulus"].to_si()
    nu = material.properties["poissons_ratio"].to_si()
    g = e / (2 * (1 + nu))
    a = np.pi * diameter**2 / 4
    i = np.pi * diameter**4 / 64
    kappa = 6 * (1 + nu) / (7 + 6 * nu)
    return timoshenko_springs(e, g, a, i, i, 2 * i, kappa * a, kappa * a, length)
