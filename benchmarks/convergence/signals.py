"""Extract convergence signals from a CalculiX run directory.

Reads:
- ``progress.jsonl`` (what Puzzle's ``CalculixProgress`` already records)
- ``solver.log`` (raw CalculiX stdout: node/DOF of worst residual and correction,
  absolute displacement increments, contact element counts, solver warnings/errors)
- ``job.sta`` and ``job.cvg`` (CalculiX increment and iteration summaries)
- ``job.frd`` (including *partial* ``.frd`` files left behind by failed runs,
  giving displacement growth, reaction force balance, and PEEQ section spread)
- ``job.inp`` (to detect deck features: contact, plasticity, hyperelasticity,
  NLGEOM, fixed increments, applied load, energy print cards)

Also computes early-prefix snapshots (after 1, 2, and 3 cut-backs) to measure
how early in a solve each signal separates FIXABLE from NO_SOLUTION.
"""

from __future__ import annotations

import contextlib
import math
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from puzzle import progress
from puzzle.adapters.calculix.frd import read_frd

_NUM = r"([-+]?\d*\.?\d+(?:[eE][-+]?\d+)?)"
_RE_STEP = re.compile(r"^\s*STEP\s+(\d+)\s*$")
_RE_INC = re.compile(r"^\s*increment\s+(\d+)\s+attempt\s+(\d+)")
_RE_SIZE = re.compile(r"^\s*increment size\s*=\s*" + _NUM)
_RE_STEP_TIME = re.compile(r"^\s*actual step time\s*=\s*" + _NUM)
_RE_ITER = re.compile(r"^\s*iteration\s+(\d+)\s*$")
_RE_CONTACT = re.compile(r"Number of contact spring elements\s*=\s*(\d+)")
_RE_AVG = re.compile(r"^\s*time avg\. (forc|flux)\w*\s*=\s*" + _NUM)
_RE_RESID = re.compile(
    r"^\s*largest residual (?:force|flux)\s*=\s*"
    + _NUM
    + r"(?:\s+in node\s+(\d+)\s+and dof\s+(\d+))?"
)
_RE_INCR = re.compile(r"^\s*largest increment of (?:disp|temp)\w*\s*=\s*" + _NUM)
_RE_CORR = re.compile(
    r"^\s*largest correction to (?:disp|temp)\w*\s*=\s*"
    + _NUM
    + r"(?:\s+in node\s+(\d+)\s+and dof\s+(\d+))?"
)


@dataclass
class IterRecord:
    step: int
    inc: int
    att: int
    it: int
    inc_size: float | None
    step_time: float | None
    avg_force: float | None = None
    resid_abs: float | None = None
    resid_rel: float | None = None
    resid_node: int | None = None
    resid_dof: int | None = None
    disp_incr_abs: float | None = None
    corr_abs: float | None = None
    corr_rel: float | None = None
    corr_node: int | None = None
    corr_dof: int | None = None
    contact_el: int | None = None
    converged: bool = False


@dataclass
class IncRecord:
    step: int
    inc: int
    att: int
    inc_size: float | None
    step_time: float | None
    converged: bool
    iters: int
    disp_incr_abs: float | None
    last_resid_rel: float | None
    last_corr_rel: float | None
    contact_el_first: int | None
    contact_el_last: int | None
    contact_el_changes: int


