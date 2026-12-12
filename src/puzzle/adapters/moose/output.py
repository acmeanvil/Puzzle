"""MOOSE's Exodus II output as Puzzle's results (ADR 0111 step 2).

`job_out.e` is netCDF-3 (64-bit offsets), read with SciPy as Puzzle's own Exodus writer
writes it. Nodes are matched to Puzzle's by position (`common.match_points`): libMesh
renumbers what it reads. Every output time after the first (MOOSE writes the initial
state at 0) is a step: a static solve one step at time 1, a transient one each time.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from puzzle.adapters.common import match_points
from puzzle.results.model import Field, Results, StepResult

STRESS = ("xx", "yy", "zz", "xy", "yz", "xz")


def _names(variables, key: str) -> list[str]:
    if key not in variables:
        return []
    return [b"".join(row).decode("ascii", "replace").strip("\x00 ") for row in variables[key][:]]


def _bodies(variables, count: int, known) -> tuple[np.ndarray, np.ndarray] | None:
    """Each Exodus node's body, from the element blocks holding it (named as the
    material selections were written), against each Puzzle node's from `nodes.npz`:
    touching bodies keep their own nodes at one place, which position alone can't part."""
    if "body" not in known or "eb_names" not in variables:
        return None
    index = {str(n): b for b, n in enumerate(known["bodies"])}
    body = np.full(count, -1, dtype=np.int64)
    for k, name in enumerate(_names(variables, "eb_names"), start=1):
        if name in index and f"connect{k}" in variables:
            body[np.asarray(variables[f"connect{k}"][:]).ravel() - 1] = index[name]
    return body, known["body"]


def _contacts(fields: dict, contacts: list[dict], data: dict, k: int, ids, known,
              stress: float = 1.0) -> None:  # fmt: skip
    """Each mortar contact's normal multiplier (its contact pressure, Pa; written in
    units of `stress` per Pa) on its source nodes, all contacts in one
    `contact_pressure` field, and the status from it: closed where pressed, sliding as
    a frictionless contact does; a frictional one's tangential multipliers (two in 3D)
    are its `contact_shear`, sticking below `post.contact.STICK` of mu p. The gap and
    slip are Puzzle's own, from the deformed geometry (`post.contact.finish`)."""
    from puzzle.post.contact import STICK

    rows_ids, pressure, shear, mus = [], [], [], []
    where = {int(n): i for i, n in enumerate(ids)}
    for c in contacts:
        lm = data.get(f"{c['name']}_normal_lm")
        if lm is None:
            continue
        nodes = known[f"contact_{c['name']}"]
        rows = [where[int(n)] for n in nodes if int(n) in where]
        rows_ids.append(ids[rows])
        pressure.append(lm[k][rows] / stress)
        t1 = data.get(f"{c['name']}_tangential_lm")
        t2 = data.get(f"{c['name']}_tangential_3d_lm")
        tau = np.hypot(t1[k][rows] if t1 is not None else 0.0,
                       t2[k][rows] if t2 is not None else 0.0) / stress  # fmt: skip
        shear.append(np.broadcast_to(tau, (len(rows),)))
        mus.append(np.full(len(rows), float(c.get("friction") or 0.0)))
    if not rows_ids:
        return
    node_ids = np.concatenate(rows_ids)
    node_ids, first = np.unique(node_ids, return_index=True)
    p = np.concatenate(pressure)[first]
    tau = np.concatenate(shear)[first]
    mu = np.concatenate(mus)[first]
    status = np.where(p > 0, np.where((mu > 0) & (tau < STICK * mu * p), 2.0, 1.0), 0.0)
    out = [("contact_pressure", np.maximum(p, 0.0)), ("contact_status", status)]
    if (mu > 0).any():
        out.append(("contact_shear", tau))
    for name, values in out:
        fields[name] = Field(name, "node", [""], node_ids, values[:, None])


def _exodus(path: Path, known, length: float):
    """An Exodus file's output times, nodal variables and Puzzle's node ids."""
    from scipy.io import netcdf_file

    if not path.exists():
        raise FileNotFoundError(f"no {path.name} in {path.parent} (see solver.log)")
    with netcdf_file(str(path), "r", mmap=False) as f:
        v = f.variables
        points = np.column_stack([np.asarray(v[f"coord{a}"][:], float) for a in "xyz"]) / length
        times = np.asarray(v["time_whole"][:], float)
        nodal = {name: i for i, name in enumerate(_names(v, "name_nod_var"), start=1)}
        data = {name: np.asarray(v[f"vals_nod_var{i}"][:], float) for name, i in nodal.items()}
        labels = _bodies(v, len(points), known)
    return times, data, match_points(points, known["coords"], known["ids"], labels=labels)


