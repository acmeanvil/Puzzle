"""MOOSE (ADR 0111 step 2): single physics through the whole pipeline, against the same
closed forms and the same meshes as the other adapters (test_benchmarks.py's steel bar
200 x 10 x 10 mm fixed at x = 0, plastic_bar.py's bar in uniaxial stress).

What each claims is what passes here: static structural (fixed, displacement, force,
pressure; reactions), steady and transient heat (temperature; backward Euler, BDF2,
Crank-Nicolson).

Measured 2026-12-03 (the image over idaholab/moose of 2026-08-15, Docker on Windows):
the cantilever's tip -1.52072 mm, +2.21e-7 from CalculiX on the same mesh (as Code_Aster
and FEniCSx), -0.40 % from the Timoshenko closed form; the pressed bar's stretch -0.16 %
from F L / E A; the bar in uniaxial stress 200.000000 MPa at every node and a 20000.0000
N reaction; transient conduction against the series at 300 and 600 s: backward Euler
0.3457 and 0.1429 K (the other four FE solvers' 0.3457), BDF2 0.0058 and 0.0044 K,
Crank-Nicolson 0.337 and 0.267 K (its stepped start, as CLAUDE.md says of theta < 1).
"""

import numpy as np
import pytest
from plastic_bar import L as BAR_L
from plastic_bar import plastic_bar
from solvers import available, over
from test_benchmarks import (
    END,
    FORCE,
    A,
    E,
    L,
    _expected_deflection,
    _run,
    _tip_deflection,
    _transient_errors,
)

from puzzle.model import Feature, Physics, Quantity, SolveStep
from puzzle.solve import run_study

moose = over("moose")


def _cantilever(tmp_path, solver):
    load = Feature(type="force", selection="Bar/Tip",
                   values={"y": Quantity(value=-FORCE, unit="N")})  # fmt: skip
    physics = [Physics(type="solid_mechanics",
                       features=[Feature(type="fixed", selection="Bar/Root"), load])]  # fmt: skip
    return _run(tmp_path, physics, [SolveStep(type="stationary")], solver)


@moose
def test_cantilever_tip_force(tmp_path, solver):
    run = _cantilever(tmp_path, solver)
    got = _tip_deflection(run)
    print(f"moose: tip {got:.7g} m, closed form {_expected_deflection():.7g} m")
    assert got == pytest.approx(_expected_deflection(), rel=0.02)
    assert run.results.last("stress").values.shape[1] == 6


@moose
def test_the_same_mesh_gives_calculix_tip_deflection(tmp_path, solver):
    if not available("calculix"):
        pytest.skip("needs CalculiX for the reference")
    (tmp_path / "ccx").mkdir()
    (tmp_path / "moose").mkdir()
    ccx = _tip_deflection(_cantilever(tmp_path / "ccx", "calculix"))
    got = _tip_deflection(_cantilever(tmp_path / "moose", solver))
    print(f"moose: tip {got:.7g} m, CalculiX {ccx:.7g} m, {got / ccx - 1:+.2e}")
    assert got == pytest.approx(ccx, rel=1e-5)


@moose
def test_pressure_stretches_the_bar(tmp_path, solver):
    push = Feature(type="pressure", selection="Bar/Tip",
                   values={"p": Quantity(value=-FORCE / A, unit="Pa")})  # fmt: skip
    physics = [Physics(type="solid_mechanics",
                       features=[Feature(type="fixed", selection="Bar/Root"), push])]  # fmt: skip
    run = _run(tmp_path, physics, [SolveStep(type="stationary")], solver)
    tip = run.mesh.groups["Bar/Tip"].node_ids
    ux = run.results.last("displacement").at(tip)[:, 0].mean()
    print(f"moose: stretch {ux:.7g} m, F L / E A {FORCE * L / (E * A):.7g} m")
    assert ux == pytest.approx(FORCE * L / (E * A), rel=0.02)  # a negative pressure pulls


@moose
def test_a_bar_in_uniaxial_stress_gives_its_stress_and_reaction(tmp_path, solver):
    """plastic_bar's bar, elastic: pulled 0.1 mm on 100 mm, sigma = E eps = 200 MPa at
    every node, the tip's reaction E eps A = 20 kN."""
    from puzzle.model.schema import Material, MaterialModels

    p = plastic_bar(solver, strain=1e-3)
    steel = next(o for o in p.objects.values() if isinstance(o, Material))
    steel.models = MaterialModels()
    study = next(s for s in p.objects.values() if s.name == "Pull")
    study.steps = [SolveStep(type="stationary")]
    run = run_study(p, study.id, tmp_path, tmp_path / "run", timeout_s=600)
    last = run.results.steps[-1].fields
    tip = run.mesh.groups["Bar/Tip"].node_ids
    force = float(last["reaction_force"].at(tip)[:, 0].sum())
    stress = last["stress"].values[:, 0]
    print(f"moose: stress {stress.min() / 1e6:.6f}..{stress.max() / 1e6:.6f} MPa, "
          f"tip reaction {force:.4f} N")  # fmt: skip
    assert stress == pytest.approx(200e6, rel=1e-6)
    assert force == pytest.approx(2e11 * 1e-3 * 1e-4, rel=1e-6)
    assert pytest.approx(0.1) == BAR_L


@moose
def test_steady_conduction_is_linear(tmp_path, solver):
    hot = Feature(type="temperature", selection="Bar/Root",
                  values={"T": Quantity(value=100, unit="degC")})  # fmt: skip
    cold = Feature(type="temperature", selection="Bar/Tip",
                   values={"T": Quantity(value=20, unit="degC")})  # fmt: skip
    physics = [Physics(type="heat_transfer", features=[hot, cold],
                       settings={"temperature_dependent_materials": False})]  # fmt: skip
    run = _run(tmp_path, physics, [SolveStep(type="stationary")], solver)
    temperature = run.results.last("temperature")
    x = run.mesh.node_coords(temperature.ids)[:, 0]
    assert np.allclose(temperature.values[:, 0], 373.15 - 80.0 * x / L, atol=1e-6)


@moose
@pytest.mark.parametrize("scheme", ["backward_euler", "bdf2", "crank_nicolson"])
def test_transient_conduction_matches_the_series_solution(tmp_path, solver, scheme):
    errors = _transient_errors(tmp_path, solver, {"time_scheme": scheme})
    print(f"moose {scheme}: largest error against the series at {END / 2:g}, {END:g} s: "
          f"{errors} K")  # fmt: skip
    if scheme == "backward_euler":  # O(dt), 0.346 K on the four other FE solvers
        assert max(errors) < 0.36
    elif scheme == "bdf2":
        assert max(errors) < 0.02
    else:
        assert max(errors) < 0.02 * 80