def parse_solver_log(log_path: Path) -> dict[str, Any]:
    """Parse CalculiX's raw ``solver.log`` for iteration, increment, node, and message detail."""
    if not log_path.exists():
        return {"iters": [], "incs": [], "flags": {}, "messages": []}

    lines = log_path.read_text(encoding="utf-8", errors="replace").splitlines()
    iters: list[IterRecord] = []
    incs: list[IncRecord] = []
    messages: list[str] = []

    step = 0
    inc = 0
    att = 0
    inc_size: float | None = None
    step_time: float | None = None
    cur_iter: IterRecord | None = None
    cur_inc_iters: list[IterRecord] = []
    last_contact: int | None = None

    flags = {
        "has_negative_eigenvalue": False,
        "has_nonpositive_jacobian": False,
        "has_zero_pivot": False,
        "has_too_many_cutbacks": False,
        "has_inc_too_small": False,
        "has_fixed_diverge": False,
        "contact_stabilized_msgs": 0,
        "too_slow_msgs": 0,
        "divergence_msgs": 0,
    }

    def close_inc(converged: bool) -> None:
        nonlocal cur_inc_iters
        if inc <= 0 or not cur_inc_iters:
            cur_inc_iters = []
            return
        contacts = [r.contact_el for r in cur_inc_iters if r.contact_el is not None]
        changes = sum(1 for a, b in zip(contacts, contacts[1:], strict=False) if a != b)
        last = cur_inc_iters[-1]
        if converged:
            last.converged = True
        incs.append(
            IncRecord(
                step=step,
                inc=inc,
                att=att,
                inc_size=inc_size,
                step_time=step_time,
                converged=converged,
                iters=len(cur_inc_iters),
                disp_incr_abs=last.disp_incr_abs,
                last_resid_rel=last.resid_rel,
                last_corr_rel=last.corr_rel,
                contact_el_first=contacts[0] if contacts else None,
                contact_el_last=contacts[-1] if contacts else None,
                contact_el_changes=changes,
            )
        )
        cur_inc_iters = []

    for raw in lines:
        s = raw.strip()
        low = s.lower()
        if "negative eigenvalue" in low:
            flags["has_negative_eigenvalue"] = True
        if "nonpositive jacobian" in low:
            flags["has_nonpositive_jacobian"] = True
        if "zero pivot" in low or "singular" in low:
            flags["has_zero_pivot"] = True
        if "too many cutbacks" in low:
            flags["has_too_many_cutbacks"] = True
        if "increment size smaller than minimum" in low or "smaller than minimum" in low:
            flags["has_inc_too_small"] = True
        if "solution seems to diverge" in low:
            flags["has_fixed_diverge"] = True
        if "divergence allowed: number of contact elements stabilized" in low:
            flags["contact_stabilized_msgs"] += 1
        if low.startswith("too slow convergence"):
            flags["too_slow_msgs"] += 1
        if low.startswith("divergence;"):
            flags["divergence_msgs"] += 1
        if s.startswith(("*ERROR", "*WARNING")):
            messages.append(s)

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
            cur_iter = None
            continue
        if (m := _RE_SIZE.match(raw)) is not None:
            inc_size = float(m[1])
            continue
        if (m := _RE_STEP_TIME.match(raw)) is not None:
            step_time = float(m[1])
            continue
        if (m := _RE_ITER.match(raw)) is not None:
            cur_iter = IterRecord(
                step=step,
                inc=inc,
                att=att,
                it=int(m[1]),
                inc_size=inc_size,
                step_time=step_time,
                contact_el=last_contact,
            )
            iters.append(cur_iter)
            cur_inc_iters.append(cur_iter)
            continue
        if (m := _RE_CONTACT.search(raw)) is not None:
            last_contact = int(m[1])
            if cur_iter is not None:
                cur_iter.contact_el = last_contact
            continue
        if cur_iter is not None:
            if (m := _RE_AVG.match(raw)) is not None:
                cur_iter.avg_force = float(m[2])
            elif (m := _RE_RESID.match(raw)) is not None:
                cur_iter.resid_abs = float(m[1])
                cur_iter.resid_node = int(m[2]) if m[2] else None
                cur_iter.resid_dof = int(m[3]) if m[3] else None
                if cur_iter.avg_force:
                    cur_iter.resid_rel = abs(cur_iter.resid_abs) / abs(cur_iter.avg_force)
            elif (m := _RE_INCR.match(raw)) is not None:
                cur_iter.disp_incr_abs = float(m[1])
            elif (m := _RE_CORR.match(raw)) is not None:
                cur_iter.corr_abs = float(m[1])
                cur_iter.corr_node = int(m[2]) if m[2] else None
                cur_iter.corr_dof = int(m[3]) if m[3] else None
                if cur_iter.disp_incr_abs:
                    cur_iter.corr_rel = abs(cur_iter.corr_abs) / abs(cur_iter.disp_incr_abs)
            elif s == "convergence" or s.startswith("convergence;"):
                close_inc(True)
                cur_iter = None
    close_inc(False)
    return {"iters": iters, "incs": incs, "flags": flags, "messages": messages}


