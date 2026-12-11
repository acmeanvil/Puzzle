"""The FNG-ITER shutdown dose benchmark's OpenMC model as Puzzle's geometry (for
test_openmc_fng_iter.py): CSG cells to a STEP of solids, and back from bodies to cells.

The model is Peterson et al.'s (Nucl. Fusion 64 (2024) 056011), converted from SINBAD's
MCNP input (NEA-1553/55) and published with its research data (Zenodo 10660030, CC-BY
4.0). Neither is redistributed here: the test reads the files from `PUZZLE_FNG_DATA`.

- `load(xml)`: its surfaces, and its cells' materials and regions (parsed: intersection
  by juxtaposition, union by "|", complement by "~", brackets).
- `inside(region, surfaces, p)`: a point's side of a cell's region.
- `write_step(cells, surfaces, path)`: each cell as an OpenCASCADE solid, its region's
  half-spaces (planes, axis and general cylinders, spheres: a general quadric must be a
  cylinder) built within the model's box and combined by its booleans, then all fragmented
  into one conformal assembly, in metres; returns each body's cell ("body-N" in Puzzle's
  import order) by a point inside it.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

import numpy as np

CM = 0.01  # m


@dataclass
class Surface:
    kind: str
    coeffs: tuple[float, ...]

    def value(self, p) -> float:
        """The surface's function at p (cm): below zero on its negative side."""
        x, y, z = p
        c = self.coeffs
        if self.kind in ("x-plane", "y-plane", "z-plane"):
            return p["xyz".index(self.kind[0])] - c[0]
        if self.kind == "plane":
            return c[0] * x + c[1] * y + c[2] * z - c[3]
        if self.kind == "x-cylinder":
            return (y - c[0]) ** 2 + (z - c[1]) ** 2 - c[2] ** 2
        if self.kind == "y-cylinder":
            return (x - c[0]) ** 2 + (z - c[1]) ** 2 - c[2] ** 2
        if self.kind == "z-cylinder":
            return (x - c[0]) ** 2 + (y - c[1]) ** 2 - c[2] ** 2
        if self.kind == "sphere":
            return (x - c[0]) ** 2 + (y - c[1]) ** 2 + (z - c[2]) ** 2 - c[3] ** 2
        if self.kind == "quadric":
            a, b, cc, d, e, f, g, h, j, k = c
            return (a * x * x + b * y * y + cc * z * z + d * x * y + e * y * z + f * x * z
                    + g * x + h * y + j * z + k)  # fmt: skip
        raise ValueError(f"surface type {self.kind}")

    def cylinder(self) -> tuple[np.ndarray, np.ndarray, float]:
        """(a point on the axis, the axis, the radius) of a cylinder surface (cm)."""
        c = self.coeffs
        if self.kind in ("x-cylinder", "y-cylinder", "z-cylinder"):
            axis = np.eye(3)["xyz".index(self.kind[0])]
            point = np.insert(np.array(c[:2]), "xyz".index(self.kind[0]), 0.0)
            return point, axis, c[2]
        if self.kind != "quadric":
            raise ValueError(f"{self.kind} is no cylinder")
        a, b, cc, d, e, f, g, h, j, k = c
        q = np.array([[a, d / 2, f / 2], [d / 2, b, e / 2], [f / 2, e / 2, cc]])
        w, v = np.linalg.eigh(q)
        if not (abs(w[0]) < 1e-9 * abs(w[2]) and abs(w[1] - w[2]) < 1e-9 * abs(w[2])):
            raise ValueError(f"a quadric that is no circular cylinder: eigenvalues {w}")
        axis, scale = v[:, 0], w[2]
        lin = np.array([g, h, j])
        # x^T q x + lin.x + k = scale (|x - p|^2 - ((x - p).axis)^2 - r^2), p on the axis
        # nearest the origin: -2 q p = lin, solved in the plane square to the axis
        point = np.linalg.lstsq(-2 * q, lin, rcond=None)[0]
        point -= point.dot(axis) * axis
        r2 = (point @ q @ point - k) / scale
        return point, axis, float(np.sqrt(r2))


def _tokens(text: str) -> list[str]:
    return re.findall(r"\(|\)|\||~|[-+]?\d+", text)


