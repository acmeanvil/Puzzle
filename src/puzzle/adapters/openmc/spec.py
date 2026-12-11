"""A study as OpenMC's run takes it (ADR 0112 decisions 2-6): `spec.json`, the DAGMC facets,
the tally mesh and `run.sh`, all in the run folder; `openmc_job.py` (in OpenMC's runtime)
builds the model from them, runs it and reduces the statepoint.

- Geometry: the component as the mesher assembles it (`SolverAdapter.assembly`), faceted
  by `mesh.dagmc` at the facet angle setting, each faceted volume's error against the
  B-rep reported; every DAGMC volume is its own OpenMC material `v<id>` (its body's
  composition), so a volume source and the per-body totals name it. Outside the model is
  vacuum (OpenMC's bounding box round the DAGMC universe): a vacuum boundary on the
  outer faces is what the model already is.
- Tally mesh: Puzzle's own volume mesh as Exodus II (libMesh, collision estimator), its
  elements matched back to Puzzle's ids by centroid (`elements.npz`).
- Units: Puzzle's SI here; the job gets centimetres, eV and grams per cm³, and its raw
  tallies per source particle, which `output.read` turns into SI.
"""

from __future__ import annotations

import dataclasses
import json
import shutil
from pathlib import Path

import numpy as np

from puzzle.adapters.common import InputError
from puzzle.mesh.mesh import Mesh
from puzzle.model.catalog import SOURCE, SPECTRA
from puzzle.model.schema import Component, Material, Project, Quantity, Study

EV = 1.602176634e-19  # J
M_TO_CM = 100.0
JOB = "openmc_job.py"
SPEC = "spec.json"
SOURCES = ("point_source", "volume_source", "plasma_source")
DATA_MOUNT = "/nuclear-data"  # where a container run reads library <id> (`mounts`)
DOSE_KINDS = ("effective", "ambient")  # ICRP-116 effective (AP); H*(10), ICRP-74
# Displacement threshold energies E_d (eV) for NRT dpa, ASTM E521 (and E693 for iron),
# by element; a material's own `displacement_threshold` wins. A material with under 95 %
# of its atoms here (and none of its own) gets no dpa.
DISPLACEMENT_EV = {
    "Be": 31, "C": 31, "Mg": 25, "Al": 27, "Si": 25, "Ti": 30, "V": 40, "Cr": 40, "Mn": 40,
    "Fe": 40, "Co": 40, "Ni": 40, "Cu": 30, "Zr": 40, "Nb": 40, "Mo": 60, "Ta": 90, "W": 90,
    "Pb": 25,
}  # fmt: skip


def _sources(comp: Component) -> list:
    return [f for p in comp.physics if p.type == "radiation_transport"
            for f in p.features if f.type in SOURCES]  # fmt: skip


def _value(f, key: str) -> float:
    q = f.values.get(key)
    if q is None:
        value, unit = SOURCE[key]
        q = Quantity(value=value, unit=unit)
    return q.to_si() if isinstance(q, Quantity) else float(q)


def spectrum(f) -> str:
    n = int(round(_value(f, "spectrum")))
    if n not in SPECTRA:
        raise InputError(f"the {f.type.replace('_', ' ')} on {f.selection}: spectrum {n} is "
                         f"none of {sorted(SPECTRA)}", code="invalid")  # fmt: skip
    return SPECTRA[n][0]


def libraries(project: Project, study: Study) -> list:
    """The installed libraries the study reads (`nuclear_data.choice`), first the library
    then its fill; an InputError (nuclear_data_missing) naming the install command for
    one that isn't."""
    from puzzle import nuclear_data
    from puzzle.nuclear_data.choice import chosen

    out = []
    for lib in (x for x in chosen(project, study) if x):
        entry = nuclear_data.get(lib)
        if entry is None or entry.cross_sections is None:
            what = "isn't installed here" if entry is None else "is dosimetry data only"
            raise InputError(f"the nuclear data library {lib} {what}: `puzzle nuclear-data "
                             f"install {lib}` (Settings > Solvers > Nuclear data)",
                             code="nuclear_data_missing")  # fmt: skip
        out.append(entry)
    return out