def parse_sta(sta_path: Path) -> list[dict[str, Any]]:
    """Parse CalculiX's ``.sta`` table."""
    if not sta_path.exists():
        return []
    rows = []
    for line in sta_path.read_text(encoding="utf-8", errors="replace").splitlines():
        parts = line.split()
        if len(parts) < 7 or not parts[0].isdigit():
            continue
        att_raw = parts[2]
        unconverged = att_raw.endswith("U")
        att = int(att_raw.rstrip("U"))
        rows.append(
            {
                "step": int(parts[0]),
                "inc": int(parts[1]),
                "att": att,
                "unconverged": unconverged,
                "iters": int(parts[3]),
                "tot_time": float(parts[4]),
                "step_time": float(parts[5]),
                "inc_time": float(parts[6]),
            }
        )
    return rows


def parse_deck_features(inp_path: Path) -> dict[str, Any]:
    """Detect deck characteristics from ``job.inp`` (no external metadata needed)."""
    if not inp_path.exists():
        return {}
    text = inp_path.read_text(encoding="utf-8", errors="replace")
    upper = text.upper()
    return {
        "has_contact": "*CONTACT PAIR" in upper,
        "has_friction": "*FRICTION" in upper,
        "has_plasticity": "*PLASTIC" in upper,
        "has_hyperelasticity": "*HYPERELASTIC" in upper,
        "has_nlgeom": "NLGEOM" in upper,
        "has_fixed_increments": "*STATIC, DIRECT" in upper,
        "has_weak_springs": "N_SPRING_GROUND" in upper,
        "has_energy_print": "*ENERGY PRINT" in upper or "*ENERGY FILE" in upper,
        "step_count": upper.count("*STEP"),
    }


def _classify_series(values: list[float]) -> dict[str, Any]:
    """Characterise a sequence of positive residuals: trend, oscillation, median log10 decay."""
    clean = [v for v in values if v is not None and math.isfinite(v)]
    if len(clean) < 2:
        return {
            "trend": "too_short",
            "oscillation_fraction": 0.0,
            "median_decades_per_iter": None,
            "first": clean[0] if clean else None,
            "last": clean[-1] if clean else None,
            "min": min(clean) if clean else None,
            "max": max(clean) if clean else None,
        }
    diffs = [b - a for a, b in zip(clean, clean[1:], strict=False)]
    turns = sum(1 for a, b in zip(diffs, diffs[1:], strict=False) if a * b < 0)
    osc = turns / max(len(diffs) - 1, 1) if len(diffs) >= 2 else 0.0
    ratios = [
        math.log10(max(a, 1e-30) / max(b, 1e-30))
        for a, b in zip(clean, clean[1:], strict=False)
        if a > 0 and b > 0
    ]
    med_rate = float(np.median(ratios)) if ratios else 0.0
    if len(clean) >= 6 and osc >= 0.65:
        trend = "swinging"
    elif clean[-1] > 1.5 * clean[0] and med_rate < -0.02:
        trend = "growing"
    elif clean[-1] < 0.5 * clean[0] and med_rate > 0.05:
        trend = "falling"
    elif abs(math.log10(max(clean[-1], 1e-30) / max(clean[0], 1e-30))) < 0.35:
        trend = "stalled"
    elif clean[-1] < clean[0]:
        trend = "falling_slowly"
    else:
        trend = "growing"
    return {
        "trend": trend,
        "oscillation_fraction": round(osc, 4),
        "median_decades_per_iter": round(med_rate, 4),
        "first": clean[0],
        "last": clean[-1],
        "min": min(clean),
        "max": max(clean),
    }


