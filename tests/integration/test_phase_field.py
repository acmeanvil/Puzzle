"""A phase field on MOOSE (ADR 0111: `adapters/moose/phasefield.py`, MOOSE's phase_field
module) against the sharp-interface limits, on `phase_field_cases.slab`: a cylinder of
phase 1, radius R0 = 0.5 mm, in a matrix of phase 0 (a quarter of it, in a slab one
element thick), the interface delta = 50 um wide with sigma = 1 J/m², tetrahedra of
delta/6.

Allen–Cahn (not conserved): curvature drives the interface in at v = m sigma / R, so
R² = R0² - 2 m sigma t (m the interface mobility, 1e-9 m⁴/(J s)), and the free energy
is sigma times the interface's area.

Cahn–Hilliard (conserved, diffusivity 1e-8 m²/s): the cylinder settles into equilibrium
with the matrix, where the chemical potential is uniform and, by Gibbs–Thomson, equal to
sigma / R (the phases 1 apart); the matrix holds mu / f''(0) of phase (f'' = 2 W), so the
radius is taken from the phase content less that. The content never changes.

Measured 2026-12-10 (MOOSE's image of 2026-08-15): Allen–Cahn's rate within 0.89 %,
Gibbs–Thomson within 0.45 %, the content to 6e-14; both in five minutes.
"""

import numpy as np
from phase_field_cases import ENERGY, R0, SIDE, WIDTH, q, slab
from solvers import over

from puzzle.model import SolveStep
from puzzle.solve import run_study


def _history(run):
    """(time, phase content, free energy, the chemical potential's mean and spread)."""
    rows = []
    for s in run.results.steps:
        mu = s.fields.get("chemical_potential")
        mean, spread = (float(mu.values.mean()), float(np.ptp(mu.values))) if mu else (0, 0)
        rows.append((s.value, float(s.fields["phase_content"].values[0, 0]),
                     float(s.fields["free_energy"].values[0, 0]), mean, spread))  # fmt: skip
    return np.array(rows)


@over("moose")
def test_allen_cahn_shrinks_a_cylinder_by_its_curvature(solver, tmp_path):
    """dR²/dt = -2 m sigma, the free energy sigma times the interface's area.

    Measured: dR²/dt 0.89 % fast from 10 to 80 s (R 0.502 to 0.305 mm), the free energy
    -0.016 % to +0.14 % of sigma A. On hexahedra of delta/4 and delta/8 (MOOSE's own
    mesh) the rate was 2.3 % and 0.49 % fast: the mesh's error, as h².
    """
    size = WIDTH / 6
    step = SolveStep(type="transient", settings={
        "time_step": q(1, "s"), "end_time": q(80, "s"), "time_scheme": "bdf2"})  # fmt: skip
    p, study = slab(tmp_path, step, size=size)
    run = run_study(p, study.id, tmp_path, tmp_path / "run", timeout_s=3600)
    h = _history(run)
    t, r2 = h[:, 0], 4 * h[:, 1] / size / np.pi
    late = t >= 10  # after the sharp start has relaxed into the tanh profile
    x = t[late] - t[late].mean()
    slope = float((x * r2[late]).sum() / (x * x).sum())
    rate = slope / (-2 * 1e-9 * ENERGY) - 1
    energy = h[late, 2] / (ENERGY * np.pi / 2 * np.sqrt(r2[late]) * size) - 1
    print(f"dR²/dt off by {rate:.4g}; energy off sigma A by {energy.min():.3g} to "
          f"{energy.max():.3g}; R from {np.sqrt(r2[0]) * 1e3:.4f} to "
          f"{np.sqrt(r2[-1]) * 1e3:.4f} mm")  # fmt: skip
    assert abs(rate) < 0.01
    assert np.abs(energy).max() < 0.002
    assert np.all(np.diff(h[:, 2]) < 0)  # the free energy only falls


@over("moose")
def test_cahn_hilliard_settles_at_the_gibbs_thomson_potential(solver, tmp_path):
    """Equilibrium: mu uniform and sigma / R; the content held throughout.

    Measured: mu 2005.3 J/m³ against sigma/R 1996.4 (+0.45 %), its spread over the
    model 0.12 % of it at 200 s, the content to 6e-14."""
    size = WIDTH / 6
    step = SolveStep(type="transient", settings={
        "time_step": q(2, "s"), "end_time": q(200, "s"), "time_scheme": "bdf2"})  # fmt: skip
    p, study = slab(tmp_path, step, model="cahn_hilliard", size=size)
    run = run_study(p, study.id, tmp_path, tmp_path / "run", timeout_s=3600)
    h = _history(run)
    content, mu, spread = h[:, 1], h[-1, 3], h[-1, 4]
    drift = np.abs(content / content[0] - 1).max()
    w = 12 * ENERGY / WIDTH
    disc = content[-1] / size - SIDE**2 * mu / (2 * w)  # the matrix's share taken out
    radius = np.sqrt(4 * disc / np.pi)
    error = mu / (ENERGY / radius) - 1
    print(f"mu {mu:.6g} J/m³ (spread {spread:.3g}), sigma/R {ENERGY / radius:.6g}: off by "
          f"{error:.4g}; content drift {drift:.3g}; R {radius * 1e3:.5f} mm (R0 "
          f"{R0 * 1e3} mm)")  # fmt: skip
    assert abs(error) < 0.005
    assert spread < 1.5e-3 * mu  # equilibrium: one potential everywhere
    assert drift < 1e-12
    assert np.all(np.diff(h[:, 2]) <= 1e-12 * h[0, 2])
