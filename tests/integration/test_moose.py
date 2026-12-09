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


@moose
def test_progress_follows_the_solve(tmp_path, solver):
    """ADR 0054 on MOOSE: test_progress_live_fe.py's transient bar (20 steps of 20 s) as
    it solves, each step an increment and a converged event with Newton's relative
    residual under its criterion, kept with the run; the tracker is noted as not
    followed (MOOSE's results are read at the end)."""
    from test_progress_live_fe import DT, END, _project

    from puzzle import progress
    from puzzle.results.store import ResultStore

    project, study = _project(tmp_path, solver)
    seen = []
    store = ResultStore(tmp_path / "results")
    run = run_study(project, study.id, tmp_path, tmp_path / "run", store=store,
                    on_event=seen.append, timeout_s=1200)  # fmt: skip
    steps = round(END / DT)
    increments = [e for e in seen if isinstance(e, progress.Increment)]
    assert [round(e.time, 6) for e in increments] == [round(DT * k, 6) for k in range(1, steps + 1)]
    assert len([e for e in seen if isinstance(e, progress.Converged)]) == steps
    last = [e for e in seen if isinstance(e, progress.Iteration)][-1]
    assert last.residuals["relative"] <= last.criteria["relative"]
    s = progress.state(seen)
    assert s.fraction() == pytest.approx(1.0) and not s.failed and s.equations
    notes = [e.text for e in seen if isinstance(e, progress.Message)]
    assert any(n.startswith("Not tracked: Far end") for n in notes)
    assert store.read_progress(run.run_id)


@moose
def test_heat_and_structure_solved_together_bend_the_bar(tmp_path, solver):
    """Step 4 (thermal expansion): test_transfers.py's thermal bending, the bar held at
    120 C below and 20 C above, solved in one MOOSE run instead of a study and a
    transfer: the tip lifts alpha dT L^2 / 2h and stretches alpha dT L / 2."""
    from test_transfers import LIFT, STRETCH, _project, _tip

    from puzzle.model.schema import Component, Transfer

    p, static = _project(tmp_path, "calculix", solver)
    for key in [k for k, o in p.objects.items() if isinstance(o, Transfer)]:
        del p.objects[key]
    comp = p.get(static.component, Component)
    comp.couplings = ["thermal_expansion"]
    static.steps = [SolveStep(type="stationary")]  # both physics, one step
    run = run_study(p, static.id, tmp_path, tmp_path / "run", timeout_s=900)
    stretch, lift = _tip(run)
    hot = run.results.last("temperature").values[:, 0].max()
    print(
        f"moose coupled: tip lift {lift:.6e} ({LIFT:.6e}, {lift / LIFT - 1:+.3%}), "
        f"stretch {stretch:.6e} ({STRETCH:.6e}, {stretch / STRETCH - 1:+.3%}), "
        f"hottest {hot - 273.15:.4f} C"
    )
    assert hot == pytest.approx(120 + 273.15, abs=1e-6)
    # the displacements' kernels take the temperature (d eps_th / dT in the Jacobian):
    # Newton then converges in one iteration, as a linear problem should (four without)
    log = next((tmp_path / "run").rglob("solver.log")).read_text(encoding="utf-8")
    assert "Missing coupled" not in log
    assert "2 Nonlinear |R|" not in log
    assert lift == pytest.approx(LIFT, rel=0.02)
    assert stretch == pytest.approx(STRETCH, rel=0.02)
    if not available("calculix"):
        return
    # the same mesh's one-way chain on CalculiX (the clamp makes both +0.87 % on the lift)
    (tmp_path / "ccx").mkdir()
    chain, ccx_static = _project(tmp_path / "ccx", "calculix", "calculix")
    ccx_stretch, ccx_lift = _tip(run_study(chain, ccx_static.id, tmp_path / "ccx",
                                           tmp_path / "ccx" / "run", timeout_s=900))  # fmt: skip
    print(
        f"moose coupled against CalculiX's chain: lift {lift / ccx_lift - 1:+.2e}, "
        f"stretch {stretch / ccx_stretch - 1:+.2e}"
    )
    # measured −9.5e-7 and +7.6e-8 with conduction on the undeformed mesh (on the
    # deformed one, MOOSE's default beside displacements: 3.3e-6 and 2.0e-4)
    assert lift == pytest.approx(ccx_lift, rel=1e-5)
    assert stretch == pytest.approx(ccx_stretch, rel=1e-6)


