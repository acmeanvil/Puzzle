"""Turn a component and its mesh recipe into a Gmsh mesh with named groups.

Steps:
1. Import each part's geometry and describe it on its own (the reference names).
2. Import all parts into one model and place them (rotation, then translation).
3. Fragment the touching bodies of each part (`Geometry.share_faces`: a STEP file
   gives every body its own faces, so they would be meshed apart), then the parts
   joined by conformal bonded contacts, so they share faces and nodes (ADR 0005).
   Nonconformal parts stay separate.
4. Find every named entity again by its signature (a face a fragment split, by its
   pieces) and build physical groups: one per part (its bodies) and one per named
   selection, "Part/Selection".
5. Mesh with the recipe's sizes and element order; save `mesh.msh`.
"""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path

import gmsh
import numpy as np

from puzzle.errors import PuzzleError
from puzzle.geometry.meshfile import is_mesh_file
from puzzle.geometry.model import (
    ENTITY_DIM,
    describe,
    import_step,
    load_facets,
    load_shapes,
    match,
    place,
    rotation_matrix,
)
from puzzle.geometry.session import gmsh_session
from puzzle.mesh import revolved
from puzzle.mesh.mesh import ELEMENT_NAMES, CellBlock, Group, Mesh
from puzzle.model.schema import (
    Component,
    Geometry,
    MeshRecipe,
    NamedSelection,
    Project,
)

MESH_FILE = "mesh.msh"


class MeshError(PuzzleError, RuntimeError):
    code = "mesh_failed"


@dataclass
class MeshResult:
    mesh: Mesh
    path: Path
    min_quality: (
        float  # smallest scaled Jacobian over the volume elements (1 = ideal, <= 0 = inverted)
    )
    warnings: list[str] = field(default_factory=list)
    # Gmsh entity (dim, tag) -> (part, geometry entity name): what a pick in the view
    # names. History geometry gives its persistent names (Plate/+x), others face-N.
    names: dict[tuple[int, int], tuple[str, str]] = field(default_factory=dict)
    # Each body's bounding faces, (3, tag) -> [(2, tag), ...]: a body is shown, and
    # picked, through its surface.
    boundaries: dict[tuple[int, int], list[tuple[int, int]]] = field(default_factory=dict)
    # Each geometric vertex's position, (0, tag) -> (x, y, z): for picking points.
    vertices: dict[tuple[int, int], tuple[float, float, float]] = field(default_factory=dict)
    # (part, entity, name) -> [kind, measure, x, y, z]: anchors for new selections (G3).
    anchors: dict[tuple[str, str, str], list] = field(default_factory=dict)
    # Part -> its geometry's selections as resolved (`naming.SelectionReport.to_dict`):
    # kept, re-found, by rule, or detached with ranked candidates.
    selections: dict[str, list[dict]] = field(default_factory=dict)
    # ADR 0019: histograms of the volume elements' quality and the worst elements.
    quality: dict = field(default_factory=dict)
    # Each volume element's shape quality (ids, values), for colouring the mesh by it.
    element_quality: tuple = field(default_factory=tuple)
    # The edges' nodes before meshing (ADR 0019 edge seeds), (n, 3) in m.
    seeds: np.ndarray | None = None
    # Each body's possible method (ADR 0019): (3, tag) -> (method, why).
    methods: dict = field(default_factory=dict)


