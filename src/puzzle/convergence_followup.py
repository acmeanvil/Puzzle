"""Follow-up solves that settle what a convergence assessment could not (ADR 0054).

`convergence_assess.assess` often says, rightly, "can't tell yet" and names a next step
by code. `run` takes that step: one cheap variant of the study, solved on a copy of the
project into its own folder (`.puzzle/runs/followups/...`, never the study's newest
attempt), read, and judged, so an agent can tell a problem that can converge from one
that never will. The project, the study and its stored results are never changed.

Each follow-up says whether it changes only numerics (then a finished solve shows that a
solution exists for the study's own physics) or the physics (then it shows something
else, said in `settles`). A finished follow-up is itself assessed: one that jumped to a
far state, or whose springs carry the load, proves nothing.

Displacement control is the one follow-up whose answer is a number: the peak reaction a
prescribed movement of the loaded face reaches. It differed from the true force limit by
about 2 % either way on the measured cases (docs/convergence-evidence.md, Corrections
after review), so a wanted load within `TOO_CLOSE` of the peak is too close to call.
"""

from __future__ import annotations

import copy
import math
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from puzzle.errors import PuzzleError

# A wanted load within this fraction of the displacement-driven peak is too close to
# call: the peak differed from the force limit by about 2 % in either direction.
TOO_CLOSE = 0.05
# A reaction this far below its largest value, after it, shows the peak was passed.
PEAK_DROP = 0.01
# A peak below this share of the wanted load is no resistance at all, not a capacity.
NO_RESISTANCE = 1e-3
# The last three reactions within this fraction of each other: a plateau.
PLATEAU = 0.005
# The movement prescribed: this many times the linear estimate of the loaded face's
# movement at the full load, and at least this share of the model's size.
MOVEMENT_FACTOR = 8.0
MOVEMENT_MIN_SHARE = 0.01
# Increments for the stepping follow-ups.
AUTO_INCREMENTS = 20
FINER_FACTOR = 4
# A load fraction reached within this of the original's: standing still.
STILL = 0.01
# A finished state this close to the original's (displacements, reactions): the same.
SAME_STATE = 0.2
# Nodal reactions no larger than this are taken as round-off, N.
TINY_FORCE = 1e-9
# Weak springs carrying more than this share of the load path hold the body up.
SPRING_SHARE = 1e-3
# The default time limit of a follow-up solve, s.
TIMEOUT_S = 600.0

SUPPORTS = frozenset({"fixed", "elastic_support", "compression_only_support",
                      "symmetry", "antisymmetry"})  # fmt: skip
STEP_CONTROLS = ("min_increment", "initial_increment", "fixed_increments", "max_iterations",
                 "tolerance")  # fmt: skip
SOLVER_CONTROLS = ("cutbacks", "cutback_factor", "increase_factor", "reduce_after",
                   "divergence_check_after")  # fmt: skip

# What each follow-up changes, and what kind of change it is.
FOLLOWUPS: dict[str, dict[str, str]] = {
    "auto_stepping": {
        "kind": "numerics",
        "changes": "fixed increments off and at least 20 automatic increments in the "
        "failing step, so CalculiX may cut back",
        "use": "a run with fixed increments that never cut back (try_auto_stepping)",
    },
    "default_controls": {
        "kind": "numerics",
        "changes": "the study's own limits on step size, cut-backs, iterations and "
        "tolerance removed (Puzzle's and CalculiX's defaults), fixed increments off",
        "use": "the study's own tight controls stopped it (restore_step_controls)",
    },
    "smaller_steps": {
        "kind": "numerics",
        "changes": "four times as many increments, automatic, in every solve step",
        "use": "a finished run that may have jumped or tunnelled (verify_finer_increments); "
        "a failed one to see whether the load reached moves at all",
    },
    "displacement_control": {
        "kind": "physics",
        "changes": "the one force rising in the failing step replaced by a prescribed "
        "movement of its face along the force, well past the linear estimate",
        "use": "a load limit (check_capacity_disp_control): the peak the part can carry",
    },
    "weak_springs": {
        "kind": "physics",
        "changes": "weak springs to ground on bodies held only by sliding contact "
        "(weak_springs auto; always when the study had auto already)",
        "use": "a body flying off at the first increment with contact (try_weak_springs)",
    },
    "first_order_elements": {
        "kind": "discretisation",
        "changes": "first-order elements (element_order 1) on the study's mesh recipe",
        "use": "a stall on one node with healthy overall stiffness (try_linear_elements)",
    },
    "softer_contact": {
        "kind": "numerics",
        "changes": "every sliding contact's stiffness 'fast' (a softer penalty) and 20 "
        "automatic increments",
        "use": "contact chattering (try_softer_contact)",
    },
    "buckling": {
        "kind": "physics",
        "changes": "a linear buckling step (three modes) of the failing step's loads in "
        "place of the static steps",
        "use": "a geometric limit (check_buckling): whether the loads pass a linear buckling load",
    },
}

# The assessment's next step → the follow-up that takes it.
BY_CODE = {
    "try_auto_stepping": "auto_stepping",
    "restore_step_controls": "default_controls",
    "check_capacity_disp_control": "displacement_control",
    "try_weak_springs": "weak_springs",
    "try_linear_elements": "first_order_elements",
    "try_softer_contact": "softer_contact",
    "verify_finer_increments": "smaller_steps",
    "check_buckling": "buckling",
}


@dataclass
class Plan:
    """A follow-up made: the copy to solve and what was changed on it."""

    name: str
    project: Any
    study: Any
    changed: list[str]
    details: dict[str, Any] = field(default_factory=dict)


def _refuse(message: str, *, offered: list[str] | None = None, code: str = "unsupported"):
    return PuzzleError(message, code=code, details={"offered": offered or []})


# --- scope and the original attempt ------------------------------------------------


def check_scope(project, study) -> None:
    """CalculiX static (stationary) structural studies only, unswept."""
    from puzzle.model.schema import Component

    if study.solver != "calculix":
        raise _refuse(f"follow-ups cover CalculiX static non-linear studies only; "
                      f"'{study.name}' runs on {study.solver}")  # fmt: skip
    steps = study.solve_steps()
    if not steps or any(s.type != "stationary" for s in steps):
        raise _refuse(f"follow-ups cover static (stationary) steps only; '{study.name}' has "
                      + ", ".join(sorted({s.type for s in steps}) or {"no steps"}))  # fmt: skip
    if study.sweeps():
        raise _refuse(f"'{study.name}' is a sweep: run a follow-up on one point's copy")
    comp = project.objects.get(study.component)
    if not isinstance(comp, Component) or not any(
        p.type == "solid_mechanics" for p in comp.physics
    ):
        raise _refuse(f"'{study.name}' solves no solid mechanics")