def _averaged(path: Path, known, length: float, count: int):
    """The stresses MOOSE projected in each element (`inputfile.STRESS_FILE`: written
    discontinuous, a copy of each element's nodes), averaged at Puzzle's nodes over the
    bodies' elements alone; contact's lower-dimensional ones hold no stress. Returns the
    node ids and each variable's values per output time, or None without the file."""
    from scipy.io import netcdf_file

    if not path.exists():
        return None
    with netcdf_file(str(path), "r", mmap=False) as f:
        v = f.variables
        if len(v["time_whole"][:]) != count:
            raise ValueError(f"{path.name} has {len(v['time_whole'][:])} output times, "
                             f"the displacements {count}")  # fmt: skip
        points = np.column_stack([np.asarray(v[f"coord{a}"][:], float) for a in "xyz"]) / length
        # the stresses alone: MOOSE writes every variable there, `show` or not
        wanted = ("stress_", "cauchy_stress_", "plastic_strain_")
        names = enumerate(_names(v, "name_nod_var"), start=1)
        nodal = {name: i for i, name in names if name.startswith(wanted)}
        index = {str(n): b for b, n in enumerate(known["bodies"])}
        rows, labels = [], []
        for k, name in enumerate(_names(v, "eb_names"), start=1):
            if name in index and f"connect{k}" in v:
                corners = np.unique(np.asarray(v[f"connect{k}"][:]).ravel() - 1)
                rows.append(corners)
                labels.append(np.full(len(corners), index[name]))
        rows, labels = np.concatenate(rows), np.concatenate(labels)
        # each place once per body before matching (match_points walks point by point)
        size = float(np.ptp(known["coords"], axis=0).max()) or 1.0
        key = np.column_stack([np.round(points[rows] / (1e-7 * size)), labels])
        _, first, back = np.unique(key, axis=0, return_index=True, return_inverse=True)
        matched = match_points(points[rows][first], known["coords"], known["ids"],
                               labels=(labels[first], known["body"]))  # fmt: skip
        node_ids, slot = np.unique(matched[back.ravel()], return_inverse=True)
        counts = np.bincount(slot, minlength=len(node_ids)).astype(float)
        values = {}
        for name, i in nodal.items():
            data = np.asarray(v[f"vals_nod_var{i}"][:], float)[:, rows]
            sums = np.zeros((len(data), len(node_ids)))
            for t in range(len(data)):
                sums[t] = np.bincount(slot, weights=data[t], minlength=len(node_ids))
            values[name] = sums / counts
    return node_ids, values


def _modes(workdir: Path, info: dict, known) -> Results:
    """A modal step: mode k's shape from its own solve (`mode_k.e`: a `file_base` given
    on the command line drops MOOSE's `_out`; the active
    eigenvector), every eigenvalue ω² from the first solve's `Eigenvalues` table, listed
    in the order `active_eigen_index` counts; the modes sorted by frequency."""
    import csv

    from puzzle.adapters.moose.inputfile import MODE_FILE

    count = int(info["modes"])
    first = MODE_FILE.format(0)
    tables = sorted(workdir.glob(f"{first}_omega_squared_*.csv"))
    if not tables:
        raise FileNotFoundError(f"no eigenvalues ({first}_omega_squared_*.csv) in {workdir}")
    with tables[-1].open(encoding="utf-8") as f:
        omega2 = [float(r["eigen_values_real"]) for r in csv.DictReader(f)]
    if len(omega2) < count:
        raise ValueError(f"MOOSE found {len(omega2)} of the {count} modes asked for")
    found = []
    for k in range(count):
        _times, data, ids = _exodus(workdir / f"{MODE_FILE.format(k)}.e", known, 1.0)
        shape = np.column_stack([data[f"disp_{a}"][-1] for a in "xyz"])
        hz = float(np.sqrt(max(omega2[k], 0.0)) / (2 * np.pi))
        found.append((hz, Field("displacement", "node", ["x", "y", "z"], ids, shape)))
    found.sort(key=lambda pair: pair[0])
    return Results("moose", [StepResult(1, "modal", hz, mode, {"displacement": shape})
                             for mode, (hz, shape) in enumerate(found, start=1)])  # fmt: skip


