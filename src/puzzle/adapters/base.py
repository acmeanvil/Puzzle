"""The contract every solver adapter implements."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import ClassVar

from puzzle.mesh.mesh import Mesh
from puzzle.model.schema import Component, Project, Study
from puzzle.results.model import Results

# Feature types, grouped by physics, for adapters to combine.
STRUCTURAL_FEATURES = frozenset(
    {
        "fixed",
        "displacement",
        "force",
        "pressure",
        "gravity",
        "acceleration",
        "rotation",
        "body_temperature",
    }  # fmt: skip
)  # body loads (ADR 0037): benchmarked on CalculiX, Code_Aster, Elmer and FEniCSx; a body
# temperature (ADR 0044) reaches every adapter as a temperature load (as a transfer's)
THERMAL_FEATURES = frozenset({"temperature", "heat_flux", "convection"})
# ADR 0047: a heat source per volume (W/m³) on a body: a number, an imported field, or a
# transferred loss density; benchmarked on the four FE solvers (test_heat_generation.py)
HEAT_SOURCE_FEATURES = frozenset({"heat_generation"})
ELECTROMAGNETIC_FEATURES = frozenset(
    {
        "electric_potential",
        "ground",
        "surface_charge",
        "current_density",
        "coil_current",
        "stranded_coil",  # ADR 0047
        "magnetic_symmetry",
        "coil_start",
        "coil_end",
        "magnetic_insulation",
    }
)
FLUID_FEATURES = frozenset(
    {"velocity_inlet", "mass_flow_inlet", "pressure_outlet", "wall", "symmetry"}
)
PDE_FEATURES = frozenset({"dirichlet", "neumann"})
# ADR 0081: symmetry and antisymmetry planes, made displacement supports on the face's
# normal by puzzle.symmetry before writing (heat and electrostatic symmetry is the
# natural condition, dropped), so every FE solver that holds components takes them.
SYMMETRY_FEATURES = frozenset({"symmetry", "antisymmetry"})
# Remote loads (ADR 0037): the deformable force and the rigid displacement are tractions
# and prescribed fields every solver takes; a rigid force needs constraint equations.
REMOTE_FEATURES = frozenset({"remote_force", "remote_displacement"})
RIGID_REMOTE_FEATURES = frozenset({"remote_force_rigid"})
SUPPORT_FEATURES = frozenset({"elastic_support"})  # ADR 0037: stiffness per area
LIFTING_FEATURES = frozenset({"compression_only_support"})  # ADR 0037: nonlinear
PRETENSION_FEATURES = frozenset({"bolt_pretension", "bolt_adjustment"})  # ADR 0037
# ADR 0044 stage 2: a force per volume and a force per area (tests/integration/
# test_imported_vectors.py), and the vector values that may come from imported fields.
VECTOR_LOAD_FEATURES = frozenset({"body_force", "traction"})
VECTOR_FIELD_FEATURES = frozenset(
    {f"{t}:{c}" for t, cs in (("body_force", "fxfyfz"), ("traction", "txtytz"))
     for c in (cs[0:2], cs[2:4], cs[4:6])}
    | {"displacement:x", "displacement:y", "displacement:z"}
)  # fmt: skip

# ADR 0044 stage 3: an initial (residual) stress on bodies, uniform or from a field; the
# field keys stage 3 adds ("initial_stress:sxx", a graded "material:<property>", and
# "shell:thickness"), benchmarked on CalculiX and Code_Aster (test_imported_stage3.py).
INITIAL_STRESS_FEATURES = frozenset({"initial_stress"})
STAGE3_FIELDS = frozenset(
    {f"initial_stress:{k}" for k in ("sxx", "syy", "szz", "sxy", "syz", "szx")}
    | {"material:youngs_modulus", "material:thermal_conductivity", "shell:thickness"}
)


@dataclass(frozen=True)
class Capabilities:
    """What a solver supports. The GUI greys out everything else.

    `physics` maps each physics to the solve step types it supports, because
    support differs by pair (e.g. frequency-domain magnetics but not heat).
    Contact keys come from `Contact.capability`, e.g. "bonded_nonconformal".
    """

    physics: dict[str, frozenset[str]]
    features: frozenset[str]
    planned_physics: dict[str, frozenset[str]] = field(default_factory=dict)
    """Physics the solver has but this adapter doesn't write yet: shown as planned (the
    outline, MCP `capabilities`), never offered as working; a study using one is refused
    by `check`, naming it planned."""
    contacts: frozenset[str] = frozenset()
    threads: frozenset[str] = frozenset()
    """Contact types a threaded contact (ADR 0076) may have here: bonded, no_separation..."""
    welds: frozenset[str] = frozenset()
    """Weld formulations written here (ADR 0078): line (the light weld), modelled."""
    cracks: bool = False
    """Whether it reads G and K along cracks' fronts (ADR 0111, `Component.cracks`)."""
    couplings: frozenset[str] = frozenset()
    frame_analysis: bool = False
    """Load combinations, P-Delta and the Direct Analysis Method (ADR 0079 step 2)."""
    cyclic: frozenset[str] = frozenset()
    """Physics whose cyclic symmetry (ADR 0081 step 3) is written: pairs as equations."""
    dimensions: frozenset[str] = field(default_factory=lambda: frozenset({"3d"}))
    time_schemes: frozenset[str] = frozenset({"backward_euler"})
    """Time schemes for transient heat transfer (see adapters.common.time_scheme)."""
    experimental: frozenset[str] = frozenset()
    """Contact or coupling keys that exist in the solver but aren't verified for production."""
    material_models: frozenset[str] = frozenset()
    """Material.models this adapter writes (plasticity, ...); others are refused."""
    material_keywords: bool = False
    """Whether the adapter places a material's own keywords for it (solver_keywords)."""
    amplitude_features: frozenset[str] = frozenset()
    """Feature types whose values may follow an Amplitude in transient steps (ADR 0037)."""
    connectors: frozenset[str] = frozenset()
    """Connector kinds written (ADR 0027: "beam_fastener:rigid", ":distributing"); the
    rest are refused."""
    beams: bool = False
    """Line bodies with beam sections (ADR 0027); refused where False."""
    member_ends: bool = False
    """Frame members' end releases and rigid offsets (ADR 0079); refused where False."""
    shared_settings: frozenset[str] = frozenset()
    """Shared solver settings (ADR 0023: linear_solver, tolerance, max_iterations,
    output_every) this adapter translates; a study setting another is refused. A
    `linear_solver:direct` or `:iterative` entry allows that one value only."""
    shared_settings_steps: dict[str, frozenset[str]] = field(default_factory=dict)
    """Shared settings this adapter writes in some step types only: key -> those types
    (ADR 0090 CCX-5); a key absent here is written in every step type it applies to."""
    weak_springs: bool = False
    """Whether weak springs (ADR 0080) are written: elastic supports on a point group,
    three nodes per body; where False a study that needs them is refused."""
    thermal_bolts: bool = False
    """Whether bolts and pretension sections take a temperature load (ADR 0090 package
    6): a beam bolt's free thermal growth from its ends' temperatures, twins at their
    node's temperature; rigid spiders, solid fasteners, tapped thread ends, threaded
    contacts and line welds stay refused (`common.check_thermal_helpers`)."""
    expansion_tables: bool = False
    """Whether expansion tables are written (ADR 0117: integrated strain or mean
    coefficients against temperature, with the structural physics'
    `temperature_dependent_expansion` on); elsewhere refused
    (`common.refuse_expansion_tables`)."""
    exchanges: frozenset[str] = frozenset()
    """Fields it passes between the studies of a coupled study (ADR 0111, MultiApps:
    `schema.EXCHANGED`), each way, solving the two together; none: a study of it can't be
    in one."""
    contact_conductance: frozenset[str] = frozenset()
    """A contact's conductance (ADR 0111) this adapter writes: "constant" (W/(m²·K), heat
    across the interface at h ΔT) and "pressure" (h growing with the contact pressure,
    heat and structure solved together); a study asking for another is refused."""
    shells: bool = False
    """Sheet bodies with a thickness (ADR 0027); refused where False."""
    feature_steps: bool = False
    """Whether a one-deck adapter writes features in some solve steps only (Feature.steps,
    ADR 0037); adapters with max_solve_steps get them per step from run_study."""
    axes_features: frozenset[str] = frozenset()
    """Features given in local axes (ADR 0037), as "type:axes type", with ":partial" when
    only some components are prescribed (e.g. "displacement:cylindrical:partial")."""
    field_features: frozenset[str] = frozenset({"body_temperature:T"})
    """Feature values taken from an imported field (ADR 0044), as "type:value"; a body
    temperature becomes a temperature load, which every adapter here applies."""
    field_histories: frozenset[str] = frozenset()
    """Feature values ("type:value") that follow an imported field varying in time
    through a transient step (ADR 0044); the rest are refused there. Other steps take
    such a field at their own time, which every field feature allows."""
    field_spectra: frozenset[str] = frozenset()
    """Feature values ("type:value") taken per frequency from an imported field varying
    with frequency in a harmonic step (ADR 0044); the rest are refused there."""


