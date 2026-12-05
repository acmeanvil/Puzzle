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


def read(workdir: Path) -> Results:
    from scipy.io import netcdf_file

    path = workdir / "job_out.e"
    if not path.exists():
        raise FileNotFoundError(f"no job_out.e in {workdir} (see solver.log)")
    info = json.loads((workdir / "moose.json").read_text(encoding="utf-8"))
    known = np.load(workdir / "nodes.npz")
    with netcdf_file(str(path), "r", mmap=False) as f:
        v = f.variables
        points = np.column_stack([np.asarray(v[f"coord{a}"][:], float) for a in "xyz"])
        times = np.asarray(v["time_whole"][:], float)
        nodal = {name: i for i, name in enumerate(_names(v, "name_nod_var"), start=1)}
        data = {name: np.asarray(v[f"vals_nod_var{i}"][:], float) for name, i in nodal.items()}
    ids = match_points(points, known["coords"], known["ids"])
    steady = info["step"] == "stationary"
    kind = "stationary" if steady else "transient"
    steps = []
    for k, t in enumerate(times):
        if k == 0 and len(times) > 1:  # the initial state
            continue
        fields: dict[str, Field] = {}

        for prefix, key in (("disp", "displacement"), ("force", "reaction_force")):
            names = [f"{prefix}_{a}" for a in "xyz"]
            if all(n in data for n in names):
                values = np.column_stack([data[n][k] for n in names])
                fields[key] = Field(key, "node", ["x", "y", "z"], ids, values)
        if all(f"stress_{c}" in data for c in STRESS):
            values = np.column_stack([data[f"stress_{c}"][k] for c in STRESS])
            fields["stress"] = Field("stress", "node", ["xx", "yy", "zz", "xy", "yz", "zx"],
                                     ids, values)  # fmt: skip
        if "potential" in data:  # electric currents (ADR 0111 step 4)
            fields["electric_potential"] = Field("electric_potential", "node", [""], ids,
                                                 data["potential"][k][:, None])  # fmt: skip
        if "temperature" in data:
            fields["temperature"] = Field("temperature", "node", [""], ids,
                                          data["temperature"][k][:, None])  # fmt: skip
        steps.append(StepResult(1, kind, 1.0 if steady else float(t), fields=fields))
    return Results("moose", steps)
