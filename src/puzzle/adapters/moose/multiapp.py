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
- `body_temperature`: a structure study's temperature (an auxiliary variable driving its
  thermal expansion), each node the heat study's at its nearest node of the body
  (`MultiAppGeneralFieldNearestLocation`, from and to the body's blocks): exact on the
  same mesh, the node spacing times the gradient on another. Evaluated in the elements
  instead (`ShapeEvaluation`), a node on a face two bodies share took the other body's
  value whatever `from_blocks` said: the pressed stack's cap read the base's 35.8 K
  lower, and its contact pressure 2.6 to 93 MPa for 20;
- `contact_pressure`: the structure's normal contact multiplier on a contact's source face
  (its lower-dimensional block) put at the nearest nodes of the heat study's gap block,
  where the contact's conductance per pressure reads it (`inputfile._gap_heat`).

A structure study with a stationary step coupled with a transient heat study is `paced`:
its executioner steps at the heat's times, a static solve each, so the TransientMultiApp
steps it with the heat (quasi-static thermal stress).

The lead's executioner iterates until its residual at a pass's start falls by the
coupled study's tolerance (`fixed_point_rel_tol`), at most its iterations; a relaxation
below 1 (0.5 by default) blends the lead's new temperature with its last between passes.
"""

from __future__ import annotations

import json
from pathlib import Path

from puzzle.adapters.common import InputError

FIELDS = frozenset({"temperature", "heat_flux", "body_temperature", "contact_pressure"})
# what a study of each kind gives and takes
HEAT_GIVES = {"temperature", "heat_flux", "body_temperature"}
HEAT_TAKES = {"temperature", "heat_flux", "contact_pressure"}
STRUCTURE_GIVES, STRUCTURE_TAKES = {"contact_pressure"}, {"body_temperature"}
FACES = {"temperature", "heat_flux"}  # held on a face, beside the face's own conditions


def check(side, solved: set[str], step) -> None:
    gives = {e.field for _, e in side.gives}
    takes = {e.field for _, e in side.takes}
    unknown = (gives | takes) - FIELDS
    if unknown:
        raise InputError(f"MOOSE passes {', '.join(sorted(FIELDS))} between studies, not "
                         f"{', '.join(sorted(unknown))}", code="unsupported")  # fmt: skip
    if solved == {"heat_transfer"}:
        ok = gives <= HEAT_GIVES and takes <= HEAT_TAKES
    elif solved == {"solid_mechanics"}:
        ok = gives <= STRUCTURE_GIVES and takes <= STRUCTURE_TAKES
    else:
        ok = False
    if not ok:
        raise InputError("MOOSE couples a study of heat alone with another of heat (across a "
                         "joint) or of the structure alone (a body's temperature one way, a "
                         "contact's pressure the other) so far", code="unsupported")  # fmt: skip
    if "solid_mechanics" in solved or {"body_temperature", "contact_pressure"} & (gives | takes):
        if step.type not in ("stationary", "transient"):
            raise InputError("MOOSE passes the heat and the structure between studies in "
                             "steady and transient steps", code="unsupported")  # fmt: skip
        if "solid_mechanics" in solved and step.type != "stationary":
            raise InputError("MOOSE passes the heat and the structure between studies with the "
                             "structure static: give it a stationary step, and it is solved at "
                             "each of a transient heat study's times (quasi-static, no "
                             "inertia)", code="unsupported")  # fmt: skip
        if step.settings.get("geometric_nonlinearity", False):
            raise InputError("MOOSE passes the heat and the structure between studies under "
                             "small strain so far: the heat study keeps its undeformed mesh",
                             code="unsupported")  # fmt: skip


TIMES = ("time_step", "end_time")


def paced(project, side, step):
    """A structure study's static step coupled with a transient heat study: the times it
    is solved at, as a transient step of the heat's time step and end time (its
    executioner steps in time with the heat's, each time a static solve, quasi-static), or
    None."""
    if side is None or step.type != "stationary":
        return None
    from puzzle.coupled import partner_of
    from puzzle.model.schema import Study

    other = project.get(partner_of(side.coupled, side.study.id), Study).solve_steps()
    if not other or other[0].type != "transient":
        return None
    times = {k: other[0].settings[k] for k in TIMES if k in other[0].settings}
    return step.model_copy(update={"type": "transient", "settings": times})


def held(side, features) -> None:
    """A face that takes a temperature or heat flux takes nothing else: a temperature or
    heat flux the study gives it too would be written twice."""
    taken = {e.target_selection for _, e in side.takes if e.field in FACES}
    for f in features:
        if f.selection in taken:
            raise InputError(f"face '{f.selection}' takes the other study's {_word(side, f)} "
                             f"and a {f.type.replace('_', ' ')} of its own: keep one",
                             code="invalid_input", path=f.selection)  # fmt: skip


def pressures(side) -> dict[str, str]:
    """Each contact source face taking the other study's contact pressure: its variable."""
    return {e.target_selection: f"in{k}" for k, e in side.takes if e.field == "contact_pressure"}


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


STRUCTURE_ROUND_OFF = 1e-12  # of E L²


def structure_floor(stiffness: float, size: float) -> float:
    """Newton's absolute floor in N for a study of the structure in a coupled study, for
    the same reason as `floor`."""
    return STRUCTURE_ROUND_OFF * stiffness * size**2


def write(inp, side, names: dict[str, str], order: str, step, absolute: float = 1e-12,
          solved: frozenset = frozenset({"heat_transfer"}), reference: float | None = None,
          ends: dict | None = None) -> dict:  # fmt: skip
    """The exchanges' variables, conditions and (for the lead) the sub-application and its
    transfers. `reference`: a structure's stress-free temperature, its temperature until
    the first pass; `ends`: exchange index -> {variable, block} this input made itself (a
    contact's multiplier, a gap's pressure). Returns what `moose.json` keeps: the faces'
    and bodies' names in this input and each exchange's ends."""
    ends = {str(k): v for k, v in (ends or {}).items()}
    if any(e.field == "body_temperature" for _, e in side.takes):
        inp["AuxVariables"].block("temperature", order=order, family="LAGRANGE",
                                  initial_condition=reference)  # fmt: skip
    for k, e in side.takes:
        where = names[e.target_selection]
        if e.field in ("body_temperature", "contact_pressure"):
            continue  # the temperature above; the pressure's variable is the gap's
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
    if solved == {"heat_transfer"}:
        # heat alone with single values: the same matrix every pass and step, so its
        # factorisation is kept (a pass 0.95 s against 1.23 s on the tests' bar); a
        # conductance following the pressure changes it, and past 20 linear iterations
        # it is made again
        inp["Executioner"].set(reuse_preconditioner=True,
                               reuse_preconditioner_max_linear_its=20)  # fmt: skip
    if side.lead:
        _lead(inp, side, names, step, absolute, solved, ends)
    return {"boundaries": {s: names[s] for s in side.selections()},
            "ends": ends}  # fmt: skip


def _lead(inp, side, names: dict[str, str], step, absolute: float, solved, ends) -> None:
    from puzzle.coupled import PARTNER

    theirs, their_ends = _partner_names(side.partner)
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
        source_end, target_end = (ends, their_ends) if out else (their_ends, ends)
        if e.field == "temperature":
            transfers.block(f"x{k}", type="MultiAppGeneralFieldShapeEvaluationTransfer",
                            source_variable="temperature", variable=f"in{k}",
                            to_boundaries=there[e.target_selection], **way)  # fmt: skip
        elif e.field == "body_temperature":
            transfers.block(f"x{k}", type="MultiAppGeneralFieldNearestLocationTransfer",
                            source_variable="temperature", variable="temperature",
                            from_blocks=here[e.selection],
                            to_blocks=there[e.target_selection], **way)  # fmt: skip
        elif e.field == "contact_pressure":
            # node to node on the contact's face: the multiplier's nodes are the source
            # face's, the gap block's the target's (the same where the meshes are)
            source, target = source_end[str(k)], target_end[str(k)]
            transfers.block(f"x{k}", type="MultiAppGeneralFieldNearestLocationTransfer",
                            source_variable=source["variable"], variable=target["variable"],
                            from_blocks=source["block"], to_blocks=target["block"],
                            **way)  # fmt: skip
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
        relaxed = ("temperature" if "heat_transfer" in solved
                   else "'disp_x disp_y disp_z'")  # fmt: skip
        inp["Executioner"].set(relaxation_factor=float(c.relaxation),
                               transformed_variables=relaxed)  # fmt: skip


def _partner_names(folder: Path | None) -> tuple[dict[str, str], dict]:
    if folder is None:
        raise InputError("the coupled study's other input isn't written", code="inconsistent")
    record = json.loads((folder / "moose.json").read_text(encoding="utf-8"))
    return record.get("boundaries", {}), record.get("ends", {})
