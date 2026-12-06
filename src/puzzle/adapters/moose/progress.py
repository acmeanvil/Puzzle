"""MOOSE's progress (ADR 0054, ADR 0111): its stdout as it solves.

- `Nonlinear System:` then `Num DOFs: N`: the equations; `Num Processors: P`.
- `Time Step k, time = t, dt = d`: an increment (k = 0 is the initial state, skipped);
  the same k again after a failed solve is a cut-back (MOOSE halves dt and retries).
  A static step's frictional pseudo-step (`inputfile._executioner`) is one increment
  with no time.
- ` i Nonlinear |R| = r`: Newton's residual, i = 0 the initial one. Reported as
  r / r0 against the looser of `nl_rel_tol` and `nl_abs_tol` / r0, since MOOSE stops
  when either holds (the absolute one decides once the initial residual is tiny).
- `Solve Converged!` / `Solve Did NOT Converge!`, the latter after PETSc's reason
  (`Nonlinear solve did not converge due to DIVERGED_DTOL iterations 3`); then
  `Aborting as solve did not converge` after every failed attempt, so the run's end is
  its exit (and the dtmin error), never that line.
- `*** Warning ***` and `*** ERROR ***` blocks, their text up to a blank line or a
  stack trace; `*** Info ***` blocks are MOOSE's notes on its own choices, left out.

Trackers aren't followed: MOOSE's Exodus file is read once it is complete."""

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
_TIME = re.compile(r"^Time Step\s+(\d+),\s*time\s*=\s*" + _NUM + r"(?:,\s*dt\s*=\s*" + _NUM + ")?")
_RESIDUAL = re.compile(r"^(\d+)\s+Nonlinear \|R\|\s*=\s*" + _NUM)
_REASON = re.compile(r"Nonlinear solve did not converge due to (\w+)")
_DOFS = re.compile(r"^Num DOFs:\s*(\d+)")
_PROCESSORS = re.compile(r"^Num Processors:\s*(\d+)")
_SETTING = r"^\s*{}\s*=\s*" + _NUM
# PETSc's SNES reasons, in words
REASONS = {
    "DIVERGED_DTOL": "the residual grew past its divergence limit",
    "DIVERGED_MAX_IT": "the iteration limit was reached",
    "DIVERGED_LINE_SEARCH": "the line search failed",
    "DIVERGED_FNORM_NAN": "the residual became NaN",
    "DIVERGED_FUNCTION_DOMAIN": "a value left its allowed range",
    "DIVERGED_LINEAR_SOLVE": "the linear solve failed",
    "DIVERGED_FUNCTION_COUNT": "the residual evaluation limit was reached",
}
# a message block's lines that only say where (the input line, the object)
_WHERE = re.compile(r"^(/\S+:\d+(\.\d+)?:|The following occurred in )")


def _setting(text: str, name: str) -> float | None:
    m = re.search(_SETTING.format(re.escape(name)), text, re.MULTILINE)
    return float(m.group(1)) if m else None


