"""Convergence feasibility assessment for CalculiX static non-linear solves (ADR 0054).

Reads a run's progress events and, when available, the files left in its run folder
(``job.inp``, partial or full ``job.frd``, ``job.dat``, and ``solver.log``) to answer:

- Did the run converge cleanly, or onto a suspect/wrong state?
- If it failed, does the evidence point to a numerical/local issue (likely fixable),
  a physical or constraint limit (likely no static solution as posed), or is it too
  early / too ambiguous to tell?

Design rules (see ``docs/convergence-evidence.md``, especially Corrections after review):
- Few thresholds, each with a physical reason and scale-invariant (movements are always
  compared against the mesh bounding-box diagonal, never absolute metres).
- A failed run with fixed increments and zero cut-backs never proves a solution exists:
  automatic stepping was never tried -> ``cant_tell_yet``.
- Stiffness collapse is strong evidence of a load limit only after the solver has tried
  cutting back and failed. A running solve is never told to stop on low stiffness alone.
- A stalled load fraction with healthy overall stiffness and a pinned residual node points
  to local element distortion, not a global load limit.
- All file reads are defensive and bounded: missing, cut-off or very large files give less
  evidence, never an exception or a long wait.
"""

from __future__ import annotations

import contextlib
import math
import re
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from puzzle.fortran import fortran_float
from puzzle.progress import (
    Converged,
    Diverged,
    Event,
    Increment,
    Iteration,
    Message,
    Stage,
    Step,
    state,
)

# --- Physical thresholds (all dimensionless) --------------------------------------------

# Secant stiffness ratio (du/dt)_first / (du/dt)_last below 0.5% (>200x softening) AFTER
# cut-backs and failure means structural tangent stiffness has vanished (plastic hinge,
# snap-through limit point, or Coulomb slip plateau). Realistic metal strain hardening
# has H/E ~ 0.01-0.05; even weak hardening that converges can dip below this while
# running, which is why this rule applies only to failed runs after cut-backs.
STIFFNESS_COLLAPSE = 0.005

# Independent cross-check from partial .frd global max displacement: a slightly looser
# 2% bound because global max ||u|| includes elastic regions outside a local plastic hinge.
FRD_STIFFNESS_COLLAPSE = 0.02

# Global stiffness above 5% of initial shows the structure as a whole is still carrying
# load elastically/smoothly rather than approaching a global collapse limit.
HEALTHY_GLOBAL_STIFFNESS = 0.05

# Fallback when .frd is unavailable: log-only stiffness ratio well above STIFFNESS_COLLAPSE
# (4x margin) so a single folding node's local increment doesn't get confused with collapse.
HEALTHY_LOG_STIFFNESS = 0.02

# Fraction of iterations in the final failed attempt whose largest residual (or correction)
# sits on the exact same node. >=80% pinning indicates a local corner/element defect.
PINNED_NODE_FRACTION = 0.80

# Minimum iterations in the final failed attempt before trusting node-pinning statistics.
MIN_PINNED_ITERS = 3

# Displacement increment / model diagonal above 1000 on increment 1 (t = 0) indicates a
# singular rigid-body mechanism (pivot ~1e-12 to 1e-6), well above a slender flexible
# beam's linear tangent predictor (~10-50x diagonal).
RIGID_BLOWUP_RATIO = 1000.0

# Total converged displacement / model diagonal above 10 flags non-physical rigid-body
# drift on a finished solve; even a 180-degree curling elastica stays near ~1-2x diagonal.
CONVERGED_DRIFT_RATIO = 10.0

# On a finished elastic NLGEOM solve (no plasticity), a >50x drop in secant stiffness
# (ratio < 0.02) paired with a >10x single-increment displacement jump signals Newton
# likely leaped across a snap-through limit point onto a far branch.
BRANCH_JUMP_STIFFNESS = 0.02
BRANCH_JUMP_DISP_RATIO = 10.0

# Minimum displacement / model diagonal before flagging zero active contact elements on
# a multi-increment solve (tiny motion where a bumper gap stayed open is benign).
CONTACT_MOTION_RATIO = 0.01

# Load ceiling: increment shrank below 2% of its initial size while the last 3 converged
# increments gained less than 1.5% of the step period.
CEILING_SHRINK_RATIO = 0.02
CEILING_LOAD_GAIN = 0.015

# Cross-sectional PEEQ yield fraction >= 85% across a slab reinforces plastic-hinge collapse.
PLASTIC_HINGE_FRACTION = 0.85

# Study-limit defaults (CalculiX *CONTROLS and Puzzle's own): a limit is only named when it is
# set tighter than these by the margins below.
DEFAULT_CUTBACKS = 5  # I_A
DEFAULT_DIVERGENCE_AFTER = 4  # I_0
DEFAULT_MAX_ITERATIONS = 16  # I_C
DEFAULT_TOLERANCE = (0.005, 0.01)  # R_n, C_n
# Puzzle's default smallest increment is 1e-4 of the largest. With a cut-back factor of 0.25 a
# value 10x that still allows ~5 cut-backs from the largest increment, so only a larger one
# can end a run before the cut-back limit does.
MIN_INCREMENT_MARGIN = 10.0
TOLERANCE_MARGIN = 10.0  # a criterion one decade tighter than default is already unusual

# Slender compression estimate for finished solves. Imperfections are amplified by
# 1/(1 - P/Pcr), 5x at 0.8. Euler's formula governs only for slender members: below
# L/r of 20 the member yields or crushes first. A bar is a body at least 3 section
# extents long.
BUCKLING_NEAR = 0.8
BUCKLING_MIN_SLENDERNESS = 20.0
BAR_MIN_LENGTH_TO_SECTION = 3.0
# Reactions at interior points of the length (laterally held, or distributed loads) above
# this share of all nodal forces make a single-span column estimate meaningless.
INTERIOR_FORCE_SHARE = 0.10

# Defensive size caps for files in a run folder so large/corrupt runs never hang.
MAX_INP_BYTES = 120_000_000
MAX_FRD_BYTES = 120_000_000
MAX_LOG_BYTES = 60_000_000
MAX_DAT_BYTES = 20_000_000

# Verdicts returned by assess()
VERDICT_CONVERGED = "converged"
VERDICT_SUSPECT = "converged_suspect"
VERDICT_FIXABLE = "likely_fixable"
VERDICT_NO_SOLUTION = "likely_no_solution"
VERDICT_CANT_TELL = "cant_tell_yet"
VERDICT_NOT_ASSESSED = "not_assessed"


def _sig(x: float, digits: int = 4) -> float:
    """Round a positive or negative float to significant digits without zeroing tiny values."""
    if not math.isfinite(x) or x == 0.0:
        return 0.0
    return float(f"{x:.{digits}g}")


@dataclass(frozen=True)
class EvidenceItem:
    name: str
    value: float | int | bool | str
    unit: str = ""
    compared_with: str = ""
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"name": self.name, "value": self.value}
        if self.unit:
            out["unit"] = self.unit
        if self.compared_with:
            out["compared_with"] = self.compared_with
        if self.note:
            out["note"] = self.note
        return out


@dataclass(frozen=True)
class Assessment:
    verdict: str
    confidence: str | None  # "high", "medium", "low", or None for not_assessed
    cause: str
    summary: str
    evidence: list[EvidenceItem] = field(default_factory=list)
    against: list[str] = field(default_factory=list)
    next_step: dict[str, str] = field(default_factory=lambda: {"code": "none", "action": ""})

    def to_dict(self) -> dict[str, Any]:
        return {
            "verdict": self.verdict,
            "confidence": self.confidence,
            "cause": self.cause,
            "summary": self.summary,
            "evidence": [e.to_dict() for e in self.evidence],
            "against": list(self.against),
            "next_step": dict(self.next_step),
        }


# --- Defensive file readers -------------------------------------------------------------

_NUM = r"([-+]?\d*\.?\d+(?:[eE][-+]?\d+)?)"
_RE_STEP = re.compile(r"^\s*STEP\s+(\d+)\s*$")
_RE_INC = re.compile(r"^\s*increment\s+(\d+)\s+attempt\s+(\d+)")
_RE_SIZE = re.compile(r"^\s*increment size\s*=\s*" + _NUM)
_RE_TIME = re.compile(r"^\s*actual step time\s*=\s*" + _NUM)
_RE_ITER = re.compile(r"^\s*iteration\s+(\d+)\s*$")
_RE_CONTACT = re.compile(r"Number of contact spring elements\s*=\s*(\d+)")
_RE_RESID = re.compile(
    r"^\s*largest residual (?:force|flux)\s*=\s*"
    + _NUM
    + r"(?:\s+in node\s+(\d+)\s+and dof\s+(\d+))?"
)
_RE_INCR = re.compile(r"^\s*largest increment of (disp|temp)\w*\s*=\s*" + _NUM)
_RE_CORR = re.compile(
    r"^\s*largest correction to (disp|temp)\w*\s*=\s*"
    + _NUM
    + r"(?:\s+in node\s+(\d+)\s+and dof\s+(\d+))?"
)


@dataclass
class _DeckInfo:
    readable: bool = False
    skipped_reason: str = ""
    has_contact: bool | None = None
    has_friction: bool = False
    has_plasticity: bool = False
    has_hyperelasticity: bool = False
    has_nlgeom: bool = False
    has_fixed_increments: bool = False
    has_weak_springs: bool = False
    has_tet10: bool = False
    model_size: float | None = None
    coords: dict[int, tuple[float, float, float]] | None = None
    step_tags: list[int] = field(default_factory=list)  # Puzzle's step per CalculiX *STEP
    limits: dict[int, _Limits] = field(default_factory=dict)  # by Puzzle step number

    def ccx_index(self, step: int) -> int:
        """CalculiX's own number (1-based) of Puzzle's step; helper steps are tagged 0."""
        if step in self.step_tags:
            return self.step_tags.index(step) + 1
        return step


@dataclass
class _Limits:
    """What lets a step stop itself, as written (None: not set, the default holds)."""

    first: float | None = None
    period: float = 1.0
    min_inc: float | None = None
    max_inc: float | None = None
    fixed: bool = False
    cutbacks: int | None = None
    divergence_after: int | None = None
    max_iterations: int | None = None
    tol_force: float | None = None
    tol_corr: float | None = None


def _floats(line: str) -> list[float]:
    out: list[float] = []
    for part in line.split(","):
        try:
            out.append(float(part))
        except ValueError:
            out.append(math.nan)
    return out


def _read_deck(folder: Path | None, *, need_coords: bool = False) -> _DeckInfo:
    """Stream ``job.inp`` once for model flags and bounding-box diagonal."""
    info = _DeckInfo()
    if folder is None:
        return info
    path = folder / "job.inp"
    try:
        if not path.is_file():
            return info
        size = path.stat().st_size
        if size == 0:
            info.skipped_reason = "job.inp is empty"
            return info
        if size > MAX_INP_BYTES:
            info.skipped_reason = f"job.inp ({size / 1e6:.0f} MB) exceeds quick-read limit"
            return info
    except OSError:
        return info

    has_contact = False
    in_node = False
    xmin = ymin = zmin = math.inf
    xmax = ymax = zmax = -math.inf
    n_nodes = 0
    coords: dict[int, tuple[float, float, float]] | None = {} if need_coords else None
    max_stored_coords = 200_000
    tag: int | None = None
    ordinal = 0
    expect = ""  # the data line a card is waiting for
    lim = _Limits()
    cur_step = 0
    cut_state = _Limits()  # *CONTROLS persist from step to step

    try:
        with path.open("r", encoding="utf-8", errors="replace") as f:
            for raw in f:
                s = raw.strip()
                if s.startswith("** puzzle step"):
                    with contextlib.suppress(ValueError):
                        tag = int(s.split()[-1])
                    continue
                if not s or s.startswith("**"):
                    continue
                if expect and not s.startswith("*"):
                    vals = _floats(s)
                    if expect == "static" and len(vals) >= 2:
                        lim.first, lim.period = vals[0], vals[1] or 1.0
                        lim.min_inc = vals[2] if len(vals) > 2 and vals[2] == vals[2] else None
                        lim.max_inc = vals[3] if len(vals) > 3 and vals[3] == vals[3] else None
                    elif expect == "time" and len(vals) >= 8:
                        cut_state.divergence_after = int(vals[0])
                        cut_state.max_iterations = int(vals[3])
                        cut_state.cutbacks = int(vals[7])
                    elif expect == "field" and len(vals) >= 2:
                        cut_state.tol_force, cut_state.tol_corr = vals[0], vals[1]
                    expect = ""
                    continue
                if s.startswith("*"):
                    up = s.upper()
                    expect = ""
                    compact = up.replace(" ", "")
                    if up.startswith("*STEP"):
                        ordinal += 1
                        cur_step = tag if tag is not None else ordinal
                        info.step_tags.append(cur_step)
                        tag = None
                        lim = _Limits()
                    elif up.startswith("*STATIC"):
                        lim.fixed = "DIRECT" in up
                        expect = "static"
                    elif compact.startswith("*CONTROLS,PARAMETERS=TIMEINCREMENTATION"):
                        expect = "time"
                    elif compact.startswith("*CONTROLS,PARAMETERS=FIELD"):
                        expect = "field"
                    elif compact.startswith("*ENDSTEP") and cur_step:
                        lim.cutbacks = cut_state.cutbacks
                        lim.divergence_after = cut_state.divergence_after
                        lim.max_iterations = cut_state.max_iterations
                        lim.tol_force, lim.tol_corr = cut_state.tol_force, cut_state.tol_corr
                        info.limits[cur_step] = lim
                    in_node = up.startswith("*NODE") and not up.startswith("*NODE ")
                    if "*CONTACT PAIR" in up or "GAPUNI" in up:
                        has_contact = True
                    if "*FRICTION" in up:
                        info.has_friction = True
                    if "*PLASTIC" in up:
                        info.has_plasticity = True
                    if "*HYPERELASTIC" in up:
                        info.has_hyperelasticity = True
                    if "NLGEOM" in up and "NLGEOM=NO" not in up:
                        info.has_nlgeom = True
                    if up.startswith("*STATIC") and "DIRECT" in up:
                        info.has_fixed_increments = True
                    if "N_SPRING_GROUND" in up:
                        info.has_weak_springs = True
                    if up.startswith("*ELEMENT") and "C3D10" in up:
                        info.has_tet10 = True
                    continue
                if in_node:
                    parts = s.split(",")
                    if len(parts) >= 4:
                        try:
                            nid = int(parts[0])
                            x, y, z = float(parts[1]), float(parts[2]), float(parts[3])
                        except ValueError:
                            continue
                        n_nodes += 1
                        if x < xmin:
                            xmin = x
                        if x > xmax:
                            xmax = x
                        if y < ymin:
                            ymin = y
                        if y > ymax:
                            ymax = y
                        if z < zmin:
                            zmin = z
                        if z > zmax:
                            zmax = z
                        if coords is not None and len(coords) < max_stored_coords:
                            coords[nid] = (x, y, z)
    except OSError:
        info.skipped_reason = "job.inp could not be read"
        return info

    info.readable = True
    info.has_contact = has_contact
    if n_nodes >= 2 and math.isfinite(xmin):
        diag = math.sqrt((xmax - xmin) ** 2 + (ymax - ymin) ** 2 + (zmax - zmin) ** 2)
        if diag > 0:
            info.model_size = diag
    if coords is not None and len(coords) == n_nodes:
        info.coords = coords
    return info


