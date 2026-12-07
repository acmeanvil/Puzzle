"""Every adapter through the whole pipeline (geometry, mesh, input, solve, results).

The same closed-form checks run for each solver; a solver that isn't available is skipped.

Steel bar 200 x 10 x 10 mm, fixed at x = 0. Skipped when CalculiX isn't available.
"""

import math

import numpy as np
import pytest
from conftest_geometry import BAR, bar_project, write_bar_step
from solvers import available, over

from puzzle.jobs import runtime_for
from puzzle.materials import library_material
from puzzle.model import Feature, Physics, Quantity, SolveStep, Study
from puzzle.solve import run_study

solver = over("calculix", "elmer", "code_aster", "fenicsx")
# modal steps on MOOSE too (ADR 0111 step 2)
modal_solver = over("calculix", "elmer", "code_aster", "fenicsx", "moose")

# The closed-form references assume constant properties; steel's EN tables are ignored.
CONSTANT_K = {"temperature_dependent_materials": False}
STEEL = library_material("structural_steel").properties
E, NU, RHO = (STEEL[k].to_si() for k in ("youngs_modulus", "poissons_ratio", "density"))
L, B, H = BAR
I = B * H**3 / 12  # noqa: E741
A = B * H
FORCE = 100.0  # N, downwards at the tip


def _run(tmp_path, physics, steps, solver):
    step = write_bar_step(tmp_path / "bar.step")
    project, comp = bar_project(step, physics)
    study = project.add(Study(name="s", component=comp.id, solver=solver, steps=steps))
    return run_study(project, study.id, tmp_path, tmp_path / "run", timeout_s=300)


def _tip_deflection(run):
    tip = run.mesh.groups["Bar/Tip"].node_ids
    return run.results.last("displacement").at(tip)[:, 1].mean()


def _expected_deflection():
    shear = FORCE * L / ((5 / 6) * (E / (2 * (1 + NU))) * A)
    return -(FORCE * L**3 / (3 * E * I) + shear)


@solver
def test_cantilever_tip_force(tmp_path, solver):
    load = Feature(
        type="force", selection="Bar/Tip", values={"y": Quantity(value=-FORCE, unit="N")}
    )
    physics = [
        Physics(
            type="solid_mechanics", features=[Feature(type="fixed", selection="Bar/Root"), load]
        )
    ]
    run = _run(tmp_path, physics, [SolveStep(type="stationary")], solver)
    assert _tip_deflection(run) == pytest.approx(_expected_deflection(), rel=0.02)
    root_stress = run.results.last("stress")
    assert root_stress.values.shape[1] == 6


@over("elmer", "code_aster", "fenicsx")
def test_the_same_mesh_gives_calculix_tip_deflection(tmp_path, solver):
    """CLAUDE.md's adapter table: Elmer "agrees with CalculiX to 4 digits" (ADR 0090
    package 15: no test said so). The cantilever meshed once (Gmsh is deterministic in a
    process), solved by CalculiX and by the other solver: quadratic tetrahedra both.
    Measured 2026-11-18: Elmer +2.20e-7, Code_Aster and FEniCSx +2.21e-7."""
    if not available("calculix"):
        pytest.skip("needs CalculiX for the reference")
    load = Feature(
        type="force", selection="Bar/Tip", values={"y": Quantity(value=-FORCE, unit="N")}
    )
    physics = [
        Physics(
            type="solid_mechanics", features=[Feature(type="fixed", selection="Bar/Root"), load]
        )
    ]
    for sub in ("ccx", solver):
        (tmp_path / sub).mkdir()
    ccx = _tip_deflection(_run(tmp_path / "ccx", physics, [SolveStep(type="stationary")],
                               "calculix"))  # fmt: skip
    got = _tip_deflection(_run(tmp_path / solver, physics, [SolveStep(type="stationary")],
                               solver))  # fmt: skip
    print(f"{solver}: tip {got:.7g} m, CalculiX {ccx:.7g} m, {got / ccx - 1:+.2e}")
    assert got == pytest.approx(ccx, rel=1e-5)


@solver
def test_cantilever_tip_traction_as_pressure_on_a_side_face(tmp_path, solver):
    # The same resultant applied as pressure on the top face near the tip would differ;
    # instead push the tip face along x and check the axial stretch F L / (E A).
    push = Feature(
        type="pressure", selection="Bar/Tip", values={"p": Quantity(value=-FORCE / A, unit="Pa")}
    )
    physics = [
        Physics(
            type="solid_mechanics", features=[Feature(type="fixed", selection="Bar/Root"), push]
        )
    ]
    run = _run(tmp_path, physics, [SolveStep(type="stationary")], solver)
    tip = run.mesh.groups["Bar/Tip"].node_ids
    ux = run.results.last("displacement").at(tip)[:, 0].mean()
    assert ux == pytest.approx(FORCE * L / (E * A), rel=0.02)  # negative pressure pulls outward


