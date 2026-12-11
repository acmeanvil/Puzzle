"""A component's geometry as DAGMC facets (ADR 0112 decision 4).

OpenMC tracks particles on a DAGMC model: watertight triangulated surfaces, each shared
face once with a sense for the volume on either side. Puzzle makes it from the B-rep the
mesher assembles (`generate_mesh(..., assembly_to=)`: parts placed, shared faces fragmented
once, physical groups named), surface-meshed here with curvature refinement to a facet
angle, so a curved face's chord error is small (Godiva's sphere: about 1e-4 of its volume
at 1 degree). Each face's triangles point out of its first volume, found by topology: across each
volume's faces, an edge two faces share must run opposite ways on them, and the volume's
signed volume must come out positive (Gmsh's boundary signs were inward for some faces in
step 0, and its isInside unreliable on a sphere). Every volume's faceted
volume is computed (divergence theorem) and set against the B-rep's, and each volume is
checked closed: every edge of its faces belongs to exactly two of its triangles.

The `.h5m` itself is written by MOAB in OpenMC's runtime (`adapters/openmc`), from what
`write` leaves here: `facets.npz` (vertices in cm, each surface's triangles) and
`facets.json` (surfaces' senses, volumes' groups and volumes; named faces' groups, for a
reflective boundary).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

M_TO_CM = 100.0


class FacetError(RuntimeError):
    """Geometry that can't be made into DAGMC facets, said in words."""


@dataclass
class Volume:
    id: int
    groups: list[str]
    brep_volume: float  # m^3
    faceted_volume: float = 0.0  # m^3

    @property
    def error(self) -> float:
        return self.faceted_volume / self.brep_volume - 1.0 if self.brep_volume else 0.0


@dataclass
class Facets:
    vertices: np.ndarray  # (n, 3) m
    surfaces: dict[int, np.ndarray] = field(default_factory=dict)  # id -> (m, 3) vertex rows
    senses: dict[int, tuple[int, int]] = field(default_factory=dict)  # id -> (forward, reverse)
    volumes: dict[int, Volume] = field(default_factory=dict)
    facet_angle: float = 1.0
    surface_groups: dict[int, list[str]] = field(default_factory=dict)  # named faces' groups

    @property
    def triangles(self) -> int:
        return int(sum(len(t) for t in self.surfaces.values()))

    def worst_error(self) -> float:
        return max((abs(v.error) for v in self.volumes.values()), default=0.0)


def facets(folder: Path, facet_angle: float = 1.0) -> Facets:
    """Facets of the assembly in `folder` (assembly.brep, volumes.json), faces refined so
    each triangle turns at most about `facet_angle` degrees along a curved face."""
    import gmsh

    from puzzle.geometry import gmsh_session

    folder = Path(folder)
    assembly = json.loads((folder / "volumes.json").read_text(encoding="utf-8"))
    saved = assembly["volumes"]
    if not saved:
        raise FacetError("the component has no solid volumes to transport through")
    with gmsh_session("dagmc"):
        gmsh.model.occ.importShapes(str(folder / "assembly.brep"))
        gmsh.model.occ.synchronize()
        groups = _match_volumes(saved)
        lo, hi = np.array(gmsh.model.getBoundingBox(-1, -1)).reshape(2, 3)
        size = float(np.linalg.norm(hi - lo))
        gmsh.option.setNumber("Mesh.MeshSizeFromCurvature", max(12, round(360.0 / facet_angle)))
        gmsh.option.setNumber("Mesh.MeshSizeMax", size / 4)
        gmsh.option.setNumber("Mesh.MeshSizeExtendFromBoundary", 1)
        gmsh.model.mesh.generate(2)
        tags, coords, _ = gmsh.model.mesh.getNodes()
        row = {int(t): i for i, t in enumerate(tags)}
        out = Facets(vertices=np.asarray(coords).reshape(-1, 3), facet_angle=facet_angle)
        for tag, names in groups.items():
            brep = gmsh.model.occ.getMass(3, tag)
            out.volumes[tag] = Volume(id=tag, groups=names, brep_volume=brep)
        for _, surface in gmsh.model.getEntities(2):
            up, _ = gmsh.model.getAdjacencies(2, surface)
            owners = [int(v) for v in up if int(v) in out.volumes]
            if not owners:
                continue  # a sheet face no volume holds: not part of the transport geometry
            types, _, nodes = gmsh.model.mesh.getElements(2, surface)
            if not len(types) or int(types[0]) != 2:
                raise FacetError(f"face {surface} didn't mesh into triangles")
            tri = np.vectorize(row.get)(np.asarray(nodes[0]).reshape(-1, 3))
            out.surfaces[surface] = tri
            out.senses[surface] = (owners[0], owners[1] if len(owners) > 1 else 0)
        out.surface_groups = _match_faces(assembly.get("faces", []), set(out.surfaces))
    _orient(out)
    _volumes_and_closure(out)
    return out