def _node_concentration(nodes: list[int | None]) -> dict[str, Any]:
    valid = [n for n in nodes if n is not None]
    if not valid:
        return {"concentration": None, "unique_nodes": 0, "top_node": None}
    counts = Counter(valid)
    top_node, top_n = counts.most_common(1)[0]
    return {
        "concentration": round(top_n / len(valid), 4),
        "unique_nodes": len(counts),
        "top_node": top_node,
    }


def _stiffness_and_extrapolation(conv_incs: list[IncRecord]) -> dict[str, Any]:
    """Compute du/dt stiffness decay and hyperbolic (Southwell-like) limit-load extrapolation."""
    if not conv_incs:
        return {
            "du_dt_initial": None,
            "du_dt_final": None,
            "stiffness_ratio": None,
            "extrapolated_limit_t": None,
            "ceiling_stalled": False,
            "load_gain_last3": None,
            "min_inc_size": None,
            "shrink_ratio": None,
        }
    last_step = conv_incs[-1].step
    step_incs = [c for c in conv_incs if c.step == last_step]
    rates: list[tuple[float, float]] = []
    for c in step_incs:
        if (
            c.inc_size
            and c.inc_size > 0
            and c.disp_incr_abs is not None
            and c.step_time is not None
        ):
            rates.append((c.step_time, c.disp_incr_abs / c.inc_size))

    du_dt_init = rates[0][1] if rates else None
    du_dt_final = rates[-1][1] if rates else None
    stiff_ratio = (
        round(du_dt_init / du_dt_final, 6)
        if du_dt_init is not None and du_dt_final and du_dt_final > 0
        else None
    )

    extrap_t: float | None = None
    if len(rates) >= 3:
        tail = rates[-min(5, len(rates)) :]
        ts = np.array([r[0] for r in tail], dtype=float)
        ks = np.array([1.0 / max(r[1], 1e-30) for r in tail], dtype=float)
        if np.ptp(ts) > 1e-9 and ks[-1] < ks[0]:
            slope, intercept = np.polyfit(ts, ks, 1)
            if slope < -1e-12:
                t_zero = float(-intercept / slope)
                if ts[-1] <= t_zero <= 5.0:
                    extrap_t = round(t_zero, 5)

    sizes = [c.inc_size for c in step_incs if c.inc_size is not None]
    min_size = min(sizes) if sizes else None
    init_size = sizes[0] if sizes else None
    shrink_ratio = (min_size / init_size) if (min_size and init_size) else None
    load_gain_last3 = (
        round(step_incs[-1].step_time - step_incs[-4].step_time, 6)
        if len(step_incs) >= 4
        and step_incs[-1].step_time is not None
        and step_incs[-4].step_time is not None
        else None
    )
    ceiling_stalled = bool(
        shrink_ratio is not None
        and shrink_ratio < 0.02
        and load_gain_last3 is not None
        and load_gain_last3 < 0.015
    )
    return {
        "du_dt_initial": du_dt_init,
        "du_dt_final": du_dt_final,
        "stiffness_ratio": stiff_ratio,
        "extrapolated_limit_t": extrap_t,
        "ceiling_stalled": ceiling_stalled,
        "load_gain_last3": load_gain_last3,
        "min_inc_size": min_size,
        "shrink_ratio": shrink_ratio,
    }


