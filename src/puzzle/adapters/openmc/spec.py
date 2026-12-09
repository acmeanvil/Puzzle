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
SOURCES = ("point_source", "volume_source")
DATA_MOUNT = "/nuclear-data"  # where a container run reads library <id> (`mounts`)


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
    return {
        "label": m.name,
        "density_g_cm3": density.to_si() / 1000.0,
        "basis": c.basis,
        "components": [
            ["element" if is_element(k) else "nuclide", k.strip(), v]
            for k, v in c.normalised().items()
        ],  # fmt: skip
        "enrichment": c.enrichment,
        "enrichment_target": c.enrichment_target,
        "enrichment_type": c.enrichment_type,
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


def _volume_materials(project: Project, comp: Component, facets) -> dict[int, dict]:
    """Each DAGMC volume's composition, by the material assigned to a group it is in."""
    out = {}
    for v in facets.volumes.values():
        given = [a for a in comp.materials if a.selection in v.groups]
        if not given:
            raise InputError(f"body {', '.join(v.groups)} has no material: radiation transport "
                             "needs one on every body", code="incomplete_material")  # fmt: skip
        if len({a.material for a in given}) > 1:
            raise InputError(f"body {', '.join(v.groups)} has two materials assigned "
                             f"({', '.join(a.selection for a in given)})",
                             code="invalid")  # fmt: skip
        out[v.id] = _composition(project, given[0].material, given[0].selection)
    return out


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


def _source(f, mesh: Mesh, facets) -> dict:
    words = f"the {f.type.replace('_', ' ')} on {f.selection}"
    if f.amplitude is not None or f.axes is not None:
        raise InputError(f"{words} takes no amplitude or local axes", code="unsupported")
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
    return {"kind": "volume", "materials": [f"v{i}" for i in ids],
            "box": _bounds(facets, ids), **entry}  # fmt: skip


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
    materials = _volume_materials(project, comp, facets)
    entries = libraries(project, study)
    check_coverage(materials, entries)
    sources = [_source(f, mesh, facets) for f in _sources(comp)]
    eigen = step.type == "eigenvalue"
    if not sources and not eigen:
        raise InputError("a fixed-source transport needs a source: add a point or volume "
                         "source", code="invalid")  # fmt: skip
    power = _si(step.settings.get("power", 0.0))  # W; 0: per source neutron
    if eigen and power < 0:
        raise InputError("the eigenvalue step's power must be zero or above", code="invalid")
    tally, elements = _elements(mesh)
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
        "volumes": {str(vid): f"v{vid}" for vid in materials},
        "sources": sources,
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
    (workdir / SPEC).write_text(json.dumps(spec, indent=1), encoding="utf-8")
    shutil.copy2(Path(__file__).with_name(JOB), workdir / JOB)
    shutil.copy2(Path(dagmc.__file__).with_name("dagmc_h5m_job.py"), workdir / "dagmc_h5m_job.py")
    run = workdir / "run.sh"
    # LF endings: the image's sh reads the file as written
    run.write_bytes(f"#!/bin/sh\nset -e\nexec python {JOB} {SPEC}\n".encode())
    return run


def _si(value) -> float:
    return value.to_si() if isinstance(value, Quantity) else float(value)


class _NoSteps:
    steps: list = []