def original(root: Path, project, study) -> tuple[Path | None, list, Any]:
    """The study's newest attempt (folder, events) and its assessment."""
    from puzzle import convergence_assess, progress

    folder = progress.latest_attempt_folder(root, study.name)
    events = progress.read(folder) if folder is not None else []
    if not events:
        raise PuzzleError(f"study '{study.name}' has no attempt to follow up: run it first",
                          code="not_found")  # fmt: skip
    assessed = convergence_assess.assess(
        events,
        folder,
        solver=study.solver,
        project=project,
        study=study,
        has_contact=_has_contact(project, study),
    )
    return folder, events, assessed


def _has_contact(project, study) -> bool | None:
    comp = project.objects.get(study.component)
    if comp is None:
        return None
    sliding = {"frictionless", "frictional", "rough", "no_separation"}
    return any(c.type in sliding for c in comp.contacts)


def choose(assessed, project=None, study=None) -> tuple[str | None, str]:
    """The follow-up worth running after an assessment, and why (None: nothing is)."""
    code = (assessed.next_step or {}).get("code", "none")
    if assessed.verdict == "converged" or code in ("none", "wait"):
        return None, ("nothing to settle: " + (assessed.summary or "the run converged"))
    if code == "check_contact_results" and assessed.cause == "weak_springs_carry":
        return "displacement_control", (
            "the weak springs carried the load: a prescribed "
            "movement measures what the contact can carry"
        )
    name = BY_CODE.get(code)
    if name is None:
        return None, (f"the assessment's next step ({code}) is not a solve: "
                      + (assessed.next_step or {}).get("action", ""))  # fmt: skip
    return name, FOLLOWUPS[name]["use"]


# --- making the copy ---------------------------------------------------------------


def _failing_step(events, study) -> int:
    """The study's solve step (1-based) the attempt stopped in, or its last."""
    from puzzle.progress import Step, state

    n = len(study.solve_steps())
    steps = [e for e in events if isinstance(e, Step)]
    if steps and steps[-1].of != n:
        return 0  # the deck's steps aren't the study's (a preload step put in front)
    st = state(events)
    k = st.step or (steps[-1].number if steps else n)
    return min(max(int(k), 1), n)


def _step_indices(study) -> list[int]:
    """Each solve step's index in `study.steps`."""
    from puzzle.model.schema import SolveStep

    return [i for i, s in enumerate(study.steps) if isinstance(s, SolveStep)]


def _is_support(f) -> bool:
    if f.type in SUPPORTS:
        return True
    if f.type in ("displacement", "remote_displacement"):
        return all(abs(q.to_si()) == 0 for q in f.values.values()) and not f.fields
    return False


def rising_loads(project, study, k: int) -> list:
    """The loads that rise in solve step `k`: active there and not in the step before."""
    comp = project.objects.get(study.component)
    out = []
    for ph in comp.physics:
        if ph.type != "solid_mechanics":
            continue
        for f in ph.features:
            if _is_support(f) or not f.active(k):
                continue
            if k > 1 and f.active(k - 1):
                continue
            out.append(f)
    return out


def _copy(project, study):
    p = copy.deepcopy(project)
    return p, p.objects[study.id]


def _set_steps(study, update) -> list[str]:
    """Apply `update(settings) -> words` to each solve step's settings."""
    changed = []
    for n, i in enumerate(_step_indices(study), start=1):
        s = study.steps[i]
        settings = dict(s.settings)
        words = update(n, settings)
        if words:
            study.steps[i] = s.model_copy(update={"settings": settings})
            changed.append(f"step {n}: {words}")
    return changed


def make(name: str, project, study, *, events=None, folder=None, assessed=None,
         movement: float | None = None) -> Plan:  # fmt: skip
    """The copy a follow-up solves; refused (`unsupported`, with `offered`) when it
    can't be made for this study."""
    if name not in FOLLOWUPS:
        raise PuzzleError(f"no follow-up '{name}'", code="invalid",
                          details={"followups": sorted(FOLLOWUPS)})  # fmt: skip
    p, st = _copy(project, study)
    k = _failing_step(events or [], study) if events else len(study.solve_steps())
    if name in ("auto_stepping", "default_controls", "softer_contact", "smaller_steps"):
        return _stepping(name, p, st, k)
    if name == "weak_springs":
        before = st.weak_springs
        st.weak_springs = "always" if before == "auto" else "auto"
        if _has_contact(p, st) is not True:
            raise _refuse("weak springs act on bodies held by sliding contact; this study "
                          "has none", offered=["auto_stepping"])  # fmt: skip
        return Plan(name, p, st, [f"weak_springs {before} -> {st.weak_springs}"])
    if name == "first_order_elements":
        from puzzle.model.schema import Component, MeshRecipe

        comp = p.objects[st.component]
        recipe = p.objects.get(comp.mesh) if isinstance(comp, Component) else None
        if not isinstance(recipe, MeshRecipe):
            raise _refuse("the study's component has no mesh recipe to change")
        if recipe.element_order == 1:
            raise _refuse("the mesh is first order already", offered=["smaller_steps"])
        p.objects[recipe.id] = recipe.model_copy(update={"element_order": 1})
        return Plan(name, p, st, [f"mesh recipe '{recipe.name}': element_order 2 -> 1"])
    if name == "buckling":
        return _buckling(p, st, k)
    return _displacement_control(p, st, k, events or [], folder, movement)