@dataclass
class _FrdInfo:
    readable: bool = False
    skipped_reason: str = ""
    converged_blocks: int = 0
    u_max_first: float | None = None
    u_max_last: float | None = None
    frd_stiffness_ratio: float | None = None
    max_peeq: float | None = None
    max_slice_yielded: float | None = None


def _parse_frd_floats(text: str, count: int) -> list[float] | None:
    text = text.rstrip("\r\n")
    out: list[float] = []
    for j in range(0, min(len(text), count * 12), 12):
        chunk = text[j : j + 12].strip()
        if not chunk:
            break
        try:
            out.append(fortran_float(chunk))
        except ValueError:
            return None
    return out if len(out) >= count else None


def _frd_step_number(line: str) -> int:
    try:
        return int(line[48:60])
    except ValueError:
        parts = line.split()
        if len(parts) > 3:
            with contextlib.suppress(ValueError):
                return int(parts[3])
    return 0


def _frd_time_value(line: str) -> float | None:
    try:
        return float(line[12:24])
    except ValueError:
        parts = line.split()
        if len(parts) > 2:
            with contextlib.suppress(ValueError):
                return float(parts[2])
    return None


def _read_frd_summary(
    folder: Path | None,
    *,
    target_step: int,
    converged_count: int,
    finished: bool,
    coords: dict[int, tuple[float, float, float]] | None = None,
) -> _FrdInfo:
    """Streaming, defensive reader of ``job.frd`` for DISP and PE blocks only.

    Skips unrelated fields (STRESS, TOSTRAIN, CONTACT, ...) without parsing their floats,
    ignores a truncated final block at EOF, and on failed runs keeps only the first
    ``converged_count`` blocks of ``target_step`` (dropping CalculiX's unconverged dump).
    """
    info = _FrdInfo()
    if folder is None:
        return info
    path = folder / "job.frd"
    try:
        if not path.is_file():
            return info
        size = path.stat().st_size
        if size == 0:
            info.skipped_reason = "job.frd is empty"
            return info
        if size > MAX_FRD_BYTES:
            info.skipped_reason = f"job.frd ({size / 1e6:.0f} MB) exceeds quick-read limit"
            return info
    except OSError:
        return info

    # Per step index: list of (time_val, u_max) and list of (time_val, pe_ids, pe_vals)
    disp_by_step: dict[int, list[tuple[float, float]]] = {}
    pe_by_step: dict[int, list[tuple[float, list[int], list[float]]]] = {}
    cur_step = 0
    truncated = False

    try:
        with path.open("r", encoding="utf-8", errors="replace") as f:
            while True:
                line = f.readline()
                if not line:
                    break
                head = line[:10].strip()
                if head == "1PSTEP":
                    cur_step = _frd_step_number(line)
                elif head.startswith("100CL"):
                    tval = _frd_time_value(line)
                    header = f.readline()
                    if not header:
                        truncated = True
                        break
                    hparts = header.split()
                    bname = hparts[1] if len(hparts) > 1 else ""
                    if bname not in ("DISP", "PE"):
                        # Fast skip to -3 without parsing numbers
                        closed = False
                        for sub in f:
                            if sub.startswith(" -3"):
                                closed = True
                                break
                        if not closed:
                            truncated = True
                            break
                        continue
                    want_disp = bname == "DISP"
                    umax = 0.0
                    has_val = False
                    pe_ids: list[int] = []
                    pe_vals: list[float] = []
                    closed = False
                    for sub in f:
                        if sub.startswith(" -3"):
                            closed = True
                            break
                        if sub.startswith(" -5") or not sub.startswith(" -1"):
                            continue
                        if want_disp:
                            vals = _parse_frd_floats(sub[13:], 3)
                            if vals is not None:
                                m = math.sqrt(vals[0] ** 2 + vals[1] ** 2 + vals[2] ** 2)
                                if m > umax:
                                    umax = m
                                has_val = True
                        else:
                            try:
                                nid = int(sub[3:13])
                            except ValueError:
                                continue
                            vals = _parse_frd_floats(sub[13:], 1)
                            if vals is not None:
                                pe_ids.append(nid)
                                pe_vals.append(vals[0])
                    if not closed:
                        truncated = True
                        break
                    if tval is not None:
                        if want_disp and has_val:
                            disp_by_step.setdefault(cur_step, []).append((tval, umax))
                        elif not want_disp and pe_vals:
                            pe_by_step.setdefault(cur_step, []).append((tval, pe_ids, pe_vals))
    except OSError:
        info.skipped_reason = "job.frd could not be read"
        return info

    if not disp_by_step and not pe_by_step:
        if truncated:
            info.skipped_reason = "job.frd was cut off before completing any block"
        return info

    info.readable = True
    if truncated:
        info.skipped_reason = "job.frd was cut off at the end (earlier blocks were still read)"

    step_idx = target_step if target_step in disp_by_step else max(disp_by_step or pe_by_step)
    u_all = disp_by_step.get(step_idx, [])
    pe_all = pe_by_step.get(step_idx, [])

    if finished:
        u_conv = u_all
        pe_conv = pe_all
    else:
        u_conv = u_all[:converged_count] if converged_count > 0 else []
        pe_conv = pe_all[:converged_count] if converged_count > 0 else []

    info.converged_blocks = len(u_conv)
    if u_conv:
        info.u_max_first = u_conv[0][1]
        info.u_max_last = u_conv[-1][1]
        if len(u_conv) >= 2:
            t0, u0 = u_conv[0]
            t_end, u_end = u_conv[-1]
            # Walk back past any tiny increments that rounded to the same 6-digit .frd time
            t_prev, u_prev = u_conv[-2]
            for cand_t, cand_u in reversed(u_conv[:-1]):
                if t_end - cand_t > 1e-9:
                    t_prev, u_prev = cand_t, cand_u
                    break
            # Handle multi-step cumulative time offset cleanly
            base_t = max(t0 - (u_conv[1][0] - t0), 0.0) if step_idx > 1 else 0.0
            dt0 = t0 - base_t
            dt_end = t_end - t_prev
            if dt0 > 1e-12 and dt_end > 1e-12:
                s_init = u0 / dt0
                s_end = (u_end - u_prev) / dt_end
                if s_init > 0 and s_end > 0:
                    info.frd_stiffness_ratio = s_init / s_end

    if pe_conv:
        _, pe_ids, pe_vals = pe_conv[-1]
        arr = np.asarray(pe_vals, dtype=float)
        if len(arr):
            info.max_peeq = float(arr.max())
            if coords:
                pts_list = []
                y_list = []
                for nid, val in zip(pe_ids, pe_vals, strict=False):
                    pt = coords.get(nid)
                    if pt is not None:
                        pts_list.append(pt)
                        y_list.append(val > 1e-4)
                if len(pts_list) >= 20:
                    pts = np.asarray(pts_list, dtype=float)
                    yielded = np.asarray(y_list, dtype=bool)
                    ext = np.ptp(pts, axis=0)
                    axis = int(np.argmax(ext))
                    lo, hi = float(pts[:, axis].min()), float(pts[:, axis].max())
                    if hi > lo:
                        edges = np.linspace(lo, hi, 13)
                        best = 0.0
                        for a, b in zip(edges[:-1], edges[1:], strict=True):
                            in_slab = (pts[:, axis] >= a - 1e-9) & (pts[:, axis] <= b + 1e-9)
                            if int(in_slab.sum()) >= 6:
                                best = max(best, float(yielded[in_slab].mean()))
                        info.max_slice_yielded = best
    return info


@dataclass
class _IterPoint:
    step: int
    inc: int
    att: int
    number: int
    size: float | None
    time: float | None
    disp_incr: float | None
    resid_node: int | None
    resid_dof: int | None
    corr_node: int | None
    corr_dof: int | None
    contact: int | None
    ratios: dict[str, float] | None = None  # residual / criterion basis, as logged


@dataclass
class _IncPoint:
    step: int
    inc: int
    att: int
    size: float | None
    time: float | None
    converged: bool
    disp_incr: float | None


def _backfill_from_log(folder: Path | None) -> tuple[list[_IterPoint], list[_IncPoint], set[str]]:
    """Fallback parser for ``solver.log`` when old stored events lack new Iteration fields."""
    flags: set[str] = set()
    if folder is None:
        return [], [], flags
    path = folder / "solver.log"
    try:
        if not path.is_file() or path.stat().st_size > MAX_LOG_BYTES:
            return [], [], flags
    except OSError:
        return [], [], flags

    iters: list[_IterPoint] = []
    incs: list[_IncPoint] = []
    step = inc = att = it_num = 0
    inc_size = step_time = None
    last_contact: int | None = None
    cur_disp: float | None = None
    cur_rnode = cur_rdof = cur_cnode = cur_cdof = None
    cur_in_iter = False
    cur_inc_last_disp: float | None = None
    cur_inc_has_iter = False

    def close_inc(conv: bool) -> None:
        nonlocal cur_inc_has_iter, cur_inc_last_disp
        if inc > 0 and cur_inc_has_iter:
            incs.append(_IncPoint(step, inc, att, inc_size, step_time, conv, cur_inc_last_disp))
        cur_inc_has_iter = False
        cur_inc_last_disp = None

    try:
        with path.open("r", encoding="utf-8", errors="replace") as f:
            for raw in f:
                s = raw.strip()
                low = s.lower()
                if "solution seems to diverge" in low:
                    flags.add("fixed_diverge")
                if "nonpositive jacobian" in low:
                    flags.add("nonpositive_jacobian")
                if (m := _RE_STEP.match(raw)) is not None:
                    close_inc(False)
                    step = int(m[1])
                    inc = att = 0
                    inc_size = step_time = None
                    last_contact = None
                    continue
                if (m := _RE_INC.match(raw)) is not None:
                    close_inc(False)
                    inc, att = int(m[1]), int(m[2])
                    inc_size = step_time = None
                    cur_in_iter = False
                    continue
                if (m := _RE_SIZE.match(raw)) is not None:
                    inc_size = float(m[1])
                    continue
                if (m := _RE_TIME.match(raw)) is not None:
                    step_time = float(m[1])
                    continue
                if (m := _RE_ITER.match(raw)) is not None:
                    it_num = int(m[1])
                    cur_disp = None
                    cur_rnode = cur_rdof = cur_cnode = cur_cdof = None
                    cur_in_iter = True
                    cur_inc_has_iter = True
                    continue
                if (m := _RE_CONTACT.search(raw)) is not None:
                    last_contact = int(m[1])
                    continue
                if cur_in_iter:
                    if (m := _RE_RESID.match(raw)) is not None:
                        with contextlib.suppress(ValueError):
                            cur_rnode = int(m[2]) if m[2] else None
                            cur_rdof = int(m[3]) if m[3] else None
                    elif (m := _RE_INCR.match(raw)) is not None and m[1] == "disp":
                        with contextlib.suppress(ValueError):
                            cur_disp = abs(float(m[2]))
                            cur_inc_last_disp = cur_disp
                    elif (m := _RE_CORR.match(raw)) is not None:
                        with contextlib.suppress(ValueError):
                            cur_cnode = int(m[3]) if m[3] else None
                            cur_cdof = int(m[4]) if m[4] else None
                        iters.append(
                            _IterPoint(
                                step,
                                inc,
                                att,
                                it_num,
                                inc_size,
                                step_time,
                                cur_disp,
                                cur_rnode,
                                cur_rdof,
                                cur_cnode,
                                cur_cdof,
                                last_contact,
                            )
                        )
                    elif s == "convergence" or s.startswith("convergence;"):
                        close_inc(True)
                        cur_in_iter = False
    except OSError:
        return [], [], flags
    close_inc(False)
    return iters, incs, flags


# --- Event extraction & metrics ---------------------------------------------------------


