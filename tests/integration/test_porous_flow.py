"""Porous flow on MOOSE (ADR 0111, PorousFlow): Darcy's law in a column, against closed forms.

A column 1 m long along x, 0.1 x 0.1 m across, its sides impermeable (no condition),
water (mu 1.002e-3 Pa s, K_f 2.2 GPa) in a medium of permeability k = 1e-12 m² and
porosity 0.2, 20 mm hexahedra:

- steady, p0 at x = 0 and 0 at x = L: p = p0 (1 - x/L), the Darcy velocity k p0 / (mu L)
  along x, both exact for linear elements;
- steady, a Darcy flux q into the face at x = 0 and p = 0 at x = L: p(0) = q mu L / k;
- transient, the column at p0 drained at x = 0 from t = 0 (the rest impermeable), the
  pressure diffusing at c = k M / mu, M = K_f / phi (Biot coefficient 1): the series
  p = p0 (4/pi) sum 1/(2n+1) sin((2n+1) pi x / 2L) exp(-(2n+1)² pi² c t / 4L²).

Measured 2026-12-09 (MOOSE's image of 2026-08-15): the steady column's worst node 7.4e-10
Pa, its Darcy velocity k p0 / (mu L) to nine digits; the flux's inlet 10020 Pa, exact;
the drained column within 0.272 % of p0 at 5 ms, 0.053 % at 20 ms.
"""

import numpy as np
import pytest
from porous_column import KF, MU, P0, PHI, K, L, column
from solvers import over

from puzzle.model import Feature, Quantity, SolveStep
from puzzle.solve import run_study

STEADY = SolveStep(type="stationary")


def _project(tmp_path, features, step):
    p, study = column(tmp_path, features, step, p_start=P0 if step.type == "transient" else 0.0)
    return run_study(p, study.id, tmp_path, tmp_path / "run", timeout_s=1800)


def _pressure(run, k=-1):
    field = run.results.steps[k].fields["pore_pressure"]
    return run.mesh.node_coords(field.ids)[:, 0], field.values[:, 0]


@over("moose")
def test_a_steady_column_is_linear(tmp_path, solver):
    run = _project(tmp_path, [
        Feature(type="pore_pressure", selection="Column/Inlet",
                values={"p": Quantity(value=P0, unit="Pa")}),
        Feature(type="pore_pressure", selection="Column/Outlet",
                values={"p": Quantity(value=0, unit="Pa")})], STEADY)  # fmt: skip
    x, p = _pressure(run)
    worst = np.abs(p - P0 * (1 - x / L)).max()
    q = run.results.last("darcy_velocity").values
    darcy = K * P0 / (MU * L)
    print(f"moose: worst pressure error {worst:.3g} Pa; Darcy velocity "
          f"{q[:, 0].min():.9g}..{q[:, 0].max():.9g} m/s (k p0 / mu L {darcy:.9g})")  # fmt: skip
    assert worst < 1e-6 * P0
    assert q[:, 0] == pytest.approx(darcy, rel=1e-6)
    assert np.abs(q[:, 1:]).max() < 1e-9 * darcy


@over("moose")
def test_a_flux_into_the_column_raises_its_pressure(tmp_path, solver):
    q = 1e-5  # m/s
    run = _project(tmp_path, [
        Feature(type="fluid_flux", selection="Column/Inlet",
                values={"q": Quantity(value=q, unit="m/s")}),
        Feature(type="pore_pressure", selection="Column/Outlet",
                values={"p": Quantity(value=0, unit="Pa")})], STEADY)  # fmt: skip
    x, p = _pressure(run)
    inlet = p[x < 1e-9].mean()
    print(f"moose: inlet pressure {inlet:.9g} Pa (q mu L / k {q * MU * L / K:.9g})")
    assert inlet == pytest.approx(q * MU * L / K, rel=1e-6)
    assert run.results.last("darcy_velocity").values[:, 0] == pytest.approx(q, rel=1e-6)


def _series(x, t, terms=200):
    c = K * KF / (PHI * MU)
    n = 2 * np.arange(terms)[:, None] + 1
    return P0 * 4 / np.pi * np.sum(
        np.sin(n * np.pi * x / (2 * L)) / n * np.exp(-(n**2) * np.pi**2 * c * t / (4 * L**2)),
        axis=0)  # fmt: skip


@over("moose")
def test_a_drained_column_follows_the_series(tmp_path, solver):
    step = SolveStep(type="transient", settings={
        "time_step": Quantity(value=1e-4, unit="s"),
        "end_time": Quantity(value=0.02, unit="s")})  # fmt: skip
    run = _project(tmp_path, [
        Feature(type="pore_pressure", selection="Column/Inlet",
                values={"p": Quantity(value=0, unit="Pa")})], step)  # fmt: skip
    errors = {}
    for k, s in enumerate(run.results.steps):
        if round(s.value / 0.005) * 0.005 == pytest.approx(s.value, abs=1e-9) and s.value > 0:
            x, p = _pressure(run, k)
            errors[round(s.value, 4)] = np.abs(p - _series(x, s.value)).max() / P0
    print("moose: worst error / p0 at t:", {t: f"{e:.3g}" for t, e in errors.items()})
    assert len(errors) == 4
    # measured 2026-12-09: 0.272 %, 0.130 %, 0.075 %, 0.053 % of p0 at 5, 10, 15, 20 ms
    # (backward Euler's O(dt) after the sudden drain, at dt = 0.1 ms)
    assert max(errors.values()) < 0.003
