"""Tests for CalculiX static non-linear convergence assessment (ADR 0054).

Fast unit tests exercise every verdict, every physical rule (scale-invariant against
model size), defensive reading of missing/cut-off/oversized files, old stored histories,
non-CalculiX solvers, corrected diagnoses, Advisor consistency, and MCP `run_progress`.
Two real CalculiX solves (marked `@over("calculix")`) verify end-to-end behaviour.
"""

from __future__ import annotations

import asyncio
import json
import sys
import uuid
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))
TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

from solvers import over  # noqa: E402

from puzzle import convergence_assess, progress  # noqa: E402
from puzzle.adapters.calculix.progress import CalculixProgress  # noqa: E402
from puzzle.progress import (  # noqa: E402
    Converged,
    Diverged,
    Increment,
    Iteration,
    Message,
    Stage,
    Step,
)

CRIT = {"force": 0.005, "displacement": 0.01}
RES_OK = {"force": 1e-4, "displacement": 1e-4}


def _it(inc: int, disp: float, *, num: int = 1, res=None, **kw) -> Iteration:
    return Iteration(
        step=1,
        increment=inc,
        number=num,
        residuals=res or RES_OK,
        criteria=CRIT,
        disp_increment=disp,
        **kw,
    )


def _write_box_inp(folder: Path, size: float = 0.1, extra: str = "") -> Path:
    """Write a minimal CalculiX job.inp with a cube of side `size`."""
    inp = folder / "job.inp"
    inp.write_text(
        "*NODE\n"
        "1, 0.0, 0.0, 0.0\n"
        f"2, {size}, {size}, {size}\n"
        "*ELEMENT, TYPE=C3D10\n"
        "1, 1, 2, 1, 2, 1, 2, 1, 2, 1, 2\n"
        f"{extra}\n",
        encoding="utf-8",
    )
    return inp


def _write_frd(
    folder: Path, disp_series: list[tuple[float, float]], *, truncate: bool = False
) -> Path:
    """Write a minimal ASCII .frd with one node moving along x per (time, ux) entry."""
    lines = ["    1Cjob"]
    for idx, (t, ux) in enumerate(disp_series, start=1):
        lines.append(f"    1PSTEP                         {idx:12d}           1           1")
        lines.append(f"  100CL  101{t:12.5E}         1                     0    1           1")
        lines.append(" -4  DISP        4    1")
        lines.append(" -5  D1          1    2    1    0")
        lines.append(f" -1         1{ux:12.5E}{0.0:12.5E}{0.0:12.5E}")
        if truncate and idx == len(disp_series):
            break  # cut off before -3
        lines.append(" -3")
    frd = folder / "job.frd"
    frd.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return frd


def _feed_ccx(deck_text: str, log_lines: list[str], tmp_path: Path) -> list[progress.Event]:
    inp = tmp_path / "job.inp"
    inp.write_text(deck_text, encoding="utf-8")
    parser = CalculixProgress(inp)
    events: list[progress.Event] = []
    for line in log_lines:
        events += parser.safe_feed(line)
    return events + parser.finish(True)


# --- 1. CalculiX parser extensions ------------------------------------------------------


def test_calculix_parser_reads_disp_increment_nodes_and_fixed_divergence(tmp_path):
    deck = "*STEP, NLGEOM\n*STATIC, DIRECT\n1.0, 1.0\n*END STEP\n"
    log = [
        " STEP 1",
        " increment 1 attempt 1",
        " increment size= 1.000000e+00",
        " actual step time= 1.000000e+00",
        " iteration 1",
        " time avg. force= 1.000000e+02",
        " largest residual force= 2.500000e+01 in node 42 and dof 2",
        " largest increment of disp= 2.500000e-03",
        " largest correction to disp= 1.250000e-03 in node 19 and dof 1",
        " *ERROR: solution seems to diverge; please try",
    ]
    events = _feed_ccx(deck, log, tmp_path)
    [it] = [e for e in events if isinstance(e, Iteration)]
    assert it.disp_increment == pytest.approx(2.5e-3)
    assert (it.residual_node, it.residual_dof) == (42, 2)
    assert (it.correction_node, it.correction_dof) == (19, 1)
    st = progress.state(events)
    assert st.failed and "solution seems to diverge" in st.failed.lower()


def test_old_stored_history_without_new_fields_loads_and_assesses():
    """Old progress.jsonl lines missing disp_increment and node/dof fields load cleanly."""
    rows = [
        {"kind": "step", "t": 0.1, "number": 1, "of": 1, "type": "static", "end_time": 1.0},
        {
            "kind": "increment",
            "t": 0.2,
            "step": 1,
            "number": 1,
            "attempt": 1,
            "size": 0.5,
            "time": 0.5,
            "end_time": 1.0,
        },
        {
            "kind": "iteration",
            "t": 0.3,
            "step": 1,
            "increment": 1,
            "number": 1,
            "type": "nonlinear",
            "residuals": RES_OK,
            "criteria": CRIT,
        },
        {"kind": "converged", "t": 0.4, "step": 1, "increment": 1, "iterations": 1, "time": 0.5},
        {
            "kind": "increment",
            "t": 0.5,
            "step": 1,
            "number": 2,
            "attempt": 1,
            "size": 0.5,
            "time": 1.0,
            "end_time": 1.0,
        },
        {
            "kind": "iteration",
            "t": 0.6,
            "step": 1,
            "increment": 2,
            "number": 1,
            "type": "nonlinear",
            "residuals": RES_OK,
            "criteria": CRIT,
        },
        {"kind": "converged", "t": 0.7, "step": 1, "increment": 2, "iterations": 1, "time": 1.0},
        {"kind": "stage", "t": 0.8, "name": "store", "state": "end", "seconds": 0.1},
    ]
    events = progress.loads("\n".join(json.dumps(r) for r in rows))
    its = [e for e in events if isinstance(e, Iteration)]
    assert len(its) == 2 and its[0].disp_increment is None and its[0].residual_node is None
    res = convergence_assess.assess(events, solver="calculix", model_size=0.1)
    assert res.verdict == "converged"