def _time_field_problems(solver: str, project, study, physics, caps) -> list[str]:
    """Imported fields varying in time or with frequency (ADR 0044) where they can't be
    followed: in time through a transient step unless the adapter lists the value, with
    frequency through a harmonic step unless it lists it there; a frequency field
    outside harmonic steps, a time field inside one; either beside an amplitude."""
    from puzzle.model.schema import ImportedField

    out = []
    for f in physics.features:
        steps = [s for k, s in enumerate(study.solve_steps(), 1)
                 if s.solves(physics.type) and (not f.steps or k in f.steps)]  # fmt: skip
        types = {s.type for s in steps}
        for key, use in f.fields.items():
            field = project.objects.get(use.field)
            if not isinstance(field, ImportedField) or not field.varies():
                continue
            axis = field.along()
            over = "with frequency" if axis == "frequency" else "in time"
            if f.amplitude is not None:
                out.append(f"{f.type} on {f.selection} follows an amplitude and a field "
                           f"varying {over} ({field.name}); keep one")  # fmt: skip
            elif axis == "frequency" and types - {"frequency_domain"}:
                out.append(f"{f.type} on {f.selection} takes a field varying with frequency "
                           f"({field.name}), which applies in harmonic steps only: limit "
                           f"the feature to those steps")  # fmt: skip
            elif axis == "frequency" and f"{f.type}:{key}" not in caps.field_spectra:
                out.append(f"{solver} can't apply {f.type}'s {key} from a field varying with "
                           f"frequency ({field.name}) in a harmonic step yet (on "
                           f"{f.selection})")  # fmt: skip
            elif axis == "time" and "frequency_domain" in types:
                out.append(f"{f.type} on {f.selection} takes a field varying in time "
                           f"({field.name}) in a harmonic step: give it a frequency axis, or "
                           f"limit the feature to other steps")  # fmt: skip
            elif (
                axis == "time"
                and "transient" in types
                and f"{f.type}:{key}" not in caps.field_histories
            ):
                out.append(f"{solver} can't follow {f.type}'s {key} from a field varying in "
                           f"time ({field.name}) through a transient step yet (on "
                           f"{f.selection})")  # fmt: skip
    return out