def _extract_from_events(events: list[Event]) -> tuple[list[_IterPoint], list[_IncPoint]]:
    """Build per-iteration and per-increment timelines from Puzzle progress events."""
    iters: list[_IterPoint] = []
    incs: list[_IncPoint] = []

    cur_step = 1
    cur_inc = 0
    cur_att = 1
    cur_size: float | None = None
    cur_time: float | None = None
    cur_last_disp: float | None = None
    cur_open = False

    def close(conv: bool) -> None:
        nonlocal cur_open, cur_last_disp
        if cur_open and cur_inc > 0:
            incs.append(
                _IncPoint(cur_step, cur_inc, cur_att, cur_size, cur_time, conv, cur_last_disp)
            )
        cur_open = False
        cur_last_disp = None

    for e in events:
        if isinstance(e, Step):
            close(False)
            cur_step = e.number
            cur_inc = 0
            cur_att = 1
            cur_size = cur_time = None
        elif isinstance(e, Increment):
            close(False)
            cur_step = e.step
            cur_inc = e.number
            cur_att = e.attempt
            cur_size = e.size
            cur_time = e.time
            cur_open = True
            cur_last_disp = None
        elif isinstance(e, Iteration):
            if not cur_open:
                cur_step = e.step
                cur_inc = e.increment
                cur_open = True
            if e.disp_increment is not None:
                cur_last_disp = abs(e.disp_increment)
            iters.append(
                _IterPoint(
                    e.step,
                    e.increment,
                    cur_att,
                    e.number,
                    cur_size,
                    cur_time,
                    abs(e.disp_increment) if e.disp_increment is not None else None,
                    e.residual_node,
                    e.residual_dof,
                    e.correction_node,
                    e.correction_dof,
                    e.contact,
                    dict(e.residuals),
                )
            )
        elif isinstance(e, Converged):
            if cur_open:
                if e.time is not None:
                    cur_time = e.time
                close(True)
    close(False)
    return iters, incs


def _node_pinning(
    items: list[tuple[int | None, int | None]],
) -> tuple[float | None, int | None, int | None, int]:
    """Fraction of iterations pinned to the single most common node (and its DOF)."""
    valid = [(n, d) for n, d in items if n is not None]
    if len(valid) < MIN_PINNED_ITERS:
        return None, None, None, len(valid)
    node_counts = Counter(n for n, _ in valid)
    top_node, top_n = node_counts.most_common(1)[0]
    dofs = Counter(d for n, d in valid if n == top_node and d is not None)
    top_dof = dofs.most_common(1)[0][0] if dofs else None
    return top_n / len(valid), top_node, top_dof, len(valid)


@dataclass
class _Metrics:
    last_step: int = 1
    end_time: float = 1.0
    t_reached: float = 0.0
    converged_increments: int = 0
    cutbacks: int = 0
    total_iterations: int = 0
    stiffness_ratio: float | None = None
    min_stiffness_ratio: float | None = None
    extrapolated_limit_t: float | None = None
    ceiling_stalled: bool = False
    shrink_ratio: float | None = None
    load_gain_last3: float | None = None
    disp_incr_first_conv: float | None = None
    disp_incr_max_any: float | None = None
    disp_blowup_ratio: float | None = None
    disp_jump_ratio: float | None = None
    resid_pin_frac: float | None = None
    resid_pin_node: int | None = None
    resid_pin_dof: int | None = None
    corr_pin_frac: float | None = None
    corr_pin_node: int | None = None
    corr_pin_dof: int | None = None
    contact_el_min: int | None = None
    contact_el_max: int | None = None
    contact_el_changes_last_inc: int = 0
    contact_el_oscillations_last_inc: int = 0
    has_disp_data: bool = False
    n_steps: int = 1
    last_inc_attempts: int = 0
    last_att_size: float | None = None
    last_att_iterations: int = 0
    last_att_ratios: list[dict[str, float]] = field(default_factory=list)

    def at(self) -> str:
        """Where the run stood, naming the step when there are several."""
        where = f"load fraction {self.t_reached:.4g} of {self.end_time:g}"
        if self.n_steps > 1:
            where += f" within step {self.last_step} of {self.n_steps}"
        return where


def _compute_metrics(
    iters: list[_IterPoint],
    incs: list[_IncPoint],
    end_time: float | None,
    step: int | None = None,
    n_steps: int = 1,
) -> _Metrics:
    """Metrics of one step: `step` (the one that failed or ran last) when given, else the
    step of the newest iteration. A step that began but printed no iteration yet must not
    borrow the previous step's numbers."""
    m = _Metrics(end_time=end_time if end_time and end_time > 0 else 1.0, n_steps=n_steps)
    if step is not None:
        m.last_step = step
    if not iters and not incs:
        return m

    last_step = step if step is not None else (iters[-1].step if iters else incs[-1].step)
    m.last_step = last_step
    step_iters = [r for r in iters if r.step == last_step]
    step_incs = [c for c in incs if c.step == last_step]
    conv_incs = [c for c in step_incs if c.converged]

    m.converged_increments = len(conv_incs)
    m.cutbacks = sum(1 for c in step_incs if c.att > 1)
    m.total_iterations = len(step_iters)
    if conv_incs and conv_incs[-1].time is not None:
        m.t_reached = conv_incs[-1].time

    # Secant stiffness ratios from converged increments: du/dt
    rates: list[tuple[float, float]] = []
    for c in conv_incs:
        if c.size and c.size > 0 and c.disp_incr is not None and c.time is not None:
            rates.append((c.time, c.disp_incr / c.size))
    if len(rates) >= 2 and rates[0][1] > 0:
        r0 = rates[0][1]
        if rates[-1][1] > 0:
            m.stiffness_ratio = r0 / rates[-1][1]
        all_ratios = [r0 / r for _, r in rates[1:] if r > 0]
        if all_ratios:
            m.min_stiffness_ratio = min(all_ratios)
    if len(rates) >= 3:
        tail = rates[-min(5, len(rates)) :]
        ts = np.array([r[0] for r in tail], dtype=float)
        ks = np.array([1.0 / max(r[1], 1e-30) for r in tail], dtype=float)
        if np.ptp(ts) > 1e-9 and ks[-1] < ks[0]:
            slope, intercept = np.polyfit(ts, ks, 1)
            if slope < -1e-12:
                t_zero = float(-intercept / slope)
                if ts[-1] <= t_zero <= 5.0 * m.end_time:
                    m.extrapolated_limit_t = t_zero

    # Ceiling stall: increment shrank <2% of initial while last 3 converged increments gained <1.5%
    sizes = [c.size for c in conv_incs if c.size is not None and c.size > 0]
    if sizes:
        m.shrink_ratio = min(sizes) / sizes[0]
    if len(conv_incs) >= 4 and conv_incs[-1].time is not None and conv_incs[-4].time is not None:
        m.load_gain_last3 = (conv_incs[-1].time - conv_incs[-4].time) / m.end_time
    m.ceiling_stalled = bool(
        m.shrink_ratio is not None
        and m.shrink_ratio < CEILING_SHRINK_RATIO
        and m.load_gain_last3 is not None
        and m.load_gain_last3 < CEILING_LOAD_GAIN
    )

    # Displacement increments and jump / blow-up ratios
    all_du = [r.disp_incr for r in step_iters if r.disp_incr is not None]
    m.has_disp_data = bool(all_du)
    if all_du:
        m.disp_incr_max_any = max(all_du)
    first_conv_du = next((c.disp_incr for c in conv_incs if c.disp_incr and c.disp_incr > 0), None)
    m.disp_incr_first_conv = first_conv_du

    if step_iters:
        last_key = (step_iters[-1].step, step_iters[-1].inc, step_iters[-1].att)
        last_att_iters = [r for r in step_iters if (r.step, r.inc, r.att) == last_key]
        last_inc_iters = [r for r in step_iters if r.inc == last_key[1]]
        m.last_inc_attempts = max((r.att for r in last_inc_iters), default=0)
        m.last_att_size = last_att_iters[-1].size if last_att_iters else None
        m.last_att_iterations = len(last_att_iters)
        m.last_att_ratios = [r.ratios for r in last_att_iters if r.ratios]

        last_att_du = max(
            (r.disp_incr for r in last_att_iters if r.disp_incr is not None), default=None
        )
        if first_conv_du and last_att_du is not None:
            m.disp_blowup_ratio = last_att_du / first_conv_du

        # Jump ratio across converged increments (for finished-run branch-jump screening)
        conv_dus = [c.disp_incr for c in conv_incs[1:] if c.disp_incr is not None]
        if first_conv_du and conv_dus:
            m.disp_jump_ratio = max(conv_dus) / first_conv_du

        m.resid_pin_frac, m.resid_pin_node, m.resid_pin_dof, _ = _node_pinning(
            [(r.resid_node, r.resid_dof) for r in last_att_iters]
        )
        m.corr_pin_frac, m.corr_pin_node, m.corr_pin_dof, _ = _node_pinning(
            [(r.corr_node, r.corr_dof) for r in last_att_iters]
        )

        # Contact element counts across whole step and across last increment
        step_c = [r.contact for r in step_iters if r.contact is not None]
        if step_c:
            m.contact_el_min = min(step_c)
            m.contact_el_max = max(step_c)
        inc_c = [r.contact for r in last_inc_iters if r.contact is not None]
        m.contact_el_changes_last_inc = sum(
            1 for a, b in zip(inc_c, inc_c[1:], strict=False) if a != b
        )
        diffs = [b - a for a, b in zip(inc_c, inc_c[1:], strict=False) if b != a]
        m.contact_el_oscillations_last_inc = sum(
            1 for a, b in zip(diffs, diffs[1:], strict=False) if a * b < 0
        )
    return m


# --- Limits the study sets on itself (gap: a setting ended the run) ----------------------


@dataclass(frozen=True)
class _LimitHit:
    setting: str  # the study's name for it
    value: str
    default: str
    why: str  # what in the run shows it was reached, in words


def _merge_limits(deck_lim: _Limits | None, study: Any, step: int) -> _Limits:
    """The deck's limits for the step, with what only the study states filled in."""
    out = deck_lim or _Limits()
    if study is None:
        return out
    try:
        steps = study.solve_steps()
        settings = dict(steps[step - 1].settings) if 1 <= step <= len(steps) else {}
        own = dict(getattr(study, "solver_settings", {}).get("calculix", {}))
    except Exception:  # noqa: BLE001 - an odd study object is less evidence, not an error
        return out

    def num(key: str) -> float | None:
        v = settings.get(key)
        try:
            return float(v)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return None

    if deck_lim is None or not deck_lim.fixed:
        out.fixed = out.fixed or bool(settings.get("fixed_increments"))
    n = num("increments")
    if out.min_inc is None and num("min_increment") is not None:
        out.min_inc, out.period = num("min_increment"), 1.0
        out.max_inc = out.max_inc or (1.0 / n if n else None)
    if out.max_iterations is None and num("max_iterations") is not None:
        out.max_iterations = int(num("max_iterations"))
    if out.tol_force is None and num("tolerance") is not None:
        out.tol_force = out.tol_corr = num("tolerance")
    if out.cutbacks is None and "cutbacks" in own:
        out.cutbacks = int(own["cutbacks"])
    if out.divergence_after is None and "divergence_check_after" in own:
        out.divergence_after = int(own["divergence_check_after"])
    return out


def _worst(r: dict[str, float], crit: dict[str, float]) -> float:
    return max((v / crit[k] for k, v in r.items() if crit.get(k)), default=math.inf)


def _limit_hits(lim: _Limits, m: _Metrics, reason: str) -> list[_LimitHit]:
    """Settings that, going by the run's own numbers, ended it. Each needs both the setting
    tighter than its default and the run showing that limit was the one reached."""
    hits: list[_LimitHit] = []
    low = reason.lower()
    longest = lim.max_inc or lim.first
    if lim.min_inc and longest and lim.period:
        smallest = lim.min_inc / lim.period
        default_min = 1e-4 * longest / lim.period
        if "smaller than minimum" in low and smallest >= MIN_INCREMENT_MARGIN * default_min:
            hits.append(
                _LimitHit(
                    "min_increment",
                    f"{smallest:.3g} of the step",
                    f"{default_min:.3g} (1e-4 of the largest increment)",
                    "the run ended with 'increment size smaller than minimum': the smallest "
                    "increment allowed is too large to leave room for the usual cut-backs",
                )
            )
    if (
        lim.cutbacks is not None
        and lim.cutbacks < DEFAULT_CUTBACKS
        and "too many cutbacks" in low
        and m.last_inc_attempts >= lim.cutbacks
    ):
        hits.append(
            _LimitHit(
                "cutbacks",
                str(lim.cutbacks),
                f"{DEFAULT_CUTBACKS} (CalculiX)",
                f"the last increment was tried {m.last_inc_attempts} times and the run ended "
                "with 'too many cutbacks'",
            )
        )
    ratios = m.last_att_ratios
    crit = {"force": DEFAULT_TOLERANCE[0], "displacement": DEFAULT_TOLERANCE[1]}
    if ratios and m.last_att_iterations:
        first, last = _worst(ratios[0], crit), _worst(ratios[-1], crit)
        if (
            lim.max_iterations is not None
            and lim.max_iterations < DEFAULT_MAX_ITERATIONS
            and m.last_att_iterations >= lim.max_iterations
            and last < first
        ):
            hits.append(
                _LimitHit(
                    "max_iterations",
                    str(lim.max_iterations),
                    f"{DEFAULT_MAX_ITERATIONS} (CalculiX)",
                    f"the last attempt used all {m.last_att_iterations} iterations allowed while "
                    "its residual was still falling",
                )
            )
        if (
            lim.divergence_after is not None
            and lim.divergence_after < DEFAULT_DIVERGENCE_AFTER
            and m.last_inc_attempts > 1
            and m.last_att_iterations <= lim.divergence_after + 2
            and last < first
        ):
            hits.append(
                _LimitHit(
                    "divergence_check_after",
                    str(lim.divergence_after),
                    f"{DEFAULT_DIVERGENCE_AFTER} (CalculiX)",
                    f"the last attempt was cut after {m.last_att_iterations} iteration(s) although "
                    "its residual had fallen since its first",
                )
            )
        tight = [
            (name, v, d)
            for name, v, d in (
                ("force", lim.tol_force, DEFAULT_TOLERANCE[0]),
                ("displacement", lim.tol_corr, DEFAULT_TOLERANCE[1]),
            )
            if v is not None and v <= d / TOLERANCE_MARGIN
        ]
        passed = [r for r in ratios if _worst(r, crit) <= 1.0]
        if tight and passed:
            name, v, d = tight[0]
            hits.append(
                _LimitHit(
                    "tolerance",
                    f"{v:.3g}",
                    f"{d:g} (CalculiX)",
                    "an iteration of the last attempt already met the default criteria "
                    f"(worst ratio {_worst(min(passed, key=lambda r: _worst(r, crit)), crit):.2g} "
                    "of their limits) but not the study's tighter one",
                )
            )
    return hits


