"""The Advisor (ADR 0040): what to do next, computed from the project's state.

`advise(project, runs, component, study)` walks the workflow for one component and
study: geometry, selections, materials, mesh, physics, supports and loads, study, run,
results. Each step is done, needed or optional, with a short reason and one action
(a key the GUI turns into a button: `assign_material`, `add_feature:solid_mechanics:
fixed`, `run`). Nothing here blocks anything: experts ignore it.

The words come from `TEXT`, one table, so the Advisor panel, the agent (MCP
`next_steps`) and `puzzle advise` say the same thing. What each physics needs
(`NEEDS`) is the same knowledge as the `unconstrained` problem, written once.
"""

from __future__ import annotations

import contextlib
from dataclasses import asdict, dataclass

from puzzle.model.schema import Component, Geometry, Material, MeshRecipe, Project, Study

STEPS = (
    "geometry", "selections", "materials", "mesh", "physics", "conditions", "contacts", "study",
    "run", "results",
)  # fmt: skip

# Step -> (title, what it is for): the one table of the Advisor's words.
TEXT = {
    "optimise": (
        "Optimisation",
        "A design of experiments or an optimisation ran: its best "
        "point can be applied to the model.",
    ),  # fmt: skip
    "convergence": (
        "Mesh convergence",
        "The study's quantities on finer and finer meshes: whether the mesh is fine "
        "enough (ADR 0066).",
    ),  # fmt: skip
    "geometry": ("Geometry", "The shape to analyse: import a CAD file or draw a part."),
    "selections": (
        "Selections",
        "Named faces (and edges, points) where supports and loads go: pick them in the view.",
    ),
    "materials": ("Materials", "Every body needs a material with the properties the study uses."),
    "component": ("Component", "Puts the parts, their materials and a mesh recipe together."),
    "mesh": ("Mesh", "Meshing happens when a study runs; meshing now checks it first."),
    "trust": ("Trust", "A project from elsewhere runs no code until you trust it."),
    "skin_depth": (
        "Skin depth",
        "Eddy currents crowd into a skin δ deep; a conductor's elements should be δ/2 or finer.",
    ),  # ADR 0047
    "wavelength": (
        "Wavelength",
        "A wave travels at the wrong speed on elements too large for its wavelength: "
        "four per wavelength at Palace's order 2.",
    ),  # ADR 0111
    "physics": ("Physics", "What to solve: structural, heat, flow, electromagnetic…"),
    "conditions": ("Supports and loads", "What holds the model and what acts on it."),
    "contacts": (
        "Contacts",
        "How the parts meet: bonded, sliding, or with friction; check where each starts.",
    ),
    "study": ("Study", "Which analysis to run (static, modal, transient…) and on which solver."),
    "run": ("Run", "Solve the study; results are kept until the model changes."),
    "results": (
        "Results",
        "Look at them: probes, reactions, paths, cuts, plots, and exports for other tools.",
    ),
}

PORTS = ("lumped_port", "wave_port", "floquet_port")  # ADR 0111, as `post.symbols.PORTS`