def _step_words(step) -> str:
    modal = step.type == "transient" and step.settings.get("method") == "modal"
    return "modal transient step" if modal else f"{step.type.replace('_', '-')} step"


def _setting_void(key: str, value, step, component) -> str | None:
    """Why a shared setting (ADR 0023) can do nothing in this step, or None: refused,
    never dropped (ADR 0090 CCX-5). A value equal to its default changes nothing either
    way. Load stepping is for static structural steps; iteration controls for steps
    that iterate (not an eigenproblem or a superposition of modes); output thinning for
    steps with increments or times."""
    from puzzle.adapters.settings import SHARED_KEYS, STEPPING

    if value == SHARED_KEYS[key].default:
        return None
    modal = step.type == "transient" and step.settings.get("method") == "modal"
    linear = step.type in ("modal", "buckling", "frequency_domain") or modal
    if key in STEPPING:
        solid = step.solves("solid_mechanics") and any(
            p.type == "solid_mechanics" for p in component.physics)  # fmt: skip
        if step.type != "stationary" or not solid:
            return f"load stepping is for static structural steps, not a {_step_words(step)}"
    if key in ("tolerance", "max_iterations") and linear:
        return f"a {_step_words(step)} is linear, with no iterations to converge"
    if key == "output_every" and step.type in ("modal", "buckling", "frequency_domain"):
        return f"a {_step_words(step)} has no increments to thin"
    return None