def parse(region: str):
    """A region as a tree: ("and", [...]), ("or", [...]), ("not", x), or (surface, sign)."""
    tokens = _tokens(region)
    pos = 0

    def union():
        nonlocal pos
        parts = [inter()]
        while pos < len(tokens) and tokens[pos] == "|":
            pos += 1
            parts.append(inter())
        return parts[0] if len(parts) == 1 else ("or", parts)

    def inter():
        nonlocal pos
        parts = []
        while pos < len(tokens) and tokens[pos] not in ("|", ")"):
            parts.append(factor())
        return parts[0] if len(parts) == 1 else ("and", parts)

    def factor():
        nonlocal pos
        t = tokens[pos]
        pos += 1
        if t == "~":
            return ("not", factor())
        if t == "(":
            inner = union()
            pos += 1  # ")"
            return inner
        n = int(t)
        return (abs(n), 1 if n > 0 else -1)

    tree = union()
    if pos != len(tokens):
        raise ValueError(f"region '{region}' not wholly read")
    return tree


def load(xml: Path) -> tuple[dict[int, Surface], dict[int, tuple[str, object]]]:
    """Surfaces by id, and cells by id: (material id or "void", region tree)."""
    root = ET.parse(xml).getroot()
    surfaces = {int(s.get("id")): Surface(s.get("type"), tuple(float(x) for x in
                                                               s.get("coeffs").split()))
                for s in root.iter("surface")}  # fmt: skip
    cells = {int(c.get("id")): (c.get("material"), parse(c.get("region")))
             for c in root.iter("cell")}  # fmt: skip
    return surfaces, cells


def inside(tree, surfaces: dict[int, Surface], p) -> bool:
    kind = tree[0]
    if kind == "and":
        return all(inside(t, surfaces, p) for t in tree[1])
    if kind == "or":
        return any(inside(t, surfaces, p) for t in tree[1])
    if kind == "not":
        return not inside(tree[1], surfaces, p)
    sid, sign = tree
    return surfaces[sid].value(p) * sign > 0


def bounds(xml: Path) -> tuple[np.ndarray, np.ndarray]:
    """The model's box (cm): its vacuum boundary planes."""
    root = ET.parse(xml).getroot()
    lo, hi = np.full(3, np.inf), np.full(3, -np.inf)
    for s in root.iter("surface"):
        if s.get("boundary") == "vacuum" and s.get("type").endswith("-plane"):
            i = "xyz".index(s.get("type")[0])
            v = float(s.get("coeffs"))
            lo[i], hi[i] = min(lo[i], v), max(hi[i], v)
    return lo, hi


class _Builder:
    """OpenCASCADE solids for half-spaces within the model's box, a little larger, in m."""

    def __init__(self, surfaces, lo, hi):
        import gmsh

        self.occ = gmsh.model.occ
        self.surfaces = surfaces
        self.lo, self.hi = (np.asarray(lo) - 1.0) * CM, (np.asarray(hi) + 1.0) * CM
        self.size = self.hi - self.lo
        self.span = float(np.linalg.norm(self.size)) * 2

    def box(self):
        return [(3, self.occ.addBox(*self.lo, *self.size))]

    def half(self, sid: int, sign: int):
        s = self.surfaces[sid]
        occ = self.occ
        if s.kind.endswith("plane"):
            if s.kind == "plane":
                n = np.array(s.coeffs[:3], float)
                d = s.coeffs[3] / np.linalg.norm(n)
                n /= np.linalg.norm(n)
            else:
                n = np.eye(3)["xyz".index(s.kind[0])]
                d = s.coeffs[0]
            n = n * sign  # the side kept: n.x > d (sign +) or n.x < d
            d = d * sign
            # a slab from the plane a span's depth along n, a span each way across it
            L = self.span
            slab = occ.addBox(-L, -L, 0, 2 * L, 2 * L, L)
            z = np.array([0.0, 0.0, 1.0])
            axis = np.cross(z, n)
            angle = float(np.arccos(np.clip(z.dot(n), -1, 1)))
            if np.linalg.norm(axis) < 1e-12:
                axis = np.array([1.0, 0.0, 0.0])
            if angle > 1e-12:
                occ.rotate([(3, slab)], 0, 0, 0, *axis, angle)
            occ.translate([(3, slab)], *(n * d * CM))
            return occ.intersect([(3, slab)], self.box())[0]
        if s.kind == "sphere":
            x, y, z, r = (v * CM for v in s.coeffs)
            ball = [(3, occ.addSphere(x, y, z, r))]
            return ball if sign < 0 else occ.cut(self.box(), ball)[0]
        point, axis, r = s.cylinder()
        base = point * CM - axis * self.span
        rod = [(3, occ.addCylinder(*base, *(axis * 2 * self.span), r * CM))]
        rod = occ.intersect(rod, self.box())[0]
        return rod if sign < 0 else occ.cut(self.box(), rod)[0]

    def solid(self, tree):
        kind = tree[0]
        occ = self.occ
        if kind == "and":
            parts = [self.solid(t) for t in tree[1]]
            out = parts[0]
            for p in parts[1:]:
                if not out or not p:
                    occ.remove(out + p, recursive=True)
                    return []
                out = occ.intersect(out, p)[0]
            return out
        if kind == "or":
            parts = [p for p in (self.solid(t) for t in tree[1]) if p]
            out = parts[0] if parts else []
            for p in parts[1:]:
                out = occ.fuse(out, p)[0]
            return out
        if kind == "not":
            inner = self.solid(tree[1])
            return occ.cut(self.box(), inner)[0] if inner else self.box()
        return self.half(*tree)


