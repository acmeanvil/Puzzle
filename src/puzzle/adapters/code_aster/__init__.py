"""Code_Aster adapter: .comm command file, .export run file and a MED mesh; results as tables.

Code_Aster is Puzzle's nonlinear structural solver: contact with friction, plasticity
and large deformation (STAT_NON_LINE, DYNA_NON_LINE), alongside linear statics,
dynamics, modal (CALC_MODES) and harmonic response, and linear or nonlinear heat
transfer. Material and geometric nonlinearity settings travel in per-solver
extension blocks until the neutral schema covers them.

Contact maps to its contact definitions (frictionless or Coulomb friction);
nonconformal bonded interfaces map to mesh tying (LIAISON_MAIL).
"""

from __future__ import annotations

import functools
from pathlib import Path

from puzzle.adapters.base import (
    HEAT_SOURCE_FEATURES,
    INITIAL_STRESS_FEATURES,
    LIFTING_FEATURES,
    PRETENSION_FEATURES,
    REMOTE_FEATURES,
    RIGID_REMOTE_FEATURES,
    STAGE3_FIELDS,
    STRUCTURAL_FEATURES,
    SUPPORT_FEATURES,
    SYMMETRY_FEATURES,
    THERMAL_FEATURES,
    VECTOR_FIELD_FEATURES,
    VECTOR_LOAD_FEATURES,
    Capabilities,
    SolverAdapter,
    refuse_inputs,
)
from puzzle.adapters.code_aster.comm import JOB, write_case
from puzzle.adapters.code_aster.tables import read_results as read_tables
from puzzle.adapters.code_aster.thread_springs import THREADS
from puzzle.adapters.common import (
    as_planar,
    check_selection_kinds,
    drop_helper_nodes,
    mark_mesh_nodes,
)
from puzzle.mesh.mesh import Mesh
from puzzle.model.schema import Component, Project, Study
from puzzle.results.model import Results

# What Code_Aster applies beyond each feature's catalog kind (ADR 0090 FENICS-1): held
# values on any selection's nodes; a force or a spring at a point. A pressure or a
# traction on an edge was written onto cells the model has no elements on, and nothing
# moved; fluxes and films there stopped Code_Aster without a word on the cause.
_HELD = ("body", "boundary", "edge", "point")
SELECTION_KINDS = {
    "fixed": _HELD,
    "displacement": _HELD,
    "temperature": _HELD,
    "force": ("point",),
    "elastic_support": ("point",),
    "compression_only_support": ("point",),
}