@modal_solver
def test_cantilever_first_bending_frequency(tmp_path, solver):
    physics = [
        Physics(type="solid_mechanics", features=[Feature(type="fixed", selection="Bar/Root")])
    ]
    run = _run(tmp_path, physics, [SolveStep(type="modal", settings={"modes": 4})], solver)
    f1 = 1.875104**2 / (2 * math.pi * L**2) * math.sqrt(E * I / (RHO * A))
    modes = run.results.modes()
    print(f"{solver}: " + ", ".join(f"{m.value:.5g}" for m in modes) + f" Hz; exact {f1:.5g}")
    assert len(modes) == 4
    assert all(m.kind == "modal" for m in modes)
    # A square section gives two equal first bending modes (y and z).
    assert modes[0].value == pytest.approx(f1, rel=0.03)
    assert modes[1].value == pytest.approx(f1, rel=0.03)


@modal_solver
def test_free_free_bending_frequency(tmp_path, solver):
    """No supports (ADR 0090 to-check 3): six rigid-body modes near 0 Hz, then the bar's
    first free-free bending pair, (4.730)² / 2π L² √(EI / ρA) = 1329 Hz (Euler-Bernoulli;
    1317 Hz measured on CalculiX, Elmer, FEniCSx and MOOSE, shear and the mesh: -0.9 %;
    MOOSE's a solve per mode, ADR 0111).
    FEniCSx's shift-invert at 0 factors the singular K on round-off pivots, on PETSc and
    on SciPy alike. Code_Aster's shift 0 fails on it (ALGELINE3_81), so it refuses."""
    physics = [Physics(type="solid_mechanics", features=[], settings=CONSTANT_K)]
    steps = [SolveStep(type="modal", settings={"modes": 10})]
    if solver == "code_aster":
        with pytest.raises(Exception, match="no supports isn't written yet"):
            _run(tmp_path, physics, steps, solver)
        return
    modes = [m.value for m in _run(tmp_path, physics, steps, solver).results.modes()]
    f1 = 4.730041**2 / (2 * math.pi * L**2) * math.sqrt(E * I / (RHO * A))
    print(f"{solver}: " + ", ".join(f"{f:.4g}" for f in modes) + f" Hz; exact {f1:.5g}")
    assert len(modes) == 10
    assert max(modes[:6]) < 1e-3 * f1  # rigid
    assert modes[6] == pytest.approx(f1, rel=0.015) and modes[7] == pytest.approx(f1, rel=0.015)


@solver
def test_steady_conduction_is_linear(tmp_path, solver):
    hot = Feature(
        type="temperature", selection="Bar/Root", values={"T": Quantity(value=100, unit="degC")}
    )
    cold = Feature(
        type="temperature", selection="Bar/Tip", values={"T": Quantity(value=20, unit="degC")}
    )
    run = _run(
        tmp_path,
        [Physics(type="heat_transfer", features=[hot, cold], settings=CONSTANT_K)],
        [SolveStep(type="stationary")],
        solver,
    )

    temperature = run.results.last("temperature")
    x = run.mesh.node_coords(temperature.ids)[:, 0]
    expected = 373.15 - 80.0 * x / L
    assert np.allclose(temperature.values[:, 0], expected, atol=1e-6)


@pytest.mark.skipif(not runtime_for("calculix").available("ccx"), reason="calculix not available")
def test_unchanged_study_reuses_the_stored_run(tmp_path):
    from puzzle.results import ResultStore

    step = write_bar_step(tmp_path / "bar.step")
    load = Feature(
        type="force", selection="Bar/Tip", values={"y": Quantity(value=-FORCE, unit="N")}
    )
    physics = [
        Physics(
            type="solid_mechanics", features=[Feature(type="fixed", selection="Bar/Root"), load]
        )
    ]
    project, comp = bar_project(step, physics)
    study = project.add(
        Study(name="s", component=comp.id, solver="calculix", steps=[SolveStep(type="stationary")])
    )
    store = ResultStore(tmp_path / "results")

    fresh = run_study(project, study.id, tmp_path, tmp_path / "run1", store=store)
    again = run_study(project, study.id, tmp_path, tmp_path / "run2", store=store)
    assert not fresh.cached and again.cached
    assert again.run_id == fresh.run_id
    assert _tip_deflection(again) == pytest.approx(_tip_deflection(fresh), rel=1e-12)

    load.values["y"] = Quantity(value=-2 * FORCE, unit="N")  # a changed input is a new run
    changed = run_study(project, study.id, tmp_path, tmp_path / "run3", store=store)
    assert not changed.cached
    assert _tip_deflection(changed) == pytest.approx(2 * _tip_deflection(fresh), rel=1e-6)
    assert len(store.runs()) == 2


