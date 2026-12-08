"""Solve progress on Palace (ADR 0054, ADR 0111): the parser on recorded runs, each a
benchmark's own (config.json and solver.log):

- palace_eigenmode: test_palace.py's closed cavity (six modes, Tol 1e-8).
- palace_driven: test_palace_wave_ports.py's dielectric slab, 41 frequencies, both
  ports excited (82 solves).
- palace_adaptive: the same sweep by Palace's adaptive fast sweep (AdaptiveTol 1e-6).
- palace_transient: test_palace_ports.py's pulse (300 steps of 2 ps).
- palace_electrostatic: the capacitor's one terminal.
- palace_magnetostatic: test_palace_inductance.py's shorted lines (two currents)."""

from __future__ import annotations

import gzip
import shutil
from pathlib import Path

import pytest

from puzzle.adapters.palace.progress import PalaceProgress
from puzzle.progress import (
    Converged,
    Diverged,
    Increment,
    Iteration,
    Message,
    Resource,
    Step,
    state,
)

DATA = Path(__file__).parent / "data" / "progress"


def _feed(name: str, tmp_path, ok: bool = True, lines: list[str] | None = None) -> list:
    shutil.copy(DATA / name / "config.json", tmp_path / "config.json")
    parser = PalaceProgress(tmp_path / "run.sh")
    events = []
    if lines is None:
        with gzip.open(DATA / name / "solver.log.gz", "rt", encoding="utf-8",
                       errors="replace") as f:  # fmt: skip
            lines = [line.rstrip("\n") for line in f]
    for line in lines:
        events += parser.safe_feed(line)
    return events + parser.finish(ok)


def _of(events, cls):
    return [e for e in events if isinstance(e, cls)]


def test_a_frequency_sweep_counts_every_solve_over_its_excitations(tmp_path):
    events = _feed("palace_driven", tmp_path)
    (step,) = _of(events, Step)
    assert step.type == "frequency_domain"
    increments = _of(events, Increment)
    assert [e.number for e in increments] == list(range(1, 83))
    assert all(e.end_time == 82.0 for e in increments)
    its = _of(events, Iteration)
    assert len(its) == 82 and all(i.type == "linear" for i in its)
    # f^n: Palace's own reduction, each just inside the config's Tol 1e-8
    assert all(i.residuals["linear"] < i.criteria["linear"] == 1e-8 for i in its)
    assert its[0].residuals["linear"] == pytest.approx(4.456e-01**24, rel=1e-3)
    assert len(_of(events, Converged)) == 82
    s = state(events)
    assert s.fraction() == 1.0 and s.equations == 29200  # ND's unknowns
    assert s.memory_mb == pytest.approx(260.7)
    assert any(r.processes == 1 for r in _of(events, Resource))
    assert not _of(events, Diverged)


def test_a_pulse_counts_its_time_steps(tmp_path):
    events = _feed("palace_transient", tmp_path)
    (step,) = _of(events, Step)
    assert step.type == "transient" and step.end_time == pytest.approx(6e-10)
    increments = _of(events, Increment)
    assert len(increments) == 300  # It 0, the initial state, left out
    assert increments[0].time == pytest.approx(2e-12) and increments[-1].time == pytest.approx(
        6e-10
    )
    assert increments[1].size == pytest.approx(2e-12)
    assert len(_of(events, Converged)) == 300
    (warning,) = _of(events, Message)
    assert warning.level == "warning" and "no associated boundary element" in warning.text


def test_an_adaptive_sweep_follows_its_greedy_errors(tmp_path):
    events = _feed("palace_adaptive", tmp_path)
    its = _of(events, Iteration)
    assert its and all("sweep error" in i.residuals for i in its)
    assert its[0].residuals["sweep error"] == pytest.approx(3.607e-01)
    assert its[0].criteria["sweep error"] == 1e-6
    assert len(_of(events, Converged)) == 2  # one reduced model per excitation
    assert not [i for i in its if i.type == "linear"]  # its solves are the greedy ones


def test_an_eigen_solve_follows_slepc(tmp_path):
    events = _feed("palace_eigenmode", tmp_path)
    (step,) = _of(events, Step)
    assert step.type == "modal"
    its = _of(events, Iteration)
    assert [i.number for i in its] == [1, 2, 3]
    assert its[0].residuals["eigen error"] == pytest.approx(3.26355088e-04)
    assert its[0].criteria["eigen error"] == 1e-8
    (done,) = _of(events, Converged)
    assert done.iterations == 3
    assert state(events).equations == 11172


def test_terminals_are_counted_one_solve_each(tmp_path):
    events = _feed("palace_magnetostatic", tmp_path)
    assert [(e.number, e.end_time) for e in _of(events, Increment)] == [(1, 2.0), (2, 2.0)]
    assert [c.iterations for c in _of(events, Converged)] == [15, 13]
    assert state(events).equations == 19038
    events = _feed("palace_electrostatic", tmp_path)
    assert state(events).equations == 5039  # H1's: the potential
    texts = [m.text for m in _of(events, Message)]
    assert any("does not account for material permeability" in t for t in texts)


def test_a_failed_solve_says_why(tmp_path):
    lines = ["Running with 1 MPI process", "It 1/1: Current Index = 1 (elapsed time = 1 s)",
             "PCG solver did NOT converge in 1000 iterations (avg. reduction factor: 9.9e-01)",
             "", "Verification failed: (x) is false:", " --> mesh attributes overlap",
             ""]  # fmt: skip
    events = _feed("palace_magnetostatic", tmp_path, ok=False, lines=lines)
    (first, last) = _of(events, Diverged)
    assert "did not converge in 1000" in first.reason and not first.final
    assert last.final and "mesh attributes overlap" in last.reason
    assert [m.level for m in _of(events, Message)] == ["error"]


def test_palace_log_lines_are_classed():
    from puzzle.solver_logs import classify

    assert classify(" Updating solution error estimates") is None
    assert classify("  1 EPS nconv=2 first unconverged value (error) 0.01 (3.2e-04)") is None
    assert classify("Greedy iteration 1 (n = 4): ω* = 1.07e+01 GHz, error = 3.6e-01") is None
    assert classify("--> Warning!") == "warning"
    assert classify("Verification failed: (x) is false:") == "error"
    assert classify("GMRES solver converged in 12 iterations") == "good"
