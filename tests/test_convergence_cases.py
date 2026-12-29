"""Tests for the CalculiX nonlinear convergence benchmark suite (benchmarks/convergence).

Fast unit tests verify all 18 case builders, all 37 diagnostic follow-up builders,
signal extraction on synthetic CalculiX logs, and the recorded ``results.json``
invariants. Two real CalculiX solves (marked with ``@over("calculix")``) verify
the matched plastic-collapse pair end to end.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))
TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

from solvers import over  # noqa: E402

from benchmarks.convergence.cases import (  # noqa: E402
    CASES,
    FOLLOWUPS,
    TRUTHS,
    build_case,
    build_followup,
)
from benchmarks.convergence.signals import (  # noqa: E402
    extract_signals,
    parse_deck_features,
    parse_solver_log,
    parse_sta,
)
from puzzle.errors import WARNINGS  # noqa: E402
from puzzle.project import save_project  # noqa: E402
from puzzle.solve import StudyError, run_study  # noqa: E402


def test_case_registry_and_builders_are_valid():
    """All 18 cases build valid CalculiX studies with non-empty truth arguments."""
    assert len(CASES) == 18
    valid_truths = {"CONVERGES", "FIXABLE", "NO_SOLUTION"}
    families = {c.family for c in CASES}
    assert len(families) == 6
    for spec in CASES:
        assert spec.truth in valid_truths
        assert len(spec.truth_argument) > 30
        project, study = build_case(spec.id)
        assert study.solver == "calculix"
        fatal = [p for p in project.problems() if p.code not in WARNINGS]
        assert fatal == [], f"{spec.id} had fatal project problems: {fatal}"


def test_followup_registry_and_builders_are_valid():
    """Every diagnostic follow-up references a known case and builds cleanly."""
    assert len(FOLLOWUPS) >= 30
    for fspec in FOLLOWUPS:
        assert fspec.case_id in TRUTHS
        project, study = build_followup(fspec.id)
        assert study.solver == "calculix"
        fatal = [p for p in project.problems() if p.code not in WARNINGS]
        assert fatal == [], f"{fspec.id} had fatal project problems: {fatal}"


def test_signal_extraction_on_synthetic_calculix_logs(tmp_path):
    """Signal extractor reads node localization, stiffness decay, contact swings, and flags."""
    (tmp_path / "job.inp").write_text(
        "*STEP, NLGEOM\n*STATIC, DIRECT\n1.0, 1.0\n*CONTACT PAIR\n*FRICTION\n*END STEP\n",
        encoding="utf-8",
    )
    (tmp_path / "job.sta").write_text(
        " SUMMARY OF JOB INFORMATION\n"
        " STEP INC ATT ITRS TOT TIME STEP TIME INC TIME\n"
        "    1   1   1    2 0.500000E+00 0.500000E+00 0.500000E+00\n"
        "    1   2   1U   4 0.500000E+00 0.500000E+00 0.500000E+00\n",
        encoding="utf-8",
    )
    (tmp_path / "solver.log").write_text(
        "\n".join(
            [
                " STEP 1",
                " increment 1 attempt 1",
                " increment size= 5.000000e-01",
                " actual step time= 5.000000e-01",
                " iteration 1",
                " Number of contact spring elements = 10",
                " time avg. force= 1.000000e+02",
                " largest residual force= 5.000000e+00 in node 42 and dof 2",
                " largest increment of disp= 1.000000e-03",
                " largest correction to disp= 1.000000e-03 in node 11 and dof 2",
                " no convergence",
                " iteration 2",
                " Number of contact spring elements = 12",
                " time avg. force= 1.000000e+02",
                " largest residual force= 1.000000e-01 in node 42 and dof 2",
                " largest increment of disp= 1.000000e-03",
                " largest correction to disp= 1.000000e-06 in node 11 and dof 2",
                " convergence",
                " increment 2 attempt 1",
                " increment size= 5.000000e-01",
                " actual step time= 1.000000e+00",
                " iteration 1",
                " Number of contact spring elements = 12",
                " time avg. force= 1.000000e+02",
                " largest residual force= 2.000000e+01 in node 99 and dof 1",
                " largest increment of disp= 5.000000e-01",
                " largest correction to disp= 5.000000e-01 in node 99 and dof 1",
                " no convergence",
                " iteration 2",
                " Number of contact spring elements = 8",
                " time avg. force= 1.000000e+02",
                " largest residual force= 8.000000e+01 in node 99 and dof 1",
                " largest increment of disp= 1.000000e+00",
                " largest correction to disp= 9.000000e-01 in node 99 and dof 1",
                " *ERROR: solution seems to diverge; please try",
            ]
        ),
        encoding="utf-8",
    )

    deck = parse_deck_features(tmp_path / "job.inp")
    assert deck["has_contact"] and deck["has_friction"] and deck["has_fixed_increments"]
    assert not deck["has_energy_print"]

    sta = parse_sta(tmp_path / "job.sta")
    assert len(sta) == 2 and not sta[0]["unconverged"] and sta[1]["unconverged"]

    parsed = parse_solver_log(tmp_path / "solver.log")
    assert parsed["flags"]["has_fixed_diverge"]
    assert len(parsed["iters"]) == 4

    out = extract_signals(tmp_path)
    sig = out["signals"]
    assert sig["t_last_converged"] == pytest.approx(0.5)
    assert sig["converged_increments"] == 1
    assert sig["disp_blowup_ratio"] == pytest.approx(1000.0)
    assert sig["resid_node_loc"]["concentration"] == pytest.approx(1.0)
    assert sig["resid_node_loc"]["top_node"] == 99
    assert sig["contact_el_changes_last_inc"] == 1


def test_recorded_results_json_is_complete_and_clean():
    """Recorded results cover all cases/follow-ups, leak no local paths, and match findings."""
    path = REPO / "benchmarks" / "convergence" / "results.json"
    raw = path.read_text(encoding="utf-8")
    assert not re.search(r"[A-Za-z]:\\|/Users/|looking-glass|orch-work", raw)

    data = json.loads(raw)
    assert data["case_count"] == len(CASES)
    assert data["followup_count"] == len(FOLLOWUPS)
    by_id = {c["id"]: c for c in data["cases"]}
    assert set(by_id) == set(TRUTHS)

    # Every mid-run NO_SOLUTION failure collapsed global stiffness (< 0.005)
    for cid in ("plastic_102", "plastic_110", "arch_above_102", "friction_over_105_no_ws"):
        assert not by_id[cid]["solved_ok"]
        assert by_id[cid]["signals"]["stiffness"]["stiffness_ratio"] < 0.005

    # Local element distortion kept healthy global .frd stiffness (> 0.5)
    hyp = by_id["hyperelastic_tet10_invert"]
    assert not hyp["solved_ok"]
    assert hyp["frd"]["frd_stiffness_ratio"] > 0.5
    assert hyp["signals"]["resid_node_loc"]["concentration"] >= 0.9

    # Slow-but-fine converged cleanly despite >= 3 cut-backs
    slow = by_id["slow_contact_cutbacks"]
    assert slow["solved_ok"]
    assert slow["puzzle_events"]["cutbacks"] >= 3


@over("calculix")
def test_real_plastic_098_converges(solver, tmp_path):
    """Near-miss below plastic collapse (0.98 * P_lim) converges cleanly on CalculiX."""
    pytest.importorskip("OCP")
    assert solver == "calculix"
    project, study = build_case("plastic_098")
    pdir, wdir = tmp_path / "proj", tmp_path / "work"
    save_project(project, pdir)
    run = run_study(project, study.id, pdir, wdir, timeout_s=180)
    assert run.results.steps[-1].value == pytest.approx(1.0)
    sig = extract_signals(wdir)
    assert sig["signals"]["t_last_converged"] == pytest.approx(1.0)
    assert sig["signals"]["stiffness"]["stiffness_ratio"] > 0.05
    assert sig["frd"]["u_max_last_conv_m"] < 0.01


@over("calculix")
def test_real_plastic_110_collapses_with_zero_stiffness(solver, tmp_path):
    """Above plastic collapse (1.10 * P_lim) fails with zero stiffness and full-section yield."""
    pytest.importorskip("OCP")
    assert solver == "calculix"
    project, study = build_case("plastic_110")
    pdir, wdir = tmp_path / "proj", tmp_path / "work"
    save_project(project, pdir)
    with pytest.raises(StudyError):
        run_study(project, study.id, pdir, wdir, timeout_s=180)
    sig = extract_signals(wdir)
    assert sig["signals"]["stiffness"]["stiffness_ratio"] < 0.005
    assert sig["signals"]["stiffness"]["ceiling_stalled"] is True
    assert sig["frd"]["max_slice_yielded_fraction"] > 0.9
    # Early detection already catches stiffness collapse by cut-back 1
    assert sig["early"]["after_cutback_1"]["stiffness"]["stiffness_ratio"] < 0.005