# What each physics needs before a solve, as (what, feature types that give it,
# the feature to suggest, step types it applies to (empty: all)).
NEEDS = {
    "solid_mechanics": [
        ("a support", ("fixed", "displacement", "remote_displacement", "elastic_support",
                       "compression_only_support", "symmetry", "antisymmetry"), "fixed",
         ("stationary", "transient", "frequency_domain", "buckling")),
        ("a load", ("force", "pressure", "remote_force", "remote_force_rigid", "gravity",
                    "acceleration", "rotation", "bolt_pretension", "bolt_adjustment",
                    "displacement"), "force", ("stationary", "transient", "frequency_domain",
                                               "buckling")),
        # ADR 0085: an explicit run needs something moving or pushing; no support (a
        # body in flight is fine)
        ("a load or a motion", ("initial_velocity", "velocity", "force", "pressure", "gravity",
                                "acceleration", "displacement"), "initial_velocity",
         ("explicit",)),
    ],
    "heat_transfer": [
        ("a temperature or convection", ("temperature", "convection"), "temperature",
         ("stationary",)),
    ],
    "fluid_flow": [
        ("an inlet", ("velocity_inlet", "mass_flow_inlet"), "velocity_inlet", ()),
        ("an outlet", ("pressure_outlet",), "pressure_outlet", ()),
    ],
    "electrostatics": [
        ("a potential", ("electric_potential",), "electric_potential", ()),
        ("a ground", ("ground",), "ground", ()),
    ],
    # Palace's magnetostatics is driven by surface currents (ADR 0111)
    "magnetic_fields": [("a coil", ("coil_current", "stranded_coil", "surface_current"),
                         "coil_current", ())],
    "custom_pde": [("a Dirichlet condition", ("dirichlet",), "dirichlet", ())],
    # ADR 0111: a current needs a potential to flow from and a ground to flow to
    "electric_currents": [
        ("a potential", ("electric_potential",), "electric_potential", ()),
        ("a ground", ("ground",), "ground", ()),
    ],
    # ADR 0111: a porous flow's pressure is set somewhere (a flux alone leaves its level
    # free in a steady flow)
    "porous_flow": [("a pore pressure", ("pore_pressure",), "pore_pressure", ("stationary",))],
    # ADR 0111: a phase field that starts at 0 everywhere stays there
    "phase_field": [("an initial phase", ("initial_phase", "phase_value"), "initial_phase", ())],
    # ADR 0111: a level set starts as the bodies its phase is in
    "level_set": [("where its phase starts", ("initially_inside",), "initially_inside", ())],
    # ADR 0111: eigenmodes need no source; a sweep or a pulse needs a port that is
    # excited (counted by `_present`, since a port with excited = 0 drives nothing)
    "electromagnetic_waves": [
        ("an excited port", PORTS, "lumped_port", ("frequency_domain", "transient")),
    ],
}  # fmt: skip


def _present(physics) -> set[str]:
    """The feature types a physics holds, ports only when excited."""
    out = set()
    for f in physics.features:
        if f.type in PORTS:
            excited = f.values.get("excited")
            if not (excited and excited.value):
                continue
        out.add(f.type)
    return out


@dataclass
class Advice:
    step: str
    title: str
    state: str  # "done", "needed" or "optional"
    detail: str
    action: str | None = None  # a key the GUI turns into a button
    label: str = ""  # the button's words

    def as_dict(self) -> dict:
        return asdict(self)


def _feature_label(physics: str, kind: str) -> str:
    from puzzle.model.catalog import spec

    s = spec(physics, kind)
    return s.label if s else kind.replace("_", " ")