def _limit_text(hits: list[_LimitHit]) -> str:
    return "; ".join(f"{h.setting} = {h.value} (default {h.default}): {h.why}" for h in hits)


# --- Slender compression estimate (gap: finished is not the same as stable) ---------------

_NODES_PER_ELEMENT = {"C3D4": 4, "C3D10": 10, "C3D8": 8, "C3D8R": 8, "C3D8I": 8,
                      "C3D20": 20, "C3D20R": 20}  # fmt: skip
_HEX_TETS = ((0, 1, 3, 4), (1, 2, 3, 6), (1, 4, 5, 6), (3, 4, 6, 7), (1, 3, 4, 6))
MAX_ELEMENTS = 1_500_000


@dataclass
class _Geometry:
    nodes: dict[int, tuple[float, float, float]]
    tets: np.ndarray  # (n, 4) node ids, corner nodes
    moduli: set[float]
    held: dict[int, set[int]]  # node -> global dofs (1-3) held
    unsupported: str = ""  # why no estimate


def _read_geometry(path: Path) -> _Geometry | None:
    """Nodes, solid elements (as tetrahedra), E and boundary dofs of ``job.inp``, bounded."""
    try:
        if not path.is_file() or path.stat().st_size > MAX_INP_BYTES:
            return None
    except OSError:
        return None
    nodes: dict[int, tuple[float, float, float]] = {}
    tets: list[tuple[int, int, int, int]] = []
    moduli: set[float] = set()
    nsets: dict[str, list[int]] = {}
    bc_lines: list[str] = []
    mode = ""
    etype = ""
    gen = False
    cur_set = ""
    pending: list[int] = []
    unsupported = ""
    try:
        with path.open("r", encoding="utf-8", errors="replace") as f:
            for raw in f:
                s = raw.strip()
                if not s or s.startswith("**"):
                    continue
                if s.startswith("*"):
                    up = s.upper()
                    pending = []
                    mode = ""
                    if up.startswith("*NODE") and not up.startswith(("*NODE FILE", "*NODE PRINT")):
                        mode = "node"
                    elif up.startswith("*ELEMENT") and "TYPE=" in up:
                        etype = up.split("TYPE=")[1].split(",")[0].strip()
                        mode = "element" if etype in _NODES_PER_ELEMENT else ""
                        if not mode and not etype.startswith(("SPRING", "DASH", "GAP", "MASS")):
                            unsupported = f"element type {etype}"
                    elif up.startswith("*ELASTIC"):
                        mode = "elastic" if "TYPE" not in up else ""
                        if not mode:
                            unsupported = unsupported or "anisotropic material"
                    elif up.startswith("*NSET"):
                        mode = "nset"
                        gen = "GENERATE" in up
                        named = up.split("NSET=")
                        cur_set = named[1].split(",")[0].strip() if len(named) > 1 else ""
                        nsets.setdefault(cur_set, [])
                    elif up.startswith("*BOUNDARY") and "TYPE" not in up:
                        mode = "boundary"
                    elif up.startswith(
                        (
                            "*CONTACT PAIR",
                            "*TIE",
                            "*EQUATION",
                            "*RIGID BODY",
                            "*HYPERELASTIC",
                            "*PLASTIC",
                            "*MPC",
                        )
                    ):
                        unsupported = unsupported or up.split(",")[0].lstrip("*").lower()
                    continue
                if mode == "node":
                    p = s.split(",")
                    if len(p) >= 4:
                        with contextlib.suppress(ValueError):
                            nodes[int(p[0])] = (float(p[1]), float(p[2]), float(p[3]))
                elif mode == "element":
                    words = s.replace(",", " ").split()
                    pending += [int(x) for x in words if x.lstrip("-").isdigit()]
                    n = _NODES_PER_ELEMENT[etype] + 1
                    while len(pending) >= n:
                        rec, pending = pending[:n], pending[n:]
                        if etype in ("C3D4", "C3D10"):
                            tets.append((rec[1], rec[2], rec[3], rec[4]))
                        else:
                            tets.extend(tuple(rec[1 + i] for i in t) for t in _HEX_TETS)
                    if len(tets) > MAX_ELEMENTS:
                        return None
                elif mode == "elastic":
                    with contextlib.suppress(ValueError, IndexError):
                        moduli.add(float(s.split(",")[0]))
                    mode = ""
                elif mode == "nset":
                    ids = [int(x) for x in s.replace(",", " ").split() if x.isdigit()]
                    if gen and len(ids) >= 2:
                        ids = list(range(ids[0], ids[1] + 1, ids[2] if len(ids) > 2 else 1))
                    nsets[cur_set].extend(ids)
                elif mode == "boundary":
                    bc_lines.append(s)
    except OSError:
        return None
    held: dict[int, set[int]] = {}
    for line in bc_lines:
        p = [x.strip() for x in line.split(",")]
        if len(p) < 2 or not p[1].isdigit():
            continue
        target = p[0]
        ids = [int(target)] if target.isdigit() else nsets.get(target.upper(), [])
        lo = int(p[1])
        hi = int(p[2]) if len(p) > 2 and p[2].isdigit() else lo
        for nid in ids:
            held.setdefault(nid, set()).update(d for d in range(lo, hi + 1) if d <= 3)
    if not nodes or not tets:
        return None
    return _Geometry(nodes, np.asarray(tets, dtype=np.int64), moduli, held, unsupported)


def _read_frd_vectors(
    path: Path, ccx_step: int, name: str = "FORC"
) -> dict[int, tuple[float, float, float]] | None:
    """The last block `name` (FORC reactions, DISP displacements) of one step in
    ``job.frd``; None when absent."""
    try:
        if not path.is_file() or path.stat().st_size > MAX_FRD_BYTES:
            return None
    except OSError:
        return None
    last: dict[int, tuple[float, float, float]] | None = None
    cur = 0
    try:
        with path.open("r", encoding="utf-8", errors="replace") as f:
            for line in f:
                head = line[:10].strip()
                if head == "1PSTEP":
                    cur = _frd_step_number(line)
                elif head.startswith("100CL"):
                    header = f.readline().split()
                    wanted = cur == ccx_step and len(header) > 1 and header[1] == name
                    block: dict[int, tuple[float, float, float]] = {}
                    for sub in f:
                        if sub.startswith(" -3"):
                            if wanted:
                                last = block
                            break
                        if wanted and sub.startswith(" -1"):
                            try:
                                nid = int(sub[3:13])
                            except ValueError:
                                continue
                            vals = _parse_frd_floats(sub[13:], 3)
                            if vals is not None:
                                block[nid] = (vals[0], vals[1], vals[2])
    except OSError:
        return None
    return last


@dataclass
class _Stability:
    status: str  # "flagged", "estimated_ok" or "not_checked"
    note: str
    ratio: float | None = None
    axial_load: float | None = None
    critical_load: float | None = None
    slenderness: float | None = None


def _stability_estimate(folder: Path | None, ccx_step: int) -> _Stability:
    """Euler estimate of a straight, slender member under axial compression, from the deck
    and the converged reactions. Only a single-span bar along a global axis is judged; anything
    else is reported as not checked, never guessed."""
    if folder is None:
        return _Stability("not_checked", "no run folder, so the geometry was not read")
    geo = _read_geometry(folder / "job.inp")
    if geo is None:
        return _Stability("not_checked", "the deck's solid mesh could not be read")
    if geo.unsupported:
        return _Stability("not_checked", f"the model has {geo.unsupported}")
    if len(geo.moduli) != 1:
        return _Stability("not_checked", "the material is not a single isotropic elastic one")
    young = next(iter(geo.moduli))
    ids = np.fromiter(geo.nodes.keys(), dtype=np.int64)
    xyz = np.array([geo.nodes[i] for i in ids], dtype=float)
    order = np.argsort(ids)
    ids, xyz = ids[order], xyz[order]
    pos = np.searchsorted(ids, geo.tets)
    if (pos >= len(ids)).any() or (ids[np.minimum(pos, len(ids) - 1)] != geo.tets).any():
        return _Stability("not_checked", "elements refer to nodes the deck does not list")
    p = xyz[pos]  # (n, 4, 3)
    vol = (
        np.abs(
            np.einsum("ni,ni->n", p[:, 1] - p[:, 0], np.cross(p[:, 2] - p[:, 0], p[:, 3] - p[:, 0]))
        )
        / 6.0
    )
    cen = p.mean(axis=1)
    total = float(vol.sum())
    if total <= 0:
        return _Stability("not_checked", "the mesh has no volume")
    mean = (cen * vol[:, None]).sum(axis=0) / total
    d = cen - mean
    cov = (d[:, :, None] * d[:, None, :] * vol[:, None, None]).sum(axis=0) / total
    w, v = np.linalg.eigh(cov)  # ascending: weak, middle, long
    lam3, lam2, lam1 = (max(float(x), 0.0) for x in w)
    if lam3 <= 0 or lam1 <= 0:
        return _Stability("not_checked", "the shape has no measurable section")
    length = math.sqrt(12.0 * lam1)
    extent2 = math.sqrt(12.0 * lam2)
    r_min = math.sqrt(lam3)
    axis = v[:, 2]
    k = int(np.argmax(np.abs(axis)))
    if abs(axis[k]) < 0.98:
        return _Stability("not_checked", "the long axis is not along a global axis")
    if length < BAR_MIN_LENGTH_TO_SECTION * extent2 or length / r_min < BUCKLING_MIN_SLENDERNESS:
        return _Stability(
            "estimated_ok",
            f"the part is not slender (length / least radius of gyration {length / r_min:.3g}, "
            f"below {BUCKLING_MIN_SLENDERNESS:g}), so column buckling cannot govern",
            slenderness=length / r_min,
        )
    # Euler's column assumes a straight member: a curved one (an arch) carries its thrust with
    # bending and fails by snap-through, not by this formula. Slab centroids along the axis
    # must stay within half the least section extent of one line.
    t_all = d @ axis
    lat = np.stack([d @ v[:, 0], d @ v[:, 1]], axis=1)
    edges = np.linspace(t_all.min(), t_all.max(), 9)
    cents = []
    for a_, b_ in zip(edges[:-1], edges[1:], strict=True):
        sel = (t_all >= a_) & (t_all <= b_)
        if vol[sel].sum() > 0:
            cents.append((lat[sel] * vol[sel, None]).sum(axis=0) / vol[sel].sum())
    if cents and float(np.ptp(np.array(cents), axis=0).max()) > 0.5 * math.sqrt(12.0 * lam3):
        return _Stability("not_checked", "the member is curved, so a straight-column estimate "
                          "does not apply")  # fmt: skip
    forces = _read_frd_vectors(folder / "job.frd", ccx_step)
    if not forces:
        return _Stability("not_checked", "no converged reaction forces were found in job.frd")
    s_of = {int(i): float(x) for i, x in zip(ids, xyz[:, k], strict=True)}
    lo, hi = float(xyz[:, k].min()), float(xyz[:, k].max())
    span = hi - lo
    if span <= 0:
        return _Stability("not_checked", "no extent along the axis")
    mag_all = interior = axial_low = axial_high = 0.0
    for nid, f in forces.items():
        pos_s = s_of.get(nid)
        if pos_s is None:
            continue
        mag = math.sqrt(sum(c * c for c in f))
        mag_all += mag
        t = (pos_s - lo) / span
        if 0.1 < t < 0.9:
            interior += mag
        if t < 0.5:
            axial_low += f[k]
        else:
            axial_high += f[k]
    if mag_all <= 0:
        return _Stability("not_checked", "the converged reactions are all zero")
    if interior / mag_all > INTERIOR_FORCE_SHARE:
        return _Stability(
            "not_checked",
            "forces act along the length (lateral support or a distributed load), so a "
            "single-span column estimate does not apply",
        )
    # Free body of either half: reactions on the lower half push it toward +axis, those on
    # the upper half toward -axis, when the part is compressed. Both agree when the reported
    # forces balance; one is zero when loaded nodes carry none, so the larger is taken (a
    # tension never reads as compression, as its two halves are both negative).
    compression = max(axial_low, -axial_high)
    area = total / span
    held = _end_fixity(geo, ids, xyz, k, lo, hi, span)
    eff = held
    if eff is None:
        return _Stability("not_checked", "the end supports could not be classified")
    sigma_cr = math.pi**2 * young * lam3 / (eff * length) ** 2
    ratio = (compression / area) / sigma_cr if compression > 0 else 0.0
    critical = sigma_cr * area
    note = (
        f"slender bar estimate (L/r {length / r_min:.3g}, effective length factor {eff:g}): "
        f"axial compression {max(compression, 0.0):.4g} N against an Euler load of "
        f"{critical:.4g} N"
    )
    if compression <= 0:
        return _Stability("estimated_ok", note + " (no compression)", 0.0, 0.0, critical,
                          length / r_min)  # fmt: skip
    if ratio >= BUCKLING_NEAR:
        # The danger is a static solve that stays on the straight equilibrium past the
        # Euler load. A member already bent well off its line in the direction it would
        # buckle isn't on it: the solve follows the bent equilibrium, and the thrust it
        # carries there (a following pressure's, say) isn't a straight column's.
        weak = v[:, :2] if lam2 < 1.1 * lam3 else v[:, :1]
        moved = _read_frd_vectors(folder / "job.frd", ccx_step, "DISP") or {}
        bent = _bend(ids, (xyz - mean) @ axis, weak, moved)
        if bent > math.sqrt(12.0 * lam3):
            return _Stability(
                "not_checked",
                f"the member has bent {bent:.3g} m off its straight line, more than its own "
                "thickness, so a straight-column estimate does not apply",
            )
    return _Stability(
        "flagged" if ratio >= BUCKLING_NEAR else "estimated_ok",
        note,
        ratio,
        compression,
        critical,
        length / r_min,
    )


