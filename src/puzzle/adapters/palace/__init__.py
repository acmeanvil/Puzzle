"""Palace (AWS, Apache-2.0), ADR 0111: full-wave electromagnetics on MFEM.

A new physics, `electromagnetic_waves`, claimed only where benchmarked
(`tests/integration/test_palace.py`): eigenmodes (`modal` steps, Palace's `Eigenmode`)
of a cavity with perfectly conducting walls, conducting walls of finite conductivity
(a quality factor from their surface impedance) and absorbing boundaries; materials by
relative permittivity and permeability, loss tangent and conductivity. Electrostatics
(the capacitance matrix) and magnetostatics driven by sheets of current
(`surface_current`, the inductance matrix; `tests/integration/test_palace_inductance.py`).
Lumped ports (ADR 0111 step 5) driven over a frequency sweep (`frequency_domain`,
Palace's `Driven`: S-parameters) or by a pulse in time (`transient`, `Transient`),
benchmarked on a parallel-plate line (`tests/integration/test_palace_ports.py`); wave
ports in the frequency domain, benchmarked on a rectangular waveguide, empty and with a
dielectric slab (`tests/integration/test_palace_wave_ports.py`); Floquet ports on a
periodic unit cell, a plane wave at any incidence, benchmarked on a dielectric slab
(`tests/integration/test_palace_floquet.py`).

It runs from Puzzle's image (`containers/palace`, built from a pinned release) or a
user's own install (`PUZZLE_PALACE_PATH`): `run.sh` runs `palace -np P config.json`,
`output.py` reads `postpro/` back.
"""

from __future__ import annotations

from pathlib import Path
from typing import ClassVar

from puzzle.adapters.base import Capabilities, SolverAdapter, refuse_inputs
from puzzle.adapters.common import InputError, check_contacts
from puzzle.adapters.palace import config, output
from puzzle.mesh.mesh import Mesh
from puzzle.model.schema import Component, Project, Study


class PalaceAdapter(SolverAdapter):
    name = "palace"
    max_solve_steps = 1
    parallel_processes = True  # Settings > Solvers > Parallel processes per run (MPI)
    capabilities: ClassVar[Capabilities] = Capabilities(
        physics={
            # ADR 0111 step 5: lumped ports driven in frequency (S-parameters) or in time
            # (tests/integration/test_palace_ports.py)
            "electromagnetic_waves": frozenset({"modal", "frequency_domain", "transient"}),
            "electrostatics": frozenset({"stationary"}),
            # ADR 0111: sheets of current (surface_current) and the inductance matrix
            "magnetic_fields": frozenset({"stationary"}),
        },
        features=config.FEATURES,
        contacts=frozenset({"bonded_conformal"}),
        # refuse_inputs: transferred and imported fields aren't written
        field_features=frozenset(),
        # ADR 0111: a unit cell's periodic pairs with Floquet ports
        # (tests/integration/test_palace_floquet.py)
        cyclic=frozenset({"electromagnetic_waves"}),
    )

    def settings_schema(self) -> list:
        """Palace's own settings (ADR 0023); the shared ones are on each step."""
        from puzzle.adapters.settings import SolverSetting

        return [
            SolverSetting(
                "order", "Element order", "Solver.Order", "integer", 2,
                description="The polynomial order of Palace's Nédélec elements, whatever "
                "the mesh's own order: 2 resolves a wavelength with a few elements, 1 needs "
                "many more.",
            ),
            SolverSetting(
                "tolerance", "Eigenvalue tolerance", "Solver.Eigenmode.Tol", "number", 1e-8,
                description="The relative residual each mode is converged to.",
                power=True,
            ),
            SolverSetting(
                "adaptive_tolerance", "Adaptive sweep tolerance", "Solver.Driven.AdaptiveTol",
                "number", 0.0, steps=frozenset({"frequency_domain"}),
                description="Above 0, a frequency sweep solves the full model at as few "
                "frequencies as it needs to build a reduced model good to this relative "
                "error, then evaluates that at every frequency asked for: a dense sweep for "
                "the cost of a few solves. 0 solves every frequency.",
            ),
            SolverSetting(
                "adaptive_samples", "Adaptive sweep samples", "Solver.Driven.AdaptiveMaxSamples",
                "integer", 20, steps=frozenset({"frequency_domain"}),
                description="The most full solves the adaptive sweep takes per excited port "
                "if its tolerance isn't met first.",
                power=True,
            ),
            SolverSetting(
                "circuit_synthesis", "Equivalent circuit", "Solver.Driven.AdaptiveCircuitSynthesis",
                "bool", False, steps=frozenset({"frequency_domain"}),
                description="Turn the adaptive sweep's reduced model into a circuit of "
                "capacitances, inductances and resistances whose first nodes are the "
                "ports, for a circuit simulator. Needs the adaptive sweep.",
            ),
        ]  # fmt: skip

    def write_input(self, project: Project, study: Study, mesh: Mesh, workdir: Path,
                    inputs=()) -> Path:  # fmt: skip
        refuse_inputs(inputs, self.name, set())
        comp = project.get(study.component, Component)
        check_contacts(comp, set(self.capabilities.contacts), "Palace")
        steps = study.solve_steps()
        if len(steps) != 1:
            raise InputError("Palace takes one solve step per run", code="unsupported")
        return config.write(project, study, mesh, workdir, steps[0],
                            self.solver_settings(study), self.processes())  # fmt: skip

    def command(self, input_file: Path) -> list[str]:
        return ["sh", input_file.name]

    def read_results(self, input_file: Path):
        return output.read(input_file.parent)

    def progress(self, input_file: Path, step: int = 1, of: int = 1):
        """Sweeps, time steps, linear and eigen residuals and warnings from its output
        (ADR 0054)."""
        from puzzle.adapters.palace.progress import PalaceProgress

        return PalaceProgress(input_file, step, of)