def advise(
    project: Project,
    runs=(),
    component: Component | None = None,
    study: Study | None = None,
    meshed: bool = False,
    root=None,
) -> list[Advice]:
    """The workflow's steps for `component` and `study` (each defaults to the only one,
    or the first; the study to one of the component's). `runs`: the stored run records;
    `meshed`: whether the component's mesh is on hand; `root`: the project folder, where
    a failed run's progress is read for a diagnosis (ADR 0054)."""
    from puzzle.project.status import status

    out: list[Advice] = []

    def add(step, state, detail="", action=None, label=""):
        title, why = TEXT[step]
        out.append(Advice(step, title, state, detail or why, action, label))

    if not project.trusted:  # ADR 0062: its scripts and equations wait for trust
        from puzzle.trust import holds_code

        held = holds_code(project)
        if held:
            add("trust", "needed", f"It holds code ({', '.join(held)}), which won't run "
                "until you trust the project.", "trust", "Trust this project…")  # fmt: skip
    geometries = project.of_type(Geometry)
    if not geometries:
        add("geometry", "needed", action="import_geometry", label="Import geometry…")
    else:
        add("geometry", "done", f"{len(geometries)} part{'s' * (len(geometries) > 1)}.")
    faces = [s for g in geometries for s in g.selections if s.entity != "body"]
    if not geometries:
        add("selections", "needed", "Comes after the geometry.")
    elif not faces:
        add("selections", "needed", "No faces are named yet: supports and loads go on them.",
            "pick", "Pick faces…")  # fmt: skip
    else:
        add("selections", "done", f"{len(faces)} named.")

    comps = project.of_type(Component)
    if component is None and comps:
        component = comps[0]
    materials = project.of_type(Material)
    if component is None:
        if not materials:
            add("materials", "needed", "Add one from the library first.", "add_material",
                "Add a material…")  # fmt: skip
        else:
            add("materials", "done", f"{len(materials)} in the project.")
        if geometries:  # UX-3: one form makes the recipe, component, physics and study
            add("component", "needed", "New analysis makes the mesh recipe, the component, "
                "its material and physics and a study in one go.", "new_analysis",
                "New analysis…")  # fmt: skip
            return out
        needs_mesh = not project.of_type(MeshRecipe)
        add("component", "needed",
            "Make a mesh recipe first, then a component." if needs_mesh else "",
            "new_mesh" if needs_mesh else "new_component",
            "New mesh recipe" if needs_mesh else "New component…")  # fmt: skip
        return out

    problems = project.problems()
    unassigned = [p.name for p in component.parts if not _assigned(project, component, p.name)]
    if not component.materials or unassigned:
        what = (
            f"{', '.join(unassigned)} ha{'ve' if len(unassigned) > 1 else 's'} none"
            if unassigned
            else ""
        )
        add("materials", "needed", what or "No body has a material yet.",
            "assign_material" if materials else "add_material",
            "Assign a material…" if materials else "Add a material…")  # fmt: skip
    else:
        incomplete = [p for p in problems if p.code == "incomplete_material"]
        if incomplete:
            add("materials", "needed", incomplete[0].message, "material_builder",
                "Material builder…")  # fmt: skip
        else:
            add("materials", "done", f"{len(component.materials)} assigned.")
    if meshed:
        add("mesh", "done", "Meshed.")
    else:
        add("mesh", "optional", action="mesh", label="Mesh now")
    _skin_depth(project, component, study, add)
    _wavelength(project, component, study, add)

    if not component.physics:
        add("physics", "needed", f"{component.name} solves nothing yet.", "add_physics",
            "Add physics…")  # fmt: skip
    else:
        from puzzle.labels import label

        add("physics", "done", ", ".join(label(p.type) for p in component.physics) + ".")

    studies = [s for s in project.of_type(Study) if s.component == component.id]
    if study is None or study.component != component.id:
        study = studies[0] if studies else None
    kinds = {s.type for s in study.solve_steps()} if study else set()
    missing = []
    for i, ph in enumerate(component.physics):
        present = _present(ph)
        for what, types, suggest, steps in NEEDS.get(ph.type, []):
            if steps and kinds and not (kinds & set(steps)):
                continue  # not needed by this study's steps (a free modal study: no support)
            if steps == ("explicit",) and "explicit" not in kinds:
                continue  # an explicit study's own need, only once there is one (ADR 0085)
            if not present & set(types):
                missing.append((ph.type, i, what, suggest))
    if not component.physics:
        add("conditions", "needed", "Comes after the physics.")
    elif missing:
        ph, i, what, suggest = missing[0]
        others = f" (and {len(missing) - 1} more)" if len(missing) > 1 else ""
        add("conditions", "needed", f"Needs {what}{others}.", f"add_feature:{i}:{suggest}",
            f"Add {_feature_label(ph, suggest).lower()}…")  # fmt: skip
    else:
        count = sum(len(p.features) for p in component.physics)
        add("conditions", "done", f"{count} supports and loads.")
    _contacts(project, component, add)
    _threads(project, component, root, add)

    if study is None:
        add("study", "needed", f"No study runs {component.name} yet.", "new_study", "New study…")
        return out
    from puzzle.adapters import check_study

    trouble = [p.message for p in problems if p.object == study.name]
    with contextlib.suppress(Exception):  # an adapter that can't load says nothing here
        trouble += [p for found in check_study(project, study).values() for p in found]
    coupled = _coupled_solver(component, study)
    from puzzle.solver_catalog import refusal

    missing = refusal(study.solver)  # ADR 0114: chosen or not, installing, failed
    if coupled is not None:
        add("study", "needed", *coupled)
    elif missing is not None:
        add("study", "needed", f"{study.name}: {missing.reason}.", f"install:{study.solver}",
            "Choose solvers…")  # fmt: skip
    elif trouble:
        add("study", "needed", f"{study.name}: {trouble[0]}", "solver_settings" if
            "setting" in trouble[0] else "show_problems", "Show the problems")  # fmt: skip
    else:
        from puzzle.labels import solver_label

        add("study", "done", f"{study.name} on {solver_label(study.solver)}.")

    state = status(project, runs).get(str(study.id))
    word = state.state if state else "not_run"
    if word == "up_to_date":
        add("run", "done", "Its results match the model.")
        said = _explicit_checks(project, study, root) or _estimate(project, study, root)
        add("results", "optional", said, "results", "Show results")
    elif word == "out_of_date":
        add("run", "needed", "The model changed since the last run.", "run", "Run again")
        add("results", "optional", "Older results are kept until then.", "results", "Show them")
    else:
        later = "Once the study's problems are solved." if trouble else ""
        failed = _failed_attempt(root, study, project) if root is not None and not trouble else ""
        add("run", "optional" if trouble else "needed", failed or later, "run",
            "Run again" if failed else "Run")  # fmt: skip
        add("results", "optional", "Comes after a run.")
    _optimisations(project, root, add)
    _convergence(project, study, root, add)
    return out


