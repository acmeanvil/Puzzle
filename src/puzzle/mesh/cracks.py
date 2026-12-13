"""Planar cracks in the mesh (ADR 0111, `Component.cracks`).

A crack's rectangle or ellipse is fragmented into its part before the parts are joined
and named (`insert`), so the faces its mouth crosses are re-found by their pieces as any
split face is; the pieces outside the body are dropped. After naming, its faces are
found again by their plane and outline (`find`): each front is a chain of its edges that
no other face meets (the rest lie on the body's surface and open), each a physical
group `<part>/<crack>~front<k>`, refined toward by `size_fields`. After meshing,
`split` gives the face's nodes a twin on one side with Gmsh's Crack plugin (as contacts
between joined bodies are parted), the surface faces at the mouth on that side follow
the twins, and the lips become `~lower` and `~upper` (the side the normal points into).

Measured before building (2026-12-12, Code_Aster CALC_G on tet10): a single-edge crack
within 0.25 % of Tada's G at a/20, a half penny within 0.3 % of Sneddon's G with
quarter-point nodes; the plugin's twins on second-order meshes behave as a symmetry
plane's free face does.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import gmsh
import numpy as np

from puzzle.errors import PuzzleError

KINK_DEGREES = 20.0  # a front turning more than this where its edges meet has a corner


class CrackError(PuzzleError, RuntimeError):
    code = "invalid"


@dataclass
class Found:
    """A crack's faces and front chains in the Gmsh model, after naming."""

    faces: list[int]
    fronts: list[list[int]]  # each an ordered chain of edge tags
    opened: list[int]  # its edges on the body's surface
    area: float = 0.0
    front_length: float = 0.0
    size: float = 0.0  # the elements' size at its fronts (m)
    twins: dict[int, int] = field(default_factory=dict)  # node -> its twin, after `split`


def check(comp, planar: bool, hexes: bool, mesher: str, swept) -> None:
    """What the mesher can't give a crack yet, refused before anything is built."""
    parts = {p.name for p in comp.parts}
    names = [c.name for c in comp.cracks]
    for c in comp.cracks:
        if c.part not in parts:
            raise CrackError(f"crack '{c.name}' names the part '{c.part}', which the "
                             "component doesn't have")  # fmt: skip
        if names.count(c.name) > 1:
            raise CrackError(f"two cracks are called '{c.name}'")
        if c.part in swept:
            raise CrackError(f"crack '{c.name}': '{c.part}' is meshed as a body of "
                             "revolution; a crack goes in a part meshed with "
                             "tetrahedra")  # fmt: skip
    if planar:
        raise CrackError("cracks are planar faces in 3D solids; a 2D model's crack would be an "
                         "edge, which isn't written yet", code="unsupported")  # fmt: skip
    if hexes:
        raise CrackError("a crack's face cuts its body into no blocks: mesh the component "
                         "with tetrahedra", code="unsupported")  # fmt: skip
    if mesher == "netgen":
        raise CrackError("cracks are meshed by Gmsh (the face is split after meshing)",
                         code="unsupported")  # fmt: skip


def _outline(crack) -> int:
    """The crack's face in the OpenCASCADE model, placed (not synchronised)."""
    occ = gmsh.model.occ
    length, width = crack.length.to_si(), crack.width.to_si()
    if crack.shape == "rectangle":
        tag = occ.addRectangle(-length / 2, -width / 2, 0, length, width)
        turned = False
    else:  # OCC wants the first radius the larger
        turned = width > length
        rx, ry = (width, length) if turned else (length, width)
        tag = occ.addDisk(0, 0, 0, rx / 2, ry / 2)
    centre, e1, e2, n = crack.frame()
    if turned:
        e1, e2 = e2, -e1
    m = np.column_stack([e1, e2, n])
    affine = [*m[0], centre[0], *m[1], centre[1], *m[2], centre[2]]
    occ.affineTransform([(2, tag)], affine)
    return tag


def insert(comp, volumes: dict[str, list[tuple[int, int]]]) -> None:
    """Fragment each crack's face into its part's volumes and drop the pieces outside;
    `volumes` follows the fragment."""
    occ = gmsh.model.occ
    for c in comp.cracks:
        face = _outline(c)
        mine = volumes[c.part]
        if not mine or mine[0][0] != 3:
            raise CrackError(f"crack '{c.name}': '{c.part}' is not a solid")
        _out, mapping = occ.fragment(mine, [(2, face)])
        volumes[c.part] = [e for m in mapping[: len(mine)] for e in m if e[0] == 3]
        pieces = [e for e in mapping[len(mine)] if e[0] == 2]
        occ.synchronize()  # an embedded face isn't on its volume's boundary: by position

        def within(piece, part=c.part):
            centre = list(occ.getCenterOfMass(*piece))
            return any(gmsh.model.isInside(3, t, centre) for _, t in volumes[part])

        outside = [e for e in pieces if not within(e)]
        if len(outside) == len(pieces):
            raise CrackError(f"crack '{c.name}' lies outside '{c.part}'", code="invalid")
        if outside:
            occ.remove(outside, recursive=True)
            occ.synchronize()