def generate_mesh(
    project: Project,
    component_id,
    root: Path,
    out_dir: Path,
    *,
    verbose: bool = False,
    preview: bool = False,
    seeds: bool = False,
    assembly_to: Path | None = None,
) -> MeshResult:
    """Mesh a component. Geometry sources resolve relative to the project `root`.

    `preview`: a quick, coarse first-order surface mesh only (no volume), for showing
    and picking the geometry before it is meshed for real.
    `assembly_to`: no mesh; the component as assembled for meshing (parts placed, shared
    faces fragmented once, named) written to that folder as `assembly.brep`, with
    `volumes.json` (each volume's tag, groups, centre of mass and volume), for a solver
    that tracks on the geometry itself (ADR 0112: OpenMC's DAGMC).
    """
    comp = project.get(component_id, Component)
    recipe = project.get(comp.mesh, MeshRecipe)
    planar = comp.dimension != "3d"  # ADR 0048: faces in the XY plane, meshed in 2D
    if planar and recipe.mesher == "netgen":
        raise MeshError("2D models are meshed with Gmsh (Netgen's 2D is not wired in)")
    if recipe.mesher == "netgen" and recipe.element_shape == "hexahedra":
        raise MeshError(
            "Netgen meshes tetrahedra (and boundary-layer prisms); use Gmsh for hexahedra"
        )
    hexes = recipe.element_shape == "hexahedra" and not planar  # 2D: quadrilaterals

    geometries = {p.name: project.get(p.geometry, Geometry) for p in comp.parts}
    warnings: list[str] = []
    out_dir.mkdir(parents=True, exist_ok=True)
    sources = {name: _source(project, g, root, out_dir, warnings) for name, g in geometries.items()}
    # History selections name faces persistently; the mesher works with face-N names.
    geometries = {name: g for name, (g, _, _, _) in sources.items()}
    paths = {name: path for name, (_, path, _, _) in sources.items()}
    persistent = {name: back for name, (_, _, back, _) in sources.items()}
    reports = {name: [r.to_dict() for r in rs] for name, (_, _, _, rs) in sources.items()}
    faceted = [p for p in comp.parts if is_mesh_file(paths[p.name])]
    if faceted and (len(comp.parts) > 1 or any(faceted[0].translation) or any(faceted[0].rotation)):
        raise MeshError(
            "a faceted (STL/OBJ/3MF) part must be its component's only part, unplaced, for now"
        )
    references = {
        name: import_step(path, geometries[name].source_unit, geometries[name].facet_angle)
        for name, path in paths.items()
    }

    with gmsh_session("mesh", verbose=verbose):
        found: dict[str, dict[str, tuple[int, int]]] = {}
        if faceted:  # triangles grouped into faces by Gmsh; named as import_step named them
            part, geo = faceted[0], geometries[faceted[0].name]
            volume, groups = load_facets(
                paths[part.name], out_dir, geo.source_unit, geo.facet_angle, reparametrize=True
            )
            # A user's face may be several patches Gmsh can re-mesh: names map to lists.
            found[part.name] = {"body-1": volume} | {
                f"face-{i}": [(2, t) for t in tags] for i, tags in groups.items()
            }
        volumes: dict[str, list[tuple[int, int]]] = {}
        sides: dict[str, set[str]] = {}  # "part/selection" -> its bodies, in many-body parts
        # ADR 0077: modelled bolts and nuts as bodies of revolution, part -> its profile
        swept = _revolved_parts(project, comp, recipe, planar, warnings)
        profiles: dict[str, tuple] = {}  # part -> (core radius, placement)
        # A hexahedral recipe's bodies that can't take hexahedra get tetrahedra; the two
        # kinds never share a face (no face mesh is both), so they are joined apart and
        # tied where they touch (`_mixed_ties`). (part, body) -> whether it takes hexes.
        kind_of: dict[tuple[str, str], bool] = {}
        hexable: set[tuple[int, int]] = set()  # the volumes that take them, as tagged now
        joins: list[set[str]] = []  # parts whose bodies would have been joined
        for part in comp.parts if not faceted else []:
            if part.name in swept:  # built from its step's arguments, named locally
                kind, args = swept[part.name]
                at = {"translation": part.translation, "rotation": part.rotation}
                volumes[part.name] = revolved.build(kind, args, recipe.bolt_sectors, **at)
                core = revolved.core_radius(kind, args)
                profiles[part.name] = (core, at)
                found[part.name] = revolved.names(references[part.name], volumes[part.name],
                                                  core, **at)  # fmt: skip
                continue
            before = set(gmsh.model.getEntities())
            load_shapes(paths[part.name])
            new = sorted(set(gmsh.model.getEntities()) - before)
            top = max((d for d, _ in new), default=3)  # a solid, a sheet, or lines (beams)
            volumes[part.name] = [e for e in new if e[0] == top]
            if planar and top != 2:
                raise MeshError(
                    f"part '{part.name}': a {comp.dimension} component's parts are faces in "
                    "the XY plane (a sketch's face or a sheet), not "
                    + ("solids" if top == 3 else "lines")
                )
            joined = top == 3 or planar  # 2D regions share their edges, as bodies faces
            kinds = None
            if hexes and top == 3:
                kinds = _kinds(part.name, references[part.name], volumes[part.name], kind_of)
            if joined and len(volumes[part.name]) > 1:
                geo, ref = geometries[part.name], references[part.name]
                sides.update(_contact_bodies(comp, part.name, geo, ref, volumes[part.name]))
                if geometries[part.name].share_faces:
                    volumes[part.name] = _share_faces(part.name, volumes[part.name], top, kinds)
                    if kinds and len(set(kinds)) > 1:
                        joins.append({part.name})
                else:  # meshed apart, but bodies a bonded contact joins share their faces
                    _join_bonded(comp, part.name, volumes[part.name], sides, top)
            if kinds:
                hexable |= {v for v, k in zip(volumes[part.name], kinds, strict=True) if k}
            place(volumes[part.name], part.translation, part.rotation)
        if comp.cracks:  # ADR 0111: each crack's face into its part, before joins and names
            from puzzle.mesh import cracks

            if faceted:
                raise MeshError("a crack goes in a solid part, not a faceted one",
                                code="unsupported")  # fmt: skip
            cracks.check(comp, planar, hexes, recipe.mesher, swept)
            gmsh.model.occ.synchronize()
            cracks.insert(comp, volumes)
        if not faceted:
            gmsh.model.occ.synchronize()
            mixed = _fragment_conformal(comp, volumes, hexable if hexes else None)
            if mixed:
                joins.append(mixed)
        if planar:
            _check_plane(comp)

        for part in comp.parts if not faceted else []:
            if part.name in swept:
                ref = references[part.name]
                missing = [e.name for e in ref.of_dim(3) if e.name not in found[part.name]]
                if missing:
                    raise MeshError(f"part '{part.name}': bodies {missing} were lost while "
                                    "revolving it")  # fmt: skip
                continue
            ref = references[part.name]
            top = _top_dim(ref)
            all_volumes = gmsh.model.getEntities(top)
            placement = {
                "translation": part.translation,
                "rotation": part.rotation,
                "tol": 1e-5 * ref.size,
            }
            bodies = match(ref.of_dim(top), all_volumes, **placement)
            missing = [e.name for e in ref.of_dim(top) if e.name not in bodies]
            if missing:
                raise MeshError(f"part '{part.name}': bodies {missing} were lost while placing it")
            # Faces, edges and vertices only among the part's own bodies' boundaries: two
            # parts can have identical faces in the same place (two halves touching).
            closure = _closure(list(bodies.values()))
            found[part.name] = match(ref.entities, closure, **placement)
            _pieces(ref.entities, closure, found[part.name], volumes=list(bodies.values()),
                    **placement)  # fmt: skip

        blocked: list[tuple[int, int]] = []  # ADR 0072 section 5: bodies of revolution
        revolving: list[tuple[int, int]] = []  # ... with cones and tori: profiles revolved
        if hexes and not faceted:
            blocked, revolving = _block_revolutions(comp, references, found, swept, warnings,
                                                    recipe)  # fmt: skip
        _physical_groups(comp, geometries, references, found, warnings)
        crack_faces = {}
        if comp.cracks:  # ADR 0111: the faces again, their fronts as groups
            from puzzle.mesh import cracks

            crack_faces = cracks.find(comp)
        hex_volumes, tet_volumes = [], []
        if hexes and not faceted and any(k is False for k in kind_of.values()):
            hex_volumes, tet_volumes = _by_kind(found, kind_of)
            size = max(r.size for r in references.values())
            _mixed_ties(joins, found, kind_of, 1e-6 * size + 1e-9, warnings)
        names = {
            entity: (part, persistent[part].get(name, name))
            for part, entities in found.items()
            for name, hit in entities.items()
            for entity in (hit if isinstance(hit, list) else [hit])
        }
        boundaries = {
            v: sorted(set(gmsh.model.getBoundary([v], combined=False, oriented=False)))
            for v in gmsh.model.getEntities(3)
        }
        vertices = {
            (0, t): tuple(gmsh.model.getValue(0, t, [])) for _, t in gmsh.model.getEntities(0)
        }
        anchors = _anchors(references, persistent)
        methods = {v: _method(faces, v) for v, faces in boundaries.items()}
        if assembly_to is not None:
            _write_assembly(Path(assembly_to))
            empty = Mesh(node_ids=np.empty(0, np.int64), coords=np.empty((0, 3)))
            return MeshResult(mesh=empty, path=out_dir, min_quality=1.0, warnings=warnings,
                              names=names, boundaries=boundaries)  # fmt: skip
        if preview:
            size = max(r.size for r in references.values()) / 40
            gmsh.option.setNumber("Mesh.MeshSizeMax", size)
            gmsh.option.setNumber("Mesh.MeshSizeFromCurvature", 8)
            _sweep_profiles(profiles, volumes)
            gmsh.model.mesh.generate(2)
            mesh = _extract()
            return MeshResult(
                mesh=mesh,
                path=out_dir,
                min_quality=1.0,
                warnings=warnings,
                names=names,
                boundaries=boundaries,
                vertices=vertices,
                anchors=anchors,
                selections=reports,
                methods=methods,
            )
        if seeds:  # the edges only, with the recipe's sizes: where their nodes will fall
            _sizes(recipe, comp, found, warnings, project, root, crack_faces)
            if _all_quads(recipe, comp):  # as meshed: twice the size, each edge split
                factor = gmsh.option.getNumber("Mesh.MeshSizeFactor")
                gmsh.option.setNumber("Mesh.MeshSizeFactor", 2 * factor)
            gmsh.model.mesh.generate(1)
            if _all_quads(recipe, comp):
                gmsh.model.mesh.refine()
            _ids, coords, _ = gmsh.model.mesh.getNodes(1, -1, includeBoundary=True)
            return MeshResult(
                mesh=Mesh(node_ids=np.zeros(0, dtype=np.int64), coords=np.zeros((0, 3))),
                path=out_dir,
                min_quality=1.0,
                warnings=warnings,
                names=names,
                seeds=np.unique(np.asarray(coords).reshape(-1, 3), axis=0),
            )
        if recipe.mesher == "netgen" and comp.repeats():
            raise MeshError("cyclic and periodic symmetry need matching meshes on their cut "
                            "faces: mesh it with Gmsh")  # fmt: skip
        if recipe.mesher == "netgen":  # Netgen meshes; Gmsh raises the order after
            from puzzle.mesh.netgen_mesher import mesh_with_netgen

            _options(recipe)
            mesh_with_netgen(
                recipe,
                out_dir,
                *_netgen_controls(recipe),
                size_file=_netgen_size_file(recipe, out_dir, project, root),
            )
        elif planar:  # ADR 0048: triangles, or quadrilaterals for "hexahedra"
            _sizes(recipe, comp, found, warnings, project, root)
            if recipe.element_shape == "hexahedra":
                gmsh.option.setNumber("Mesh.RecombineAll", 1)
                gmsh.option.setNumber("Mesh.SecondOrderIncomplete", 1)  # 8-node quads
            if _all_quads(recipe, comp):
                # Recombining alone left a quarter triangles on a thread profile; split
                # every element into quadrilaterals after meshing at twice the size, which
                # kept the worst quality (0.64 SICN) where Gmsh's quad algorithms lost it.
                factor = gmsh.option.getNumber("Mesh.MeshSizeFactor")
                gmsh.option.setNumber("Mesh.MeshSizeFactor", 2 * factor)
                gmsh.option.setNumber("Mesh.SubdivisionAlgorithm", 1)
            _periodic(comp)
            gmsh.model.mesh.generate(2)
            if _all_quads(recipe, comp):
                types, _, _ = gmsh.model.mesh.getElements(2)
                if any(gmsh.model.mesh.getElementProperties(t)[3] != 4 for t in types):
                    raise MeshError("some faces could not be meshed with quadrilaterals only; "
                                    "choose mixed quadrilaterals")  # fmt: skip
        else:
            _sizes(recipe, comp, found, warnings, project, root, crack_faces)
            _sweep_profiles(profiles, volumes)
            if recipe.element_shape == "hexahedra" and (tet_volumes or revolving):
                # Mixed: the bodies that take hexes structured and recombined, the rest
                # tetrahedra (their faces left triangles), tied where they touch; revolved
                # profiles are swept by their own layers.
                if not hex_volumes:
                    hex_volumes = _by_kind(found, kind_of)[0]
                plain = [v for v in hex_volumes if v not in set(blocked) | set(revolving)]
                if plain:
                    gmsh.model.mesh.setTransfiniteAutomatic(plain)
                if blocked:
                    from puzzle.mesh import blocks

                    gmsh.model.mesh.setTransfiniteAutomatic(blocked, cornerAngle=blocks.CORNER)
                gmsh.option.setNumber("Mesh.MeshSizeFromCurvature", 0)
            elif recipe.element_shape == "hexahedra":
                # Structured hexes: every block-like volume gets a transfinite mesh, recombined.
                gmsh.model.mesh.setTransfiniteAutomatic()
                if blocked:  # the butterfly's 135° corners count as corners there
                    from puzzle.mesh import blocks

                    gmsh.model.mesh.setTransfiniteAutomatic(blocked, cornerAngle=blocks.CORNER)
                gmsh.option.setNumber("Mesh.RecombineAll", 1)
                gmsh.option.setNumber("Mesh.MeshSizeFromCurvature", 0)
            _periodic(comp)
            gmsh.model.mesh.generate(3)
            if recipe.element_shape == "hexahedra":
                for v in hex_volumes or [(3, -1)]:  # -1: every volume
                    types, _, _ = gmsh.model.mesh.getElements(3, v[1])
                    allowed = {5, 6} if v in set(revolving) else {5}  # prisms on the axis
                    if any(t not in allowed for t in types):
                        raise MeshError(
                            "some volumes could not be meshed with hexahedra (not block-like)"
                        )
        if recipe.element_order > 1:
            # Curved second-order elements can fold where midside nodes snap onto tight
            # curves (fillets, small holes); Gmsh's optimiser untangles them.
            gmsh.option.setNumber("Mesh.HighOrderOptimize", HIGH_ORDER[recipe.high_order_optimise])
        wedges = 6 in gmsh.model.mesh.getElementTypes(3)  # Gmsh's 6-node prism
        if (profiles or revolving) and not (wedges or recipe.hexahedron_nodes == 20):
            # swept into bricks alone (the press fit's quarter shaft and ring): the
            # recipe's 27-node bricks, as for transfinite blocks
            gmsh.option.setNumber("Mesh.SecondOrderIncomplete", 0)
        elif profiles or revolving:  # 20-node hexahedra, 15-node prisms (C3D20, C3D15)
            if revolving and recipe.element_order > 1 and recipe.hexahedron_nodes == 27:
                warnings.append("bodies of revolution with cones or tori have prisms on "
                                "their axis: 20-node hexahedra and 15-node prisms throughout, "
                                "not 27-node hexahedra")  # fmt: skip
            gmsh.option.setNumber("Mesh.SecondOrderIncomplete", 1)
        elif hexes and recipe.element_order > 1:  # serendipity (20) or Lagrange (27) bricks
            gmsh.option.setNumber("Mesh.SecondOrderIncomplete",
                                  1 if recipe.hexahedron_nodes == 20 else 0)  # fmt: skip
        gmsh.model.mesh.setOrder(recipe.element_order)
        dim = 2 if planar else 3
        min_quality = _min_quality(dim)
        if min_quality <= 0 and recipe.element_order > 1:
            # A curved element the optimiser couldn't untangle (a hole's wall on Apple
            # Silicon's Gmsh): straight-sided second order instead of no mesh at all.
            where = _where(mesh_quality(dim)[0])
            gmsh.model.mesh.setOrder(1)
            gmsh.option.setNumber("Mesh.SecondOrderLinear", 1)
            try:
                gmsh.model.mesh.setOrder(recipe.element_order)
            finally:
                gmsh.option.setNumber("Mesh.SecondOrderLinear", 0)
            min_quality = _min_quality(dim)
            if min_quality > 0:
                warnings.append(
                    f"curved second-order elements folded near {where}, so the elements' "
                    "sides are straight; refine near curved faces to keep them curved"
                )
        quality, element_quality = mesh_quality(dim)
        if min_quality <= 0:
            raise MeshError(
                "the mesh has inverted elements (the worst near "
                f"{_where(quality)}); refine it or simplify the geometry"
            )
        floor = recipe.quality_floor
        shape = quality.get("measures", {}).get("shape", {}).get("min", 1.0)
        if floor is not None and shape < floor:
            raise MeshError(
                f"the worst element's shape quality is {shape:.3g}, below the "
                f"recipe's floor {floor:g}, near {_where(quality)}; refine there",
                code="invalid",
            )

        _part_contacts(comp, found, sides, 1 if planar else 2, warnings)
        if crack_faces:  # ADR 0111: each crack's lips their own nodes
            from puzzle.mesh import cracks

            cracks.split(comp, crack_faces, warnings)
        path = out_dir / MESH_FILE
        (out_dir / "quality.json").write_text(json.dumps(quality), encoding="utf-8")
        if planar:
            _counter_clockwise()
        gmsh.option.setNumber("Mesh.SaveAll", 0)
        gmsh.write(str(path))
        mesh = _extract()
        mesh.planar = planar
        mesh.axisymmetric = comp.dimension == "2d_axisymmetric"
        if planar:  # exactly in the plane: CalculiX refuses 1e-18 m of round-off
            mesh.coords[:, 2] = 0.0

    return MeshResult(
        mesh=mesh,
        path=path,
        min_quality=min_quality,
        warnings=warnings,
        names=names,
        boundaries=boundaries,
        vertices=vertices,
        anchors=anchors,
        selections=reports,
        quality=quality,
        element_quality=element_quality,
    )


