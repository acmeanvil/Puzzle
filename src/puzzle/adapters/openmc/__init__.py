"""OpenMC (MIT), ADR 0112 route A: Monte Carlo neutron and photon transport on the
component's own geometry (DAGMC), tallied on Puzzle's mesh.

A fixed-source transport (`stationary` steps: point and volume sources, each a spectrum
and a strength) or a k-eigenvalue one (`eigenvalue` steps, heating scaled by the step's
power); results are each element's nuclear heating and neutron flux with their relative
errors, and k_eff. Outer faces are vacuum: OpenMC's box round the model is.

It runs from Puzzle's image (`containers/openmc`, a thin layer over the official image
pinned by digest; the maintainer's choice for step 2, since DAGMC needs pymoab and the
mesh tally libMesh), the study's nuclear data library mounted read-only: `spec.py` writes
the run folder, `openmc_job.py` runs there, `output.py` reads it back.
"""

from __future__ import annotations

from pathlib import Path
from typing import ClassVar

from puzzle.adapters.base import Capabilities, SolverAdapter, refuse_inputs
from puzzle.adapters.common import InputError
from puzzle.adapters.openmc import output, spec
from puzzle.mesh.mesh import Mesh
from puzzle.model.schema import Component, Project, Study

# step 6: mirrors and bodies' temperatures (tests/integration/test_openmc_doppler.py)
FEATURES = frozenset({"point_source", "volume_source", "plasma_source", "vacuum_boundary",
                      "dosimetry_reaction", "reflective_boundary",
                      "transport_temperature"})  # fmt: skip


class OpenMCAdapter(SolverAdapter):
    name = "openmc"
    max_solve_steps = 1
    tracks_geometry = True
    capabilities: ClassVar[Capabilities] = Capabilities(
        physics={"radiation_transport": frozenset({"stationary", "eigenvalue", "irradiation"})},
        features=FEATURES,
        contacts=frozenset({"bonded_conformal", "bonded_nonconformal"}),  # bodies touch
        field_features=frozenset(),  # refuse_inputs: no transferred or imported fields
    )

    def settings_schema(self) -> list:
        """OpenMC's own settings (ADR 0023, decision 5); the defaults are a quick look:
        more particles bring each element's relative error down as 1/sqrt(N)."""
        from puzzle.adapters.settings import SolverSetting

        return [
            SolverSetting(
                "particles", "Particles per batch", "settings.particles", "integer", 100_000,
                description="Histories followed in each batch. The relative error of a "
                "tally falls as one over the square root of all the histories run.",
            ),
            SolverSetting(
                "batches", "Batches", "settings.batches", "integer", 20,
                description="Batches run; statistics come from the spread between them. An "
                "eigenvalue run counts its inactive batches among them.",
            ),
            SolverSetting(
                "inactive", "Inactive batches", "settings.inactive", "integer", 5,
                steps=frozenset({"eigenvalue"}),
                description="Eigenvalue runs: the first batches, run only to converge the "
                "fission source, tallying nothing. Must be fewer than the batches.",
            ),
            SolverSetting(
                "seed", "Random seed", "settings.seed", "integer", 1,
                description="The same seed, model and settings give the same answer.",
                power=True,
            ),
            SolverSetting(
                "photon_transport", "Follow photons", "settings.photon_transport", "bool",
                True,
                description="Follow the photons neutrons make, so their energy is deposited "
                "where they go. Off, it is deposited where they are born: faster, wrong in "
                "thin or light parts.",
            ),
            SolverSetting(
                "facet_angle", "Facet angle", "dagmc facet angle", "number", 1.0, unit="deg",
                description="How far each triangle of a curved face may turn: the geometry "
                "OpenMC tracks on is faceted, and smaller angles keep its volume closer to "
                "the CAD's (each volume's difference is reported). A sphere loses about "
                "1e-4 of its volume at 1 degree.",
                power=True,
            ),
        ]  # fmt: skip

    def check(self, project: Project, study: Study, *, allow_experimental: bool = False):
        problems = super().check(project, study, allow_experimental=allow_experimental)
        if study.morph is not None:
            problems.append("openmc tracks on the CAD geometry, which a morphed mesh no "
                            "longer matches")  # fmt: skip
        try:
            settings = self.solver_settings(study)
            if any(s.type == "eigenvalue" for s in study.solve_steps()) and (
                settings["inactive"] >= settings["batches"]
            ):
                problems.append("openmc: the inactive batches must be fewer than the batches")
            if not settings["particles"] > 0 or not settings["facet_angle"] > 0:
                problems.append("openmc: particles and the facet angle must be above zero")
        except InputError:
            pass  # the base check reports it
        return problems

    def mounts(self, project: Project, study: Study) -> list[tuple[Path, str]]:
        """The library (and fill) read-only at /nuclear-data/<id> (ADR 0112 decision 9)."""
        try:
            entries = spec.libraries(project, study)
            chain = spec.chain_entry(project, study)
        except InputError:
            return []  # write_input says what's missing
        out = [(e.cross_sections.parent, f"{spec.DATA_MOUNT}/{e.id}") for e in entries]
        if chain is not None:  # an irradiation's depletion chain (step 5)
            out.append((Path(chain.path), f"{spec.DATA_MOUNT}/{chain.id}"))
        return out

    def write_input(self, project: Project, study: Study, mesh: Mesh, workdir: Path,
                    inputs=()) -> Path:  # fmt: skip
        refuse_inputs(inputs, self.name, set())
        project.get(study.component, Component)
        steps = study.solve_steps()
        if len(steps) != 1:
            raise InputError("OpenMC takes one solve step per run", code="unsupported")
        return spec.write(project, study, mesh, workdir, steps[0], self.solver_settings(study),
                          self.assembly)  # fmt: skip

    def command(self, input_file: Path) -> list[str]:
        return ["sh", input_file.name]

    def read_results(self, input_file: Path):
        return output.read(input_file.parent)
