"""Solve progress on MOOSE (ADR 0054, ADR 0111): the parser on recorded runs.

- moose_static: test_moose.py's cantilever (Steady, tet10): two Newton iterations.
- moose_transient: its transient conduction (backward Euler, 60 steps of 10 s).
- moose_coupled: test_moose.py's heat and structure solved together (thermal bending),
  each physics' residual printed (`[Debug] show_var_residual_norms`, ADR 0111).
- moose_cutback: the frictional stack that diverges (test_gap_conductance.py's, held on
  its symmetry planes and without automatic scaling) with dtmin lowered to 0.25, so MOOSE
  cuts its pseudo-step twice before it gives up."""

from __future__ import annotations

import gzip
import shutil
from pathlib import Path

import pytest

from puzzle.adapters.moose.progress import MooseProgress
from puzzle.progress import (
    Converged,
    Diverged,
    Increment,
    Iteration,
    Message,
    Resource,
    Step,
    diagnose,
    state,
)

DATA = Path(__file__).parent / "data" / "progress"


def _parser(name: str, tmp_path, step=1, of=1) -> MooseProgress:
    for f in ("job.i", "moose.json"):
        shutil.copy(DATA / name / f, tmp_path / f)
    return MooseProgress(tmp_path / "run.sh", step, of)


def _feed(parser, name: str, ok: bool = True) -> list:
    events = []
    with gzip.open(DATA / name / "solver.log.gz", "rt", encoding="utf-8", errors="replace") as f:
        for line in f:
            events += parser.safe_feed(line.rstrip("\n"))
    return events + parser.finish(ok)


def _of(events, cls):
    return [e for e in events if isinstance(e, cls)]


def test_a_steady_solve_is_one_increment_of_newton_iterations(tmp_path):
    events = _feed(_parser("moose_static", tmp_path), "moose_static")
    (step,) = _of(events, Step)
    assert step.type == "" and step.end_time is None
    (increment,) = _of(events, Increment)
    assert increment.number == 1 and increment.time is None
    its = _of(events, Iteration)
    assert [i.number for i in its] == [1, 2]
    # |R| / |R0|: 10.06 / 11.96, then 8.2e-9 / 11.96, against nl_rel_tol 1e-8
    assert its[0].residuals["relative"] == pytest.approx(1.006267e1 / 1.195546e1)
    assert its[1].residuals["relative"] < its[1].criteria["relative"] == 1e-8
    (done,) = _of(events, Converged)
    assert done.iterations == 2
    assert state(events).equations == 118710  # its nonlinear system, not the auxiliary one
    assert any(r.processes == 1 for r in _of(events, Resource))
    assert not _of(events, Message)  # its Info block is MOOSE's own note
    assert not _of(events, Diverged)


def test_a_transient_solve_counts_its_time_steps(tmp_path):
    events = _feed(_parser("moose_transient", tmp_path, step=2, of=3), "moose_transient")
    (step,) = _of(events, Step)
    assert (step.number, step.of, step.type, step.end_time) == (2, 3, "transient", 600.0)
    increments = _of(events, Increment)
    assert [e.time for e in increments] == [10.0 * k for k in range(1, 61)]
    assert all(e.size == 10.0 and e.step == 2 and not e.cutback for e in increments)
    converged = _of(events, Converged)
    assert [c.increment for c in converged] == list(range(1, 61))
    assert converged[-1].time == 600.0 and converged[-1].iterations == 1
    s = state(events)
    assert s.time == 600.0 and s.end_time == 600.0 and s.equations == 1873


def test_the_absolute_tolerance_counts_once_the_first_residual_is_small(tmp_path):
    """MOOSE stops when |R| < nl_abs_tol too: with |R0| tiny the criterion shown is
    nl_abs_tol / |R0|, so a solve converged that way never reads as unconverged."""
    parser = _parser("moose_transient", tmp_path)
    parser.safe_feed("Time Step 1, time = 10, dt = 10")
    parser.safe_feed(" 0 Nonlinear |R| = 1e-11")
    (it,) = _of(parser.safe_feed(" 1 Nonlinear |R| = 5e-13"), Iteration)
    assert it.criteria["relative"] == pytest.approx(1e-12 / 1e-11)
    assert it.residuals["relative"] < it.criteria["relative"]


