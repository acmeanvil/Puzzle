"""Coupled studies (ADR 0111, MultiApps) without a solver: the model's problems, run keys
covering the pair, which side takes the temperature, what MOOSE is given and what is
refused. The solves are tests/integration/test_coupled_studies.py."""

import pytest
from coupled_cases import flux_in, halves, held, q
from written_or_refused import _Stopped, no_solver

from puzzle import coupled
from puzzle.adapters import available_adapters
from puzzle.errors import PuzzleError
from puzzle.model import SolveStep
from puzzle.model.schema import CoupledStudy, Exchange
from puzzle.project.graph import run_hashes
from puzzle.solve import StudyError, run_study

STEADY = SolveStep(type="stationary")
FEATURES = {"Left": [flux_in(1e5)], "Right": [held("Right", "End", 300)]}


def _capabilities():
    return {n: a.capabilities for n, a in available_adapters().items()}


def test_a_pair_has_no_problems_and_bad_ones_are_named(tmp_path):
    p, c, s = halves(tmp_path, STEADY, FEATURES)
    assert [x.code for x in p.problems() if x.code == "coupled_study"] == []
    left, right = s["Left"].id, s["Right"].id
    bad = c.model_copy(update={"exchanges": [
        *c.exchanges,
        Exchange(source=right, target=left, field="heat_flux", selection="Right/Nowhere",
                 target_selection="Left/End"),
    ]})  # fmt: skip
    p.objects[c.id] = bad
    words = " ".join(x.message for x in p.problems() if x.code == "coupled_study")
    assert "no face 'Right/Nowhere'" in words and "takes two exchanges" in words
    p.objects[c.id] = c
    p.add(CoupledStudy(name="Again", studies=[left, right], exchanges=c.exchanges))
    assert any("is in 'Bar' already" in x.message for x in p.problems())


def test_each_studys_run_key_covers_the_pair(tmp_path):
    p, c, s = halves(tmp_path, STEADY, FEATURES)
    before = run_hashes(p, tmp_path)
    p.objects[c.id] = c.model_copy(update={"tolerance": 1e-6})
    after = run_hashes(p, tmp_path)
    for study in s.values():  # what crosses, and how closely, is either study's input
        assert before[study.id]["moose"] != after[study.id]["moose"]
    right = p.objects[s["Right"].id]
    p.objects[right.id] = right.model_copy(update={"steps": [SolveStep(type="transient",
        settings={"time_step": q(1, "s"), "end_time": q(2, "s")})]})  # fmt: skip
    changed = run_hashes(p, tmp_path)
    assert changed[s["Left"].id]["moose"] != after[s["Left"].id]["moose"]  # the other's setup


def test_the_less_effusive_side_takes_the_temperature(tmp_path):
    p, _c, s = halves(tmp_path, STEADY, FEATURES)
    joint = {"Left": "Left/End", "Right": "Right/Start"}
    for first, second in (("Left", "Right"), ("Right", "Left")):
        data = coupled.heat_joint(p, s[first], joint[first], s[second], joint[second])
        temperature = next(e for e in data["exchanges"] if e["field"] == "temperature")
        assert temperature["target"] == str(s["Left"].id)  # 10 W/(m K) against 50
        assert temperature["target_selection"] == "Left/End"
        assert data["studies"][0] == str(s[first].id)  # the first given leads


def test_what_moose_is_given(tmp_path):
    p, _c, s = halves(tmp_path, STEADY, FEATURES)
    work = tmp_path / "run"
    with no_solver(), pytest.raises(_Stopped):
        run_study(p, s["Left"].id, tmp_path, work)
    lead = (work / "job.i").read_text(encoding="utf-8")
    other = (work / coupled.PARTNER / "job.i").read_text(encoding="utf-8")
    assert "type = FullSolveMultiApp" in lead and "input_files = partner/job.i" in lead
    assert "MultiAppGeneralFieldShapeEvaluationTransfer" in lead  # the temperature in
    assert "MultiAppGeneralFieldNearestLocationTransfer" in lead  # the heat out
    assert "fixed_point_max_its = 30" in lead and "fixed_point_rel_tol = 1e-08" in lead
    assert "relaxation_factor = 0.5" in lead and "relaxation_factor" not in other
    assert "type = MatchedValueBC" in lead and "type = DiffusionFluxAux" in lead
    assert "type = CoupledVarNeumannBC" in other and "MultiApps" not in other


def test_running_the_other_study_runs_the_lead(tmp_path):
    p, _c, s = halves(tmp_path, STEADY, FEATURES)
    work = tmp_path / "run"
    with no_solver(), pytest.raises(_Stopped):
        run_study(p, s["Right"].id, tmp_path, work)
    assert "MultiApps" in (work / "job.i").read_text(encoding="utf-8")  # the lead's input


def test_what_cant_be_solved_together_is_refused(tmp_path):
    p, c, s = halves(tmp_path, STEADY, FEATURES)
    transient = SolveStep(type="transient", settings={"time_step": q(1, "s"),
                                                      "end_time": q(2, "s")})  # fmt: skip
    right = p.objects[s["Right"].id]
    p.objects[right.id] = right.model_copy(update={"steps": [transient]})
    said = " ".join(coupled.check(p, c, _capabilities()))
    assert "one study is stationary, the other transient" in said
    p.objects[right.id] = right.model_copy(update={"solver": "calculix"})
    said = " ".join(coupled.check(p, c, _capabilities()))
    assert "one solver solves both" in said and "calculix doesn't pass" in said
    with pytest.raises(StudyError) as raised:
        run_study(p, s["Left"].id, tmp_path, tmp_path / "run")
    assert raised.value.code == "coupled_study"


def test_a_face_taking_an_exchange_and_its_own_condition_is_refused(tmp_path):
    both = [flux_in(1e5), held("Left", "End", 350)]
    p, _c, s = halves(tmp_path, STEADY, {**FEATURES, "Left": both})
    with no_solver(), pytest.raises(PuzzleError) as raised:
        run_study(p, s["Left"].id, tmp_path, tmp_path / "run")
    assert "takes the other study's temperature and a temperature of its own" in str(
        raised.value)  # fmt: skip
