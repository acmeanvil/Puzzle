"""FEniCSx adapter: a fixed dolfinx script (study.py) driven by a JSON case description.

FEniCSx has two roles in Puzzle:

- Custom PDEs: `custom_pde` physics carry a user-written UFL weak form, which the
  generated script solves directly. This is Puzzle's equation-based modelling.
- A second electromagnetics solver beside Elmer, so EM studies can have a solver
  shoot-out (ADR 0011). Magnetic fields use Nedelec (N1curl) edge elements;
  frequency-domain magnetics is solved in real 2 x 2 blocks (no complex PETSc needed).

Built-in physics live in study.py, which runs inside the FEniCSx environment;
the adapter writes mesh.msh, case.json and a copy of the script, and reads back
results.npz. Implemented so far: linear elasticity (static, modal, transient by
Newmark/HHT, harmonic; ADR 0041), heat, electrostatics and magnetostatics.
Nonconformal (mortar) interfaces are not part of dolfinx, so only conformally meshed
bonded interfaces are supported, and threaded contacts (ADR 0076), whose flank springs
study.py adds to the assembled stiffness.
"""

from __future__ import annotations

from pathlib import Path

from puzzle.adapters.base import (
    ELECTROMAGNETIC_FEATURES,
    HEAT_SOURCE_FEATURES,
    PDE_FEATURES,
    REMOTE_FEATURES,
    STRUCTURAL_FEATURES,
    SUPPORT_FEATURES,
    SYMMETRY_FEATURES,
    THERMAL_FEATURES,
    VECTOR_FIELD_FEATURES,
    VECTOR_LOAD_FEATURES,
    Capabilities,
    SolverAdapter,
)
from puzzle.adapters.common import InputError
from puzzle.adapters.fenicsx.case import THREADS, fenicsx_python, read_results, write_case
from puzzle.mesh.mesh import Mesh
from puzzle.model.schema import Project, Study
from puzzle.results.model import Results


class FenicsxAdapter(SolverAdapter):
    name = "fenicsx"
    max_solve_steps = 1
    capabilities = Capabilities(
        welds=frozenset({"line"}),  # ADR 0078 step 3: springs added to K, as threads'
        # ADR 0111: static finite strain (study.solve_solid_large), fully incompressible
        # rubber in displacement and pressure (test_hyperelasticity.py)
        material_models=frozenset({"hyperelasticity"}),
        planned_physics={  # not written yet (ADR 0072): listed, never offered as working
            "electromagnetic_waves": frozenset({"frequency_domain"}),
            # ADR 0090 FENICS-3: case.py solves custom PDEs steady or transient only
            "custom_pde": frozenset({"frequency_domain", "modal"}),
        },
        physics={
            "custom_pde": frozenset({"stationary", "transient"}),
            "electric_currents": frozenset({"stationary"}),  # ADR 0111: study.solve_currents
            "electrostatics": frozenset({"stationary"}),
            "magnetic_fields": frozenset({"stationary", "transient", "frequency_domain"}),
            "heat_transfer": frozenset({"stationary", "transient"}),
            "solid_mechanics": frozenset({"stationary", "modal", "transient", "frequency_domain"}),
        },
        features=ELECTROMAGNETIC_FEATURES
        | SYMMETRY_FEATURES  # ADR 0081
        | THERMAL_FEATURES
        | HEAT_SOURCE_FEATURES  # ADR 0047
        | STRUCTURAL_FEATURES
        | PDE_FEATURES
        | REMOTE_FEATURES
        | SUPPORT_FEATURES
        | VECTOR_LOAD_FEATURES,  # ADR 0044 stage 2, uniform or from fields
        shared_settings=frozenset(  # ADR 0023
            # increments: finite strain's load steps (ADR 0111; refused on linear steps)
            {"linear_solver", "tolerance", "max_iterations", "output_every", "increments"}
        ),
        amplitude_features=frozenset({"heat_flux", "force", "pressure"}),  # benchmarked
        axes_features=frozenset(
            {
                "gravity:cartesian",  # ADR 0049 step 5: made global by common.globalize
                "acceleration:cartesian",
                "rotation:cartesian",
                "rotation:cylindrical",
                "displacement:cartesian",
                "displacement:cylindrical",
                "force:cartesian",
            }
        ),  # ADR 0037: local axes
        contacts=frozenset({"bonded_conformal"}),
        threads=THREADS,  # ADR 0076 step 5: flank springs, static steps
        # ADR 0111: direct current then the heat it makes, one run (test_joule_heating.py);
        # every other pair goes through transfers between studies.
        couplings=frozenset({"joule_heating"}),
        dimensions=frozenset({"3d", "2d_planar", "2d_axisymmetric"}),
        time_schemes=frozenset({"backward_euler", "crank_nicolson", "bdf2", "theta"}),
        # ADR 0044: face values as Lagrange functions of the field's nodal values
        # (tests/integration/test_imported_fields_parity.py)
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
        | VECTOR_FIELD_FEATURES,  # stage 2: tests/integration/test_imported_vectors.py
        # A pressure varying with frequency in a harmonic step: a load per frequency, each
        # times a hat function of frequency (test_imported_fields_frequency.py)
        field_spectra=frozenset({"pressure:p"}),
    )

    def settings_schema(self) -> list:
        """FEniCSx's own settings (ADR 0023); the shared ones are on each step."""
        from puzzle.adapters.fenicsx.case import METHODS
        from puzzle.adapters.settings import SolverSetting

        return [
            SolverSetting(
                "linear_method", "Linear solver", "PETSc ksp_type/pc_type", "choice", "lu",
                METHODS, description="Each field's own solve; iterative ones need PETSc (not "
                "in the Windows build).",
            ),
        ]  # fmt: skip

    def expert_help(self) -> str:
        return (
            "PETSc options, one per line: ksp_type = gmres, pc_type = hypre, ksp_rtol = 1e-10; "
            "they apply over the linear solver's to each field's own solve"
        )

    def check_expert(self, entries: dict[str, str]) -> list[str]:
        from puzzle.adapters.fenicsx.case import PETSC_KEY

        return [
            f"{self.name}: '{k}' is not a PETSc option name (ksp_type, pc_type, ...)"
            for k, v in entries.items()
            if not PETSC_KEY.match(k) or not str(v).strip() or " " in str(v).strip()
        ]

    def write_input(
        self, project: Project, study: Study, mesh: Mesh, workdir: Path, inputs=()
    ) -> Path:
        return write_case(project, study, mesh, workdir, inputs)

    def progress(self, input_file: Path, step: int = 1, of: int = 1):
        """Events study.py prints as tagged lines (ADR 0054)."""
        from puzzle.adapters.fenicsx.progress import FenicsxProgress

        return FenicsxProgress(input_file, step, of)

    def command(self, input_file: Path) -> list[str]:
        from puzzle.jobs.remote import RemoteRuntime
        from puzzle.jobs.runtime import ContainerRuntime, runtime_for

        runtime = runtime_for(self.name)
        in_image = isinstance(runtime, ContainerRuntime) or (
            isinstance(runtime, RemoteRuntime) and runtime.host.runtime != "native"
        )
        if in_image:
            return ["python", input_file.name]  # the image's activated environment
        python = fenicsx_python()
        if python is None:
            raise InputError(
                "no Python with dolfinx found; run `pixi install -e fenicsx` and put its bin "
                "directory on PUZZLE_SOLVER_PATH, or set PUZZLE_FENICSX_PYTHON"
            )
        return [str(python), input_file.name]

    def read_results(self, input_file: Path) -> Results:
        return read_results(input_file.parent)