# --- 2. Each verdict & physical rule ----------------------------------------------------


def test_fixed_increments_with_zero_cutbacks_is_cant_tell_yet(tmp_path):
    """Rule: fixed increments with 0 cut-backs is NEVER evidence a solution exists."""
    _write_box_inp(tmp_path, 0.1, "*STEP, NLGEOM\n*STATIC, DIRECT\n1.0, 1.0\n*END STEP")
    events = [
        Step(number=1, of=1, type="static", end_time=1.0),
        Increment(step=1, number=1, attempt=1, size=1.0, time=1.0, end_time=1.0),
        _it(1, 0.5, res={"force": 5.0, "displacement": 1.0}, residual_node=7, residual_dof=2),
        Message(level="error", text="solution seems to diverge; please try"),
        Diverged(step=1, increment=1, reason="solution seems to diverge; please try", final=True),
    ]
    res = convergence_assess.assess(events, tmp_path, solver="calculix")
    assert res.verdict == "cant_tell_yet"
    assert res.cause == "fixed_increments"
    assert "automatic stepping was never tried" in res.summary.lower()
    assert res.next_step["code"] == "try_auto_stepping"
    diags = progress.diagnose(events, run_folder=tmp_path, solver="calculix")
    assert [d.code for d in diags] == ["fixed_increments"]


def test_stiffness_collapse_after_cutbacks_is_likely_no_solution_and_not_cutbacks_diag(tmp_path):
    """Stiffness collapse after cut-backs -> likely_no_solution; never advises more increments."""
    _write_box_inp(tmp_path, 0.08, "*PLASTIC\n250e6, 0.0\n*STEP\n*STATIC\n*END STEP")
    _write_frd(tmp_path, [(0.1, 1e-4), (0.5, 6e-4), (0.9, 5e-3), (0.91, 0.05), (0.911, 5.0)])
    events = [
        Step(number=1, of=1, type="static", end_time=1.0),
        Increment(step=1, number=1, attempt=1, size=0.1, time=0.1, end_time=1.0),
        _it(1, 1e-4),
        Converged(step=1, increment=1, iterations=1, time=0.1),
        Increment(step=1, number=2, attempt=1, size=0.4, time=0.5, end_time=1.0),
        _it(2, 5e-4),
        Converged(step=1, increment=2, iterations=1, time=0.5),
        Increment(step=1, number=3, attempt=1, size=0.4, time=0.9, end_time=1.0),
        _it(3, 4.4e-3),
        Converged(step=1, increment=3, iterations=1, time=0.9),
        Increment(step=1, number=4, attempt=2, size=0.01, time=0.91, end_time=1.0, cutback=True),
        _it(4, 0.05),
        Converged(step=1, increment=4, iterations=1, time=0.91),
        Increment(step=1, number=5, attempt=2, size=0.001, time=0.911, end_time=1.0, cutback=True),
        Increment(
            step=1, number=5, attempt=3, size=0.00025, time=0.91025, end_time=1.0, cutback=True
        ),
        _it(5, 10.0, res={"force": 0.5, "displacement": 0.9}),
        Diverged(step=1, increment=5, reason="increment size smaller than minimum", final=True),
    ]
    res = convergence_assess.assess(events, tmp_path, solver="calculix")
    assert res.verdict == "likely_no_solution"
    assert res.confidence == "high"
    assert res.cause == "plastic_collapse"
    assert res.next_step["code"] == "check_capacity_disp_control"
    assert "5%" in res.next_step["action"]
    diags = progress.diagnose(events, run_folder=tmp_path, solver="calculix")
    assert [d.code for d in diags] == ["load_limit"]
    assert "will not pass" in diags[0].text.lower()


def test_running_solve_with_low_stiffness_is_never_told_to_stop(tmp_path):
    """Rule: never advise stopping a running solve on stiffness collapse alone."""
    _write_box_inp(tmp_path, 0.08, "*PLASTIC\n250e6, 0.0\n*STEP\n*STATIC\n*END STEP")
    events = [
        Stage(name="solve", state="start"),
        Step(number=1, of=1, type="static", end_time=1.0),
        Increment(step=1, number=1, attempt=1, size=0.1, time=0.1, end_time=1.0),
        _it(1, 1e-4),
        Converged(step=1, increment=1, iterations=1, time=0.1),
        Increment(step=1, number=2, attempt=2, size=0.01, time=0.11, end_time=1.0, cutback=True),
        _it(2, 0.02),
        Converged(step=1, increment=2, iterations=1, time=0.11),
    ]
    res = convergence_assess.assess(events, tmp_path, solver="calculix")
    assert res.verdict == "cant_tell_yet"
    assert res.cause == "still_running"
    assert res.next_step["code"] == "wait"


def test_finished_low_stiffness_plastic_solve_still_converges_cleanly(tmp_path):
    """A bar with weak hardening finishing at stiffness ratio 0.0012 is converged, not suspect."""
    _write_box_inp(tmp_path, 0.08, "*PLASTIC\n250e6, 0.0\n300e6, 0.5\n*STEP\n*STATIC\n*END STEP")
    _write_frd(tmp_path, [(0.1, 1e-4), (0.9, 0.005), (1.0, 0.07)])
    events = [
        Step(number=1, of=1, type="static", end_time=1.0),
        Increment(step=1, number=1, attempt=1, size=0.1, time=0.1, end_time=1.0),
        _it(1, 1e-4),
        Converged(step=1, increment=1, iterations=1, time=0.1),
        Increment(step=1, number=2, attempt=1, size=0.1, time=1.0, end_time=1.0),
        _it(2, 0.08),
        Converged(step=1, increment=2, iterations=1, time=1.0),
        Stage(name="store", state="end", seconds=0.1),
    ]
    res = convergence_assess.assess(events, tmp_path, solver="calculix")
    assert res.verdict == "converged"
    assert any("stiffness" in a.lower() for a in res.against)