def find(comp) -> dict[str, Found]:
    """Each crack's faces (in its plane, inside its outline), its fronts and its open
    edges, after the parts are joined and named; the fronts as physical groups."""
    out = {}
    size = _model_size()
    for c in comp.cracks:
        centre, e1, e2, n = c.frame()
        tol = 1e-6 * size
        half = np.array([c.length.to_si(), c.width.to_si()]) / 2
        faces = []
        for _, t in gmsh.model.getEntities(2):
            p = np.asarray(gmsh.model.occ.getCenterOfMass(2, t)) - centre
            if abs(p @ n) > tol:
                continue
            if not _in_plane(t, centre, n, 2 * tol):  # a curved face through the centre
                continue
            u, v = abs(p @ e1), abs(p @ e2)
            inside = (u <= half[0] + tol and v <= half[1] + tol) if c.shape == "rectangle" \
                else (u / half[0]) ** 2 + (v / half[1]) ** 2 <= 1 + 1e-6  # fmt: skip
            if inside:
                faces.append(t)
        if not faces:
            raise CrackError(f"crack '{c.name}': its face was lost while meshing the part")
        mine = set(faces)
        bounding = gmsh.model.getBoundary([(2, f) for f in faces], combined=True,
                                          oriented=False)  # fmt: skip
        edges = sorted({abs(t) for _, t in bounding})
        # An edge on the body's surface (bounding a face there, or embedded in one where
        # the crack ends inside it) opens; the rest are fronts.
        surface = [abs(t) for v in _volumes_of(faces)
                   for _, t in gmsh.model.getBoundary([(3, v)], oriented=False)
                   if abs(t) not in mine]  # fmt: skip
        front, opened = [], []
        for e in edges:
            (opened if _on_surface(e, surface, tol) else front).append(e)
        if not front:
            raise CrackError(f"crack '{c.name}' has no front inside '{c.part}': it cuts "
                             "the part through")  # fmt: skip
        chains = _chains(front)
        for chain in chains:
            if _closed(chain):
                raise CrackError(
                    f"crack '{c.name}': its front closes on itself inside the part (an "
                    "embedded crack), which isn't written yet; let it reach a face, or cut "
                    "it by a symmetry plane", code="unsupported")  # fmt: skip
            corner = _corner(chain)
            if corner is not None:
                raise CrackError(
                    f"crack '{c.name}': its front turns {corner:.0f}° where two of its "
                    "edges meet; a front with corners (a rectangle inside the body on three "
                    "sides) isn't written: make it an ellipse, or let the rectangle cut "
                    "through", code="unsupported")  # fmt: skip
        area = sum(gmsh.model.occ.getMass(2, f) for f in faces)
        length = sum(gmsh.model.occ.getMass(1, e) for e in front)
        found = Found(faces=faces, fronts=chains, opened=opened, area=area, front_length=length)
        found.size = c.front_size.to_si() if c.front_size is not None else area / length / 10
        for k, chain in enumerate(chains, start=1):
            gmsh.model.addPhysicalGroup(1, chain, name=c.group(f"front{k}"))
        out[c.name] = found
    return out


def _in_plane(face: int, centre, n, tol: float) -> bool:
    """Whether the face's surface lies in the plane: points over its parameter range (a
    bounding box is no test once the plane is tilted)."""
    lo, hi = gmsh.model.getParametrizationBounds(2, face)
    uv = [(lo[0] + (hi[0] - lo[0]) * s, lo[1] + (hi[1] - lo[1]) * r)
          for s in (0.1, 0.5, 0.9) for r in (0.1, 0.5, 0.9)]  # fmt: skip
    points = np.reshape(gmsh.model.getValue(2, face, [x for p in uv for x in p]), (-1, 3))
    return bool(np.all(np.abs((points - centre) @ n) <= tol))


def _volumes_of(faces: list[int]) -> list[int]:
    """The volumes the crack's faces lie inside (by their centres)."""
    out = []
    for _, v in gmsh.model.getEntities(3):
        for f in faces:
            if gmsh.model.isInside(3, v, list(gmsh.model.occ.getCenterOfMass(2, f))):
                out.append(v)
                break
    return out


