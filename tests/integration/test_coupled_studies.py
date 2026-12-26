"""Coupled studies on MOOSE (ADR 0111, MultiApps: `adapters/moose/multiapp.py`): two
halves of a bar, each its own component, mesh (2.5 and 1.6 mm tetrahedra, so their
shared face is meshed differently) and heat study, solved together; the right half
hands the left its temperature at the joint, the left hands the right the heat leaving
through it (`coupled_cases.halves`).

- Steady conduction through both: linear in each half, so exact on any mesh.
- Two bars at different temperatures put end to end: the joint jumps at once to the
  effusivity-weighted mean and each side follows erf (the semi-infinite solution,
  Carslaw and Jaeger 2.15; neither far end is reached by 20 s). Each half starts at its
  own temperature, which one component (one initial temperature) can't hold.
- A side cooled by convection makes the heat crossing the joint uneven across it: the
  same bar as one input (`coupled_cases.whole`) is the reference.

Measured 2026-12-10 (MOOSE's image of 2026-08-15): see each test.
"""

from math import erf

import numpy as np
from coupled_cases import DIFFUSIVITY, HALF, effusivity, flux_in, halves, held, q, whole
from solvers import over

from puzzle.model import Feature, SolveStep
from puzzle.solve import run_study
from puzzle.transfer import _integral, map_field


def _temperatures(run, k=-1):
    step = run.results.steps[k]
    return run.mesh.coords[:, 0], step.fields["temperature"].at(run.mesh.node_ids)[:, 0], step


@over("moose")
def test_steady_conduction_through_two_coupled_halves(solver, tmp_path):
    """100 kW/m² in at x = 0, 300 K at x = 200 mm: T(100 mm) = 300 + q L/k_right, T(0) =
    that + q L/k_left. Measured: the right to 2.2e-11 K, the left to 7.5e-7 K (relaxation
    0.5 halves its last change each pass)."""
    step = SolveStep(type="stationary")
    p, _c, s = halves(tmp_path, step, {"Left": [flux_in(1e5)],
                                       "Right": [held("Right", "End", 300)]})  # fmt: skip
    run = run_study(p, s["Left"].id, tmp_path, tmp_path / "run", timeout_s=1800)
    joint, start = 300 + 1e5 * HALF / 50, 300 + 1e5 * HALF / 50 + 1e5 * HALF / 10
    for r in (run, run.partners[s["Right"].id]):
        x, t, _ = _temperatures(r)
        exact = np.where(x < HALF, start + (joint - start) * x / HALF,
                         joint + (300 - joint) * (x - HALF) / HALF)  # fmt: skip
        print(f"off by at most {np.abs(t - exact).max():.3g} K")
        assert np.abs(t - exact).max() < 1e-6


@over("moose")
def test_two_bars_put_end_to_end_meet_at_the_effusivity_mean(solver, tmp_path):
    """400 K against 300 K, insulated: the joint at (e1 T1 + e2 T2)/(e1 + e2), each side
    T_joint ± ΔT erf(|x - L| / (2 sqrt(alpha t))); BDF2 at 2 s to 20 s.

    Measured: the joint within 7.7e-4 K of 316.667 K on both sides at 20 s (they agree
    to 8.1e-6 K); the profiles within 0.095 K (left) and 0.027 K (right) of erf, BDF2's
    error at 2 s; the heat in the two halves together held to 6.7e-4 of what the left
    gives up."""
    step = SolveStep(type="transient", settings={
        "time_step": q(2, "s"), "end_time": q(20, "s"), "time_scheme": "bdf2"})  # fmt: skip
    p, _c, s = halves(tmp_path, step, {}, initial={"Left": 400, "Right": 300}, tolerance=1e-6)
    run = run_study(p, s["Left"].id, tmp_path, tmp_path / "run", timeout_s=3600)
    right = run.partners[s["Right"].id]
    e_left, e_right = effusivity("Left"), effusivity("Right")
    joint = (e_left * 400 + e_right * 300) / (e_left + e_right)
    faces, worst = [], {}
    for side, r, far in (("Left", run, 400), ("Right", right, 300)):
        x, t, step_ = _temperatures(r)
        spread = np.array([erf(abs(xi - HALF) / (2 * np.sqrt(DIFFUSIVITY * step_.value)))
                           for xi in x])  # fmt: skip
        exact = joint + (far - joint) * spread
        worst[side] = float(np.abs(t - exact).max())
        faces.append(float(t[np.abs(x - HALF) < 1e-9].mean()))
    heat = []  # rho c ∫T dV over both halves, per step (J): insulated, so held
    for k in range(len(run.results.steps)):
        total = 0.0
        for r, rho_c in ((run, 10 / DIFFUSIVITY), (right, 50 / DIFFUSIVITY)):
            field = r.results.steps[k].fields["temperature"]
            total += rho_c * _integral(r.mesh, None, lambda conn, f=field: f.at(
                conn.ravel()).reshape(conn.shape))  # fmt: skip
        heat.append(total)
    exchanged = (400 - joint) * 10 / DIFFUSIVITY * 1e-5  # J, the left's share to give
    drift = (max(heat) - min(heat)) / exchanged
    print(f"joint {faces} against {joint:.6f} K; profiles off by {worst}; heat drift {drift:.3g}")
    assert all(abs(f - joint) < 1e-3 for f in faces)
    assert abs(faces[0] - faces[1]) < 1e-4  # one temperature across the joint
    assert worst["Left"] < 0.12 and worst["Right"] < 0.035
    assert drift < 1e-3


@over("moose")
def test_heat_crossing_unevenly_matches_the_bar_solved_as_one(solver, tmp_path):
    """A side of the left half cooled (h 500 W/(m² K) to 300 K), 100 kW/m² in at x = 0,
    300 K at x = 200 mm, steady: against the bar as one input, each half at its own mesh
    size, mapped onto each half's mesh. Measured: the left within 0.52 % of the 161.5 K rise
    (its coarser mesh against the whole's), the right 9.7e-6."""
    step = SolveStep(type="stationary")
    cooled = Feature(type="convection", selection="Left/Side",
                     values={"h": q(500, "W/(m^2*K)"), "T_inf": q(300, "K")})  # fmt: skip
    features = {"Left": [flux_in(1e5), cooled], "Right": [held("Right", "End", 300)]}
    p, _c, s = halves(tmp_path / "coupled", step, features)
    run = run_study(p, s["Left"].id, tmp_path / "coupled", tmp_path / "coupled" / "run",
                    timeout_s=1800)  # fmt: skip
    pw, sw = whole(tmp_path / "whole", step, features)
    ref = run_study(pw, sw.id, tmp_path / "whole", tmp_path / "whole" / "run", timeout_s=1800)
    rise = float(ref.results.steps[-1].fields["temperature"].values.max()) - 300
    off = {}
    for side, r in (("Left", run), ("Right", run.partners[s["Right"].id])):
        mine = r.results.steps[-1].fields["temperature"].at(r.mesh.node_ids)[:, 0]
        theirs = map_field(ref.results.steps[-1].fields["temperature"], ref.mesh, r.mesh)
        off[side] = float(np.abs(mine - theirs.at(r.mesh.node_ids)[:, 0]).max() / rise)
    print(f"rise {rise:.4g} K; off the one input by {off} of it")
    # Right measured 2.25e-5 on GitHub's Linux mesh (2026-12-25)
    assert off["Left"] < 6e-3 and off["Right"] < 2.5e-5