def test_local_distortion_with_healthy_frd_stiffness_is_likely_fixable(tmp_path):
    """Rule: stalled load + healthy overall stiffness + pinned node -> likely_fixable."""
    _write_box_inp(tmp_path, 0.02, "*HYPERELASTIC\n*STEP, NLGEOM\n*STATIC\n*END STEP")
    _write_frd(
        tmp_path,
        [(0.1, 0.0016), (0.4, 0.0064), (0.67, 0.0108), (0.671, 0.01082), (0.672, 0.01084)],
    )
    events = [
        Step(number=1, of=1, type="static", end_time=1.0),
        Increment(step=1, number=1, attempt=1, size=0.1, time=0.1, end_time=1.0),
        _it(1, 0.0016),
        Converged(step=1, increment=1, iterations=1, time=0.1),
        Increment(step=1, number=2, attempt=1, size=0.3, time=0.4, end_time=1.0),
        _it(2, 0.0048),
        Converged(step=1, increment=2, iterations=1, time=0.4),
        Increment(step=1, number=3, attempt=1, size=0.27, time=0.67, end_time=1.0),
        _it(3, 0.0044),
        Converged(step=1, increment=3, iterations=1, time=0.67),
        Increment(step=1, number=4, attempt=2, size=0.001, time=0.671, end_time=1.0, cutback=True),
        _it(4, 5e-4),
        Converged(step=1, increment=4, iterations=1, time=0.671),
        Increment(step=1, number=5, attempt=2, size=0.001, time=0.672, end_time=1.0, cutback=True),
        _it(5, 5e-4),
        Converged(step=1, increment=5, iterations=1, time=0.672),
        Increment(
            step=1, number=6, attempt=2, size=0.00025, time=0.67225, end_time=1.0, cutback=True
        ),
        *[
            _it(6, 0.5, num=k, res={"force": 0.8}, residual_node=337, residual_dof=3)
            for k in range(1, 6)
        ],
        Diverged(step=1, increment=6, reason="increment size smaller than minimum", final=True),
    ]
    res = convergence_assess.assess(events, tmp_path, solver="calculix")
    assert res.verdict == "likely_fixable"
    assert res.cause == "local_distortion"
    assert res.next_step["code"] == "try_linear_elements"
    assert "337" in res.summary
    assert [d.code for d in progress.diagnose(events, run_folder=tmp_path, solver="calculix")] == [
        "local_distortion"
    ]


@pytest.mark.parametrize("size", [0.001, 10.0])  # 1 mm MEMS vs 10 m frame: scale-invariant!
def test_rigid_body_blowup_and_drift_scale_with_model_size(tmp_path, size):
    """Scale-invariant thresholds: 2000x L_box fails at t=0; 50x L_box flags finished drift."""
    d_fail = tmp_path / f"fail_{size}"
    d_fail.mkdir()
    _write_box_inp(d_fail, size, "*STEP, NLGEOM\n*STATIC\n*END STEP")
    diag = (3.0**0.5) * size
    events_fail = [
        Step(number=1, of=1, type="static", end_time=1.0),
        Increment(step=1, number=1, attempt=1, size=0.2, time=0.2, end_time=1.0),
        Increment(step=1, number=1, attempt=2, size=0.05, time=0.05, end_time=1.0, cutback=True),
        _it(1, 2000.0 * diag, res={"force": 10.0, "displacement": 1.0}),
        Diverged(step=1, increment=1, reason="too many cutbacks", final=True),
    ]
    res_fail = convergence_assess.assess(events_fail, d_fail, solver="calculix")
    assert res_fail.verdict == "likely_no_solution"
    assert res_fail.cause == "missing_support"

    # Finished drift: 50x model diagonal (for 1 mm model, 50*diag is only 0.087 m!)
    d_fin = tmp_path / f"fin_{size}"
    d_fin.mkdir()
    _write_box_inp(d_fin, size, "*STEP\n*STATIC\n*END STEP")
    _write_frd(d_fin, [(1.0, 50.0 * diag)])
    events_fin = [
        Step(number=1, of=1, type="static", end_time=1.0),
        Stage(name="store", state="end", seconds=0.1),
    ]
    res_fin = convergence_assess.assess(events_fin, d_fin, solver="calculix")
    assert res_fin.verdict == "converged_suspect"
    assert res_fin.cause == "rigid_body_drift"


def test_contact_t0_blowup_is_cant_tell_yet_with_weak_springs_next(tmp_path):
    _write_box_inp(tmp_path, 0.02, "*CONTACT PAIR\n*STEP\n*STATIC\n*END STEP")
    events = [
        Step(number=1, of=1, type="static", end_time=1.0),
        Increment(step=1, number=1, attempt=2, size=0.05, time=0.05, end_time=1.0, cutback=True),
        _it(1, 1e5, type="contact", res={"force": 100.0}, contact=12),
        Diverged(step=1, increment=1, reason="too many cutbacks", final=True),
    ]
    res = convergence_assess.assess(events, tmp_path, solver="calculix")
    assert res.verdict == "cant_tell_yet"
    assert res.cause == "unheld_contact_gap"
    assert res.next_step["code"] == "try_weak_springs"