def _composition(project: Project, material_id, where: str) -> dict:
    m = project.get(material_id, Material)
    density = m.properties.get("density")
    if density is None or m.composition is None:
        lack = " and ".join(w for w, v in (("a density", density), ("a composition",
                            m.composition)) if v is None)  # fmt: skip
        raise InputError(f"material '{m.name}' (on {where}) needs {lack} for radiation "
                         "transport (the material builder's Composition tab)",
                         code="incomplete_material")  # fmt: skip
    from puzzle.model.elements import is_element

    c = m.composition
    threshold = m.properties.get("displacement_threshold")
    return {
        "label": m.name,
        "Ed_eV": threshold.to_si() / EV if threshold is not None else None,
        "density_g_cm3": density.to_si() / 1000.0,
        "basis": c.basis,
        "components": [
            ["element" if is_element(k) else "nuclide", k.strip(), v]
            for k, v in c.normalised().items()
        ],  # fmt: skip
        "enrichment": c.enrichment,
        "enrichment_target": c.enrichment_target,
        "enrichment_type": c.enrichment_type,
        "thermal_scattering": list(c.thermal_scattering),
    }


def check_coverage(materials: dict, entries: list) -> None:
    """Every element and nuclide in the library or its fill, else nuclear_data_missing."""
    from puzzle import nuclear_data

    names = sorted({c[1] for m in materials.values() for c in m["components"]})
    missing = names
    for entry in entries:
        missing = nuclear_data.coverage(entry.id, missing)["missing"]
        if not missing:
            return
    libs = " or ".join(e.id for e in entries)
    raise InputError(f"{libs} has no neutron data for {', '.join(missing)}: choose another "
                     "library, or a fill (tendl-2025) for what it lacks",
                     code="nuclear_data_missing")  # fmt: skip


def _features(comp: Component, kind: str) -> list:
    return [f for p in comp.physics if p.type == "radiation_transport"
            for f in p.features if f.type == kind]  # fmt: skip


def _temperatures(comp: Component, facets, materials: dict) -> None:
    """Each body's temperature (K) from its `transport_temperature` feature, on its material."""
    for f in _features(comp, "transport_temperature"):
        ids = [v.id for v in facets.volumes.values() if f.selection in v.groups]
        if not ids:
            raise InputError(f"temperature on {f.selection}: no body there", code="invalid")
        t = f.values["T"].to_si()
        if not t > 0:
            raise InputError(f"temperature on {f.selection} must be above 0 K, not {t}",
                             code="invalid")  # fmt: skip
        for vid in ids:
            if vid in materials:
                materials[vid]["temperature_K"] = t


def _reflecting(comp: Component, facets) -> list[int]:
    """The DAGMC surfaces of the reflective boundaries' faces (mirrors): every outer face
    of the model, so the DAGMC universe is OpenMC's root (in the bounding box's universe
    OpenMC 0.15.3 loses particles at a reflecting DAGMC surface)."""
    out = []
    for f in _features(comp, "reflective_boundary"):
        ids = [s for s, groups in facets.surface_groups.items() if f.selection in groups]
        if not ids:
            raise InputError(f"reflective boundary on {f.selection}: no face of the model "
                             "there", code="invalid")  # fmt: skip
        outer = [s for s in ids if 0 in facets.senses[s]]
        if len(outer) != len(ids):
            raise InputError(f"reflective boundary on {f.selection}: a mirror goes on the "
                             "model's outer faces, not between bodies", code="invalid")  # fmt: skip
        out += ids
    outer = {s for s, sense in facets.senses.items() if 0 in sense}
    if out and set(out) != outer:
        raise InputError("a reflective boundary must cover every outer face of the model "
                         f"so far ({len(outer) - len(set(out))} left): OpenMC loses particles "
                         "at a mirror beside a vacuum boundary on DAGMC geometry",
                         code="unsupported")  # fmt: skip
    return sorted(set(out))


def _volume_materials(project: Project, comp: Component, facets) -> dict[int, dict | None]:
    """Each DAGMC volume's composition, by the material assigned to a group it is in;
    None for a void (the library's Vacuum: a plasma chamber, a gap)."""
    from puzzle.materials.registry import is_void

    out = {}
    for v in facets.volumes.values():
        given = [a for a in comp.materials if a.selection in v.groups]
        if not given:
            raise InputError(f"body {', '.join(v.groups)} has no material: radiation transport "
                             "needs one on every body (Vacuum (void) for empty space)",
                             code="incomplete_material")  # fmt: skip
        if len({a.material for a in given}) > 1:
            raise InputError(f"body {', '.join(v.groups)} has two materials assigned "
                             f"({', '.join(a.selection for a in given)})",
                             code="invalid")  # fmt: skip
        void = is_void(project.get(given[0].material, Material))
        out[v.id] = None if void else _composition(project, given[0].material, given[0].selection)
    return out


