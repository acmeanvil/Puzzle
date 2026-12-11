"""A heat study and a structure study solved together on MOOSE (ADR 0111, MultiApps:
`coupled.thermal_stress`, `adapters/moose/multiapp.py`): test_gap_conductance.py's
pressed stack (an aluminium cap on a steel base, 10 mm cubes meshed apart, 20 MPa on
top, 100 °C on the cap's top and 20 °C under the base, a contact whose conductance is
h0 + a p), its heat and its structure each its own study on the one component. The
structure takes the heat's temperature through each body (its thermal expansion), the
heat the structure's contact pressure (its conductance).

- Without expansion the pressure is 20 MPa everywhere, so the jump at the contact is
  q/h exactly, q = 80 K / (L/k_s + L/k_a + 1/(h0 + a p)).
- With expansion the cap, held at its foot by the base, bends: the pressure, so h, varies
  over the face. The same project solved as one input (heat and structure together, the
  thermal_expansion coupling) is the reference.

Measured 2026-12-10 (MOOSE's image of 2026-08-15): see each test.
"""

import numpy as np
import pytest
from coupled_cases import by_physics
from solvers import over
from test_gap_conductance import H0, SLOPE, jump_of, pressed_project
from written_or_refused import _Stopped, no_solver

from puzzle import coupled
from puzzle.solve import run_study
from puzzle.transfer import map_field


def _pair(tmp_path, expand=False):
    project, study, k = pressed_project(tmp_path, "moose", expand=expand)
    pair, heat, structure = by_physics(project, study)
    return project, study, pair, heat, structure, k


def test_what_moose_is_given(tmp_path):
    project, _one, pair, heat, structure, _k = _pair(tmp_path)
    fields = sorted(e.field for e in pair.exchanges)
    assert fields == ["body_temperature", "body_temperature", "contact_pressure"]
    assert pair.studies[0] == heat.id  # the heat leads
    work = tmp_path / "run"
    with no_solver(), pytest.raises(_Stopped):
        run_study(project, heat.id, tmp_path, work)
    lead = (work / "job.i").read_text(encoding="utf-8")
    other = (work / coupled.PARTNER / "job.i").read_text(encoding="utf-8")
    # the heat's temperature into the structure's bodies, its expansion driven by it
    assert "ShapeEvaluation" not in lead  # a shared face's node took the other body's
    assert lead.count("MultiAppGeneralFieldNearestLocationTransfer") == 3
    assert "ComputeThermalExpansionEigenstrain" in other and "  [temperature]" in other
    assert "HeatConduction" not in other and "disp_x" not in lead
    # the structure's contact multiplier into the heat's gap block, feeding h0's flag and
    # the pressure's part
    assert (
        "source_variable = c1_normal_lm" in lead and "from_blocks = c1_secondary_subdomain" in lead
    )
    assert "contact_pressure = in3" in lead and "coupled_variables = in3" in lead
    assert pair.relaxation == 1.0 and "relaxation_factor" not in lead  # a weak coupling
    assert coupled.make(project, structure, "", heat, "")["studies"][0] == str(heat.id)


def test_what_cant_be_passed_is_refused(tmp_path):
    from puzzle.adapters.common import InputError

    project, _one, pair, heat, structure, _k = _pair(tmp_path)
    step = structure.steps[0]
    project.objects[structure.id] = structure.model_copy(update={"steps": [step.model_copy(
        update={"settings": {**step.settings, "geometric_nonlinearity": True}})]})  # fmt: skip
    with no_solver(), pytest.raises(InputError) as raised:
        run_study(project, heat.id, tmp_path, tmp_path / "run")
    assert "under small strain so far" in str(raised.value)


@over("moose")
def test_the_conductance_follows_the_pressure_across_studies(solver, tmp_path):
    """No expansion: the pressure 20 MPa everywhere, the jump q/h. Measured: +1.4e-5,
    as the one input (its multiplier scatters 0.998..1.005 of p node to node, and h with
    it); two passes (the second finds nothing changed)."""
    from test_contact import PRESSURE, SIDE

    project, _one, _pair_, heat, structure, k = _pair(tmp_path)
    run = run_study(project, heat.id, tmp_path, tmp_path / "run", timeout_s=3600)
    step = run.results.steps[-1]
    jump = jump_of(run, step)
    h = H0 + SLOPE * PRESSURE
    q = 80.0 / (SIDE / k["steel"] + SIDE / k["aluminium"] + 1 / h)
    other = run.partners[structure.id].results.steps[-1]
    p = other.fields["contact_pressure"].values[:, 0]
    print(f"jump {jump:.6f} K (q/h {q / h:.6f}, {jump / (q / h) - 1:+.1e}), "
          f"pressure {p.min():.5g}..{p.max():.5g} Pa")  # fmt: skip
    assert jump == pytest.approx(q / h, rel=1e-4)


@over("moose")
def test_thermal_stress_across_studies_matches_one_input(solver, tmp_path):
    """With expansion: against the same project solved as one input. Measured: the
    temperature within 3.8e-8 of the 80 K rise, the displacement 2.4e-8 of its largest,
    the jumps 35.802673 K both; five passes at relaxation 1."""
    project, one, _pair_, heat, structure, _k = _pair(tmp_path, expand=True)
    run = run_study(project, heat.id, tmp_path, tmp_path / "run", timeout_s=3600)
    ref = run_study(project, one.id, tmp_path, tmp_path / "one", timeout_s=3600)
    theirs = ref.results.steps[-1]
    mine = {"temperature": run.results.steps[-1],
            "displacement": run.partners[structure.id].results.steps[-1]}  # fmt: skip
    rise = 80.0
    t_mine = mine["temperature"].fields["temperature"].at(run.mesh.node_ids)[:, 0]
    t_ref = theirs.fields["temperature"].at(run.mesh.node_ids)[:, 0]
    t_off = float(np.abs(t_mine - t_ref).max() / rise)
    s_run = run.partners[structure.id]
    u_mine = mine["displacement"].fields["displacement"].at(s_run.mesh.node_ids)
    u_ref = map_field(theirs.fields["displacement"], ref.mesh, s_run.mesh).at(s_run.mesh.node_ids)
    u_off = float(np.abs(u_mine - u_ref).max() / np.abs(u_ref).max())
    print(f"temperature off by {t_off:.3g} of the rise, displacement {u_off:.3g} of its "
          f"largest; jumps {jump_of(run, mine['temperature']):.6f} against "
          f"{jump_of(ref, theirs):.6f} K")  # fmt: skip
    assert t_off < 1e-6 and u_off < 1e-6
