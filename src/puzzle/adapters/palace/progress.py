"""Palace's progress (ADR 0054, ADR 0111): its stdout as it solves (`Verbose` 2).

- `Running with P MPI processes`; `H1 (p = 2): n, ND (p = 2): m, ...`: the unknowns
  (ND for waves and magnetostatics, H1 for electrostatics); `Estimated peak per-rank
  memory usage is: ... Total 260.7M`.
- `It k/N: ...`: one solve of a sweep: a frequency (`ω/2π = f GHz (..., solve s/S)`,
  counted s of S over every excitation), a time step (`t = x ns`, k = 0 the initial
  state, skipped) or a terminal (`Index = i`, `Current Index = i`). Each is an
  increment; the scans are counted as Elmer's harmonic scans are (time k of N).
- `GMRES solver converged in n iterations (avg. reduction factor: f)` (or PCG's): the
  linear solve, reported as one iteration whose relative residual is f^n, what Palace
  held to the config's `Linear.Tol` (the KSP norms it prints on the way are in another
  norm and don't reach it); `... did NOT converge ...` a failed one.
- An adaptive sweep (`AdaptiveTol`): `Greedy iteration k (n = ...): ..., error = e`, each
  a full solve the reduced model asked for, its error against the tolerance; `Adaptive
  sampling converged with N frequency samples` ends an excitation (after `reached
  "AdaptiveMaxSamples"` it stopped at the cap: a warning).
- An eigenmode solve: SLEPc's `k EPS nconv=c first unconverged value (error) ... (e)`
  against `Eigenmode.Tol`, then `Linear eigensolve converged (n eigenpairs)`; its
  linear solves are the shift-invert's, not counted.
- `--> Warning!` blocks up to a blank line; MFEM's `Verification failed` and `MFEM abort`
  and C++'s `terminate called` as errors.

No trackers: Palace's fields are read once it has finished."""

from __future__ import annotations

import json
import re
from pathlib import Path

from puzzle.progress import (
    Converged,
    Diverged,
    Event,
    Increment,
    Iteration,
    Message,
    Parser,
    Resource,
    Step,
)

_NUM = r"([-+]?\d*\.?\d+(?:[eE][-+]?\d+)?)"
_ANSI = re.compile(r"\x1b\[[0-9;]*m")
_PROCESSES = re.compile(r"^Running with (\d+) MPI process")
_UNKNOWNS = re.compile(r"^(H1|ND) \(p = \d+\): (\d+)")
_MEMORY = re.compile(r"^Estimated peak per-rank memory usage is:.*Total\s+" + _NUM + r"([KMGT])")
_IT = re.compile(r"^It (\d+)/(\d+):\s*(.*)$")
_SOLVE = re.compile(r"solve (\d+)/(\d+)\)")
_TIME = re.compile(r"^t = " + _NUM + " ns")
_LINEAR = re.compile(
    r"^(\w+) solver (converged|did NOT converge) in (\d+) iterations?"
    r"(?: \(avg\. reduction factor: " + _NUM + r"\))?",
    re.I,
)
_GREEDY = re.compile(r"^Greedy iteration (\d+) \(n = \d+\):.*error = " + _NUM)
_EPS = re.compile(r"^(\d+) EPS nconv=(\d+) first unconverged value \(error\) \S+ \(" + _NUM)
_EIGEN_DONE = re.compile(r"^Linear eigensolve converged \((\d+) eigenpairs\).*iterations (\d+)")
_ERROR = re.compile(r"^(Verification failed|MFEM abort|terminate called|Error)\b")
TYPES = {"Eigenmode": "modal", "Driven": "frequency_domain", "Transient": "transient"}
_MB = {"K": 1 / 1024, "M": 1.0, "G": 1024.0, "T": 1024.0**2}