def _bend(ids, along, directions, moved: dict[int, tuple[float, float, float]]) -> float:
    """How far sections along a bar move sideways from one another (m), the largest of
    `directions` (columns); 0 when the displacements aren't there."""
    keep = [j for j, i in enumerate(ids) if int(i) in moved]
    if not keep:
        return 0.0
    side = np.array([moved[int(ids[j])] for j in keep]) @ directions
    t = along[keep]
    edges = np.linspace(t.min(), t.max(), 9)
    slabs = [side[(t >= a) & (t <= b)] for a, b in zip(edges[:-1], edges[1:], strict=True)]
    means = np.array([s.mean(axis=0) for s in slabs if len(s)])
    return float(np.ptp(means, axis=0).max())


def _end_fixity(geo: _Geometry, ids, xyz, k: int, lo: float, hi: float, span: float):
    """Effective length factor from the two ends' lateral restraint: fixed-free 2, both ends
    fixed 0.5 (the most favourable, so a clamped column is never alarmed), fixed-guided or
    fixed-pinned 0.7, pinned-pinned 1. None when it cannot be classified."""
    lateral = {d for d in (1, 2, 3)} - {k + 1}
    states = []
    for end in (lo, hi):
        near = [int(i) for i, x in zip(ids, xyz[:, k], strict=True)
                if abs(float(x) - end) <= 0.02 * span]  # fmt: skip
        if not near:
            return None
        n_all = sum(1 for i in near if lateral <= geo.held.get(i, set()))
        n_any = sum(1 for i in near if lateral & geo.held.get(i, set()))
        states.append("fixed" if n_all >= 0.9 * len(near) else "partial" if n_any else "free")
    a, b = sorted(states)
    table = {
        ("free", "free"): None,
        ("fixed", "free"): 2.0,
        ("free", "partial"): 2.0,
        ("fixed", "fixed"): 0.5,
        ("fixed", "partial"): 0.7,
        ("partial", "partial"): 1.0,
    }
    return table.get((a, b))


# --- Scope and status helpers -----------------------------------------------------------


def _infer_calculix(events: list[Event], deck: _DeckInfo) -> bool | None:
    """Return True/False when events or deck identify the solver, else None."""
    if deck.readable:
        return True
    for e in events:
        if isinstance(e, Iteration) and e.criteria:
            keys = set(e.criteria)
            if keys <= {"force", "displacement"} and "force" in keys:
                return True
            if keys <= {"flux", "temperature"}:
                return True
            if "relative" in keys or keys & {"Ux", "p", "velocity", "sweep error", "eigen error"}:
                return False
        if isinstance(e, Message) and e.code in (
            "FACTOR_57",
            "FOAM FATAL IO ERROR",
            "cs_parameters",
        ):
            return False
    return None


def _run_outcome(events: list[Event], log_flags: set[str]) -> str:
    """Return 'failed', 'finished', or 'running_or_stopped'."""
    st = state(events)
    if st.failed or any(isinstance(e, Diverged) and e.final for e in events):
        return "failed"
    if "fixed_diverge" in log_flags or "nonpositive_jacobian" in log_flags:
        return "failed"
    if st.finished:
        return "finished"
    stages = [(e.name, e.state) for e in events if isinstance(e, Stage)]
    if ("read", "end") in stages:
        return "finished"
    solve_started = ("solve", "start") in stages
    solve_ended = ("solve", "end") in stages
    if solve_started and not solve_ended:
        return "running_or_stopped"
    if solve_ended and ("read", "start") not in stages:
        # Solver exited before read stage: failed if any error/diverged message, else stopped
        has_err = any(
            (isinstance(e, Message) and e.level == "error") or isinstance(e, Diverged)
            for e in events
        )
        return "failed" if has_err else "running_or_stopped"
    # Synthetic or log-only events with no Stage records: finished if last step converged at end
    at_end = st.end_time is None or (
        st.time is not None and st.time >= st.end_time - 1e-6 * max(st.end_time, 1.0)
    )
    if not stages and st.steps > 0 and st.step >= st.steps and st.step_converged and at_end:
        return "finished"
    return "running_or_stopped"


def _project_context(project: Any, study: Any) -> dict[str, Any]:
    """Optional model metadata from Project + Study (used when job.inp is missing)."""
    out: dict[str, Any] = {}
    if project is None or study is None:
        return out
    comp = project.objects.get(study.component)
    if comp is None:
        return out
    sliding = {"frictionless", "frictional", "rough", "no_separation"}
    out["has_contact"] = any(c.type in sliding for c in comp.contacts)
    out["has_friction"] = any(c.type in ("frictional", "rough") for c in comp.contacts)
    mats = [project.objects.get(a.material) for a in comp.materials]
    out["has_plasticity"] = any(
        getattr(getattr(m, "models", None), "plasticity", None) for m in mats if m is not None
    )
    out["has_hyperelasticity"] = any(
        getattr(getattr(m, "models", None), "hyperelasticity", None) for m in mats if m is not None
    )
    steps = study.solve_steps()
    if steps:
        last = steps[-1]
        out["step_type"] = last.type
        out["has_nlgeom"] = bool(last.settings.get("geometric_nonlinearity"))
        out["has_fixed_increments"] = bool(last.settings.get("fixed_increments"))
    return out


# --- Lightweight helper for progress.diagnose() -----------------------------------------


def quick_failure_kind(
    events: list[Event],
    *,
    has_contact: bool | None = None,
    run_folder: Path | None = None,
) -> tuple[str | None, dict[str, Any]]:
    """Classify a failed run for ``progress.diagnose()`` so legacy diagnoses never contradict
    ``assess()``. Returns ``(kind, info)`` where kind is one of ``fixed_increments``,
    ``load_limit``, ``local_distortion``, or None."""
    st = state(events)
    if not st.failed and not any(isinstance(e, Diverged) and e.final for e in events):
        return None, {}
    texts = [e.text.lower() for e in events if isinstance(e, Message)]
    deck = _read_deck(run_folder) if run_folder is not None else _DeckInfo()

    if st.cutbacks == 0 and (
        deck.has_fixed_increments or any("solution seems to diverge" in t for t in texts)
    ):
        return "fixed_increments", {"increment": st.increment}

    iters, incs = _extract_from_events(events)
    m = _compute_metrics(iters, incs, st.end_time, st.step or None, st.steps or 1)
    backfilled = False
    if not m.has_disp_data and run_folder is not None:
        l_iters, l_incs, _ = _backfill_from_log(run_folder)
        if l_iters:
            m = _compute_metrics(l_iters, l_incs, st.end_time)
            backfilled = True

    frd = _read_frd_summary(
        run_folder,
        target_step=m.last_step if backfilled else deck.ccx_index(m.last_step),
        converged_count=m.converged_increments,
        finished=False,
    )

    if (
        st.cutbacks >= 1
        and m.converged_increments >= 2
        and m.stiffness_ratio is not None
        and m.stiffness_ratio < STIFFNESS_COLLAPSE
        and frd.frd_stiffness_ratio is not None  # as assess(): the log alone is no proof
        and frd.frd_stiffness_ratio < FRD_STIFFNESS_COLLAPSE
    ):
        return "load_limit", {
            "stiffness_ratio": m.stiffness_ratio,
            "t_reached": m.t_reached,
            "cutbacks": st.cutbacks,
        }

    healthy = (
        frd.frd_stiffness_ratio is not None and frd.frd_stiffness_ratio >= HEALTHY_GLOBAL_STIFFNESS
    )
    pinned = (m.resid_pin_frac is not None and m.resid_pin_frac >= PINNED_NODE_FRACTION) or (
        m.corr_pin_frac is not None and m.corr_pin_frac >= PINNED_NODE_FRACTION
    )
    if (
        st.cutbacks >= 1
        and m.converged_increments >= 2
        and healthy
        and pinned
        and (m.ceiling_stalled or st.cutbacks >= 3)
    ):
        node = m.resid_pin_node if m.resid_pin_node is not None else m.corr_pin_node
        return "local_distortion", {
            "node": node,
            "frd_stiffness_ratio": frd.frd_stiffness_ratio,
            "stiffness_ratio": m.stiffness_ratio,
            "t_reached": m.t_reached,
        }

    if any("nonpositive jacobian" in t for t in texts):
        return "local_distortion", {"node": m.resid_pin_node, "t_reached": m.t_reached}

    if m.converged_increments == 0 and m.disp_incr_max_any is not None and deck.model_size:
        ratio = m.disp_incr_max_any / deck.model_size
        if ratio > RIGID_BLOWUP_RATIO:
            eff_c = has_contact if has_contact is not None else deck.has_contact
            if eff_c is False:
                return "missing_support", {
                    "disp_ratio": ratio,
                    "max_du": m.disp_incr_max_any,
                    "model_size": deck.model_size,
                }
            if eff_c is True:
                return "unheld_contact_gap", {
                    "disp_ratio": ratio,
                    "max_du": m.disp_incr_max_any,
                    "model_size": deck.model_size,
                }

    return None, {}


def known_no_contact(
    events: list[Event],
    *,
    has_contact: bool | None = None,
    run_folder: Path | None = None,
    solver: str | None = None,
) -> bool:
    """Return True ONLY when it is known that the model has no contact.

    Other solvers (such as Code_Aster) may not populate ``Iteration.contact``, so
    unknown stays False and does not silence chattering.
    """
    if has_contact is False:
        return True
    if has_contact is True:
        return False
    deck = _read_deck(run_folder) if run_folder is not None else _DeckInfo()
    if deck.readable and deck.has_contact is not None:
        return not deck.has_contact
    # On CalculiX, every iteration of a deck with *CONTACT PAIR prints the contact
    # element count (even when 0), so Iteration.contact is int, never None.
    is_ccx = (solver == "calculix") if solver is not None else _infer_calculix(events, deck)
    if is_ccx:
        its = [e for e in events if isinstance(e, Iteration)]
        contact_codes = {"contact_only_hold", "contact_overhang", "contact_slave_held"}
        has_msg = any(isinstance(e, Message) and e.code in contact_codes for e in events)
        if its and all(e.contact is None for e in its) and not has_msg:
            return True
    return False


# --- Main assessment entry point --------------------------------------------------------


def assess(
    events: Iterable[Event],
    run_folder: Path | str | None = None,
    *,
    solver: str | None = None,
    model_size: float | None = None,
    project: Any = None,
    study: Any = None,
    has_contact: bool | None = None,
) -> Assessment:
    """Assess whether a CalculiX static non-linear solve converged cleanly, is likely
    fixable, likely has no static solution as posed, or can't be told yet."""
    ev_list = list(events)
    folder = Path(run_folder) if run_folder is not None else None
    pctx = _project_context(project, study)

    if solver is None and study is not None:
        solver = getattr(study, "solver", None)

    # 1. Scope check: solver
    if solver is not None and solver != "calculix":
        return Assessment(
            verdict=VERDICT_NOT_ASSESSED,
            confidence=None,
            cause="unsupported_scope",
            summary=(
                f"Not assessed: convergence feasibility assessment currently covers CalculiX "
                f"static non-linear steps only, not {solver}."
            ),
            next_step={"code": "none", "action": "Read the diagnoses and solver log instead."},
        )

    deck = _read_deck(folder, need_coords=False)
    inferred = _infer_calculix(ev_list, deck)
    if solver is None and inferred is False:
        return Assessment(
            verdict=VERDICT_NOT_ASSESSED,
            confidence=None,
            cause="unsupported_scope",
            summary=(
                "Not assessed: these progress events are not from a CalculiX static "
                "non-linear step."
            ),
            next_step={"code": "none", "action": "Read the diagnoses and solver log instead."},
        )

    if not ev_list:
        return Assessment(
            verdict=VERDICT_CANT_TELL,
            confidence="low",
            cause="no_events",
            summary="Can't tell yet: no progress events were recorded for this run.",
            against=["No solver progress history is available."],
            next_step={"code": "inspect_log", "action": "Check the solver log with run_log."},
        )

    # 2. Scope check: analysis / step type
    st = state(ev_list)
    step_events = [e for e in ev_list if isinstance(e, Step)]
    last_step_type = (step_events[-1].type if step_events else "") or pctx.get("step_type", "")
    last_step_low = last_step_type.lower()
    if last_step_low and last_step_low not in ("static", "stationary"):
        return Assessment(
            verdict=VERDICT_NOT_ASSESSED,
            confidence=None,
            cause="unsupported_scope",
            summary=(
                f"Not assessed: step type '{last_step_type}' is outside scope "
                "(assessment covers CalculiX static non-linear steps only)."
            ),
            next_step={"code": "none", "action": "Inspect step results and solver log directly."},
        )
    # Reject CalculiX heat-transfer steps (flux / temperature residuals)
    if any(
        isinstance(e, Iteration) and ({"flux", "temperature"} & set(e.residuals)) for e in ev_list
    ):
        return Assessment(
            verdict=VERDICT_NOT_ASSESSED,
            confidence=None,
            cause="unsupported_scope",
            summary=(
                "Not assessed: thermal step detected (assessment covers CalculiX "
                "structural static non-linear steps only)."
            ),
            next_step={"code": "none", "action": "Inspect thermal residuals and run_log."},
        )

    # 3. Extract metrics from events (backfilling from solver.log for old stored histories)
    iters, incs = _extract_from_events(ev_list)
    m = _compute_metrics(iters, incs, st.end_time, st.step or None, st.steps or 1)
    log_flags: set[str] = set()
    used_log_backfill = False
    if (not m.has_disp_data or not iters) and folder is not None:
        l_iters, l_incs, log_flags = _backfill_from_log(folder)
        if l_iters:
            m = _compute_metrics(l_iters, l_incs, st.end_time, None, st.steps or 1)
            used_log_backfill = True
    elif folder is not None:
        # Still check fatal log flags when solver.log is present and affordable
        _, _, log_flags = _backfill_from_log(folder)

    # Merge deck and project metadata
    eff_contact = (
        has_contact
        if has_contact is not None
        else (deck.has_contact if deck.has_contact is not None else pctx.get("has_contact"))
    )
    eff_friction = deck.has_friction or bool(pctx.get("has_friction"))
    eff_plastic = deck.has_plasticity or bool(pctx.get("has_plasticity"))
    eff_hyper = deck.has_hyperelasticity or bool(pctx.get("has_hyperelasticity"))
    eff_nlgeom = deck.has_nlgeom or bool(pctx.get("has_nlgeom"))
    eff_fixed = deck.has_fixed_increments or bool(pctx.get("has_fixed_increments"))
    eff_model_size = deck.model_size if deck.model_size is not None else model_size

    # Infer contact from CalculiX events if neither deck nor project gave it
    if eff_contact is None and m.contact_el_max is not None:
        eff_contact = True
    elif eff_contact is None and (solver == "calculix" or inferred is True):
        contact_codes = {"contact_only_hold", "contact_overhang", "contact_slave_held"}
        if any(isinstance(e, Message) and e.code in contact_codes for e in ev_list):
            eff_contact = True
        elif iters and all(r.contact is None for r in iters):
            eff_contact = False

    outcome = _run_outcome(ev_list, log_flags)
    texts_low = [e.text.lower() for e in ev_list if isinstance(e, Message)]
    msg_codes = {e.code for e in ev_list if isinstance(e, Message) and e.code}

    # If plastic and failed, re-read deck coords so we can compute cross-section PEEQ spread
    need_coords = outcome == "failed" and eff_plastic and folder is not None
    if need_coords:
        deck_with_coords = _read_deck(folder, need_coords=True)
        coords = deck_with_coords.coords
    else:
        coords = None

    # Read .frd defensively (for finished and failed runs; never block on running solves)
    ccx_step = deck.ccx_index(m.last_step) if not used_log_backfill else m.last_step
    frd = (
        _read_frd_summary(
            folder,
            target_step=ccx_step,
            converged_count=m.converged_increments,
            finished=(outcome == "finished"),
            coords=coords,
        )
        if outcome in ("finished", "failed")
        else _FrdInfo()
    )

    notes_missing: list[str] = []
    if folder is None:
        notes_missing.append("Run folder was not available, so .frd and deck files were not read.")
    else:
        if deck.skipped_reason:
            notes_missing.append(deck.skipped_reason + ".")
        if frd.skipped_reason:
            notes_missing.append(frd.skipped_reason + ".")
    if eff_model_size is None:
        notes_missing.append(
            "Model bounding-box size was unavailable; movement ratios not checked."
        )
    if used_log_backfill:
        notes_missing.append(
            "Displacement increments were backfilled from solver.log (old history)."
        )

    # 4. Still running or stopped before finishing/failing
    if outcome == "running_or_stopped":
        return _assess_running(st, m, eff_model_size, notes_missing)

    # 5. Finished runs (check wrong-state screens first, then linear vs non-linear)
    if outcome == "finished":
        return _assess_finished(
            st,
            m,
            frd,
            msg_codes=msg_codes,
            eff_contact=eff_contact,
            eff_plastic=eff_plastic,
            eff_hyper=eff_hyper,
            eff_nlgeom=eff_nlgeom,
            eff_model_size=eff_model_size,
            notes_missing=notes_missing,
            folder=folder,
            ccx_step=ccx_step,
        )

    # 6. Failed runs
    return _assess_failed(
        st,
        m,
        frd,
        deck=deck,
        texts_low=texts_low,
        msg_codes=msg_codes,
        log_flags=log_flags,
        eff_contact=eff_contact,
        eff_friction=eff_friction,
        eff_plastic=eff_plastic,
        eff_nlgeom=eff_nlgeom,
        eff_fixed=eff_fixed,
        eff_model_size=eff_model_size,
        notes_missing=notes_missing,
        limits=_merge_limits(deck.limits.get(m.last_step), study, m.last_step),
    )