def _plasma(f, facets, words: str) -> dict:
    """A plasma source's parameters as openmc-plasma-source takes them (cm, m^-3, eV,
    radians), its last closed surface checked inside the body it names."""
    from puzzle.model.catalog import PLASMA_FUELS, PLASMA_MODES

    def v(key):
        q = f.values.get(key)
        if q is None:
            from puzzle.model.catalog import PLASMA

            value, unit = PLASMA[key]
            q = Quantity(value=value, unit=unit)
        return q.to_si() if isinstance(q, Quantity) else float(q)

    cm = M_TO_CM
    kev = 1.0 / EV  # J -> eV
    mode, fuel = int(round(v("mode"))), int(round(v("fuel")))
    if mode not in PLASMA_MODES or fuel not in PLASMA_FUELS:
        raise InputError(f"{words}: mode is one of {sorted(PLASMA_MODES)} and fuel one of "
                         f"{sorted(PLASMA_FUELS)}", code="invalid")  # fmt: skip
    r0, a, kappa, delta = v("major_radius"), v("minor_radius"), v("elongation"), v("triangularity")
    if not (0 < a < r0) or kappa <= 0 or not abs(delta) < 1:
        raise InputError(f"{words}: the minor radius must be above zero and below the major "
                         "radius, the elongation above zero, the triangularity within -1 to 1",
                         code="invalid")  # fmt: skip
    if not 0 < v("pedestal_radius") <= a:
        raise InputError(f"{words}: the pedestal radius is within the minor radius",
                         code="invalid")  # fmt: skip
    start, angle = v("start_angle"), v("angle")
    if not 0 < abs(angle) <= 2 * np.pi + 1e-9:
        raise InputError(f"{words}: its angle is above 0 and at most 360 degrees",
                         code="invalid")  # fmt: skip
    ids = [x.id for x in facets.volumes.values() if f.selection in x.groups]
    if not ids:
        raise InputError(f"{words}: no body in the geometry is in that selection", code="invalid")
    # Its last closed surface (R0 + a cos(t + delta sin t), kappa a sin t) at a few toroidal
    # angles, a hair inside: every point must be in the body (the plasma's void)
    t = np.linspace(0, 2 * np.pi, 24, endpoint=False)
    shrink = 0.98
    rr = r0 + shrink * a * np.cos(t + delta * np.sin(t))
    zz = shrink * kappa * a * np.sin(t)
    for phi in start + angle * np.array([0.05, 0.5, 0.95]):
        for r, z in zip(rr, zz, strict=True):
            p = np.array([r * np.cos(phi), r * np.sin(phi), z]) * cm
            if not any(winding(p, facets, i) > 0.5 for i in ids):
                raise InputError(f"{words}: the plasma reaches outside {f.selection} (at R "
                                 f"{r:.3g} m, Z {z:.3g} m): the body holding it must enclose "
                                 "it, about the global z axis", code="invalid")  # fmt: skip
    return {
        "major_radius": r0 * cm, "minor_radius": a * cm, "elongation": kappa,
        "triangularity": delta, "mode": PLASMA_MODES[mode][0],
        "ion_density_centre": v("ion_density_centre"),
        "ion_density_peaking_factor": v("ion_density_peaking"),
        "ion_density_pedestal": v("ion_density_pedestal"),
        "ion_density_separatrix": v("ion_density_separatrix"),
        "ion_temperature_centre": v("ion_temperature_centre") * kev,
        "ion_temperature_peaking_factor": v("ion_temperature_peaking"),
        "ion_temperature_beta": v("ion_temperature_beta"),
        "ion_temperature_pedestal": v("ion_temperature_pedestal") * kev,
        "ion_temperature_separatrix": v("ion_temperature_separatrix") * kev,
        "pedestal_radius": v("pedestal_radius") * cm,
        "shafranov_factor": v("shafranov_shift") * cm,
        "start_angle": start, "rotation_angle": angle,
        "fuel": PLASMA_FUELS[fuel][0],
    }  # fmt: skip