class CodeAsterAdapter(SolverAdapter):
    name = "code_aster"
    max_solve_steps = 1
    capabilities = Capabilities(
        physics={
            "solid_mechanics": frozenset(
                {"stationary", "transient", "modal", "frequency_domain", "buckling"}
            ),
            "heat_transfer": frozenset({"stationary", "transient"}),
        },
        features=STRUCTURAL_FEATURES
        | SYMMETRY_FEATURES  # ADR 0081
        | THERMAL_FEATURES
        | HEAT_SOURCE_FEATURES  # ADR 0047
        | REMOTE_FEATURES
        | RIGID_REMOTE_FEATURES
        | SUPPORT_FEATURES
        | PRETENSION_FEATURES
        | LIFTING_FEATURES
        | VECTOR_LOAD_FEATURES
        | INITIAL_STRESS_FEATURES,  # ADR 0044 stage 3
        connectors=frozenset(
            {"beam_fastener:rigid", "beam_fastener:distributing", "beam_fastener:thread"}
        ),  # ADR 0076 step 4: tapped ends
        welds=frozenset({"line"}),  # ADR 0078 step 3: SEG2 DIS_T springs, as CalculiX's
        cracks=True,  # ADR 0111: CALC_G on quarter-point tet10, tests/integration/test_cracks.py
        beams=True,  # ADR 0027, tests/integration/test_beams.py
        shared_settings=frozenset(  # ADR 0023
            {
                "linear_solver",
                "tolerance",
                "max_iterations",
                "output_every",
                "increments",
                "min_increment",
                "fixed_increments",
            }
        ),
        weak_springs=True,  # ADR 0080: tests/integration/test_weak_springs_solved.py
        thermal_bolts=True,  # ADR 0090 package 6: tests/integration/test_bolt_thermal.py
        expansion_tables=True,  # ADR 0117: tests/integration/test_cryogenic_bolts.py
        # CALC_MODES and DYNA_VIBRA solve directly here (ADR 0090 CCX-5's sibling): an
        # iterative linear solver is taken by the static, transient and buckling solves
        shared_settings_steps={
            "linear_solver": frozenset({"stationary", "transient", "buckling"})
        },  # fmt: skip
        shells=True,  # ADR 0027, tests/integration/test_shells.py
        cyclic=frozenset({"solid_mechanics"}),  # ADR 0081 step 3: LIAISON_DDL per pair
        # ADR 0037 (heat flux) and 0041 (structural loads in dynamics), benchmarked
        amplitude_features=frozenset({"heat_flux", "force", "pressure"}),
        axes_features=frozenset(
            {
                "gravity:cartesian",  # ADR 0049 step 5: made global by common.globalize
                "acceleration:cartesian",
                "rotation:cartesian",
                "rotation:cylindrical",
                "displacement:cartesian",
                "displacement:cartesian:partial",  # LIAISON_OBLIQUE (ADR 0081)
                "displacement:cylindrical",
                "force:cartesian",
            }
        ),  # ADR 0037: local axes
        contacts=frozenset(
            {
                "bonded_conformal",
                "bonded_nonconformal",
                "frictionless",
                "frictional",
                "no_separation",
                "rough",
            }
        ),
        # No couplings: one physics per job (a temperature load is a transfer's).
        threads=THREADS,  # ADR 0076: tests/integration/test_thread_benchmark.py
        # VMIS_ISOT_TRAC in STAT_NON_LINE, p and EPSP out (tests/integration/test_plasticity.py);
        # ELAS_ORTH and THER_ORTH in MASSIF axes (tests/integration/test_orthotropic.py).
        # ELAS_HYPER under Green-Lagrange strains (ADR 0111, test_hyperelasticity.py).
        material_models=frozenset(
            {"plasticity", "orthotropic_elasticity", "anisotropic_conductivity", "hyperelasticity"}
        ),  # fmt: skip
        dimensions=frozenset({"3d", "2d_planar", "2d_axisymmetric"}),
        # ADR 0044: a temperature load, a varying pressure as consistent nodal forces,
        # heat flux and film values as FORMULEs over the faces' shape functions
        # (test_imported_fields_parity.py); stage 2: tractions, body forces and
        # displacements (test_imported_vectors.py)
        field_features=frozenset(
            {
                "heat_generation:q",
                "body_temperature:T",
                "pressure:p",
                "heat_flux:q",
                "convection:h",
                "convection:T_inf",
            }
        )
        | VECTOR_FIELD_FEATURES
        | STAGE3_FIELDS,  # ADR 0044 stage 3 (tests/integration/test_imported_stage3.py)
        # A pressure varying with frequency in a harmonic step: a charge per frequency,
        # each times a hat function of FREQ (test_imported_fields_frequency.py)
        field_spectra=frozenset({"pressure:p"}),
        time_schemes=frozenset({"backward_euler", "crank_nicolson", "theta"}),
    )

    def write_input(
        self, project: Project, study: Study, mesh: Mesh, workdir: Path, inputs=()
    ) -> Path:
        refuse_inputs(inputs, "Code_Aster", {("load", "temperature"), ("feature", "*")})
        component = project.get(study.component, Component)
        as_planar(mesh, component)  # ADR 0048: a 2D model's edges are its boundary
        check_selection_kinds([f for ph in component.physics for f in ph.features], mesh,
                              "Code_Aster", SELECTION_KINDS)  # fmt: skip
        path = write_case(project, study, mesh, workdir, inputs)
        mark_mesh_nodes(path, mesh)  # pretension twins and reference nodes come after
        return path

    def contact_summary(self, project, component, mesh=None) -> dict[str, str]:
        from puzzle.adapters.code_aster.comm import contact_summary

        return contact_summary(project, component, mesh)

    def progress(self, input_file: Path, step: int = 1, of: int = 1):
        """Steps, increments, iterations and messages from the log (ADR 0054)."""
        from puzzle.adapters.code_aster.progress import CodeAsterProgress as P

        return P(input_file, step, of)

    def command(self, input_file: Path) -> list[str]:
        return ["run_aster", input_file.name]

    parallel_processes = True  # with an MPI build (ADR 0053)

    def processes(self) -> int:
        """Processes for a run: Settings > Solvers > Parallel processes per run on an
        MPI build of Code_Aster (conda-forge's openmpi variant, the -mpi image), else 1."""
        from puzzle.jobs.runtime import process_count

        n = process_count()
        return n if n > 1 and mpi_build() else 1

    def settings_schema(self) -> list:
        """Code_Aster's own settings (ADR 0023); the shared ones are on each step."""
        from puzzle.adapters.code_aster.comm import (
            ACCELERATIONS,
            LINE_SEARCHES,
            MATRICES,
            MEMORY,
            METHODS,
            ORDERINGS,
            PREDICTIONS,
            REFINEMENTS,
        )
        from puzzle.adapters.settings import SolverSetting

        return [
            SolverSetting(
                "method", "Linear solver", "SOLVEUR/METHODE", "choice", "MUMPS", METHODS,
                description="The method for every linear system; iterative ones suit large "
                "models and take a preconditioner Code_Aster chooses.",
            ),
            SolverSetting(
                "acceleration", "MUMPS acceleration", "SOLVEUR/ACCELERATION", "choice", "AUTO",
                ACCELERATIONS,
                description="Full rank is exact; low rank compresses the factors to the "
                "tolerance below, often several times faster on large 3D solids.",
            ),
            SolverSetting(
                "low_rank_threshold", "Low-rank tolerance", "SOLVEUR/LOW_RANK_SEUIL", "number",
                0.0, power=True,
                description="How far low-rank factors may differ (relative): 1e-9 keeps "
                "results to about that, larger is faster; 0 lets MUMPS decide.",
            ),
            SolverSetting(
                "ordering", "MUMPS ordering", "SOLVEUR/RENUM", "choice", "AUTO", ORDERINGS,
                power=True,
                description="How the unknowns are numbered before factoring; it sets the "
                "factors' size. METIS suits large 3D meshes.",
            ),
            SolverSetting(
                "refinement", "MUMPS refinement", "SOLVEUR/POSTTRAITEMENTS", "choice",
                "FORCE", REFINEMENTS, power=True,
                description="Iterative refinement after the solve, so large models pass "
                "Code_Aster's accuracy check (1e-6) instead of stopping with FACTOR_57; "
                "it costs a few per cent of the solve.",
            ),
            SolverSetting(
                "factor_memory", "MUMPS factors kept", "SOLVEUR/GESTION_MEMOIRE", "choice",
                "AUTO", MEMORY, power=True,
                description="In memory is fastest when they fit; on disk lets a large model "
                "run in less memory.",
            ),
            SolverSetting(
                "reac_iter", "Tangent matrix every", "NEWTON/REAC_ITER", "integer", 1,
                unit="iterations", power=True,
                description="How often a nonlinear solve rebuilds its tangent matrix: 1 every "
                "iteration (robust), more to save time when it converges easily.",
            ),
            # Convergence of nonlinear solves (STAT_NON_LINE, DYNA_NON_LINE).
            SolverSetting(
                "line_search", "Line search", "RECH_LINEAIRE/METHODE", "choice", "none",
                LINE_SEARCHES,
                description="Scales each Newton correction to lower the residual: helps "
                "contact, plasticity and large deflection that overshoot or oscillate.",
            ),
            SolverSetting(
                "line_search_iterations", "Line search iterations",
                "RECH_LINEAIRE/ITER_LINE_MAXI", "integer", 3, power=True,
                description="Trials per line search; more for a residual that is hard to "
                "lower.",
            ),
            SolverSetting(
                "prediction", "Prediction", "NEWTON/PREDICTION", "choice", "default",
                PREDICTIONS,
                description="How each increment's first guess is made; elastic is the most "
                "robust start for plasticity and contact.",
            ),
            SolverSetting(
                "matrix", "Newton matrix", "NEWTON/MATRICE", "choice", "default", MATRICES,
                description="Tangent converges in few iterations; elastic is cheaper per "
                "iteration and steadier when the tangent misleads (softening).",
            ),
            SolverSetting(
                "reac_incr", "Tangent matrix at increments", "NEWTON/REAC_INCR", "integer", 1,
                unit="increments", power=True,
                description="At an increment's start the matrix is rebuilt every n-th "
                "increment.",
            ),
            SolverSetting(
                "cutback_parts", "Cut-back into", "ECHEC/SUBD_PAS", "integer", 4,
                unit="parts",
                description="A failed increment is cut into this many smaller ones.",
            ),
            SolverSetting(
                "cutback_levels", "Cut-backs per increment", "ECHEC/SUBD_NIVEAU", "integer",
                5,
                description="How many times an increment may be cut in turn before the "
                "solve stops (5 cuts in 4 = 1/1024 of an increment).",
            ),
            SolverSetting(
                "absolute_tolerance", "Absolute residual", "CONVERGENCE/RESI_GLOB_MAXI",
                "number", None, unit="N", power=True,
                description="Converged when the largest residual force is below this, in "
                "place of the relative tolerance: for loads that are all imposed "
                "displacements, or an interface that opens everywhere.",
            ),
        ]  # fmt: skip

    def expert_help(self) -> str:
        return (
            "COMMAND.KEYWORD or COMMAND.FACTOR.KEYWORD = a Code_Aster value, set in every "
            "call of that command: STAT_NON_LINE.NEWTON.REAC_ITER = 2, "
            "MECA_STATIQUE.SOLVEUR.METHODE = 'MULT_FRONT'"
        )

    def check_expert(self, entries: dict[str, str]) -> list[str]:
        from puzzle.adapters.code_aster.expert import check
        from puzzle.adapters.common import InputError

        problems = []
        for path, value in entries.items():
            try:
                check(path, value)
            except InputError as exc:
                problems.append(f"{self.name}: {exc}")
        return problems

    def chains(self, project, study) -> bool:
        from puzzle.adapters.code_aster.comm import chained

        return chained(project, study)

    def read_results(self, input_file: Path) -> Results:
        workdir = input_file.parent
        if not list(workdir.glob("*.csv")):
            raise FileNotFoundError(
                f"Code_Aster wrote no result tables; see {JOB}.mess and the solver log"
            )
        results = read_tables(workdir)
        _node_ids(results, input_file)  # Code_Aster's numbers to Puzzle's ids, first
        _chained(results, input_file)
        _harmonic(results)
        _whole_part(results, input_file)
        _fastener_fields(results, input_file)  # before the bolts' nodes are dropped
        from puzzle.adapters.code_aster.cracks import read as read_cracks

        read_cracks(results, input_file)  # ADR 0111: G and K along the fronts
        return drop_helper_nodes(results, input_file)