@moose
def test_settings_and_pass_through_are_written_and_solve(tmp_path, solver):
    """ADR 0023 on MOOSE (ADR 0111 decision 3): the shared tolerance, iteration limit and
    iterative linear solver (GMRES on BoomerAMG), its own linear tolerance, and expert
    overrides by block path, a new block among them, all in `job.i`; the iterative
    cantilever's tip equals the direct one's."""
    from conftest_geometry import bar_project, write_bar_step

    from puzzle.model import Study

    load = Feature(type="force", selection="Bar/Tip",
                   values={"y": Quantity(value=-FORCE, unit="N")})  # fmt: skip
    physics = [Physics(type="solid_mechanics",
                       features=[Feature(type="fixed", selection="Bar/Root"), load])]  # fmt: skip
    (tmp_path / "direct").mkdir()
    direct = _tip_deflection(_cantilever(tmp_path / "direct", solver))
    step = write_bar_step(tmp_path / "bar.step")
    project, comp = bar_project(step, physics)
    study = project.add(Study(
        name="s", component=comp.id, solver=solver,
        steps=[SolveStep(type="stationary", settings={
            "linear_solver": "iterative", "tolerance": 1e-9, "max_iterations": 7})],
        solver_settings={"moose": {"linear_tolerance": 1e-12}},
        expert_settings={"moose": {"Executioner/l_max_its": "2000",
                                   "Preconditioning/smp/type": "SMP",
                                   "Preconditioning/smp/full": "true"}}))  # fmt: skip
    run = run_study(project, study.id, tmp_path, tmp_path / "run", timeout_s=300)
    text = next((tmp_path / "run").rglob("job.i")).read_text(encoding="utf-8")
    for line in ("petsc_options_value = 'gmres hypre boomeramg'", "nl_rel_tol = 1e-09",
                 "nl_max_its = 7", "l_tol = 1e-12", "l_max_its = 2000",
                 "[Preconditioning]", "full = true"):  # fmt: skip
        assert line in text, line
    got = _tip_deflection(run)
    print(f"moose: iterative tip {got:.9g} m, direct {direct:.9g} m, {got / direct - 1:+.2e}")
    assert got == pytest.approx(direct, rel=1e-8)


@moose
def test_a_hot_bar_softens_as_its_table_says(tmp_path, solver):
    """ADR 0111, temperature-dependent elasticity: the steel bar held at 20 C at its root
    and 400 C at its tip (conduction: T linear along it), pulled by F at the tip, its E
    falling linearly from 200 to 100 GPa over that range (nu = 0, so the stress is
    uniaxial everywhere). The stretch is F/A ∫ dx / E(x) = F L ln(E0/E1) / (A (E0 - E1)),
    2 ln 2 times the cold bar's; with no thermal expansion asked for, none is written."""
    from conftest_geometry import bar_project, write_bar_step

    from puzzle.model import Study
    from puzzle.model.schema import Material, PropertyTable, TablePoint

    t0, t1, e0, e1, pull = 293.15, 673.15, 200e9, 100e9, 2000.0
    heat = Physics(type="heat_transfer", settings={"temperature_dependent_materials": False},
                   features=[Feature(type="temperature", selection="Bar/Root",
                                     values={"T": Quantity(value=t0, unit="K")}),
                             Feature(type="temperature", selection="Bar/Tip",
                                     values={"T": Quantity(value=t1, unit="K")})])  # fmt: skip
    tip = Feature(type="force", selection="Bar/Tip", values={"x": Quantity(value=pull, unit="N")})
    structure = Physics(type="solid_mechanics",
                        features=[Feature(type="fixed", selection="Bar/Root"), tip])  # fmt: skip
    project, comp = bar_project(write_bar_step(tmp_path / "bar.step"), [heat, structure])
    steel = project.get(comp.materials[0].material, Material)
    steel.properties["youngs_modulus"] = Quantity(value=e0, unit="Pa")
    steel.properties["poissons_ratio"] = Quantity(value=0.0)
    steel.tables = {"youngs_modulus": PropertyTable(unit="Pa", points=[
        TablePoint(temperature=t0, value=e0), TablePoint(temperature=t1, value=e1)])}  # fmt: skip
    comp.couplings = ["temperature_dependent_elasticity"]
    study = project.add(Study(name="s", component=comp.id, solver=solver,
                              steps=[SolveStep(type="stationary")]))  # fmt: skip
    run = run_study(project, study.id, tmp_path, tmp_path / "run", timeout_s=600)
    text = next((tmp_path / "run").rglob("job.i")).read_text(encoding="utf-8")
    assert "ComputeVariableIsotropicElasticityTensor" in text
    assert "eigenstrain" not in text
    log = next((tmp_path / "run").rglob("solver.log")).read_text(encoding="utf-8")
    assert "Missing coupled" not in log  # dC/dT in the displacements' Jacobian
    u = run.results.last("displacement")
    x = run.mesh.node_coords(u.ids)[:, 0]
    stretch = u.values[x > L - 1e-9][:, 0].mean()
    expected = pull * L * np.log(e0 / e1) / (A * (e0 - e1))
    sxx = run.results.last("stress").values[:, 0]
    print(f"moose softened: stretch {stretch:.9e} ({expected:.9e}, {stretch / expected - 1:+.2e}),"
          f" cold {pull * L / (A * e0):.6e}; sxx {sxx.min():.6e}..{sxx.max():.6e} "
          f"({pull / A:.6e})")  # fmt: skip
    # measured 2026-12-07: −5.96e-9 (2.5 mm tet10, two Newton iterations; 2 ln 2 = 1.386
    # times the cold bar's), sxx within 4.6e-5 of F/A at every node (averaged at nodes)
    assert stretch == pytest.approx(expected, rel=1e-7)
    assert sxx == pytest.approx(pull / A, rel=1e-4)