def test_finished_suspect_screens_weak_springs_tunnelling_and_branch_jump(tmp_path):
    # 1. Weak springs carrying load
    _write_box_inp(tmp_path, 0.02, "*CONTACT PAIR\n*STEP\n*STATIC\n*END STEP")
    _write_frd(tmp_path, [(1.0, 0.005)])
    ev_ws = [
        Step(number=1, of=1, type="static", end_time=1.0),
        Increment(step=1, number=1, attempt=1, size=1.0, time=1.0, end_time=1.0),
        _it(1, 0.005, contact=50),
        Converged(step=1, increment=1, iterations=1, time=1.0),
        Message(level="warning", code="weak_springs_carry", text="weak springs carry 5% of load"),
        Stage(name="store", state="end"),
    ]
    r_ws = convergence_assess.assess(ev_ws, tmp_path, solver="calculix")
    assert r_ws.verdict == "converged_suspect" and r_ws.cause == "weak_springs_carry"

    # 2. Contact tunnelling (0 active contact elements in 1 increment)
    ev_tun = [
        Step(number=1, of=1, type="static", end_time=1.0),
        Increment(step=1, number=1, attempt=1, size=1.0, time=1.0, end_time=1.0),
        _it(1, 0.01, contact=0),
        Converged(step=1, increment=1, iterations=1, time=1.0),
        Stage(name="store", state="end"),
    ]
    r_tun = convergence_assess.assess(ev_tun, tmp_path, solver="calculix")
    assert r_tun.verdict == "converged_suspect" and r_tun.cause == "contact_tunnelling"

    # 3. Elastic NLGEOM branch jump
    d_jump = tmp_path / "jump"
    d_jump.mkdir()
    _write_box_inp(d_jump, 0.05, "*STEP, NLGEOM\n*STATIC\n*END STEP")
    _write_frd(d_jump, [(0.2, 2e-4), (0.6, 1e-3), (1.0, 0.012)])
    ev_jump = [
        Step(number=1, of=1, type="static", end_time=1.0),
        Increment(step=1, number=1, attempt=1, size=0.2, time=0.2, end_time=1.0),
        _it(1, 2e-4),
        Converged(step=1, increment=1, iterations=1, time=0.2),
        Increment(step=1, number=2, attempt=1, size=0.2, time=1.0, end_time=1.0),
        _it(2, 0.015),
        Converged(step=1, increment=2, iterations=1, time=1.0),
        Stage(name="store", state="end"),
    ]
    r_jump = convergence_assess.assess(ev_jump, d_jump, solver="calculix")
    assert r_jump.verdict == "converged_suspect" and r_jump.cause == "snap_through_jump"
    assert r_jump.next_step["code"] == "verify_finer_increments"


# --- 3. Scope, defensive files, chattering guard, Advisor & MCP -------------------------


def test_unsupported_solvers_and_analyses_are_not_assessed():
    ev = [
        Step(number=1, of=1, type="static", end_time=1.0),
        Converged(step=1, increment=1, time=1.0),
    ]
    for solver in ("code_aster", "elmer", "fenicsx", "openfoam", "moose"):
        res = convergence_assess.assess(ev, solver=solver)
        assert res.verdict == "not_assessed" and res.confidence is None
    for stype in ("frequency", "buckle", "dynamic", "heat transfer"):
        res = convergence_assess.assess([Step(number=1, of=1, type=stype)], solver="calculix")
        assert res.verdict == "not_assessed"


def test_defensive_reading_of_missing_truncated_and_oversized_files(tmp_path, monkeypatch):
    # 1. Missing run folder still assesses from events
    events = [
        Step(number=1, of=1, type="static", end_time=1.0),
        Increment(step=1, number=1, attempt=1, size=0.1, time=0.1, end_time=1.0),
        _it(1, 1e-4),
        Converged(step=1, increment=1, iterations=1, time=0.1),
        Increment(step=1, number=2, attempt=2, size=0.001, time=0.101, end_time=1.0, cutback=True),
        _it(2, 0.05),
        Converged(step=1, increment=2, iterations=1, time=0.101),
        Diverged(step=1, increment=3, reason="too many cutbacks", final=True),
    ]
    # Events alone never give a firmer verdict than events plus files: the log's stiffness
    # fall is the largest nodal increment's, only the .frd confirms the part's own.
    res_nofolder = convergence_assess.assess(events, None, solver="calculix")
    assert res_nofolder.verdict == "cant_tell_yet"
    assert any("run folder" in a.lower() for a in res_nofolder.against)
    assert any("did not confirm" in a for a in res_nofolder.against)

    # 2. Truncated .frd (cut off mid-block) never raises
    _write_box_inp(tmp_path, 0.1, "*STEP\n*STATIC\n*END STEP")
    _write_frd(tmp_path, [(0.1, 1e-4), (0.101, 0.05)], truncate=True)
    res_trunc = convergence_assess.assess(events, tmp_path, solver="calculix")
    assert res_trunc.verdict == "cant_tell_yet"
    assert any("cut off" in a.lower() for a in res_trunc.against)

    # 3. Oversized .frd is skipped quickly
    monkeypatch.setattr(convergence_assess, "MAX_FRD_BYTES", 10)
    res_big = convergence_assess.assess(events, tmp_path, solver="calculix")
    assert res_big.verdict == "cant_tell_yet"
    assert any("quick-read limit" in a.lower() for a in res_big.against)


