"""MOOSE (Idaho National Laboratory, LGPL-2.1), ADR 0111.

Several physics of one component solved together is what MOOSE is in Puzzle for (step
4); this first adapter (step 2) proves the chain on single physics, each claimed only
where benchmarked (`tests/integration/test_moose.py`): static structural (fixed,
displacement, force, pressure; small strain, or finite strain under large deflection)
and steady and transient heat (temperature, heat flux, convection; backward Euler,
BDF2, Crank-Nicolson), elastic and conducting materials with single values. Step 6:
large deflection, von Mises plasticity (one hardening curve) and Neo-Hookean rubber in
static steps, their loads ramped over pseudo-time increments
(`inputfile.load_increments`; `tests/integration/test_element_choice.py`,
`test_plasticity.py`, `test_hyperelasticity.py`). Modal steps, a solve per mode
(`test_benchmarks.py`), and structural transients solved directly, Newmark or HHT with
Rayleigh damping, plastic materials included (`test_dynamics.py`, `test_plasticity.py`).
Body loads: gravity, linear acceleration and rotation (`test_body_loads.py`).
Navier-Stokes (`flow.py`): steady laminar flow, with heat carried in it, by MOOSE's
finite-volume Physics (`test_channel_flow.py`, `test_heated_channel.py`,
`test_cfd_shootout.py`), and k-epsilon with wall functions by SIMPLE
(`test_turbulent_channel.py`). Flow in time and fluid-structure interaction by
MOOSE's finite-element Navier-Stokes on a moving mesh (`fsi.py`, `test_fsi.py`).
A phase field, Allen-Cahn or Cahn-Hilliard (`phasefield.py`, `test_phase_field.py`).
Two heat studies on their own meshes solved together by MultiApps, a coupled study
(`multiapp.py`, `test_coupled_studies.py`).

It runs from Puzzle's thin image over the official one (`containers/moose`, pinned by
digest: the login shell its entrypoint gives is what puts MOOSE on the path), or a
user's own install (`PUZZLE_MOOSE_PATH`, natively): `run.sh` runs `combined-opt -i
job.i` (under `mpiexec -n P` with Parallel processes per run), `output.py` reads the
Exodus file back.
"""

from __future__ import annotations

from pathlib import Path
from typing import ClassVar

from puzzle.adapters.base import Capabilities, SolverAdapter, refuse_inputs
from puzzle.adapters.common import InputError
from puzzle.adapters.moose import inputfile, multiapp, output
from puzzle.mesh.mesh import Mesh
from puzzle.model.schema import Project, Study