def _stepping(name: str, p, st, k: int) -> Plan:
    changed: list[str] = []
    if name == "auto_stepping":

        def update(n, s):
            if n != k and not s.get("fixed_increments"):
                return ""
            was = s.get("increments")
            s["fixed_increments"] = False
            s["increments"] = max(int(was or 1), AUTO_INCREMENTS)
            s.pop("min_increment", None)
            return f"fixed_increments false, increments {was or 'default'} -> {s['increments']}"

        changed = _set_steps(st, update)
    elif name == "default_controls":

        def update(n, s):
            gone = [key for key in STEP_CONTROLS if key in s]
            for key in gone:
                s.pop(key)
            return ("removed " + ", ".join(gone)) if gone else ""

        changed = _set_steps(st, update)
        own = dict(st.solver_settings.get("calculix", {}))
        gone = [key for key in SOLVER_CONTROLS if key in own]
        for key in gone:
            own.pop(key)
        if gone:
            st.solver_settings = {**st.solver_settings, "calculix": own}
            changed.append("CalculiX settings removed: " + ", ".join(gone))
        if st.expert_settings.get("calculix"):
            st.expert_settings = {k_: v for k_, v in st.expert_settings.items()
                                  if k_ != "calculix"}  # fmt: skip
            changed.append("CalculiX expert cards removed")
        if not changed:
            raise _refuse(
                "the study sets no step controls of its own: its controls are the defaults already",
                offered=["auto_stepping", "smaller_steps"],
            )
    elif name == "smaller_steps":

        def update(n, s):
            was = int(s.get("increments") or 1)
            s["increments"] = max(was * FINER_FACTOR, AUTO_INCREMENTS if was == 1 else 0)
            s["fixed_increments"] = False
            s.pop("min_increment", None)
            return f"increments {was} -> {s['increments']}, automatic"

        changed = _set_steps(st, update)
    elif name == "softer_contact":
        comp = p.objects[st.component]
        sliding = {"frictionless", "frictional", "rough", "no_separation"}
        contacts = list(comp.contacts)
        softened = []
        for i, c in enumerate(contacts):
            if c.type in sliding and c.stiffness != "fast":
                contacts[i] = c.model_copy(update={"stiffness": "fast"})
                softened.append(i)
                changed.append(f"contact '{c.name}': stiffness {c.stiffness} -> fast")
        if not changed:
            raise _refuse("no sliding contact to soften", offered=["auto_stepping"])
        p.objects[comp.id] = comp.model_copy(update={"contacts": contacts})

        def update(n, s):
            if n != k:
                return ""
            was = s.get("increments")
            s["fixed_increments"] = False
            s["increments"] = max(int(was or 1), AUTO_INCREMENTS)
            return f"increments {was or 'default'} -> {s['increments']}, automatic"

        changed += _set_steps(st, update)
        return Plan(name, p, st, changed, {"contacts": softened})
    if not changed:
        raise _refuse("nothing to change for this follow-up", offered=["smaller_steps"])
    return Plan(name, p, st, changed)


def _buckling(p, st, k: int) -> Plan:
    from puzzle.model.schema import SolveStep

    if _has_contact(p, st):
        raise _refuse("a linear buckling step can't take sliding contacts",
                      offered=["displacement_control", "smaller_steps"])  # fmt: skip
    if k == 0:
        raise _refuse("the attempt's steps don't match the study's (a preload step)")
    comp = p.objects[st.component]
    physics = []
    for ph in comp.physics:
        if ph.type == "solid_mechanics":
            feats = [f.model_copy(update={"steps": []}) for f in ph.features if f.active(k)]
            ph = ph.model_copy(update={"features": feats})
        physics.append(ph)
    p.objects[comp.id] = comp.model_copy(update={"physics": physics})
    st.steps = [SolveStep(type="buckling", settings={"modes": 3})]
    return Plan("buckling", p, st, [f"the static steps replaced by one linear buckling step "
                                    f"(3 modes) of step {k}'s loads"])  # fmt: skip


def _displacement_control(p, st, k: int, events, folder, movement) -> Plan:
    from puzzle.model.schema import Quantity

    others = ["smaller_steps"] + (["buckling"] if not _has_contact(p, st) else [])
    if k == 0:
        raise _refuse(
            "the attempt's steps don't match the study's (a preload step was put "
            "in front), so the rising load can't be found",
            offered=others,
        )
    if p.transfers_into(st.id):
        raise _refuse("the study takes transferred fields (a temperature change among "
                      "them, perhaps): a prescribed movement can't stand in for those",
                      offered=others)  # fmt: skip
    loads = rising_loads(p, st, k)
    if len(loads) != 1:
        names = ", ".join(f"{f.type} on {f.selection}" for f in loads) or "none"
        raise _refuse(f"displacement control replaces one force; step {k} raises "
                      f"{len(loads)} loads at once ({names}), and swapping one would change "
                      "the problem", offered=others)  # fmt: skip
    load = loads[0]
    if load.type != "force":
        what = {
            "pressure": "a pressure follows the surface and spreads over it",
            "body_temperature": "a temperature change is not a load on a face",
        }
        raise _refuse(f"displacement control replaces a force on a face; {load.type} on "
                      f"{load.selection} can't be replaced this way ("
                      + what.get(load.type, "it is not a force on a face") + ")",
                      offered=others)  # fmt: skip
    if load.axes is not None or load.fields or load.amplitude is not None or load.when:
        raise _refuse(
            "the force is in local axes, from a field, follows an amplitude or a "
            "toggle: a prescribed movement can't follow it",
            offered=others,
        )
    vec = {c: q.to_si() for c, q in load.values.items() if c in ("x", "y", "z")}
    nonzero = {c: v for c, v in vec.items() if abs(v) > 0}
    if len(nonzero) != 1:
        raise _refuse(
            "the force is not along one global axis: a prescribed movement along "
            "it would also hold the face across it",
            offered=others,
        )
    ((axis, wanted),) = nonzero.items()
    size = movement
    estimate = _linear_movement(events, folder)
    model = _model_size(folder)
    if size is None:
        size = max(MOVEMENT_FACTOR * estimate if estimate else 0.0,
                   MOVEMENT_MIN_SHARE * model if model else 0.0)  # fmt: skip
        if size <= 0:
            raise _refuse(
                "the attempt holds no displacement to size the movement from: give `movement` (m)",
                offered=others,
                code="invalid",
            )
    comp = p.objects[st.component]
    physics = []
    for ph in comp.physics:
        if ph.type == "solid_mechanics":
            feats = []
            for f in ph.features:
                if f is load or (
                    f.type == "force"
                    and f.selection == load.selection
                    and f.values == load.values
                    and f.steps == load.steps
                ):
                    f = f.model_copy(update={
                        "type": "displacement",
                        "values": {axis: Quantity(value=math.copysign(size, wanted),
                                                  unit="m")}})  # fmt: skip
                feats.append(f)
            ph = ph.model_copy(update={"features": feats})
        physics.append(ph)
    p.objects[comp.id] = comp.model_copy(update={"physics": physics})

    def update(n, s):
        if n != k:
            return ""
        was = s.get("increments")
        s["fixed_increments"] = False
        s["increments"] = max(int(was or 1), 30)
        s.pop("min_increment", None)
        return f"increments {was or 'default'} -> {s['increments']}, automatic"

    changed = [
        f"force {wanted:g} N along {axis} on {load.selection} (step {k}) replaced by "
        f"a prescribed movement of {math.copysign(size, wanted):.4g} m along {axis}"
    ]
    changed += _set_steps(st, update)
    return Plan("displacement_control", p, st, changed,
                {"selection": load.selection, "axis": axis, "wanted_n": abs(wanted),
                 "sign": math.copysign(1.0, wanted), "step": k, "movement_m": size,
                 "linear_estimate_m": estimate})  # fmt: skip