def test_chattering_silenced_only_when_no_contact_is_known():
    # Oscillating force residual for 12 iterations
    vals = [0.2 if k % 2 else 0.05 for k in range(1, 13)]
    head = [Step(number=1, of=1, type="static", end_time=1.0), Increment(step=1, number=1)]
    ev_ccx = head + [
        Iteration(step=1, increment=1, number=k, residuals={"force": v}, criteria={"force": 0.005})
        for k, v in enumerate(vals, start=1)
    ]
    # CalculiX with contact=None on all iterations -> known no contact -> silenced
    assert "chattering" not in [d.code for d in progress.diagnose(ev_ccx, solver="calculix")]
    # Explicitly has_contact=False -> silenced
    assert "chattering" not in [d.code for d in progress.diagnose(ev_ccx, has_contact=False)]
    # Another solver (e.g. Code_Aster) that does not report contact counts -> NOT silenced
    ev_other = head + [
        Iteration(
            step=1, increment=1, number=k, residuals={"relative": v}, criteria={"relative": 1e-6}
        )
        for k, v in enumerate(vals, start=1)
    ]
    assert "chattering" in [d.code for d in progress.diagnose(ev_other, solver="code_aster")]


def test_advisor_and_mcp_run_progress_match_assessment(tmp_path):
    pytest.importorskip("mcp")
    from puzzle.advisor import _failed_attempt
    from puzzle.agent.mcp import build_server
    from puzzle.model.schema import Project, Study
    from puzzle.project import save_project
    from puzzle.project.layout import WORK_DIR

    p = Project(name="p")
    study = p.add(Study(name="Collapse", component=uuid.uuid4(), solver="calculix"))
    root = tmp_path / "proj"
    save_project(p, root)
    folder = root / WORK_DIR / "collapse-20261229-120000"
    folder.mkdir(parents=True)
    _write_box_inp(folder, 0.08, "*PLASTIC\n250e6, 0.0\n*STEP\n*STATIC\n*END STEP")
    _write_frd(folder, [(0.1, 1e-4), (0.9, 0.05), (0.91, 5.0)])
    events = [
        Step(number=1, of=1, type="static", end_time=1.0),
        Increment(step=1, number=1, attempt=1, size=0.1, time=0.1, end_time=1.0),
        _it(1, 1e-4),
        Converged(step=1, increment=1, iterations=1, time=0.1),
        Increment(step=1, number=2, attempt=2, size=0.01, time=0.9, end_time=1.0, cutback=True),
        _it(2, 0.05),
        Converged(step=1, increment=2, iterations=1, time=0.9),
        Increment(step=1, number=3, attempt=2, size=0.001, time=0.901, end_time=1.0, cutback=True),
        Increment(
            step=1, number=3, attempt=3, size=0.0002, time=0.9002, end_time=1.0, cutback=True
        ),
        Diverged(step=1, increment=3, reason="increment size smaller than minimum", final=True),
    ]
    (folder / progress.FILE).write_text(progress.dumps(events), encoding="utf-8")

    # Advisor must agree with assessment (no "use more increments" contradiction)
    adv_text = _failed_attempt(root, study, p)
    assert "likely no static solution" in adv_text.lower()
    assert "use more increments" not in adv_text.lower()

    # MCP run_progress exposes `assessment` alongside existing keys
    server = build_server(root, "test")
    result = asyncio.run(server.call_tool("run_progress", {"study": "Collapse"}))
    out = result.structured_content.get("result", result.structured_content)
    assert out["status"] == "failed"
    assert out["assessment"]["verdict"] == "likely_no_solution"
    assert out["assessment"]["next_step"]["code"] == "check_capacity_disp_control"
    assert [d["code"] for d in out["diagnoses"]] == ["load_limit"]


# --- 4. Two real CalculiX solves --------------------------------------------------------


@over("calculix")
def test_real_fixed_increment_divergence_counts_as_failed_and_cant_tell_yet(solver, tmp_path):
    """Fixed 1-inc elastica: status must be failed (not running/stopped), verdict cant_tell_yet."""
    pytest.importorskip("OCP")
    from benchmarks.convergence.cases import build_case
    from puzzle.project import save_project
    from puzzle.solve import StudyError, run_study

    assert solver == "calculix"
    project, study = build_case("elastica_fixed_one_inc")
    pdir, wdir = tmp_path / "proj", tmp_path / "work"
    save_project(project, pdir)
    with pytest.raises(StudyError):
        run_study(project, study.id, pdir, wdir, timeout_s=180)
    events = progress.read(wdir)
    st = progress.state(events)
    assert st.failed, "solution seems to diverge must set st.failed"
    res = convergence_assess.assess(events, wdir, solver="calculix", project=project, study=study)
    assert res.verdict == "cant_tell_yet"
    assert res.cause == "fixed_increments"
    assert res.next_step["code"] == "try_auto_stepping"
    assert [d.code for d in progress.diagnose(events, run_folder=wdir, solver="calculix")] == [
        "fixed_increments"
    ]


@over("calculix")
def test_real_arch_above_limit_is_no_solution_without_false_chattering(solver, tmp_path):
    """Shallow arch above limit: likely_no_solution, load_limit diagnosis, no false chattering."""
    pytest.importorskip("OCP")
    from benchmarks.convergence.cases import build_case
    from puzzle.project import save_project
    from puzzle.solve import StudyError, run_study

    assert solver == "calculix"
    project, study = build_case("arch_above_102")
    pdir, wdir = tmp_path / "proj", tmp_path / "work"
    save_project(project, pdir)
    with pytest.raises(StudyError):
        run_study(project, study.id, pdir, wdir, timeout_s=180)
    events = progress.read(wdir)
    res = convergence_assess.assess(events, wdir, solver="calculix", project=project, study=study)
    assert res.verdict == "likely_no_solution"
    assert res.cause == "limit_point"
    diags = [d.code for d in progress.diagnose(events, run_folder=wdir, solver="calculix")]
    assert diags == ["load_limit"]


# --- 5. Gaps closed after the exam: limits, stability, reasons, steps, files, hard limits ---

FIRMNESS = {"not_assessed": 0, "cant_tell_yet": 1, "converged": 2, "converged_suspect": 2,
            "likely_fixable": 3, "likely_no_solution": 3}  # fmt: skip