def _bounds(facets, ids: list[int]) -> list[list[float]]:
    """The box (cm) round the faceted volumes `ids`."""
    rows = [t for s, t in facets.surfaces.items() if set(facets.senses[s]) & set(ids)]
    points = facets.vertices[np.unique(np.concatenate(rows))] * M_TO_CM
    return [points.min(axis=0).tolist(), points.max(axis=0).tolist()]


def winding(p: np.ndarray, facets, vid: int) -> float:
    """The faceted volume `vid`'s solid angle seen from `p` (cm) over 4 pi: 1 inside, 0
    outside (Van Oosterom and Strackee's triangle formula, faces turned outward)."""
    total = 0.0
    for s, tri in facets.surfaces.items():
        forward, reverse = facets.senses[s]
        if vid not in (forward, reverse):
            continue
        t = tri if forward == vid else tri[:, ::-1]
        a, b, c = (facets.vertices[t[:, k]] * M_TO_CM - p for k in range(3))
        la, lb, lc = (np.linalg.norm(x, axis=1) for x in (a, b, c))
        det = np.einsum("ij,ij->i", a, np.cross(b, c))
        den = (la * lb * lc + np.einsum("ij,ij->i", a, b) * lc
               + np.einsum("ij,ij->i", a, c) * lb + np.einsum("ij,ij->i", b, c) * la)  # fmt: skip
        total += float(np.sum(2 * np.arctan2(det, den)))
    return total / (4 * np.pi)


def inside(point: np.ndarray, facets, words: str) -> tuple[np.ndarray, float]:
    """`point` (cm) moved just inside a volume it touches, and how far (cm). A point
    source sits on a vertex, so on the geometry's boundary, where DAGMC loses the
    particles it starts heading out (step 2: "no intersection found"); a few micrometres
    in, those leave at once as they would have. Each volume whose facets meet the point
    is tried, along the directions to its nearby facet vertices' mean and to its centre,
    until one lands inside it (winding number)."""
    span = float(np.ptp(facets.vertices, axis=0).max()) * M_TO_CM
    step = max(1e-4, 1e-5 * span)
    verts = facets.vertices * M_TO_CM
    near = np.linalg.norm(verts - point, axis=1) < 1e-7 * max(span, 1.0)
    for vid in facets.volumes:
        rows = [t for s, t in facets.surfaces.items() if vid in facets.senses[s]]
        tri = np.concatenate(rows)
        touching = tri[near[tri].any(axis=1)]
        if len(touching) == 0:
            continue
        fan = verts[np.unique(touching)].mean(axis=0) - point
        centre = verts[np.unique(tri)].mean(axis=0) - point
        for d in (fan, centre):
            if np.linalg.norm(d) == 0:
                continue
            p = point + step * d / np.linalg.norm(d)
            if winding(p, facets, vid) > 0.5:
                return p, step
    if any(winding(point, facets, vid) > 0.5 for vid in facets.volumes):
        return point, 0.0  # inside already (not on a facet vertex)
    raise InputError(f"{words}: the point is in none of the bodies OpenMC tracks through",
                     code="invalid")  # fmt: skip