def _partial_frd_signals(workdir: Path, last_step: int, converged_count: int) -> dict[str, Any]:
    """Read partial or complete ``job.frd`` for displacement growth, reaction norm, and PEEQ spread.

    CalculiX appends an unconverged displacement dump as the final block when a
    step aborts; ``converged_count`` separates genuine converged increments from
    that aborted dump.
    """
    frd = workdir / "job.frd"
    out: dict[str, Any] = {
        "frd_exists": frd.exists(),
        "frd_total_steps_in_last": 0,
        "frd_converged_steps_in_last": 0,
        "u_max_first_conv_m": None,
        "u_max_last_conv_m": None,
        "u_max_aborted_m": None,
        "frd_stiffness_ratio": None,
        "reaction_norm_last_conv_n": None,
        "max_peeq_last_conv": None,
        "yielded_node_fraction": None,
        "max_slice_yielded_fraction": None,
    }
    if not frd.exists() or frd.stat().st_size == 0:
        return out
    try:
        res = read_frd(frd)
    except Exception:  # noqa: BLE001 - truncated .frd on aborted run
        return out
    if not res.steps:
        return out

    step_idx = last_step if any(s.index == last_step for s in res.steps) else res.steps[-1].index
    all_steps = [s for s in res.steps if s.index == step_idx]
    out["frd_total_steps_in_last"] = len(all_steps)

    if converged_count > 0:
        conv_steps = all_steps[:converged_count]
        aborted_steps = all_steps[converged_count:]
    else:
        conv_steps = []
        aborted_steps = all_steps

    out["frd_converged_steps_in_last"] = len(conv_steps)
    if aborted_steps:
        u_ab = aborted_steps[-1].fields.get("displacement")
        if u_ab is not None and len(u_ab.values):
            out["u_max_aborted_m"] = float(np.linalg.norm(u_ab.values[:, :3], axis=1).max())

    if not conv_steps:
        return out

    coords = _read_inp_coords(workdir / "job.inp")

    u_series: list[tuple[float, float]] = []
    for s in conv_steps:
        u = s.fields.get("displacement")
        if u is not None and len(u.values):
            umax = float(np.linalg.norm(u.values[:, :3], axis=1).max())
            u_series.append((float(s.value), umax))
    if u_series:
        out["u_max_first_conv_m"] = u_series[0][1]
        out["u_max_last_conv_m"] = u_series[-1][1]
        if len(u_series) >= 2:
            t0, u0 = u_series[0]
            t_prev, u_prev = u_series[-2]
            t_end, u_end = u_series[-1]
            # Handle multi-step total time offset cleanly
            base_t = max(t0 - (u_series[1][0] - t0), 0.0) if step_idx > 1 else 0.0
            dt0 = t0 - base_t
            s_init = u0 / dt0 if dt0 > 1e-12 else None
            s_end = (u_end - u_prev) / (t_end - t_prev) if (t_end - t_prev) > 1e-12 else None
            if s_init and s_end and s_end > 0:
                out["frd_stiffness_ratio"] = round(s_init / s_end, 6)

    last_conv = conv_steps[-1]
    rf = last_conv.fields.get("reaction_force")
    if rf is not None and len(rf.values):
        mag = np.linalg.norm(rf.values[:, :3], axis=1)
        active = mag > 1e-9 * max(float(mag.max()), 1.0)
        if active.any():
            out["reaction_norm_last_conv_n"] = float(
                np.linalg.norm(rf.values[active, :3].sum(axis=0))
            )

    # Read PEEQ from last converged step carrying it
    peeq = next(
        (
            s.fields["plastic_strain_equivalent"]
            for s in reversed(conv_steps)
            if "plastic_strain_equivalent" in s.fields
        ),
        None,
    )
    if peeq is not None and len(peeq.values):
        vals = peeq.values[:, 0]
        out["max_peeq_last_conv"] = float(vals.max())
        yielded = vals > 1e-4
        out["yielded_node_fraction"] = round(float(yielded.mean()), 4)
        if coords:
            pts = np.array(
                [coords[int(nid)] for nid in peeq.ids if int(nid) in coords], dtype=float
            )
            mask = np.array([int(nid) in coords for nid in peeq.ids], dtype=bool)
            if len(pts) >= 20:
                y_sub = yielded[mask]
                ext = np.ptp(pts, axis=0)
                axis = int(np.argmax(ext))
                lo, hi = float(pts[:, axis].min()), float(pts[:, axis].max())
                if hi > lo:
                    edges = np.linspace(lo, hi, 13)
                    best = 0.0
                    for a, b in zip(edges[:-1], edges[1:], strict=True):
                        in_slab = (pts[:, axis] >= a - 1e-9) & (pts[:, axis] <= b + 1e-9)
                        if in_slab.sum() >= 6:
                            best = max(best, float(y_sub[in_slab].mean()))
                    out["max_slice_yielded_fraction"] = round(best, 4)
    return out