def _linear_movement(events, folder) -> float | None:
    """The largest movement at the full load if the start stayed linear: the first
    converged increment's largest displacement increment over its size."""
    from puzzle.progress import Converged, Increment, Iteration

    size = du = None
    for e in events:
        if isinstance(e, Increment) and size is None:
            size, end = e.size, e.end_time
        elif isinstance(e, Iteration) and e.disp_increment is not None and size is not None:
            du = e.disp_increment
        elif isinstance(e, Converged) and du is not None and size:
            return du / size * (end or 1.0)
    return None


def _model_size(folder) -> float | None:
    """The bounding-box diagonal of the nodes in the attempt's `job.inp`."""
    if folder is None or not (Path(folder) / "job.inp").is_file():
        return None
    lo = [math.inf] * 3
    hi = [-math.inf] * 3
    inside = False
    try:
        with (Path(folder) / "job.inp").open(encoding="utf-8", errors="replace") as f:
            for line in f:
                if line.startswith("*"):
                    up = line.upper()
                    inside = up.startswith("*NODE") and not up.startswith("*NODE ")
                    continue
                if inside:
                    parts = line.split(",")
                    if len(parts) >= 4:
                        try:
                            xyz = [float(v) for v in parts[1:4]]
                        except ValueError:
                            continue
                        lo = [min(a, b) for a, b in zip(lo, xyz, strict=True)]
                        hi = [max(a, b) for a, b in zip(hi, xyz, strict=True)]
    except OSError:
        return None
    if not math.isfinite(lo[0]):
        return None
    return math.dist(lo, hi) or None


# --- solving -----------------------------------------------------------------------


def folder_for(root: Path, study, name: str) -> Path:
    """A fresh folder for a follow-up: under `followups/`, so `progress.latest_attempt`
    (which reads `<runs>/<study>-*`) never takes it for the study's own attempt."""
    from puzzle.commands.session import fresh_folder, slug
    from puzzle.project.layout import WORK_DIR

    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    return fresh_folder(Path(root) / WORK_DIR / "followups" / f"{slug(study.name)}-{name}-{stamp}")


def solve(plan: Plan, root: Path, workdir: Path, *, timeout_s=None, on_output=None,
          on_event=None, cancel=None) -> dict[str, Any]:  # fmt: skip
    """Solve the copy (never stored, never reused): what happened."""
    from puzzle.solve import run_study

    started = time.perf_counter()
    out: dict[str, Any] = {"finished": False, "error": None, "run": None}
    try:
        out["run"] = run_study(plan.project, plan.study.id, root, workdir, store=None,
                               reuse=False, timeout_s=timeout_s or TIMEOUT_S,
                               on_output=on_output, on_event=on_event, cancel=cancel)  # fmt: skip
        out["finished"] = True
    except PuzzleError as exc:
        if exc.code == "stopped":
            raise
        out["error"] = {"code": exc.code, "message": str(exc.message)[:400]}
    out["seconds"] = round(time.perf_counter() - started, 2)
    return out


# --- reading -----------------------------------------------------------------------


def _solver_seconds(folder) -> float | None:
    """A run folder's solver wall time: from its deck to its last log line."""
    if folder is None:
        return None
    try:
        deck = (Path(folder) / "job.inp").stat().st_mtime
        last = max((Path(folder) / n).stat().st_mtime for n in ("solver.log", "progress.jsonl")
                   if (Path(folder) / n).exists())  # fmt: skip
    except (OSError, ValueError):
        return None
    return round(max(last - deck, 0.0), 2)


def _t_reached(assessed) -> float | None:
    for e in assessed.evidence:
        if e.name == "load_fraction_reached":
            return float(e.value)
    return None


def _last_fields(folder) -> dict[str, Any]:
    """The last displacement and reaction fields in a run folder's `job.frd`, by name."""
    if folder is None or not (Path(folder) / "job.frd").is_file():
        return {}
    from puzzle.adapters.calculix.frd import read_frd

    out: dict[str, Any] = {}
    try:
        for s in reversed(read_frd(Path(folder) / "job.frd").steps):
            for name in ("displacement", "reaction_force"):
                f = s.fields.get(name)
                if name not in out and f is not None and len(f.values):
                    out[name] = f
    except Exception:  # noqa: BLE001 - a cut-off file gives no fields, not an error
        return {}
    return out


def _largest(f) -> float | None:
    import numpy as np

    return None if f is None else float(np.linalg.norm(f.values[:, :3], axis=1).max())


def reaction_curve(folder, selection: str, axis: str, step: int, sign: float) -> list[float]:
    """The reaction CalculiX printed for `selection` at each converged increment of deck
    step `step`, along the force (N): its own totals (`job.dat`), so a failed run's
    converged increments count too."""
    import json

    from puzzle.adapters.calculix.inp import read_totals

    folder = Path(folder)
    dat, marker = folder / "job.dat", folder / "job.totals.json"
    if not dat.is_file() or not marker.is_file():
        return []
    sets = json.loads(marker.read_text(encoding="utf-8"))
    names = [s for s, sel in sets.items() if sel == selection]
    if not names:
        return []
    i = "xyz".index(axis)
    out = []
    for k, _t, totals in read_totals(dat.read_text(encoding="utf-8", errors="replace")):
        if k == step and names[0] in totals:
            out.append(sign * float(totals[names[0]][i]))
    return out


def read_peak(curve: list[float]) -> dict[str, Any]:
    """The largest reaction and whether the curve shows it was passed (a drop after it)
    or reached (a plateau at its end)."""
    if not curve:
        return {"peak_n": None, "passed": False, "plateau": False, "points": 0}
    peak = max(curve)
    at = curve.index(peak)
    dropped = peak > 0 and at < len(curve) - 1 and min(curve[at:]) < (1 - PEAK_DROP) * peak
    tail = curve[-3:]
    flat = (len(curve) >= 4 and peak > 0
            and (max(tail) - min(tail)) <= PLATEAU * peak)  # fmt: skip
    return {"peak_n": peak, "passed": bool(dropped), "plateau": bool(flat),
            "points": len(curve), "last_n": curve[-1]}  # fmt: skip


