"""Plasticity (ADR 0020): a bar pulled 1 % past yield, on CalculiX and Code_Aster,
against the closed form of bilinear isotropic hardening (see plastic_bar.py).

Checked at every node, at the last increment: the axial stress, the equivalent plastic
strain, and the directional plastic strains (ep_xx = ep, ep_yy = ep_zz = -ep/2, no
shear); and that each increment is kept, so a stress-strain history can be drawn.
"""

import numpy as np
import pytest
from plastic_bar import EP, NU, STRESS, SY, E, H, plastic_bar
from solvers import over

from puzzle.solve import run_study


@over("calculix", "code_aster", "moose")
def test_a_bar_yields_as_bilinear_hardening_says(solver, tmp_path):
    p = plastic_bar(solver, increments=10)
    study = next(s for s in p.objects.values() if s.name == "Pull")
    results = run_study(p, study.id, tmp_path, tmp_path / "run", timeout_s=900).results
    assert [round(s.value, 6) for s in results.steps] == [round(0.1 * i, 6) for i in range(1, 11)]
    last = results.steps[-1].fields
    for name in ("stress", "plastic_strain_equivalent"):
        v = last[name].values[:, 0]
        print(f"{solver} {name}: {v.min():.8g} .. {v.max():.8g}")
    # CalculiX's .frd keeps 5 digits; Code_Aster's tables 11; MOOSE's return mapping
    # stops at its own tolerance.
    tol = {"calculix": 2e-5, "code_aster": 1e-8}.get(solver, 1e-6)
    assert last["stress"].values[:, 0] == pytest.approx(STRESS, rel=tol)
    assert last["plastic_strain_equivalent"].values[:, 0] == pytest.approx(EP, rel=tol)
    ep = last["plastic_strain"].values
    assert ep[:, 0] == pytest.approx(EP, rel=tol)
    assert ep[:, 1] == pytest.approx(-EP / 2, rel=tol) and ep[:, 2] == pytest.approx(
        -EP / 2, rel=tol
    )
    assert np.abs(ep[:, 3:]).max() < 1e-9
    # Before yield (0.1 of the pull: 0.1 % strain, 200 MPa) nothing is plastic.
    first = results.steps[0].fields
    assert np.abs(first["plastic_strain_equivalent"].values).max() < 1e-9
    assert first["stress"].values[:, 0] == pytest.approx(200e6, rel=tol)


@over("calculix", "code_aster", "moose")
def test_a_bar_drawn_to_large_strain(solver, tmp_path):
    """Large strain plasticity (ADR 0082 decision 6): the bar drawn to 1.3 of its length
    with geometric nonlinearity (CalculiX NLGEOM; Code_Aster GDEF_LOG on its mixed u-p
    3D_INCO_UPG, since plain quadratic tetrahedra stalled at 1.21). In log strain,
    ln 1.3 = s/E + ep with s = sy + H ep, the true stress: ep = 0.2605, s = 380.2 MPa,
    where small strain would give 399 MPa. The force is s times the current area,
    A0 exp(2 (-nu s/E - ep/2))."""
    stretch = 1.3
    p = plastic_bar(solver, increments=30, strain=stretch - 1, large=True)
    if solver == "code_aster":  # plain quadratic tetrahedra lock under plastic flow
        from puzzle.model.schema import Component, ElementChoice

        comp = next(o for o in p.objects.values() if isinstance(o, Component))
        comp.elements = [ElementChoice(selection="Bar/Solid", formulation="mixed_up")]
    study = next(s for s in p.objects.values() if s.name == "Pull")
    run = run_study(p, study.id, tmp_path, tmp_path / "run", timeout_s=1800)
    last = run.results.steps[-1].fields
    ep = (np.log(stretch) - SY / E) / (1 + H / E)
    stress = SY + H * ep
    area = 1e-4 * np.exp(2 * (-NU * stress / E - ep / 2))
    tip = run.mesh.groups["Bar/Tip"].node_ids
    force = float(last["reaction_force"].at(tip)[:, 0].sum())
    got = float(np.mean(last["stress"].values[:, 0]))
    equivalent = float(np.mean(last["plastic_strain_equivalent"].values[:, 0]))
    print(
        f"{solver} drawn to 1.3: stress {got / 1e6:.4f} MPa ({stress / 1e6:.4f}), ep "
        f"{equivalent:.5f} ({ep:.5f}), force {force:.2f} N ({stress * area:.2f})"
    )
    # MOOSE measured −3.5e-5, −8e-5 and −1.5e-5 (2026-12-06)
    tight = solver == "moose"
    assert got == pytest.approx(stress, rel=1e-4 if tight else 5e-3)
    assert equivalent == pytest.approx(ep, rel=2e-4 if tight else 1e-2)
    assert force == pytest.approx(stress * area, rel=1e-4 if tight else 5e-3)