def _read_inp_coords(inp_path: Path) -> dict[int, tuple[float, float, float]]:
    if not inp_path.exists():
        return {}
    coords: dict[int, tuple[float, float, float]] = {}
    in_node = False
    for line in inp_path.read_text(encoding="utf-8", errors="replace").splitlines():
        s = line.strip()
        if s.startswith("*"):
            in_node = s.upper().startswith("*NODE") and not s.upper().startswith("*NODE ")
            continue
        if in_node and s:
            parts = [p.strip() for p in s.split(",")]
            if len(parts) >= 4:
                with contextlib.suppress(ValueError):
                    coords[int(parts[0])] = (float(parts[1]), float(parts[2]), float(parts[3]))
    return coords


def _window_signals(
    iters: list[IterRecord],
    incs: list[IncRecord],
    deck: dict[str, Any],
) -> dict[str, Any]:
    """Compute core convergence signals over a prefix of (iters, incs)."""
    if not iters:
        return {}
    last_step = iters[-1].step
    step_incs = [c for c in incs if c.step == last_step]
    conv_incs = [c for c in step_incs if c.converged]
    cutbacks = sum(1 for c in step_incs if c.att > 1)

    last_key = (iters[-1].step, iters[-1].inc, iters[-1].att)
    last_att_iters = [r for r in iters if (r.step, r.inc, r.att) == last_key]
    last_inc_iters = [r for r in iters if r.step == last_key[0] and r.inc == last_key[1]]

    resid_stats = _classify_series([r.resid_rel for r in last_att_iters if r.resid_rel is not None])
    corr_stats = _classify_series([r.corr_rel for r in last_att_iters if r.corr_rel is not None])
    resid_loc = _node_concentration([r.resid_node for r in last_att_iters])
    corr_loc = _node_concentration([r.corr_node for r in last_att_iters])

    first_disp_inc = next(
        (c.disp_incr_abs for c in conv_incs if c.disp_incr_abs and c.disp_incr_abs > 0), None
    )
    last_disp_inc = max(
        (r.disp_incr_abs for r in last_att_iters if r.disp_incr_abs is not None), default=None
    )
    disp_blowup = (
        round(last_disp_inc / first_disp_inc, 3)
        if first_disp_inc and last_disp_inc is not None
        else None
    )
    max_disp_inc_any = max(
        (r.disp_incr_abs for r in iters if r.step == last_step and r.disp_incr_abs is not None),
        default=None,
    )

    c_seq = [r.contact_el for r in last_inc_iters if r.contact_el is not None]
    c_changes = sum(1 for a, b in zip(c_seq, c_seq[1:], strict=False) if a != b)
    c_diffs = [b - a for a, b in zip(c_seq, c_seq[1:], strict=False) if b != a]
    c_osc = sum(1 for a, b in zip(c_diffs, c_diffs[1:], strict=False) if a * b < 0)

    stiff = _stiffness_and_extrapolation(conv_incs)
    t_last = conv_incs[-1].step_time if conv_incs else 0.0

    all_sizes = [r.inc_size for r in iters if r.step == last_step and r.inc_size is not None]
    min_size_all = min(all_sizes) if all_sizes else None
    init_size_all = all_sizes[0] if all_sizes else None
    shrink_all = (min_size_all / init_size_all) if (min_size_all and init_size_all) else None

    return {
        "last_step": last_step,
        "t_last_converged": round(t_last, 6) if t_last is not None else 0.0,
        "converged_increments": len(conv_incs),
        "cutbacks": cutbacks,
        "total_iterations": len([r for r in iters if r.step == last_step]),
        "min_inc_size_all": min_size_all,
        "shrink_ratio_all": round(shrink_all, 8) if shrink_all is not None else None,
        "stiffness": stiff,
        "disp_incr_first_conv_m": first_disp_inc,
        "disp_incr_last_att_m": last_disp_inc,
        "disp_incr_max_any_m": max_disp_inc_any,
        "disp_blowup_ratio": disp_blowup,
        "resid_last_att": resid_stats,
        "corr_last_att": corr_stats,
        "resid_node_loc": resid_loc,
        "corr_node_loc": corr_loc,
        "contact_el_min": min(c_seq) if c_seq else None,
        "contact_el_max": max(c_seq) if c_seq else None,
        "contact_el_changes_last_inc": c_changes,
        "contact_el_oscillations_last_inc": c_osc,
        "has_contact": deck.get("has_contact", False),
    }