def _write_assembly(folder: Path) -> None:
    """The Gmsh model as it stands (assembled, fragmented, grouped): its B-rep, and each
    volume's physical groups, centre of mass and volume (m), to find it again by position
    in the B-rep re-read (tags may differ); each grouped face's likewise, by its area."""
    import json

    folder.mkdir(parents=True, exist_ok=True)
    gmsh.write(str(folder / "assembly.brep"))
    volumes = []
    for dim, tag in gmsh.model.getEntities(3):
        groups = [gmsh.model.getPhysicalName(3, g)
                  for g in gmsh.model.getPhysicalGroupsForEntity(dim, tag)]  # fmt: skip
        volumes.append({"tag": tag, "groups": sorted(g for g in groups if g),
                        "center": list(gmsh.model.occ.getCenterOfMass(dim, tag)),
                        "volume": gmsh.model.occ.getMass(dim, tag)})  # fmt: skip
    # faces in a named group (a reflective boundary's, ADR 0112 step 6): found again the same way
    faces = []
    for dim, tag in gmsh.model.getEntities(2):
        groups = [gmsh.model.getPhysicalName(2, g)
                  for g in gmsh.model.getPhysicalGroupsForEntity(dim, tag)]  # fmt: skip
        if any(groups):
            faces.append({"tag": tag, "groups": sorted(g for g in groups if g),
                          "center": list(gmsh.model.occ.getCenterOfMass(dim, tag)),
                          "area": gmsh.model.occ.getMass(dim, tag)})  # fmt: skip
    text = json.dumps({"units": "m", "volumes": volumes, "faces": faces}, indent=1)
    (folder / "volumes.json").write_text(text, encoding="utf-8")


def _anchors(references, persistent) -> dict[tuple[str, str, str], list]:
    """(part, entity, name) -> where that entity is in its geometry's own frame ([kind, measure,
    x, y, z], as `naming.anchor` gives it): what a new selection stores for its picks.
    A name on several file entities (a split face) gets their sum and weighted centre."""
    from puzzle.geometry.model import DIM_PREFIX
    from puzzle.geometry.naming import coarse_kind

    # Names are unique per entity type only: a seam edge is named by its one face.
    out: dict[tuple[str, str, str], list] = {}
    for part, ref in references.items():
        back = persistent.get(part, {})
        for e in ref.entities:
            key = (part, DIM_PREFIX[e.dim], back.get(e.name, e.name))
            kind = coarse_kind(e.dim, e.kind)
            weight = e.measure if e.measure > 0 else 1.0
            have = out.get(key)
            if have is None:
                out[key] = [kind, e.measure, *(weight * c for c in e.center), weight]
            else:
                have[0] = have[0] if have[0] == kind else "Mixed"
                have[1] += e.measure
                for i in range(3):
                    have[2 + i] += weight * e.center[i]
                have[5] += weight
    return {k: [v[0], v[1], *(c / v[5] for c in v[2:5])] for k, v in out.items()}


def _source(project: Project, geo: Geometry, root: Path, out_dir: Path, warnings: list[str]):
    """The geometry's file, the geometry with selections in the file's names (face-N),
    the file names' persistent names, and how each selection resolved (G3, see
    `naming.resolve_geometry`). Faceted files have no exact shape and keep their names."""
    if not geo.history and is_mesh_file(geo.source):
        return geo, root / geo.source, {}, []
    from puzzle.geometry.naming import resolve_geometry

    done = resolve_geometry(project, geo, root, out_dir)
    selections = []
    for sel, report in zip(geo.selections, done.reports, strict=True):
        for m in report.detached:
            near = f"; nearest: {m.candidates[0][0]}" if m.candidates else ""
            warnings.append(f"selection '{sel.name}': '{m.name}' is detached{near}")
        members = [f for n in report.resolved for f in done.files[sel.entity].get(n, [])]
        selections.append(sel.model_copy(update={"members": members}))
    geo = geo.model_copy(update={"selections": selections})
    return geo, done.path, done.back, done.reports


def _revolved_parts(project, comp, recipe, planar: bool, warnings) -> dict[str, tuple]:
    """The parts meshed as bodies of revolution (ADR 0077, `mesh.revolved`): one bolt or
    nut step each, unless the recipe turns it off, meshes with Netgen or hexahedra, or
    the model is 2D. A part in a conformal (shared-node) contact keeps its tetrahedra:
    its swept faces could not share nodes with a tetrahedral neighbour."""
    if not recipe.revolved_bolts or planar or recipe.mesher != "gmsh":
        return {}
    if recipe.element_shape != "tetrahedra":
        return {}
    joined = {sel.split("/", 1)[0] for c in comp.contacts if c.effective_meshing == "conformal"
              for sel in (c.source, c.target or "")}  # fmt: skip
    out = {}
    for part in comp.parts:
        spec = revolved.step_of(project, project.get(part.geometry, Geometry))
        if spec is None:
            continue
        if part.name in joined:
            warnings.append(f"part '{part.name}': a conformal contact joins it, so it is "
                            "meshed with tetrahedra, not revolved")  # fmt: skip
            continue
        out[part.name] = spec
    return out


def _sweep_profiles(profiles: dict[str, tuple], volumes) -> None:
    """The revolved parts' profiles: recombined, a bolt's core strip structured."""
    for part, (core, at) in profiles.items():
        revolved.prepare(volumes[part], core, **at)