def spring_share(run) -> float | None:
    """The weak springs' share of the load path at the last step of a finished run."""
    import numpy as np

    if run is None:
        return None
    try:
        step = run.results.steps[-1]
    except Exception:  # noqa: BLE001
        return None
    springs = step.fields.get("weak_spring_force")
    if springs is None:
        return 0.0
    carried = float(np.linalg.norm(springs.values[:, :3], axis=1).sum())
    rf = step.fields.get("reaction_force")
    path = 0.0
    if rf is not None and len(rf.values):
        keep = ~np.isin(rf.ids, springs.ids)
        mags = np.linalg.norm(rf.values[keep, :3], axis=1)
        path = 0.5 * float(np.nansum(mags))  # supports push back as much as loads push
    return carried / (carried + path) if carried + path > 0 else 0.0


def _verdict(verdict, confidence, cause, summary, **numbers) -> dict[str, Any]:
    return {"verdict": verdict, "confidence": confidence, "cause": cause, "summary": summary,
            "numbers": {k: v for k, v in numbers.items() if v is not None}}  # fmt: skip


def _cap(conf: str | None, top: str) -> str | None:
    order = ["low", "medium", "high"]
    if conf is None:
        return None
    return order[min(order.index(conf), order.index(top))]


def judge(name: str, plan: Plan, solved: dict, before, after, *, folder_before=None,
          folder_after=None) -> dict[str, Any]:  # fmt: skip
    """What the follow-up settles: settled, not_settled, the revised verdict, next."""
    kind = FOLLOWUPS[name]["kind"]
    done = solved["finished"]
    av, ac = after.verdict, after.confidence
    t_before, t_after = _t_reached(before), _t_reached(after)
    clean = done and av == "converged"
    suspect = done and av == "converged_suspect"
    nums = {"load_fraction_before": t_before, "load_fraction_after": t_after}
    if solved.get("error") and solved["error"]["code"] == "timeout":
        return {"settled": "nothing: the follow-up ran out of time",
                "not_settled": "whether a solution exists",
                "revised": _verdict("cant_tell_yet", "low", "followup_timeout",
                                    "Still can't tell: the follow-up hit its time limit.",
                                    **nums)}  # fmt: skip
    if name == "buckling":  # `after` is the original's assessment: read the load factor
        return _judge_buckling(solved, before, nums)
    if suspect:
        return {"settled": "nothing: the follow-up finished on a suspect state ("
                + after.cause + "), which proves no solution exists",
                "not_settled": "whether the study has a solution",
                "revised": _verdict("cant_tell_yet", "low", "followup_suspect",
                                    "Still can't tell: " + after.summary, **nums)}  # fmt: skip
    if name == "displacement_control":
        return _judge_capacity(plan, solved, before, after, folder_after, nums)
    if name == "weak_springs":
        return _judge_springs(solved, before, after, nums)
    if name == "smaller_steps" and before.verdict in ("converged_suspect", "converged"):
        return _judge_branch(solved, before, after, folder_before, folder_after, nums)
    # Numerics (and the first-order discretisation): a clean finish shows a solution.
    if clean:
        limit_cause = before.cause in ("plastic_collapse", "load_limit", "limit_point",
                                       "friction_overload")  # fmt: skip
        if name == "first_order_elements" and (before.verdict == "likely_no_solution"
                                               or limit_cause):  # fmt: skip
            return {"settled": "first-order elements carry the load",
                    "not_settled": "whether the study's own elements can: first-order "
                    "tetrahedra are stiffer (they lock in bending and near incompressibility) "
                    "and raise a collapse load, so near a limit this proves nothing",
                    "revised": _verdict("cant_tell_yet", "low", before.cause,
                                        "Still can't tell: the run had collapsed globally, "
                                        "and stiffer elements finishing doesn't overturn that.",
                                        **nums),
                    "next_followup": "displacement_control"}  # fmt: skip
        conf = "high" if kind == "numerics" and name != "softer_contact" else "medium"
        what = {"numerics": "a static solution exists for the study's own physics on its "
                "own mesh; only the solver's stepping kept it from it",
                "discretisation": "a static solution exists for this physics on first-order "
                "elements; the second-order elements folded locally"}[kind]  # fmt: skip
        if name == "softer_contact":
            what = (
                "a static solution exists with a softer contact penalty (more "
                "penetration, the same physics otherwise)"
            )
        return {"settled": what,
                "not_settled": "whether the results are accurate: check the mesh and, for "
                "first-order elements, their stiffness" if kind != "numerics" else
                "whether the results are accurate (a mesh check is separate)",
                "revised": _verdict("likely_fixable", conf, f"fixed_by_{name}",
                                    f"Likely fixable: the follow-up ({FOLLOWUPS[name]['changes']})"
                                    " converged cleanly.", **nums)}  # fmt: skip
    # It failed again.
    moved = t_before is not None and t_after is not None and abs(t_after - t_before) > STILL
    nums["moved"] = moved
    if av in ("likely_no_solution", "likely_fixable") and kind == "numerics":
        conf = _cap(ac, "high" if before.cause == "fixed_increments" else "medium")
        return {
            "settled": "with the stepping freed the run shows its own evidence: " + after.summary,
            "not_settled": "anything the assessment of the follow-up itself leaves open",
            "revised": _verdict(av, conf, after.cause, after.summary, **nums),
            "next_followup": "displacement_control" if av == "likely_no_solution" else None,
        }
    still = (
        ""
        if moved
        else (
            " It stopped at the same load fraction; standing still is not "
            "proof by itself (a distorted element also stops at one load)."
        )
    )
    keep = before.verdict if before.verdict in ("likely_no_solution", "likely_fixable") else None
    return {"settled": "the follow-up failed too" + (" at a different load" if moved else ""),
            "not_settled": "whether a solution exists: the follow-up's own reading is '"
            + av + "'." + still,
            "revised": _verdict(keep or "cant_tell_yet", _cap(before.confidence, "medium")
                                if keep else "low", before.cause,
                                ("Unchanged: " + before.summary) if keep else
                                "Still can't tell: " + after.summary, **nums)}  # fmt: skip