def _assess_running(
    st, m: _Metrics, model_size: float | None, notes_missing: list[str]
) -> Assessment:
    """Running or stopped solve: never advise stopping on low stiffness alone."""
    ev: list[EvidenceItem] = [
        EvidenceItem("load_fraction_reached", round(m.t_reached, 5), "", f"of {m.end_time:g}"),
        EvidenceItem("converged_increments", m.converged_increments, "increments"),
        EvidenceItem("cutbacks", m.cutbacks, "cut-backs"),
    ]
    if m.stiffness_ratio is not None:
        ev.append(
            EvidenceItem(
                "stiffness_ratio",
                _sig(m.stiffness_ratio),
                "ratio",
                "1.0 initial (low values can still converge while running)",
            )
        )
    if m.disp_incr_max_any is not None and model_size:
        ev.append(
            EvidenceItem(
                "max_disp_increment_over_model",
                round(m.disp_incr_max_any / model_size, 4),
                "x model size",
                f"model diagonal {model_size:.4g} m",
            )
        )
    against = [
        "The solve has not finished or failed yet; low stiffness alone is not proof it will fail "
        "(weakly hardened or near-limit solves can dip below 0.005 and still converge)."
    ] + notes_missing
    return Assessment(
        verdict=VERDICT_CANT_TELL,
        confidence="low",
        cause="still_running",
        summary=(
            f"Can't tell yet: the solve is still running or was stopped before finishing "
            f"(reached {m.at()}, "
            f"{m.converged_increments} converged increment(s), {m.cutbacks} cut-back(s)). "
            "Wait for it to finish or fail before judging whether a solution exists."
        ),
        evidence=ev,
        against=against,
        next_step={
            "code": "wait",
            "action": "Let the run finish or fail, then call run_progress again.",
        },
    )


def _assess_finished(
    st,
    m: _Metrics,
    frd: _FrdInfo,
    *,
    msg_codes: set[str],
    eff_contact: bool | None,
    eff_plastic: bool,
    eff_hyper: bool,
    eff_nlgeom: bool,
    eff_model_size: float | None,
    notes_missing: list[str],
    folder: Path | None = None,
    ccx_step: int = 1,
) -> Assessment:
    """Screen a finished run for wrong/jumped/unseated/tunnelled states."""
    u_max = frd.u_max_last if frd.u_max_last is not None else m.disp_incr_max_any
    u_ratio = (u_max / eff_model_size) if (u_max is not None and eff_model_size) else None

    ev: list[EvidenceItem] = [
        EvidenceItem(
            "load_fraction_reached", round(m.t_reached or m.end_time, 5), "", f"of {m.end_time:g}"
        ),
        EvidenceItem("converged_increments", m.converged_increments, "increments"),
        EvidenceItem("cutbacks", m.cutbacks, "cut-backs"),
    ]
    if u_max is not None and eff_model_size:
        ev.append(
            EvidenceItem(
                "max_displacement",
                _sig(u_max),
                "m",
                f"{u_ratio:.3g}x model size ({eff_model_size:.4g} m); "
                f"flag > {CONVERGED_DRIFT_RATIO:g}x",
            )
        )
    if m.stiffness_ratio is not None:
        ev.append(
            EvidenceItem(
                "stiffness_ratio",
                _sig(m.stiffness_ratio),
                "ratio",
                f"1.0 initial (branch-jump screen < {BRANCH_JUMP_STIFFNESS:g} "
                f"with > {BRANCH_JUMP_DISP_RATIO:g}x jump)",
            )
        )
    if frd.frd_stiffness_ratio is not None:
        ev.append(
            EvidenceItem(
                "frd_stiffness_ratio", _sig(frd.frd_stiffness_ratio), "ratio", "1.0 initial"
            )
        )
    if m.disp_jump_ratio is not None:
        ev.append(
            EvidenceItem(
                "max_increment_jump_ratio",
                round(m.disp_jump_ratio, 3),
                "ratio",
                f"flag > {BRANCH_JUMP_DISP_RATIO:g}x on elastic NLGEOM",
            )
        )
    if eff_contact:
        ev.append(
            EvidenceItem(
                "active_contact_elements_max",
                0 if m.contact_el_max is None else m.contact_el_max,
                "elements",
                "> 0 expected when contact closes",
            )
        )

    # S1: Weak springs carrying non-negligible load
    if "weak_springs_carry" in msg_codes:
        ev.append(EvidenceItem("weak_springs_carry", True, "", "warning fired (> limit share)"))
        return Assessment(
            verdict=VERDICT_SUSPECT,
            confidence="high",
            cause="weak_springs_carry",
            summary=(
                "Converged, but the state is suspect: weak springs carried a significant share "
                "of the load (weak_springs_carry warning), meaning a body never seated on its "
                "contact or exceeded its friction capacity."
            ),
            evidence=ev,
            against=[
                "If the excess load is small and intentional, inspect weak_spring_force to see "
                "how much the springs took; otherwise equilibrium did not hold on the contact."
            ]
            + notes_missing,
            next_step={
                "code": "check_contact_results",
                "action": (
                    "Inspect contact_results and weak_spring_force; check whether the applied "
                    "load exceeds friction capacity (mu * N) or a support is missing. On a copy, "
                    "a prescribed displacement can measure the true peak reaction (within ~5% is "
                    "too close to call)."
                ),
            },
        )

    # S2: Movement far beyond the model's size (rigid-body drift, including linear solves)
    if u_ratio is not None and u_ratio > CONVERGED_DRIFT_RATIO:
        return Assessment(
            verdict=VERDICT_SUSPECT,
            confidence="high",
            cause="rigid_body_drift",
            summary=(
                f"Converged, but the result is suspect: maximum displacement is {u_max:.3g} m, "
                f"which is {u_ratio:.3g}x the model's bounding-box diagonal "
                f"({eff_model_size:.4g} m). "
                "Movement this far past the model's size indicates an unconstrained rigid-body "
                "mode or a gross load/unit mistake."
            ),
            evidence=ev,
            against=[
                "Only an intentional extreme-travel mechanism (not a static solid part) would "
                "move more than 10x its own size."
            ]
            + notes_missing,
            next_step={
                "code": "check_supports",
                "action": (
                    "Check supports on every body and every direction (including rotation) and "
                    "verify load units; a modal step on a copy will reveal any ~0 Hz mechanism."
                ),
            },
        )

    # S3: Contact defined, but zero active contact elements (possible tunnelling)
    if eff_contact and m.contact_el_max in (0, None):
        one_shot = m.converged_increments <= 1 and m.total_iterations <= 2
        moved_enough = u_ratio is None or u_ratio > CONTACT_MOTION_RATIO
        if one_shot or moved_enough:
            conf = "medium" if one_shot else "low"
            return Assessment(
                verdict=VERDICT_SUSPECT,
                confidence=conf,
                cause="contact_tunnelling",
                summary=(
                    f"Converged, but contact never engaged (0 active contact elements over "
                    f"{m.converged_increments} increment(s), {m.total_iterations} iteration(s)). "
                    "With coarse increments a moving part can tunnel straight past its target."
                ),
                evidence=ev,
                against=[
                    "If the contact gap is genuinely meant to stay open at this load level, "
                    "zero active contact elements is expected."
                ]
                + notes_missing,
                next_step={
                    "code": "verify_finer_increments",
                    "action": (
                        "Check contact_results and the deformed shape; on a copy of the study, "
                        "rerun with finer increments (e.g. increments=20 via solver_settings_set) "
                        "to check whether the parts should have touched."
                    ),
                },
            )

    # S4: Sudden jump to a far branch on an elastic NLGEOM solve (snap-through leap)
    min_sr = m.min_stiffness_ratio if m.min_stiffness_ratio is not None else m.stiffness_ratio
    jump = (
        max(v for v in (m.disp_jump_ratio, m.disp_blowup_ratio) if v is not None)
        if (m.disp_jump_ratio is not None or m.disp_blowup_ratio is not None)
        else None
    )
    if (
        eff_nlgeom
        and not eff_plastic
        and min_sr is not None
        and min_sr < BRANCH_JUMP_STIFFNESS
        and jump is not None
        and jump > BRANCH_JUMP_DISP_RATIO
    ):
        return Assessment(
            verdict=VERDICT_SUSPECT,
            confidence="medium",
            cause="snap_through_jump",
            summary=(
                f"Converged to {m.at()}, but the equilibrium branch is suspect: "
                f"secant stiffness dipped to {min_sr:.4g} of initial and displacement jumped "
                f"{jump:.3g}x in one increment. On an elastic large-deflection model, coarse "
                "increments can leap past a snap-through limit point onto a far inverted branch."
            ),
            evidence=ev,
            against=[
                "A sharply softening flexible structure (or a post-buckled branch you intended "
                "to reach) can show a large mid-step jump and still be a valid equilibrium."
            ]
            + notes_missing,
            next_step={
                "code": "verify_finer_increments",
                "action": (
                    "Rerun on a copy of the study with 4x as many increments (via "
                    "solver_settings_set): if it fails near the jump or gives a much smaller "
                    "deflection, the original run leaped over a limit point."
                ),
            },
        )

    # Purely linear 1-increment static solve with no red flags: outside non-linear scope
    is_nonlinear = bool(
        eff_nlgeom
        or eff_contact
        or eff_plastic
        or eff_hyper
        or m.converged_increments > 1
        or m.total_iterations > 1
        or m.cutbacks > 0
    )
    if not is_nonlinear:
        return Assessment(
            verdict=VERDICT_NOT_ASSESSED,
            confidence=None,
            cause="unsupported_scope",
            summary=(
                "Not assessed: linear static step (no geometric, material or contact "
                "non-linearity); no rigid-body drift was detected."
            ),
            evidence=ev,
            against=notes_missing,
            next_step={"code": "none", "action": "Inspect results as usual."},
        )

    # Finishing is not stability: a static solve follows an equilibrium it is given, even one
    # a real part would leave (a straight column beyond its buckling load).
    stab = _stability_estimate(folder, ccx_step)
    if stab.ratio is not None:
        ev.append(
            EvidenceItem(
                "compression_over_euler_load",
                round(stab.ratio, 3),
                "ratio",
                f"flag >= {BUCKLING_NEAR:g}; slender bar estimate only",
            )
        )
    if stab.status == "flagged":
        return Assessment(
            verdict=VERDICT_SUSPECT,
            confidence="medium",
            cause="possible_buckling",
            summary=(
                f"Converged, but the state may be unstable: {stab.note}, "
                f"{stab.ratio:.2g} of the estimate. A static solve can follow the straight "
                "equilibrium of a slender part past its buckling load without any warning."
            ),
            evidence=ev,
            against=[
                "This is a bar estimate from the mesh and the reactions (the end supports set "
                "the effective length; the most favourable fixity is assumed where both ends "
                "are held), not a buckling analysis. A part braced along its length, or a "
                "stiffer end condition than assumed, would be fine."
            ]
            + notes_missing,
            next_step={
                "code": "check_buckling",
                "action": (
                    "On a copy of the study add a buckling step after the static one with "
                    "preload on (ADR 0028): a first load factor near or below 1 means the "
                    "solution is on an unstable branch; then add an imperfection or a small "
                    "side load and rerun."
                ),
            },
        )

    # Clean non-linear convergence
    against: list[str] = [
        "Stability was not checked: a static solve finishes on any equilibrium it reaches, "
        "stable or not (a straight column past its buckling load, a part resting on a "
        "branch it should have left), and whether another equilibrium exists was not "
        "examined."
        + (
            f" The slender-bar estimate found no sign of it ({stab.note})."
            if stab.status == "estimated_ok"
            else f" The slender-bar estimate could not be made: {stab.note}."
        )
    ]
    if m.stiffness_ratio is not None and m.stiffness_ratio < 0.02:
        against.append(
            f"Secant stiffness fell to {m.stiffness_ratio:.4g} of initial by the end of the step; "
            "the structure is close to a softening or collapse limit, so slightly higher "
            "load may fail."
        )
    if m.cutbacks > 0:
        against.append(
            f"The step needed {m.cutbacks} cut-back(s) to converge; verify deformed shape "
            "and reactions."
        )
    if "large_strain" in msg_codes:
        against.append("A large_strain warning was raised on an elastic material.")
    if eff_contact and m.contact_el_max == 0:
        against.append(
            "Zero contact elements engaged (displacement was small relative to model size)."
        )
    against.extend(notes_missing)

    # Never high: nothing here checked stability.
    conf = "medium" if (frd.readable and eff_model_size is not None) else "low"
    u_bit = (
        f", max displacement {u_max:.3g} m ({u_ratio:.3g}x model size)"
        if (u_max is not None and u_ratio is not None)
        else ""
    )
    return Assessment(
        verdict=VERDICT_CONVERGED,
        confidence=conf,
        cause="ok",
        summary=(
            f"Converged cleanly to {m.at()} in "
            f"{m.converged_increments} increment(s) ({m.cutbacks} cut-back(s){u_bit}), "
            "with no suspect branch jump, drift, tunnelling or weak-spring warning. Stability "
            "and other equilibria were not checked."
        ),
        evidence=ev,
        against=against,
        next_step={"code": "none", "action": "No convergence fix needed; inspect the results."},
    )