def _block_revolutions(comp, references, found, swept, warnings, recipe=None):
    """A hexahedral recipe's bodies of revolution cut into blocks (`mesh/blocks.py`):
    each solid that isn't block-like, is a body of revolution and shares no face with
    another body. Its name then maps to its blocks; the faces and edges the cuts split
    are re-found by their pieces, and its points by where they are. One with cones,
    tori or spheres among its faces has its profile revolved instead (`blocks.revolve`,
    hexahedra and prisms on the axis). Returns (the blocks, for their transfinite
    corners; the revolved volumes, swept by their layers); a body that can't be blocked
    is left (and said)."""
    from types import SimpleNamespace

    from puzzle.mesh import blocks

    out: list[tuple[int, int]] = []
    revolved_out: list[tuple[int, int]] = []
    sectors = recipe.bolt_sectors if recipe is not None else 24
    size = recipe.global_size.to_si() if recipe is not None and recipe.global_size else None
    deferred: set[tuple[str, str]] = set()  # block-like bodies, transfinite unless
    for second in (False, True):  # ... something is swept (then prisms are swept too)
        if second and not (deferred and revolved_out):
            break
        for part in comp.parts:
            if part.name in swept or part.name not in found:
                continue
            ref = references[part.name]
            names = found[part.name]
            bodies = {
                n: hit for n, hit in names.items() if not isinstance(hit, list) and hit[0] == 3
            }
            for name, (_d, tag) in bodies.items():
                faces = gmsh.model.getBoundary([(3, tag)], oriented=False, combined=False)
                if second and (part.name, name) not in deferred:
                    continue
                if not second and _method(faces)[0] == "hexahedra":
                    deferred.add((part.name, name))
                    continue
                shared = any(len(gmsh.model.getAdjacencies(2, f)[0]) > 1 for _d2, f in faces)
                general = prism = arc = None
                split = False
                if second:  # Gmsh gives a swept body's extrusion to another body's face
                    # lying where its side is (the press fit's bore in its shaft's side):
                    # a transfinite block there fails, so a block that is a prism is swept
                    prism = None if shared else blocks.extrusion(tag)
                    if prism is None or prism.why:
                        continue
                    rev = SimpleNamespace(why="a prism, swept")  # not cut as a revolution
                else:
                    rev = blocks.revolution(tag)
                if not second and rev.why and not shared:
                    general = blocks.meridian(tag)
                    general = None if general.why else general
                if not second and rev.why and not shared and general is None:  # a prism
                    prism = blocks.extrusion(tag)  # swept (`blocks.sweep`)
                    prism = None if prism.why else prism
                if not second and rev.why and not shared and general is None and prism is None:
                    arc = blocks.bend(tag)  # swept round an arc (`blocks.bend_sweep`)
                    arc = None if arc.why else arc
                    split = arc is None and not blocks.decomposes(tag)  # blocks once cut
                if (rev.why and general is None and prism is None and arc is None
                        and not split) or shared:  # fmt: skip
                    why = rev.why or "it shares a face with another body"
                    warnings.append(f"{part.name}/{name}: not cut into hexahedral blocks ({why})")
                    continue
                before = set(_closure([(3, tag)]))
                points = {
                    n: tuple(gmsh.model.getValue(0, hit[1], []))
                    for n, hit in names.items()
                    if not isinstance(hit, list) and hit in before and hit[0] == 0
                }
                # A copy of the body, its faces and edges in the same order as its own: what
                # the cuts split is re-found as the pieces lying on the copy's (removed after).
                ghost = gmsh.model.occ.copy([(3, tag)])
                gmsh.model.occ.synchronize()
                twins = dict(zip(_ordered(tag), _ordered(ghost[0][1]), strict=True))
                named = {
                    n: twins[hit]
                    for n, hit in names.items()
                    if not isinstance(hit, list) and hit in twins and hit[0] in (1, 2)
                }
                if general is not None:
                    around = sectors
                    if size:  # elements about as long round the rim as the recipe's size
                        around = max(around, math.ceil(2 * math.pi * general.radii[0] / size))
                    try:
                        pieces, profile = blocks.revolve(tag, general, around)
                    except Exception as exc:  # noqa: BLE001 - OCC's message, said
                        raise MeshError(
                            f"part '{part.name}': its body of revolution {name} could "
                            f"not be revolved from its profile ({exc})"
                        ) from None
                    blocks.prepare(profile, general)
                    new = [(3, v) for v in pieces]
                    revolved_out += new
                elif prism is not None or arc is not None:
                    if prism is not None:
                        pieces, profile = blocks.sweep(tag, prism, size)
                    else:
                        pieces, profile = blocks.bend_sweep(tag, arc, size)
                    for f in profile:  # quadrilaterals: an even count on every edge, or
                        # recombining leaves a triangle (a prism through the sweep)
                        gmsh.model.mesh.setRecombine(2, f)
                        gmsh.model.mesh.setAlgorithm(2, f, 8)  # frontal-Delaunay for quads
                        for _d1, c in gmsh.model.getBoundary([(2, f)], oriented=False):
                            length = gmsh.model.occ.getMass(1, abs(c))
                            step = size or length / 8
                            n = max(2, 2 * math.ceil(length / step / 2))
                            gmsh.model.mesh.setTransfiniteCurve(abs(c), n + 1)
                    new = [(3, v) for v in pieces]
                    revolved_out += new
                elif split:
                    new = [(3, v) for v in blocks.decompose(tag)]
                    out += new
                else:
                    pieces = blocks.cut(tag, rev)
                    odd = blocks.odd_blocks(pieces)
                    if odd:
                        raise MeshError(f"part '{part.name}': its body of revolution {name} "
                                        "didn't cut into hexahedral blocks; mesh it with "
                                        "tetrahedra")  # fmt: skip
                    new = [(3, v) for v in pieces]
                    out += new
                stale = [
                    n
                    for n, hit in names.items()
                    if any(dt in before for dt in (hit if isinstance(hit, list) else [hit]))
                ]
                for n in stale:
                    del names[n]
                names[name] = new
                # what was on the body's surface is among its outer faces only (the cuts'
                # faces inside are new), and their edges and points
                outer = [(2, f) for _d2, f in gmsh.model.getBoundary(new, oriented=False)]
                closure = sorted(set(new) | set(_closure(outer)))
                for n, xyz in points.items():  # a vertex: the new one at its place
                    near = min(((d, t) for d, t in closure if d == 0),
                               key=lambda dt: np.linalg.norm(np.subtract(
                                   gmsh.model.getValue(0, dt[1], []), xyz)))  # fmt: skip
                    names[n] = near
                tol = 1e-6 * ref.size + 1e-9
                for n, twin in named.items():  # the new faces and edges lying on the old one
                    on = [dt for dt in closure if dt[0] == twin[0] and _lies_on(dt, twin, tol)]
                    if on:
                        names[n] = on if len(on) > 1 else on[0]
                gmsh.model.occ.remove(ghost, recursive=True)
                gmsh.model.occ.synchronize()
                lost = [n for n in stale if n not in names]
                if lost:
                    warnings.append(f"{part.name}: {', '.join(lost)} lost when {name} was cut "
                                    "into hexahedral blocks")  # fmt: skip
    return out, revolved_out


def _ordered(volume: int) -> list[tuple[int, int]]:
    """A volume's faces, then their edges, in Gmsh's boundary order (a copy's come in
    the same order, so they pair up)."""
    faces = list(gmsh.model.getBoundary([(3, volume)], combined=False, oriented=False))
    edges: list[tuple[int, int]] = []
    for f in faces:
        for e in gmsh.model.getBoundary([f], combined=False, oriented=False):
            if e not in edges:
                edges.append(e)
    return faces + edges


def _lies_on(piece: tuple[int, int], whole: tuple[int, int], tol: float) -> bool:
    """Whether a face or edge lies on another (its points on it, within its box)."""
    dim, tag = piece
    lo, hi = gmsh.model.getParametrizationBounds(dim, tag)
    if dim == 1:
        params = list(np.linspace(lo[0], hi[0], 7)[1:-1])
    else:
        us, vs = np.linspace(lo[0], hi[0], 5)[1:-1], np.linspace(lo[1], hi[1], 5)[1:-1]
        params = [x for u in us for v in vs for x in (u, v)]
    xyz = np.asarray(gmsh.model.getValue(dim, tag, params), float).reshape(-1, 3)
    if dim == 2:  # keep the samples inside the trimmed face
        keep = [gmsh.model.isInside(2, tag, list(p)) for p in xyz]
        xyz = xyz[np.asarray(keep, bool)] if any(keep) else xyz
    box = np.asarray(gmsh.model.getBoundingBox(*whole))
    if np.any(xyz < box[:3] - 10 * tol - 2e-7) or np.any(xyz > box[3:] + 10 * tol + 2e-7):
        return False
    near = np.asarray(gmsh.model.getClosestPoint(dim, whole[1], list(xyz.ravel()))[0], float)
    return float(np.max(np.linalg.norm(near.reshape(-1, 3) - xyz, axis=1))) < tol