def _coupled_solver(component, study) -> tuple[str, str | None, str] | None:
    """ADR 0111: a study whose solver can't solve the component's couplings together,
    as the Study step's (detail, action, button): MOOSE first among those that can
    (each of the study's steps on each physics, and every coupling), else a transfer."""
    from puzzle.adapters import available_adapters
    from puzzle.labels import label, solver_label

    adapters = available_adapters()
    own = adapters.get(study.solver)
    lacking = [c for c in component.couplings if own is None or c not in own.capabilities.couplings]
    if not lacking or own is None:
        return None
    steps = {s.type for s in study.solve_steps()}
    kinds = {p.type for p in component.physics}
    order = ["moose", *sorted(set(adapters) - {"moose"})]
    can = [
        k for k in order
        if k in adapters and set(component.couplings) <= adapters[k].capabilities.couplings
        and all(st in adapters[k].capabilities.physics.get(t, ()) for st in steps for t in kinds)
    ]  # fmt: skip
    said = f"{solver_label(study.solver)} doesn't solve {label(lacking[0]).lower()} together"
    if not can:
        return (f"{said}, and no solver here does: pass the field on with a transfer",
                "show_problems", "Show the problems")  # fmt: skip
    return (f"{said}; {', '.join(solver_label(k) for k in can)} "
            f"{'does' if len(can) == 1 else 'do'}.", f"solver:{can[0]}",
            f"Run it on {solver_label(can[0])}")  # fmt: skip


def _skin_depth(project: Project, component, study, add) -> None:
    """ADR 0047: a conductor meshed coarser than half its skin depth."""
    from puzzle.magnetics import warnings

    studies = {s.name: s for s in project.of_type(Study) if s.component == component.id}
    found = [w for w in warnings(project) if w.object in studies]
    if study is not None:
        found = [w for w in found if w.object == study.name] or found
    if found:
        target = studies[found[0].object]
        add("skin_depth", "needed", found[0].message, f"skin_depth:{target.id}",
            "Add a skin-depth refinement")  # fmt: skip


def _wavelength(project: Project, component, study, add) -> None:
    """ADR 0111: a body meshed coarser than its wavelength needs at Palace's order."""
    from puzzle.waves import warnings

    studies = {s.name: s for s in project.of_type(Study) if s.component == component.id}
    found = [w for w in warnings(project) if w.object in studies]
    if study is not None:
        found = [w for w in found if w.object == study.name] or found
    if found:
        target = studies[found[0].object]
        add("wavelength", "needed", found[0].message, f"wavelength:{target.id}",
            "Size the mesh for the wavelength")  # fmt: skip


_ESTIMATES: dict[str, str] = {}  # run id -> the estimate's words (runs never change)
LARGEST_ESTIMATE = 100_000  # elements: past it the Advisor leaves the estimate out


def _estimate(project: Project, study, root) -> str:
    """ADR 0066 phase 2: the newest run's error estimate in words ("error 12 % (energy
    norm), largest at B/Fillet: refine there"), or "" when it has none."""
    if root is None:
        return ""
    from pathlib import Path

    from puzzle.post import estimates
    from puzzle.post.derived import run_for
    from puzzle.project.layout import RESULTS_DIR
    from puzzle.results.store import ResultStore

    try:
        store = ResultStore(Path(root) / RESULTS_DIR)
        record = run_for(project, store, study.id)
        if record.run_id not in _ESTIMATES:
            mesh = store.read_mesh(record.mesh_id)
            if sum(len(b.ids) for b in mesh.blocks if b.dim == 3) > LARGEST_ESTIMATE:
                return ""  # too slow to work out on every refresh: error_estimate does
            est = estimates.of_run(project, store, record.run_id)
            target = study.convergence.target if study.convergence else 0.02
            words = estimates.words(mesh, est, target)
            _ESTIMATES[record.run_id] = words[0].upper() + words[1:] + "."
        return _ESTIMATES[record.run_id]
    except Exception:  # noqa: BLE001 - not every run has a field to estimate from
        return ""