def _cells(path: Path, known, every: bool = False) -> tuple[np.ndarray, dict[str, np.ndarray]]:
    """A finite-volume solve's cell values (Exodus element variables, block by block):
    Puzzle's element ids, matched by node-average centre (`flow.centres`, the same
    average over the same nodes), and each variable's last output (`every`: each output
    time's, a row per time)."""
    from scipy.io import netcdf_file

    from puzzle.mesh import layer

    if not path.exists():
        raise FileNotFoundError(f"no {path.name} in {path.parent} (see solver.log)")
    with netcdf_file(str(path), "r", mmap=False) as f:
        v = f.variables
        points = np.column_stack([np.asarray(v[f"coord{a}"][:], float) for a in "xyz"])
        names = _names(v, "name_elem_var")
        times = len(v["time_whole"][:])
        centres, values = [], {n: [] for n in names}
        k = 1
        while f"connect{k}" in v:
            connect = np.asarray(v[f"connect{k}"][:]) - 1
            if connect.shape[1] >= 4:  # cells; side sets' faces are not blocks here
                centres.append(points[connect].mean(axis=1))
                for i, n in enumerate(names, start=1):
                    key = f"vals_elem_var{i}eb{k}"
                    values[n].append(np.asarray(v[key][:], float).reshape(times, -1) if key in v
                                     else np.full((times, len(connect)), np.nan))  # fmt: skip
            k += 1
    ids = layer.match(np.vstack(centres), known["cell_centres"], known["cell_ids"])
    order = np.argsort(ids)
    rows = slice(None) if every else -1
    return ids[order], {n: np.concatenate(x, axis=1)[rows][..., order]
                        for n, x in values.items()}  # fmt: skip


def _flow(workdir: Path, known) -> Results:
    """A steady flow's velocity and pressure per cell (`flow.py`); k-epsilon's k,
    epsilon and turbulent viscosity (Pa s) where solved."""
    from puzzle.adapters.moose.flow import MU_T, PRESSURE, TEMPERATURE, TKE, TKED, VELOCITY

    ids, data = _cells(workdir / "job_out.e", known)
    velocity = np.column_stack([data[n] for n in VELOCITY])
    pressure = data[PRESSURE][:, None]
    fields = {"velocity": Field("velocity", "element", ["x", "y", "z"], ids, velocity),
              "pressure": Field("pressure", "element", [""], ids, pressure)}  # fmt: skip
    if TEMPERATURE in data:  # heat in the flow
        fields["temperature"] = Field("temperature", "element", [""], ids,
                                      data[TEMPERATURE][:, None])  # fmt: skip
    for own, name in ((TKE, "turbulent_kinetic_energy"), (TKED, "turbulent_dissipation"),
                      (MU_T, "turbulent_viscosity")):  # fmt: skip
        if own in data:
            fields[name] = Field(name, "element", [""], ids, data[own][:, None])
    return Results("moose", [StepResult(1, "stationary", 1.0, fields=fields)])


def _fsi(workdir: Path, info: dict, known) -> Results:
    """MOOSE's finite-element flow (`fsi.py`), beside a structure or alone: the fluid's
    velocity and pressure on its nodes; the structure's displacement on its own (the
    fluid's is its moving mesh) and its stresses averaged over its elements."""
    from puzzle.adapters.moose.fsi import PRESSURE, VELOCITY
    from puzzle.adapters.moose.inputfile import STRESS_FILE

    times, data, ids = _exodus(workdir / "job_out.e", known, 1.0)
    together = bool(info.get("together"))
    fluid = (np.isin(ids, known["fluid_nodes"]) if "fluid_nodes" in known
             else np.ones(len(ids), bool))  # fmt: skip
    body = dict(zip(known["ids"].tolist(), known["body"].tolist(), strict=True))
    solid = np.array([body.get(int(n), -1) >= 0 for n in ids]) if together else None
    averaged = _averaged(workdir / f"{STRESS_FILE}.e", known, 1.0, len(times)) if together \
        else None  # fmt: skip
    steady = info["step"] == "stationary"
    steps = []
    for k, t in enumerate(times):
        if k == 0 and len(times) > 1:  # the initial state
            continue
        fields: dict[str, Field] = {}
        if all(n in data for n in VELOCITY):
            u = np.column_stack([data[n][k] for n in VELOCITY])[fluid]
            fields["velocity"] = Field("velocity", "node", ["x", "y", "z"], ids[fluid], u)
        if PRESSURE in data:
            fields["pressure"] = Field("pressure", "node", [""], ids[fluid],
                                       data[PRESSURE][k][fluid][:, None])  # fmt: skip
        if solid is not None and all(f"disp_{a}" in data for a in "xyz"):
            d = np.column_stack([data[f"disp_{a}"][k] for a in "xyz"])[solid]
            fields["displacement"] = Field("displacement", "node", ["x", "y", "z"], ids[solid],
                                           d)  # fmt: skip
        if averaged:
            at, source = averaged
            values = np.column_stack([source[f"stress_{c}"][k] for c in STRESS])
            fields["stress"] = Field("stress", "node", ["xx", "yy", "zz", "xy", "yz", "zx"],
                                     at, values)  # fmt: skip
        steps.append(StepResult(1, "stationary" if steady else "transient",
                                1.0 if steady else float(t), fields=fields))  # fmt: skip
    return Results("moose", steps)