def _judge_capacity(plan, solved, before, after, folder, nums) -> dict[str, Any]:
    d = plan.details
    curve = reaction_curve(folder, d["selection"], d["axis"], d["step"], d["sign"])
    peak = read_peak(curve)
    wanted = d["wanted_n"]
    nums.update(
        wanted_n=wanted,
        peak_n=peak["peak_n"],
        movement_m=d["movement_m"],
        peak_passed=peak["passed"],
        plateau=peak["plateau"],
    )
    physics = (
        "a prescribed movement holds the whole face moving together (no tilt), so its "
        "peak differs from the force limit by about 2 % either way"
    )
    if peak["peak_n"] is None:
        return {"settled": "nothing: no reaction was printed for the loaded face",
                "not_settled": "the capacity",
                "revised": _verdict("cant_tell_yet", "low", "no_reaction",
                                    "Still can't tell: the displacement-driven run gave no "
                                    "reaction to read.", **nums)}  # fmt: skip
    ratio = peak["peak_n"] / wanted
    nums["peak_over_wanted"] = round(ratio, 4)
    if ratio < NO_RESISTANCE:
        # Pulled off what it rested on, or free: no solution. But a face still crossing an
        # open gap also meets nothing, and would be held once the gap closed.
        touched = _contact_max(after)
        nums["contact_elements_after"] = touched
        # An unfinished run doesn't say whether anything touched.
        crossing = touched == 0 or (touched is None and not solved["finished"])
        return {
            "settled": f"the face met no resistance over the {d['movement_m']:.4g} m it was moved",
            "not_settled": "whether a gap closes further on: nothing ever touched; give a "
            "larger `movement` than the gap"
            if crossing
            else "whether something further along the movement would stop it",
            "revised": _verdict(
                "cant_tell_yet" if crossing else "likely_no_solution",
                "low" if crossing else "medium",
                "no_resistance",
                "Still can't tell: the moved face met nothing, and no contact closed."
                if crossing
                else "Likely no solution: nothing holds the loaded face in the load's direction.",
                **nums,
            ),
        }
    seen = peak["passed"] or peak["plateau"]
    if ratio >= 1 + TOO_CLOSE:
        return {"settled": f"the part carries {peak['peak_n']:.4g} N under a prescribed "
                f"movement, {ratio - 1:.1%} above the {wanted:.4g} N wanted",
                "not_settled": "the force-driven solve's own path: " + physics,
                "revised": _verdict("likely_fixable", "medium", "capacity_above_load",
                                    f"Likely a solution exists: the displacement-driven peak "
                                    f"reached {peak['peak_n']:.4g} N, above the "
                                    f"{wanted:.4g} N wanted; the failure is numerical.",
                                    **nums),
                "next_followup": "auto_stepping"}  # fmt: skip
    if ratio > 1 - TOO_CLOSE:
        keep = before.verdict if before.verdict == "likely_no_solution" else "cant_tell_yet"
        conf = "medium" if keep == "likely_no_solution" else "low"
        return {"settled": f"the capacity is close to the load: peak {peak['peak_n']:.4g} N "
                f"against {wanted:.4g} N wanted ({ratio - 1:+.1%})",
                "not_settled": "too close to call: " + physics,
                "revised": _verdict(keep, conf, "too_close_to_call",
                                    f"Too close to call: the displacement-driven peak is "
                                    f"{peak['peak_n']:.4g} N, within {TOO_CLOSE:.0%} of the "
                                    f"{wanted:.4g} N wanted."
                                    + (" The original run's collapse still says no solution, "
                                       "at lower confidence." if keep != "cant_tell_yet"
                                       else ""), **nums)}  # fmt: skip
    if not seen:
        return {"settled": f"the reaction reached {peak['peak_n']:.4g} N and was still rising",
                "not_settled": "the capacity: the movement was too small, or the run stopped "
                "before the peak; give a larger `movement`",
                "revised": _verdict(before.verdict if before.verdict != "converged"
                                    else "cant_tell_yet", "low", "peak_not_reached",
                                    "Still can't tell: the reaction never stopped rising.",
                                    **nums)}  # fmt: skip
    return {"settled": f"the part carries at most about {peak['peak_n']:.4g} N, "
            f"{1 - ratio:.1%} below the {wanted:.4g} N wanted: no static solution at this load",
            "not_settled": "what to change: less load, hardening, a support, or stiffer "
            "geometry; " + physics,
            "revised": _verdict("likely_no_solution", "high", "capacity_below_load",
                                f"Likely no solution: the displacement-driven peak "
                                f"{peak['peak_n']:.4g} N is {1 - ratio:.1%} below the "
                                f"{wanted:.4g} N wanted.", **nums)}  # fmt: skip


def _judge_springs(solved, before, after, nums) -> dict[str, Any]:
    share = spring_share(solved.get("run")) if solved["finished"] else None
    nums["spring_share"] = share
    physics = (
        "weak springs to ground were added; they carry a share of the load and the "
        "rest is the model's own"
    )
    if solved["finished"] and after.verdict == "converged" and share is not None:
        if share <= SPRING_SHARE:
            return {
                "settled": f"with weak springs the body seats: they carry {share:.3%} of "
                "the load, so a solution exists once the gap closes",
                "not_settled": "nothing about the springs' own effect beyond that share",
                "revised": _verdict(
                    "likely_fixable",
                    "high",
                    "closing_gap",
                    f"Likely fixable: with weak springs it converged and "
                    f"they carry {share:.3%} of the load.",
                    **nums,
                ),
            }
        return {"settled": f"the body stays put only because the springs hold it ({share:.2%} "
                "of the load)",
                "not_settled": physics,
                "revised": _verdict("likely_no_solution", "medium", "unseated",
                                    f"Likely no solution as posed: the springs carry "
                                    f"{share:.2%} of the load.", **nums)}  # fmt: skip
    return {"settled": "weak springs did not get it through",
            "not_settled": "whether the body is unheld or the load too high: " + after.summary,
            "revised": _verdict(before.verdict if before.verdict != "converged"
                                else "cant_tell_yet", "low", before.cause,
                                "Still can't tell: " + after.summary, **nums)}  # fmt: skip