def _explicit_checks(project: Project, study, root) -> str:
    """ADR 0085 decision 5: an explicit run's energy balance, hourglass and added mass
    in words, from its stored frames; "" for other studies or when all is well."""
    if root is None or not any(s.type == "explicit" for s in study.solve_steps()):
        return ""
    from pathlib import Path

    from puzzle import explicit
    from puzzle.post.derived import run_for
    from puzzle.project.layout import RESULTS_DIR
    from puzzle.results.store import ResultStore

    try:
        store = ResultStore(Path(root) / RESULTS_DIR)
        record = run_for(project, store, study.id)
        found = explicit.run_checks(store.read_results(record.run_id))
    except Exception:  # noqa: BLE001 - no stored run to read: nothing to say
        return ""
    if not found:
        return "The energy balance holds; hourglass energy and added mass are small."
    return " ".join(text[0].upper() + text[1:] + "." for _code, text in found)


def _convergence(project: Project, study, root, add) -> None:
    """ADR 0066: the study's mesh convergence verdict, from levels already run (never
    solved here): "Largest total deformation: converged within 0.4 % (GCI)"."""
    from puzzle.model.schema import MeshStudy

    if study is None or root is None:
        return
    checks = [m.check() for m in project.of_type(MeshStudy) if m.study == study.id]
    if study.convergence is not None:
        checks.insert(0, study.convergence)
    if not checks:
        return
    from pathlib import Path

    from puzzle import convergence as conv
    from puzzle.project.layout import RESULTS_DIR
    from puzzle.results.store import ResultStore

    try:
        c = checks[0]
        store = ResultStore(Path(root) / RESULTS_DIR)
        lv = conv.run(project, study, Path(root), Path(root), store=store, count=c.levels,
                      ratio=c.ratio, outputs=c.quantities, read_only=True)  # fmt: skip
        ran = sum(1 for x in lv if x.run)
        if ran < len(lv):
            add("convergence", "optional", f"{ran} of {len(lv)} meshes run.",
                f"convergence:{study.id}", "Check mesh convergence…")  # fmt: skip
            return
        vs = conv.verdicts(lv, c.target)
        bad = [v for v in vs if v.state != "converged"]
        words = "; ".join(f"{v.quantity}: {v.words}" for v in (bad or vs))
        add("convergence", "needed" if bad else "done", words + ".",
            f"convergence:{study.id}" if bad else None,
            "Check mesh convergence…" if bad else "")  # fmt: skip
    except Exception:  # noqa: BLE001 - the Advisor never fails over a convergence check
        return


def _optimisations(project: Project, root, add) -> None:
    """An optimisation's best point, suggested and never applied by itself (ADR 0063
    item 6): "Apply the best point: t = 6 mm: Mass 2.1 kg, every constraint holds"."""
    from puzzle.model.schema import Optimisation

    opts = project.of_type(Optimisation)
    if not opts or root is None:
        return
    from pathlib import Path

    from puzzle import optimise
    from puzzle.project.layout import RESULTS_DIR
    from puzzle.results.store import ResultStore

    try:
        store = ResultStore(Path(root) / RESULTS_DIR)
        for opt in opts:
            said = optimise.suggestion(project, opt, optimise.points(project, store, opt))
            if said:
                add("optimise", "optional", f"{opt.name}: {said}.", f"apply_best:{opt.id}",
                    "Apply best…")  # fmt: skip
    except Exception:  # noqa: BLE001 - the Advisor never fails over an optimisation
        return


def _contacts(project, component, add) -> None:
    """ADR 0056: parts that may need contacts, and bodies held only by sliding ones
    (warnings that need no mesh; the Contact tool checks the rest on the mesh)."""
    from puzzle.contact_check import held_by_contact_only

    if len(component.parts) < 2:
        return
    if not component.contacts and not component.connectors:
        add("contacts", "optional", f"{len(component.parts)} parts and no contacts: find where "
            "they touch.", "find_contacts", "Find contacts…")  # fmt: skip
        return
    found = held_by_contact_only(project, component)
    if found:
        add("contacts", "needed", found[0].message, "contact_tool", "Contact tool")
    elif component.contacts:
        n = len(component.contacts)
        add("contacts", "done", f"{n} contact{'s' * (n > 1)}; the Contact tool checks where "
            "they start.", "contact_tool", "Contact tool")  # fmt: skip


# Coaxial-cylinder checks by the geometry they read: OCC is slow, the Advisor refreshes.
_CYLINDERS: dict = {}


