"""Heat across a contact at its conductance (ADR 0111): q = h ΔT at the interface.

The 200 x 10 x 10 mm steel bar is two halves meshed apart (2.5 and 1.6 mm), the left end
at 100 °C, the right at 20 °C, the sides insulated. In series, the flux is
q = 80 K / (2 L/k + 1/h) and the temperature jumps by q/h at x = 100 mm, linear on each
side: exact on any mesh, so the tolerances are the solvers' printed digits.
"""

import numpy as np
import pytest
from conftest_geometry import split_bar_project
from solvers import over

from puzzle.adapters.common import InputError
from puzzle.materials import library_material
from puzzle.model import Contact, Feature, Quantity
from puzzle.solve import run_study

HALF = 0.1  # m
H = 600.0  # W/(m²·K): 1/h about half the bar's own resistance
K = library_material("structural_steel").properties["thermal_conductivity"].to_si()


def _bar(tmp_path, solver, kind, conductance=H):
    contact = Contact(
        name="Joint",
        type=kind,
        source="Right/Start",
        target="Left/End",
        conductance=None if conductance is None else Quantity(value=conductance, unit="W/(m^2*K)"),
    )
    ends = [
        Feature(type="temperature", selection=where, values={"T": Quantity(value=t, unit="degC")})
        for where, t in (("Left/Start", 100), ("Right/End", 20))
    ]
    return split_bar_project(tmp_path, solver, ends, contact, physics="heat_transfer",
                             settings={"temperature_dependent_materials": False})  # fmt: skip


def _solved(tmp_path, project, study):
    run = run_study(project, study.id, tmp_path, tmp_path / "run", timeout_s=1800)
    T = run.results.last("temperature")
    return run.mesh.node_coords(T.ids)[:, 0], T.values[:, 0]


@over("calculix", "moose")
@pytest.mark.parametrize("kind", ["frictionless", "bonded"])
def test_the_temperature_jumps_by_q_over_h(tmp_path, solver, kind):
    project, study = _bar(tmp_path, solver, kind)
    x, T = _solved(tmp_path, project, study)
    q = 80.0 / (2 * HALF / K + 1 / H)
    at = np.abs(x - HALF) < 1e-9
    jump = T[at].max() - T[at].min()
    exact = np.where(x < HALF - 1e-9, 373.15 - q * x / K, 293.15 + q * (2 * HALF - x) / K)
    off = np.abs(T[~at] - exact[~at]).max()
    print(f"{solver} {kind}: jump {jump:.6f} K (q/h {q / H:.6f}), profile off by {off:.1e} K")
    # measured: MOOSE 24.614320 K and 5.7e-8 K; CalculiX 24.614 K and 5.9e-4 K, its .frd
    # printing five digits
    assert jump == pytest.approx(q / H, abs=2e-3)
    assert off < 1e-3
    # each face at one temperature: the jump is the same everywhere on the interface
    face = T[at]
    assert np.minimum(np.abs(face - face.max()), np.abs(face - face.min())).max() < 1e-3


@over("calculix", "moose")
def test_a_contact_without_a_conductance_passes_no_heat(tmp_path, solver):
    project, study = _bar(tmp_path, solver, "frictionless", conductance=None)
    x, T = _solved(tmp_path, project, study)
    print(f"{solver}: left half down to {T[x < HALF - 1e-9].min() - 273.15:.6f} °C, "
          f"right half up to {T[x > HALF + 1e-9].max() - 273.15:.6f} °C")  # fmt: skip
    # each half takes its own end's temperature throughout (x = 100 mm is on both)
    assert np.abs(T[x < HALF - 1e-9] - 373.15).max() < 1e-3
    assert np.abs(T[x > HALF + 1e-9] - 293.15).max() < 1e-3


def test_a_solver_without_it_refuses_a_conductance(tmp_path):
    from puzzle.adapters import available_adapters
    from puzzle.adapters.common import refuse_conductance
    from puzzle.model import Component

    project, study = _bar(tmp_path, "code_aster", "frictionless")
    problems = available_adapters()["code_aster"]().check(project, study)
    assert any("conductance" in p for p in problems), problems
    with pytest.raises(InputError, match="conductance") as caught:  # its writer too
        refuse_conductance(project.get(study.component, Component), study, "Code_Aster")
    assert caught.value.code == "unsupported"
    assert not available_adapters()["moose"]().check(project, study)