def _assess_failed(
    st,
    m: _Metrics,
    frd: _FrdInfo,
    *,
    deck: _DeckInfo,
    texts_low: list[str],
    msg_codes: set[str],
    log_flags: set[str],
    eff_contact: bool | None,
    eff_friction: bool,
    eff_plastic: bool,
    eff_nlgeom: bool,
    eff_fixed: bool,
    eff_model_size: float | None,
    notes_missing: list[str],
    limits: _Limits | None = None,
) -> Assessment:
    """Assess a failed CalculiX static non-linear step."""
    ev: list[EvidenceItem] = [
        EvidenceItem("load_fraction_reached", round(m.t_reached, 5), "", f"of {m.end_time:g}"),
        EvidenceItem("converged_increments", m.converged_increments, "increments"),
        EvidenceItem("cutbacks", m.cutbacks, "cut-backs"),
    ]
    if m.stiffness_ratio is not None:
        ev.append(
            EvidenceItem(
                "stiffness_ratio",
                _sig(m.stiffness_ratio),
                "ratio",
                f"collapse < {STIFFNESS_COLLAPSE:g}; healthy >= {HEALTHY_LOG_STIFFNESS:g}",
            )
        )
    if frd.frd_stiffness_ratio is not None:
        ev.append(
            EvidenceItem(
                "frd_stiffness_ratio",
                _sig(frd.frd_stiffness_ratio),
                "ratio",
                f"collapse < {FRD_STIFFNESS_COLLAPSE:g}; healthy >= {HEALTHY_GLOBAL_STIFFNESS:g}",
            )
        )
    if m.extrapolated_limit_t is not None:
        ev.append(
            EvidenceItem(
                "extrapolated_limit_fraction",
                round(m.extrapolated_limit_t, 4),
                "",
                f"applied {m.end_time:g}",
            )
        )
    if m.ceiling_stalled:
        ev.append(
            EvidenceItem(
                "ceiling_stalled",
                True,
                "",
                f"inc size shrank to {m.shrink_ratio:.2g}x, "
                f"last 3 incs gained {m.load_gain_last3:.4g}",
            )
        )
    if m.disp_incr_max_any is not None and eff_model_size:
        ratio = m.disp_incr_max_any / eff_model_size
        ev.append(
            EvidenceItem(
                "max_disp_increment",
                _sig(m.disp_incr_max_any),
                "m",
                f"{ratio:.3g}x model size ({eff_model_size:.4g} m); "
                f"rigid blow-up > {RIGID_BLOWUP_RATIO:g}x",
            )
        )
    elif m.disp_incr_max_any is not None:
        ev.append(
            EvidenceItem(
                "max_disp_increment",
                _sig(m.disp_incr_max_any),
                "m",
                "model size unavailable",
            )
        )
    if frd.u_max_last is not None and eff_model_size:
        ev.append(
            EvidenceItem(
                "u_max_last_converged",
                _sig(frd.u_max_last),
                "m",
                f"{frd.u_max_last / eff_model_size:.3g}x model size ({eff_model_size:.4g} m)",
            )
        )
    if m.disp_blowup_ratio is not None:
        ev.append(
            EvidenceItem(
                "disp_blowup_ratio",
                round(m.disp_blowup_ratio, 3),
                "ratio",
                "last attempt / first converged",
            )
        )
    if m.resid_pin_frac is not None:
        ev.append(
            EvidenceItem(
                "worst_residual_node_pinning",
                round(m.resid_pin_frac, 3),
                "fraction",
                f"node {m.resid_pin_node} dof {m.resid_pin_dof}; "
                f"local stall >= {PINNED_NODE_FRACTION:g}",
            )
        )
    if frd.max_slice_yielded is not None:
        ev.append(
            EvidenceItem(
                "max_section_yielded_fraction",
                round(frd.max_slice_yielded, 3),
                "fraction",
                f"plastic hinge >= {PLASTIC_HINGE_FRACTION:g} (max PEEQ {frd.max_peeq:.3g})",
            )
        )
    if eff_contact:
        ev.append(
            EvidenceItem(
                "contact_element_changes_last_inc",
                m.contact_el_changes_last_inc,
                "changes",
                f"oscillations {m.contact_el_oscillations_last_inc}",
            )
        )

    fixed_diverge = (
        eff_fixed
        or "fixed_diverge" in log_flags
        or any("solution seems to diverge" in t for t in texts_low)
    )
    nonpos_jac = "nonpositive_jacobian" in log_flags or any(
        "nonpositive jacobian" in t for t in texts_low
    )

    # F1: Fixed increments with zero cut-backs -> NEVER evidence that a solution exists!
    if fixed_diverge and m.cutbacks == 0:
        ev.append(EvidenceItem("fixed_increments", True, "", "0 cut-backs tried"))
        contact_tip = (
            " If contact still chatters, also try contact stiffness='fast'." if eff_contact else ""
        )
        return Assessment(
            verdict=VERDICT_CANT_TELL,
            confidence="low",
            cause="fixed_increments",
            summary=(
                "Can't tell yet: automatic stepping was never tried. The solve diverged on "
                f"increment {st.increment or 1} with fixed increments and 0 cut-backs, which "
                "happens both for solvable non-linear models and for models well past collapse."
            ),
            evidence=ev,
            against=[
                "With fixed increments on, CalculiX stops on the first diverging step without "
                "ever testing smaller load steps; both fixable and unsolvable models fail "
                "identically."
            ]
            + notes_missing,
            next_step={
                "code": "try_auto_stepping",
                "action": (
                    "On a copy of the study, set fixed_increments=false and increments=20 "
                    f"(via solver_settings_set on the step) and rerun.{contact_tip}"
                ),
            },
        )

    # F2: Global stiffness collapse AFTER cut-backs -> likely no solution as posed
    log_collapsed = (
        m.cutbacks >= 1
        and m.converged_increments >= 2
        and m.stiffness_ratio is not None
        and m.stiffness_ratio < STIFFNESS_COLLAPSE
    )
    # The log's displacement increments are the largest nodal ones: one local jump can fake
    # a collapse that the whole part's displacement (.frd) does not show. Without the .frd the
    # collapse is reported but not taken for proof, so events alone are never firmer than
    # events plus files.
    stiff_collapsed = (
        log_collapsed
        and frd.frd_stiffness_ratio is not None
        and frd.frd_stiffness_ratio < FRD_STIFFNESS_COLLAPSE
    )
    hits = _limit_hits(limits or _Limits(), m, " ".join(texts_low))
    limit_note = (
        [f"A setting of the study may have ended the run: {_limit_text(hits)}."] if hits else []
    )
    if stiff_collapsed:
        cause = "load_limit"
        cause_words = "a global load limit"
        if eff_plastic and (
            (frd.max_slice_yielded is not None and frd.max_slice_yielded >= PLASTIC_HINGE_FRACTION)
            or (not eff_contact and not eff_nlgeom)
        ):
            cause = "plastic_collapse"
            cause_words = "plastic collapse"
        elif (
            eff_contact
            and eff_friction
            and (
                m.contact_el_changes_last_inc > 0
                or (m.disp_blowup_ratio is not None and m.disp_blowup_ratio > 100.0)
            )
        ):
            cause = "friction_overload"
            cause_words = "friction slip overload"
        elif eff_nlgeom and not eff_plastic:
            cause = "limit_point"
            cause_words = "a geometric limit point (snap-through or buckling)"

        strong_extra = bool(
            m.ceiling_stalled
            or (m.disp_blowup_ratio is not None and m.disp_blowup_ratio > 100.0)
            or (
                frd.max_slice_yielded is not None
                and frd.max_slice_yielded >= PLASTIC_HINGE_FRACTION
            )
            or m.cutbacks >= 3
        )
        conf = "high" if (strong_extra and not hits) else "medium"

        against = list(limit_note)
        if m.t_reached >= 0.90 * m.end_time:
            against.append(
                f"The failure happened close to full load ({m.at()}), "
                "where small modelling changes (hardening, mesh locking, boundary conditions) can "
                "shift the limit by a few percent."
            )
        if cause == "plastic_collapse" and frd.max_slice_yielded is None:
            against.append("PEEQ section yield spread was not read from .frd.")
        if not against:
            against.append(
                "A severe local softening or contact slip could mimic global collapse; a "
                "displacement-controlled check confirms the true peak reaction."
            )
        against.extend(notes_missing)

        frd_note = (
            f" (.frd stiffness ratio {frd.frd_stiffness_ratio:.4g})"
            if frd.frd_stiffness_ratio is not None
            else ""
        )
        peeq_note = (
            f", with {frd.max_slice_yielded:.0%} of a cross-section yielded"
            if frd.max_slice_yielded is not None and frd.max_slice_yielded >= PLASTIC_HINGE_FRACTION
            else ""
        )
        return Assessment(
            verdict=VERDICT_NO_SOLUTION,
            confidence=conf,
            cause=cause,
            summary=(
                f"Likely no static solution as posed ({cause_words}). After {m.cutbacks} "
                f"cut-back(s), the run stopped at {m.at()} "
                f"with secant stiffness down to {m.stiffness_ratio:.3g} of "
                f"initial{frd_note}{peeq_note}; adding more increments will not pass this limit."
            ),
            evidence=ev,
            against=against,
            next_step={
                "code": "check_capacity_disp_control",
                "action": (
                    "To measure the capacity on a copy of the study, replace the force/pressure "
                    "load with a prescribed displacement in the same direction (via submit edit) "
                    "and inspect the peak support reaction. Note that a prescribed displacement "
                    "limit can differ from a force limit by about 2% in either direction, so a "
                    "target load within about 5% of the peak is too close to call. To carry the "
                    "load, reduce it, add hardening/friction/support, or stiffen the geometry."
                ),
            },
        )

    # F3 & F4: Rigid-body blow-up at t = 0 (0 converged increments)
    max_du_ratio = (
        (m.disp_incr_max_any / eff_model_size)
        if (m.disp_incr_max_any is not None and eff_model_size)
        else None
    )
    rigid_blowup = max_du_ratio is not None and max_du_ratio > RIGID_BLOWUP_RATIO
    # The solver's own words only: a Puzzle warning about 'singular' contact multipliers is
    # about another code's matrix, not this run's.
    zero_pivot = any("zero pivot" in t or "singular matrix" in t for t in texts_low)

    if (
        m.converged_increments == 0
        and (rigid_blowup or zero_pivot or "contact_only_hold" in msg_codes)
        and not (hits and not rigid_blowup and not zero_pivot)
    ):
        if eff_contact is False and (rigid_blowup or zero_pivot):
            size_bit = (
                f"movement jumped to {m.disp_incr_max_any:.3g} m ({max_du_ratio:.2g}x the "
                f"{eff_model_size:.4g} m model size)"
                if (m.disp_incr_max_any is not None and max_du_ratio is not None)
                else "the solver reported a singular matrix"
            )
            return Assessment(
                verdict=VERDICT_NO_SOLUTION,
                confidence="high",
                cause="missing_support",
                summary=(
                    f"Likely no static solution as posed (missing support / rigid-body mode). "
                    f"Increment 1 never converged ({m.cutbacks} cut-back(s)) and {size_bit} "
                    "on a model with no contact pairs."
                ),
                evidence=ev,
                against=[
                    "If this body was meant to rest against another part, a missing contact or "
                    "bond definition looks the same as a missing support."
                ]
                + notes_missing,
                next_step={
                    "code": "check_supports",
                    "action": (
                        "Check that every body is constrained against all six rigid-body "
                        "translations and rotations; a modal step on a copy will show any ~0 Hz "
                        "unconstrained mode."
                    ),
                },
            )
        if eff_contact is True or "contact_only_hold" in msg_codes:
            if not rigid_blowup and max_du_ratio is not None:  # small movement
                # Small movement: not a body flying off, so weak springs are not the
                # likelier fix; the contact's stiffness or its first step is.
                return Assessment(
                    verdict=VERDICT_CANT_TELL,
                    confidence="low",
                    cause="first_increment_contact",
                    summary=(
                        f"Can't tell yet: increment 1 never converged ({m.cutbacks} "
                        f"cut-back(s)) on a model with contact. The largest displacement "
                        f"increment was {max_du_ratio:.2g}x the model size, far below "
                        f"rigid-body scale ({RIGID_BLOWUP_RATIO:g}x), and contact elements "
                        f"changed {m.contact_el_changes_last_inc} time(s) in the last increment."
                    ),
                    evidence=ev,
                    against=[
                        "A body held only by contact would also fail on the first increment; "
                        "the small movement makes that less likely but does not exclude it."
                    ]
                    + limit_note
                    + notes_missing,
                    next_step={
                        "code": "try_softer_contact",
                        "action": (
                            "On a copy of the study, try a softer contact stiffness "
                            "(stiffness='fast') and a smaller first increment (e.g. "
                            "increments=20 via solver_settings_set)."
                        ),
                    },
                )
            size_bit = f" ({max_du_ratio:.2g}x model size)" if max_du_ratio is not None else ""
            return Assessment(
                verdict=VERDICT_CANT_TELL,
                confidence="low",
                cause="unheld_contact_gap",
                summary=(
                    "Can't tell yet whether this is fixable or unposed: increment 1 diverged "
                    f"with rigid-body-scale movement{size_bit} on a model with contact "
                    f"({m.contact_el_changes_last_inc} contact element changes). Both a "
                    "fixable closing gap and an unseated body behave this way at t = 0."
                ),
                evidence=ev,
                against=[
                    "Without weak springs we cannot tell whether the body would seat cleanly "
                    "once the gap closes or fly away under an unbalanced load."
                ]
                + notes_missing,
                next_step={
                    "code": "try_weak_springs",
                    "action": (
                        "On a copy of the study, set weak_springs='auto' (via submit edit) and "
                        "rerun: if it converges without weak_springs_carry (springs carrying "
                        "<0.1% of the load), the model is a fixable closing gap; if "
                        "weak_springs_carry fires, the body never seated."
                    ),
                },
            )
        # Contact presence unknown (e.g. stored events without deck or project)
        move = (
            f"rigid-body-scale movement ({max_du_ratio:.2g}x model size)"
            if rigid_blowup
            else "a singular matrix"
        )
        return Assessment(
            verdict=VERDICT_CANT_TELL,
            confidence="low",
            cause="unheld_or_contact_gap",
            summary=(
                f"Can't tell yet: increment 1 diverged with {move}, "
                "and contact setup was not available to tell a missing support from a "
                "closing contact gap."
            ),
            evidence=ev,
            against=[
                "Without knowing whether sliding contact is defined, we cannot distinguish "
                "an unconstrained body from a closing gap."
            ]
            + notes_missing,
            next_step={
                "code": "check_supports",
                "action": (
                    "Check supports; if a body is held only by contact, test weak_springs='auto' "
                    "on a copy of the study."
                ),
            },
        )

    # Settings that let the study stop itself, named with their defaults. Not proof that a
    # solution exists, so the verdict stays "can't tell yet".
    if hits:
        return Assessment(
            verdict=VERDICT_CANT_TELL,
            confidence="low",
            cause="setting_limit",
            summary=(
                f"Can't tell yet: the run stopped at {m.at()} and a limit in the study's own "
                f"settings was reached first: {_limit_text(hits)}. That is not proof that a "
                "solution exists, only that the run was not allowed to look any further."
            ),
            evidence=ev
            + [
                EvidenceItem(f"limit_{h.setting}", h.value, "", f"default {h.default}")
                for h in hits
            ],
            against=[
                "The same stop also happens at a true load limit; if the default settings "
                "end the run at the same load fraction, the limit is physical."
            ]
            + notes_missing,
            next_step={
                "code": "restore_step_controls",
                "action": (
                    "On a copy of the study, put "
                    + ", ".join(f"{h.setting} back to {h.default}" for h in hits)
                    + " (or remove them from the step's settings) and rerun; compare where it "
                    "stops with this run."
                ),
            },
        )

    # F5: Local element distortion (healthy stiffness + single-node stall, or bad Jacobian)
    # Healthy overall stiffness is judged on the whole part's displacement (.frd) only; the
    # log's largest-nodal-increment ratio can look healthy while the part has softened.
    healthy_global = (
        frd.frd_stiffness_ratio is not None and frd.frd_stiffness_ratio >= HEALTHY_GLOBAL_STIFFNESS
    )
    bounded_u = (
        frd.u_max_last is None
        or eff_model_size is None
        or (frd.u_max_last / eff_model_size) < CONVERGED_DRIFT_RATIO
    )
    pinned_r = m.resid_pin_frac is not None and m.resid_pin_frac >= PINNED_NODE_FRACTION
    pinned_c = m.corr_pin_frac is not None and m.corr_pin_frac >= PINNED_NODE_FRACTION

    if (
        m.cutbacks >= 1
        and m.converged_increments >= 2
        and healthy_global
        and bounded_u
        and (pinned_r or pinned_c)
        and (m.ceiling_stalled or m.cutbacks >= 3)
    ):
        pin_frac = m.resid_pin_frac if pinned_r else m.corr_pin_frac
        pin_node = m.resid_pin_node if pinned_r else m.corr_pin_node
        pin_dof = m.resid_pin_dof if pinned_r else m.corr_pin_dof
        stiff_desc = f".frd stiffness ratio {frd.frd_stiffness_ratio:.3g}"
        tet10_bit = " on a second-order tet10 mesh" if deck.has_tet10 else ""
        conf = "low" if hits else "medium"
        against = limit_note + [
            f"Overall stiffness is only known up to {m.at()}; a real "
            "physical limit could still exist between there and full load, and halving "
            "increments on the same mesh will not settle it."
        ]
        against.extend(notes_missing)
        return Assessment(
            verdict=VERDICT_FIXABLE,
            confidence=conf,
            cause="local_distortion",
            summary=(
                f"Likely fixable (local element distortion{tet10_bit}). The run stalled at "
                f"{m.at()} ({m.cutbacks} cut-backs), "
                f"yet overall stiffness stayed healthy ({stiff_desc}) while {pin_frac:.0%} of "
                f"iterations in the last attempt pinned the worst residual on node {pin_node} "
                f"(DOF {pin_dof})."
            ),
            evidence=ev,
            against=against,
            next_step={
                "code": "try_linear_elements",
                "action": (
                    f"Do not just add more increments. On a copy of the mesh recipe, try "
                    f"first-order elements (element_order=1: tet4 or hexahedra/hex8) or "
                    f"improve mesh quality around node {pin_node}."
                ),
            },
        )

    if nonpos_jac and bounded_u and frd.readable:
        return Assessment(
            verdict=VERDICT_FIXABLE,
            confidence="medium",
            cause="nonpositive_jacobian",
            summary=(
                f"Likely fixable (inverted element / nonpositive Jacobian) at load fraction "
                f"{m.at()} without prior global stiffness collapse."
            ),
            evidence=ev,
            against=[
                "Severe deformation near a true physical instability can also invert an element; "
                "verify after switching element order or refining the mesh."
            ]
            + notes_missing,
            next_step={
                "code": "try_linear_elements",
                "action": (
                    "Check mesh_quality and, on a copy of the mesh recipe, try first-order "
                    "elements (element_order=1, tet4 or hex8) or smaller increments."
                ),
            },
        )

    # F6: Contact chattering without stiffness collapse or rigid-body blow-up
    if (
        eff_contact
        and m.cutbacks >= 1
        and m.contact_el_oscillations_last_inc >= 3
        and not rigid_blowup
        and (m.stiffness_ratio is None or m.stiffness_ratio >= HEALTHY_LOG_STIFFNESS)
    ):
        verdict = (
            VERDICT_FIXABLE
            if (m.converged_increments >= 2 and healthy_global)
            else VERDICT_CANT_TELL
        )
        conf = "medium" if verdict == VERDICT_FIXABLE else "low"
        return Assessment(
            verdict=verdict,
            confidence=conf,
            cause="contact_chattering",
            summary=(
                ("Likely fixable " if verdict == VERDICT_FIXABLE else "Can't tell yet ")
                + f"(contact chattering): active contact elements oscillated "
                f"{m.contact_el_oscillations_last_inc} times in the last increment at "
                f"{m.at()} without global stiffness collapse."
            ),
            evidence=ev,
            against=[
                "Contact chattering can also mask an impending slip or lift-off limit if the "
                "load is close to capacity."
            ]
            + notes_missing,
            next_step={
                "code": "try_softer_contact",
                "action": (
                    "On a copy of the study, try a softer contact stiffness (stiffness='fast') "
                    "and more increments (e.g. increments=20 via solver_settings_set)."
                ),
            },
        )

    # F7: a hard limit with no fall in overall stiffness. Automatic stepping was allowed, the
    # run cut back to its smallest steps and the reached fraction stands still, yet nothing
    # shows the part softening. Something other than plain load changes along the step
    # (temperature, a support or contact letting go, a load that follows the part).
    against = list(limit_note)
    hard_limit = bool(m.ceiling_stalled and not eff_fixed and m.cutbacks >= 1)
    if hard_limit:
        for_ = [
            f"the reached fraction stands still ({m.load_gain_last3:.2g} of the step gained in "
            f"the last 3 increments) while increments shrank to {m.shrink_ratio:.2g} of the "
            "first: smaller steps do not get further",
        ]
        if m.disp_blowup_ratio is not None and m.disp_blowup_ratio > 10:
            for_.append(
                f"the last attempt's displacement increment was {m.disp_blowup_ratio:.3g}x the "
                "first converged one"
            )
        counter = [
            "overall stiffness did not fall"
            + (
                f" (.frd ratio {frd.frd_stiffness_ratio:.3g})"
                if frd.frd_stiffness_ratio is not None
                else " enough to call a collapse"
                if m.stiffness_ratio is None or m.stiffness_ratio >= STIFFNESS_COLLAPSE
                else ""
            ),
        ]
        if m.resid_pin_frac is not None and m.resid_pin_frac >= PINNED_NODE_FRACTION:
            counter.append(f"the residual stays on node {m.resid_pin_node}, a local rather than "
                           "global sign")  # fmt: skip
        if frd.frd_stiffness_ratio is None:
            counter.append(
                ".frd stiffness was not available to confirm the part kept its stiffness"
            )
        against += [
            "Speaks for a physical limit: " + "; ".join(for_) + ".",
            "Speaks against: " + "; ".join(counter) + ".",
        ]
    elif m.stiffness_ratio is not None and (
        STIFFNESS_COLLAPSE <= m.stiffness_ratio < HEALTHY_GLOBAL_STIFFNESS
    ):
        against.append(
            f"Stiffness ratio ({m.stiffness_ratio:.4g}) lies in the ambiguous band between "
            f"{STIFFNESS_COLLAPSE:g} and {HEALTHY_GLOBAL_STIFFNESS:g}."
        )
    if log_collapsed and not stiff_collapsed:
        against.append(
            f"The log's stiffness ratio ({m.stiffness_ratio:.3g}) is below {STIFFNESS_COLLAPSE:g} "
            "but the part's own displacement (.frd) did not confirm it, so it is not taken as a "
            "collapse."
        )
    if nonpos_jac and not frd.readable:
        against.append("CalculiX reported a nonpositive Jacobian; without the .frd the size of the "
                       "movement could not be checked.")  # fmt: skip
    against.append(
        "Available convergence signals did not cleanly separate a numerical failure from a "
        "physical load limit."
    )
    against.extend(notes_missing)

    if hard_limit:
        nxt = {
            "code": "find_hard_limit_cause",
            "action": (
                "On a copy of the study, end the step just below the stalled fraction and look "
                "at what changes across the next increment: contact status (contact_results), "
                "supports or gaps that open, the temperature field, a load that follows the "
                "part. Or remove one nonlinearity at a time (elastic only, small displacement, "
                "no contact): the one that moves the stall point is the cause. A prescribed "
                "displacement in place of the load shows whether it is a load limit."
            ),
        }
    elif (
        m.converged_increments >= 2
        and m.stiffness_ratio is not None
        and m.stiffness_ratio < HEALTHY_GLOBAL_STIFFNESS
    ):
        nxt = {
            "code": "check_capacity_disp_control",
            "action": (
                "Stiffness softened moderately before failing. On a copy of the study, replace "
                "the load with a prescribed displacement to measure the peak reaction (within "
                "~5% of the peak is too close to call), or inspect run_log for solver warnings."
            ),
        }
    else:
        nxt = {
            "code": "inspect_log",
            "action": (
                "Read run_log(problems=true) for solver errors, and consider testing finer "
                "increments or a simplified copy (elastic-only or frictionless) to isolate "
                "the cause."
            ),
        }

    return Assessment(
        verdict=VERDICT_CANT_TELL,
        confidence="low",
        cause="hard_limit" if hard_limit else "unknown",
        summary=(
            f"Can't tell yet: the run met a hard limit at {m.at()} "
            f"({m.cutbacks} cut-back(s), increments cut to the smallest) with no fall in "
            "overall stiffness to explain it. "
            if hard_limit
            else f"Can't tell yet whether a static solution exists: the run failed at "
            f"{m.at()} after {m.converged_increments} converged "
            f"increment(s) and {m.cutbacks} cut-back(s) ({st.failed or 'did not converge'})."
        ),
        evidence=ev,
        against=against,
        next_step=nxt,
    )