class MooseProgress(Parser):
    def __init__(self, input_file: Path, step: int = 1, of: int = 1) -> None:
        super().__init__(step, of)
        from puzzle.adapters.moose.inputfile import JOB

        job = input_file.parent / f"{JOB}.i"
        text = job.read_text(encoding="utf-8", errors="replace") if job.exists() else ""
        info = input_file.parent / "moose.json"
        kind = (json.loads(info.read_text(encoding="utf-8")).get("step", "")
                if info.exists() else "")  # fmt: skip
        self.transient = kind == "transient"
        self.end_time = _setting(text, "end_time") if self.transient else None
        self.rel_tol = _setting(text, "nl_rel_tol") or 1e-8
        self.abs_tol = _setting(text, "nl_abs_tol") or 1e-50
        self.started = False
        self.system = ""  # the header section being read (Nonlinear System, ...)
        self.increment = 0
        self.attempt = 1
        self.iteration = 0
        self.first: float | None = None  # this attempt's initial residual
        self.reason = ""
        self.time: float | None = None
        self.block: tuple[str, list[str], list[str], int] | None = None  # level, text, all, line
        self.failure = ""  # Newton's last reason
        self.error = ""  # MOOSE's last error
        self.ended = False

    def _start(self) -> list[Event]:
        if self.started:
            return []
        self.started = True
        out: list[Event] = [Step(number=self.step, of=self.of,
                                 type="transient" if self.transient else "",
                                 end_time=self.end_time)]  # fmt: skip
        out += [Message(level="info", text=f"Not tracked: {t.name}: MOOSE's results are read "
                        "when the solve ends") for t in self.trackers]  # fmt: skip
        return out

    def _increment(self, number: int, time: float | None, size: float | None) -> list[Event]:
        again = number == self.increment and self.increment > 0
        self.attempt = self.attempt + 1 if again else 1
        self.increment, self.iteration, self.first, self.time = number, 0, None, time
        return [Increment(step=self.step, number=number, attempt=self.attempt, size=size,
                          time=time, end_time=self.end_time, cutback=again)]  # fmt: skip

    def feed(self, line: str) -> list[Event]:
        out = self._start()
        text = line.strip()
        if self.block is not None:
            return out + self._in_block(text)
        if text in ("*** Warning ***", "*** ERROR ***", "*** Info ***"):
            level = {"W": "warning", "E": "error", "I": "info"}[text[4]]
            self.block = (level, [], [text], self.lines)
        elif text.endswith("System:"):
            self.system = text
        elif (m := _DOFS.match(text)) and self.system == "Nonlinear System:":
            out.append(Resource(equations=int(m.group(1))))
        elif m := _PROCESSORS.match(text):
            out.append(Resource(processes=int(m.group(1))))
        elif m := _TIME.match(text):
            k = int(m.group(1))
            if k > 0:
                time = float(m.group(2)) if self.transient else None
                size = float(m.group(3)) if self.transient and m.group(3) else None
                out += self._increment(k, time, size)
        elif m := _RESIDUAL.match(text):
            i, r = int(m.group(1)), float(m.group(2))
            if not self.increment:  # a Steady executioner: one increment, no time
                out += self._increment(1, None, None)
            if i == 0 or self.first is None:
                self.first = r if r > 0 else 1.0
            if i > 0:
                self.iteration = i
                crit = max(self.rel_tol, self.abs_tol / self.first)
                out.append(Iteration(step=self.step, increment=self.increment, number=i,
                                     residuals={"relative": r / self.first},
                                     criteria={"relative": crit}))  # fmt: skip
        elif m := _REASON.search(text):
            self.reason = REASONS.get(m.group(1), m.group(1))
        elif text == "Solve Converged!":
            out.append(Converged(step=self.step, increment=self.increment,
                                 iterations=self.iteration, time=self.time))  # fmt: skip
        elif text == "Solve Did NOT Converge!":
            self.failure = self.reason or "Newton did not converge"
            self.reason = ""
            # MOOSE then says "Aborting as solve did not converge" after every failed
            # attempt, cut back or not: the run gives up only with its dtmin error
            out.append(Diverged(step=self.step, increment=self.increment, reason=self.failure))
        return out

    def _gave_up(self, reason: str) -> list[Event]:
        if self.ended:
            return []
        self.ended = True
        return [Diverged(step=self.step, increment=self.increment, reason=reason, final=True)]

    def _in_block(self, text: str) -> list[Event]:
        level, body, whole, line = self.block  # type: ignore[misc]
        # a warning raised while setting up runs straight into the header that follows
        header = text == "Framework Information:"
        ends = text.startswith("Stack frames:") or (not text and body) or header
        if not ends:
            whole.append(text)
            if text and not _WHERE.match(text):
                body.append(text)
            return []
        self.block = None
        if level == "info" or not body:
            return []
        if level == "error":
            self.error = " ".join(body)
        return [Message(level=level, text=" ".join(body), original="\n".join(whole),
                        line=line)]  # fmt: skip

    def finish(self, ok: bool) -> list[Event]:
        out: list[Event] = []
        if self.block is not None:
            out += self._in_block("")
        if not ok:  # Newton's reason first: MOOSE's own error is then only "can't go on"
            out += self._gave_up(self.failure or self.error or "MOOSE stopped")
        return out