def _on_surface(edge: int, surface: list[int], tol: float) -> bool:
    """Whether the edge's middle lies on one of the surface faces."""
    lo, hi = gmsh.model.getParametrizationBounds(1, edge)
    mid = gmsh.model.getValue(1, edge, [(lo[0] + hi[0]) / 2])
    for f in surface:
        closest, _ = gmsh.model.getClosestPoint(2, f, mid)
        if np.linalg.norm(np.asarray(closest) - mid) <= tol:
            return True
    return False


def _chains(edges: list[int]) -> list[list[int]]:
    """The edges in connected chains, each ordered end to end."""
    ends = {e: [abs(t) for _, t in gmsh.model.getBoundary([(1, e)], oriented=False)]
            for e in edges}  # fmt: skip
    left = set(edges)
    chains = []
    while left:
        chain = [left.pop()]
        grown = True
        while grown:
            grown = False
            for e in sorted(left):
                if set(ends[e]) & set(ends[chain[-1]]):
                    chain.append(e)
                elif set(ends[e]) & set(ends[chain[0]]):
                    chain.insert(0, e)
                else:
                    continue
                left.discard(e)
                grown = True
                break
        chains.append(chain)
    return sorted(chains, key=lambda ch: min(ch))


def _closed(chain: list[int]) -> bool:
    count: dict[int, int] = {}
    for e in chain:
        for _, t in gmsh.model.getBoundary([(1, e)], oriented=False):
            count[abs(t)] = count.get(abs(t), 0) + 1
    return all(v == 2 for v in count.values())


def _tangent(edge: int, vertex: int) -> np.ndarray:
    """The edge's direction leaving `vertex`."""
    lo, hi = gmsh.model.getParametrizationBounds(1, edge)
    xyz = np.asarray(gmsh.model.getValue(0, vertex, []))
    at_lo = np.linalg.norm(np.asarray(gmsh.model.getValue(1, edge, [lo[0]])) - xyz)
    at_hi = np.linalg.norm(np.asarray(gmsh.model.getValue(1, edge, [hi[0]])) - xyz)
    t, sign = (lo[0], 1.0) if at_lo <= at_hi else (hi[0], -1.0)
    d = sign * np.asarray(gmsh.model.getDerivative(1, edge, [t]))
    return d / (np.linalg.norm(d) or 1.0)


def _corner(chain: list[int]) -> float | None:
    """The sharpest turn (degrees) where the chain's edges meet, past KINK_DEGREES."""
    worst = None
    for a, b in zip(chain, chain[1:], strict=False):
        shared = {abs(t) for _, t in gmsh.model.getBoundary([(1, a)], oriented=False)} & {
            abs(t) for _, t in gmsh.model.getBoundary([(1, b)], oriented=False)}  # fmt: skip
        for v in shared:
            turn = np.degrees(np.arccos(np.clip(-_tangent(a, v) @ _tangent(b, v), -1, 1)))
            if turn > KINK_DEGREES and (worst is None or turn > worst):
                worst = float(turn)
    return worst


def size_fields(comp, found: dict[str, Found], coarse: float, growth: float) -> list[int]:
    """Threshold fields: each front's size to six times it (the G-theta rings reach four
    to six), growing by `growth` beyond."""
    fields = []
    field = gmsh.model.mesh.field
    for c in comp.cracks:
        f = found[c.name]
        h = f.size
        distance = field.add("Distance")
        field.setNumbers(distance, "CurvesList", [e for chain in f.fronts for e in chain])
        field.setNumber(distance, "Sampling", max(20, int(f.front_length / h) * 2))
        threshold = field.add("Threshold")
        field.setNumber(threshold, "InField", distance)
        field.setNumber(threshold, "SizeMin", h)
        field.setNumber(threshold, "SizeMax", max(coarse, h))
        field.setNumber(threshold, "DistMin", 6 * h)
        field.setNumber(threshold, "DistMax", 6 * h + max(coarse - h, 0) / growth)
        fields.append(threshold)
    return fields