def _judge_buckling(solved, before, nums) -> dict[str, Any]:
    from puzzle.convergence_assess import BUCKLING_NEAR

    run = solved.get("run")
    factors = []
    if run is not None:
        try:
            factors = [float(s.value) for s in run.results.steps]
        except Exception:  # noqa: BLE001
            factors = []
    nums["load_factors"] = factors[:3] or None
    finished = before.verdict in ("converged", "converged_suspect")
    if not factors:
        return {
            "settled": "nothing: the buckling step gave no load factor",
            "not_settled": "whether the loads pass a buckling load",
            "revised": _verdict(
                before.verdict if before.verdict != "converged" else "cant_tell_yet",
                _cap(before.confidence, "medium"),
                before.cause,
                "Unchanged: " + before.summary,
                **nums,
            ),
        }
    # A negative factor is a buckling load of the loads reversed: not these loads.
    low = min((f for f in factors if f > 0), default=math.inf)
    if low == math.inf:
        settled = "the part buckles only under the loads reversed"
    elif low < 1.0:
        settled = f"the loads are {1 / low:.3g} times the first linear buckling load"
    else:
        settled = f"the first linear buckling load is {low:.3g} times the loads"
    if finished and (before.verdict == "converged" or before.cause == "possible_buckling"):
        limits = (
            "linear buckling starts from the undeformed shape: it says nothing of imperfections, "
            "plasticity or a part that has already bent or buckled in this run"
        )
        if low <= 1 - TOO_CLOSE:
            # High only when the run's own state was seen to be a straight, compressed bar.
            conf = "high" if before.cause == "possible_buckling" else "medium"
            verdict = _verdict(
                "converged_suspect",
                conf,
                "past_buckling_load",
                f"Suspect: it finished, but {settled}, so the equilibrium it followed is likely "
                "unstable and a real part would buckle.",
                **nums,
            )
        elif low < 1 / BUCKLING_NEAR:
            verdict = _verdict(
                "converged_suspect",
                "medium",
                "near_buckling_load",
                f"Suspect: it finished, but {settled}: too close to rely on, as linear buckling "
                "overestimates a real part's buckling load.",
                **nums,
            )
        else:
            verdict = _verdict(
                "converged",
                "medium",
                "below_buckling_load",
                f"Converged: {settled}, so buckling does not put the result in doubt.",
                **nums,
            )
        return {"settled": settled, "not_settled": limits, "revised": verdict}
    return {
        "settled": settled,
        "not_settled": "whether a static state exists: linear buckling overestimates a "
        "shallow arch's snap and says nothing of post-buckled strength or plasticity",
        "revised": _verdict(
            before.verdict,
            _cap(before.confidence, "medium"),
            before.cause,
            "Unchanged by buckling alone: " + before.summary,
            **nums,
        ),
        "next_followup": "displacement_control",
    }


def _contact_max(assessed) -> int | None:
    """The most contact elements a run ever had active; None when it has no contact."""
    for e in assessed.evidence:
        if e.name == "active_contact_elements_max":
            return int(e.value)
    return None


def _apart(a, b) -> float | None:
    """How different two nodal fields of the same mesh are: 0 equal, 1 one of them zero.
    None when they can't be compared."""
    import numpy as np

    if a is None or b is None or not np.array_equal(a.ids, b.ids):
        return None
    va, vb = a.values[:, :3], b.values[:, :3]
    if not (np.isfinite(va).all() and np.isfinite(vb).all()):
        return None
    size = max(float(np.linalg.norm(va)), float(np.linalg.norm(vb)))
    return float(np.linalg.norm(va - vb)) / size if size > 0 else 0.0


def _state_differences(before, after, folder_before, folder_after, nums) -> list[str] | None:
    """What sets two finished runs' last states apart ([]: nothing; None: no telling).

    The largest displacement alone can't tell: where the movement is prescribed it is the
    same whatever the part did. So contact, the whole displacement field and the reactions
    are compared too."""
    import numpy as np

    fb, fa = _last_fields(folder_before), _last_fields(folder_after)
    ub, ua = _largest(fb.get("displacement")), _largest(fa.get("displacement"))
    nums.update(u_max_before_m=ub, u_max_after_m=ua)
    out = []
    cb, ca = _contact_max(before), _contact_max(after)
    if cb is not None and ca is not None:
        nums.update(contact_elements_before=cb, contact_elements_after=ca)
        if (cb == 0) != (ca == 0):
            out.append(
                f"contact engaged in one run only (at most {cb} active contact elements "
                f"in the original, {ca} with finer steps)"
            )
    if ub and ua and abs(ua / ub - 1) > SAME_STATE:
        out.append(f"largest displacement {ua:.4g} m against {ub:.4g} m")
    moved = _apart(fb.get("displacement"), fa.get("displacement"))
    if moved is not None:
        nums["displacement_difference"] = round(moved, 4)
        if moved > SAME_STATE and not out:
            out.append(f"the displacement fields differ by {moved:.0%}")
    rb, ra = fb.get("reaction_force"), fa.get("reaction_force")
    held = _apart(rb, ra)
    # Reactions that are only round-off (a free expansion) say nothing.
    if held is not None and max(np.abs(rb.values).max(), np.abs(ra.values).max()) > TINY_FORCE:
        nums["reaction_difference"] = round(held, 4)
        if held > SAME_STATE:
            out.append(f"the reactions differ by {held:.0%}")
    if not out and not (ub and ua):
        return None
    return out


def _judge_branch(solved, before, after, folder_before, folder_after, nums) -> dict[str, Any]:
    if not solved["finished"]:
        if after.verdict == "likely_no_solution":
            return {
                "settled": "with finer steps the run stops at a limit, so the original "
                "finish jumped past it to a far state",
                "not_settled": "whether that far state is what you want",
                "revised": _verdict(
                    "likely_no_solution",
                    _cap(after.confidence, "medium"),
                    "jumped_past_limit",
                    "Likely no solution on the near branch: finer increments stop at "
                    f"{nums.get('load_fraction_after')}.",
                    **nums,
                ),
            }
        return {
            "settled": "finer steps failed where the original finished",
            "not_settled": "why: " + after.summary,
            "revised": _verdict(
                "converged_suspect",
                "medium",
                before.cause,
                "Still suspect: finer steps did not reach the same state.",
                **nums,
            ),
        }
    apart = _state_differences(before, after, folder_before, folder_after, nums)
    if apart is None:
        return {
            "settled": "nothing: the two runs' displacements could not be compared",
            "not_settled": "whether finer steps reach the same state",
            "revised": _verdict(
                before.verdict,
                "low",
                before.cause,
                "Unchanged: " + before.summary,
                **nums,
            ),
        }
    if not apart:
        return {
            "settled": "finer steps reach the same state (contact, displacements and "
            "reactions agree)",
            "not_settled": "nothing more on the branch",
            "revised": _verdict(
                "converged",
                "medium",
                "same_state",
                "Converged: finer increments reach the same state.",
                **nums,
            ),
        }
    return {
        "settled": "finer steps reach a different state, so the original's is not to be "
        "trusted: " + "; ".join(apart),
        "not_settled": "which state you meant; the finer one followed the load path",
        "revised": _verdict(
            "likely_fixable",
            "medium",
            "different_state",
            "The original jumped or tunnelled; finer increments give a different, followed "
            "state: " + "; ".join(apart) + ".",
            **nums,
        ),
        "fix": "use the finer increments in the study",
    }