class PalaceProgress(Parser):
    def __init__(self, input_file: Path, step: int = 1, of: int = 1) -> None:
        super().__init__(step, of)
        path = input_file.parent / "config.json"
        config = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        solver = config.get("Solver", {})
        self.problem = config.get("Problem", {}).get("Type", "")
        self.linear_tol = float(solver.get("Linear", {}).get("Tol", 1e-6))
        driven = solver.get("Driven", {})
        self.adaptive = float(driven.get("AdaptiveTol", 0.0) or 0.0)
        self.eigen_tol = float(solver.get("Eigenmode", {}).get("Tol", 1e-6))
        transient = solver.get("Transient", {})
        self.end_time = (float(transient["MaxTime"]) * 1e-9
                         if self.problem == "Transient" and "MaxTime" in transient
                         else None)  # fmt: skip
        self.started = False
        self.increment = 0
        self.time: float | None = None
        self.block: tuple[str, list[str], int] | None = None  # level, text, line
        self.failure = ""
        self.ended = False

    def _start(self) -> list[Event]:
        if self.started:
            return []
        self.started = True
        kind = TYPES.get(self.problem, "")
        out: list[Event] = [Step(number=self.step, of=self.of, type=kind,
                                 end_time=self.end_time)]  # fmt: skip
        out += [Message(level="info", text=f"Not tracked: {t.name}: Palace's results are read "
                        "when the solve ends") for t in self.trackers]  # fmt: skip
        return out

    def _increment(self, number: int, time: float | None, size: float | None = None,
                   end_time: float | None = None) -> list[Event]:  # fmt: skip
        self.increment, self.time = number, time
        return [Increment(step=self.step, number=number, time=time, size=size,
                          end_time=end_time)]  # fmt: skip

    def _counts(self) -> bool:
        """Whether a linear solve is an increment's own: not the eigen solver's
        shift-invert, nor an adaptive sweep's (its greedy iterations are counted)."""
        return self.problem != "Eigenmode" and not self.adaptive and self.increment > 0

    def feed(self, line: str) -> list[Event]:
        out = self._start()
        text = _ANSI.sub("", line).strip()
        if self.block is not None:
            return out + self._in_block(text)
        if text.startswith("--> Warning!"):
            self.block = ("warning", [], self.lines)
        elif _ERROR.match(text):
            self.block = ("error", [text], self.lines)
        elif m := _PROCESSES.match(text):
            out.append(Resource(processes=int(m.group(1))))
        elif _UNKNOWNS.match(text):
            space = "H1" if self.problem == "Electrostatic" else "ND"
            found = dict(re.findall(r"(H1|ND) \(p = \d+\): (\d+)", text))
            if space in found:
                out.append(Resource(equations=int(found[space])))
        elif m := _MEMORY.match(text):
            out.append(Resource(memory_mb=float(m.group(1)) * _MB[m.group(2)]))
        elif m := _IT.match(text):
            out += self._it(int(m.group(1)), int(m.group(2)), m.group(3))
        elif m := _LINEAR.match(text):
            factor = float(m.group(4)) if m.group(4) else None
            out += self._linear(m.group(2).lower() == "converged", int(m.group(3)), factor)
        elif m := _GREEDY.match(text):
            k, error = int(m.group(1)), float(m.group(2))
            out += self._increment(self.increment + 1, None)
            out.append(Iteration(step=self.step, increment=self.increment, number=k,
                                 residuals={"sweep error": error},
                                 criteria={"sweep error": self.adaptive}))  # fmt: skip
        elif 'reached "AdaptiveMaxSamples"' in text:
            out.append(Message(level="warning", text="the adaptive sweep reached its sample "
                               "limit before its tolerance", original=text,
                               line=self.lines))  # fmt: skip
        elif text.startswith("Adaptive sampling") and "frequency samples" in text:
            out.append(Converged(step=self.step, increment=max(self.increment, 1)))
        elif m := _EPS.match(text):
            if not self.increment:
                out += self._increment(1, None)
            out.append(Iteration(step=self.step, increment=1, number=int(m.group(1)),
                                 residuals={"eigen error": float(m.group(3))},
                                 criteria={"eigen error": self.eigen_tol}))  # fmt: skip
        elif m := _EIGEN_DONE.match(text):
            out.append(Converged(step=self.step, increment=max(self.increment, 1),
                                 iterations=int(m.group(2))))  # fmt: skip
        return out

    def _it(self, k: int, n: int, rest: str) -> list[Event]:
        if self.problem == "Transient":
            if k == 0:
                return []
            m = _TIME.match(rest)
            t = float(m.group(1)) * 1e-9 if m else None
            size = t - self.time if t is not None and self.time is not None else None
            return self._increment(k, t, size, self.end_time)
        if m := _SOLVE.search(rest):  # a frequency, counted over every excitation
            k, n = int(m.group(1)), int(m.group(2))
        return self._increment(k, float(k), end_time=float(n))

    def _linear(self, ok: bool, iterations: int, factor: float | None) -> list[Event]:
        if not self._counts():
            return []
        out: list[Event] = []
        if factor is not None and iterations > 0:
            out.append(Iteration(step=self.step, increment=self.increment, number=iterations,
                                 type="linear", residuals={"linear": factor**iterations},
                                 criteria={"linear": self.linear_tol}))  # fmt: skip
        if ok:
            out.append(Converged(step=self.step, increment=self.increment,
                                 iterations=iterations, time=self.time))  # fmt: skip
        else:
            self.failure = f"the linear solve did not converge in {iterations} iterations"
            out.append(Diverged(step=self.step, increment=self.increment, reason=self.failure))
        return out

    def _in_block(self, text: str) -> list[Event]:
        level, body, line = self.block  # type: ignore[misc]
        if text:
            body.append(text)
            return []
        self.block = None
        if not body:
            return []
        if level == "error":
            self.failure = " ".join(body)
        return [Message(level=level, text=" ".join(body), original="\n".join(body), line=line)]

    def finish(self, ok: bool) -> list[Event]:
        out: list[Event] = []
        if self.block is not None:
            out += self._in_block("")
        if not ok and not self.ended:
            self.ended = True
            out.append(Diverged(step=self.step, increment=self.increment,
                                reason=self.failure or "Palace stopped", final=True))  # fmt: skip
        return out
