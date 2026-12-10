"""Poroelasticity on MOOSE (ADR 0111, the `poroelasticity` coupling): Terzaghi's
consolidation of a column, against the closed forms (Verruijt, Theory and Problems of
Poroelasticity, 2013, section 2.2).

The porous column of `porous_column.py` (1 m along x, k = 1e-12 m², phi = 0.2, water)
made a soil: E = 10 MPa, nu = 0.25, Biot coefficient 1. Rollers on its four sides and its
far end (x = L), all impermeable; a pressure q = 100 kPa on its near end (x = 0), which
drains (p = 0). With m = 1 / (K + 4G/3) the confined compressibility and S = phi / K_f
the storativity, the load is first carried by the water, p0 = q m / (S + m), then drains
at c = (k / mu) / (S + m):

    p = p0 (4/pi) sum 1/(2n+1) sin((2n+1) pi x / 2L) exp(-(2n+1)² pi² c t / 4L²),

and the loaded end settles from u0 = q m L S / (S + m) to u_inf = q m L by the degree of
consolidation U = 1 - (8/pi²) sum 1/(2n+1)² exp(-(2n+1)² pi² c t / 4L²). Throughout,
the total stress along the column is -q: sigma'_xx - p = -q (sigma' the effective stress
Puzzle reports, tension positive).

Measured 2026-12-09 (MOOSE's image of 2026-08-15; 20 mm hexahedra, backward Euler at
0.05 s, six minutes): steady, the settlement q m L to nine digits and p = 0; in time, the
pressure within 0.33 % of q at 2 s and 0.03 % at 40 s, the settlement -0.31 % at 2 s and
-0.025 % at 40 s, the total stress within 0.099 % of -q five elements in from the drain.
"""

import numpy as np
import pytest
from porous_column import KF, MU, PHI, K, L, column
from solvers import over

from puzzle.model import Feature, NamedSelection, Physics, Quantity, SolveStep
from puzzle.solve import run_study

E, NU, Q = 10e6, 0.25, 1e5
BULK, SHEAR = E / (3 * (1 - 2 * NU)), E / (2 * (1 + NU))
M = 1 / (BULK + 4 * SHEAR / 3)  # confined compressibility, 1/Pa
S = PHI / KF  # storativity with a Biot coefficient of 1
C = (K / MU) / (S + M)  # consolidation coefficient, m²/s: 0.01196
P0 = Q * M / (S + M)


def _soil(tmp_path, step):
    from puzzle.geometry import import_step
    from puzzle.model import Component, Geometry
    from puzzle.model.schema import Material

    p, study = column(tmp_path, [
        Feature(type="pore_pressure", selection="Column/Inlet",
                values={"p": Quantity(value=0, unit="Pa")})], step)  # fmt: skip
    geo = p.of_type(Geometry)[0]
    m = import_step(tmp_path / geo.source)
    geo.selections += [
        NamedSelection(name=f"Sides{a.upper()}", entity="face",
                       members=m.faces_on_plane(a, 0.0) + m.faces_on_plane(a, 0.1))
        for a in "yz"]  # fmt: skip
    rock = p.of_type(Material)[0]
    rock.properties.update({"youngs_modulus": Quantity(value=E, unit="Pa"),
                            "poissons_ratio": Quantity(value=NU),
                            "biot_coefficient": Quantity(value=1.0)})  # fmt: skip
    comp = p.of_type(Component)[0]
    zero = Quantity(value=0, unit="m")
    comp.physics.append(Physics(type="solid_mechanics", features=[
        Feature(type="pressure", selection="Column/Inlet",
                values={"p": Quantity(value=Q, unit="Pa")}),
        Feature(type="displacement", selection="Column/Outlet", values={"x": zero}),
        Feature(type="displacement", selection="Column/SidesY", values={"y": zero}),
        Feature(type="displacement", selection="Column/SidesZ", values={"z": zero})]))  # fmt: skip
    comp.couplings = ["poroelasticity"]
    return run_study(p, study.id, tmp_path, tmp_path / "run", timeout_s=3600)


def _series(x, t, terms=400):
    n = 2 * np.arange(terms)[:, None] + 1
    decay = np.exp(-(n**2) * np.pi**2 * C * t / (4 * L**2))
    p = P0 * 4 / np.pi * np.sum(np.sin(n * np.pi * x / (2 * L)) / n * decay, axis=0)
    degree = 1 - 8 / np.pi**2 * np.sum(decay[:, 0] / n[:, 0] ** 2)
    return p, Q * M * L * (S / (S + M) + (1 - S / (S + M)) * degree)


@over("moose")
def test_a_drained_soil_settles_by_its_load(tmp_path, solver):
    """Steady: the water drained away, the skeleton carries q: u(0) = q m L."""
    run = _soil(tmp_path, SolveStep(type="stationary"))
    p = run.results.last("pore_pressure").values[:, 0]
    u = run.results.last("displacement")
    x = run.mesh.node_coords(u.ids)[:, 0]
    settled = u.values[x < 1e-9, 0].mean()
    print(f"moose: |p| <= {np.abs(p).max():.3g} Pa; settlement {settled:.9g} m (q m L "
          f"{Q * M * L:.9g})")  # fmt: skip
    assert np.abs(p).max() < 1e-6 * Q
    assert settled == pytest.approx(Q * M * L, rel=1e-6)


@over("moose")
def test_terzaghi_consolidation(tmp_path, solver):
    step = SolveStep(type="transient", settings={
        "time_step": Quantity(value=0.05, unit="s"),
        "end_time": Quantity(value=40, unit="s")})  # fmt: skip
    run = _soil(tmp_path, step)
    errors, settling, worst = {}, {}, {}
    for s in run.results.steps:
        t = round(s.value, 6)
        if t not in (2.0, 5.0, 10.0, 20.0, 40.0):
            continue
        field = s.fields["pore_pressure"]
        x = run.mesh.node_coords(field.ids)[:, 0]
        p_exact, u_exact = _series(x, t)
        errors[t] = np.abs(field.values[:, 0] - p_exact).max() / Q
        u = s.fields["displacement"]
        ux = u.values[run.mesh.node_coords(u.ids)[:, 0] < 1e-9, 0].mean()
        settling[t] = ux / u_exact - 1
        stress = s.fields["stress"]
        at = {int(i): j for j, i in enumerate(field.ids)}
        pressure = field.values[[at[int(i)] for i in stress.ids], 0]
        # sigma'_xx - alpha p, five elements in from the drained end: there the stress is
        # each element's (its mean pressure's) against a nodal p, 3.6 % off at t = 2 s
        inside = run.mesh.node_coords(stress.ids)[:, 0] > 0.099
        total = (stress.values[:, 0] - pressure)[inside]
        worst[t] = np.abs(total + Q).max() / Q
        print(f"t {t}: p error {errors[t]:.3g} q; settlement {ux:.6g} m ({settling[t]:+.3g}); "
              f"total stress off by {worst[t]:.3g} q")  # fmt: skip
    assert len(errors) == 5
    # measured: 0.0033, 0.0031 and 0.00099 at 2 s, backward Euler's O(dt) after the load
    assert max(errors.values()) < 0.004
    assert max(abs(v) for v in settling.values()) < 0.004
    assert max(worst.values()) < 0.0012
