"""Follow-up solves that settle a convergence assessment (ADR 0054,
`puzzle.convergence_followup`): the choice, the copy, the reading of each result, the
refusals, and that the project, the budget and the newest attempt are respected. Two
real CalculiX solves, marked as the convergence cases mark theirs."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pytest

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))
TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

from solvers import over  # noqa: E402

from benchmarks.convergence.cases import _plastic_beam, build_case  # noqa: E402
from puzzle import convergence_followup as fu  # noqa: E402
from puzzle import progress  # noqa: E402
from puzzle.commands import Session  # noqa: E402
from puzzle.commands.session import Actor  # noqa: E402
from puzzle.convergence_assess import Assessment, EvidenceItem  # noqa: E402
from puzzle.errors import PuzzleError  # noqa: E402
from puzzle.model.schema import Feature, Quantity, SolveStep  # noqa: E402
from puzzle.project import save_project  # noqa: E402
from puzzle.project.layout import WORK_DIR  # noqa: E402
from puzzle.results.model import Field  # noqa: E402

AGENT = Actor("agent", "test")


def _assessed(verdict="cant_tell_yet", code="none", cause="unknown", conf="low", t=0.5):
    return Assessment(
        verdict=verdict,
        confidence=conf,
        cause=cause,
        summary=f"{verdict}.",
        evidence=[EvidenceItem("load_fraction_reached", t)],
        next_step={"code": code, "action": "do it"},
    )


def _dump(project) -> dict:
    return {str(k): o.model_dump(mode="json") for k, o in project.objects.items()}


# --- choosing -------------------------------------------------------------------------


@pytest.mark.parametrize("code, name", [
    ("try_auto_stepping", "auto_stepping"),
    ("restore_step_controls", "default_controls"),
    ("check_capacity_disp_control", "displacement_control"),
    ("try_weak_springs", "weak_springs"),
    ("try_linear_elements", "first_order_elements"),
    ("try_softer_contact", "softer_contact"),
    ("verify_finer_increments", "smaller_steps"),
    ("check_buckling", "buckling"),
])  # fmt: skip
def test_each_next_step_has_its_followup(code, name):
    assert fu.choose(_assessed(code=code))[0] == name


def test_nothing_is_run_when_nothing_is_worth_it():
    assert fu.choose(_assessed("converged", code="none", conf="high"))[0] is None
    assert fu.choose(_assessed(code="check_supports"))[0] is None  # not a solve
    assert fu.choose(_assessed(code="inspect_log"))[0] is None
    assert fu.choose(_assessed(code="wait"))[0] is None
    carry = _assessed("converged_suspect", code="check_contact_results", cause="weak_springs_carry")
    assert fu.choose(carry)[0] == "displacement_control"


# --- the copy -------------------------------------------------------------------------


def test_auto_stepping_changes_the_copy_only():
    project, study = build_case("elastica_fixed_one_inc")
    before = _dump(project)
    plan = fu.make("auto_stepping", project, study)
    assert _dump(project) == before
    s = plan.study.solve_steps()[0].settings
    assert s["fixed_increments"] is False and s["increments"] == fu.AUTO_INCREMENTS
    assert study.solve_steps()[0].settings["fixed_increments"] is True
    assert plan.changed and fu.FOLLOWUPS["auto_stepping"]["kind"] == "numerics"


def test_default_controls_remove_the_studys_own_limits():
    project, study = _plastic_beam(load_value=500.0, min_increment=0.05)
    study.solver_settings = {"calculix": {"cutbacks": 1, "solver": "pardiso"}}
    plan = fu.make("default_controls", project, study)
    assert "min_increment" not in plan.study.solve_steps()[0].settings
    assert plan.study.solver_settings["calculix"] == {"solver": "pardiso"}
    assert study.solver_settings["calculix"]["cutbacks"] == 1
    plain, st = _plastic_beam(load_value=500.0)
    with pytest.raises(PuzzleError) as e:
        fu.make("default_controls", plain, st)
    assert e.value.code == "unsupported" and e.value.details["offered"]


def test_smaller_steps_and_first_order_and_softer_contact():
    project, study = build_case("arch_above_105_jump")
    plan = fu.make("smaller_steps", project, study)
    assert plan.study.solve_steps()[0].settings["increments"] == 5 * fu.FINER_FACTOR
    plan = fu.make("first_order_elements", project, study)
    comp = plan.project.objects[plan.study.component]
    assert plan.project.objects[comp.mesh].element_order == 1
    assert project.objects[comp.mesh].element_order == 2
    with pytest.raises(PuzzleError):  # no contact to soften
        fu.make("softer_contact", project, study)
    project, study = build_case("contact_chatter_fixable")
    plan = fu.make("softer_contact", project, study)
    comp = plan.project.objects[plan.study.component]
    assert all(c.stiffness == "fast" for c in comp.contacts)
    assert plan.details["contacts"]


def test_displacement_control_replaces_the_one_rising_force():
    project, study = build_case("plastic_110")
    plan = fu.make("displacement_control", project, study, movement=0.008)
    feats = plan.project.objects[plan.study.component].physics[0].features
    moved = [f for f in feats if f.selection == "Beam/Tip"]
    assert [f.type for f in moved] == ["displacement"]
    assert moved[0].values["y"].to_si() == pytest.approx(-0.008)
    assert plan.details["wanted_n"] == pytest.approx(990.352)
    assert "displacement" not in [
        f.type for f in project.objects[study.component].physics[0].features
    ]
    # the friction block: the pressure of step 1 stays; step 2's force is the one rising
    project, study = build_case("friction_over_105_no_ws")
    plan = fu.make("displacement_control", project, study, movement=1e-4)
    assert plan.details["step"] == 2 and plan.details["axis"] == "x"
    # without a size to go by, it asks for one
    project, study = build_case("plastic_110")
    with pytest.raises(PuzzleError) as e:
        fu.make("displacement_control", project, study)
    assert e.value.code == "invalid"


def test_displacement_control_refuses_what_it_cannot_replace():
    project, study = build_case("closing_gap_no_ws")  # a pressure
    with pytest.raises(PuzzleError) as e:
        fu.make("displacement_control", project, study, movement=1e-3)
    assert "pressure" in e.value.message and e.value.details["offered"]
    project, study = _plastic_beam(load_value=500.0)
    comp = project.objects[study.component]
    comp.physics[0].features.append(
        Feature(type="force", selection="Beam/Tip", values={"z": Quantity(value=5, unit="N")})
    )
    with pytest.raises(PuzzleError) as e:  # several loads at once
        fu.make("displacement_control", project, study, movement=1e-3)
    assert "2 loads at once" in e.value.message
    project, study = _plastic_beam(load_value=500.0)
    f = project.objects[study.component].physics[0].features[1]
    f.values["x"] = Quantity(value=100, unit="N")  # not along one axis
    with pytest.raises(PuzzleError):
        fu.make("displacement_control", project, study, movement=1e-3)


def test_weak_springs_and_buckling_refusals():
    project, study = build_case("plastic_110")
    with pytest.raises(PuzzleError):  # no sliding contact
        fu.make("weak_springs", project, study)
    project, study = build_case("closing_gap_no_ws")
    assert fu.make("weak_springs", project, study).study.weak_springs == "auto"
    with pytest.raises(PuzzleError):  # buckling can't take sliding contact
        fu.make("buckling", project, study)
    project, study = build_case("arch_above_102")
    plan = fu.make("buckling", project, study)
    assert [s.type for s in plan.study.solve_steps()] == ["buckling"]


def test_scope_is_calculix_static_only():
    project, study = build_case("plastic_110")
    study.solver = "code_aster"
    with pytest.raises(PuzzleError) as e:
        fu.check_scope(project, study)
    assert e.value.code == "unsupported"
    study.solver = "calculix"
    study.steps = [SolveStep(type="modal", settings={"modes": 3})]
    with pytest.raises(PuzzleError):
        fu.check_scope(project, study)


# --- reading --------------------------------------------------------------------------


def test_peak_readings():
    assert fu.read_peak([1, 2, 3, 2.5])["passed"]
    assert fu.read_peak([1, 2, 3, 3.001, 3.002, 3.002])["plateau"]
    rising = fu.read_peak([1, 2, 3, 4])
    assert not rising["passed"] and not rising["plateau"]
    assert fu.read_peak([])["peak_n"] is None


def _capacity_folder(tmp_path: Path, curve: list[float]) -> Path:
    lines = ["", "                        S T E P       1", ""]
    for i, f in enumerate(curve, start=1):
        lines += [
            f" total force (fx,fy,fz) for set NTIP and time  {i / len(curve):.7E}",
            "",
            f"  0.0000000E+00 {f:.7E}  0.0000000E+00",
            "",
        ]
    (tmp_path / "job.dat").write_text("\n".join(lines), encoding="utf-8")
    (tmp_path / "job.totals.json").write_text(json.dumps({"NTIP": "Beam/Tip"}), encoding="utf-8")
    return tmp_path


def _capacity_plan(wanted: float) -> fu.Plan:
    return fu.Plan(
        "displacement_control",
        None,
        None,
        [],
        {
            "selection": "Beam/Tip",
            "axis": "y",
            "wanted_n": wanted,
            "sign": 1.0,
            "step": 1,
            "movement_m": 0.008,
        },
    )


@pytest.mark.parametrize("wanted, verdict, cause", [
    (990.0, "likely_no_solution", "capacity_below_load"),   # 9 % above the peak
    (910.0, "cant_tell_yet", "too_close_to_call"),           # 1 % above the peak
    (850.0, "likely_fixable", "capacity_above_load"),        # 6 % below the peak
])  # fmt: skip
def test_capacity_readings(tmp_path, wanted, verdict, cause):
    folder = _capacity_folder(tmp_path, [300, 600, 850, 899, 900.3, 900.3, 900.3])
    before = _assessed("cant_tell_yet")
    out = fu.judge("displacement_control", _capacity_plan(wanted), {"finished": True,
                   "error": None}, before, _assessed("converged", conf="high", t=1.0),
                   folder_after=folder)  # fmt: skip
    assert (out["revised"]["verdict"], out["revised"]["cause"]) == (verdict, cause)
    assert out["revised"]["numbers"]["peak_n"] == pytest.approx(900.3)
    assert out["settled"] and out["not_settled"]


def test_too_close_keeps_a_no_solution_at_lower_confidence(tmp_path):
    folder = _capacity_folder(tmp_path, [300, 600, 850, 899, 900.3, 900.3, 900.3])
    before = _assessed("likely_no_solution", cause="plastic_collapse", conf="high")
    out = fu.judge("displacement_control", _capacity_plan(918.3), {"finished": True,
                   "error": None}, before, _assessed("converged", conf="high"),
                   folder_after=folder)  # fmt: skip
    assert out["revised"]["verdict"] == "likely_no_solution"
    assert out["revised"]["confidence"] == "medium"
    assert "too close" in out["not_settled"]


def test_a_rising_reaction_settles_nothing(tmp_path):
    folder = _capacity_folder(tmp_path, [100, 200, 300, 400])
    out = fu.judge("displacement_control", _capacity_plan(990.0), {"finished": True,
                   "error": None}, _assessed(), _assessed("converged", conf="high"),
                   folder_after=folder)  # fmt: skip
    assert out["revised"]["verdict"] == "cant_tell_yet"
    assert out["revised"]["cause"] == "peak_not_reached"


@pytest.mark.parametrize(
    "elements, finished, verdict",
    [
        (40, True, "likely_no_solution"),  # it touched, then came away
        (None, True, "likely_no_solution"),  # no contact: nothing holds the face
        (0, True, "cant_tell_yet"),  # perhaps still crossing an open gap
        (None, False, "cant_tell_yet"),
    ],
)
def test_no_resistance_is_not_a_measured_capacity(tmp_path, elements, finished, verdict):
    folder = _capacity_folder(tmp_path, [1e-10, 3e-10, 1e-10, 2e-10])
    out = fu.judge("displacement_control", _capacity_plan(50.0), {"finished": finished,
                   "error": None}, _assessed(), _touching("converged", elements),
                   folder_after=folder)  # fmt: skip
    assert (out["revised"]["verdict"], out["revised"]["cause"]) == (verdict, "no_resistance")
    assert out["revised"]["confidence"] != "high"


def test_numerics_readings():
    before = _assessed("cant_tell_yet", cause="fixed_increments", t=0.0)
    ok = fu.judge(
        "auto_stepping",
        None,
        {"finished": True, "error": None},
        before,
        _assessed("converged", conf="high", t=1.0),
    )
    assert ok["revised"]["verdict"] == "likely_fixable"
    assert ok["revised"]["confidence"] == "high"
    # a finish on a suspect state proves nothing
    sus = fu.judge(
        "auto_stepping",
        None,
        {"finished": True, "error": None},
        before,
        _assessed("converged_suspect", cause="weak_springs_carry", conf="high"),
    )
    assert sus["revised"]["verdict"] == "cant_tell_yet"
    # freed stepping that collapses: its own evidence stands
    nos = fu.judge(
        "auto_stepping",
        None,
        {"finished": False, "error": {"code": "x"}},
        before,
        _assessed("likely_no_solution", cause="plastic_collapse", conf="high", t=0.93),
    )
    assert nos["revised"]["verdict"] == "likely_no_solution"
    # stiffer elements finishing after a collapse don't overturn it
    col = _assessed("likely_no_solution", cause="plastic_collapse", conf="high", t=0.95)
    fo = fu.judge(
        "first_order_elements",
        None,
        {"finished": True, "error": None},
        col,
        _assessed("converged", conf="high", t=1.0),
    )
    assert fo["revised"]["verdict"] == "cant_tell_yet"
    # standing still on a failure: still can't tell, and it says why
    still = fu.judge(
        "smaller_steps",
        None,
        {"finished": False, "error": {"code": "x"}},
        _assessed(t=0.6734),
        _assessed(t=0.6734),
    )
    assert still["revised"]["verdict"] == "cant_tell_yet"
    assert "standing still" in still["not_settled"]
    timeout = fu.judge(
        "auto_stepping", None, {"finished": False, "error": {"code": "timeout"}}, before, before
    )
    assert timeout["revised"]["cause"] == "followup_timeout"


def _buckled(*factors):
    steps = [type("S", (), {"value": f})() for f in factors]
    run = type("U", (), {"results": type("R", (), {"steps": steps})()})()
    return {"finished": True, "error": None, "run": run}


@pytest.mark.parametrize(
    "factors, verdict, cause",
    [
        ((0.72, 0.9), "converged_suspect", "past_buckling_load"),
        ((1.1, 3.0), "converged_suspect", "near_buckling_load"),
        ((19.1, 47.0), "converged", "below_buckling_load"),
        ((-0.5, 4.0), "converged", "below_buckling_load"),  # buckles under the reverse
    ],
)
def test_a_buckling_followup_answers_for_a_suspect_original(factors, verdict, cause):
    """The original is suspect, and stands in for the follow-up's own assessment: the load
    factor must still be read (it was once reported as "followup_suspect")."""
    before = _assessed("converged_suspect", cause="possible_buckling", conf="medium", t=1.0)
    out = fu.judge("buckling", None, _buckled(*factors), before, before)
    assert (out["revised"]["verdict"], out["revised"]["cause"]) == (verdict, cause)
    assert out["revised"]["numbers"]["load_factors"] == list(factors)


def test_buckling_alone_never_decides_a_failed_run():
    before = _assessed("cant_tell_yet", cause="limit_point", t=0.8)
    out = fu.judge("buckling", None, _buckled(0.5), before, before)
    assert out["revised"]["verdict"] == "cant_tell_yet"
    assert out["next_followup"] == "displacement_control"


def _state(folder: Path, moved, forces) -> Path:
    folder.mkdir()
    out = ["    1Cjob"]
    for name, rows in (("DISP", moved), ("FORC", forces)):
        out += ["    1PSTEP                                   1           1           1",
                "  100CL  101 1.00000E+00         1                     0    1           1",
                f" -4  {name}        4    1", " -5  D1          1    2    1    0"]  # fmt: skip
        out += [f" -1{i:10d}" + "".join(f"{v:12.5E}" for v in r) for i, r in enumerate(rows, 1)]
        out.append(" -3")
    (folder / "job.frd").write_text("\n".join(out) + "\n", encoding="utf-8")
    return folder


def _touching(verdict: str, elements: int | None) -> Assessment:
    a = _assessed(verdict, cause="contact_tunnelling", conf="medium", t=1.0)
    if elements is not None:
        a.evidence.append(EvidenceItem("active_contact_elements_max", elements, "elements"))
    return a


@pytest.mark.parametrize(
    "moved, forces, elements, cause",
    [
        # the largest movement is prescribed, so it is the same in every one of these
        ([[0, 0, 1e-3], [0, 0, 0]], [[0, 0, 5], [0, 0, -5]], (0, 40), "different_state"),
        ([[0, 0, 1e-3], [0, 0, 0]], [[0, 0, 5], [0, 0, -5]], (40, 38), "same_state"),
        ([[0, 0, 1e-3], [0, 0, 9e-4]], [[0, 0, 5], [0, 0, -5]], (None, None), "different_state"),
        ([[0, 0, 1e-3], [0, 0, 0]], [[0, 0, 50], [0, 0, -50]], (None, None), "different_state"),
    ],
)
def test_the_same_largest_movement_is_not_the_same_state(tmp_path, moved, forces, elements, cause):
    one = _state(tmp_path / "a", [[0, 0, 1e-3], [0, 0, 0]], [[0, 0, 5], [0, 0, -5]])
    two = _state(tmp_path / "b", moved, forces)
    out = fu.judge(
        "smaller_steps", None, {"finished": True, "error": None},
        _touching("converged_suspect", elements[0]), _touching("converged", elements[1]),
        folder_before=one, folder_after=two,
    )  # fmt: skip
    assert out["revised"]["cause"] == cause


def test_states_that_cannot_be_read_are_not_called_different(tmp_path):
    out = fu.judge("smaller_steps", None, {"finished": True, "error": None},
                   _touching("converged_suspect", None), _touching("converged", None),
                   folder_before=tmp_path, folder_after=tmp_path)  # fmt: skip
    assert out["revised"]["verdict"] == "converged_suspect"
    assert out["revised"]["confidence"] == "low"


class _Run:
    def __init__(self, springs: float, reaction: float):
        step = type("S", (), {})()
        step.fields = {
            "weak_spring_force": Field(
                "weak_spring_force",
                "node",
                list("xyz"),
                np.array([100, 101, 102]),
                np.array([[springs, 0, 0], [0, 0, 0], [0, 0, 0]]),
            ),
            "reaction_force": Field(
                "reaction_force",
                "node",
                list("xyz"),
                np.array([1, 2]),
                np.array([[reaction, 0, 0], [-reaction, 0, 0]]),
            ),
        }
        self.results = type("R", (), {"steps": [step]})()


def test_weak_spring_readings():
    before = _assessed(cause="unheld_contact_gap")
    done = _assessed("converged", conf="high", t=1.0)
    seat = fu.judge(
        "weak_springs",
        None,
        {"finished": True, "error": None, "run": _Run(0.043, 999.96)},
        before,
        done,
    )
    assert seat["revised"]["verdict"] == "likely_fixable"
    assert seat["revised"]["numbers"]["spring_share"] < 1e-4
    held = fu.judge(
        "weak_springs",
        None,
        {"finished": True, "error": None, "run": _Run(15.0, 300.0)},
        before,
        done,
    )
    assert held["revised"]["verdict"] == "likely_no_solution"


# --- the newest attempt, the session, the budget -------------------------------------


def test_followup_folders_are_never_the_newest_attempt(tmp_path):
    project, study = build_case("plastic_110")
    save_project(project, tmp_path)
    own = tmp_path / WORK_DIR / "solve-20260101-000000"
    own.mkdir(parents=True)
    (own / progress.FILE).write_text("", encoding="utf-8")
    later = fu.folder_for(tmp_path, study, "auto_stepping")
    later.mkdir(parents=True, exist_ok=True)
    (later / progress.FILE).write_text("", encoding="utf-8")
    assert progress.latest_attempt_folder(tmp_path, study.name) == own


def _saved(tmp_path, level="act_in_budget", runs=5):
    project, study = build_case("elastica_fixed_one_inc")
    project.agent.level = level
    project.agent.budget.runs = runs
    save_project(project, tmp_path)
    return study


def test_an_advising_agent_cannot_start_one(tmp_path):
    study = _saved(tmp_path, "advise")
    with pytest.raises(PuzzleError) as e:
        Session(tmp_path).submit({"command": "run_followup", "study": study.name}, AGENT)
    assert e.value.code == "not_allowed"


def test_a_proposing_agent_only_proposes(tmp_path):
    study = _saved(tmp_path, "propose")
    out = Session(tmp_path).submit({"command": "run_followup", "study": study.name}, AGENT)
    assert out.status == "proposed"
    assert not (tmp_path / WORK_DIR / "followups").exists()


def test_a_spent_budget_refuses_it_before_solving(tmp_path):
    study = _saved(tmp_path, "act_in_budget", runs=0)
    with pytest.raises(PuzzleError) as e:
        Session(tmp_path).submit({"command": "run_followup", "study": study.name}, AGENT)
    assert e.value.code == "budget_exceeded"
    assert not (tmp_path / WORK_DIR / "followups").exists()


def test_with_no_attempt_it_says_to_run_first(tmp_path):
    study = _saved(tmp_path, "act")
    with pytest.raises(PuzzleError) as e:
        Session(tmp_path).submit({"command": "run_followup", "study": study.name})
    assert e.value.code == "not_found"


def test_the_command_counts_as_a_run():
    from puzzle.commands.session import RUNS

    assert "run_followup" in RUNS


# --- two real solves ------------------------------------------------------------------


def _files(root: Path) -> dict[str, bytes]:
    return {
        str(p.relative_to(root)): p.read_bytes()
        for p in root.rglob("*.toml")
        if ".puzzle" not in p.parts and "versions" not in p.parts
    }


@over("calculix")
def test_real_fixed_increments_settled_by_automatic_stepping(solver, tmp_path):
    """The elastica on one fixed increment: can't tell; automatic stepping finishes."""
    pytest.importorskip("OCP")
    study = _saved(tmp_path, "act")
    s = Session(tmp_path)
    with pytest.raises(PuzzleError):
        s.submit({"command": "run_study", "study": study.name, "timeout_s": 180})
    own = progress.latest_attempt_folder(tmp_path, study.name)
    files = _files(tmp_path)
    out = s.submit({"command": "run_followup", "study": study.name, "timeout_s": 180}, AGENT).run
    assert out["followup"] == "auto_stepping" and out["before"]["verdict"] == "cant_tell_yet"
    assert out["revised"]["verdict"] == "likely_fixable"
    assert out["next"]["commands"][0]["object"] == study.name
    assert progress.latest_attempt_folder(tmp_path, study.name) == own
    assert _files(tmp_path) == files
    assert s.budget_used()["runs"] == 1


@over("calculix")
def test_real_plastic_collapse_settled_by_displacement_control(solver, tmp_path):
    """990 N past a 900 N displacement-driven peak: no solution, measured."""
    pytest.importorskip("OCP")
    project, study = build_case("plastic_110")
    save_project(project, tmp_path)
    s = Session(tmp_path)
    with pytest.raises(PuzzleError):
        s.submit({"command": "run_study", "study": study.name, "timeout_s": 180})
    out = s.submit({"command": "run_followup", "study": study.name, "timeout_s": 180}).run
    assert out["followup"] == "displacement_control"
    assert out["revised"]["verdict"] == "likely_no_solution"
    assert out["revised"]["numbers"]["peak_n"] == pytest.approx(900.3, rel=0.03)
