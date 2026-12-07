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


def read(workdir: Path) -> Results:
    from scipy.io import netcdf_file

    path = workdir / "job_out.e"
    if not path.exists():
        raise FileNotFoundError(f"no job_out.e in {workdir} (see solver.log)")
    info = json.loads((workdir / "moose.json").read_text(encoding="utf-8"))
    known = np.load(workdir / "nodes.npz")
    with netcdf_file(str(path), "r", mmap=False) as f:
        v = f.variables
        # written in mm and MPa under friction (`inputfile.MM`, `MPA`); forces in N either way
        scale = info.get("scale", {})
        length, stress = float(scale.get("length", 1.0)), float(scale.get("stress", 1.0))
        points = np.column_stack([np.asarray(v[f"coord{a}"][:], float) for a in "xyz"]) / length
        times = np.asarray(v["time_whole"][:], float)
        nodal = {name: i for i, name in enumerate(_names(v, "name_nod_var"), start=1)}
        data = {name: np.asarray(v[f"vals_nod_var{i}"][:], float) for name, i in nodal.items()}
        labels = _bodies(v, len(points), known)
    ids = match_points(points, known["coords"], known["ids"], labels=labels)
    steady = info["step"] == "stationary"
    kind = "stationary" if steady else "transient"
    steps = []
    for k, t in enumerate(times):
        if k == 0 and len(times) > 1:  # the initial state
            continue
        fields: dict[str, Field] = {}

        for prefix, key, unit in (("disp", "displacement", length),
                                  ("force", "reaction_force", 1.0)):  # fmt: skip
            names = [f"{prefix}_{a}" for a in "xyz"]
            if all(n in data for n in names):
                values = np.column_stack([data[n][k] for n in names]) / unit
                fields[key] = Field(key, "node", ["x", "y", "z"], ids, values)
        # the Lagrangian system's (hyperelastic materials) is `cauchy_stress`
        prefix = next((p for p in ("stress", "cauchy_stress")
                       if all(f"{p}_{c}" in data for c in STRESS)), None)  # fmt: skip
        if prefix:
            values = np.column_stack([data[f"{prefix}_{c}"][k] for c in STRESS]) / stress
            fields["stress"] = Field("stress", "node", ["xx", "yy", "zz", "xy", "yz", "zx"],
                                     ids, values)  # fmt: skip
        if all(f"plastic_strain_{c}" in data for c in STRESS):  # plasticity (step 6)
            values = np.column_stack([data[f"plastic_strain_{c}"][k] for c in STRESS])
            fields["plastic_strain"] = Field("plastic_strain", "node",
                                             ["xx", "yy", "zz", "xy", "yz", "zx"], ids,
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
        _contacts(fields, info.get("contacts", []), data, k, ids, known, stress)
        # a stepped static step (ADR 0111 step 6): a step per increment, its value the
        # pseudo-time, as CalculiX's increments
        value = float(t) if not steady or info.get("stepped") else 1.0
        steps.append(StepResult(1, kind, value, fields=fields))
    return Results("moose", steps)