def _source(f, mesh: Mesh, facets, void: set[int] = frozenset()) -> dict:
    words = f"the {f.type.replace('_', ' ')} on {f.selection}"
    if f.amplitude is not None or f.axes is not None:
        raise InputError(f"{words} takes no amplitude or local axes", code="unsupported")
    if f.type == "plasma_source":  # its strength is its own: from its profiles
        return {"kind": "plasma", "params": _plasma(f, facets, words)}
    strength = _value(f, "strength")
    if not strength > 0:
        raise InputError(f"{words}: its strength must be above zero (particles per second)",
                         code="invalid")  # fmt: skip
    kind = spectrum(f)
    entry = {"strength": strength, "spectrum": kind, "E_eV": _value(f, "E") / EV,
             "kT_eV": _value(f, "kT") / EV}  # fmt: skip
    if kind == "monoenergetic" and not entry["E_eV"] > 0:
        raise InputError(f"{words}: a monoenergetic source needs its energy E", code="invalid")
    if kind in ("dt", "dd", "maxwell") and not entry["kT_eV"] > 0:
        raise InputError(f"{words}: a {kind} spectrum needs its temperature kT", code="invalid")
    if f.type == "point_source":
        group = mesh.groups.get(f.selection)
        if group is None or len(group.node_ids) != 1:
            raise InputError(f"{words}: the selection must be one point", code="invalid")
        xyz = mesh.node_coords(group.node_ids)[0] * M_TO_CM
        at, moved = inside(xyz, facets, words)
        return {"kind": "point", "at": at.tolist(), "moved_cm": moved, **entry}
    ids = [v.id for v in facets.volumes.values() if f.selection in v.groups]
    if not ids:
        raise InputError(f"{words}: no body in the geometry is in that selection", code="invalid")
    if set(ids) & set(void):
        raise InputError(f"{words}: a volume source is placed by its body's material, and "
                         "this body is a void (a plasma source goes in a void)",
                         code="invalid")  # fmt: skip
    return {"kind": "volume", "materials": [f"v{i}" for i in ids],
            "box": _bounds(facets, ids), **entry}  # fmt: skip


def _table(project: Project, f, workdir: Path, i: int) -> dict:
    """A tabulated source's table (`nuclear_data.choice.source_table`) checked and copied
    into the run as `source_table_<i>.h5`, and its axis (a unit vector)."""
    from puzzle.nuclear_data.choice import TableError, read_table, source_table

    words = f"the {f.type.replace('_', ' ')} on {f.selection}"
    path = source_table(project, f)
    if path is None:
        raise InputError(f"{words}: a tabulated spectrum needs its table, extensions.openmc."
                         "source_table (an HDF5 file of energy_bins, theta_bins and yields)",
                         code="invalid")  # fmt: skip
    try:
        read_table(path)
    except TableError as exc:
        raise InputError(f"{words}: {exc}", code="invalid") from None
    axis = np.array([_value(f, f"axis_{a}") for a in "xyz"], float)
    if not np.linalg.norm(axis) > 0:
        raise InputError(f"{words}: its axis (axis_x, axis_y, axis_z) is not zero",
                         code="invalid")  # fmt: skip
    name = f"source_table_{i}.h5"
    shutil.copy2(path, workdir / name)
    return {"table": name, "axis": (axis / np.linalg.norm(axis)).tolist()}


def _dosimetry(f, facets, void: set[int]) -> dict:
    """A dosimetry reaction: IRDFF-II's sigma(E) for the filter (one law, repeated energies
    moved apart: `dosimetry.Table.for_filter`), tallied over the body's materials."""
    from puzzle import nuclear_data
    from puzzle.model.catalog import DOSIMETRY
    from puzzle.nuclear_data import dosimetry

    words = f"the dosimetry reaction on {f.selection}"
    q = f.values.get("reaction")
    n = int(round(q.value if isinstance(q, Quantity) else q if q is not None
                  else DOSIMETRY["reaction"][0]))  # fmt: skip
    try:
        reaction = dosimetry.by_number(n)
    except dosimetry.DosimetryError as exc:
        raise InputError(f"{words}: {exc}", code="invalid") from None
    entry = nuclear_data.get(dosimetry.LIBRARY)
    endf = sorted(Path(entry.path).glob("*.endf")) if entry is not None else []
    if not endf:
        raise InputError(f"{words}: IRDFF-II isn't installed here: `puzzle nuclear-data install "
                         "irdff-ii --from IRDFF-II_ENDF.zip` (Settings > Solvers > Nuclear "
                         "data)", code="nuclear_data_missing")  # fmt: skip
    try:
        energy, values, law = dosimetry.table(endf[0], reaction).for_filter()
    except dosimetry.DosimetryError as exc:
        raise InputError(f"{words}: {exc}", code="invalid") from None
    ids = [v.id for v in facets.volumes.values() if f.selection in v.groups]
    if not ids:
        raise InputError(f"{words}: no body in the geometry is in that selection", code="invalid")
    if set(ids) & set(void):
        raise InputError(f"{words}: the rate is tallied in the body's material, and this body "
                         "is a void: give the foil its material (dilute it to leave the "
                         "field as it is)", code="invalid")  # fmt: skip
    return {
        "label": f"{reaction['label']} in {f.selection}", "reaction": n,
        "materials": [f"v{i}" for i in ids],
        "volume_cm3": sum(facets.volumes[i].faceted_volume for i in ids) * 1e6,
        "energy_eV": energy, "sigma_b": values, "interpolation": law,
    }  # fmt: skip