def _rates_ok(n: int = 3, size: float = 0.1, rate: float = 1e-3):
    """n converged increments of constant secant stiffness."""
    out = []
    for k in range(1, n + 1):
        out += [
            Increment(step=1, number=k, attempt=1, size=size, time=k * size, end_time=1.0),
            _it(k, rate * size),
            Converged(step=1, increment=k, iterations=1, time=k * size),
        ]
    return out


def _failing(att_iters, *, reason="increment size smaller than minimum", inc=4, attempts=2):
    """The failing increment: `attempts` attempts, the last with `att_iters` iterations."""
    out = []
    for a in range(1, attempts + 1):
        size = 0.1 * 0.25 ** (a - 1)
        out.append(Increment(step=1, number=inc, attempt=a, size=size, time=0.3 + size,
                             end_time=1.0, cutback=a > 1))  # fmt: skip
    out += att_iters
    out += [Message(level="error", text=reason), Diverged(step=1, increment=inc, reason=reason,
                                                          final=True)]  # fmt: skip
    return out


def _its(ratios, inc=4):
    return [
        Iteration(step=1, increment=inc, number=k, residuals={"force": f, "displacement": c},
                  criteria=CRIT, disp_increment=1e-4)
        for k, (f, c) in enumerate(ratios, start=1)
    ]  # fmt: skip


def _deck(tmp_path, static="0.1, 1.0, 1e-5, 0.1", controls="", extra=""):
    _write_box_inp(
        tmp_path, 0.1,
        f"*STEP, NLGEOM\n*STATIC\n{static}\n{controls}{extra}*END STEP",
    )  # fmt: skip


def test_a_smallest_increment_set_too_large_is_named_with_its_default(tmp_path):
    _deck(tmp_path, static="0.1, 1.0, 0.05, 0.1")
    ev = (
        [Step(number=1, of=1, type="static", end_time=1.0)]
        + _rates_ok()
        + _failing(_its([(0.5, 0.5), (0.2, 0.3)]), attempts=2)
    )
    res = convergence_assess.assess(ev, tmp_path, solver="calculix")
    assert res.verdict == "cant_tell_yet" and res.cause == "setting_limit"
    assert res.next_step["code"] == "restore_step_controls"
    assert "min_increment = 0.05" in res.summary and "default 1e-05" in res.summary
    # the same stop with the default smallest increment is not blamed on a setting
    _deck(tmp_path, static="0.1, 1.0, 1e-5, 0.1")
    other = convergence_assess.assess(ev, tmp_path, solver="calculix")
    assert other.cause != "setting_limit"


def test_cutbacks_iterations_divergence_check_and_tolerance_limits(tmp_path):
    ctl = "*CONTROLS, PARAMETERS=TIME INCREMENTATION\n{}\n"
    # too few cut-backs allowed, and the run ended on 'too many cutbacks'
    _deck(tmp_path, controls=ctl.format("4, 8, 9, 16, 10, 4, 0, 1, 0, 0"))
    ev = (
        [Step(number=1, of=1, type="static", end_time=1.0)]
        + _rates_ok()
        + _failing(_its([(0.5, 0.5), (0.2, 0.3)]), reason="too many cutbacks")
    )
    res = convergence_assess.assess(ev, tmp_path, solver="calculix")
    assert res.cause == "setting_limit" and "cutbacks = 1 (default 5" in res.summary
    # the default allows 5: same stop, not blamed on the setting
    _deck(tmp_path, controls=ctl.format("4, 8, 9, 16, 10, 4, 0, 5, 0, 0"))
    assert convergence_assess.assess(ev, tmp_path, solver="calculix").cause != "setting_limit"
    # too few iterations, still falling when they ran out
    _deck(tmp_path, controls=ctl.format("4, 8, 9, 4, 10, 4, 0, 5, 0, 0"))
    ev = (
        [Step(number=1, of=1, type="static", end_time=1.0)]
        + _rates_ok()
        + _failing(
            _its([(0.9, 0.9), (0.5, 0.5), (0.2, 0.3), (0.1, 0.2)]), reason="too many cutbacks"
        )
    )
    res = convergence_assess.assess(ev, tmp_path, solver="calculix")
    assert res.cause == "setting_limit" and "max_iterations = 4" in res.summary
    # divergence check from iteration 1: cut after 2 iterations though the residual fell
    _deck(tmp_path, controls=ctl.format("1, 8, 9, 16, 10, 4, 0, 5, 0, 0"))
    ev = (
        [Step(number=1, of=1, type="static", end_time=1.0)]
        + _rates_ok()
        + _failing(_its([(0.9, 0.9), (0.5, 0.5)]), reason="too many cutbacks")
    )
    res = convergence_assess.assess(ev, tmp_path, solver="calculix")
    assert res.cause == "setting_limit" and "divergence_check_after = 1" in res.summary
    # a tolerance 1e-9 that stalls at 1e-4: the default would have accepted it
    _deck(tmp_path, controls="*CONTROLS, PARAMETERS=FIELD\n1e-9, 1e-9\n")
    ev = (
        [Step(number=1, of=1, type="static", end_time=1.0)]
        + _rates_ok()
        + _failing(_its([(1e-2, 1e-2), (1e-4, 1e-4), (9e-5, 9e-5)]), reason="too many cutbacks")
    )
    res = convergence_assess.assess(ev, tmp_path, solver="calculix")
    assert res.cause == "setting_limit" and "tolerance = 1e-09" in res.summary
    assert res.verdict == "cant_tell_yet"