def _node_ids(results, input_file: Path) -> None:
    """Nodal results by Puzzle's node ids where they aren't 1..N (`comm._node_numbers`):
    Code_Aster's tables number nodes by their place in the written mesh."""
    from puzzle.adapters.code_aster.comm import NODE_IDS

    marker = input_file.with_name(f"{JOB}.{NODE_IDS}")
    if not marker.exists():
        return
    import json

    import numpy as np

    ids = np.asarray(json.loads(marker.read_text(encoding="utf-8")), dtype=np.int64)
    for step in results.steps:
        for name, f in list(step.fields.items()):
            if f.location != "node" or not f.ids.size:
                continue
            if f.ids.min() < 1 or f.ids.max() > len(ids):
                raise ValueError(f"Code_Aster's {name} names node {int(f.ids.max())} of a "
                                 f"mesh of {len(ids)}")  # fmt: skip
            step.fields[name] = type(f)(f.name, f.location, f.components, ids[f.ids - 1],
                                        f.values)  # fmt: skip


def _chained(results, input_file: Path) -> None:
    """A chained static study's instants (comm.chained) back to their solve steps:
    step k ends at t = k, its increments before."""
    import math

    if not input_file.with_name(f"{JOB}.chain.json").exists():
        return
    for step in results.steps:
        step.index = max(1, math.ceil(step.value - 1e-9))


