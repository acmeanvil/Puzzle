"""Supports and loads as symbols in the view (ADR 0035), from the model, not the solver
input: one glyph set per feature, drawn on the feature's faces.

- fixed support: cones pressing on the face, blue;
- prescribed displacement: arrows along each prescribed direction, blue;
- force: one arrow at the faces' centre, along the force, red;
- pressure: arrows into the face (out of it for a negative pressure), red;
- traction: arrows on the face along it, red; body force density: one arrow along it at
  the model's centre, as gravity's; either from an imported field: the faces tinted red;
- heat flux: arrows into the face, orange; temperature and convection: the face tinted;
- flow: inlet arrows into the face, outlet arrows out of it, green; walls and symmetry
  tinted;
- electromagnetics and custom equations: the face tinted;
- ports (ADR 0111): the face tinted purple, labelled "Port n" in the numbering the
  solver gets (lumped and wave ports together, in the order of the features), with an
  arrow across the face along the port's direction (a lumped port's, conductor to
  conductor; a wave port's E where given), red when the port is excited; a surface
  current's arrow along its flow.

Symbols are sized to the model (a fraction of its diagonal), never to the load: sizes
by value mislead when loads differ by orders of magnitude. At most `per_face` symbols
per face, spread over it.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from puzzle.look import LIGHT as _VIEW
from puzzle.mesh.adjacency import CORNERS
from puzzle.mesh.mesh import Mesh

# The colours are the theme's tokens (ADR 0045; `puzzle.look`, no Qt), the light
# set's, since the 3D view stays light in every theme.
BLUE, RED, ORANGE, GREEN, GREY, PURPLE = _VIEW.symbols
# Bolts (ADR 0050): a colour of their own, brass by default, apart from loads, supports
# and parts; Settings > Geometry > Bolt colour changes it.
BOLT = _VIEW.bolt


def bolt_look() -> dict:
    """A bolt's colour, opacity and outline from Settings > Geometry."""
    from puzzle.settings import current

    try:
        prefs = current()
        return {"opacity": float(prefs.get("geometry.bolt_opacity")),
                "edges": bool(prefs.get("geometry.bolt_edges"))}  # fmt: skip
    except Exception:  # noqa: BLE001 - no settings: the defaults
        return {"opacity": 0.5, "edges": True}


def bolt_colour() -> str:
    from puzzle.settings import current

    try:
        return current().get("geometry.bolt_colour") or BOLT
    except Exception:  # noqa: BLE001 - no settings (a bare script): the default
        return BOLT


TINTS = {
    "temperature": ORANGE,
    "convection": ORANGE,
    "wall": GREY,
    "symmetry": GREY,
    "antisymmetry": GREY,  # ADR 0081
    "electric_potential": PURPLE,
    "ground": PURPLE,
    "surface_charge": PURPLE,
    "coil_start": PURPLE,
    "coil_end": PURPLE,
    "magnetic_insulation": PURPLE,
    "magnetic_symmetry": PURPLE,
    "stranded_coil": PURPLE,
    "dirichlet": GREY,
    "elastic_support": BLUE,
    "node_spring": BLUE,  # frames (ADR 0079)
    "compression_only_support": BLUE,
    "bolt_pretension": RED,
    "bolt_adjustment": RED,
    "neumann": GREY,
    "coil_current": PURPLE,
}


@dataclass
class Glyphs:
    """One feature's symbols: arrows or cones at `points` along `directions` (unit
    vectors, pointing where the symbol points), the `faces` tinted, or a tube from the
    first point to the second (a fastener)."""

    feature: str  # readable: "Force on Bar/Tip"
    kind: str  # "arrow", "cone" or "tint"
    colour: str
    points: np.ndarray = field(default_factory=lambda: np.zeros((0, 3)))
    directions: np.ndarray = field(default_factory=lambda: np.zeros((0, 3)))
    faces: list = field(default_factory=list)
    radius: float = 0.0  # a tube's (a fastener's)
    opacity: float = 1.0
    edges: bool = False  # outline a tube or hex (a bolt's) with lines
    label: str = ""  # text pinned at `label_at` (a port's number)
    label_at: np.ndarray | None = None
    length: float = 0.0  # an "across" arrow's (most of its face), else the model's size