def test_cut_backs_and_a_run_that_gives_up(tmp_path):
    events = _feed(_parser("moose_cutback", tmp_path), "moose_cutback", ok=False)
    increments = _of(events, Increment)
    assert [(e.number, e.attempt, e.cutback) for e in increments] == [
        (1, 1, False), (1, 2, True), (1, 3, True)]  # fmt: skip
    diverged = _of(events, Diverged)
    assert [d.final for d in diverged] == [False, False, False, True]
    assert diverged[0].reason == "the residual grew past its divergence limit"
    assert diverged[-1].reason == diverged[0].reason  # Newton's reason, not "can't go on"
    (error,) = [m for m in _of(events, Message) if m.level == "error"]
    assert error.text == "Solve failed and timestep already at or below dtmin, cannot continue!"
    assert "ConstantDT" in error.original and error.line is not None
    # set-up warnings, the first running into MOOSE's header with no blank line
    warnings = [m.text for m in _of(events, Message) if m.level == "warning"]
    assert warnings[0].startswith("GlobalParams/displacements: You are coupling")
    assert warnings[0].endswith("probably a mistake.")
    assert all(w.startswith("Missing coupled variables") for w in warnings[1:])
    assert not _of(events, Converged)
    s = state(events)
    assert s.cutbacks == 2 and s.failed
    assert [d.code for d in diagnose(events)] == []  # three cut-backs make "cutbacks"


def test_a_coupled_solve_gives_each_physics_residual(tmp_path):
    """Each physics' part of Newton's residual, over the same first residual and against
    the same criterion: under the total, never above it; the temperature converges first
    (by the third iteration), the displacements decide."""
    events = _feed(_parser("moose_coupled", tmp_path), "moose_coupled")
    its = _of(events, Iteration)
    assert [e.number for e in its] == [1, 2, 3, 4]
    for e in its:
        assert set(e.residuals) == {"relative", "temperature", "displacement"}
        assert set(e.criteria) == set(e.residuals)
        largest = max(e.residuals["temperature"], e.residuals["displacement"])
        assert largest <= e.residuals["relative"]
        parts = e.residuals["temperature"] ** 2 + e.residuals["displacement"] ** 2
        assert parts**0.5 == pytest.approx(e.residuals["relative"], rel=1e-5)
    third = its[2]  # the temperature has converged, the displacements haven't
    assert third.residuals["temperature"] < third.criteria["temperature"]
    assert third.residuals["displacement"] > 1e3 * third.criteria["displacement"]
    assert its[-1].residuals["displacement"] < its[-1].criteria["displacement"]
    assert _of(events, Converged)
    assert state(events).line().count("relative") == 1  # the status line: the total
    warned = [m for m in _of(events, Message) if m.level == "warning"]
    assert len(warned) == 3 and all("Missing coupled" in m.text for m in warned)


def test_the_log_window_colours_moose_lines():
    from puzzle.solver_logs import classify

    assert classify("*** ERROR ***") == "error"
    assert classify("Solve failed and timestep already at or below dtmin, cannot continue!") \
        == "error"  # fmt: skip
    assert classify("*** Warning ***") == "warning"
    assert classify(" Solve Did NOT Converge!") == "warning"
    assert classify("  Nonlinear solve did not converge due to DIVERGED_DTOL iterations 3") \
        == "warning"  # fmt: skip
    assert classify(" Solve Converged!") == "good"
    assert classify(" 1 Nonlinear |R| = 1.006267e+01") is None


def test_the_adapter_hands_out_the_parser(tmp_path):
    from puzzle.adapters.moose import MooseAdapter

    for f in ("job.i", "moose.json"):
        shutil.copy(DATA / "moose_static" / f, tmp_path / f)
    assert isinstance(MooseAdapter().progress(tmp_path / "run.sh"), MooseProgress)