def _harmonic(results) -> None:
    """A harmonic response's real and imaginary tables joined (ADR 0041): each
    frequency's displacement as shown, amplitude and phase fields."""
    from puzzle.adapters.common import harmonic_fields

    for step in results.steps:
        imag = step.fields.pop("displacement_imag", None)
        real = step.fields.get("displacement")
        if imag is None or real is None:
            continue
        step.kind = "frequency_domain"
        for f in harmonic_fields(
            "displacement", real.ids, real.values, imag.at(real.ids), real.components
        ):
            step.fields[f.name] = f


def _whole_part(results, input_file: Path) -> None:
    """2D reactions made the whole part's (ADR 0048 decision 6): Code_Aster gives them
    per radian (AXIS) or per unit thickness (C_PLAN); the writer's marker says by what
    to multiply. A node shared by plane-stress parts of different thicknesses takes the
    first part's (Code_Aster's sum there mixes both)."""
    import json

    import numpy as np

    marker = input_file.with_name(f"{JOB}.totals.json")
    if not marker.exists():
        return
    spec = json.loads(marker.read_text(encoding="utf-8"))
    for step in results.steps:
        rf = step.fields.get("reaction_force")
        if rf is None:
            continue
        if "scale" in spec:
            factor = np.full(len(rf.ids), float(spec["scale"]))
        else:
            factor = np.ones(len(rf.ids))
            done = np.zeros(len(rf.ids), bool)
            for part in spec["parts"]:
                on = np.isin(rf.ids, part["nodes"]) & ~done
                factor[on], done[on] = part["t"], True
        rf.values = np.asarray(rf.values, float) * factor[:, None]