def _threads(project, component, root, add) -> None:
    """ADR 0076: a bonded tapped hole (a bolt ending in a tapped hole's wall, or a bond
    between two coaxial cylinders) carries its load thread by thread, not evenly; a
    thread on the contact says how. Notes only: nothing here is needed to solve."""
    from puzzle.model.schema import BoltType

    for f in component.connectors:
        joint = f.joint
        if joint is None and f.type is not None:
            bolt_type = project.objects.get(f.type)
            joint = bolt_type.joint if isinstance(bolt_type, BoltType) else None
        if joint in ("tapped", "stud_tapped"):
            add("contacts", "optional", f"Bolt {f.name} is bonded along its tapped hole's "
                "wall: the first engaged thread carries the most, which a threaded contact "
                "shows (a solid bolt's shank on a thread face; ADR 0076).")  # fmt: skip
            break
    if root is None:
        return
    for i, c in enumerate(component.contacts):
        if c.type != "bonded" or c.thread is not None:
            continue
        if _coaxial(project, component, c, root):
            add("contacts", "optional", f"{c.name} bonds two coaxial cylinders (a tapped "
                "hole, a screw in a nut?): as a thread it carries the load along the "
                "flanks, thread by thread, with the nut's wedge.", f"thread:{i}",
                "Make it a thread…")  # fmt: skip


def _coaxial(project, component, contact, root) -> bool:
    import json
    from pathlib import Path

    parts = {p.name: p for p in component.parts}
    try:
        key_parts = []
        for ref in (contact.source, contact.target):
            part = parts.get(ref.split("/", 1)[0])
            if part is None:
                return False
            geo = project.objects.get(part.geometry)
            stamp = 0.0
            if getattr(geo, "source", None):
                with contextlib.suppress(OSError):
                    stamp = (Path(root) / geo.source).stat().st_mtime
            key_parts.append((geo.model_dump_json(), part.translation, part.rotation, stamp))
        from puzzle.operators import parameter_values

        key = (str(component.id), contact.source, contact.target, json.dumps(
            [key_parts, parameter_values(project)], default=str))  # fmt: skip
        if key not in _CYLINDERS:
            from puzzle.geometry.contacts import contact_cylinders

            if len(_CYLINDERS) > 256:
                _CYLINDERS.clear()
            _CYLINDERS[key] = contact_cylinders(project, component, contact, root) is not None
        return _CYLINDERS[key]
    except Exception:  # noqa: BLE001 - a note only: no OCC, an unreadable file
        return False


def _failed_attempt(root, study: Study, project: Project | None = None) -> str:
    """Why the study's last attempt failed, from its progress (ADR 0054), or ''."""
    from puzzle import convergence_assess, progress

    try:
        folder = progress.latest_attempt_folder(root, study.name)
        events = progress.read(folder) if folder is not None else []
    except OSError:
        return ""
    s = progress.state(events)
    if not s.failed and not any(isinstance(e, progress.Diverged) for e in events):
        return ""
    comp = project.objects.get(study.component) if project is not None else None
    sliding = {"frictionless", "frictional", "rough", "no_separation"}
    has_contact = any(c.type in sliding for c in comp.contacts) if comp is not None else None
    head = f"The last run failed ({s.failed})." if s.failed else "The last run failed."
    if study.solver == "calculix":
        assessed = convergence_assess.assess(
            events,
            folder,
            solver=study.solver,
            project=project,
            study=study,
            has_contact=has_contact,
        )
        if assessed.verdict in (
            convergence_assess.VERDICT_NO_SOLUTION,
            convergence_assess.VERDICT_FIXABLE,
            convergence_assess.VERDICT_CANT_TELL,
        ):
            nxt = assessed.next_step.get("action", "")
            return f"{head} {assessed.summary}" + (f" {nxt}" if nxt else "")
    found = progress.diagnose(
        events, has_contact=has_contact, run_folder=folder, solver=study.solver
    )
    return f"{head} {found[0].text}" if found else head


def _assigned(project: Project, comp: Component, part: str) -> bool:
    """Whether some material assignment covers the part (its name, or a selection of
    it)."""
    return any(a.selection == part or a.selection.startswith(f"{part}/") for a in comp.materials)


def next_step(advice: list[Advice]) -> Advice | None:
    """The first needed step: what the Advisor points at."""
    return next((a for a in advice if a.state == "needed"), None)