def _closure(volumes: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """The volumes with every face, edge and vertex on their boundaries."""
    out, level = list(volumes), list(volumes)
    while level and level[0][0] > 0:
        level = sorted(set(gmsh.model.getBoundary(level, combined=False, oriented=False)))
        out += level
    return sorted(set(out))


def _share_faces(part: str, volumes: list[tuple[int, int]], dim: int = 3,
                 kinds: list[bool] | None = None) -> list[tuple[int, int]]:  # fmt: skip
    """Fragment one part's bodies (or a 2D part's regions) by each other, so those that
    touch share the faces (edges) between them, and so their nodes. Overlaps are
    refused: fragmenting would cut the overlap out as a body of its own. A sliding
    contact between two of them is parted after meshing (`_part_contacts`). With
    `kinds` (a hexahedral recipe: whether each body takes hexahedra) of both sorts, each
    sort is joined apart, to be tied where they touch (`_mixed_ties`)."""
    current = list(volumes)
    if kinds and len(set(kinds)) > 1:
        for want in (True, False):
            group = [i for i, k in enumerate(kinds) if k == want]
            if len(group) > 1:
                _fragment(part, current, group, dim)
        return current
    _fragment(part, current, list(range(len(current))), dim)
    return current


def _kinds(part: str, reference, volumes, kind_of) -> list[bool]:
    """Whether each of a part's volumes takes hexahedra (`_method`), noted by body name
    in `kind_of` (the volumes not yet placed, so they match the reference as it is)."""
    gmsh.model.occ.synchronize()
    names = {dt: n for n, dt in match(reference.of_dim(3), volumes,
                                      tol=1e-5 * reference.size).items()}  # fmt: skip
    out = []
    for v in volumes:
        faces = gmsh.model.getBoundary([v], combined=False, oriented=False)
        takes = _method(faces, v)[0] == "hexahedra"
        out.append(takes)
        if v in names:
            kind_of[(part, names[v])] = takes
    return out


def _by_kind(found, kind_of) -> tuple[list, list]:
    """The volumes (as tagged now, a blocked body's blocks too) that take hexahedra, and
    those that don't."""
    hexes, tets = [], []
    for (part, name), takes in kind_of.items():
        hit = found.get(part, {}).get(name)
        for dt in hit if isinstance(hit, list) else [hit] if hit else []:
            if dt[0] == 3:
                (hexes if takes else tets).append(dt)
    return hexes, tets


TIE = "(mesh tie {k})"  # a mixed mesh's tie: the tetrahedra's faces, then the hexahedra's
TIE_TARGET = "(mesh tie {k} target)"


def with_mesh_ties(project, component_id, mesh):
    """(the mesh, the project with a bonded nonconformal tie for each tie a mixed
    hexahedral and tetrahedral mesh made, `_mixed_ties`): read from the mesh's group
    names, so a stored mesh ties as a fresh one does."""
    import dataclasses
    import re

    from puzzle.model.schema import Contact

    comp = project.objects.get(component_id)
    if not isinstance(comp, Component):
        return mesh, project
    pattern = re.compile(r"^(.+)/\(mesh tie (\d+)\)$")
    sources = {int(m.group(2)): name for name in mesh.groups if (m := pattern.match(name))}
    targets = {k: next((n for n in mesh.groups if n.endswith("/" + TIE_TARGET.format(k=k))), None)
               for k in sources}  # fmt: skip
    made = [Contact(name=TIE.format(k=k), type="bonded", meshing="nonconformal",
                    source=sources[k], target=targets[k])
            for k in sorted(sources) if targets[k] is not None]  # fmt: skip
    if not made:
        return mesh, project
    objects = dict(project.objects)
    objects[comp.id] = comp.model_copy(update={"contacts": [*comp.contacts, *made]})
    return mesh, dataclasses.replace(project, objects=objects)


def _mixed_ties(joins, found, kind_of, tol: float, warnings) -> None:
    """Where a body meshed with tetrahedra touches one with hexahedra that it would have
    been joined to (bodies of one part sharing faces, parts a conformal bond joins), the
    faces of each lying on the other's as mesh groups `<part>/(mesh tie k)` (the
    tetrahedra's) and `<part>/(mesh tie k target)`, tied at the solve (`with_mesh_ties`).
    Hexahedra and tetrahedra would need pyramids to share a face, which CalculiX lacks."""
    pairs: dict[tuple[str, str], tuple[set, set]] = {}
    for parts in joins:
        bodies = [(p, n, takes) for (p, n), takes in kind_of.items() if p in parts]
        sides: dict[bool, list] = {True: [], False: []}
        for p, n, takes in bodies:
            hit = found.get(p, {}).get(n)
            for v in hit if isinstance(hit, list) else [hit] if hit else []:
                if v[0] == 3:
                    sides[takes] += [(p, f) for f in gmsh.model.getBoundary(
                        [v], combined=False, oriented=False)]  # fmt: skip
        for tp, f in sides[False]:
            fb = np.asarray(gmsh.model.getBoundingBox(*f))
            for hp, g in sides[True]:
                gb = np.asarray(gmsh.model.getBoundingBox(*g))
                if np.any(fb[:3] > gb[3:] + tol + 2e-7) or np.any(gb[:3] > fb[3:] + tol + 2e-7):
                    continue
                if _lies_on(f, g, tol) or _lies_on(g, f, tol):
                    src, dst = pairs.setdefault((tp, hp), (set(), set()))
                    src.add(f[1])
                    dst.add(g[1])
    for k, ((tp, hp), (src, dst)) in enumerate(sorted(pairs.items()), start=1):
        gmsh.model.addPhysicalGroup(2, sorted(src), name=f"{tp}/{TIE.format(k=k)}")
        gmsh.model.addPhysicalGroup(2, sorted(dst), name=f"{hp}/{TIE_TARGET.format(k=k)}")
        warnings.append(f"{tp}'s tetrahedra are tied to {hp}'s hexahedra where they touch "
                        "(the two can't share a face's nodes)")  # fmt: skip


def _fragment(part: str, current: list[tuple[int, int]], group: list[int], dim: int) -> None:
    """Fragment the bodies `group` (indices into `current`) by each other, in place."""
    out, children = gmsh.model.occ.fragment([current[i] for i in group], [])
    gmsh.model.occ.synchronize()
    made = [[e for e in c if e[0] == dim] for c in children]
    if len([e for e in out if e[0] == dim]) != len(group) or any(len(m) != 1 for m in made):
        raise MeshError(
            f"part '{part}': its bodies overlap ({len(group)} bodies became "
            f"{len([e for e in out if e[0] == dim])} when joined); remove the "
            "overlap, or turn off Share faces on its geometry"
        )
    for i, m in zip(group, made, strict=True):
        current[i] = m[0]


def _contact_bodies(comp, part: str, geometry, reference, volumes) -> dict[str, set[str]]:
    """For each contact side on this part ("part/selection"), the names of the bodies
    holding its faces, and under the key "" each volume's body name in order: two
    bodies of one part share a face once joined, so which side is which is known only
    before."""
    used = {sel for c in comp.contacts for sel in (c.source, c.target or "")
            if sel.split("/", 1)[0] == part}  # fmt: skip
    if not used:
        return {}
    names = match(reference.entities, _closure(volumes), tol=1e-5 * reference.size)
    body_of = {dt: n for n, dt in names.items() if dt[0] == volumes[0][0]}
    owner: dict = {}
    for v in volumes:
        for f in gmsh.model.getBoundary([v], combined=False, oriented=False):
            owner.setdefault(f, body_of.get(v))
    by_name = {s.name: s for s in geometry.selections}
    out: dict = {}
    for sel in used:
        found = by_name.get(sel.split("/", 1)[1])
        hits = [names.get(m) for m in (found.members if found else [])]
        out[sel] = {owner.get(h) or body_of.get(h) for h in hits if h is not None} - {None}
    out[part] = [body_of.get(v) for v in volumes]  # each volume's body, in order
    return out


def _join_bonded(comp, part: str, volumes, sides, dim: int) -> None:
    """Share faces off: the bodies a bonded (conformal) contact joins are fragmented,
    each connected set in one go (a body fragmented twice loses its first join)."""
    group_of: dict[str, set[str]] = {}
    for c in comp.contacts:
        if c.effective_meshing != "conformal":
            continue
        ends = sides.get(c.source, set()) | sides.get(c.target or "", set())
        if c.source.split("/", 1)[0] != part or len(ends) < 2:
            continue
        joined = set(ends).union(*(group_of.get(b, set()) for b in ends))
        for b in joined:
            group_of[b] = joined
    order = sides.get(part, [])
    for group in {frozenset(g) for g in group_of.values()}:
        members = [i for i, n in enumerate(order) if n in group]
        if len(members) > 1:
            _fragment(part, volumes, members, dim)


def _part_contacts(comp, found, sides, dim: int, warnings: list[str]) -> None:
    """Part the faces two joined bodies share where a sliding contact (or a tie) sits
    between them: Gmsh's Crack plugin gives one side its own nodes there, after
    meshing, so every other join of those bodies stays. The rim stays joined only where
    a third body meets it. The contact side whose body took the new nodes gets the new
    entity in its group."""
    for c in comp.contacts:
        if c.effective_meshing != "nonconformal" or not c.target or c.source == c.target:
            continue  # (a self-contact's faces are its own: nothing to part)
        src, tgt = _entities_of(c.source, dim), _entities_of(c.target, dim)
        common = sorted(set(src) & set(tgt))
        if not common:
            continue  # meshed apart already
        moved: dict[str, list[int]] = {c.source: [], c.target: []}
        for entity in common:
            near = gmsh.model.getAdjacencies(dim, entity)[0]
            if len(near) != 2:
                continue
            side = _side_volumes(c.source, found, sides, dim + 1)
            new = _crack(dim, entity, near)
            if new is None:
                warnings.append(f"contact '{c.name}': could not part its faces")
                continue
            taker = _taker(dim, new, near)
            _follow(dim, entity, new, taker)
            moved[c.source if taker in side else c.target].append((entity, new))
        for name, pairs in moved.items():
            if pairs:
                _swap(name, dim, dict(pairs))


def _entities_of(name: str, dim: int) -> list[int]:
    """The entities of the physical group called `name`, of dimension `dim`."""
    for d, tag in gmsh.model.getPhysicalGroups(dim):
        if gmsh.model.getPhysicalName(d, tag) == name:
            return [int(t) for t in gmsh.model.getEntitiesForPhysicalGroup(d, tag)]
    return []


def _side_volumes(selection: str, found, sides, dim: int) -> set[int]:
    """The volumes (tags) a contact side's faces belong to: its part's, or in a part of
    several bodies the bodies holding the selection's faces."""
    part = selection.split("/", 1)[0]
    entities = found.get(part, {})
    bodies = sides.get(selection)
    out = set()
    for name, hit in entities.items():
        if bodies and name not in bodies:
            continue
        for d, t in hit if isinstance(hit, list) else [hit]:
            if d == dim:
                out.add(t)
    return out


def _crack(dim: int, entity: int, near) -> int | None:
    """Duplicate the nodes of one shared entity (Gmsh's Crack plugin), its rim opened
    where only these two volumes meet; returns the new entity's tag."""
    rim = gmsh.model.getBoundary([(dim, entity)], combined=False, oriented=False)
    open_rim = [abs(t) for d, t in rim if _volumes_at(d, abs(t), dim + 1) <= set(near)]
    crack = gmsh.model.addPhysicalGroup(dim, [entity])
    opened = gmsh.model.addPhysicalGroup(dim - 1, open_rim) if open_rim else 0
    before = set(gmsh.model.getEntities(dim))
    try:
        gmsh.plugin.setNumber("Crack", "Dimension", dim)
        gmsh.plugin.setNumber("Crack", "PhysicalGroup", crack)
        gmsh.plugin.setNumber("Crack", "OpenBoundaryPhysicalGroup", opened)
        gmsh.plugin.run("Crack")
    finally:
        gmsh.model.removePhysicalGroups([(dim, crack)] + ([(dim - 1, opened)] if opened else []))
    new = sorted(set(gmsh.model.getEntities(dim)) - before)
    return new[0][1] if new else None


def _follow(dim: int, old: int, new: int, taker: int | None) -> None:
    """The faces of the body that took the new nodes use them too: the plugin moves the
    volume's elements onto the opened rim's new nodes, not its neighbouring faces'."""
    if taker is None:
        return
    _, _, before = gmsh.model.mesh.getElements(dim, old)
    _, _, after = gmsh.model.mesh.getElements(dim, new)
    renamed = {}
    for a, b in zip(before, after, strict=False):
        for x, y in zip(np.asarray(a).tolist(), np.asarray(b).tolist(), strict=False):
            if x != y:
                renamed[x] = y
    if not renamed:
        return
    for d, t in gmsh.model.getBoundary([(dim + 1, taker)], combined=False, oriented=False):
        t = abs(t)
        if t in (old, new):
            continue
        types, tags, nodes = gmsh.model.mesh.getElements(d, t)
        changed = [np.array([renamed.get(int(n), int(n)) for n in ns]) for ns in nodes]
        if any(not np.array_equal(a, b) for a, b in zip(nodes, changed, strict=True)):
            gmsh.model.mesh.removeElements(d, t)
            gmsh.model.mesh.addElements(d, t, list(types), [list(x) for x in tags],
                                        [list(x) for x in changed])  # fmt: skip


def _volumes_at(dim: int, tag: int, top: int) -> set[int]:
    """The `top`-dimensional entities around an entity of dimension `dim`."""
    level = {(dim, tag)}
    for d in range(dim, top):
        level = {(d + 1, t) for _, x in level for t in gmsh.model.getAdjacencies(d, x)[0]}
    return {t for _, t in level}


def _taker(dim: int, new: int, near) -> int | None:
    """Which of the two volumes uses the new entity's nodes."""
    _, _, nodes = gmsh.model.mesh.getElements(dim, new)
    mine = set(np.concatenate(nodes).tolist()) if len(nodes) else set()
    for v in near:
        _, _, vn = gmsh.model.mesh.getElements(dim + 1, v)
        if mine & set(np.concatenate(vn).tolist()):
            return v
    return None


def _swap(name: str, dim: int, replace: dict[int, int]) -> None:
    """Point a physical group at the new entities in place of the shared ones."""
    for d, tag in gmsh.model.getPhysicalGroups(dim):
        if gmsh.model.getPhysicalName(d, tag) == name:
            held = gmsh.model.getEntitiesForPhysicalGroup(d, tag)
            entities = [replace.get(int(t), int(t)) for t in held]
            gmsh.model.removePhysicalGroups([(d, tag)])
            gmsh.model.addPhysicalGroup(d, entities, tag, name=name)
            return


def _pieces(
    reference, candidates, found: dict, *, translation, rotation, tol: float, volumes=()
) -> None:
    """Re-find faces and edges a fragment split: an unmatched entity is the set of
    candidates of its kind lying in its placed bounding box whose measures add up to
    its own. Found sets go into `found` as lists; others stay unmatched (and warned of).

    With `volumes` (the part's bodies), the pieces are looked for on one body's boundary
    at a time: a face's pieces all bound its own body, and another body's face on the
    same plane (a second block on a plate, meshed apart) must not count."""
    missing = [e for e in reference if e.name not in found and e.dim in (1, 2)]
    if not missing:
        return
    r = rotation_matrix(rotation)
    shift = np.asarray(translation, dtype=float)
    pool = sorted((dt for dt in candidates if dt[0] in (1, 2)), key=lambda dt: (-dt[0], dt[1]))
    described = list(zip(describe(pool), pool, strict=True))
    groups = [described]
    if len(volumes) > 1:
        groups = [[(e, dt) for e, dt in described if dt in own]
                  for own in (set(_closure([v])) for v in volumes)]  # fmt: skip
    for ref in missing:
        lo, hi = np.asarray(ref.bbox[:3]), np.asarray(ref.bbox[3:])
        corners = np.array([[(lo, hi)[i >> k & 1][k] for k in range(3)] for i in range(8)])
        placed = corners @ r.T + shift
        pad = tol + 1e-6  # OCC pads bounding boxes by ~1e-7 m
        box_lo, box_hi = placed.min(axis=0) - pad, placed.max(axis=0) + pad
        for group in groups:
            inside = [
                (e, dt)
                for e, dt in group
                if e.dim == ref.dim
                and e.kind == ref.kind
                and np.all(np.asarray(e.bbox[:3]) >= box_lo)
                and np.all(np.asarray(e.bbox[3:]) <= box_hi)
            ]
            total = sum(e.measure for e, _ in inside)
            if len(inside) > 1 and abs(total - ref.measure) <= 1e-5 * max(ref.measure, 1e-30):
                found[ref.name] = [dt for _, dt in inside]
                break


def _counter_clockwise() -> None:
    """A 2D model's elements turned counter-clockwise seen from +z (ADR 0048): a face
    whose outline was drawn clockwise, mirrored or imported facing -z meshes the other
    way round, and CalculiX refuses those elements (nonpositive Jacobian)."""
    for dim, tag in gmsh.model.getEntities(2):
        types, _, nodes = gmsh.model.mesh.getElements(dim, tag)
        if not len(types):
            continue
        per = gmsh.model.mesh.getElementProperties(types[0])[3]
        corners = np.asarray(nodes[0], dtype=np.int64).reshape(-1, per)[:, :3]
        ids, xyz, _ = gmsh.model.mesh.getNodes(dim, tag, includeBoundary=True)
        at = dict(zip(ids.tolist(), np.asarray(xyz).reshape(-1, 3)[:, :2], strict=True))
        p = np.array([[at[int(n)] for n in tri] for tri in corners])
        a, b = p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]
        if (a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]).sum() < 0:
            gmsh.model.mesh.reverse([(dim, tag)])