def _fastener_fields(results, input_file: Path) -> None:
    """Each step's fastener forces (ADR 0027): the bolt end faces' reactions summed, as
    a whole-model field, one row per fastener."""
    import json

    import numpy as np

    from puzzle.adapters.common import FASTENER_COMPONENTS, fastener_values
    from puzzle.results.model import Field

    marker = input_file.with_name(f"{JOB}.fasteners.json")
    if not marker.exists():
        return
    ends = json.loads(marker.read_text(encoding="utf-8"))
    for step in results.steps:
        rf = step.fields.get("reaction_force")
        if rf is None:
            continue
        reactions = {int(n): v for n, v in zip(rf.ids, rf.values, strict=True)}
        values = fastener_values(reactions, [e for e in ends if not e.get("beam")])
        if any(e.get("beam") for e in ends):  # beam bolts: their own end forces
            solid = iter(values)
            values = np.array([
                _beam_bolt_values(e, step.fields.get("beam_forces")) if e.get("beam")
                else next(solid)
                for e in ends
            ])  # fmt: skip
        ids = np.arange(1, len(ends) + 1)
        step.fields["fastener"] = Field("fastener", "global", FASTENER_COMPONENTS, ids, values)


def _beam_bolt_values(end: dict, forces):
    """A beam bolt's forces at its first end (FASTENER_COMPONENTS) from EFGE_NOEU there:
    N, Vy, Vz, T, My, Mz in the beam's axes (x along it, y the section's 1-axis)."""
    import numpy as np

    if forces is None:
        return np.full(10, np.nan)
    node = end["a"]["nodes"][0]
    at = np.flatnonzero(np.asarray(forces.ids) == node)
    if not len(at):
        return np.full(10, np.nan)
    c = {k: j for j, k in enumerate(forces.components)}
    v = np.asarray(forces.values)[at[0]]
    x = np.asarray(end["axis"], float)
    y = np.asarray(end["side"], float)
    z = np.cross(x, y)
    force = v[c["N"]] * x + v[c["Vy"]] * y + v[c["Vz"]] * z
    moment = v[c["T"]] * x + v[c["My"]] * y + v[c["Mz"]] * z
    return np.array([v[c["N"]], float(np.hypot(v[c["Vy"]], v[c["Vz"]])), v[c["T"]],
                     float(np.hypot(v[c["My"]], v[c["Mz"]])), *force, *moment])  # fmt: skip


def mpi_build() -> bool:
    """Whether the Code_Aster that runs here was built with MPI."""
    from puzzle.jobs.runtime import ContainerRuntime, NativeRuntime, runtime_for

    try:
        runtime = runtime_for("code_aster")
    except Exception:  # noqa: BLE001 - nothing to run it with: no MPI either
        return False
    if isinstance(runtime, ContainerRuntime):
        return _image_label(runtime.engine, runtime.image) == "openmpi"
    if isinstance(runtime, NativeRuntime):
        import shutil

        exe = shutil.which("run_aster", path=runtime._path())
        if exe is None:
            return False
        bin_dir = Path(exe).parent
        return any((bin_dir / name).exists() for name in ("mpiexec", "mpiexec.exe", "mpirun"))
    return False


@functools.cache
def _image_label(engine: str, image: str) -> str | None:
    import subprocess

    from puzzle.jobs.runtime import find_engine

    exe = find_engine(engine)
    if exe is None:
        return None
    probe = [exe, "image", "inspect", "--format", '{{index .Config.Labels "puzzle.mpi"}}', image]
    try:
        out = subprocess.run(
            probe, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() or None if out.returncode == 0 else None