def touching(cells: dict, surfaces: dict, point, eps: float = 1e-4) -> list[int]:
    """The cells a point (cm) is in or on: those holding a point a hair from it."""
    found = set()
    for d in np.array(np.meshgrid(*[[-1, 0, 1]] * 3)).reshape(3, -1).T:
        p = np.asarray(point, float) + eps * d
        found |= {cid for cid, (_, tree) in cells.items() if inside(tree, surfaces, p)}
    return sorted(found)


def write_step(cells: dict, surfaces: dict, lo, hi, path: Path,
               split: tuple[int, ...] = ()) -> tuple[dict[str, int], list]:  # fmt: skip
    """The cells as one conformal assembly in `path` (m); each body's cell by name, and
    the cells with no volume (the MCNP model has some: cell 229's cylinder never reaches
    the planes bounding it). Cells in `split` are cut in four about x = 0 and z = 0: those
    touching the origin, so the assembly has a vertex there for a point source."""
    import gmsh

    from puzzle.geometry import gmsh_session

    empty = []
    with gmsh_session("fng-csg"):
        b = _Builder(surfaces, lo, hi)
        made = {}
        for cid, (_, tree) in cells.items():
            solid = b.solid(tree)
            if not solid:
                empty.append(cid)
                continue
            if cid in split:
                pieces = []
                for sx in (-1, 1):
                    for sz in (-1, 1):
                        q = b.occ.addBox(b.lo[0] if sx < 0 else 0.0, b.lo[1],
                                         b.lo[2] if sz < 0 else 0.0, abs(b.lo[0] if sx < 0
                                         else b.hi[0]), b.size[1], abs(b.lo[2] if sz < 0
                                         else b.hi[2]))  # fmt: skip
                        pieces += b.occ.intersect(b.occ.copy(solid), [(3, q)])[0]
                b.occ.remove(solid, recursive=True)
                solid = pieces
            made[cid] = solid
        everything = [dt for s in made.values() for dt in s]
        b.occ.fragment(everything[:1], everything[1:])
        b.occ.removeAllDuplicates()
        b.occ.synchronize()
        gmsh.write(str(path))
    with gmsh_session("fng-read"):  # back as Puzzle reads it: tags in the same order
        gmsh.model.occ.importShapes(str(path), highestDimOnly=False)
        gmsh.model.occ.synchronize()
        rng = np.random.default_rng(0)
        out = {}
        for k, (_, tag) in enumerate(sorted(gmsh.model.getEntities(3), key=lambda dt: dt[1])):
            box = np.array(gmsh.model.getBoundingBox(3, tag))
            for _ in range(200):
                p = box[:3] + rng.random(3) * (box[3:] - box[:3])
                if gmsh.model.isInside(3, tag, list(p)):
                    break
            else:
                raise ValueError(f"no point found inside volume {tag}")
            at = p / CM
            owners = [cid for cid, (_, tree) in cells.items() if inside(tree, surfaces, at)]
            if len(owners) != 1:
                raise ValueError(f"volume {tag}'s point {at} cm is in cells {owners}")
            out[f"body-{k + 1}"] = owners[0]
    return out, empty