def _check_plane(comp: Component) -> None:
    """A 2D model lies in the XY plane at z = 0; an axisymmetric one at x >= 0 (Y is the
    axis, X the radius: ADR 0048)."""
    lo = hi = None
    for dim, tag in gmsh.model.getEntities(2):
        box = np.asarray(gmsh.model.getBoundingBox(dim, tag))
        lo = box[:3] if lo is None else np.minimum(lo, box[:3])
        hi = box[3:] if hi is None else np.maximum(hi, box[3:])
    if lo is None:
        raise MeshError("a 2D component needs faces to mesh")
    tol = 1e-6 * max(float(np.max(hi - lo)), 1e-9) + 1e-6  # OCC pads boxes by ~1e-7 m
    if lo[2] < -tol or hi[2] > tol:
        raise MeshError(
            "a 2D model lies in the XY plane at z = 0; these faces reach z = "
            f"{lo[2]:.4g} to {hi[2]:.4g} m",
            code="not_planar",
        )
    if comp.dimension == "2d_axisymmetric" and lo[0] < -tol:
        raise MeshError(
            f"an axisymmetric model lies at x >= 0 (Y is the axis, X the radius); it reaches "
            f"x = {lo[0]:.4g} m",
            code="negative_radius",
        )


def _fragment_conformal(comp: Component, volumes: dict[str, list[tuple[int, int]]],
                        hexable: set | None = None) -> set[str]:  # fmt: skip
    """The parts conformal bonds join fragmented together, so they share nodes. With
    `hexable` (a hexahedral recipe's volumes that take hexahedra) and both sorts among
    them, each sort is fragmented apart and the parts are returned, to be tied where
    they touch (`_mixed_ties`); else an empty set."""
    joined = {
        sel.split("/", 1)[0]
        for c in comp.contacts
        if c.effective_meshing == "conformal"
        for sel in (c.source, c.target)
    }
    tools = [dt for name in sorted(joined) for dt in volumes.get(name, [])]
    if len(joined) < 2 or not tools:
        return set()
    if hexable is not None and 0 < sum(dt in hexable for dt in tools) < len(tools):
        for want in (True, False):
            group = [dt for dt in tools if (dt in hexable) == want]
            if len(group) > 1:
                gmsh.model.occ.fragment(group, [])
        gmsh.model.occ.synchronize()
        return joined
    gmsh.model.occ.fragment(tools, [])
    gmsh.model.occ.synchronize()
    return set()


def _resolve(
    members: list[str], part: str | None, found: dict[str, dict[str, tuple[int, int]]]
) -> tuple[list[tuple[int, int]], list[str]]:
    """Gmsh dim/tags for selection members; unresolved members are returned separately."""
    tags, lost = [], []
    for member in members:
        owner, name = (part, member) if part else member.split("/", 1)
        hit = found.get(owner, {}).get(name)
        if not hit:
            lost.append(f"{owner}/{name}")
        else:  # one entity, or several (a faceted face cut into patches)
            tags += hit if isinstance(hit, list) else [hit]
    return sorted(set(tags)), lost


def _top_dim(reference) -> int:
    """A part's own dimension: 3 for a solid, 2 for a sheet, 1 for lines (beams)."""
    return max((e.dim for e in reference.entities), default=3)


def _physical_groups(comp, geometries, references, found, warnings) -> None:
    for part in comp.parts:
        top = _top_dim(references[part.name])
        bodies = []
        for e in references[part.name].of_dim(top):
            hit = found[part.name][e.name]
            bodies += hit if isinstance(hit, list) else [hit]
        gmsh.model.addPhysicalGroup(top, [t for _, t in bodies], name=part.name)
    selections: list[tuple[str, str | None, NamedSelection]] = [
        (f"{p.name}/{s.name}", p.name, s) for p in comp.parts for s in geometries[p.name].selections
    ] + [(s.name, None, s) for s in comp.selections]
    for group_name, part, sel in selections:
        dimtags, lost = _resolve(sel.members, part, found)
        if lost:
            warnings.append(
                f"selection '{group_name}': {', '.join(lost)} not found in the meshed geometry"
            )
        if dimtags:
            dim = ENTITY_DIM[sel.entity]
            gmsh.model.addPhysicalGroup(dim, [t for d, t in dimtags if d == dim], name=group_name)


LISTS = {1: "CurvesList", 2: "SurfacesList", 3: "VolumesList"}  # Constant field lists
DISTANCE_LISTS = {0: "PointsList", 1: "CurvesList", 2: "SurfacesList"}
# How fast a box's or ball's size grows away from it (metres per metre). Gmsh reads a
# size field only at the nodes it has: a size jumping at the box's side went unseen by
# faces whose first nodes all lay outside, and by the volume too on Windows.
GROWTH = 0.5
ALGORITHM_2D = {
    "automatic": 2,
    "meshadapt": 1,
    "delaunay": 5,
    "frontal_delaunay": 6,
    "frontal_quads": 8,
    "packing": 9,
}
ALGORITHM_3D = {"delaunay": 1, "frontal": 4, "mmg": 7, "hxt": 10}
HIGH_ORDER = {"off": 0, "optimise": 1, "elastic_and_optimise": 2, "elastic": 3}


FINITE_VOLUME = {"code_saturne", "openfoam"}  # they take first-order cells


def preferred_order(project) -> int:
    """A new recipe's element order (ADR 0019, Settings → Meshing → Element types): with
    "each solver's preferred types", first order when every study's solver is a
    finite-volume CFD solver, else second (the FE solvers' quadratic tets); with
    "neutral", second."""
    from puzzle.model.schema import Study
    from puzzle.settings import current

    if current().get("meshing.element_types") != "solver":
        return 2
    solvers = {s.solver for s in project.of_type(Study)}
    return 1 if solvers and solvers <= FINITE_VOLUME else 2


def _method(faces, volume=None) -> tuple[str, str]:
    """How a body can be meshed: structured hexahedra when it is block-like (six faces,
    each bounded by four edges, as Gmsh's automatic transfinite meshing needs) or a body
    of revolution (cut into such blocks when meshed, `mesh/blocks.py`), else
    tetrahedra, saying why."""
    sides = [len(gmsh.model.getBoundary([f], combined=False, oriented=False)) for f in faces]
    if len(faces) == 6 and all(n == 4 for n in sides):
        return "hexahedra", "block-like: six four-sided faces"
    if volume is not None:
        from puzzle.mesh import blocks

        rev = blocks.revolution(volume[1])
        if not rev.why:
            return "hexahedra", "a body of revolution: cut into blocks when meshed"
        if not blocks.meridian(volume[1]).why:
            return "hexahedra", (
                "a body of revolution with cones or tori: its profile "
                "revolved when meshed (prisms along the axis)"
            )
        if not blocks.extrusion(volume[1]).why:
            return "hexahedra", (
                "a prism: its cross-section swept along its length when "
                "meshed (prisms where a triangle is left)"
            )
        if not blocks.bend(volume[1]).why:
            return "hexahedra", ("swept round an arc: its end face revolved through the "
                                 "bend when meshed (prisms where a triangle is left)")  # fmt: skip
        if not blocks.decomposes(volume[1]):
            return "hexahedra", "blocks once cut on its re-entrant faces, when meshed"
    if len(faces) != 6:
        return "tetrahedra", f"{len(faces)} faces; a block has six"
    odd = sum(n != 4 for n in sides)
    return "tetrahedra", f"{odd} of its faces {'is' if odd == 1 else 'are'} not four-sided"