def chain_entry(project: Project, study: Study):
    """The installed depletion chain an irradiation reads (`nuclear_data.choice.chain`),
    None for a study without one; an InputError naming the install when it's missing."""
    from puzzle import nuclear_data
    from puzzle.nuclear_data.choice import chain

    name = chain(project, study)
    if not name:
        return None
    entry = nuclear_data.get(name)
    if entry is None or not sorted(Path(entry.path).glob("*.xml")):
        raise InputError(f"the depletion chain {name} isn't installed here: `puzzle "
                         f"nuclear-data install {name}`", code="nuclear_data_missing")  # fmt: skip
    return entry


def _irradiation(project: Project, study: Study, step, facets) -> dict:
    """The step's history, cooling times and schedule (`puzzle.irradiation`), the dose
    and what is activated and removed, and the chain's file here and in the container."""
    from puzzle import irradiation as irr

    def text(key):
        from puzzle.model.catalog import STEP_DEFAULTS

        value = step.settings.get(key, STEP_DEFAULTS["irradiation"][key])
        return value if isinstance(value, str) else str(value)

    try:
        history = irr.history(text("history"))
        after = irr.cooling(text("cooling"))
    except irr.HistoryError as exc:
        raise InputError(f"the irradiation step: {exc}", code="invalid") from None
    steps, shares, at = irr.schedule(history, after)
    entry = chain_entry(project, study)
    xml = sorted(Path(entry.path).glob("*.xml"))[0]
    voxel = step.settings.get("voxel", 0.0)
    dose = step.settings.get("shutdown_dose", True)
    kind = text("dose").strip().lower()
    if kind not in DOSE_KINDS:
        raise InputError(f"the irradiation step: dose is one of {', '.join(DOSE_KINDS)}, not "
                         f"'{kind}'", code="invalid")  # fmt: skip
    depth = step.settings.get("chain_depth", 0)
    if not float(depth) >= 0 or float(depth) != int(float(depth)):
        raise InputError("the irradiation step: chain_depth is a whole number, 0 for the "
                         "whole chain", code="invalid")  # fmt: skip
    activated = _volumes_of(text("activated"), facets, "activated")
    removed = _volumes_of(text("removed"), facets, "removed")
    return {
        "segments_s": [s.seconds for s in history], "segment_shares": [s.share for s in history],
        "cooling_s": after, "timesteps_s": steps, "shares": shares, "cooling_indices": at,
        "shutdown_dose": bool(dose) and bool(after), "dose": kind,
        "voxel_cm": _si(voxel) * M_TO_CM if voxel else 0.0,
        # the activation mesh's box (cm): round the activated bodies, else the whole model
        "box_cm": _bounds(facets, activated) if activated else None,
        "removed": removed, "chain_depth": int(float(depth)),
        "chain_id": entry.id, "chain_host": str(xml),
        "chain_container": f"{DATA_MOUNT}/{entry.id}/{xml.name}",
        "ray_samples": 0,  # 0: by the voxels (openmc_job.irradiate)
    }  # fmt: skip


def _volumes_of(names: str, facets, key: str) -> list[int]:
    """The DAGMC volumes in the selections named (by comma), [] for none named; an
    InputError for a name no body is in."""
    out: list[int] = []
    for name in (n.strip() for n in names.split(",")):
        if not name:
            continue
        ids = [v.id for v in facets.volumes.values() if name in v.groups]
        if not ids:
            raise InputError(f"the irradiation step's {key}: no body is in selection '{name}'",
                             code="invalid")  # fmt: skip
        out += [i for i in ids if i not in out]
    return sorted(out)


