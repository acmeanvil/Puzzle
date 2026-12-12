"""A level set on MOOSE (ADR 0111, MOOSE's other modules: level_set).

An interface carried by a velocity: Olsson and Kreiss's conservative level set phi, a
smoothed step from 0 outside to 1 inside, phi = 1 / (1 + exp(-d / eps)) for a signed
distance d (positive inside) and an interface thickness eps, advected by

    d(phi)/dt + v . grad(phi) = 0

(MOOSE's `LevelSetAdvection`, stabilised by SUPG: `LevelSetTimeDerivativeSUPG`,
`LevelSetAdvectionSUPG`), and after each time step reinitialised by Olsson, Kreiss and
Zahedi's equation in pseudo-time, which keeps the profile's thickness and the content
∫ phi dV (`LevelSetOlssonReinitialization` in a `LevelSetReinitializationMultiApp`, the
sub-application `reinit.i` on the same mesh, stopped by `LevelSetOlssonTerminator`).

- The starting interface is drawn as bodies (`initially_inside`): Puzzle works out each
  node's signed distance to the faces between those bodies and the rest (`initial`),
  so phi starts as the smooth profile about the drawn shape.
- The velocity is typed (the physics' `velocity_x`, `_y`, `_z`: expressions of x, y, z
  and t in SI, MOOSE's parsed functions) or a flow study's, handed over by a transfer
  (role load, field velocity; the nodes' values in `points.csv`).
- Nodal values reach MOOSE through `points.csv` read by `PropertyReadFile` as nearest
  points (exact at the nodes; libMesh renumbers the nodes it reads, so by-id rows land
  on the wrong ones): the starting phi, and a transferred velocity.
- `level_set_value` holds phi on a face (where the tracked phase flows in).

Results (`output._level_set`): `level_set` (phi) at the nodes, and per output time the
volume enclosed (phi > 1/2, each tetrahedron clipped where its linear phi crosses),
its centroid and the content ∫ phi dV, worked out by Puzzle (`enclosed`): MOOSE's
`LevelSetVolume` counts whole elements.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np

from puzzle.adapters.common import InputError
from puzzle.model.catalog import PHYSICS_DEFAULTS

FEATURES = frozenset({"initially_inside", "level_set_value"})
PHI, PHI0 = "phi", "phi_0"  # MOOSE's variables
VELOCITY = "velocity"
SUB = "reinit"  # the reinitialisation's input, `reinit.i`
POINTS = "points.csv"
TETS = "levelset.npz"  # the tetrahedra, for the enclosed volume (`output._level_set`)
# the reinitialisation in pseudo-time (a length): steps of eps / 10, at most ten, as
# MOOSE's own vortex example; stopped once a step changes phi by under `TERMINATE` (the
# nodal vector's 2-norm: `LevelSetOlssonTerminator` divides it by the step, so its `tol`
# is written as TERMINATE / step, the same whatever the model's size)
REINIT_DT, REINIT_STEPS, TERMINATE = 0.1, 10, 1e-4
# Newton's absolute floor: a change of phi this small over the whole model in a step
# counts as none (the residual is in m³/s; in SI it sits far under 1e-12)
FLOOR = 1e-13
AXES = "xyz"


def settings(physics) -> dict:
    """The velocity's expressions (text, SI: x, y, z in m, t in s) and the interface
    thickness eps in m (0: the mesh's element size)."""
    out: dict = {}
    for key, (value, unit) in PHYSICS_DEFAULTS["level_set"].items():
        given = physics.settings.get(key)
        if unit is None:
            out[key] = str(value if given is None else given).strip() or "0"
            continue
        if given is None:
            from puzzle.model.schema import Quantity

            given = Quantity(value=value, unit=unit)
        out[key] = float(given.to_si() if hasattr(given, "to_si") else given)
    if out["interface_thickness"] < 0:
        raise InputError("a level set's interface thickness is zero (the element size) or "
                         "more", code="invalid_input")  # fmt: skip
    return out


def typed(s: dict) -> bool:
    """Whether the physics types a velocity (any component not zero)."""
    return any(s[f"velocity_{a}"] not in ("0", "0.0") for a in AXES)


def tetrahedra(mesh) -> np.ndarray:
    """Every volume element as a row of its corners' node indices (Puzzle's order)."""
    index = {int(n): i for i, n in enumerate(mesh.node_ids)}
    rows = []
    for b in mesh.blocks:
        if b.dim != 3:
            continue
        if not b.element.startswith("tet"):
            raise InputError("MOOSE's level set is written on tetrahedra so far",
                             code="unsupported")  # fmt: skip
        rows.append(np.vectorize(index.__getitem__, otypes=[np.int64])(b.connectivity[:, :4]))
    return np.concatenate(rows)


def element_size(coords: np.ndarray, tets: np.ndarray) -> float:
    """The mean edge length of the tetrahedra."""
    pairs = [(0, 1), (0, 2), (0, 3), (1, 2), (1, 3), (2, 3)]
    lengths = [np.linalg.norm(coords[tets[:, i]] - coords[tets[:, j]], axis=1) for i, j in pairs]
    return float(np.mean(lengths))


def _closest_on_triangles(p: np.ndarray, a: np.ndarray, b: np.ndarray, c: np.ndarray):
    """The closest point to each p on its triangle (a, b, c), all (n, 3): Ericson's
    Real-Time Collision Detection 5.1.5, its regions as masks."""
    ab, ac, ap = b - a, c - a, p - a
    d1, d2 = (ab * ap).sum(1), (ac * ap).sum(1)
    bp = p - b
    d3, d4 = (ab * bp).sum(1), (ac * bp).sum(1)
    cp = p - c
    d5, d6 = (ab * cp).sum(1), (ac * cp).sum(1)
    va = d3 * d6 - d5 * d4
    vb = d5 * d2 - d1 * d6
    vc = d1 * d4 - d3 * d2
    with np.errstate(divide="ignore", invalid="ignore"):
        denom = 1.0 / (va + vb + vc)
        v, w = vb * denom, vc * denom
        out = a + ab * v[:, None] + ac * w[:, None]  # inside the face
        # edges
        t_ab = d1 / (d1 - d3)
        t_ac = d2 / (d2 - d6)
        t_bc = (d4 - d3) / ((d4 - d3) + (d5 - d6))
    on_bc = (va <= 0) & ((d4 - d3) >= 0) & ((d5 - d6) >= 0)
    out = np.where(on_bc[:, None], b + (c - b) * t_bc[:, None], out)
    on_ac = (vb <= 0) & (d2 >= 0) & (d6 <= 0)
    out = np.where(on_ac[:, None], a + ac * t_ac[:, None], out)
    on_ab = (vc <= 0) & (d1 >= 0) & (d3 <= 0)
    out = np.where(on_ab[:, None], a + ab * t_ab[:, None], out)
    # corners
    out = np.where(((d6 >= 0) & (d5 <= d6))[:, None], c, out)
    out = np.where(((d3 >= 0) & (d4 <= d3))[:, None], b, out)
    out = np.where(((d1 <= 0) & (d2 <= 0))[:, None], a, out)
    return out


NEAREST = 24  # triangles tried per node, the nearest by their centres


def signed_distance(coords: np.ndarray, tets: np.ndarray, inside: np.ndarray) -> np.ndarray:
    """Each node's distance to the faces between the tetrahedra marked `inside` and the
    rest, positive inside: the drawn interface. A node on it is at 0."""
    from scipy.spatial import cKDTree

    faces = np.concatenate([tets[:, [0, 1, 2]], tets[:, [0, 1, 3]], tets[:, [0, 2, 3]],
                            tets[:, [1, 2, 3]]])  # fmt: skip
    owner = np.tile(inside, 4)
    key = np.sort(faces, axis=1)
    _, first, back, counts = np.unique(key, axis=0, return_index=True, return_inverse=True,
                                       return_counts=True)  # fmt: skip
    back = back.ravel()
    seen_in = np.zeros(len(first), bool)
    seen_out = np.zeros(len(first), bool)
    np.logical_or.at(seen_in, back, owner)
    np.logical_or.at(seen_out, back, ~owner)
    between = seen_in & seen_out & (counts == 2)
    tris = key[first[between]]
    if not len(tris):
        raise InputError("a level set's starting bodies have no face against the rest of the "
                         "model: mark some bodies, not all, as initially inside, meshed with "
                         "the rest (shared faces)", code="invalid_input")  # fmt: skip
    a, b, c = coords[tris[:, 0]], coords[tris[:, 1]], coords[tris[:, 2]]
    tree = cKDTree((a + b + c) / 3)
    k = min(NEAREST, len(tris))
    _, near = tree.query(coords, k=k)
    near = near.reshape(len(coords), k)
    best = np.full(len(coords), np.inf)
    for j in range(k):
        t = near[:, j]
        q = _closest_on_triangles(coords, a[t], b[t], c[t])
        best = np.minimum(best, np.linalg.norm(coords - q, axis=1))
    on = np.zeros(len(coords), bool)
    on[tris.ravel()] = True
    in_nodes = np.zeros(len(coords), bool)
    in_nodes[tets[inside].ravel()] = True
    sign = np.where(in_nodes & ~on, 1.0, -1.0)
    return np.where(on, 0.0, sign * best)


def profile(d: np.ndarray, eps: float) -> np.ndarray:
    """Olsson's smoothed step: 1 inside, 0 outside, 1/2 on the interface."""
    return 0.5 * (1.0 + np.tanh(d / (2.0 * eps)))  # = 1 / (1 + exp(-d / eps)), no overflow


def initial(project, comp, mesh, features, eps: float | None = None):
    """The starting phi at every node (Puzzle's node order), the tetrahedra and eps (the
    setting, else the mean edge length)."""
    coords = np.asarray(mesh.coords, float)
    tets = tetrahedra(mesh)
    if eps is None or eps <= 0:
        eps = element_size(coords, tets)
    marked = {f.selection for f in features if f.type == "initially_inside"}
    if not marked:
        raise InputError("a level set needs where its phase starts: mark bodies as "
                         "initially inside", code="invalid_input")  # fmt: skip
    index = {int(n): i for i, n in enumerate(mesh.node_ids)}
    in_tet = np.zeros(len(tets), bool)
    by_corners = {tuple(sorted(r)): i for i, r in enumerate(tets.tolist())}
    for sel in marked:
        group = mesh.groups.get(sel)
        if group is None:
            raise InputError(f"no body '{sel}' in the mesh", code="invalid_input", path=sel)
        for b in group.blocks(mesh):
            if b.dim != 3:
                continue
            for row in b.connectivity[:, :4]:
                i = by_corners.get(tuple(sorted(index[int(n)] for n in row)))
                if i is not None:
                    in_tet[i] = True
    if in_tet.all():
        raise InputError("every body is initially inside: a level set's phase starts in some "
                         "bodies and not others", code="invalid_input")  # fmt: skip
    return profile(signed_distance(coords, tets, in_tet), eps), tets, eps


def _clip(p: np.ndarray, s: np.ndarray) -> tuple[float, np.ndarray]:
    """The volume and first moment of the part of tetrahedron p (4, 3) where its linear
    s (4,) is positive."""

    def cut(i, j):
        return p[i] + (s[i] / (s[i] - s[j])) * (p[j] - p[i])

    def tet(q):
        v = abs(np.linalg.det(np.array([q[1] - q[0], q[2] - q[0], q[3] - q[0]]))) / 6.0
        return v, v * np.mean(q, axis=0)

    pos = [i for i in range(4) if s[i] > 0]
    neg = [i for i in range(4) if s[i] <= 0]
    if len(pos) == 4:
        return tet(p)
    if not pos:
        return 0.0, np.zeros(3)
    if len(pos) == 1:
        a = pos[0]
        return tet([p[a]] + [cut(a, j) for j in neg])
    if len(pos) == 3:
        v, m = tet(p)
        d = neg[0]
        vo, mo = tet([p[d]] + [cut(d, j) for j in pos])
        return v - vo, m - mo
    a, b = pos
    c, d = neg
    A = [p[a], cut(a, c), cut(a, d)]
    B = [p[b], cut(b, c), cut(b, d)]
    out_v, out_m = 0.0, np.zeros(3)
    for q in ([A[0], A[1], A[2], B[0]], [A[1], A[2], B[0], B[1]], [A[2], B[0], B[1], B[2]]):
        v, m = tet(q)
        out_v, out_m = out_v + v, out_m + m
    return out_v, out_m


def enclosed(coords: np.ndarray, tets: np.ndarray, phi: np.ndarray) -> dict:
    """The volume where phi > 1/2 (each tetrahedron clipped by its linear phi), its
    centroid, and the content ∫ phi dV."""
    p = coords[tets]
    vol = np.abs(np.linalg.det(p[:, 1:] - p[:, :1])) / 6.0
    s = phi[tets] - 0.5
    full = (s > 0).all(axis=1)
    cut = (s > 0).any(axis=1) & ~full
    volume = float(vol[full].sum())
    moment = (vol[full, None] * p[full].mean(axis=1)).sum(axis=0)
    for i in np.flatnonzero(cut):
        v, m = _clip(p[i], s[i])
        volume += v
        moment = moment + m
    content = float((vol * phi[tets].mean(axis=1)).sum())
    centre = moment / volume if volume > 0 else np.full(3, np.nan)
    return {"volume": volume, "centroid": centre, "content": content}


def floor(volume: float, dt: float) -> float:
    return FLOOR * volume / dt


def write(inp, workdir: Path, project, comp, step, features, names: dict[str, str], mesh,
          order: str, velocity=None) -> dict:  # fmt: skip
    """The level set, its velocity, starting values, held faces and the reinitialisation
    (its own input, `reinit.i`) into `inp` (the executioner is the caller's). `velocity`:
    a transferred velocity (a nodal `Field` on this mesh), else the typed expressions.
    Returns what the reader needs."""
    physics = next(p for p in comp.physics if p.type == "level_set")
    if step.type != "transient":
        raise InputError(f"a level set moves in time: a transient step, not {step.type}",
                         code="unsupported")  # fmt: skip
    if order != "FIRST":
        raise InputError("MOOSE's level set is written on first-order tetrahedra so far",
                         code="unsupported")  # fmt: skip
    s = settings(physics)
    if velocity is not None and typed(s):
        raise InputError("a level set's velocity is typed or transferred from a flow study, "
                         "not both: clear the typed one", code="invalid_input")  # fmt: skip
    phi0, tets, eps = initial(project, comp, mesh, features, s["interface_thickness"])
    columns = [phi0[:, None]]
    if velocity is not None:
        at = velocity.at(mesh.node_ids)
        if at.shape[1] != 3 or not np.isfinite(at).all():
            raise InputError("a transferred velocity is a vector at every node",
                             code="invalid_input")  # fmt: skip
        columns.append(at)
    values = np.column_stack([mesh.coords, *columns])
    np.savetxt(workdir / POINTS, values, delimiter=",", fmt="%.17g")
    np.savez(workdir / TETS, tets=tets)
    inp["UserObjects"].block("points", type="PropertyReadFile", prop_file_name=POINTS,
                             read_type="voronoi", nprop=values.shape[1],
                             nvoronoi=len(values))  # fmt: skip
    functions = inp["Functions"]

    def column(name: str, k: int) -> str:
        # the k-th value after x, y, z: a Voronoi read keeps a row's coordinates among its
        # properties (nprop counts them, column_number 0 is x)
        functions.block(name, type="PiecewiseConstantFromCSV", read_prop_user_object="points",
                        read_type="voronoi", column_number=3 + k)  # fmt: skip
        return name

    variables = inp["Variables"]
    variables.block(PHI, order=order, family="LAGRANGE")
    inp["ICs"].block(PHI, type="FunctionIC", variable=PHI, function=column("phi_start", 0))
    inp["AuxVariables"].block(VELOCITY, order=order, family="LAGRANGE_VEC")
    if velocity is not None:
        symbols = [column(f"v_{a}", 1 + i) for i, a in enumerate(AXES)]
        functions.block("advecting", type="ParsedVectorFunction", symbol_names="'vx vy vz'",
                        symbol_values=f"'{' '.join(symbols)}'", expression_x="vx",
                        expression_y="vy", expression_z="vz")  # fmt: skip
        when = "initial"  # a steady flow's: read once (the nearest-point search is slow)
    else:
        shift = _midpoint(step)
        typed_at = {f"expression_{a}": f"'{_at_time(s[f'velocity_{a}'], shift)}'" for a in AXES}
        functions.block("advecting", type="ParsedVectorFunction", **typed_at)
        when = "'initial timestep_begin'"
    inp["AuxKernels"].block(VELOCITY, type="VectorFunctionAux", variable=VELOCITY,
                            function="advecting", execute_on=when)  # fmt: skip
    kernels = inp["Kernels"]
    kernels.block("rate", type="TimeDerivative", variable=PHI)
    kernels.block("advection", type="LevelSetAdvection", variable=PHI, velocity=VELOCITY)
    kernels.block("rate_supg", type="LevelSetTimeDerivativeSUPG", variable=PHI,
                  velocity=VELOCITY)  # fmt: skip
    kernels.block("advection_supg", type="LevelSetAdvectionSUPG", variable=PHI,
                  velocity=VELOCITY)  # fmt: skip
    for i, f in enumerate(f for f in features if f.type == "level_set_value"):
        value = float(f.values["phi"].to_si()) if "phi" in f.values else 0.0
        inp["BCs"].block(f"level_set_value_{i + 1}", type="DirichletBC", variable=PHI,
                         boundary=names[f.selection], value=value)  # fmt: skip
    inp["Problem"].set(type="LevelSetProblem")
    inp["MultiApps"].block(SUB, type="LevelSetReinitializationMultiApp",
                           input_files=f"{SUB}.i", execute_on="timestep_end")  # fmt: skip
    transfers = inp["Transfers"]
    for name, source, target, way in (("to_reinit", PHI, PHI, "to_multi_app"),
                                      ("to_reinit_start", PHI, PHI0, "to_multi_app"),
                                      ("from_reinit", PHI, PHI, "from_multi_app")):  # fmt: skip
        transfers.block(name, type="MultiAppCopyTransfer", source_variable=source,
                        variable=target, execute_on="timestep_end", **{way: SUB})  # fmt: skip
    _reinit_input(workdir, order, eps)
    inp["Preconditioning"].block("smp", type="SMP", full=True)
    return {"level_set": True, "eps": eps}


def _midpoint(step) -> float:
    """How far before a step's end a typed velocity is taken: half the step under
    Crank-Nicolson, else 0. The auxiliary velocity is worked out at the start of each
    step at its new time and used through the whole step; Crank-Nicolson wants it at
    the midpoint, and at the end it carried Olsson's swirl back short by dt v(0) (the
    disc 9.4 um short against dt v0 = 8.4 um)."""
    from puzzle.adapters.common import time_settings

    if step.settings.get("time_scheme", "backward_euler") != "crank_nicolson":
        return 0.0
    return time_settings(step)[0] / 2


def _at_time(expression: str, shift: float) -> str:
    """`expression` with its time t taken `shift` seconds earlier."""
    import re

    if not shift:
        return expression
    return re.sub(r"(?<![A-Za-z0-9_.])t(?![A-Za-z0-9_(])", f"(t-{shift!r})", expression)


def _reinit_input(workdir: Path, order: str, eps: float) -> None:
    """The reinitialisation's own input on the same mesh: phi relaxed in pseudo-time
    towards Olsson's profile of thickness eps about where phi_0 (the advected phi) puts
    the interface."""
    from puzzle.adapters.moose.inputfile import Input

    inp = Input()
    inp["Mesh"].block("file", type="FileMeshGenerator", file="mesh.msh")
    inp["Variables"].block(PHI, order=order, family="LAGRANGE")
    inp["AuxVariables"].block(PHI0, order=order, family="LAGRANGE")
    kernels = inp["Kernels"]
    kernels.block("rate", type="TimeDerivative", variable=PHI)
    kernels.block("reinit", type="LevelSetOlssonReinitialization", variable=PHI, phi_0=PHI0,
                  epsilon=eps)  # fmt: skip
    inp["Problem"].set(type="LevelSetReinitializationProblem")
    inp["UserObjects"].block("terminator", type="LevelSetOlssonTerminator",
                             tol=TERMINATE / (REINIT_DT * eps), min_steps=3)  # fmt: skip
    inp["Executioner"].set(type="Transient", solve_type="NEWTON", num_steps=REINIT_STEPS,
                           dt=REINIT_DT * eps, nl_abs_tol=1e-14, nl_max_its=10,
                           petsc_options_iname="'-pc_type -pc_factor_mat_solver_type'",
                           petsc_options_value="'lu mumps'")  # fmt: skip
    inp["Outputs"].set(console=False)
    (workdir / f"{SUB}.i").write_text(inp.text(), encoding="utf-8", newline="\n")
