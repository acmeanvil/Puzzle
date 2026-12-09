"""OpenMC's adapter end to end (ADR 0112 step 2, commit 3): a study written from Puzzle's
model, run in OpenMC's image on the study's nuclear data, read back onto Puzzle's mesh.

Plumbing, not a benchmark (those are step 2's next commit): a steel block with a
14.1 MeV volume source gets heating and flux on every element, their sum over the mesh equal to
OpenMC's own total in the body within statistics, the run's key carrying the library's
checksum; Godiva (a bare HEU sphere) gives a k_eff near one.
"""

import gmsh
import numpy as np
import pytest
from solvers import available

from puzzle import nuclear_data
from puzzle.geometry import gmsh_session
from puzzle.materials import add_library_material
from puzzle.model import (
    Component,
    Feature,
    Geometry,
    Material,
    MaterialAssignment,
    MeshRecipe,
    NamedSelection,
    PartInstance,
    Physics,
    Project,
    Quantity,
    SolveStep,
    Study,
)
from puzzle.model.schema import Composition, NuclearDataChoice
from puzzle.solve import run_study

pytestmark = pytest.mark.skipif(not available("openmc"), reason="openmc not available")

EV = 1.602176634e-19


def _needs(lib: str):
    if nuclear_data.get(lib) is None:
        pytest.skip(f"{lib} not installed (puzzle nuclear-data install {lib})")


def _study(tmp_path, build, material, physics, step, size_mm, library, settings):
    path = tmp_path / "part.step"
    with gmsh_session("openmc-test"):
        build()
        gmsh.model.occ.synchronize()
        gmsh.write(str(path))
    p = Project(name="transport")
    geo = p.add(Geometry(name="Part", source="part.step", selections=[
        NamedSelection(name="Body", entity="body", members=["body-1"])]))  # fmt: skip
    mat = material(p)
    mesh = p.add(MeshRecipe(name="Tets", global_size=Quantity(value=size_mm, unit="mm")))
    comp = p.add(Component(
        name="Model", parts=[PartInstance(name="Part", geometry=geo.id)], mesh=mesh.id,
        materials=[MaterialAssignment(material=mat.id, selection="Part/Body")],
        physics=[physics],
    ))  # fmt: skip
    study = p.add(Study(name="Transport", component=comp.id, solver="openmc", steps=[step],
                        nuclear_data=NuclearDataChoice(library=library),
                        solver_settings={"openmc": settings}))  # fmt: skip
    return p, study


def test_a_steel_block_heated_by_a_14_mev_volume_source(tmp_path):
    _needs("fendl-3.2c")
    source = Feature(type="volume_source", selection="Part/Body", values={
        "spectrum": Quantity(value=0, unit="dimensionless"),
        "E": Quantity(value=14.1, unit="MeV"),
        "strength": Quantity(value=1e15, unit="1/s"),
    })  # fmt: skip
    p, study = _study(
        tmp_path, lambda: gmsh.model.occ.addBox(0, 0, 0, 0.1, 0.1, 0.1),
        lambda p: add_library_material(p, "structural_steel"),
        Physics(type="radiation_transport", features=[source]),
        SolveStep(type="stationary"), 25, "fendl-3.2c",
        {"particles": 20_000, "batches": 10},
    )  # fmt: skip
    run = run_study(p, study.id, tmp_path, tmp_path / "run", timeout_s=1800)
    fields = run.results.steps[0].fields
    heat, flux = fields["nuclear_heating"], fields["neutron_flux"]
    tets = np.concatenate([b.ids for b in run.mesh.blocks if b.dim == 3])
    assert set(heat.ids.tolist()) == set(tets.tolist()) == set(flux.ids.tolist())
    assert (heat.values > 0).all() and (flux.values > 0).all()
    rel = fields["nuclear_heating_rel_error"].values
    assert 0 < np.median(rel) < 0.5
    import json

    info = json.loads((tmp_path / "run" / "openmc.json").read_text(encoding="utf-8"))
    assert info["watertight"]["watertight"] is True
    assert info["libraries"][0]["id"] == "fendl-3.2c"
    # The mesh's heating, summed, against OpenMC's own total in the body (eV per source
    # neutron, both collision-estimated on the same histories): the same within 2 %.
    assert abs(info["mesh_heating_over_bodies"]) < 0.02, info
    deposited = info["heating_eV_per_source"]
    print(f"openmc: {deposited / 1e6:.3f} MeV deposited per 14.1 MeV neutron, median "
          f"element error {np.median(rel):.1%}")  # fmt: skip
    assert 0.5e6 < deposited < 14.1e6 + 8e6  # a share of 14.1 MeV, plus capture's gammas
    # W/m^3 integrated over the elements (straight-sided: their corners' tets) is the
    # body's power at 1e15 n/s
    volume = {}
    for b in (b for b in run.mesh.blocks if b.dim == 3):
        p = run.mesh.node_coords(b.connectivity[:, :4].ravel()).reshape(-1, 4, 3)
        v = np.abs(np.linalg.det(p[:, 1:] - p[:, :1])) / 6
        volume.update(zip(b.ids.tolist(), v, strict=True))
    power = float(sum(h * volume[int(i)] for i, h in zip(heat.ids, heat.values[:, 0],
                                                         strict=True)))  # fmt: skip
    assert power == pytest.approx(deposited * EV * 1e15, rel=0.03)


def test_godiva_is_near_critical(tmp_path):
    _needs("endf-b-vii.1")
    radius = 0.087407  # m (ICSBEP HEU-MET-FAST-001)

    def heu(p):  # its atom densities (1/(b cm)): U234 4.9184e-4, U235 4.4994e-2, U238 2.4984e-3
        return p.add(Material(
            name="HEU", properties={"density": Quantity(value=18740, unit="kg/m^3")},
            composition=Composition(basis="atom", fractions={
                "U234": 4.9184e-4, "U235": 4.4994e-2, "U238": 2.4984e-3}),
        ))  # fmt: skip

    p, study = _study(
        tmp_path, lambda: gmsh.model.occ.addSphere(0, 0, 0, radius), heu,
        Physics(type="radiation_transport"), SolveStep(type="eigenvalue"), 15,
        "endf-b-vii.1", {"particles": 5000, "batches": 40, "inactive": 10},
    )  # fmt: skip
    run = run_study(p, study.id, tmp_path, tmp_path / "run", timeout_s=1800)
    fields = run.results.steps[0].fields
    k = fields["k_eff"].values[0, 0]
    sd = fields["k_eff_std_dev"].values[0, 0]
    print(f"openmc: Godiva k_eff {k:.5f} +/- {sd:.5f}")
    assert 0 < sd < 0.01
    assert abs(k - 1.0) < 0.02  # a smoke test; the benchmark's own tolerance is next
    assert (fields["nuclear_heating"].values > 0).mean() > 0.95
