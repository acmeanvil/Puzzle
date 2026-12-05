"""Direct current and Joule heating on MOOSE, Elmer and FEniCSx (ADR 0111).

test_transfers.py's 200 x 10 x 10 mm bar in copper with 10 mV across its length (the
Root face at 10 mV, the Tip grounded, the sides insulated):

- the current is uniform: J = sigma V / L along the bar at every node, and I = sigma V
  A / L (290 A for copper) in at the root and out at the tip (`post.currents`);
- with heat transfer and the joule_heating coupling in one study, both ends held at
  20 C, sigma (V/L)^2 heats every volume alike and the temperature is the parabola
  T0 + sigma V^2 x (L - x) / (2 k L^2), peak sigma V^2 / 8k = 1.854220 K whatever the
  length. Second-order elements hold a linear potential and a parabola exactly.
"""

import numpy as np
import pytest
from solvers import over
from test_transfers import B, H, _bar
from test_transfers import L as BAR

from puzzle.materials import add_library_material, library_material
from puzzle.model import (
    Component,
    Feature,
    Geometry,
    MaterialAssignment,
    MeshRecipe,
    PartInstance,
    Physics,
    Project,
    Quantity,
    SolveStep,
    Study,
)
from puzzle.solve import run_study

VOLTS, T0 = 0.01, 20.0
three = over("moose", "elmer", "fenicsx")


def _run(tmp_path, solver, heated: bool):
    p = Project(name="joule")
    geo = p.add(Geometry(name="Bar", source="bar.step", selections=_bar(tmp_path / "bar.step")))
    copper = add_library_material(p, "copper")
    mesh = p.add(MeshRecipe(name="Fine", global_size=Quantity(value=4, unit="mm")))
    physics = [Physics(type="electric_currents", features=[
        Feature(type="electric_potential", selection="Bar/Root",
                values={"V": Quantity(value=VOLTS, unit="V")}),
        Feature(type="ground", selection="Bar/Tip")])]  # fmt: skip
    if heated:
        held = {"T": Quantity(value=T0, unit="degC")}
        physics.append(Physics(type="heat_transfer",
                               features=[Feature(type="temperature", selection=f"Bar/{s}",
                                                 values=held) for s in ("Root", "Tip")],
                               settings={"temperature_dependent_materials": False}))  # fmt: skip
    comp = p.add(Component(
        name="Bar", parts=[PartInstance(name="Bar", geometry=geo.id)], mesh=mesh.id,
        materials=[MaterialAssignment(material=copper.id, selection="Bar/Body")],
        couplings=["joule_heating"] if heated else [], physics=physics,
    ))  # fmt: skip
    study = p.add(Study(name="Bar", component=comp.id, solver=solver,
                        steps=[SolveStep(type="stationary")]))  # fmt: skip
    return run_study(p, study.id, tmp_path, tmp_path / "run", timeout_s=900)


def _copper():
    props = library_material("copper").properties
    return props["electrical_conductivity"].to_si(), props["thermal_conductivity"].to_si()


@three
def test_a_bar_carries_sigma_v_a_over_l(tmp_path, solver):
    run = _run(tmp_path, solver, heated=False)
    sigma, _ = _copper()
    potential = run.results.last("electric_potential")
    x = run.mesh.node_coords(potential.ids)[:, 0]
    worst_v = np.abs(potential.values[:, 0] - VOLTS * (1 - x / BAR)).max()
    j = run.results.last("current_density")
    j_bar = sigma * VOLTS / BAR
    worst_j = np.abs(j.values - [j_bar, 0, 0]).max() / j_bar
    current = sigma * VOLTS * B * H / BAR  # 290 A
    root, tip = run.results.last("terminal_current").values[0]
    print(f"{solver} current: V worst {worst_v:.2e} V, J worst {worst_j:.2e}, "
          f"in {root:.6f} A, out {tip:.6f} A ({current:.6f})")  # fmt: skip
    # Measured 2026-12-05: MOOSE and FEniCSx exact (V 2e-16 V, J 4e-13, 290.000000 A);
    # Elmer V 5.0e-11 V, J 1.8e-6, 290.000092 A in and 289.999999 A out, from its ASCII
    # output's rounding of the potential
    assert worst_v < 1e-10  # V, of 10 mV
    assert worst_j < 5e-6  # relative
    assert root == pytest.approx(current, rel=1e-6)
    assert tip == pytest.approx(-current, rel=1e-6)


@three
def test_a_current_heats_the_bar_by_joule_heating(tmp_path, solver):
    run = _run(tmp_path, solver, heated=True)
    sigma, k = _copper()
    temperature = run.results.last("temperature")
    x = run.mesh.node_coords(temperature.ids)[:, 0]
    exact = T0 + 273.15 + sigma * VOLTS**2 * x * (BAR - x) / (2 * k * BAR**2)
    worst = np.abs(temperature.values[:, 0] - exact).max()
    peak = sigma * VOLTS**2 / (8 * k)
    print(f"{solver} joule: peak {temperature.values[:, 0].max() - T0 - 273.15:.6f} K "
          f"({peak:.6f}), worst {worst:.2e} K")  # fmt: skip
    # Measured 2026-12-05, every peak 1.854220 K: MOOSE 5.1e-13 K off the parabola,
    # FEniCSx 1.9e-11 K, Elmer 5.0e-6 K (its output's rounding)
    assert worst < 1e-5  # K
    root, tip = run.results.last("terminal_current").values[0]
    assert root == pytest.approx(sigma * VOLTS * B * H / BAR, rel=1e-6)