def _elements(mesh: Mesh) -> tuple[Mesh, dict]:
    """The tally mesh and its elements' ids and centroids (m). OpenMC's unstructured
    tallies take linear tetrahedra only (0.15.3 scored nothing on tet10), so each
    tetrahedron goes in as its four corners: a curved tet10's bin is its straight-sided
    tet, whose volume OpenMC divides by. Other volume elements are refused."""
    solid = [b for b in mesh.blocks if b.dim == 3]
    if not solid:
        raise InputError("radiation transport tallies on volume elements: the mesh has none",
                         code="invalid")  # fmt: skip
    other = sorted({b.element for b in solid} - {"tet4", "tet10"})
    if other:
        raise InputError(f"OpenMC tallies on tetrahedra; this mesh has {', '.join(other)} "
                         "elements: mesh the component with tetrahedra",
                         code="unsupported")  # fmt: skip
    # Corner nodes alone, numbered from 1: with a tet10 mesh's mid-side nodes left in the
    # file, unused, libMesh read every element flat and nothing scored.
    corners = np.concatenate([b.connectivity[:, :4] for b in solid])
    used, local = np.unique(corners.ravel(), return_inverse=True)
    number = np.arange(1, len(used) + 1, dtype=np.int64)
    rows, start = [], 0
    for b in solid:
        n = len(b.ids)
        rows.append(dataclasses.replace(b, element="tet4",
                                        connectivity=number[local[start:start + n * 4]]
                                        .reshape(n, 4)))  # fmt: skip
        start += n * 4
    coords = mesh.node_coords(used)
    tally = Mesh(node_ids=number, coords=coords, blocks=rows)
    ids = np.concatenate([b.ids for b in solid])
    centroids = coords[local.reshape(-1, 4)].mean(axis=1)
    return tally, {"ids": ids, "centroids": centroids}


def write(project: Project, study: Study, mesh: Mesh, workdir: Path, step, settings: dict,
          assembly: Path | None) -> Path:  # fmt: skip
    """Everything the run reads, in `workdir`; returns `run.sh`."""
    from puzzle.mesh import dagmc
    from puzzle.post.exports.exodus import write_exodus

    comp = project.get(study.component, Component)
    if assembly is None or not (Path(assembly) / "volumes.json").is_file():
        raise InputError("OpenMC tracks on the geometry: the run gives the adapter the "
                         "assembled B-rep (tracks_geometry)", code="invalid")  # fmt: skip
    workdir.mkdir(parents=True, exist_ok=True)
    try:
        facets = dagmc.facets(Path(assembly), facet_angle=float(settings["facet_angle"]))
    except dagmc.FacetError as exc:
        raise InputError(f"the geometry can't be faceted for OpenMC: {exc}") from None
    report = dagmc.write(facets, workdir / "dagmc")
    given = _volume_materials(project, comp, facets)
    void = {vid for vid, m in given.items() if m is None}
    materials = {vid: m for vid, m in given.items() if m is not None}
    # Each body's name for its totals: its selections but those holding every body (the
    # part's own); bodies of one name are summed (`output._tritium`)
    everywhere = set.intersection(*(set(v.groups) for v in facets.volumes.values()))
    for vid, m in materials.items():
        groups = facets.volumes[vid].groups
        own = [g for g in groups if g not in everywhere] or groups
        m["body"] = ", ".join(own) or f"volume {vid}"
        m["volume_cm3"] = facets.volumes[vid].faceted_volume * 1e6  # what OpenMC tracks
    if not materials:
        raise InputError("every body is a void: radiation transport needs some material",
                         code="invalid")  # fmt: skip
    _temperatures(comp, facets, materials)
    reflecting = _reflecting(comp, facets)
    entries = libraries(project, study)
    check_coverage(materials, entries)
    sources = [_source(f, mesh, facets, void) for f in _sources(comp)]
    dosimetry = [_dosimetry(f, facets, void) for p in comp.physics
                 if p.type == "radiation_transport" for f in p.features
                 if f.type == "dosimetry_reaction"]  # fmt: skip
    eigen = step.type == "eigenvalue"
    if not sources and not eigen:
        raise InputError("a fixed-source transport needs a source: add a point or volume "
                         "source", code="invalid")  # fmt: skip
    if step.type == "irradiation" and not sources:
        raise InputError("an irradiation needs a source: its history scales the sources' "
                         "strength", code="invalid")  # fmt: skip
    for i, (f, entry) in enumerate(zip(_sources(comp), sources, strict=True)):
        if entry.get("spectrum") == "table":
            entry.update(_table(project, f, workdir, i))
    irradiation = _irradiation(project, study, step, facets) if step.type == "irradiation" else None
    if irradiation and irradiation["removed"]:  # the cooling's geometry: those bodies void
        removed = set(irradiation["removed"])
        irradiation["volumes_cooling"] = {str(vid): ("void" if vid in void or vid in removed
                                                     else f"v{vid}") for vid in given}  # fmt: skip
    power = _si(step.settings.get("power", 0.0))  # W; 0: per source neutron
    if eigen and power < 0:
        raise InputError("the eigenvalue step's power must be zero or above", code="invalid")
    tally, elements = _elements(mesh)
    elements["material"] = _element_materials(comp, mesh, facets, materials, elements["ids"])
    write_exodus(tally, _NoSteps(), workdir / "tally_mesh.e", f"{study.name}: tally mesh")
    np.savez(workdir / "elements.npz", **elements)
    spec = {
        "study": study.name,
        "mode": "eigenvalue" if eigen else "fixed source",
        "power_W": power if eigen else 0.0,
        "particles": int(settings["particles"]),
        "batches": int(settings["batches"]),
        "inactive": int(settings["inactive"]) if eigen else 0,
        "seed": int(settings["seed"]),
        "photon_transport": bool(settings["photon_transport"]),
        "materials": {f"v{vid}": m for vid, m in materials.items()},
        "volumes": {str(vid): ("void" if vid in void else f"v{vid}") for vid in given},
        "sources": sources,
        "displacement_eV": DISPLACEMENT_EV,
        "dosimetry": dosimetry,
        "irradiation": irradiation,
        "libraries": [
            {
                "id": e.id,
                "host": str(e.cross_sections),
                "container": f"{DATA_MOUNT}/{e.id}/{e.cross_sections.name}",
                "checksum": e.checksum,
            }
            for e in entries
        ],  # fmt: skip
        "facets": {k: report[k] for k in ("facet_angle_deg", "triangles", "worst_volume_error")},
        "tally_mesh": "tally_mesh.e",
    }
    if reflecting:  # step 6: as before without
        spec["reflecting"] = reflecting
    (workdir / SPEC).write_text(json.dumps(spec, indent=1), encoding="utf-8")
    shutil.copy2(Path(__file__).with_name(JOB), workdir / JOB)
    shutil.copy2(Path(dagmc.__file__).with_name("dagmc_h5m_job.py"), workdir / "dagmc_h5m_job.py")
    run = workdir / "run.sh"
    # LF endings: the image's sh reads the file as written
    run.write_bytes(f"#!/bin/sh\nset -e\nexec python {JOB} {SPEC}\n".encode())
    return run


