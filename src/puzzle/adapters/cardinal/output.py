"""Cardinal's results as Puzzle's (ADR 0112 step 6): the heat solve's (`moose.output`,
its last pass's `job_out.e`), with the transport's last pass added on the same step:

- `nuclear_heating` (W/m³) and `nuclear_heating_rel_error` per element, Cardinal's mesh
  tally put back on Puzzle's element ids by centroid (`openmc.output.match`);
- `k_eff` and `k_eff_std_dev` (global) from an eigenvalue step;
- `cardinal.json`, beside the run: each pass's total heating (W), k with its standard
  deviation, the hottest cell temperature and the tally's worst relative error.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

import numpy as np

from puzzle.adapters.common import InputError
from puzzle.results.model import Field, Results, StepResult


def _rows(path: Path) -> list[dict[str, float]]:
    with path.open(encoding="utf-8") as f:
        return [{k: float(v) for k, v in row.items()} for row in csv.DictReader(f)]


def read(folder: Path) -> Results:
    from puzzle.adapters.moose import output as moose_output
    from puzzle.adapters.openmc.output import _relative, match

    folder = Path(folder)
    passes = _rows(folder / "main_out.csv")
    passes = [p for p in passes if p.get("time", 0.0) > 0]  # time 0: before any pass
    if not passes:
        raise InputError("Cardinal ran no pass (main_out.csv has none)", code="solver_failed")
    record = json.loads((folder / "cardinal.json").read_text(encoding="utf-8"))
    record["by_pass"] = passes
    (folder / "cardinal.json").write_text(json.dumps(record, indent=1), encoding="utf-8")
    samples = sorted(folder.glob("main_out_elements_*.csv"))
    if not samples:
        raise InputError("Cardinal wrote no element values", code="solver_failed")
    rows = _rows(samples[-1])
    mine = np.load(folder / "elements.npz")
    theirs = np.array([[r["x"], r["y"], r["z"]] for r in rows]) * 100.0  # m -> cm
    at = match(mine["centroids"] * 100.0, theirs)
    ids = mine["ids"][at]
    q = np.array([r["heat_source"] for r in rows])
    sd = np.array([r["heat_source_std_dev"] for r in rows])
    heat = moose_output.read(folder)
    last = heat.steps[-1]
    fields = dict(last.fields)
    fields["nuclear_heating"] = Field("nuclear_heating", "element", [""], ids, q.reshape(-1, 1))
    fields["nuclear_heating_rel_error"] = Field("nuclear_heating_rel_error", "element", [""],
                                                ids, _relative(sd, q).reshape(-1, 1))  # fmt: skip
    if record.get("eigenvalue"):
        k, s = passes[-1]["k"], passes[-1]["k_std_dev"]
        fields["k_eff"] = Field("k_eff", "global", [""], np.array([0]), np.array([[k]]))
        fields["k_eff_std_dev"] = Field("k_eff_std_dev", "global", [""], np.array([0]),
                                        np.array([[s]]))  # fmt: skip
    steps = [*heat.steps[:-1], StepResult(last.index, last.kind, last.value, fields=fields)]
    return Results("cardinal", steps)
