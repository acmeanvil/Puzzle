"""Palace's output as Puzzle's results (ADR 0111 step 3).

`postpro/eig.csv` gives each mode's frequency and quality factor: a step per mode, its
value the frequency (Hz), `quality_factor` a global field. The fields come from
`postpro/paraview/eigenmode/Cycle<k>/data.pvtu` (mode k): high-order Lagrange cells,
each with its own copy of its points (Nédélec fields are discontinuous across
materials), so every output point at a Puzzle node is matched by position and the
copies averaged; points between nodes (the order above the mesh's) are left out.

A mode is complex: its electric field is turned by the phase that makes it most nearly
real (the shape seen at its peak), and the magnetic flux density shown is the part a
quarter period later, where a lossless mode has it.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

import numpy as np

from puzzle.results.model import Field, Results, StepResult

VECTOR = ["x", "y", "z"]


def _table(path: Path) -> list[list[float]]:
    with path.open(encoding="utf-8") as f:
        rows = list(csv.reader(f))
    return [[float(x) for x in row] for row in rows[1:] if row]


def _nodal(points: np.ndarray, coords: np.ndarray, ids: np.ndarray, values: np.ndarray):
    """Puzzle node ids and the mean of the values at the output points on them."""
    from scipy.spatial import cKDTree

    span = float(np.linalg.norm(coords.max(axis=0) - coords.min(axis=0))) or 1.0
    distance, index = cKDTree(coords).query(points)
    on = distance < 1e-6 * span  # output points are single precision
    total = np.zeros((len(coords), values.shape[1]))
    count = np.zeros(len(coords))
    np.add.at(total, index[on], values[on])
    np.add.at(count, index[on], 1)
    hit = count > 0
    return ids[hit], total[hit] / count[hit, None]


def _phase(real: np.ndarray, imag: np.ndarray) -> complex:
    """e^{-i phi} with phi turning the field most nearly real."""
    phi = 0.5 * np.arctan2(2 * np.sum(real * imag), np.sum(real**2) - np.sum(imag**2))
    return np.exp(-1j * phi)


def read(workdir: Path) -> Results:
    case = json.loads((workdir / "palace-case.json").read_text(encoding="utf-8"))
    if case.get("problem") == "Electrostatic":
        return _electrostatic(workdir, case)
    if case.get("problem") == "Magnetostatic":
        return _magnetostatic(workdir, case)
    return _eigenmodes(workdir, case)


def _electrostatic(workdir: Path, case: dict) -> Results:
    """Palace drives terminal k at its own unit voltage (`terminal-V.csv`, in volts) with
    the rest at 0; the answer at the potentials given is the sum of those solutions,
    each scaled by V_k / V_unit,k. Energy from the Maxwell capacitance matrix."""
    import pyvista as pv

    out = workdir / "postpro"
    if not (out / "terminal-C.csv").exists():
        raise FileNotFoundError(f"no postpro/terminal-C.csv in {workdir} (see solver.log)")
    known = np.load(workdir / "nodes.npz")
    volts = np.asarray(case["terminals"], float)
    unit = np.array([row[1] for row in _table(out / "terminal-V.csv")])
    capacitance = np.array([row[1:] for row in _table(out / "terminal-C.csv")])
    total = None
    for k, (v, u) in enumerate(zip(volts, unit, strict=True), start=1):
        grid = pv.read(out / "paraview" / "electrostatic" / f"Cycle{k:06d}" / "data.pvtu")
        values = np.column_stack([np.asarray(grid.point_data["V"], float),
                                  np.asarray(grid.point_data["E"], float)]) * (v / u)  # fmt: skip
        total = values if total is None else total + values
        points = np.asarray(grid.points, float)
    ids, values = _nodal(points, known["coords"], known["ids"], total)
    energy = 0.5 * float(volts @ capacitance @ volts)
    fields = {
        "electric_potential": Field("electric_potential", "node", [""], ids, values[:, :1]),
        "electric_field": Field("electric_field", "node", VECTOR, ids, values[:, 1:]),
        "electric_energy": Field(
            "electric_energy", "global", [""], np.array([0]), np.array([[energy]])
        ),  # fmt: skip
        # the Maxwell capacitance matrix between the terminals, row by row (em_results)
        "capacitance": Field(
            "capacitance",
            "global",
            [f"{i}-{j}" for i in range(1, len(volts) + 1) for j in range(1, len(volts) + 1)],
            np.array([0]),
            capacitance.reshape(1, -1),
        ),  # fmt: skip
    }
    return Results("palace", [StepResult(1, "stationary", 1.0, fields=fields)])


def _magnetostatic(workdir: Path, case: dict) -> Results:
    """Palace drives surface current k at its own unit current (`terminal-I.csv`, in
    amperes; `surface-I.csv` in some versions) with the rest open; the field at the
    currents given is the sum of those solutions, each scaled by I_k / I_unit,k. The
    inductance matrix comes from the field energy (`terminal-M.csv`, henries), and the
    energy from it, W = I M I / 2."""
    import pyvista as pv

    out = workdir / "postpro"
    if not (out / "terminal-M.csv").exists():
        raise FileNotFoundError(f"no postpro/terminal-M.csv in {workdir} (see solver.log)")
    log = workdir / "solver.log"
    if log.exists() and "did not converge" in log.read_text(encoding="utf-8", errors="replace"):
        from puzzle.errors import PuzzleError

        raise PuzzleError(
            "Palace's magnetostatic solve did not converge (see solver.log): "
            "its fields and inductances would be wrong",
            code="solver_failed",
        )
    known = np.load(workdir / "nodes.npz")
    amps = np.asarray(case["currents"], float)
    table = next((out / n for n in ("terminal-I.csv", "surface-I.csv") if (out / n).exists()),
                 None)  # fmt: skip
    unit = (np.array([row[1] for row in _table(table)]) if table is not None
            else np.ones(len(amps)))  # fmt: skip
    inductance = np.array([row[1:] for row in _table(out / "terminal-M.csv")])
    total, points = None, None
    for k, (i, u) in enumerate(zip(amps, unit, strict=True), start=1):
        path = out / "paraview" / "magnetostatic" / f"Cycle{k:06d}" / "data.pvtu"
        if not path.exists():
            continue
        grid = pv.read(path)
        values = np.asarray(grid.point_data["B"], float) * (i / u)
        total = values if total is None else total + values
        points = np.asarray(grid.points, float)
    n = len(amps)
    fields = {
        "magnetic_energy": Field(
            "magnetic_energy",
            "global",
            [""],
            np.array([0]),
            np.array([[0.5 * float(amps @ inductance @ amps)]]),
        ),  # fmt: skip
        # the inductance matrix between the surface currents, row by row (em_results)
        "inductance": Field(
            "inductance",
            "global",
            [f"{a}-{b}" for a in range(1, n + 1) for b in range(1, n + 1)],
            np.array([0]),
            inductance.reshape(1, -1),
        ),  # fmt: skip
    }
    if total is not None:
        ids, values = _nodal(points, known["coords"], known["ids"], total)
        fields["magnetic_flux_density"] = Field("magnetic_flux_density", "node", VECTOR, ids,
                                                values)  # fmt: skip
    return Results("palace", [StepResult(1, "stationary", 1.0, fields=fields)])


def _eigenmodes(workdir: Path, case: dict) -> Results:
    import pyvista as pv

    out = workdir / "postpro"
    table = out / "eig.csv"
    if not table.exists():
        raise FileNotFoundError(f"no postpro/eig.csv in {workdir} (see solver.log)")
    known = np.load(workdir / "nodes.npz")
    rows = _table(table)[: case["modes"]]
    steps = []
    for row in rows:
        mode, f_ghz, q = int(row[0]), row[1], row[3]
        fields = {"quality_factor": Field("quality_factor", "global", [""], np.array([0]),
                                          np.array([[q]]))}  # fmt: skip
        grid_path = out / "paraview" / "eigenmode" / f"Cycle{mode:06d}" / "data.pvtu"
        if grid_path.exists():
            grid = pv.read(grid_path)
            data = grid.point_data
            e = np.asarray(data["E_real"], float) + 1j * np.asarray(data["E_imag"], float)
            b = np.asarray(data["B_real"], float) + 1j * np.asarray(data["B_imag"], float)
            turn = _phase(e.real, e.imag)
            shown = np.hstack([(e * turn).real, (b * turn).imag])
            ids, values = _nodal(np.asarray(grid.points, float), known["coords"],
                                 known["ids"], shown)  # fmt: skip
            fields["electric_field"] = Field("electric_field", "node", VECTOR, ids,
                                             values[:, :3])  # fmt: skip
            fields["magnetic_flux_density"] = Field("magnetic_flux_density", "node", VECTOR,
                                                    ids, values[:, 3:])  # fmt: skip
        steps.append(StepResult(1, "modal", f_ghz * 1e9, mode=mode, fields=fields))
    return Results("palace", steps)