def _element_materials(comp, mesh: Mesh, facets, materials: dict, ids) -> np.ndarray:
    """Each element's OpenMC material: the `v<id>` of the DAGMC volume its body is ("" for
    a void). Every body is its own volume and its own material, so a selection of several
    bodies (eight octants of a sphere) is not one material: each mesh block is placed by
    a few of its elements' centroids, voted, each in the faceted volume whose winding
    number holds it (a box test first). Per-atom results (dpa, gas) and activation (each
    voxel's activity per material) read it."""
    del comp  # the blocks' own geometry decides
    boxes = {vid: _bounds(facets, [vid]) for vid in facets.volumes}
    of: dict[int, str] = {}
    rng = np.random.default_rng(0)
    for b in (b for b in mesh.blocks if b.dim == 3):
        corners = mesh.node_coords(b.connectivity[:, :4].ravel()).reshape(-1, 4, 3)
        centroids = corners.mean(axis=1) * M_TO_CM
        picks = centroids[rng.choice(len(centroids), size=min(5, len(centroids)),
                                     replace=False)]  # fmt: skip
        votes: dict[int, int] = {}
        for p in picks:
            for vid, (lo, hi) in boxes.items():
                if (
                    np.all(p >= np.array(lo) - 1e-9)
                    and np.all(p <= np.array(hi) + 1e-9)
                    and (winding(p, facets, vid) > 0.5)
                ):
                    votes[vid] = votes.get(vid, 0) + 1
                    break
        if not votes:
            continue
        vid = max(votes, key=votes.get)
        name = f"v{vid}" if vid in materials else ""
        of.update(dict.fromkeys(b.ids.tolist(), name))
    return np.array([of.get(int(i), "") for i in ids])


def _si(value) -> float:
    return value.to_si() if isinstance(value, Quantity) else float(value)


class _NoSteps:
    steps: list = []