def _hex_bar(folder: Path, length: float, parts: int = 1, tip=(0.0, 0.0), boundary=True):
    """A bar of `parts` hexahedra along x (section 10 mm), fixed at x = 0."""
    h = 0.01
    xs = [length * i / parts for i in range(parts + 1)]
    lines, ids = ["*NODE"], {}
    n = 0
    for x in xs:
        for y, z in ((0, 0), (h, 0), (h, h), (0, h)):
            n += 1
            ids[(x, y, z)] = n
            lines.append(f"{n}, {x}, {y}, {z}")
    lines.append("*ELEMENT, TYPE=C3D8")
    for e in range(parts):
        a = [ids[(xs[e], y, z)] for y, z in ((0, 0), (h, 0), (h, h), (0, h))]
        b = [ids[(xs[e + 1], y, z)] for y, z in ((0, 0), (h, 0), (h, h), (0, h))]
        lines.append(f"{e + 1}, " + ", ".join(map(str, a + b)))
    lines += ["*NSET, NSET=ROOT", "1, 2, 3, 4", "*ELASTIC", "2.1e11, 0.3", "*STEP, NLGEOM",
              "*STATIC", "0.1, 1.0, 1e-5, 0.1"]  # fmt: skip
    if boundary:
        lines.insert(lines.index("*STEP, NLGEOM"), "*BOUNDARY\nROOT, 1, 3")
    lines.append("*END STEP")
    (folder / "job.inp").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return ids


def _forc(folder: Path, rows: dict[int, tuple[float, float, float]]):
    out = ["    1Cjob", "    1PSTEP                                   1           1           1",
           "  100CL  101 1.00000E+00         1                     0    1           1",
           " -4  FORC        4    1", " -5  F1          1    2    1    0"]  # fmt: skip
    for nid, f in rows.items():
        out.append(f" -1{nid:10d}" + "".join(f"{v:12.5E}" for v in f))
    out.append(" -3")
    (folder / "job.frd").write_text("\n".join(out) + "\n", encoding="utf-8")


def _finished():
    return [
        Step(number=1, of=1, type="static", end_time=1.0),
        Increment(step=1, number=1, attempt=1, size=1.0, time=1.0, end_time=1.0),
        _it(1, 1e-3),
        Converged(step=1, increment=1, iterations=3, time=1.0),
        Increment(step=1, number=2, attempt=1, size=1.0, time=1.0, end_time=1.0),
        _it(2, 1e-3),
        Converged(step=1, increment=2, iterations=3, time=1.0),
        Stage(name="store", state="end"),
    ]  # fmt: skip


@pytest.mark.parametrize(
    "length,load,flagged",
    [
        (0.3, 6000.0, True),  # fixed-free 10 mm bar: Euler load about 4.6 kN
        (0.3, 1800.0, False),  # below
        (0.3, -6000.0, False),  # tension
        (0.03, 6000.0, False),  # squat: crushes, does not buckle
    ],
)
def test_slender_compression_flags_only_a_slender_bar_near_its_euler_load(
    tmp_path, length, load, flagged
):
    ids = _hex_bar(tmp_path, length)
    tip = [ids[(length, y, z)] for y, z in ((0, 0), (0.01, 0), (0.01, 0.01), (0, 0.01))]
    root = [1, 2, 3, 4]
    rows = {i: (load / 4, 0.0, 0.0) for i in root}  # support pushes along +x: compression
    rows.update({i: (-load / 4, 0.0, 0.0) for i in tip})
    _forc(tmp_path, rows)
    res = convergence_assess.assess(_finished(), tmp_path, solver="calculix")
    assert (res.verdict == "converged_suspect") is flagged
    if flagged:
        assert res.cause == "possible_buckling" and res.next_step["code"] == "check_buckling"
    else:
        assert res.verdict == "converged" and res.confidence != "high"


@pytest.mark.parametrize("sideways, flagged", [(0.0001, True), (0.05, False)])
def test_a_member_bent_off_its_line_is_not_read_as_a_straight_column(tmp_path, sideways, flagged):
    """Past the estimate on the straight path: flagged. Already bent by several times its
    10 mm thickness: the solve follows the bent equilibrium, so a column says nothing."""
    ids = _hex_bar(tmp_path, 0.3, parts=4)
    rows = {i: (0.0, 0.0, 0.0) for i in ids.values()}
    tip = [i for (x, _, _), i in ids.items() if x == max(k[0] for k in ids)]
    rows.update({i: (1500.0, 0.0, 0.0) for i in (1, 2, 3, 4)})
    rows.update({i: (-1500.0, 0.0, 0.0) for i in tip})
    _forc(tmp_path, rows)
    frd = tmp_path / "job.frd"
    moved = [f" -1{i:10d}" + "".join(f"{v:12.5E}" for v in (0.0, sideways * (x / 0.3) ** 2, 0.0))
             for (x, _, _), i in ids.items()]  # fmt: skip
    head = "  100CL  101 1.00000E+00         1                     0    1           1"
    block = [head, " -4  DISP        4    1", " -5  D1          1    2    1    0", *moved, " -3"]
    frd.write_text(frd.read_text(encoding="utf-8") + "\n".join(block) + "\n", encoding="utf-8")
    res = convergence_assess.assess(_finished(), tmp_path, solver="calculix")
    assert (res.cause == "possible_buckling") is flagged
    if not flagged:
        assert res.verdict == "converged" and any("off its straight line" in a for a in res.against)


def test_a_bar_held_along_its_length_and_a_bent_one_are_not_estimated(tmp_path):
    ids = _hex_bar(tmp_path, 0.3, parts=2)
    mid = [ids[(0.15, y, z)] for y, z in ((0, 0), (0.01, 0), (0.01, 0.01), (0, 0.01))]
    tip = [ids[(0.3, y, z)] for y, z in ((0, 0), (0.01, 0), (0.01, 0.01), (0, 0.01))]
    rows = {i: (1500.0, 0.0, 0.0) for i in (1, 2, 3, 4)}
    rows.update({i: (-1500.0, 0.0, 0.0) for i in tip})
    rows.update({i: (0.0, 800.0, 0.0) for i in mid})  # a lateral support half way
    _forc(tmp_path, rows)
    res = convergence_assess.assess(_finished(), tmp_path, solver="calculix")
    assert res.verdict == "converged" and any("along the length" in a for a in res.against)