def _tapped_beam(project, fastener) -> bool:
    """A beam bolt with a thread into a tapped end (ADR 0076 step 4), as resolved from
    its type: an adapter writes that end as a thread or refuses the bolt."""
    from puzzle.bolts import JOINTS, resolve

    try:
        f = resolve(project, fastener)
    except Exception:  # noqa: BLE001 - an unresolvable bolt is reported where it's solved
        return False
    joint = JOINTS.get(f.joint or "", ())
    return f.thread is not None and (f.formulation or "beam") == "beam" and "thread" in joint


def refuse_inputs(inputs: Sequence, solver: str, accepted: set[tuple[str, str]] = frozenset()):
    """Raise for transferred fields this adapter doesn't apply: (role, field) pairs."""
    from puzzle.adapters.common import InputError

    for i in inputs:
        if (i.role, i.field.name) not in accepted and (i.role, "*") not in accepted:
            raise InputError(
                f"the {solver} adapter does not take a transferred {i.field.name} "
                f"({i.role}, from '{i.source}') yet",
                code="unsupported",
            )


class SolverAdapter(ABC):
    name: ClassVar[str]
    capabilities: ClassVar[Capabilities]
    # Solve steps one input file can hold; run_study splits longer studies (None: any).
    max_solve_steps: ClassVar[int | None] = None

    def chains(self, project, study) -> bool:
        """Whether this adapter, which runs one solve step per job, writes `study`'s
        steps as one job instead (Code_Aster's static steps chained in one result, so a
        pretension locks into the steps after it)."""
        return False

    # Whether it can split a run across processes (MPI, Settings > Solvers > Parallel
    # processes per run, ADR 0053); the others run one process with every core's threads.
    parallel_processes: ClassVar[bool] = False

    # Whether it tracks on the geometry itself as well as the mesh (ADR 0112: OpenMC's
    # DAGMC): the run then writes the component as the mesher assembles it to a folder
    # (`generate_mesh(..., assembly_to=)`) and sets `assembly` before `write_input`.
    tracks_geometry: ClassVar[bool] = False
    assembly: Path | None = None

    # A coupled study (ADR 0111, MultiApps): the run sets `coupling` (a `coupled.Side`:
    # what this study hands on and takes, and where the other study's input is) before
    # `write_input`; an adapter whose `Capabilities.exchanges` is empty never sees one.
    coupling: object | None = None

    def mounts(self, project: Project, study: Study) -> list[tuple[Path, str]]:
        """Folders on this machine a container run reads, as (folder, path inside),
        mounted read-only: data too large to copy into each run (ADR 0112: nuclear data
        libraries). A native run reads the folders where they are."""
        return []

    def processes(self) -> int:
        """How many processes a run uses: the setting where it can split, else one."""
        from puzzle.jobs.runtime import process_count

        return process_count() if self.parallel_processes else 1

    def settings_schema(self) -> list:
        """This solver's own settings (ADR 0023): `adapters.settings.SolverSetting`s.
        Each default is what the adapter writes without it."""
        return []

    def expert_help(self) -> str:
        """How this solver's expert pass-through is written ('' when it has none)."""
        return ""

    def check_expert(self, entries: dict[str, str]) -> list[str]:
        """Problems with pass-through entries this adapter could not place."""
        return [f"{self.name} takes no expert pass-through yet ({k})" for k in entries]

    def solver_settings(self, study: Study) -> dict:
        """The study's settings for this solver, every default filled in; InputError
        for an unknown key or a bad value."""
        from puzzle.adapters.settings import resolved

        return resolved(self.settings_schema(), study.solver_settings.get(self.name, {}))

    def check(
        self, project: Project, study: Study, *, allow_experimental: bool = False
    ) -> list[str]:
        """Return everything in `study` this solver can't handle; empty means runnable.

        Sweep steps never reach the adapter: Puzzle expands them into one run per point.
        Experimental capabilities count as unsupported unless `allow_experimental`.
        """
        caps = self.capabilities
        allowed = caps.experimental if allow_experimental else frozenset()
        component = project.get(study.component, Component)
        problems: list[str] = []
        if component.dimension not in caps.dimensions:
            problems.append(f"{self.name} does not support {component.dimension} models")
        for physics in component.physics:
            steps = caps.physics.get(physics.type)
            if steps is None:
                planned = " yet (planned)" if physics.type in caps.planned_physics else ""
                problems.append(f"{self.name} does not support {physics.type} physics{planned}")
                continue
            problems += [
                f"{self.name} does not support {s.type} {physics.type}"
                for s in study.solve_steps()
                if s.solves(physics.type) and s.type not in steps
            ]
            problems += [
                f"{self.name} does not support {f.type} in {physics.type}"
                for f in physics.features
                if f.type not in caps.features
            ]
            for f in physics.features:  # local axes (ADR 0037): refused, never ignored
                if f.axes is None:
                    continue
                axes = project.objects.get(f.axes)
                if axes is None:
                    continue  # a missing reference: Project.problems says so
                key = f"{f.type}:{axes.type}"
                if f.type == "displacement" and not all(a in f.values for a in "xyz"):
                    key += ":partial"
                if key not in caps.axes_features:
                    words = key.replace(":partial", " (some components)").replace(":", " in ")
                    problems.append(
                        f"{self.name} does not take {words} axes yet (on {f.selection})"
                    )
            problems += [  # imported fields (ADR 0044): refused, never ignored
                f"{self.name} does not take {f.type}'s {key} from an imported field yet "
                f"(on {f.selection})"
                for f in physics.features
                for key in f.fields
                if f"{f.type}:{key}" not in caps.field_features
            ]
            problems += _time_field_problems(self.name, project, study, physics, caps)
            for f in physics.features:  # some steps only (ADR 0037): refused, never ignored
                # Split studies (one job per step) see only each step's features.
                if f.steps and not (caps.feature_steps or self.max_solve_steps is not None):
                    problems.append(
                        f"{self.name} applies every feature in every step; it can't take "
                        f"{f.type} on {f.selection} in steps {f.steps} only yet"
                    )
            # A pretension is locked after its step: one job per step can't carry that.
            loaded = [
                s for s in study.solve_steps() if s.solves(physics.type) and s.type != "modal"
            ]
            chained = self.chains(project, study)
            if self.max_solve_steps is not None and len(loaded) > 1 and not chained:
                problems += [
                    f"{self.name} runs each step as its own analysis, so the pretension on "
                    f"{f.selection} can't be locked into a later step; use one step, or "
                    "CalculiX"
                    for f in physics.features
                    if f.type in PRETENSION_FEATURES
                ]
                problems += [
                    f"{self.name} runs each step as its own analysis, so fastener "
                    f"{c.name}'s pretension can't be locked into a later step; use one "
                    "step, or CalculiX"
                    for c in component.connectors
                    if c.pretension is not None and physics.type == "solid_mechanics"
                ]
            for f in physics.features:  # amplitudes (ADR 0037): refused, never ignored
                if f.amplitude is None:
                    continue
                if f.type not in caps.amplitude_features:
                    problems.append(
                        f"{self.name} does not vary {f.type} with an amplitude yet "
                        f"(on {f.selection})"
                    )
                steady = [
                    s.type
                    for s in study.solve_steps()
                    if s.solves(physics.type) and s.type not in ("transient", "explicit")
                ]  # ADR 0085: explicit steps follow amplitudes in time too
                if steady:
                    problems.append(
                        f"an amplitude on {f.type} ({f.selection}) applies in transient steps; "
                        f"this study also has {', '.join(sorted(set(steady)))} steps"
                    )
        for s in study.solve_steps():
            scheme = s.settings.get("time_scheme", "backward_euler")
            if s.type == "transient" and scheme not in caps.time_schemes:
                problems.append(f"{self.name} does not support the {scheme} time scheme")
        own = {p.type for p in component.physics}
        solved = [set(s.physics) or own for s in study.solve_steps()]
        heat_alone = bool(solved) and all(p == {"heat_transfer"} for p in solved)
        problems += [
            f"{self.name} does not support {c.capability} contact ('{c.name}')"
            for c in component.contacts
            if c.thread is None
            and c.capability not in caps.contacts | allowed
            # a bond meshed apart for its conductance is only that in a study of heat alone
            and not (
                c.type == "bonded"
                and c.conductance is not None
                and heat_alone
                and "constant" in caps.contact_conductance
            )  # fmt: skip
        ]
        if any("heat_transfer" in p for p in solved):  # ADR 0111: heat across at h ΔT
            for c in component.contacts:
                kinds = {"constant"} if c.conductance is not None else set()
                kinds |= {"pressure"} if c.conductance_per_pressure is not None else set()
                for kind in sorted(kinds - caps.contact_conductance):
                    problems.append(
                        f"{self.name} does not write a contact's "
                        + ("conductance" if kind == "constant" else
                           "conductance following the contact pressure")
                        + f" ('{c.name}')"
                    )  # fmt: skip
        problems += [  # ADR 0111: a crack is meshed open; only a solver reading it takes it
            f"{self.name} does not read a crack's G and K ('{c.name}'): Code_Aster does"
            for c in getattr(component, "cracks", [])
            if not caps.cracks
        ]
        problems += [  # ADR 0078: welds this solver doesn't write are refused
            f"{self.name} does not write a {w.formulation} weld ('{w.name}')"
            + (" in a 2D model" if component.dimension != "3d" else "")
            for w in getattr(component, "welds", [])
            # a modelled weld is a part tied on (its ties are checked as contacts)
            if (w.formulation == "line" and w.formulation not in caps.welds)
            or component.dimension != "3d"
        ]
        parts = {p.name for p in component.parts}
        problems += [  # ADR-20: "modelled" set by hand with no bead drawn is no weld at all
            f"weld '{w.name}' is modelled but has no bead part '{w.name} bead': draw it "
            "(the weld's right-click, Model the bead) or set it back to a light weld"
            for w in getattr(component, "welds", [])
            if w.formulation == "modelled" and w.type == "fillet" and f"{w.name} bead" not in parts
        ]
        problems += [  # ADR-19: one weld is modelled and checked as one fillet, so far
            f"weld '{w.name}' is on the {w.sides} side: only the arrow side is modelled so "
            "far; add the other side as a weld of its own"
            for w in getattr(component, "welds", [])
            if w.sides != "arrow"
        ]
        problems += [  # ADR 0076: a thread's own list, never a plain tie or contact pair
            f"{self.name} does not support a threaded {c.type} contact ('{c.name}')"
            for c in component.contacts
            if c.thread is not None and c.type not in caps.threads
        ]
        from puzzle.couplings import solvers_for
        from puzzle.labels import solver_label

        def _elsewhere(c: str) -> str:  # ADR 0111: the refusal names who solves it together
            others = [solver_label(s) for s in solvers_for(c) if s != self.name]
            return (
                f"; {', '.join(others)} solve{'s' if len(others) == 1 else ''} it together"
                if others
                else ""
            )

        problems += [
            f"{self.name} does not support {c} coupling"
            + (
                ""
                if caps.couplings
                else " (it solves one physics per step: solve each in its own study and pass "
                "the field on with a transfer)"
            )
            + _elsewhere(c)
            for c in component.couplings
            if c not in caps.couplings | allowed
        ]
        from puzzle.model.schema import COUPLED_PHYSICS

        present = {p.type for p in component.physics}
        problems += [  # a coupling joins two physics the component must have (ADR 0111)
            f"the {c} coupling joins {' and '.join(COUPLED_PHYSICS[c])}, and '{component.name}' "
            f"has no {' or '.join(sorted(set(COUPLED_PHYSICS[c]) - present))} physics: add "
            "it, or pass the field on with a transfer"
            for c in component.couplings
            if c in caps.couplings | allowed and not set(COUPLED_PHYSICS[c]) <= present
        ]
        problems += self._material_problems(project, component, study)
        problems += [  # ADR 0044 stage 3: graded materials and shell thicknesses
            f"{self.name} does not take {what} from an imported field yet (on {selection})"
            for selection, what, key in [
                *(
                    (a.selection, f"a material's {p}", f"material:{p}")
                    for a in component.materials
                    for p in a.fields
                ),
                *(
                    (s.selection, "a shell thickness", "shell:thickness")
                    for s in component.shell_sections
                    if s.fields
                ),
            ]  # fmt: skip
            if key not in caps.field_features
        ]
        for c in component.connectors:  # ADR 0027: refused, never ignored
            if f"{c.kind}:{c.ends}" not in caps.connectors:
                problems.append(
                    f"{self.name} does not write {c.ends} beam fasteners yet ({c.name})"
                )
            if "beam_fastener:thread" not in caps.connectors and _tapped_beam(project, c):
                problems.append(  # ADR 0076 step 4: never a plain spider on the thread
                    f"{self.name} does not write a beam bolt's tapped thread yet ({c.name})"
                )
        if component.beam_sections and not caps.beams:
            problems.append(f"{self.name} does not write beams (line bodies) yet")
        if (component.member_releases or component.member_offsets) and not caps.member_ends:
            problems.append(  # ADR 0079: refused, never ignored
                f"{self.name} doesn't write frame members' end releases or offsets yet; "
                "run the frame on PyNite"
            )
        # In a 2D model thickness sections are plane-stress thicknesses, not shells.
        if component.shell_sections and not caps.shells and component.dimension == "3d":
            problems.append(f"{self.name} does not write shells (sheet bodies) yet")
        # ADR 0023: the study's settings for this solver, and its pass-through.
        from puzzle.adapters.common import InputError
        from puzzle.adapters.settings import shared

        try:
            self.solver_settings(study)
            for s in study.solve_steps():
                for key, value in shared(s).items():
                    if key not in s.settings:
                        continue
                    taken = caps.shared_settings
                    what = f"{key} = {value}" if key == "linear_solver" else key
                    if key not in taken and f"{key}:{value}" not in taken:
                        problems.append(f"{self.name} does not translate the setting {what}")
                        continue
                    void = _setting_void(key, value, s, component)
                    steps = caps.shared_settings_steps.get(key)
                    if void is None and steps is not None and s.type not in steps:
                        void = f"{self.name} doesn't write it in a {_step_words(s)}"
                    if void is not None:
                        problems.append(f"the setting {what} has no effect here: {void}; "
                                        "remove it from the step")  # fmt: skip
        except InputError as exc:
            problems.append(f"{self.name}: {exc}")
        problems += self.check_expert(study.expert_settings.get(self.name, {}))
        from puzzle import spectra

        if spectra.wanted(study) and not caps.frame_analysis:  # ADR 0079 step 4
            if self.name not in spectra.SOLVERS:
                problems.append(f"{self.name} gives no modal participation factors, so it "
                                "can't take a response spectrum (CalculiX, Code_Aster and "
                                "PyNite do)")  # fmt: skip
            problems += [f"{self.name}: {p}" for p in spectra.check(study)]
        if not caps.frame_analysis:  # ADR 0079 step 2: PyNite's own; P-Delta and DAM too
            if study.combinations:  # a static step per combination (puzzle.combine)
                steps = study.solve_steps()
                spectrum = (len(steps) == 2 and steps[1].type == "modal"
                            and steps[1].settings.get("response_spectrum"))  # fmt: skip
                if (len(steps) != 1 and not spectrum) or steps[0].type != "stationary":
                    problems.append(f"{self.name} solves load combinations as a static step "
                                    "each: the study must have one static step (and, for a "
                                    "response spectrum, a modal step after it)")  # fmt: skip
            for s in study.solve_steps():
                for key in ("second_order", "direct_analysis"):
                    if s.settings.get(key):
                        problems.append(f"{self.name} doesn't take {key.replace('_', ' ')} "
                                        "yet (PyNite does)")  # fmt: skip
        from puzzle.element_choice import check as element_check

        problems += element_check(self.name, component)  # ADR 0082: per body
        from puzzle.cyclic import check as cyclic_check

        problems += [f"{self.name}: {p}" for p in cyclic_check(project, study, component, caps)]
        return problems

    def _material_problems(
        self, project: Project, component: Component, study: Study | None = None
    ) -> list[str]:
        """Material models and keywords this adapter can't write: refused, not dropped.
        A model counts only when the study solves its physics."""
        from puzzle.materials.registry import MODEL_PHYSICS, MODELS
        from puzzle.model.schema import Material

        solved = {p.type for p in component.physics}
        if study is not None:
            solved = {p for p in solved if any(s.solves(p) for s in study.solve_steps())}
        caps, out = self.capabilities, []
        for assignment in component.materials:
            m = project.objects.get(assignment.material)
            if not isinstance(m, Material):
                continue
            for model in m.models.used():
                if MODEL_PHYSICS.get(model) in solved and model not in caps.material_models:
                    out.append(
                        f"{self.name} does not use {MODELS.get(model, model).lower()} yet "
                        f"(material '{m.name}')"
                    )
            if m.solver_keywords.get(self.name) and not caps.material_keywords:
                out.append(f"{self.name} cannot place material keywords yet (material '{m.name}')")
        return out

    @abstractmethod
    def write_input(
        self, project: Project, study: Study, mesh: Mesh, workdir: Path, inputs: Sequence = ()
    ) -> Path:
        """Translate the study and its mesh into native input in `workdir`; return the main file.

        `inputs` are fields transferred from other studies (puzzle.transfer.Input), already
        on `mesh`'s nodes. An adapter that can't use one must refuse it (`refuse_inputs`).
        """

    def contact_summary(self, project, component, mesh=None) -> dict[str, str]:
        """What this solver is given for each contact, in its own words, by contact name
        (ADR 0056: the Contact tool's Setup tab); with a mesh, its numbers too. Built from
        the code that writes the input, so it never says what the input doesn't. {}:
        this adapter describes none."""
        return {}

    def progress(self, input_file: Path, step: int = 1, of: int = 1):
        """A `puzzle.progress.Parser` for this solver's log (ADR 0054), or None when it
        reports no progress yet. `step` of `of`: which of the study's solve steps the
        job runs, for adapters that run one step per job."""
        return None

    @abstractmethod
    def command(self, input_file: Path) -> list[str]:
        """The command line that runs the solver on `input_file` (inside its container)."""

    @abstractmethod
    def read_results(self, input_file: Path) -> Results:
        """Read the solver's output next to `input_file` into solver-neutral results."""