def _match_volumes(saved: list[dict]) -> dict[int, list[str]]:
    """Each re-read volume's groups, found by centre of mass and volume together: nested
    bodies (a torus's chamber and its wall, concentric shells) share a centre."""
    import gmsh

    centers = np.array([v["center"] for v in saved])
    volumes = np.array([v["volume"] for v in saved])
    scale = max(float(np.ptp(centers, axis=0).max()) if len(saved) > 1 else 0.0,
                float(volumes.max()) ** (1 / 3))  # fmt: skip
    out: dict[int, list[str]] = {}
    for _, tag in gmsh.model.getEntities(3):
        c = np.array(gmsh.model.occ.getCenterOfMass(3, tag))
        m = gmsh.model.occ.getMass(3, tag)
        near = np.linalg.norm(centers - c, axis=1) <= 1e-6 * scale
        same = np.isclose(volumes, m, rtol=1e-6, atol=0.0)
        found = np.flatnonzero(near & same)
        if len(found) == 0:
            raise FacetError(f"volume {tag} of the re-read assembly matches none the mesher saw")
        out[tag] = saved[int(found[0])]["groups"]
    if len(out) != len(saved):
        raise FacetError(f"{len(saved)} volumes assembled, {len(out)} re-read")
    return out


def _match_faces(saved: list[dict], surfaces: set[int]) -> dict[int, list[str]]:
    """Each re-read face in a named group (ADR 0112 step 6), found by centre of mass and
    area together; faces no volume holds are left out."""
    import gmsh

    if not saved:
        return {}
    centers = np.array([f["center"] for f in saved])
    areas = np.array([f["area"] for f in saved])
    scale = max(float(np.ptp(centers, axis=0).max()) if len(saved) > 1 else 0.0,
                float(areas.max()) ** 0.5)  # fmt: skip
    out: dict[int, list[str]] = {}
    for _, tag in gmsh.model.getEntities(2):
        if tag not in surfaces:
            continue
        c = np.array(gmsh.model.occ.getCenterOfMass(2, tag))
        a = gmsh.model.occ.getMass(2, tag)
        near = np.linalg.norm(centers - c, axis=1) <= 1e-6 * scale
        found = np.flatnonzero(near & np.isclose(areas, a, rtol=1e-6, atol=0.0))
        if len(found):
            out[tag] = saved[int(found[0])]["groups"]
    return out


def _boundary_edges(tri: np.ndarray) -> dict[tuple[int, int], int]:
    """A face's boundary edges (in one of its triangles only): (low, high) -> +1 when its
    triangles run it low to high, else -1."""
    seen: dict[tuple[int, int], int] = {}
    count: dict[tuple[int, int], int] = {}
    for a, b in np.vstack([tri[:, [0, 1]], tri[:, [1, 2]], tri[:, [2, 0]]]):
        key = (int(min(a, b)), int(max(a, b)))
        count[key] = count.get(key, 0) + 1
        seen[key] = 1 if a < b else -1
    return {k: d for k, d in seen.items() if count[k] == 1}


def _signed_volume(vertices: np.ndarray, tri: np.ndarray) -> float:
    a, b, c = (vertices[tri[:, k]] for k in range(3))
    return float(np.einsum("ij,ij->i", a, np.cross(b, c)).sum() / 6.0)