class MooseAdapter(SolverAdapter):
    name = "moose"
    max_solve_steps = 1
    parallel_processes = True  # Settings > Solvers > Parallel processes per run (MPI)
    capabilities: ClassVar[Capabilities] = Capabilities(
        physics={
            # modal: test_benchmarks.py's fixed and free bars; transient (direct Newmark or
            # HHT): test_dynamics.py
            "solid_mechanics": frozenset({"stationary", "modal", "transient"}),
            # and steady heat in a flow: tests/integration/test_heated_channel.py
            "heat_transfer": frozenset({"stationary", "transient"}),
            "electric_currents": frozenset({"stationary"}),
            # Navier-Stokes (flow.py): steady laminar, tests/integration/test_channel_flow.py;
            # k-epsilon, test_turbulent_channel.py; in time by the finite-element flow
            # (fsi.py): the start-up of plane Poiseuille flow, test_fsi.py
            "fluid_flow": frozenset({"stationary", "transient"}),
            # Darcy flow (porous.py): tests/integration/test_porous_flow.py
            "porous_flow": frozenset({"stationary", "transient"}),
            # a phase field (phasefield.py): Allen-Cahn's shrinking cylinder and a
            # Cahn-Hilliard droplet's Gibbs-Thomson potential, test_phase_field.py
            "phase_field": frozenset({"transient"}),
            # a level set (levelset.py): a translated cylinder and Olsson's vortex
            # reversed, tests/integration/test_level_set.py
            "level_set": frozenset({"transient"}),
        },
        features=inputfile.FEATURES,
        amplitude_features=inputfile.AMPLITUDES,
        contacts=inputfile.CONTACTS,
        # mortar ModularGapConductanceConstraint: tests/integration/test_gap_conductance.py
        contact_conductance=frozenset({"constant", "pressure"}),
        # step 4: heat and structure in one solve, alpha (T - T_ref) as an eigenstrain;
        # E(T) and nu(T) from the tables (tests/integration/test_moose.py
        # test_a_hot_bar_softens_as_its_table_says)
        # poroelasticity: Biot consolidation, tests/integration/test_consolidation.py;
        # fluid-structure interaction (fsi.py): a bar pushing a liquid column against
        # its modal series, tests/integration/test_fsi.py
        couplings=frozenset(
            {
                "thermal_expansion",
                "temperature_dependent_elasticity",
                "joule_heating",
                "poroelasticity",
                "fluid_structure_interaction",
            }
        ),  # fmt: skip
        time_schemes=frozenset(inputfile.SCHEMES),
        # step 6: Neo-Hookean (Mooney-Rivlin refused), tests/integration/test_hyperelasticity.py;
        # von Mises plasticity, one hardening curve, tests/integration/test_plasticity.py
        material_models=frozenset({"hyperelasticity", "plasticity"}),
        # step 6: a static step's loads ramped over pseudo-time (inputfile.load_increments);
        # Newton's tolerance and limit, GMRES on BoomerAMG (inputfile._settings,
        # tests/integration/test_moose.py)
        shared_settings=frozenset({"increments", "tolerance", "max_iterations", "linear_solver"}),
        # the eigen solve is its own (Krylov-Schur, shift-invert by MUMPS)
        shared_settings_steps={"linear_solver": frozenset({"stationary", "transient"})},
        # refuse_inputs: transferred and imported fields aren't written yet
        field_features=frozenset(),
        # a coupled study (multiapp.py): heat in two studies, temperature one way and heat
        # flux the other, tests/integration/test_coupled_studies.py
        exchanges=multiapp.FIELDS,
    )

    def settings_schema(self) -> list:
        """MOOSE's own settings (ADR 0023); the shared ones are on each step."""
        from puzzle.adapters.settings import SolverSetting

        return [
            SolverSetting(
                "linear_tolerance", "Linear tolerance", "Executioner/l_tol", "number", 1e-10,
                power=True,
                description="Each Newton iteration's linear solve, relative: what an "
                "iterative linear solver is held to (the direct one meets it at once).",
            ),
            SolverSetting(
                "automatic_scaling", "Automatic scaling", "Executioner/automatic_scaling",
                "bool", False, power=True,
                description="Scale each variable's equations to one size, which helps "
                "Newton when physics of very different sizes are solved together (on "
                "already beside friction and heat).",
            ),
        ]  # fmt: skip

    def expert_help(self) -> str:
        return (
            "Block/parameter = value, one per line, as MOOSE's own command-line overrides: "
            "Executioner/nl_max_its = 30; Physics/SolidMechanics/QuasiStatic/all/strain = "
            "FINITE; a block the input lacks is made (Preconditioning/smp/type = SMP). "
            "Lists are quoted: 'lu mumps'."
        )

    def check_expert(self, entries: dict[str, str]) -> list[str]:
        from puzzle.adapters.moose.expert import check

        problems = []
        for path, value in entries.items():
            try:
                check(path, value)
            except InputError as exc:
                problems.append(f"{self.name}: {exc}")
        return problems

    def write_input(self, project: Project, study: Study, mesh: Mesh, workdir: Path,
                    inputs=()) -> Path:  # fmt: skip
        steps = study.solve_steps()
        if len(steps) != 1:
            raise InputError("MOOSE takes one solve step per run", code="unsupported")
        # a flow study's velocity carrying a level set (levelset.py), else nothing yet
        tracks = "level_set" in (set(steps[0].physics) or {
            ph.type for ph in project.objects[study.component].physics})  # fmt: skip
        refuse_inputs(inputs, self.name, {("load", "velocity")} if tracks else set())
        velocity = next((i.field for i in inputs if i.field.name == "velocity"), None)
        return inputfile.write(project, study, mesh, workdir, steps[0], self.processes(),
                               coupling=self.coupling, velocity=velocity)  # fmt: skip

    def command(self, input_file: Path) -> list[str]:
        return ["sh", input_file.name]

    def read_results(self, input_file: Path):
        return output.read(input_file.parent)

    def progress(self, input_file: Path, step: int = 1, of: int = 1):
        """Time steps, Newton's residuals, cut-backs and messages from its output (ADR 0054)."""
        from puzzle.adapters.moose.progress import MooseProgress

        return MooseProgress(input_file, step, of)