@solver
def test_hexahedra_axial_stretch_and_conduction(tmp_path, solver):
    """Linear hexes reproduce uniform stretch and linear conduction exactly."""
    step = write_bar_step(tmp_path / "bar.step")
    hexes = {"element_shape": "hexahedra", "element_order": 1}
    push = Feature(
        type="pressure", selection="Bar/Tip", values={"p": Quantity(value=-FORCE / A, unit="Pa")}
    )
    project, comp = bar_project(
        step,
        [
            Physics(
                type="solid_mechanics", features=[Feature(type="fixed", selection="Bar/Root"), push]
            )
        ],
        **hexes,
    )
    study = project.add(
        Study(name="s", component=comp.id, solver=solver, steps=[SolveStep(type="stationary")])
    )
    run = run_study(project, study.id, tmp_path, tmp_path / "solid", timeout_s=600)
    assert {b.element for b in run.mesh.blocks if b.dim == 3} == {"hex8"}
    tip = run.mesh.groups["Bar/Tip"].node_ids
    ux = run.results.last("displacement").at(tip)[:, 0].mean()
    assert ux == pytest.approx(FORCE * L / (E * A), rel=0.02)

    hot = Feature(
        type="temperature", selection="Bar/Root", values={"T": Quantity(value=100, unit="degC")}
    )
    cold = Feature(
        type="temperature", selection="Bar/Tip", values={"T": Quantity(value=20, unit="degC")}
    )
    project, comp = bar_project(
        step, [Physics(type="heat_transfer", features=[hot, cold], settings=CONSTANT_K)], **hexes
    )
    study = project.add(
        Study(name="t", component=comp.id, solver=solver, steps=[SolveStep(type="stationary")])
    )
    run = run_study(project, study.id, tmp_path, tmp_path / "heat", timeout_s=600)
    temperature = run.results.last("temperature")
    x = run.mesh.node_coords(temperature.ids)[:, 0]
    assert np.allclose(temperature.values[:, 0], 373.15 - 80.0 * x / L, atol=1e-6)


DT, END = 10.0, 600.0  # s


def _bar_temperature(x, t, alpha, t0=293.15, t1=373.15, terms=200):
    """Bar at t0, end x = 0 held at t1 from t = 0, everything else insulated."""
    n = np.arange(terms)[:, None]
    lam = (2 * n + 1) * np.pi / (2 * L)
    series = 4 / ((2 * n + 1) * np.pi) * np.sin(lam * x) * np.exp(-(lam**2) * alpha * t)
    return t1 + (t0 - t1) * series.sum(axis=0)


@solver
def test_transient_conduction_matches_the_series_solution(tmp_path, solver):
    errors = _transient_errors(tmp_path, solver, {})
    print(f"{solver}: largest error against the series at END/2, END: {errors} K")
    # Backward Euler's O(dt) error, 0.346 K of the 80 K step at 300 s on all four solvers
    # (2026-11-15; 2026-11-18: CalculiX 0.3464, Elmer 0.3460, Code_Aster and FEniCSx
    # 0.3457 K, and 0.143 K at 600 s), as CLAUDE.md quotes: held to 0.36 K.
    assert max(errors) < 0.36


def _scheme_cases():
    from puzzle.adapters import available_adapters

    adapters = available_adapters()
    for solver in ("calculix", "elmer", "code_aster", "fenicsx"):
        for scheme in sorted(adapters[solver].capabilities.time_schemes):
            yield pytest.param(
                solver,
                scheme,
                id=f"{solver}-{scheme}",
                marks=pytest.mark.skipif(not available(solver), reason=f"{solver} not available"),
            )