def _phase(workdir: Path, info: dict, known) -> Results:
    """A phase field (`phasefield.py`): the phase and Cahn–Hilliard's chemical potential
    at the nodes, and the free energy and phase content (postprocessors, `job_out.csv`,
    matched by time) as global fields, a step per output time."""
    import csv

    from puzzle.adapters.moose.phasefield import GLOBALS, MU, PHASE

    times, data, ids = _exodus(workdir / "job_out.e", known, 1.0)
    table: dict[float, dict[str, float]] = {}
    path = workdir / "job_out.csv"
    if path.exists():
        with path.open(encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):
                table[float(row["time"])] = {k: float(v) for k, v in row.items() if v}
    steps = []
    for k, t in enumerate(times):
        if k == 0 and len(times) > 1:  # the initial state
            continue
        fields: dict[str, Field] = {}
        if PHASE in data:
            fields["phase"] = Field("phase", "node", [""], ids, data[PHASE][k][:, None])
        if MU in data:
            fields["chemical_potential"] = Field("chemical_potential", "node", [""], ids,
                                                 data[MU][k][:, None])  # fmt: skip
        row = next((r for at, r in table.items() if abs(at - t) <= 1e-9 * max(1.0, abs(t))),
                   None)  # fmt: skip
        for key, column in GLOBALS.items():
            if row is not None and column in row:
                fields[key] = Field(key, "global", [""], np.array([0]),
                                    np.array([[row[column]]]))  # fmt: skip
        steps.append(StepResult(1, "transient", float(t), fields=fields))
    return Results("moose", steps)


def _level_set(workdir: Path, known) -> Results:
    """A level set (`levelset.py`): phi at the nodes and, worked out from it on the
    tetrahedra written beside it, the volume it encloses (phi > 1/2), that volume's
    centroid and the content ∫ phi dV, as global fields, a step per output time."""
    from puzzle.adapters.moose.levelset import PHI, TETS, enclosed

    times, data, ids = _exodus(workdir / "job_out.e", known, 1.0)
    tets = np.load(workdir / TETS)["tets"]
    coords = np.asarray(known["coords"], float)
    row = {int(n): i for i, n in enumerate(known["ids"])}
    order = np.array([row[int(n)] for n in ids])
    steps = []
    for k, t in enumerate(times):
        if k == 0 and len(times) > 1:  # the initial state
            continue
        fields: dict[str, Field] = {}
        if PHI in data:
            phi = data[PHI][k]
            fields["level_set"] = Field("level_set", "node", [""], ids, phi[:, None])
            at = np.full(len(coords), np.nan)
            at[order] = phi
            if np.isfinite(at).all():
                got = enclosed(coords, tets, at)
                for name, values, components in (
                    ("level_set_volume", [[got["volume"]]], [""]),
                    ("level_set_centroid", [got["centroid"]], ["x", "y", "z"]),
                    ("level_set_content", [[got["content"]]], [""]),
                ):
                    fields[name] = Field(name, "global", components, np.array([0]),
                                         np.atleast_2d(values))  # fmt: skip
        steps.append(StepResult(1, "transient", float(t), fields=fields))
    return Results("moose", steps)


