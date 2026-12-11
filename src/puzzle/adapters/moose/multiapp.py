"""A coupled study on MOOSE (ADR 0111, MultiApps): two studies, each its own input on its
own mesh, solved together by a fixed-point iteration.

The lead study is the main application; the other study's input (`coupled.PARTNER`,
written first, `inputfile.write` with its `Side`) is a sub-application run at the start
of each of the lead's passes (FullSolveMultiApp for steady steps, TransientMultiApp in
step with it). Each exchange `k` is a variable `in<k>` on the face that takes it:

- `temperature`: the face held at the other's temperature (`MatchedValueBC`), evaluated
  in the other's elements at this face's nodes (`MultiAppGeneralFieldShapeEvaluation`);
- `heat_flux`: the heat leaving the source's face (`DiffusionFluxAux`, −k ∇T·n, constant
  on each face element, `out<k>`) put into the target's (`CoupledVarNeumannBC`), from the
  nearest source face element (`MultiAppGeneralFieldNearestLocation`).

The lead's executioner iterates until its residual at a pass's start falls by the
coupled study's tolerance (`fixed_point_rel_tol`), at most its iterations; a relaxation
below 1 (0.5 by default) blends the lead's new temperature with its last between passes.
"""

from __future__ import annotations

import json
from pathlib import Path

from puzzle.adapters.common import InputError

FIELDS = frozenset({"temperature", "heat_flux"})


def check(side, solved: set[str]) -> None:
    if solved != {"heat_transfer"}:
        raise InputError("MOOSE couples studies of heat alone so far", code="unsupported")
    fields = {e.field for _, e in (*side.gives, *side.takes)}
    if not fields <= FIELDS:
        raise InputError(f"MOOSE passes {', '.join(sorted(FIELDS))} between studies, not "
                         f"{', '.join(sorted(fields - FIELDS))}", code="unsupported")  # fmt: skip


def held(side, features) -> None:
    """A face that takes an exchange takes nothing else: a temperature or heat flux the
    study gives it too would be written twice."""
    taken = {e.target_selection for _, e in side.takes}
    for f in features:
        if f.selection in taken:
            raise InputError(f"face '{f.selection}' takes the other study's {_word(side, f)} "
                             f"and a {f.type.replace('_', ' ')} of its own: keep one",
                             code="invalid_input", path=f.selection)  # fmt: skip


def _word(side, f) -> str:
    e = next(e for _, e in side.takes if e.target_selection == f.selection)
    return e.field.replace("_", " ")


ROUND_OFF = 1e-14  # of the conduction's scale k L (1000 K): Newton's absolute floor
TEMPERATURE_SCALE = 1e3  # K


def floor(conductivity: float, size: float) -> float:
    """Newton's absolute floor in W for a study in a coupled study: a pass that changes
    nothing (the other study's first, before anything crosses) starts at round-off, which
    the relative test can't reach (copper's 4e-12 W stalled against 1e-12)."""
    return ROUND_OFF * conductivity * size * TEMPERATURE_SCALE


def write(inp, side, names: dict[str, str], order: str, step, absolute: float = 1e-12) -> dict:
    """The exchanges' variables, conditions and (for the lead) the sub-application and its
    transfers. Returns what `moose.json` keeps: the faces' names in this input."""
    for k, e in side.takes:
        where = names[e.target_selection]
        if e.field == "temperature":
            inp["AuxVariables"].block(f"in{k}", order=order, family="LAGRANGE")
            inp["BCs"].block(f"in{k}", type="MatchedValueBC", variable="temperature",
                             boundary=where, v=f"in{k}")  # fmt: skip
        else:
            inp["AuxVariables"].block(f"in{k}", order="CONSTANT", family="MONOMIAL")
            inp["BCs"].block(f"in{k}", type="CoupledVarNeumannBC", variable="temperature",
                             boundary=where, v=f"in{k}")  # fmt: skip
    for k, e in side.gives:
        if e.field == "heat_flux":
            inp["AuxVariables"].block(f"out{k}", order="CONSTANT", family="MONOMIAL")
            inp["AuxKernels"].block(f"out{k}", type="DiffusionFluxAux", variable=f"out{k}",
                                    diffusion_variable="temperature",
                                    diffusivity="thermal_conductivity", component="normal",
                                    boundary=names[e.selection],
                                    execute_on="'initial timestep_end'")  # fmt: skip
    # heat alone with single values: the same matrix every pass and step, so its
    # factorisation is kept (a pass 0.95 s against 1.23 s on the tests' bar)
    inp["Executioner"].set(reuse_preconditioner=True, reuse_preconditioner_max_linear_its=20)
    if side.lead:
        _lead(inp, side, names, step, absolute)
    return {"boundaries": {s: names[s] for s in side.selections()}}


def _lead(inp, side, names: dict[str, str], step, absolute: float) -> None:
    from puzzle.coupled import PARTNER

    theirs = _partner_names(side.partner)
    c = side.coupled
    multi = {
        "type": "TransientMultiApp" if step.type == "transient" else "FullSolveMultiApp",
        "input_files": f"{PARTNER}/job.i",
        "execute_on": "timestep_begin",
        # its outputs beside its input, where the reader looks
        "cli_args": f"'Outputs/file_base={PARTNER}/job_out'",
    }
    inp["MultiApps"].block(PARTNER, **multi)
    transfers = inp["Transfers"]
    for k, e in enumerate(c.exchanges, start=1):
        out = e.source == side.study.id  # from the lead to the other
        here, there = (names, theirs) if out else (theirs, names)
        way = {"to_multi_app": PARTNER} if out else {"from_multi_app": PARTNER}
        if e.field == "temperature":
            transfers.block(f"x{k}", type="MultiAppGeneralFieldShapeEvaluationTransfer",
                            source_variable="temperature", variable=f"in{k}",
                            to_boundaries=there[e.target_selection], **way)  # fmt: skip
        else:
            transfers.block(f"x{k}", type="MultiAppGeneralFieldNearestLocationTransfer",
                            source_variable=f"out{k}", variable=f"in{k}",
                            from_boundaries=here[e.selection],
                            to_boundaries=there[e.target_selection], **way)  # fmt: skip
    inp["Executioner"].set(fixed_point_max_its=c.iterations, fixed_point_rel_tol=c.tolerance,
                           fixed_point_abs_tol=absolute)  # fmt: skip
    if c.relaxation != 1.0:
        # the lead's own temperature, which its outgoing values come from: relaxing the
        # other's instead (the MultiApp's relaxation_factor) left the cooled bar at 0.67
        # a pass, here 0.4; MOOSE's secant and Steffensen took 30+ and 24 passes
        inp["Executioner"].set(relaxation_factor=float(c.relaxation),
                               transformed_variables="temperature")  # fmt: skip


def _partner_names(folder: Path | None) -> dict[str, str]:
    if folder is None:
        raise InputError("the coupled study's other input isn't written", code="inconsistent")
    record = json.loads((folder / "moose.json").read_text(encoding="utf-8"))
    return record.get("boundaries", {})