def _orient(out: Facets) -> None:
    """Flip faces so each points out of its forward volume: within a volume, neighbouring
    faces made consistent (a shared edge runs opposite ways), the whole set's sign chosen
    so the volume is positive."""
    edges = {s: _boundary_edges(t) for s, t in out.surfaces.items()}
    outward: dict[tuple[int, int], int] = {}  # (surface, volume) -> +1 as meshed, -1 flipped
    for volume in out.volumes:
        mine = [s for s, sense in out.senses.items() if volume in sense]
        if not mine:
            raise FacetError(f"volume {volume} has no faces")
        by_edge: dict[tuple[int, int], list[int]] = {}
        for s in mine:
            for e in edges[s]:
                by_edge.setdefault(e, []).append(s)
        # Its boundary may be several closed surfaces (a body with a cavity: a torus's wall
        # round its chamber, nested shells): each made consistent on its own, the largest
        # (the outside) enclosing a positive volume, every other (a cavity) a negative one
        sign: dict[int, int] = {}
        shells: list[tuple[list[int], float]] = []
        for first in mine:
            if first in sign:
                continue
            sign[first], queue, shell = 1, [first], [first]
            while queue:
                s = queue.pop()
                for e, d in edges[s].items():
                    for t in by_edge[e]:
                        if t != s and t not in sign:
                            sign[t] = -d * edges[t][e] * sign[s]  # opposite ways once flipped
                            queue.append(t)
                            shell.append(t)
            enclosed = sum(sign[s] * _signed_volume(out.vertices, out.surfaces[s]) for s in shell)
            shells.append((shell, enclosed))
        outside = max(range(len(shells)), key=lambda k: abs(shells[k][1]))
        for k, (shell, enclosed) in enumerate(shells):
            want = 1 if k == outside else -1
            whole = want if enclosed > 0 else -want  # so that whole * enclosed has want's sign
            for s in shell:
                outward[(s, volume)] = sign[s] * whole
    for s, (forward, reverse) in out.senses.items():
        if reverse and outward[(s, reverse)] != -outward[(s, forward)]:
            raise FacetError(f"face {s} points out of both its volumes")
        if outward[(s, forward)] < 0:
            out.surfaces[s] = out.surfaces[s][:, ::-1]


def _volumes_and_closure(out: Facets) -> None:
    """Each volume's faceted volume (signed by sense), and that its facets close it."""
    for volume in out.volumes.values():
        total, edges = 0.0, {}
        for surface, (forward, reverse) in out.senses.items():
            if volume.id not in (forward, reverse):
                continue
            tri = out.surfaces[surface]
            a, b, c = (out.vertices[tri[:, k]] for k in range(3))
            signed = float(np.einsum("ij,ij->i", a, np.cross(b, c)).sum() / 6.0)
            total += signed if volume.id == forward else -signed
            for e in np.vstack([tri[:, [0, 1]], tri[:, [1, 2]], tri[:, [2, 0]]]):
                key = (min(e), max(e))
                edges[key] = edges.get(key, 0) + 1
        open_edges = sum(1 for n in edges.values() if n != 2)
        if open_edges:
            raise FacetError(f"volume {volume.id} ({', '.join(volume.groups) or 'unnamed'}) "
                             f"isn't closed: {open_edges} facet edges not shared by two "
                             f"triangles")  # fmt: skip
        volume.faceted_volume = total


def write(out: Facets, folder: Path) -> dict:
    """facets.npz (cm) and facets.json for MOAB in OpenMC's runtime; returns the report."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    arrays = {f"surface_{s}": t.astype(np.int64) for s, t in out.surfaces.items()}
    np.savez(folder / "facets.npz", vertices=out.vertices * M_TO_CM, **arrays)
    report = {
        "facet_angle_deg": out.facet_angle,
        "triangles": out.triangles,
        "surfaces": {str(s): list(sense) for s, sense in out.senses.items()},
        "volumes": [
            {
                "id": v.id,
                "groups": v.groups,
                "brep_m3": v.brep_volume,
                "faceted_m3": v.faceted_volume,
                "error": v.error,
            }
            for v in out.volumes.values()
        ],  # fmt: skip
        "worst_volume_error": out.worst_error(),
    }
    if out.surface_groups:
        report["surface_groups"] = {str(s): g for s, g in out.surface_groups.items()}
    (folder / "facets.json").write_text(json.dumps(report, indent=1), encoding="utf-8")
    return report


def build_h5m(folder: Path, materials: dict[int, str], runner=None, check: bool = True,
              volumes: int = 0, say=None, reflecting=()) -> dict:  # fmt: skip
    """dagmc.h5m in `folder` (beside facets.npz/json), written by MOAB in OpenMC's runtime;
    `check`: DAGMC's watertightness check; `volumes`: OpenMC's own estimate of each cell's
    volume from that many points; `reflecting`: surfaces made mirrors. Returns the job's
    result; FacetError if not watertight."""
    import shutil

    from puzzle.nuclear_data import process

    folder = Path(folder)
    job = folder / "dagmc_h5m_job.py"
    shutil.copy2(Path(__file__).with_name("dagmc_h5m_job.py"), job)
    run = runner or process.runner()
    args = [run.path(folder, folder), "--materials",
            json.dumps({str(k): v for k, v in materials.items()})]  # fmt: skip
    if check:
        args.append("--check")
    if volumes:
        args += ["--volumes", str(volumes)]
    if reflecting:
        args += ["--reflecting", json.dumps([int(s) for s in reflecting])]
    result = process.run_script(run, job, args, folder, say)
    if check and result.get("watertight") is False:
        raise FacetError(f"DAGMC finds the geometry leaky: {result.get('check')}")
    return result