# --- what to do in the user's own study --------------------------------------------


def advice(name: str, plan: Plan, study, revised: dict) -> dict[str, Any]:
    """What to change in the study itself (exact settings), when the follow-up fixed it."""
    v = revised["verdict"]
    if v == "likely_no_solution":
        return {
            "action": "The study as posed has no static solution: lower the load, add "
            "hardening or a support, stiffen the geometry, or drive it by a prescribed "
            "displacement. No solver setting will fix it.",
            "commands": [],
        }
    if revised["cause"] in ("past_buckling_load", "near_buckling_load"):
        return {
            "action": "Don't rely on this result: brace or stiffen the part or lower the "
            "load; to see what it does past buckling, give it a small imperfection or side "
            "load and rerun.",
            "commands": [],
        }
    if v != "likely_fixable" or revised["cause"] in ("capacity_above_load",):
        follow = revised.get("next_followup")
        return {
            "action": "Nothing to change yet"
            + (f"; next try the follow-up '{follow}'" if follow else ""),
            "commands": [],
        }
    cmds: list[dict[str, Any]] = []
    if name in ("auto_stepping", "smaller_steps", "softer_contact", "default_controls"):
        for i in _step_indices(study):
            n = _step_indices(study).index(i)
            new = plan.study.steps[i].settings
            old = study.steps[i].settings
            ops = [
                {"op": "set", "path": f"steps.{i}.settings.{k}", "value": new[k]}
                for k in new
                if old.get(k) != new[k]
            ]
            ops += [
                {"op": "remove", "path": f"steps.{i}.settings.{k}"} for k in old if k not in new
            ]
            if ops:
                cmds.append(
                    {
                        "command": "edit",
                        "object": study.name,
                        "ops": ops,
                        "note": f"solve step {n + 1}",
                    }
                )
    if name == "default_controls" and plan.study.solver_settings != study.solver_settings:
        cmds.append({"command": "edit", "object": study.name, "ops": [
            {"op": "set", "path": "solver_settings",
             "value": plan.study.solver_settings}]})  # fmt: skip
    if name == "weak_springs":
        cmds.append({"command": "edit", "object": study.name,
                     "ops": [{"op": "set", "path": "weak_springs",
                              "value": plan.study.weak_springs}]})  # fmt: skip
    if name == "first_order_elements":
        comp = plan.project.objects[study.component]
        recipe = plan.project.objects[comp.mesh]
        cmds.append(
            {
                "command": "edit",
                "object": recipe.name,
                "ops": [{"op": "set", "path": "element_order", "value": 1}],
            }
        )
    if name == "softer_contact":
        comp = plan.project.objects[study.component]
        ops = [
            {"op": "set", "path": f"contacts.{i}.stiffness", "value": "fast"}
            for i in plan.details.get("contacts", [])
        ]
        if ops:
            cmds.append({"command": "edit", "object": comp.name, "ops": ops})
    for c in cmds:
        c.pop("note", None)
    return {
        "action": "Apply the same change to the study (submit these edits), then rerun "
        "it: " + "; ".join(plan.changed),
        "commands": cmds,
    }


# --- the whole follow-up -----------------------------------------------------------


def run(project, study, root: Path, *, followup: str | None = None,
        movement: float | None = None, timeout_s: float | None = None, on_output=None,
        on_event=None, cancel=None) -> dict[str, Any]:  # fmt: skip
    """Choose (or take) a follow-up for the study's newest attempt, solve it on a copy,
    and say what it settles. Never changes `project`."""
    from puzzle import convergence_assess, progress

    started = time.perf_counter()
    check_scope(project, study)
    folder, events, before = original(Path(root), project, study)
    reason = ""
    if followup is None:
        followup, reason = choose(before, project, study)
        if followup is None:
            return {"study": study.name, "ran": False, "followup": None, "why": reason,
                    "before": before.to_dict(), "revised": None, "solves": 0}  # fmt: skip
    plan = make(followup, project, study, events=events, folder=folder, assessed=before,
                movement=movement)  # fmt: skip
    workdir = folder_for(Path(root), study, followup)
    solved = solve(plan, Path(root), workdir, timeout_s=timeout_s, on_output=on_output,
                   on_event=on_event, cancel=cancel)  # fmt: skip
    after_events = progress.read(workdir)
    after = convergence_assess.assess(
        after_events,
        workdir,
        solver="calculix",
        project=plan.project,
        study=plan.study,
        has_contact=_has_contact(plan.project, plan.study),
    )
    if followup == "buckling":  # not a static step: its assessment doesn't apply
        after = before
    reading = judge(followup, plan, solved, before, after, folder_before=folder,
                    folder_after=workdir)  # fmt: skip
    original_s = _solver_seconds(folder)
    followup_s = _solver_seconds(workdir) if after_events else None
    info = FOLLOWUPS[followup]
    return {
        "study": study.name,
        "ran": True,
        "followup": followup,
        "why": reason or "asked for",
        "kind": info["kind"],
        "changed": plan.changed,
        "physics_changed": info["kind"] != "numerics",
        "happened": {
            "finished": solved["finished"],
            "error": solved["error"],
            "assessment": after.to_dict() if followup != "buckling" else None,
        },
        "settled": reading["settled"],
        "not_settled": reading["not_settled"],
        "before": {
            k: before.to_dict()[k] for k in ("verdict", "confidence", "cause", "summary")
        },  # fmt: skip
        "revised": reading["revised"],
        "next": advice(followup, plan, study, reading["revised"])
        | ({"followup": reading["next_followup"]} if reading.get("next_followup") else {}),
        "cost": {
            "seconds": round(time.perf_counter() - started, 2),
            "solver_seconds": followup_s,
            "original_solver_seconds": original_s,
            "ratio": round(followup_s / original_s, 2) if followup_s and original_s else None,
        },  # fmt: skip
        "folder": str(workdir),
        "solves": 1,
    }