def _all_quads(recipe: MeshRecipe, comp: Component) -> bool:
    """A 2D model meshed with quadrilaterals only (ADR 0048: "hexahedra" is quads in 2D)."""
    return (comp.dimension != "3d" and recipe.element_shape == "hexahedra"
            and recipe.quadrilaterals == "all")  # fmt: skip


def _options(recipe: MeshRecipe) -> None:
    """The recipe's typed settings, then its pass-through Gmsh options by name; a name
    Gmsh doesn't know is refused, never ignored (ADR 0019)."""
    gmsh.option.setNumber("Mesh.MeshSizeFromCurvature", recipe.curvature_points)
    gmsh.option.setNumber("Mesh.Algorithm", ALGORITHM_2D[recipe.algorithm_2d])
    gmsh.option.setNumber("Mesh.Algorithm3D", ALGORITHM_3D[recipe.algorithm_3d])
    gmsh.option.setNumber("Mesh.Optimize", 0 if recipe.optimiser == "off" else 1)
    gmsh.option.setNumber("Mesh.OptimizeNetgen", 1 if recipe.optimiser == "netgen" else 0)
    gmsh.option.setNumber("Mesh.Smoothing", recipe.smoothing)
    for name, value in recipe.gmsh_options.items():
        set_gmsh_option(name, value)


def set_gmsh_option(name: str, value) -> None:
    """Set a Gmsh option by its own name, refusing a name Gmsh doesn't have."""
    try:
        if isinstance(value, str):
            gmsh.option.getString(name)
            gmsh.option.setString(name, value)
        else:
            gmsh.option.getNumber(name)
            gmsh.option.setNumber(name, float(value))
    except Exception as exc:  # Gmsh raises a bare Exception for an unknown option
        raise MeshError(
            f"Gmsh has no {'text' if isinstance(value, str) else 'number'} option '{name}'",
            code="invalid",
        ) from exc


def _periodic(comp: Component) -> None:
    """ADR 0081: a cyclic sector's or periodic slice's target faces meshed as its source
    faces turned about the axis or moved along the line (Gmsh's periodic meshing), so
    every target node has a source node to follow. Each source face is paired with the
    target face its centre lands on."""
    for c in comp.repeats():
        found = {name: _group_entities(name) for name in (c.source, c.target)}
        missing = [n for n, g in found.items() if g is None]
        if missing:
            raise MeshError(f"symmetry: no selection {', '.join(missing)} in the mesh")
        (dim, sources), (dim_t, targets) = found[c.source], found[c.target]
        if dim != dim_t or len(sources) != len(targets):
            raise MeshError(f"symmetry: '{c.source}' and '{c.target}' must be alike "
                            "(the same number of faces)")  # fmt: skip
        r, move = c.rotation(), c.shift()
        affine = [*r[0], move[0], *r[1], move[1], *r[2], move[2], 0.0, 0.0, 0.0, 1.0]
        centres = {t: np.asarray(gmsh.model.occ.getCenterOfMass(dim, t)) for t in targets}
        size = _model_size()
        pairs = []
        for s in sources:
            landed = r @ np.asarray(gmsh.model.occ.getCenterOfMass(dim, s)) + move
            t = min(centres, key=lambda k: np.linalg.norm(centres[k] - landed))
            if np.linalg.norm(centres[t] - landed) > 1e-6 * size + 1e-9:
                how = (f"turned by {360 / c.sectors:g}° about the axis (right-handed); check "
                       "the sectors, the axis and its direction" if hasattr(c, "sectors")
                       else "moved by the translation; check it")  # fmt: skip
                raise MeshError(f"symmetry: '{c.target}' is not '{c.source}' {how}")
            pairs.append((t, s))
        gmsh.model.mesh.setPeriodic(dim, [t for t, _ in pairs], [s for _, s in pairs], affine)


def _group_entities(name: str) -> tuple[int, list[int]] | None:
    """A physical group's dimension and entity tags, by its name."""
    for dim, tag in gmsh.model.getPhysicalGroups():
        if gmsh.model.getPhysicalName(dim, tag) == name:
            return dim, [int(e) for e in gmsh.model.getEntitiesForPhysicalGroup(dim, tag)]
    return None


def _model_size() -> float:
    x0, y0, z0, x1, y1, z1 = gmsh.model.getBoundingBox(-1, -1)
    return float(np.linalg.norm([x1 - x0, y1 - y0, z1 - z0])) or 1.0


def _sizes(recipe: MeshRecipe, comp: Component, found, warnings, project=None, root=None,
           crack_faces=None) -> None:  # fmt: skip
    """The global size, then each control: size fields (combined by their minimum) and
    transfinite edges. Two size controls giving the same entity different sizes stop
    the mesh with both named (ADR 0019 review: never changed silently). Cracks' fronts
    (ADR 0111) refine as their own fields."""
    _options(recipe)
    if recipe.global_size:
        gmsh.option.setNumber("Mesh.MeshSizeMax", recipe.global_size.to_si())
    coarse = recipe.global_size.to_si() if recipe.global_size else _model_size() / 10
    fields: list[int] = []
    if crack_faces:
        from puzzle.mesh import cracks

        fields += cracks.size_fields(comp, crack_faces, coarse, GROWTH)
    _refuse_conflicting_sizes(recipe)

    def entities_of(control) -> tuple[int, list[int]]:
        hit = _group_entities(control.selection)
        if hit is None:
            raise MeshError(
                f"a {control.kind.replace('_', ' ')} control names '{control.selection}', "
                "which is not a selection of this component",
                code="invalid",
            )
        return hit

    for control in recipe.controls:
        if control.kind == "size":
            dim, entities = entities_of(control)
            size = control.size.to_si()
            if dim == 0:
                gmsh.model.mesh.setSize([(0, e) for e in entities], size)
                continue
            # A size field covers the whole selection (and its boundary), not its corners.
            f = gmsh.model.mesh.field.add("Constant")
            gmsh.model.mesh.field.setNumbers(f, LISTS[dim], entities)
            gmsh.model.mesh.field.setNumber(f, "VIn", size)
            fields.append(f)
        elif control.kind == "refine_near":
            dim, entities = entities_of(control)
            if dim == 3:  # near a body: near its boundary
                faces = gmsh.model.getBoundary([(3, e) for e in entities], oriented=False)
                dim, entities = 2, sorted({abs(t) for _, t in faces})
            distance = gmsh.model.mesh.field.add("Distance")
            gmsh.model.mesh.field.setNumbers(distance, DISTANCE_LISTS[dim], entities)
            threshold = gmsh.model.mesh.field.add("Threshold")
            gmsh.model.mesh.field.setNumber(threshold, "InField", distance)
            gmsh.model.mesh.field.setNumber(threshold, "SizeMin", control.size.to_si())
            gmsh.model.mesh.field.setNumber(threshold, "SizeMax", coarse)
            gmsh.model.mesh.field.setNumber(threshold, "DistMin", control.near.to_si())
            gmsh.model.mesh.field.setNumber(threshold, "DistMax", control.far.to_si())
            fields.append(threshold)
        elif control.kind == "transfinite":
            dim, entities = entities_of(control)
            if dim != 1:
                raise MeshError(
                    f"a transfinite count goes on edges; '{control.selection}' is not an "
                    "edge selection",
                    code="invalid",
                )
            count = control.count
            if _all_quads(recipe, comp):  # each segment is split in two after meshing
                if count % 2:
                    warnings.append(f"'{control.selection}': {count} elements become "
                                    f"{count + 1}: all-quadrilateral meshes need an even "
                                    "count")  # fmt: skip
                count = (count + 1) // 2
            for e in entities:
                gmsh.model.mesh.setTransfiniteCurve(
                    e, count + 1, "Progression", control.progression
                )
        elif control.kind == "box" and control.axes is not None:  # turned (ADR 0049)
            fields.append(_turned_box(control, project, root))
        elif control.kind in ("box", "ball"):
            f = gmsh.model.mesh.field.add("Box" if control.kind == "box" else "Ball")
            inside = control.size.to_si()
            gmsh.model.mesh.field.setNumber(f, "VIn", inside)
            gmsh.model.mesh.field.setNumber(f, "VOut", max(coarse, inside))
            gmsh.model.mesh.field.setNumber(f, "Thickness", max(coarse - inside, 0) / GROWTH)
            if control.kind == "box":
                for axis, lo, hi in zip("XYZ", control.low, control.high, strict=True):
                    gmsh.model.mesh.field.setNumber(f, f"{axis}Min", lo)
                    gmsh.model.mesh.field.setNumber(f, f"{axis}Max", hi)
            else:
                gmsh.model.mesh.field.setNumber(f, "Radius", control.radius.to_si())
                for axis, c in zip("XYZ", control.centre, strict=True):
                    gmsh.model.mesh.field.setNumber(f, f"{axis}Center", c)
            fields.append(f)
        elif control.kind == "size_field":  # ADR 0066 phase 3: sizes from data
            from puzzle.mesh import size_field

            smallest = gmsh.option.getNumber("Mesh.MeshSizeMin")
            sizes = size_field.resolve(control, project, root)
            fields.append(size_field.gmsh_field(sizes.clamp(smallest, coarse)))
        elif control.kind == "boundary_layer":
            raise MeshError(
                "boundary layers are meshed by Netgen: set the recipe's mesher to Netgen "
                "(Gmsh's 3D boundary layers don't work on OpenCASCADE geometry)",
                code="unsupported",
            )
    if fields:
        smallest = gmsh.model.mesh.field.add("Min")
        gmsh.model.mesh.field.setNumbers(smallest, "FieldsList", fields)
        gmsh.model.mesh.field.setAsBackgroundMesh(smallest)