@pytest.mark.parametrize(("solver", "scheme"), list(_scheme_cases()))
def test_time_schemes(tmp_path, solver, scheme):
    settings = {"time_scheme": scheme} | ({"theta": 0.6} if scheme == "theta" else {})
    errors = _transient_errors(tmp_path, solver, settings)
    print(
        f"{solver} {scheme}: max error {errors[0]:.3f} K at {END / 2:g} s, "
        f"{errors[1]:.3f} K at {END:g} s"
    )
    assert max(errors) < 0.02 * 80
    if scheme == "bdf2":
        assert max(errors) < 0.02  # second order: ~50x below backward Euler's 0.35 K here


@solver
def test_transient_output_every_keeps_each_field_at_its_time(tmp_path, solver):
    """`output_every = 2` (ADR 0023): the results are every second step's, each at its own
    time. Elmer once wrote a file every step while the times were thinned, so the values
    of 10..300 s came back labelled 20..600 s and the rest was dropped (ADR 0090 ELMER-1).
    Reference: the same solver's every-step run at the same times (the same increments, so
    equal to rounding), and the series solution at END/2 and END within 1 % of the 80 K
    step as the every-step benchmark. Measured 2026-11-17: equal (0 K; FEniCSx 3e-13 K) on
    CalculiX, Elmer, Code_Aster and FEniCSx; 0.346 K at 300 s, 0.143 K at 600 s on each."""
    every, _ = _transient_run(tmp_path / "every", solver, {})
    thinned, alpha = _transient_run(tmp_path / "thinned", solver, {"output_every": 2})

    def by_time(run):
        return {s.value: s.fields["temperature"] for s in run.results.steps
                if "temperature" in s.fields and s.value > 0}  # fmt: skip

    full, kept = by_time(every), by_time(thinned)
    # CalculiX writes a step's last increment whatever the frequency; here it is a 2nd.
    assert sorted(kept) == pytest.approx([2 * DT * k for k in range(1, round(END / DT) // 2 + 1)])
    worst = 0.0
    for t, field in kept.items():
        reference = full[next(u for u in full if u == pytest.approx(t, rel=1e-9))]
        assert np.array_equal(field.ids, reference.ids)
        worst = max(worst, float(np.abs(field.values - reference.values).max()))
    errors = []
    for t in (END / 2, END):
        field = kept[next(u for u in kept if u == pytest.approx(t, rel=1e-9))]
        x = thinned.mesh.node_coords(field.ids)[:, 0]
        errors.append(float(np.abs(field.values[:, 0] - _bar_temperature(x, t, alpha)).max()))
    print(f"{solver}: largest difference from every step {worst:.3g} K; series {errors}")
    assert worst < 1e-6
    assert max(errors) < 0.01 * 80


def _transient_errors(tmp_path, solver, scheme_settings) -> list[float]:
    """Max error against the series solution at END/2 and END."""
    run, alpha = _transient_run(tmp_path, solver, scheme_settings)
    times = sorted({s.value for s in run.results.steps if "temperature" in s.fields})
    assert times[-1] == pytest.approx(END, rel=1e-6)
    assert len(times) >= 10  # a time series, not just the end state
    errors = []
    for t in (END / 2, END):
        state = next(s for s in run.results.steps if s.value == pytest.approx(t, rel=1e-6))
        temperature = state.fields["temperature"]
        x = run.mesh.node_coords(temperature.ids)[:, 0]
        exact = _bar_temperature(x, t, alpha)
        errors.append(float(np.abs(temperature.values[:, 0] - exact).max()))
    return errors


def _transient_run(tmp_path, solver, scheme_settings):
    """The bar heated at its root from 20 degC, and its diffusivity."""
    tmp_path.mkdir(exist_ok=True)
    step = write_bar_step(tmp_path / "bar.step")
    hot = Feature(
        type="temperature", selection="Bar/Root", values={"T": Quantity(value=100, unit="degC")}
    )
    heat = Physics(
        type="heat_transfer",
        features=[hot],
        settings={"initial_temperature": Quantity(value=20, unit="degC"), **CONSTANT_K},
    )
    project, comp = bar_project(step, [heat], mesh_size_mm=5)
    transient = SolveStep(
        type="transient",
        settings={
            "time_step": Quantity(value=DT, unit="s"),
            "end_time": Quantity(value=END, unit="s"),
            **scheme_settings,
        },
    )
    study = project.add(Study(name="t", component=comp.id, solver=solver, steps=[transient]))
    run = run_study(project, study.id, tmp_path, tmp_path / "run", timeout_s=1200)

    steel = library_material("structural_steel").properties
    k, rho, cp = (steel[p].to_si() for p in ("thermal_conductivity", "density", "specific_heat"))
    return run, k / (rho * cp)
