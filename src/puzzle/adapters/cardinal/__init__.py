"""Cardinal (Argonne, LGPL-2.1): OpenMC and MOOSE's heat conduction solved together on
Puzzle's geometry and mesh (ADR 0112 decision 8, route B; step 6).

A component carrying `radiation_transport` and `heat_transfer` joined by the
`neutronics_feedback` coupling is one Cardinal run (`inputfile.write`): OpenMC the main
application (`OpenMCCellAverageProblem` on the tally mesh, the model written by route A's
own job, `openmc_job.py --xml`, on the `.h5m` built in OpenMC's image), MOOSE's heat
conduction the sub-application (`moose.inputfile`'s own input for the heat alone,
unchanged: the nuclear heating comes in through its command line, a `CoupledForce` on the
temperature). Each pass OpenMC runs at the bodies' temperatures, its heating goes to the
heat solve, and (with `temperature_feedback`) the temperatures solved come back as each
DAGMC cell's average; the passes are the main application's time steps. With
`solid_mechanics` too, joined to the heat by `thermal_expansion`, the sub-application is
MOOSE's thermo-mechanical input (the structure solved with the heat each pass; Cardinal's
image carries the solid mechanics module).

Its own settings: OpenMC's (particles, batches, inactive batches, seed, photons, facet
angle), `iterations` (passes), `relaxation` (each pass's share of the new heating: below 1
damps the swing between passes) and `temperature_feedback` (off: OpenMC at the bodies'
given temperatures, the heating one way into the heat, one pass: route A's chain with a
transfer, in one run).

Results (`output.read`): the heat solve's (temperature, heat flux; displacement and
stress with the structure), and the last pass's
`nuclear_heating` (W/m³) with its relative error on Puzzle's element ids, `k_eff` and its
standard deviation for an eigenvalue step, and `cardinal.json`'s pass-by-pass totals.
"""

from __future__ import annotations

from pathlib import Path
from typing import ClassVar

from puzzle.adapters.base import Capabilities, refuse_inputs
from puzzle.adapters.common import InputError
from puzzle.adapters.moose import inputfile as moose_input
from puzzle.adapters.openmc import FEATURES as OPENMC_FEATURES
from puzzle.adapters.openmc import OpenMCAdapter
from puzzle.mesh.mesh import Mesh
from puzzle.model.schema import Component, Project, Study

COUPLING = "neutronics_feedback"
EXPANSION = "thermal_expansion"
# MOOSE's heat and structural features (moose.inputfile.HEAT, SOLID) beside OpenMC's but
# dosimetry
FEATURES = (OPENMC_FEATURES - {"dosimetry_reaction"}) | moose_input.HEAT | moose_input.SOLID


class CardinalAdapter(OpenMCAdapter):
    name = "cardinal"
    max_solve_steps = 1
    tracks_geometry = True
    capabilities: ClassVar[Capabilities] = Capabilities(
        # a fixed source's heating, or an eigenvalue step's at its power; the heat steady
        # (tests/integration/test_cardinal.py)
        physics={
            "radiation_transport": frozenset({"stationary", "eigenvalue"}),
            "heat_transfer": frozenset({"stationary", "eigenvalue"}),
            "solid_mechanics": frozenset({"stationary", "eigenvalue"}),
        },
        features=FEATURES,
        contacts=frozenset({"bonded_conformal"}),  # bodies touch; heat passes freely
        couplings=frozenset({COUPLING, EXPANSION}),
        field_features=frozenset(),
    )

    def settings_schema(self) -> list:
        from puzzle.adapters.settings import SolverSetting

        return [*super().settings_schema(), *[
            SolverSetting(
                "iterations", "Passes", "Executioner/num_steps", "integer", 4,
                description="Transport, then heat, then the temperatures back into the "
                "transport: how many times. Without temperature feedback, one.",
            ),
            SolverSetting(
                "relaxation", "Relaxation", "Problem/relaxation_factor", "number", 1.0,
                description="Each pass's share of the new heating, the rest the last "
                "pass's: below 1 damps a coupling that swings between passes.",
                power=True,
            ),
            SolverSetting(
                "temperature_feedback", "Temperature feedback", "temperature transfer",
                "bool", True,
                description="The temperatures solved go back into the transport (Doppler "
                "broadening). Off: the transport at the bodies' given temperatures, its "
                "heating into the heat solve once.",
            ),
        ]]  # fmt: skip

    def check(self, project: Project, study: Study, *, allow_experimental: bool = False):
        problems = super().check(project, study, allow_experimental=allow_experimental)
        comp = project.get(study.component, Component)
        kinds = {p.type for p in comp.physics}
        if not {"radiation_transport", "heat_transfer"} <= kinds:
            problems.append("cardinal solves radiation transport and heat transfer together: "
                            "the component needs both")  # fmt: skip
        if COUPLING not in comp.couplings:
            problems.append("cardinal: add the neutronics feedback coupling to the component")
        if "solid_mechanics" in kinds and EXPANSION not in comp.couplings:
            problems.append("cardinal solves the structure with the heat through thermal "
                            "expansion: add that coupling")  # fmt: skip
        try:
            settings = self.solver_settings(study)
            if not settings["iterations"] >= 1 or not 0 < settings["relaxation"] <= 1:
                problems.append("cardinal: at least one pass, and a relaxation in (0, 1]")
        except InputError:
            pass
        return problems

    def write_input(self, project: Project, study: Study, mesh: Mesh, workdir: Path,
                    inputs=()) -> Path:  # fmt: skip
        from puzzle.adapters.cardinal import inputfile

        refuse_inputs(inputs, self.name, set())
        steps = study.solve_steps()
        if len(steps) != 1:
            raise InputError("Cardinal takes one solve step per run", code="unsupported")
        return inputfile.write(project, study, mesh, workdir, steps[0],
                               self.solver_settings(study), self.assembly)  # fmt: skip

    def command(self, input_file: Path) -> list[str]:
        return ["sh", input_file.name]

    def read_results(self, input_file: Path):
        from puzzle.adapters.cardinal import output

        return output.read(input_file.parent)

    def progress(self, input_file: Path, step: int = 1, of: int = 1):
        return None