def test_a_finished_solve_never_claims_stability_was_checked(tmp_path):
    res = convergence_assess.assess(_finished(), None, solver="calculix", model_size=0.1)
    assert res.verdict == "converged" and res.confidence in ("low", "medium")
    assert any("Stability was not checked" in a for a in res.against)


def test_small_movement_on_a_first_increment_with_contact_points_at_contact_stiffness(tmp_path):
    _write_box_inp(tmp_path, 1.0, "*CONTACT PAIR\n*STEP\n*STATIC\n*END STEP")
    ev = [
        Step(number=1, of=1, type="static", end_time=1.0),
        Message(level="warning", code="contact_only_hold", text="held by contact only"),
        Increment(step=1, number=1, attempt=2, size=0.05, time=0.05, end_time=1.0, cutback=True),
        _it(1, 0.2, type="contact", res={"force": 100.0}, contact=12),
        Diverged(step=1, increment=1, reason="too many cutbacks", final=True),
    ]
    res = convergence_assess.assess(ev, tmp_path, solver="calculix")
    assert res.verdict == "cant_tell_yet"
    assert res.next_step["code"] == "try_softer_contact"
    assert "rigid-body-scale movement" not in res.summary
    # movement of thousands of model sizes is still the weak-springs question
    ev[3] = _it(1, 4000.0, type="contact", res={"force": 100.0}, contact=12)
    big = convergence_assess.assess(ev, tmp_path, solver="calculix")
    assert big.next_step["code"] == "try_weak_springs"
    assert "rigid-body-scale movement" in big.summary


def test_the_failing_step_is_named_and_its_evidence_used(tmp_path):
    _write_box_inp(tmp_path, 0.1, "*STEP\n*STATIC\n*END STEP")
    ev = (
        [Step(number=1, of=2, type="static", end_time=1.0)]
        + _rates_ok(2)
        + [
            Converged(step=1, increment=2, iterations=1, time=1.0),
            Step(number=2, of=2, type="static", end_time=1.0),
            Increment(step=2, number=1, attempt=1, size=0.5, time=0.5, end_time=1.0),
            Diverged(step=2, increment=1, reason="too many cutbacks", final=True),
        ]  # fmt: skip
    )
    res = convergence_assess.assess(ev, tmp_path, solver="calculix")
    assert "step 2 of 2" in res.summary
    # step 1's two converged increments are not step 2's
    assert any(e.name == "converged_increments" and e.value == 0 for e in res.evidence)


def test_events_alone_are_never_firmer_than_events_with_files(tmp_path):
    _write_box_inp(tmp_path, 0.08, "*PLASTIC\n250e6, 0.0\n*STEP\n*STATIC\n*END STEP")
    ev = _rates_ok(3) + [
        Increment(step=1, number=4, attempt=2, size=0.001, time=0.301, end_time=1.0, cutback=True),
        _it(4, 5.0),
        Converged(step=1, increment=4, iterations=1, time=0.301),
        Diverged(step=1, increment=5, reason="too many cutbacks", final=True),
    ]
    ev = [Step(number=1, of=1, type="static", end_time=1.0)] + ev
    # the .frd says the part as a whole did not soften: the log's fall was one node's
    _write_frd(tmp_path, [(0.1, 1e-4), (0.2, 2e-4), (0.3, 3e-4), (0.301, 3.1e-4)])
    with_files = convergence_assess.assess(ev, tmp_path, solver="calculix")
    alone = convergence_assess.assess(ev, None, solver="calculix")
    assert FIRMNESS[alone.verdict] <= FIRMNESS[with_files.verdict]
    assert alone.verdict == "cant_tell_yet"


def test_a_hard_limit_without_a_fall_in_stiffness_is_reported_with_both_sides(tmp_path):
    _write_box_inp(tmp_path, 0.1, "*STEP, NLGEOM\n*STATIC\n0.1, 1.0, 1e-6, 0.1\n*END STEP")
    steps = [0.25, 0.25, 0.2, 0.1, 0.0004, 0.0004, 0.0004]
    ev, t = [Step(number=1, of=1, type="static", end_time=1.0)], 0.0
    for k, size in enumerate(steps, start=1):
        t += size
        ev += [
            Increment(
                step=1,
                number=k,
                attempt=2 if k > 4 else 1,
                size=size,
                time=t,
                end_time=1.0,
                cutback=k > 4,
            ),  # fmt: skip
            _it(k, 1e-3 * size),
            Converged(step=1, increment=k, iterations=1, time=t),
        ]
    ev += [
        Increment(
            step=1, number=8, attempt=3, size=0.0001, time=t + 1e-4, end_time=1.0, cutback=True
        ),  # fmt: skip
        Diverged(step=1, increment=8, reason="too many cutbacks", final=True),
    ]
    res = convergence_assess.assess(ev, tmp_path, solver="calculix")
    assert res.verdict == "cant_tell_yet" and res.cause == "hard_limit"
    assert res.next_step["code"] == "find_hard_limit_cause"
    assert any(a.startswith("Speaks for") for a in res.against)
    assert any(a.startswith("Speaks against") for a in res.against)
    # on fixed increments the same stop says nothing about a limit
    _write_box_inp(tmp_path, 0.1, "*STEP, NLGEOM\n*STATIC, DIRECT\n0.1, 1.0, 1e-6, 0.1\n*END STEP")
    fixed = convergence_assess.assess(ev, tmp_path, solver="calculix")
    assert fixed.cause != "hard_limit"