def split(comp, found: dict[str, Found], warnings: list[str]) -> None:
    """Give each crack's face nodes a twin on one side (Gmsh's Crack plugin, its open
    edges opened too), move the surface faces on that side at the mouth onto the twins,
    and name the lips."""
    for c in comp.cracks:
        f = found[c.name]
        centre, _e1, _e2, n = c.frame()
        before = set(gmsh.model.getEntities(2))
        crack = gmsh.model.addPhysicalGroup(2, f.faces)
        opened = gmsh.model.addPhysicalGroup(1, f.opened) if f.opened else 0
        try:
            gmsh.plugin.setNumber("Crack", "Dimension", 2)
            gmsh.plugin.setNumber("Crack", "PhysicalGroup", crack)
            gmsh.plugin.setNumber("Crack", "OpenBoundaryPhysicalGroup", opened)
            gmsh.plugin.run("Crack")
        finally:
            gmsh.model.removePhysicalGroups([(2, crack)] + ([(1, opened)] if opened else []))
        new = sorted(t for d, t in set(gmsh.model.getEntities(2)) - before)
        if not new:
            raise CrackError(f"crack '{c.name}': its face could not be split", code="mesh_failed")
        twins = _twins(f.faces, new)
        if not twins:
            raise CrackError(f"crack '{c.name}': its face could not be split", code="mesh_failed")
        side = _side_of(set(twins.values()), centre, n)
        f.twins = twins
        _follow(f, twins, side, centre, n)
        lower, upper = (f.faces, new) if side > 0 else (new, f.faces)
        gmsh.model.addPhysicalGroup(2, lower, name=c.group("lower"))
        gmsh.model.addPhysicalGroup(2, upper, name=c.group("upper"))
    # The twins are numbered after the volume's nodes but listed with their face's:
    # numbered again in the order listed, as Code_Aster numbers them (`_node_numbers`).
    gmsh.model.mesh.renumberNodes()


def _twins(old_faces: list[int], new_faces: list[int]) -> dict[int, int]:
    """Each node of the old face that the plugin twinned -> its twin (the two faces'
    elements in the same order)."""

    def nodes(faces):
        out = []
        for t in faces:
            for ns in gmsh.model.mesh.getElements(2, t)[2]:
                out += np.asarray(ns).tolist()
        return out

    a, b = nodes(old_faces), nodes(new_faces)
    return {x: y for x, y in zip(a, b, strict=False) if x != y}


def _side_of(twins: set[int], centre, n) -> float:
    """+1 when the volume elements holding twins lie where the normal points, else -1."""
    for _, v in gmsh.model.getEntities(3):
        types, _tags, nodes = gmsh.model.mesh.getElements(3, v)
        for et, ns in zip(types, nodes, strict=True):
            k = gmsh.model.mesh.getElementProperties(et)[3]
            conn = np.asarray(ns).reshape(-1, k)
            hit = np.isin(conn, list(twins)).any(axis=1)
            if hit.any():
                coords = _coords(conn[hit][:, :4])
                side = (coords.mean(axis=1) - centre) @ n
                return 1.0 if side.mean() > 0 else -1.0
    raise CrackError("a crack's twinned nodes belong to no element", code="mesh_failed")


def _coords(conn: np.ndarray) -> np.ndarray:
    ids, xyz, _ = gmsh.model.mesh.getNodes()
    order = np.argsort(ids)
    rows = order[np.searchsorted(ids, conn.ravel(), sorter=order)]
    return np.asarray(xyz).reshape(-1, 3)[rows].reshape(*conn.shape, 3)


def _follow(f: Found, twins: dict[int, int], side: float, centre, n) -> None:
    """Surface faces and edges (other than the lips) on the twins' side that use a
    twinned node use its twin: the plugin moves the volume's elements, not theirs."""
    lips = set(f.faces)
    for dim in (2, 1):
        for _, t in gmsh.model.getEntities(dim):
            if dim == 2 and t in lips:
                continue
            types, tags, nodes = gmsh.model.mesh.getElements(dim, t)
            changed, any_change = [], False
            for et, ns in zip(types, nodes, strict=True):
                k = gmsh.model.mesh.getElementProperties(et)[3]
                conn = np.asarray(ns, dtype=np.int64).reshape(-1, k)
                hit = np.isin(conn, list(twins)).any(axis=1)
                if hit.any():
                    centres = _coords(conn[hit]).mean(axis=1)
                    mine = ((centres - centre) @ n) * side > 0
                    rows = np.flatnonzero(hit)[mine]
                    for r in rows:
                        conn[r] = [twins.get(int(x), int(x)) for x in conn[r]]
                    any_change |= bool(len(rows))
                changed.append(conn)
            if any_change:
                gmsh.model.mesh.removeElements(dim, t)
                gmsh.model.mesh.addElements(dim, t, list(types), [list(x) for x in tags],
                                            [c_.ravel().tolist() for c_ in changed])  # fmt: skip


def _model_size() -> float:
    x0, y0, z0, x1, y1, z1 = gmsh.model.getBoundingBox(-1, -1)
    return float(np.linalg.norm([x1 - x0, y1 - y0, z1 - z0])) or 1.0
