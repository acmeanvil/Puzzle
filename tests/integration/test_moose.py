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
    assert lift == pytest.approx(ccx_lift, rel=1e-5)
    assert stretch == pytest.approx(ccx_stretch, rel=5e-4)


@moose
def test_a_current_heats_the_bar_by_joule_heating(tmp_path, solver):
    """Step 4 (Joule heating): test_transfers.py's 200 x 10 x 10 mm bar in copper, 10 mV
    across its length, both ends held at 20 C, the sides insulated. The current is
    uniform, sigma (V/L)^2 heats every volume alike, and the temperature is the parabola
    T0 + sigma V^2 x (L - x) / (2 k L^2), whose peak sigma V^2 / 8k is 1.854 K whatever
    the length. Second-order elements hold a parabola exactly."""
    from test_transfers import B, H, _bar
    from test_transfers import L as BAR

    from puzzle.materials import add_library_material, library_material
    from puzzle.model import (
        Component,
        Geometry,
        MaterialAssignment,
        MeshRecipe,
        PartInstance,
        Project,
        Study,
    )

    volts, t0 = 0.01, 20.0
    p = Project(name="joule")
    geo = p.add(Geometry(name="Bar", source="bar.step", selections=_bar(tmp_path / "bar.step")))
    copper = add_library_material(p, "copper")
    mesh = p.add(MeshRecipe(name="Fine", global_size=Quantity(value=4, unit="mm")))
    held = {"T": Quantity(value=t0, unit="degC")}
    ends = [Feature(type="temperature", selection=f"Bar/{s}", values=held)
            for s in ("Root", "Tip")]  # fmt: skip
    comp = p.add(Component(
        name="Bar", parts=[PartInstance(name="Bar", geometry=geo.id)], mesh=mesh.id,
        materials=[MaterialAssignment(material=copper.id, selection="Bar/Body")],
        couplings=["joule_heating"],
        physics=[
            Physics(type="heat_transfer", features=ends,
                    settings={"temperature_dependent_materials": False}),
            Physics(type="electric_currents", features=[
                Feature(type="electric_potential", selection="Bar/Root",
                        values={"V": Quantity(value=volts, unit="V")}),
                Feature(type="ground", selection="Bar/Tip")]),
        ],
    ))  # fmt: skip
    study = p.add(Study(name="Heated", component=comp.id, solver=solver,
                        steps=[SolveStep(type="stationary")]))  # fmt: skip
    run = run_study(p, study.id, tmp_path, tmp_path / "run", timeout_s=900)
    props = library_material("copper").properties
    sigma = props["electrical_conductivity"].to_si()
    k = props["thermal_conductivity"].to_si()
    temperature = run.results.last("temperature")
    x = run.mesh.node_coords(temperature.ids)[:, 0]
    exact = t0 + 273.15 + sigma * volts**2 * x * (BAR - x) / (2 * k * BAR**2)
    worst = np.abs(temperature.values[:, 0] - exact).max()
    potential = run.results.last("electric_potential")
    xv = run.mesh.node_coords(potential.ids)[:, 0]
    worst_v = np.abs(potential.values[:, 0] - volts * (1 - xv / BAR)).max()
    print(
        f"moose joule: peak {temperature.values[:, 0].max() - t0 - 273.15:.6f} K "
        f"({sigma * volts**2 / (8 * k):.6f}), worst {worst:.2e} K, potential {worst_v:.2e} V"
    )
    assert worst < 1e-9  # K; measured 5.1e-13 (2026-12-04)
    assert worst_v < 1e-12  # V; measured 8.7e-18
    # Puzzle's J = -sigma grad V (post.currents): sigma V / L along the bar everywhere, and
    # sigma V A / L (290 A) in at the root and out at the tip
    j = run.results.last("current_density").values
    j_bar = sigma * volts / BAR
    worst_j = np.abs(j - [j_bar, 0, 0]).max() / j_bar
    current = sigma * volts * B * H / BAR
    root, tip = run.results.last("terminal_current").values[0]
    print(f"moose joule: J worst {worst_j:.2e}, currents {root:.6f} {tip:.6f} A ({current:.6f})")
    assert worst_j < 1e-9  # relative; measured 9.8e-14 (2026-12-04)
    assert root == pytest.approx(current, rel=1e-9)  # 290.000000 A both ends
    assert tip == pytest.approx(-current, rel=1e-9)