@over("calculix", "code_aster", "moose")
def test_a_slow_pull_in_time_yields_as_a_static_one(solver, tmp_path):
    """Plasticity in a transient step (ADR 0090 ASTER-2, CCX-13): the bar pulled by the
    force that gives the closed form's stress (s A), ramped over 1 s, a million times
    the bar's lowest period, so inertia is nil and the end state is the static one:
    ep = (s - sy) / H, the tip 1 mm out. Code_Aster's DYNA_NON_LINE ran ELAS here (2.0e9
    Pa from a pulled displacement); CalculiX's fixed-increment *DYNAMIC, DIRECT diverged
    past yield, so a yielding transient steps automatically, as under large deflection."""
    from puzzle.model.schema import Amplitude, Component, Feature, Quantity, SolveStep

    p = plastic_bar(solver)
    study = next(s for s in p.objects.values() if s.name == "Pull")
    comp = p.get(study.component, Component)
    ramp = p.add(Amplitude(name="Ramp", points=[(0.0, 0.0), (1.0, 1.0)]))
    physics = comp.physics[0]
    physics.features = [f for f in physics.features if f.selection != "Bar/Tip"] + [
        Feature(type="force", selection="Bar/Tip",
                values={"x": Quantity(value=STRESS * 1e-4, unit="N")}, amplitude=ramp.id)
    ]  # fmt: skip
    study.steps = [SolveStep(type="transient", settings={"time_step": 0.1, "end_time": 1.0})]
    run = run_study(p, study.id, tmp_path, tmp_path / "run", timeout_s=900)
    last = run.results.steps[-1].fields
    assert run.results.steps[-1].value == pytest.approx(1.0)
    equivalent = last["plastic_strain_equivalent"].values[:, 0]
    tip = run.mesh.groups["Bar/Tip"].node_ids
    reach = float(np.mean(last["displacement"].at(tip)[:, 0]))
    print(f"{solver} slow pull in time: ep {equivalent.mean():.6g} ({EP:.6g}), tip "
          f"{reach * 1e3:.6f} mm (1 mm), stress {last['stress'].values[:, 0].mean() / 1e6:.4f}"
          f" MPa ({STRESS / 1e6:.4f})")  # fmt: skip
    assert equivalent == pytest.approx(EP, rel=1e-3)
    assert reach == pytest.approx(1e-3, rel=1e-3)
    assert last["stress"].values[:, 0] == pytest.approx(STRESS, rel=1e-3)


@over("calculix", "code_aster")
def test_a_heated_bar_yields_on_its_mechanical_strain(solver, tmp_path):
    """ADR 0090 COMMON-2: CalculiX gives PEEQ only, and Puzzle made the tensor from the
    total strain, thermal part and all. The bar heated 100 K (alpha 1.2e-5, so 1.2e-3
    of free expansion) and pulled 1 % yields on the rest: ep = (eps - alpha dT - sy/E)
    / (1 + H/E) = 7.5338e-3 in x, -ep/2 across, where the total strain gave 1.2e-3 more
    on every diagonal."""
    from puzzle.model.schema import Component, Feature, Material, Quantity

    alpha, dt = 1.2e-5, 100.0
    p = plastic_bar(solver, increments=10)
    steel = next(o for o in p.objects.values() if isinstance(o, Material))
    steel.properties["thermal_expansion"] = Quantity(value=alpha, unit="1/K")
    comp = next(o for o in p.objects.values() if isinstance(o, Component))
    comp.physics[0].features.append(
        Feature(
            type="body_temperature",
            selection="Bar/Solid",
            values={"T": Quantity(value=20 + dt, unit="degC")},
        )
    )
    study = next(s for s in p.objects.values() if s.name == "Pull")
    results = run_study(p, study.id, tmp_path, tmp_path / "run", timeout_s=900).results
    ep = (0.01 - alpha * dt - SY / E) / (1 + H / E)
    last = results.steps[-1].fields
    got = last["plastic_strain"].values
    print(f"{solver} heated bar: ep_xx {np.mean(got[:, 0]):.6g}, ep_yy {np.mean(got[:, 1]):.6g} "
          f"(closed form {ep:.6g}, {-ep / 2:.6g})")  # fmt: skip
    tol = 2e-4 if solver == "calculix" else 1e-6  # .frd: 6 digits of a difference
    assert last["plastic_strain_equivalent"].values[:, 0] == pytest.approx(ep, rel=tol)
    assert got[:, 0] == pytest.approx(ep, rel=tol)
    assert got[:, 1] == pytest.approx(-ep / 2, rel=tol) and got[:, 2] == pytest.approx(
        -ep / 2, rel=tol
    )
    assert np.abs(got[:, 3:]).max() < 1e-8