def _turned_box(control, project, root) -> int:
    """A box along a Cartesian system's axes, its corners in them: a MathEval field (Gmsh's
    Box follows the global axes), the size inside where every local coordinate is
    within the box's half-widths, growing by GROWTH with the distance outside it. A jump
    straight to coarse went unseen when the box lay inside a face: Frontal-Delaunay reads
    the size only at the points it has, and on Windows none fell in the box (76 nodes in
    it, 42 beside); a size growing from the box is seen from any point near it."""

    from puzzle.axes import absolute
    from puzzle.model.schema import CoordinateSystem

    cs = absolute(project, project.get(control.axes, CoordinateSystem), root)
    if cs.type != "cartesian":
        raise MeshError(f"a mesh box '{control.name}' lies along a Cartesian system's axes",
                        code="invalid")  # fmt: skip
    r, o = cs.orientation(), cs.centre()
    lo, hi = np.asarray(control.low, float), np.asarray(control.high, float)
    middle, half = (lo + hi) / 2, np.abs(hi - lo) / 2
    terms = []
    for i in range(3):  # local u_i = r[:, i] . (X - o), measured from the box's middle
        shift = float(r[:, i] @ o) + middle[i]
        local = "+".join(f"({r[j, i]:.15g})*{v}" for j, v in enumerate("xyz"))
        terms.append(f"Fabs({local}-({shift:.15g}))-({half[i]:.15g})")
    outside = f"Max(Max({terms[0]},{terms[1]}),{terms[2]})"  # > 0 outside the box
    inside = control.size.to_si()
    f = gmsh.model.mesh.field.add("MathEval")
    gmsh.model.mesh.field.setString(f, "F", f"{inside:.15g}+{GROWTH}*Max(0,{outside})")

    return f


QUALITY = {  # Gmsh's measure, and the bin edges of its histogram
    # Shape: the signed inverse condition number, 1 for a regular tet, <= 0 inverted.
    "shape": ("minSICN", np.linspace(0.0, 1.0, 11)),
    # Scaled Jacobian: 1 for any straight-sided element; it sees curved ones fold.
    "scaled_jacobian": ("minSJ", np.linspace(0.0, 1.0, 11)),
    "gamma": ("gamma", np.linspace(0.0, 1.0, 11)),
}
WORST = 10


def mesh_quality(dim: int = 3) -> tuple[dict, tuple]:
    """The volume elements' quality (ADR 0019; a 2D model's faces, ADR 0048): for each
    measure its min, mean and histogram, and the worst-shaped elements with their
    centres; and each element's shape (ids, values). The edge aspect ratio is the
    longest edge over the shortest (1 is ideal)."""
    _types, tags, _ = gmsh.model.mesh.getElements(dim)
    ids = np.concatenate([np.asarray(t) for t in tags]) if tags else np.array([], dtype=np.int64)
    if not len(ids):
        return {}, ()
    out: dict = {"elements": int(len(ids)), "measures": {}}
    values = {}
    for name, (gmsh_name, _bins) in QUALITY.items():
        values[name] = np.asarray(gmsh.model.mesh.getElementQualities(ids, gmsh_name))
    longest = np.asarray(gmsh.model.mesh.getElementQualities(ids, "maxEdge"))
    shortest = np.asarray(gmsh.model.mesh.getElementQualities(ids, "minEdge"))
    values["aspect_ratio"] = longest / np.maximum(shortest, 1e-300)
    top = max(2.0, float(np.ceil(values["aspect_ratio"].max())))
    edges = {name: e for name, (_, e) in QUALITY.items()}
    edges["aspect_ratio"] = np.linspace(1.0, top, 11)
    for name, v in values.items():
        counts, bins = np.histogram(np.clip(v, edges[name][0], edges[name][-1]), edges[name])
        out["measures"][name] = {
            "min": float(v.min()),
            "mean": float(v.mean()),
            "max": float(v.max()),
            "edges": [float(b) for b in bins],
            "counts": [int(c) for c in counts],
        }
    order = np.argsort(values["shape"])[:WORST]
    worst = []
    for i in order:
        _etype, nodes, _dim, _tag = gmsh.model.mesh.getElement(int(ids[i]))
        xyz = np.array([gmsh.model.mesh.getNode(int(n))[0] for n in nodes[:4]])
        worst.append(
            {
                "element": int(ids[i]),
                "shape": float(values["shape"][i]),
                "scaled_jacobian": float(values["scaled_jacobian"][i]),
                "gamma": float(values["gamma"][i]),
                "centre": [float(c) for c in xyz.mean(axis=0)],
            }
        )
    out["worst"] = worst
    return out, (ids.astype(np.int64), values["shape"])


def _where(quality: dict) -> str:
    worst = (quality or {}).get("worst") or []
    if not worst:
        return "an unknown place"
    x, y, z = worst[0]["centre"]
    return f"({x:.4g}, {y:.4g}, {z:.4g}) m"


def _refuse_conflicting_sizes(recipe: MeshRecipe) -> None:
    """Two size controls giving one entity different sizes stop the mesh with both
    named (ADR 0019 review: never changed silently), on Gmsh and Netgen alike: Netgen
    would take whichever came last (ADR-E-9)."""
    sized: dict[tuple[int, int], tuple[str, float]] = {}
    for control in recipe.controls:
        if control.kind != "size":
            continue
        hit = _group_entities(control.selection)
        if hit is None:  # refused, with its name, where the control is applied
            continue
        dim, entities = hit
        size = control.size.to_si()
        for e in entities:
            before = sized.get((dim, e))
            if before is not None and not np.isclose(before[1], size, rtol=1e-9):
                raise MeshError(
                    f"'{before[0]}' and '{control.selection}' give the same "
                    f"{['point', 'edge', 'face', 'body'][dim]} different sizes "
                    f"({before[1]:g} m and {size:g} m); keep one",
                    code="invalid",
                )
            sized[(dim, e)] = (control.selection, size)


def _netgen_controls(recipe: MeshRecipe) -> tuple[list[dict], list[dict]]:
    """Size controls as Netgen's local maxh per entity (by centre and measure), and
    boundary layers by their faces; the controls Netgen has no counterpart for are
    refused, naming Gmsh."""
    _refuse_conflicting_sizes(recipe)
    sizes, layers = [], []
    for control in recipe.controls:
        if control.kind == "size_field":  # its size file: `_netgen_size_file`
            continue
        if control.kind not in ("size", "boundary_layer"):
            raise MeshError(
                f"Netgen takes size controls and boundary layers; a "
                f"{control.kind.replace('_', ' ')} control needs Gmsh",
                code="unsupported",
            )
        hit = _group_entities(control.selection)
        if hit is None:
            raise MeshError(
                f"a {control.kind.replace('_', ' ')} control names '{control.selection}', "
                "which is not a selection of this component",
                code="invalid",
            )
        dim, entities = hit
        if control.kind == "size":
            if dim == 0:
                raise MeshError("Netgen takes sizes on edges, faces and bodies, not points")
            sizes += [
                {
                    "dim": dim,
                    "centre": list(gmsh.model.occ.getCenterOfMass(dim, e)),
                    "measure": gmsh.model.occ.getMass(dim, e),
                    "maxh": control.size.to_si(),
                }
                for e in entities
            ]
        else:
            if dim != 2:
                raise MeshError("a boundary layer grows off faces: pick a face selection")
            first = control.first_height.to_si()
            layers.append(
                {
                    "faces": [
                        [*gmsh.model.occ.getCenterOfMass(2, e), gmsh.model.occ.getMass(2, e)]
                        for e in entities
                    ],
                    "thickness": [first * control.growth**i for i in range(control.layers)],
                }
            )
    return sizes, layers


def _netgen_size_file(recipe: MeshRecipe, out_dir: Path, project, root) -> str | None:
    """Sizes from data as Netgen's size file (ADR 0066): every size field's points,
    each at most the recipe's size (Netgen only restricts its local size)."""
    from puzzle.mesh import size_field

    found = [size_field.resolve(c, project, root) for c in recipe.controls
             if c.kind == "size_field"]  # fmt: skip
    if not found:
        return None
    largest = recipe.global_size.to_si() if recipe.global_size else _model_size() / 10
    pts = np.vstack([s.points for s in found])
    h = np.concatenate([np.minimum(s.sizes, largest) for s in found])
    work = out_dir / "netgen"
    work.mkdir(parents=True, exist_ok=True)
    size_field.netgen_file(size_field.Sizes(pts, h, np.zeros((0, 4), np.int64)),
                           work / "sizes.msz")  # fmt: skip
    return "sizes.msz"


def _min_quality(dim: int = 3) -> float:
    types, tags, _ = gmsh.model.mesh.getElements(dim)
    ids = np.concatenate([np.asarray(t) for t in tags]) if tags else np.array([], dtype=np.int64)
    if not len(ids):
        if len(gmsh.model.mesh.getElements(1)[1]) or len(gmsh.model.mesh.getElements(2)[1]):
            return 1.0  # beams or shells only: no volume to judge
        raise MeshError("meshing produced no volume elements")
    return float(np.min(gmsh.model.mesh.getElementQualities(ids, "minSJ")))


def _extract() -> Mesh:
    node_ids, coords, _ = gmsh.model.mesh.getNodes()
    mesh = Mesh(
        node_ids=np.asarray(node_ids, dtype=np.int64), coords=np.asarray(coords).reshape(-1, 3)
    )
    for dim, tag in gmsh.model.getEntities():
        if dim == 0:
            continue
        types, elem_tags, elem_nodes = gmsh.model.mesh.getElements(dim, tag)
        for etype, ids, nodes in zip(types, elem_tags, elem_nodes, strict=True):
            n = gmsh.model.mesh.getElementProperties(etype)[3]
            mesh.blocks.append(
                CellBlock(
                    element=ELEMENT_NAMES.get(etype, f"gmsh{etype}"),
                    dim=dim,
                    entity=(dim, tag),
                    ids=np.asarray(ids, dtype=np.int64),
                    connectivity=np.asarray(nodes, dtype=np.int64).reshape(-1, n),
                )
            )
    for dim, ptag in gmsh.model.getPhysicalGroups():
        name = gmsh.model.getPhysicalName(dim, ptag)
        nodes, _ = gmsh.model.mesh.getNodesForPhysicalGroup(dim, ptag)
        mesh.groups[name] = Group(
            name=name,
            dim=dim,
            entities=[(dim, int(e)) for e in gmsh.model.getEntitiesForPhysicalGroup(dim, ptag)],
            node_ids=np.unique(np.asarray(nodes, dtype=np.int64)),
        )
    return mesh