def _face_samples(mesh: Mesh, faces, per_face: int):
    """Points spread over the faces, with each one's outward normal."""
    order = np.argsort(mesh.node_ids)
    tags = {t for d, t in faces if d == 2}
    centre = mesh.coords.mean(axis=0)
    pts, normals = [], []
    for b in mesh.blocks:
        if b.dim != 2 or b.entity[1] not in tags or b.element not in CORNERS:
            continue
        corners = b.connectivity[:, : CORNERS[b.element]]
        xyz = mesh.coords[order[np.searchsorted(mesh.node_ids, corners.ravel(), sorter=order)]]
        xyz = xyz.reshape(len(corners), -1, 3)
        c = xyz.mean(axis=1)
        n = np.cross(xyz[:, 1] - xyz[:, 0], xyz[:, 2] - xyz[:, 0])
        n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-300)
        flip = np.einsum("ij,ij->i", n, c - centre) < 0  # outward, roughly
        n[flip] *= -1
        step = max(1, len(c) // per_face)
        pts.append(c[::step][:per_face])
        normals.append(n[::step][:per_face])
    if not pts:
        return np.zeros((0, 3)), np.zeros((0, 3))
    return np.concatenate(pts), np.concatenate(normals)


def _vector(values: dict, keys=("x", "y", "z")) -> np.ndarray | None:
    v = np.array([values[k].to_si() if k in values else 0.0 for k in keys])
    return v if np.any(v) else None


def symbols(
    component,
    mesh: Mesh,
    entities_of,
    only: int | None = None,
    per_face: int = 10,
    project=None,
    skip=frozenset(),
    skip_bolts=frozenset(),
):
    """Glyph sets for the component's features (`only`: the n-th feature over all its
    physics; `skip`: those numbers left out, hidden in the view; `skip_bolts`: bolts left
    out, by name). `entities_of(selection)` gives a selection's (dim, tag) faces;
    `project` resolves features given in local axes (ADR 0037), drawn along those axes."""
    from puzzle.labels import label

    out: list[Glyphs] = []
    ports = _port_numbers(component)
    n = -1
    for ph in component.physics:
        for f in ph.features:
            n += 1
            if (only is not None and n != only) or (only is None and n in skip):
                continue
            faces = [e for e in entities_of(f.selection) if e[0] == 2]
            name = f"{label(f.type)} on {f.selection}"
            pts, normals = _face_samples(mesh, faces, per_face)
            if f.type in (*PORTS, "surface_current"):
                every, normals = _face_samples(mesh, faces, 10**9)  # the face's whole extent
                out += _port_symbols(f, name, faces, every, normals, project, ports.get(id(f)))
            elif f.type == "fixed":
                out.append(Glyphs(name, "cone", BLUE, pts, -normals))
            elif f.type == "displacement":
                frames = _frames(project, f, pts)
                for i, axis in enumerate("xyz"):
                    if axis in f.values:  # a prescribed component, whatever its value
                        sign = np.sign(f.values[axis].to_si()) or 1.0
                        out.append(Glyphs(name, "arrow", BLUE, pts, sign * frames[:, :, i]))
            elif f.type == "force":
                v = _vector(f.values)
                if v is not None and f.axes is not None and len(pts):
                    v = _frames(project, f, pts.mean(axis=0)[None])[0] @ v
                if v is not None and len(pts):
                    d = v / np.linalg.norm(v)
                    out.append(Glyphs(name, "arrow", RED, pts.mean(axis=0)[None], d[None]))
            elif f.type in ("gravity", "acceleration", "rotation"):
                out.append(_body_symbol(f, name, mesh))
            elif f.type in ("body_force", "traction"):  # ADR 0044: uniform, or a field's
                keys = ("fx", "fy", "fz") if f.type == "body_force" else ("tx", "ty", "tz")
                v = None if f.fields else _vector(f.values, keys)
                if v is not None and f.type == "body_force":  # one arrow, as gravity's
                    d = (v / np.linalg.norm(v))[None]
                    out.append(Glyphs(name, "arrow", RED, mesh.coords.mean(axis=0)[None], d))
                elif v is not None and len(pts):  # arrows on the faces along the traction
                    d = np.tile(v / np.linalg.norm(v), (len(pts), 1))
                    out.append(Glyphs(name, "arrow", RED, pts, d))
                elif faces:  # from a field: the faces tinted (its values vary)
                    out.append(Glyphs(name, "tint", RED, faces=faces))
            elif f.type in ("remote_force", "remote_force_rigid") and len(pts):
                from puzzle.adapters.common import remote_values

                force, moment, point = remote_values(f)
                at = (point if point is not None else pts.mean(axis=0))[None]
                v, colour = (force, RED) if np.any(force) else (moment, PURPLE)
                if np.any(v):
                    out.append(Glyphs(name, "arrow", colour, at, (v / np.linalg.norm(v))[None]))
            elif f.type == "remote_displacement":
                out.append(Glyphs(name, "tint", BLUE, faces=faces))
            elif f.type in ("pressure", "heat_flux", "velocity_inlet", "pressure_outlet"):
                key = {"pressure": "p", "heat_flux": "q", "velocity_inlet": "U"}.get(f.type)
                value = f.values[key].to_si() if key and key in f.values else 1.0
                inward = -normals if value >= 0 else normals
                if f.type == "pressure_outlet":
                    inward = normals
                colour = {"pressure": RED, "heat_flux": ORANGE}.get(f.type, GREEN)
                out.append(Glyphs(name, "arrow", colour, pts, inward))
            else:
                out.append(Glyphs(name, "tint", TINTS.get(f.type, GREY), faces=faces))
    if only is None:
        out += _fastener_symbols(component, mesh, project, skip_bolts)
    return out


PORTS = ("lumped_port", "wave_port", "floquet_port")


def _port_numbers(component) -> dict:
    """{id(feature): n}: ports numbered as Palace's input numbers them (ADR 0111), lumped
    and wave together in the order of the features, per physics."""
    out = {}
    for ph in component.physics:
        k = 0
        for f in ph.features:
            if f.type in PORTS:
                k += 1
                out[id(f)] = k
    return out


def _darker(colour: str, by: float = 0.55) -> str:
    """#rrggbb scaled toward black."""
    return "#" + "".join(f"{int(int(colour[i : i + 2], 16) * by):02x}" for i in (1, 3, 5))


def _port_symbols(f, name, faces, pts, normals, project, number) -> list[Glyphs]:
    """A port's face tinted and labelled, and an arrow across it along its direction
    (turned into the face's plane, from its centre); a surface current's arrow."""
    if not len(pts):
        return []
    centre = pts.mean(axis=0)
    excited = "excited" in f.values and bool(f.values["excited"].to_si())
    colour = RED if excited else _darker(PURPLE)  # seen against the purple tint
    out = []
    if f.type != "surface_current":
        text = f"Port {number}"
        if f.type == "lumped_port":
            r = f.values["R"].to_si() if "R" in f.values else 50.0
            text += f" · {r:.4g} Ω"
        elif f.type == "floquet_port":  # ADR 0111: a plane wave's polarization
            from puzzle.model.catalog import POLARIZATIONS

            code = int(f.values["polarization"].value) if "polarization" in f.values else 1
            text += f" · {POLARIZATIONS.get(code, ('TE', ''))[0]}"
            theta = f.values["theta"].value if "theta" in f.values else 0.0
            if excited and theta:
                text += f" at {theta:g}°"
        else:
            mode = int(f.values["mode"].to_si()) if "mode" in f.values else 1
            text += f" · mode {mode}"
        if excited:
            text += " · excited"
        out.append(Glyphs(name, "tint", PURPLE, faces=faces, label=text, label_at=centre))
    v = _vector(f.values)
    if v is not None:
        if f.axes is not None:
            v = _frames(project, f, centre[None])[0] @ v
        normal = normals.mean(axis=0)
        normal /= np.linalg.norm(normal) or 1.0
        v = v - (v @ normal) * normal  # across the face
        if np.linalg.norm(v) > 1e-12:
            d = v / np.linalg.norm(v)
            # across most of the face: its element centres' spread along the direction
            # (an element short of the face's own) plus one element's share
            along = (pts - centre) @ d
            spread = float(np.ptp(along)) * (1 + 1 / max(1.0, np.sqrt(len(pts))))
            lifted = centre + 0.03 * spread * normal  # off the tinted face, to be seen
            out.append(Glyphs(name, "across", colour, lifted[None], d[None],
                              length=0.8 * spread))  # fmt: skip
    return out


def _fastener_symbols(component, mesh: Mesh, project=None, skip=frozenset()) -> list[Glyphs]:
    """Each fastener (ADR 0027) as a tube of its diameter between its ends' centres, in
    the bolts' own colour; a bolt of a type (ADR 0050) takes the type's diameter when the
    project is given, and is drawn with its head and nut (hex prisms on the plates'
    outer faces, as its joint style puts them: none on a tapped thread or the ground).
    Drawing only: a beam bolt's head and nut are no part of its analysis."""
    from puzzle.bolts import resolve

    bolts = [c if project is None else resolve(project, c)
             for c in getattr(component, "connectors", []) if c.name not in skip]  # fmt: skip
    if not bolts:
        return []
    # Kept on the mesh for these bolts, their types' sizes and the look: every selection
    # in the tree and every result shown drew them anew (0.12 s for ten bolts at 200k
    # nodes, 4 s before the mesh kept its faces).
    types = [project.objects.get(c.type) for c in bolts if project is not None and c.type]
    key = repr(([c.model_dump(mode="json") for c in bolts],
                [t.model_dump(mode="json") for t in types if t is not None],
                sorted(mesh.groups), bolt_colour(), bolt_look()))  # fmt: skip
    kept = mesh.__dict__.setdefault("_fastener_symbols", {})
    if key not in kept:
        if len(kept) > 8:
            kept.clear()
        kept[key] = _draw_fasteners(bolts, mesh, project)
    return list(kept[key])


def _draw_fasteners(bolts, mesh: Mesh, project) -> list[Glyphs]:
    from puzzle.adapters.common import fastener_ends

    out = []
    for c in bolts:
        try:
            ends = fastener_ends(c, mesh, c.name)
        except Exception:  # an end not meshed yet, or not a face: nothing to draw
            continue
        d = c.diameter.to_si() if c.diameter is not None else 0.01
        a, b = (e.centre for e in ends)
        out.append(
            Glyphs(
                f"Fastener {c.name}",
                "tube",
                bolt_colour(),
                np.array([a, b]),
                radius=d / 2,
                **bolt_look(),
            )  # fmt: skip
        )
        out += _head_and_nut(project, c, mesh, ends, d)
    return out


def _face_axis(mesh: Mesh, selection: str):
    """A bolt end face's axis from its normals: a flat annulus's normal, or the axis of a
    hole wall (square to all its normals)."""
    from puzzle.adapters.common import support_nodes

    group = mesh.groups.get(selection)
    if group is None or group.dim != 2:
        return None
    _ids, areas, normals = support_nodes(group, mesh)
    _u, sv, vt = np.linalg.svd(areas[:, None] * normals, full_matrices=False)
    return vt[0] if sv[0] > 3 * sv[1] else vt[-1]


def _head_and_nut(project, c, mesh, ends, d: float) -> list[Glyphs]:
    """The hex head and nut a bolt shows, in schematic proportions (ISO 4017/4032: head
    0.7 d high, nut 0.85 d, across flats from the bearing diameter)."""
    from puzzle.bolts import JOINTS
    from puzzle.model.schema import BoltType

    a, b = ends
    if np.linalg.norm(b.centre - a.centre) < 1e-12:
        return []
    axis = (b.centre - a.centre) / np.linalg.norm(b.centre - a.centre)
    true = _face_axis(mesh, c.source)  # the hole's own axis, not centre to centre
    if true is not None:
        axis = true if true @ axis >= 0 else -true
    btype = project.objects.get(c.type) if project is not None and c.type is not None else None
    bearing = (btype.bearing_diameter.to_si() if isinstance(btype, BoltType)
               and btype.bearing_diameter is not None else 1.6 * d)  # fmt: skip
    across = bearing / 0.9  # dw is about 0.9 s
    kinds = JOINTS.get(c.joint or "hole_walls", ("wall", "wall"))
    if c.joint in (None, "hole_walls"):  # a plain bolt: a head and a nut all the same
        kinds = ("head", "nut")
    out = []
    for end, kind, outward in ((a, kinds[0], -axis), (b, kinds[1], axis)):
        if kind not in ("head", "nut") or not len(end.nodes):  # a thread, or the ground
            continue
        s = (mesh.node_coords(end.nodes) - end.centre) @ outward
        mouth = end.centre + float(s.max()) * outward
        height = (0.7 if kind == "head" else 0.85) * d
        out.append(Glyphs(f"Fastener {c.name} {kind}", "hex", bolt_colour(),
                          np.array([mouth, mouth + height * outward]),
                          radius=across / np.sqrt(3), **bolt_look()))  # fmt: skip
    return out


def _frames(project, f, pts) -> np.ndarray:
    """(n, 3, 3) axes at the points: the feature's local axes, else global."""
    axes = project.objects.get(f.axes) if project is not None and f.axes else None
    if axes is None:
        return np.tile(np.eye(3), (len(pts), 1, 1))
    if axes.derived():  # ADR 0049: from geometry or a part; the root is the cwd here
        from puzzle.axes import absolute
        from puzzle.errors import PuzzleError

        try:
            axes = absolute(project, axes)
        except (PuzzleError, OSError):
            return np.tile(np.eye(3), (len(pts), 1, 1))  # drawn global until it resolves
    return axes.frames(pts) if len(pts) else np.zeros((0, 3, 3))


def _body_symbol(f, name: str, mesh: Mesh) -> Glyphs:
    """A body load (ADR 0037): one arrow at the model's centre along the load (gravity's
    pull, an acceleration's inertia), or along a rotation's axis."""
    from puzzle.adapters.common import body_load

    load = body_load(f)
    centre = mesh.coords.mean(axis=0)
    if load.uniform is not None:
        d = np.asarray(load.uniform, float)
        d = d / (np.linalg.norm(d) or 1.0)
        return Glyphs(name, "arrow", RED, centre[None], d[None])
    return Glyphs(
        name, "arrow", PURPLE, np.asarray(load.centre, float)[None], np.asarray(load.axis)[None]
    )