def read(workdir: Path) -> Results:
    info = json.loads((workdir / "moose.json").read_text(encoding="utf-8"))
    known = np.load(workdir / "nodes.npz")
    if info.get("modes"):
        return _modes(workdir, info, known)
    if info.get("phase_field"):
        return _phase(workdir, info, known)
    if info.get("level_set"):
        return _level_set(workdir, known)
    if info.get("fsi"):
        return _fsi(workdir, info, known)
    if info.get("flow"):
        return _flow(workdir, known)
    # written in mm and MPa under friction (`inputfile.MM`, `MPA`); forces in N either way
    scale = info.get("scale", {})
    length, stress = float(scale.get("length", 1.0)), float(scale.get("stress", 1.0))
    times, data, ids = _exodus(workdir / "job_out.e", known, length)
    from puzzle.adapters.moose.inputfile import STRESS_FILE

    averaged = _averaged(workdir / f"{STRESS_FILE}.e", known, length, len(times))
    element_ids, element_data = averaged if averaged else (ids, {})
    darcy = None
    if info.get("porous"):  # the Darcy velocity per element, each output time
        from puzzle.adapters.moose.porous import DARCY

        cell_ids, cells = _cells(workdir / "job_out.e", known, every=True)
        if all(n in cells for n in DARCY):
            darcy = cell_ids, [cells[n] for n in DARCY]
    steady = info["step"] == "stationary"
    kind = "stationary" if steady else "transient"
    steps = []
    kick = float(info.get("kick", 0.0))
    for k, t in enumerate(times):
        if k == 0 and len(times) > 1:  # the initial state
            continue
        if kick and t <= 2 * kick:  # a transient's start, M a = F (`inputfile._executioner`)
            continue
        fields: dict[str, Field] = {}

        for prefix, key, unit in (("disp", "displacement", length),
                                  ("force", "reaction_force", 1.0)):  # fmt: skip
            names = [f"{prefix}_{a}" for a in "xyz"]
            if all(n in data for n in names):
                values = np.column_stack([data[n][k] for n in names]) / unit
                fields[key] = Field(key, "node", ["x", "y", "z"], ids, values)
        # the Lagrangian system's (hyperelastic materials) is `cauchy_stress`
        # projected per element and averaged (`_averaged`), else the main file's nodal ones
        source, at = (element_data, element_ids) if element_data else (data, ids)
        prefix = next((p for p in ("stress", "cauchy_stress")
                       if all(f"{p}_{c}" in source for c in STRESS)), None)  # fmt: skip
        if prefix:
            values = np.column_stack([source[f"{prefix}_{c}"][k] for c in STRESS]) / stress
            fields["stress"] = Field("stress", "node", ["xx", "yy", "zz", "xy", "yz", "zx"],
                                     at, values)  # fmt: skip
        if all(f"plastic_strain_{c}" in source for c in STRESS):  # plasticity (step 6)
            values = np.column_stack([source[f"plastic_strain_{c}"][k] for c in STRESS])
            fields["plastic_strain"] = Field("plastic_strain", "node",
                                             ["xx", "yy", "zz", "xy", "yz", "zx"], at,
                                             values)  # fmt: skip
        if "effective_plastic_strain" in data:
            fields["plastic_strain_equivalent"] = Field(
                "plastic_strain_equivalent", "node", [""], ids,
                data["effective_plastic_strain"][k][:, None])  # fmt: skip
        if "potential" in data:  # electric currents (ADR 0111 step 4)
            fields["electric_potential"] = Field("electric_potential", "node", [""], ids,
                                                 data["potential"][k][:, None])  # fmt: skip
        if "temperature" in data:
            fields["temperature"] = Field("temperature", "node", [""], ids,
                                          data["temperature"][k][:, None])  # fmt: skip
        if "porepressure" in data:  # porous flow (`porous.py`)
            fields["pore_pressure"] = Field("pore_pressure", "node", [""], ids,
                                            data["porepressure"][k][:, None])  # fmt: skip
        if darcy is not None:
            q = np.column_stack([c[k] for c in darcy[1]])
            fields["darcy_velocity"] = Field("darcy_velocity", "element", ["x", "y", "z"],
                                             darcy[0], q)  # fmt: skip
        _contacts(fields, info.get("contacts", []), data, k, ids, known, stress)
        # a stepped static step (ADR 0111 step 6): a step per increment, its value the
        # pseudo-time, as CalculiX's increments
        value = float(t) if not steady or info.get("stepped") else 1.0
        steps.append(StepResult(1, kind, value, fields=fields))
    return Results("moose", steps)
