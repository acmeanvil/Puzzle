"""OpenMC's results as Puzzle's (ADR 0112 decision 6): `results.npz` from `openmc_job.py`,
per source particle, made SI at the run's source rate (fixed source: the sources'
strengths; eigenvalue: the step's power over the heating per source neutron) and put on
Puzzle's element ids by centroid.

- `nuclear_heating` (W/m³) and `neutron_flux` (1/(m²·s)) per element, each with
  `<name>_rel_error` (its standard deviation over its mean: 1 where nothing scored);
- `k_eff` (global) and `k_eff_std_dev`, from an eigenvalue step.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np

from puzzle.adapters.common import InputError
from puzzle.results.model import Field, Results, StepResult

EV = 1.602176634e-19  # J
CM3 = 1e-6  # m³
CM2 = 1e-4  # m²


def _relative(sd: np.ndarray, mean: np.ndarray) -> np.ndarray:
    out = np.ones_like(mean)  # nothing scored: no estimate at all
    np.divide(sd, mean, out=out, where=mean > 0)
    return out


def match(puzzle_cm: np.ndarray, openmc_cm: np.ndarray) -> np.ndarray:
    """For each of OpenMC's mesh elements, the row of Puzzle's element at its centroid;
    InputError unless one to one and within 1e-6 of the model's size."""
    from scipy.spatial import cKDTree

    if len(puzzle_cm) != len(openmc_cm):
        raise InputError(f"OpenMC's tally mesh has {len(openmc_cm)} elements, Puzzle's "
                         f"{len(puzzle_cm)}", code="solver_failed")  # fmt: skip
    dist, rows = cKDTree(puzzle_cm).query(openmc_cm)
    size = float(np.ptp(puzzle_cm, axis=0).max()) or 1.0
    if dist.max() > 1e-6 * size or len(np.unique(rows)) != len(rows):
        raise InputError("OpenMC's tally mesh doesn't match Puzzle's elements one to one "
                         f"(furthest centroid {dist.max():.3g} cm)",
                         code="solver_failed")  # fmt: skip
    return rows


def read(folder: Path) -> Results:
    folder = Path(folder)
    found = folder / "results.npz"
    if not found.is_file():
        raise InputError("OpenMC left no results (results.npz): see the run's log",
                         code="solver_failed")  # fmt: skip
    r = np.load(found)
    mine = np.load(folder / "elements.npz")
    rows = match(mine["centroids"] * 100.0, r["centroids_cm"])
    ids = mine["ids"][rows]
    rate = float(r["rate"][0])
    volume = r["volumes_cm3"] * CM3
    heat, heat_sd = r["heating_eV"], r["heating_eV_sd"]
    flux, flux_sd = r["flux_cm"], r["flux_cm_sd"]
    # Heating: eV per source particle in the element, over its volume, at the rate.
    # Flux: track length (cm) per source particle over the element's volume (cm³) is a
    # fluence per source particle (1/cm²): times 1e4 per m², times the rate.
    fields = {
        "nuclear_heating": heat * EV * rate / volume,
        "nuclear_heating_rel_error": _relative(heat_sd, heat),
        "neutron_flux": flux / r["volumes_cm3"] / CM2 * rate,
        "neutron_flux_rel_error": _relative(flux_sd, flux),
    }
    out = {k: Field(k, "element", [""], ids, v.reshape(-1, 1)) for k, v in fields.items()}
    if "k_eff" in r.files:
        k, sd = (float(x) for x in r["k_eff"])
        out["k_eff"] = Field("k_eff", "global", [""], np.array([0]), np.array([[k]]))
        out["k_eff_std_dev"] = Field("k_eff_std_dev", "global", [""], np.array([0]),
                                     np.array([[sd]]))  # fmt: skip
    kind = "eigenvalue" if "k_eff" in r.files else "stationary"
    return Results("openmc", [StepResult(1, kind, 0.0, fields=out)])