def extract_signals(workdir: Path) -> dict[str, Any]:
    """Extract all convergence signals from a CalculiX run folder."""
    events = progress.read(workdir)
    st = progress.state(events)
    diags = [{"code": d.code, "text": d.text} for d in progress.diagnose(events)]
    msg_codes = sorted({e.code for e in events if isinstance(e, progress.Message) and e.code})

    parsed = parse_solver_log(workdir / "solver.log")
    sta = parse_sta(workdir / "job.sta")
    deck = parse_deck_features(workdir / "job.inp")

    iters: list[IterRecord] = parsed["iters"]
    incs: list[IncRecord] = parsed["incs"]
    full = _window_signals(iters, incs, deck)
    frd = _partial_frd_signals(
        workdir,
        last_step=full.get("last_step", 1),
        converged_count=full.get("converged_increments", 0),
    )

    early: dict[str, Any] = {}
    if iters:
        last_step = iters[-1].step
        seen_cb = 0
        cb_marks: dict[int, tuple[int, int]] = {}
        seen_att: set[tuple[int, int]] = set()
        for idx, r in enumerate(iters):
            if r.step != last_step:
                continue
            key = (r.inc, r.att)
            if r.att > 1 and key not in seen_att:
                seen_att.add(key)
                seen_cb += 1
                if seen_cb in (1, 2, 3):
                    end_idx = idx
                    while (
                        end_idx + 1 < len(iters)
                        and iters[end_idx + 1].step == last_step
                        and (iters[end_idx + 1].inc, iters[end_idx + 1].att) == key
                    ):
                        end_idx += 1
                    cb_marks[seen_cb] = (end_idx + 1, seen_cb)
        for k, (n_it, _) in cb_marks.items():
            sub_iters = iters[:n_it]
            last_it = sub_iters[-1]
            sub_incs = [
                c
                for c in incs
                if (c.step, c.inc, c.att) <= (last_it.step, last_it.inc, last_it.att)
            ]
            snap = _window_signals(sub_iters, sub_incs, deck)
            snap["iter_fraction_of_run"] = round(n_it / max(len(iters), 1), 3)
            early[f"after_cutback_{k}"] = snap

    return {
        "puzzle_events": {
            "summary": progress.summary(events),
            "status_line": st.line(),
            "fraction": st.fraction(),
            "failed": st.failed,
            "cutbacks": st.cutbacks,
            "iterations": st.iterations,
            "equations": st.equations,
            "diagnoses": diags,
            "message_codes": msg_codes,
        },
        "deck": deck,
        "log_flags": parsed["flags"],
        "sta_rows": len(sta),
        "sta_unconverged_rows": sum(1 for r in sta if r["unconverged"]),
        "signals": full,
        "frd": frd,
        "early": early,
    }
