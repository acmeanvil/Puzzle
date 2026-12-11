"""OpenMC's adapter without OpenMC (ADR 0112 step 2): what it writes for a run, what it
refuses, how its results become SI on Puzzle's elements, the library in the run key, and
the library mounted read-only into the container."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest
from conftest_geometry import BAR, bar_project, write_bar_step

from puzzle.adapters.common import InputError
from puzzle.adapters.openmc import OpenMCAdapter, output
from puzzle.geometry import import_step
from puzzle.mesh.generate import generate_mesh
from puzzle.model import Feature, Geometry, NamedSelection, Physics, Quantity, SolveStep, Study
from puzzle.model.schema import Material, NuclearDataChoice
from puzzle.nuclear_data import store

EV = 1.602176634e-19
NUCLIDES = ("Fe54", "Fe56", "Fe57", "Fe58", "C0", "Mn55", "P31", "S32", "N14", "Cu63", "Cu65")


@pytest.fixture
def library(tmp_path, monkeypatch):
    """A stand-in fendl-3.2c: an index of the steel's nuclides and a manifest."""
    root = tmp_path / "nuclear-data"
    monkeypatch.setenv("PUZZLE_NUCLEAR_DATA", str(root))
    folder = root / "fendl-3.2c"
    folder.mkdir(parents=True)
    rows = "".join(f'<library materials="{n}" path="neutron/{n}.h5" type="neutron"/>'
                   for n in NUCLIDES)  # fmt: skip
    (folder / "cross_sections.xml").write_text(
        f"<cross_sections>{rows}</cross_sections>", encoding="utf-8"
    )
    entry = store.Installed(id="fendl-3.2c", path=folder,
                            cross_sections=folder / "cross_sections.xml", checksum="abc",
                            bytes=1, files=1, temperatures=[294.0], installed="now")  # fmt: skip
    store.write_manifest(entry)
    return entry


def _bar(tmp_path, features, step=None, settings=None):
    step_file = write_bar_step(tmp_path / "bar.step")
    model = import_step(step_file)
    corner = next(p.name for p in model.of_dim(0)
                  if all(abs(c) < 1e-9 for c in p.bbox[:3]))  # fmt: skip
    physics = Physics(type="radiation_transport", features=features)
    project, comp = bar_project(step_file, [physics], mesh_size_mm=5)
    project.get(comp.parts[0].geometry, Geometry).selections.append(
        NamedSelection(name="Corner", entity="vertex", members=[corner]))  # fmt: skip
    study = project.add(Study(
        name="Transport", component=comp.id, solver="openmc",
        steps=[step or SolveStep(type="stationary")],
        nuclear_data=NuclearDataChoice(library="fendl-3.2c"),
        solver_settings={"openmc": settings or {}},
    ))  # fmt: skip
    return project, comp, study


def _write(tmp_path, project, comp, study):
    mesh = generate_mesh(project, comp.id, tmp_path, tmp_path / "mesh").mesh
    adapter = OpenMCAdapter()
    adapter.assembly = tmp_path / "assembly"
    generate_mesh(project, comp.id, tmp_path, adapter.assembly, assembly_to=adapter.assembly)
    return adapter, mesh, adapter.write_input(project, study, mesh, tmp_path / "run")


def _source(kind, selection, **values):
    units = {"spectrum": "dimensionless", "E": "MeV", "kT": "keV", "strength": "1/s"}
    given = {k: Quantity(value=v, unit=units[k]) for k, v in values.items()}
    return Feature(type=kind, selection=selection, values=given)


def test_a_fixed_source_run_is_written(tmp_path, library):
    features = [
        _source("point_source", "Bar/Corner", spectrum=0, E=14.1, strength=3e14),
        _source("volume_source", "Bar/Body", spectrum=1, kT=20, strength=1e14),
        Feature(type="vacuum_boundary", selection="Bar/Root"),
    ]
    project, comp, study = _bar(tmp_path, features)
    adapter, mesh, run = _write(tmp_path, project, comp, study)
    spec = json.loads((run.parent / "spec.json").read_text(encoding="utf-8"))
    assert spec["mode"] == "fixed source" and spec["inactive"] == 0
    assert spec["particles"] == 100_000 and spec["batches"] == 20 and spec["photon_transport"]
    ((name, steel),) = spec["materials"].items()
    assert spec["volumes"] == {name[1:]: name}
    assert steel["label"] == "Structural steel" and steel["density_g_cm3"] == pytest.approx(7.85)
    shares = {c[1]: c[2] for c in steel["components"]}
    assert sum(shares.values()) == pytest.approx(1.0) and shares["Fe"] > 0.98
    assert {c[0] for c in steel["components"]} == {"element"}
    point, volume = spec["sources"]
    # The corner, moved a micrometre into the bar: DAGMC loses particles started on a face
    assert point["kind"] == "point" and point["at"] == pytest.approx([0, 0, 0], abs=1e-3)
    assert min(point["at"]) > 0 and 0 < point["moved_cm"] < 1e-3
    assert point["spectrum"] == "monoenergetic" and point["E_eV"] == pytest.approx(14.1e6)
    assert point["strength"] == 3e14
    assert volume["kind"] == "volume" and volume["spectrum"] == "dt"
    assert volume["kT_eV"] == pytest.approx(20e3) and volume["materials"] == [name]
    lo, hi = volume["box"]  # the bar's box, in cm
    assert lo == pytest.approx([0, 0, 0], abs=1e-9)
    assert hi == pytest.approx([b * 100 for b in BAR])
    lib = spec["libraries"][0]
    assert lib == {"id": "fendl-3.2c", "host": str(library.cross_sections),
                   "container": "/nuclear-data/fendl-3.2c/cross_sections.xml",
                   "checksum": "abc"}  # fmt: skip
    assert spec["facets"]["worst_volume_error"] < 1e-9  # a box facets exactly
    assert b"\r" not in run.read_bytes()
    assert (run.parent / "openmc_job.py").is_file() and (run.parent / "dagmc_h5m_job.py").is_file()
    # The tally mesh: each tetrahedron by its corners, numbered from 1, nothing unused
    from scipy.io import netcdf_file

    with netcdf_file(str(run.parent / "tally_mesh.e"), "r", mmap=False) as f:
        conn = f.variables["connect1"][:].copy()
        assert f.variables["connect1"].elem_type == b"TETRA4"
        assert f.dimensions["num_nodes"] == len(np.unique(conn)) == conn.max()
    elements = np.load(run.parent / "elements.npz")
    tets = np.concatenate([b.ids for b in mesh.blocks if b.dim == 3])
    assert sorted(elements["ids"].tolist()) == sorted(tets.tolist())
    assert adapter.mounts(project, study) == [(library.cross_sections.parent,
                                               "/nuclear-data/fendl-3.2c")]  # fmt: skip
    assert adapter.command(run) == ["sh", "run.sh"]


def test_what_it_refuses(tmp_path, library):
    point = _source("point_source", "Bar/Corner", spectrum=0, E=14.1, strength=1e14)
    for case in "abcdef":
        (tmp_path / case).mkdir()
    project, comp, study = _bar(tmp_path / "a", [point])
    steel = project.get(comp.materials[0].material, Material)
    steel.composition = None
    with pytest.raises(InputError, match="composition") as err:
        _write(tmp_path / "a", project, comp, study)
    assert err.value.code == "incomplete_material"

    project, comp, study = _bar(tmp_path / "b", [point])
    study.nuclear_data = NuclearDataChoice(library="endf-b-viii.0")
    with pytest.raises(InputError, match="nuclear-data install endf-b-viii.0") as err:
        _write(tmp_path / "b", project, comp, study)
    assert err.value.code == "nuclear_data_missing"

    project, comp, study = _bar(tmp_path / "c", [point])
    steel = project.get(comp.materials[0].material, Material)
    steel.composition = steel.composition.model_copy(update={"fractions": {"Fe": 99, "W": 1}})
    with pytest.raises(InputError, match="no neutron data for W.*fill") as err:
        _write(tmp_path / "c", project, comp, study)

    project, comp, study = _bar(tmp_path / "d", [])
    with pytest.raises(InputError, match="needs a source"):
        _write(tmp_path / "d", project, comp, study)

    project, comp, study = _bar(tmp_path / "e", [point], SolveStep(type="eigenvalue"),
                                {"batches": 10, "inactive": 10})  # fmt: skip
    assert any("inactive batches" in p for p in OpenMCAdapter().check(project, study))
    reflect = Feature(type="reflective_boundary", selection="Bar/Tip")
    project, comp, study = _bar(tmp_path / "f", [point, reflect])  # step 6: all, or none
    with pytest.raises(InputError, match="must cover every outer face"):
        _write(tmp_path / "f", project, comp, study)


def test_the_library_is_part_of_the_run_key(tmp_path, library):
    from puzzle.nuclear_data.choice import chosen, run_key
    from puzzle.project.graph import run_hashes

    point = _source("point_source", "Bar/Corner", spectrum=1, kT=10, strength=1e14)
    project, comp, study = _bar(tmp_path, [point])
    assert run_key(project, study) == ["fendl-3.2c:abc"]
    before = run_hashes(project, tmp_path)[study.id]["openmc"]
    store.write_manifest(store.Installed(**{**vars(library), "checksum": "changed"}))
    assert run_hashes(project, tmp_path)[study.id]["openmc"] != before  # reinstalled: stale
    study.nuclear_data = None  # by use: a D-T source reads FENDL, a fission one ENDF/B-VII.1
    assert chosen(project, study) == ("fendl-3.2c", "")
    point.values["spectrum"] = Quantity(value=3, unit="dimensionless")
    assert chosen(project, study) == ("endf-b-vii.1", "")
    assert run_key(project, study) == ["endf-b-vii.1:not installed"]
    plain = project.add(Study(name="Heat", component=comp.id, solver="calculix",
                              steps=[SolveStep(type="stationary")]))  # fmt: skip
    comp.physics = [Physics(type="heat_transfer")]
    assert run_key(project, plain) is None  # every other study's key stays as it was


def test_a_container_run_reads_the_library_read_only(tmp_path):
    from puzzle.jobs.runtime import ContainerRuntime, NativeRuntime, with_mounts

    native = NativeRuntime()
    assert with_mounts(native, [(tmp_path, "/nuclear-data/x")]) is native
    rt = with_mounts(ContainerRuntime(image="img"), [(tmp_path, "/nuclear-data/x")])
    argv = rt.wrap(["sh", "run.sh"], tmp_path)
    assert f"{tmp_path.resolve()}:/nuclear-data/x:ro" in argv
    assert argv.index("img") > argv.index(f"{tmp_path.resolve()}:/nuclear-data/x:ro")


def test_results_become_si_on_puzzles_elements(tmp_path):
    ids = np.array([7, 3, 9])
    centroids = np.array([[0.0, 0, 0], [0.01, 0, 0], [0.02, 0, 0]])  # m
    np.savez(tmp_path / "elements.npz", ids=ids, centroids=centroids)
    order = [2, 0, 1]  # OpenMC's elements in another order
    np.savez(
        tmp_path / "results.npz", rate=np.array([1e15]), body_names=np.array(["v1"]),
        centroids_cm=centroids[order] * 100, volumes_cm3=np.array([2.0, 1.0, 4.0]),
        heating_eV=np.array([2e6, 1e6, 0.0]), heating_eV_sd=np.array([2e5, 5e4, 0.0]),
        flux_cm=np.array([4.0, 1.0, 8.0]), flux_cm_sd=np.array([0.4, 0.1, 0.8]),
        body_heating_eV=np.array([3e6]), body_heating_eV_sd=np.array([1e4]),
        k_eff=np.array([1.002, 0.001]),
    )  # fmt: skip
    r = output.read(tmp_path)
    (step,) = r.steps
    f = step.fields
    assert step.kind == "eigenvalue" and r.solver == "openmc"
    assert f["nuclear_heating"].ids.tolist() == [9, 7, 3]
    # 2 MeV per source neutron in 2 cm^3 at 1e15/s: 2e6 eV * EV * 1e15 / 2e-6 m^3
    assert f["nuclear_heating"].values[0, 0] == pytest.approx(2e6 * EV * 1e15 / 2e-6)
    assert f["nuclear_heating_rel_error"].values[:, 0] == pytest.approx([0.1, 0.05, 1.0])
    # 4 cm of track per source neutron in 2 cm^3: 2 /cm^2 = 2e4 /m^2, at 1e15/s
    assert f["neutron_flux"].values[0, 0] == pytest.approx(2e4 * 1e15)
    assert f["neutron_flux_rel_error"].values[:, 0] == pytest.approx([0.1] * 3)
    assert f["k_eff"].values[0, 0] == 1.002 and f["k_eff_std_dev"].values[0, 0] == 0.001
    np.savez(tmp_path / "elements.npz", ids=ids, centroids=centroids + 0.005)
    with pytest.raises(InputError, match="one to one"):
        output.read(tmp_path)


def test_tritons_become_rates_per_element_and_body_and_a_breeding_ratio(tmp_path):
    ids, centroids = np.array([4, 5]), np.array([[0.0, 0, 0], [0.01, 0, 0]])
    np.savez(tmp_path / "elements.npz", ids=ids, centroids=centroids)
    (tmp_path / "spec.json").write_text(json.dumps({"materials": {
        "v1": {"body": "Ball/Breeder"}, "v2": {"body": "Ball/Shell, Ball/All"},
        "v3": {"body": "Ball/Breeder"}}}), encoding="utf-8")  # fmt: skip
    zero = np.zeros(2)
    np.savez(
        tmp_path / "results.npz", rate=np.array([1e18]),
        body_names=np.array(["v1", "v2", "v3"]),
        centroids_cm=centroids * 100, volumes_cm3=np.array([2.0, 4.0]),
        heating_eV=zero, heating_eV_sd=zero, flux_cm=zero, flux_cm_sd=zero,
        body_heating_eV=np.zeros(3), body_heating_eV_sd=np.zeros(3),
        tritium=np.array([0.5, 0.0]), tritium_sd=np.array([0.05, 0.0]),
        body_tritium=np.array([0.6, 0.2, 0.3]), body_tritium_sd=np.array([0.006, 0.01, 0.003]),
        tritium_total=np.array([1.1, 0.011]),
    )  # fmt: skip
    f = output.read(tmp_path).steps[0].fields
    # 0.5 tritons per source neutron in 2 cm^3, at 1e18 n/s: per m^3 per second
    assert f["tritium_production"].values[:, 0] == pytest.approx([0.5 / 2e-6 * 1e18, 0.0])
    assert f["tritium_production_rel_error"].values[:, 0] == pytest.approx([0.1, 1.0])
    body = f["body_tritium_production"]
    assert body.components == ["Ball/Breeder", "Ball/Shell  Ball/All"]
    assert body.values[0] == pytest.approx([0.9e18, 0.2e18])
    # two bodies named alike are one total (0.6 + 0.3), their errors as if independent
    assert f["body_tritium_production_rel_error"].values[0] == pytest.approx(
        [np.hypot(0.006, 0.003) / 0.9, 0.05]
    )
    assert f["tritium_breeding_ratio"].values[0, 0] == 1.1
    assert f["tritium_breeding_ratio_std_dev"].values[0, 0] == 0.011
    heat = f["body_nuclear_heating"]  # each body's power, named alike (zero here)
    assert heat.components == ["Ball/Breeder", "Ball/Shell  Ball/All"]
    # None made: no tritium fields at all
    np.savez(tmp_path / "results.npz", **{**dict(np.load(tmp_path / "results.npz")),
                                           "tritium_total": np.array([0.0, 0.0])})  # fmt: skip
    assert "tritium_production" not in output.read(tmp_path).steps[0].fields


def test_damage_and_gas_become_dpa_and_appm_per_atom_of_each_material(tmp_path):
    ids, centroids = np.array([4, 5, 6]), np.array([[0.0, 0, 0], [0.01, 0, 0], [0.02, 0, 0]])
    np.savez(tmp_path / "elements.npz", ids=ids, centroids=centroids,
             material=np.array(["v1", "v2", ""]))  # fmt: skip
    (tmp_path / "spec.json").write_text(json.dumps({"materials": {
        "v1": {"body": "Wall", "volume_cm3": 10.0},
        "v2": {"body": "Breeder", "volume_cm3": 5.0}}}), encoding="utf-8")  # fmt: skip
    z3, z2 = np.zeros(3), np.zeros(2)
    np.savez(
        tmp_path / "results.npz", rate=np.array([1e18]), body_names=np.array(["v1", "v2"]),
        centroids_cm=centroids * 100, volumes_cm3=np.array([2.0, 4.0, 1.0]),
        heating_eV=z3, heating_eV_sd=z3, flux_cm=z3, flux_cm_sd=z3,
        body_heating_eV=z2, body_heating_eV_sd=z2,
        damage_eV=np.array([800.0, 50.0, 0.0]), damage_eV_sd=np.array([8.0, 5.0, 0.0]),
        helium=np.array([2e-3, 0.0, 0.0]), helium_sd=np.array([1e-4, 0.0, 0.0]),
        hydrogen=np.array([4e-3, 0.0, 0.0]), hydrogen_sd=np.array([2e-4, 0.0, 0.0]),
        body_damage_eV=np.array([4000.0, 60.0]), body_damage_eV_sd=np.array([4.0, 6.0]),
        body_helium=np.array([1e-2, 0.0]), body_helium_sd=np.array([1e-4, 0.0]),
        body_hydrogen=np.array([3e-2, 0.0]), body_hydrogen_sd=np.array([3e-4, 0.0]),
        material_atoms_cm3=np.array([8.5e22, 4e22]), material_Ed_eV=np.array([40.0, np.nan]),
    )  # fmt: skip
    f = output.read(tmp_path).steps[0].fields
    atoms = 8.5e22 * 2.0  # in the first element
    # NRT: 0.8 T / (2 Ed) displacements; per atom, at the rate
    assert f["dpa_rate"].values[:, 0] == pytest.approx([0.8 * 800 / 80 / atoms * 1e18, 0, 0])
    assert f["dpa_rate_rel_error"].values[:, 0] == pytest.approx([0.01, 0.1, 1.0])
    assert f["helium_production"].values[0, 0] == pytest.approx(2e-3 / atoms * 1e18 * 1e6)
    assert f["hydrogen_production"].values[0, 0] == pytest.approx(4e-3 / atoms * 1e18 * 1e6)
    body = f["body_dpa_rate"]
    assert body.components == ["Wall", "Breeder"]
    # the wall's average over its 8.5e23 atoms; none for the breeder (no threshold)
    assert body.values[0] == pytest.approx([0.8 * 4000 / 80 / 8.5e23 * 1e18, 0.0])
    he = f["body_helium_production"].values[0]
    assert he == pytest.approx([1e-2 / 8.5e23 * 1e18 * 1e6, 0.0])
    assert f["body_helium_production_rel_error"].values[0] == pytest.approx([0.01, 1.0])


def test_rates_are_also_shown_per_full_power_year():
    from puzzle.post import quantities

    items = quantities.catalog([("dpa_rate", "element", [""])])
    fpy = next(i for i in items if i.what == "per_fpy")
    assert "full-power year" in fpy.label and not fpy.components
    assert quantities.compute(fpy, np.array([[1e-7]]), [""])[0] == pytest.approx(3.15576)


def _irdff(root: Path):
    """A stand-in IRDFF-II (Ni-58(n,p) with a step) installed beside the library."""
    from test_dosimetry import endf_file

    folder = root / "irdff-ii"
    folder.mkdir(parents=True)
    endf_file(folder / "IRDFF-II.endf")
    store.write_manifest(store.Installed(id="irdff-ii", path=folder, cross_sections=None,
                                         checksum="dos", bytes=1, files=1,
                                         temperatures=[293.6], installed="now"))  # fmt: skip


def test_a_dosimetry_reaction_is_written_with_its_cross_section(tmp_path, library):
    p, comp, study = _chamber(tmp_path, 5.0, library)
    foil = Feature(type="dosimetry_reaction", selection="Box/Shell",
                   values={"reaction": Quantity(value=69, unit="dimensionless")})  # fmt: skip
    comp.physics[0].features.append(foil)
    with pytest.raises(InputError, match="IRDFF-II isn't installed"):
        _write(tmp_path, p, comp, study)
    _irdff(library.path.parent)
    from puzzle.nuclear_data.choice import run_key

    assert run_key(p, study) == ["fendl-3.2c:abc", "irdff-ii:dos"]  # its data in the key
    _, _, run = _write(tmp_path, p, comp, study)
    spec = json.loads((run.parent / "spec.json").read_text(encoding="utf-8"))
    (d,) = spec["dosimetry"]
    assert d["label"] == "Ni-58(n,p) in Box/Shell" and d["reaction"] == 69
    assert d["materials"] == list(spec["materials"]) and d["volume_cm3"] > 0
    assert d["interpolation"] == "linear-linear" and d["sigma_b"] == [0.0, 0.1, 0.2, 0.5]
    assert d["energy_eV"][2] > d["energy_eV"][1]  # the step's energies apart
    # a void body has no material to tally in
    comp.physics[0].features[-1] = foil.model_copy(update={"selection": "Box/Chamber"})
    with pytest.raises(InputError, match="this body is a void"):
        _write(tmp_path, p, comp, study)


def test_dosimetry_tallies_become_rates_per_target_atom(tmp_path):
    ids, centroids = np.array([4]), np.array([[0.0, 0, 0]])
    np.savez(tmp_path / "elements.npz", ids=ids, centroids=centroids)
    (tmp_path / "spec.json").write_text(json.dumps({"materials": {}, "dosimetry": [
        {"label": "Ni-58(n,p) in Ball/Foil", "volume_cm3": 4.0},
        {"label": "Au-197(n,γ) in Ball/Foil", "volume_cm3": 4.0}]}), encoding="utf-8")  # fmt: skip
    one = np.zeros(1)
    np.savez(
        tmp_path / "results.npz", rate=np.array([1e12]), body_names=np.array(["v1"]),
        centroids_cm=centroids * 100, volumes_cm3=np.array([1.0]),
        heating_eV=one, heating_eV_sd=one, flux_cm=one, flux_cm_sd=one,
        body_heating_eV=one, body_heating_eV_sd=one,
        dosimetry_rr=np.array([0.364, 0.0]), dosimetry_rr_sd=np.array([0.00364, 0.0]),
        dosimetry_flux=np.array([1.0, 1.0]), dosimetry_flux_sd=np.array([0.01, 0.01]),
    )  # fmt: skip
    f = output.read(tmp_path).steps[0].fields
    rate = f["dosimetry_rate"]
    assert rate.components == ["Ni-58(n p) in Ball/Foil", "Au-197(n γ) in Ball/Foil"]
    # 0.364 cm b per source neutron over 4 cm^3, at 1e12 n/s, per target atom
    assert rate.values[0] == pytest.approx([0.364e-24 / 4 * 1e12, 0.0])
    assert f["dosimetry_rate_rel_error"].values[0] == pytest.approx([0.01, 1.0])
    assert f["dosimetry_cross_section"].values[0] == pytest.approx([0.364e-28, 0.0])


def test_a_known_gap_in_the_library_read_is_warned(tmp_path, library):
    """TENDL-2025's Li-6 breeds nothing (no MT 105): a study reading Li-6 from it is
    warned; FENDL's Li-6 isn't; a fill supplies Li-6 only where the library lacks it."""
    from puzzle.model.schema import Composition
    from puzzle.nuclear_data.choice import warnings

    p, comp, study = _bar(tmp_path, [])
    mat = p.get(comp.materials[0].material, Material)
    mat.composition = Composition(basis="atom", fractions={"Li": 2.0, "O16": 1.0})
    study.nuclear_data = NuclearDataChoice(library="tendl-2025")
    (said,) = warnings(p, study)
    assert "no Li-6(n,t)" in said
    study.nuclear_data = NuclearDataChoice(library="fendl-3.2c")
    assert warnings(p, study) == []
    # the stand-in FENDL holds the steel's nuclides only: TENDL fills Li-6
    study.nuclear_data = NuclearDataChoice(library="fendl-3.2c", fill="tendl-2025")
    assert len(warnings(p, study)) == 1
    mat.composition = Composition(basis="atom", fractions={"Li7": 2.0, "O16": 1.0})
    assert warnings(p, study) == []


def test_an_irradiation_is_written_with_its_schedule_and_chain(tmp_path, library):
    p, comp, study = _chamber(tmp_path, 5.0, library)
    study.steps = [SolveStep(type="irradiation", settings={
        "history": "2 d at 1; 1 d at 0.5", "cooling": "1 h, 1 d",
        "voxel": Quantity(value=500, unit="mm")})]  # fmt: skip
    with pytest.raises(InputError, match="chain-tendl-2025-fns isn't installed"):
        _write(tmp_path, p, comp, study)
    folder = library.path.parent / "chain-tendl-2025-fns"
    folder.mkdir()
    (folder / "chain.xml").write_text("<depletion_chain/>", encoding="utf-8")
    store.write_manifest(store.Installed(id="chain-tendl-2025-fns", path=folder,
                                         cross_sections=None, checksum="ch", bytes=1,
                                         files=1, temperatures=[], installed="now"))  # fmt: skip
    adapter, _, run = _write(tmp_path, p, comp, study)
    irr = json.loads((run.parent / "spec.json").read_text(encoding="utf-8"))["irradiation"]
    day = 86400.0
    assert irr["timesteps_s"] == [2 * day, day, 3600.0, day - 3600.0]
    assert irr["shares"] == [1.0, 0.5, 0.0, 0.0] and irr["cooling_indices"] == [3, 4]
    assert irr["voxel_cm"] == pytest.approx(50.0) and irr["shutdown_dose"]
    assert irr["chain_container"] == "/nuclear-data/chain-tendl-2025-fns/chain.xml"
    assert (folder, "/nuclear-data/chain-tendl-2025-fns") in adapter.mounts(p, study)
    study.steps[0].settings["history"] = "2 d"
    with pytest.raises(InputError, match="<time> at <share>"):
        _write(tmp_path, p, comp, study)


def test_an_irradiation_becomes_a_step_per_time(tmp_path):
    """Two elements in one voxel: one of steel (activated), one of void; the history's
    end and one cooling time; the dose on the voxel."""
    ids, centroids = np.array([1, 2]), np.array([[0.1, 0.1, 0.1], [0.3, 0.1, 0.1]])  # m
    np.savez(tmp_path / "elements.npz", ids=ids, centroids=centroids,
             material=np.array(["v1", ""]))  # fmt: skip
    (tmp_path / "spec.json").write_text(json.dumps({"materials": {"v1": {"body": "Wall"}},
        "irradiation": {"timesteps_s": [100.0, 50.0], "shares": [1.0, 0.0],
                        "cooling_indices": [2]}}), encoding="utf-8")  # fmt: skip
    one, two = np.zeros(1), np.zeros(2)
    np.savez(
        tmp_path / "results.npz", rate=np.array([1e12]), body_names=np.array(["v1"]),
        centroids_cm=centroids * 100, volumes_cm3=np.array([2.0, 2.0]),
        heating_eV=two, heating_eV_sd=two, flux_cm=np.array([4.0, 2.0]), flux_cm_sd=two,
        body_heating_eV=one, body_heating_eV_sd=one,
        irr_times_s=np.array([0.0, 100.0, 150.0]),
        irr_voxel_centroids_cm=np.array([[20.0, 20.0, 20.0]]),
        irr_voxel_cm3=np.array([64000.0]), irr_mesh=np.array([0, 0, 0, 40, 40, 40, 1, 1, 1.0]),
        irr_elem=np.array([0]), irr_material=np.array(["v1"]),
        irr_volume_cm3=np.array([1000.0]),
        irr_activity_Bq=np.array([[0.0], [5e6], [2e6]]), irr_heat_W=np.array([[0], [1e-6],
                                                                              [4e-7]]),
        irr_dose=np.array([[6.4e10]]), irr_dose_sd=np.array([[6.4e8]]),
    )  # fmt: skip
    steps = output.read(tmp_path).steps
    assert [s.value for s in steps] == [0.0, 100.0, 150.0]
    assert [s.kind for s in steps] == ["irradiation"] * 3
    end, cooled = steps[1].fields, steps[2].fields
    # fluence: the flux at full strength times 100 s at it, then no more
    flux = steps[0].fields["neutron_flux"].values[:, 0]
    assert end["neutron_fluence"].values[:, 0] == pytest.approx(flux * 100)
    assert cooled["neutron_fluence"].values[:, 0] == pytest.approx(flux * 100)
    # each element's own material in its voxel: 5e6 Bq over 1000 cm^3; none in the void
    assert end["activity"].values[:, 0] == pytest.approx([5e6 / 1000 * 1e6, 0.0])
    assert cooled["decay_heat"].values[:, 0] == pytest.approx([4e-7 / 1000 * 1e6, 0.0])
    assert cooled["total_activity"].values[0, 0] == 2e6
    # dose: pSv cm^3/s over the voxel's 64000 cm^3, as Sv/h; on both (the void's too)
    assert "dose_rate" not in end
    assert cooled["dose_rate"].values[:, 0] == pytest.approx([6.4e10 / 64000 * 3.6e-9] * 2)
    assert cooled["dose_rate_rel_error"].values[:, 0] == pytest.approx([0.01, 0.01])


def test_registered_with_its_settings():
    from puzzle.adapters import SOLVER_NAMES, available_adapters

    assert available_adapters()["openmc"] is OpenMCAdapter and SOLVER_NAMES["openmc"] == "OpenMC"
    keys = [s.key for s in OpenMCAdapter().settings_schema()]
    assert keys == ["particles", "batches", "inactive", "seed", "photon_transport", "facet_angle"]
    assert Path(output.__file__).with_name("openmc_job.py").is_file()


def test_a_transfer_says_how_noisy_the_heating_is():
    """ADR 0112 decision 7: the share of the body's elements above 10 % relative error,
    and its total's error, the elements' combined as independent."""
    from types import SimpleNamespace

    from puzzle.mesh.mesh import CellBlock, Mesh
    from puzzle.results.model import Field, Results, StepResult
    from puzzle.transfer import nuclear_noise

    coords = np.array([[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1], [1, 1, 1.0]])
    tets = CellBlock("tet4", 3, (3, 1), np.array([1, 2]), np.array([[1, 2, 3, 4], [2, 3, 4, 5]]))
    mesh = Mesh(node_ids=np.arange(1, 6), coords=coords, blocks=[tets])
    ids = np.array([1, 2])

    def run(rel):
        q = Field("nuclear_heating", "element", [""], ids, np.array([[6.0], [3.0]]))
        r = Field("nuclear_heating_rel_error", "element", [""], ids, np.array(rel)[:, None])
        results = Results(
            "openmc", [StepResult(1, "stationary", 0.0, fields={q.name: q, r.name: r})]
        )
        return nuclear_noise(SimpleNamespace(name="Heat", target_selection="Body"), q, results,
                             mesh)  # fmt: skip

    level, words = run([0.01, 0.02])  # volumes 1/6 and 1/3: 1 W and 1 W
    assert level == "info" and "2 W" in words and "0% of the elements" in words
    assert f"{np.hypot(0.01, 0.02) / 2:.2%}" in words
    level, words = run([0.5, 0.02])
    assert level == "warning" and "50% of the elements" in words and "more particles" in words


def _chamber(tmp_path, half: float, library):
    """A vacuum box (half-width `half` m, 3 m high each way) holding a small D-T plasma
    about z, inside a steel shell; written, not run."""
    import gmsh

    from puzzle.geometry import gmsh_session
    from puzzle.materials import add_library_material
    from puzzle.model import Component, MaterialAssignment, MeshRecipe, PartInstance, Project

    path = tmp_path / "box.step"
    with gmsh_session("chamber"):
        inner = gmsh.model.occ.addBox(-half, -half, -3, 2 * half, 2 * half, 6)
        outer = gmsh.model.occ.addBox(-half - 0.5, -half - 0.5, -3.5, 2 * half + 1, 2 * half + 1, 7)
        gmsh.model.occ.fragment([(3, outer)], [(3, inner)])
        gmsh.model.occ.synchronize()
        gmsh.write(str(path))
    model = import_step(path)
    bodies = sorted(model.of_dim(3), key=lambda b: b.bbox[5] - b.bbox[2])
    p = Project(name="chamber")
    geo = p.add(Geometry(name="Box", source="box.step", selections=[
        NamedSelection(name="Chamber", entity="body", members=[bodies[0].name]),
        NamedSelection(name="Shell", entity="body", members=[bodies[1].name])]))  # fmt: skip
    vacuum = add_library_material(p, "vacuum")
    steel = add_library_material(p, "structural_steel")
    mesh = p.add(MeshRecipe(name="Tets", element_order=1,
                            global_size=Quantity(value=1000, unit="mm")))  # fmt: skip
    units = {"major_radius": "m", "minor_radius": "m", "elongation": "dimensionless",
             "pedestal_radius": "m", "ion_temperature_centre": "keV"}  # fmt: skip
    plasma = Feature(type="plasma_source", selection="Box/Chamber", values={
        k: Quantity(value=v, unit=units[k]) for k, v in {
            "major_radius": 3.0, "minor_radius": 1.0, "elongation": 1.5,
            "pedestal_radius": 0.8, "ion_temperature_centre": 20.0}.items()})  # fmt: skip
    comp = p.add(Component(
        name="Tokamak", parts=[PartInstance(name="Box", geometry=geo.id)], mesh=mesh.id,
        materials=[MaterialAssignment(material=vacuum.id, selection="Box/Chamber"),
                   MaterialAssignment(material=steel.id, selection="Box/Shell")],
        physics=[Physics(type="radiation_transport", features=[plasma])]))  # fmt: skip
    study = p.add(Study(name="T", component=comp.id, solver="openmc",
                        steps=[SolveStep(type="stationary")],
                        nuclear_data=NuclearDataChoice(library="fendl-3.2c")))  # fmt: skip
    return p, comp, study


def test_a_plasma_in_a_void_chamber_is_written(tmp_path, library):
    """ADR 0112 step 4: a void body (the library's Vacuum) is DAGMC's mat:void, with no
    material or coverage check; a plasma source's parameters go over in cm and eV."""
    p, comp, study = _chamber(tmp_path, 5.0, library)
    adapter, mesh, run = _write(tmp_path, p, comp, study)
    spec = json.loads((run.parent / "spec.json").read_text(encoding="utf-8"))
    assert sorted(spec["volumes"].values())[-1] == "void" and len(spec["materials"]) == 1
    (plasma,) = spec["sources"]
    params = plasma["params"]
    assert plasma["kind"] == "plasma" and params["major_radius"] == pytest.approx(300.0)
    assert params["ion_temperature_centre"] == pytest.approx(20e3)
    assert params["pedestal_radius"] == pytest.approx(80.0) and params["mode"] == "H"
    assert params["fuel"] == {"D": 0.5, "T": 0.5}
    assert params["rotation_angle"] == pytest.approx(2 * np.pi)
    # per-atom results: each element's material ("" in the void), the wall's threshold
    # (none of its own: its elements', in the job) and volume
    (wall,) = spec["materials"].values()
    assert wall["Ed_eV"] is None and wall["volume_cm3"] > 0
    assert spec["displacement_eV"]["Fe"] == 40
    made = np.load(run.parent / "elements.npz")["material"]
    assert set(made.tolist()) == {"", next(iter(spec["materials"]))}
    from puzzle.nuclear_data.choice import chosen

    study.nuclear_data = None
    assert chosen(p, study) == ("fendl-3.2c", "")  # a plasma is a fusion source


def test_a_plasma_reaching_outside_its_chamber_is_refused(tmp_path, library):
    p, comp, study = _chamber(tmp_path, 3.5, library)  # R0 + a = 4 m: through the wall
    with pytest.raises(InputError, match="plasma reaches outside Box/Chamber"):
        _write(tmp_path, p, comp, study)
    point = _source("volume_source", "Box/Chamber", spectrum=0, E=14.1, strength=1e14)
    comp.physics[0].features = [point]
    with pytest.raises(InputError, match="body is a void"):
        _write(tmp_path, p, comp, study)


def _chain(library, name="chain-tendl-2025-fns"):
    """A stand-in depletion chain, installed."""
    folder = library.path.parent / name
    folder.mkdir(exist_ok=True)
    (folder / "chain.xml").write_text("<depletion_chain/>", encoding="utf-8")
    store.write_manifest(store.Installed(id=name, path=folder, cross_sections=None,
                                         checksum="ch", bytes=1, files=1, temperatures=[],
                                         installed="now"))  # fmt: skip
    return folder


def test_an_irradiation_activates_some_bodies_and_removes_others(tmp_path, library):
    """The FNG-ITER benchmark's needs: the activation mesh round some bodies alone, a body
    taken out for the cooling (void in its geometry), H*(10), the chain cut."""
    p, comp, study = _chamber(tmp_path, 5.0, library)
    _chain(library)
    study.steps = [SolveStep(type="irradiation", settings={
        "history": "1 d at 1", "cooling": "1 d", "dose": "ambient", "activated": "Box/Shell",
        "removed": "Box/Shell", "chain_depth": 4})]  # fmt: skip
    _, _, run = _write(tmp_path, p, comp, study)
    spec = json.loads((run.parent / "spec.json").read_text(encoding="utf-8"))
    irr = spec["irradiation"]
    assert irr["dose"] == "ambient" and irr["chain_depth"] == 4
    lo, hi = irr["box_cm"]  # the shell's box: 5.5 m half-width, 3.5 m half-height
    assert lo == pytest.approx([-550, -550, -350]) and hi == pytest.approx([550, 550, 350])
    (shell,) = (int(k) for k, v in spec["volumes"].items() if v != "void")
    assert irr["removed"] == [shell]
    assert set(irr["volumes_cooling"].values()) == {"void"}  # the shell gone, the chamber void
    assert set(irr["volumes_cooling"]) == set(spec["volumes"])
    study.steps[0].settings.update(activated="", removed="")  # the defaults: all, none
    _, _, run = _write(tmp_path, p, comp, study)
    irr = json.loads((run.parent / "spec.json").read_text(encoding="utf-8"))["irradiation"]
    assert irr["box_cm"] is None and irr["removed"] == [] and "volumes_cooling" not in irr
    good = dict(study.steps[0].settings)
    for key, value, words in (("dose", "sievert", "dose is one of effective, ambient"),
                              ("activated", "Box/Nowhere", "activated: no body is in"),
                              ("removed", "Box/Shell, Box/Nowhere", "removed: no body is in"),
                              ("chain_depth", -1, "chain_depth is a whole number"),
                              ("chain_depth", 2.5, "chain_depth is a whole number")):  # fmt: skip
        bad = dict(good, **{key: value})
        study.steps = [SolveStep(type="irradiation", settings=bad)]
        with pytest.raises(InputError, match=words):
            _write(tmp_path, p, comp, study)


def _table(path, theta=(0.0, 0.5, np.pi), energy=(13e6, 14e6, 15e6), yields=None):
    import h5py

    y = np.array([[0.2, 0.3], [0.5, 0.0]]) if yields is None else np.asarray(yields)
    with h5py.File(path, "w") as h5:
        h5["energy_bins"], h5["theta_bins"], h5["yields"] = np.array(energy), np.array(theta), y
    return path


def test_a_tabulated_source_is_checked_and_copied_with_its_axis(tmp_path, library):
    source = _source("point_source", "Bar/Corner", spectrum=5, strength=1e10)
    source.values["axis_y"] = Quantity(value=2.0, unit="dimensionless")
    source.values["axis_z"] = Quantity(value=0.0, unit="dimensionless")
    project, comp, study = _bar(tmp_path, [source])
    with pytest.raises(InputError, match="needs its table, extensions.openmc.source_table"):
        _write(tmp_path, project, comp, study)
    table = _table(tmp_path / "fng.h5")
    source.extensions["openmc"] = {"source_table": str(table)}
    _, _, run = _write(tmp_path, project, comp, study)
    (s,) = json.loads((run.parent / "spec.json").read_text(encoding="utf-8"))["sources"]
    assert s["spectrum"] == "table" and s["axis"] == pytest.approx([0, 1, 0])
    assert (run.parent / s["table"]).read_bytes() == table.read_bytes()
    from puzzle.nuclear_data.choice import run_key

    before = [k for k in run_key(project, study) if k.startswith("source_table:")]
    _table(table, yields=[[0.2, 0.3], [0.4, 0.1]])  # the table's content is in the key
    after = [k for k in run_key(project, study) if k.startswith("source_table:")]
    assert len(before) == len(after) == 1 and before != after
    for kwargs, words in (({"yields": [[0.2, 0.3]]}, r"yields are \(1, 2\)"),
                          ({"theta": (0.0, 2.0, 4.0)}, "theta_bins rise within 0 to pi"),
                          ({"energy": (15e6, 14e6, 13e6)}, "energy_bins rise"),
                          ({"yields": [[0.0, 0.0], [0.0, 0.0]]}, "not all zero")):  # fmt: skip
        _table(table, **kwargs)
        with pytest.raises(InputError, match=words):
            _write(tmp_path, project, comp, study)
    _table(table)
    source.values["axis_y"] = Quantity(value=0.0, unit="dimensionless")
    with pytest.raises(InputError, match="its axis"):
        _write(tmp_path, project, comp, study)


def test_activation_fields_cover_the_activation_mesh_alone(tmp_path):
    """An element outside the activated bodies' box gets no activation or dose; its
    fluence (the whole model's transport) it keeps."""
    ids, centroids = np.array([1, 2]), np.array([[0.1, 0.1, 0.1], [0.9, 0.1, 0.1]])  # m
    np.savez(tmp_path / "elements.npz", ids=ids, centroids=centroids,
             material=np.array(["v1", "v1"]))  # fmt: skip
    (tmp_path / "spec.json").write_text(json.dumps({"materials": {"v1": {"body": "Wall"}},
        "irradiation": {"timesteps_s": [100.0, 50.0], "shares": [1.0, 0.0],
                        "cooling_indices": [2]}}), encoding="utf-8")  # fmt: skip
    one, two = np.zeros(1), np.zeros(2)
    np.savez(
        tmp_path / "results.npz", rate=np.array([1e12]), body_names=np.array(["v1"]),
        centroids_cm=centroids * 100, volumes_cm3=np.array([2.0, 2.0]),
        heating_eV=two, heating_eV_sd=two, flux_cm=np.array([4.0, 2.0]), flux_cm_sd=two,
        body_heating_eV=one, body_heating_eV_sd=one, irr_times_s=np.array([0.0, 100.0, 150.0]),
        irr_voxel_centroids_cm=np.array([[20.0, 20.0, 20.0]]),
        irr_voxel_cm3=np.array([64000.0]), irr_mesh=np.array([0, 0, 0, 40, 40, 40, 1, 1, 1.0]),
        irr_elem=np.array([0]), irr_material=np.array(["v1"]), irr_volume_cm3=np.array([1000.0]),
        irr_activity_Bq=np.array([[0.0], [5e6], [2e6]]), irr_heat_W=np.zeros((3, 1)),
        irr_dose=np.array([[6.4e10]]), irr_dose_sd=np.array([[6.4e8]]),
    )  # fmt: skip
    cooled = output.read(tmp_path).steps[2].fields
    assert cooled["activity"].ids.tolist() == [1]
    assert cooled["dose_rate"].ids.tolist() == [1]
    assert cooled["neutron_fluence"].ids.tolist() == [1, 2]


def test_mirrors_temperatures_and_bound_atoms_are_written(tmp_path, library):
    """Step 6: reflective faces as DAGMC surfaces (all the outer ones, else refused), a
    body's temperature on its material, a material's S(alpha, beta) tables."""
    hot = Feature(type="transport_temperature", selection="Bar/Body",
                  values={"T": Quantity(value=900.0, unit="K")})  # fmt: skip
    ends = Feature(type="reflective_boundary", selection="Bar/Root")
    project, comp, study = _bar(tmp_path, [_source("volume_source", "Bar/Body", spectrum=1,
                                                   E=14.1, strength=1e10), hot, ends])  # fmt: skip
    steel = project.get(comp.materials[0].material, Material)
    steel.composition.thermal_scattering = ["c_Fe56"]
    with pytest.raises(InputError, match="must cover every outer face"):
        _write(tmp_path, project, comp, study)
    geo = project.get(comp.parts[0].geometry, Geometry)
    faces = [f.name for f in import_step(tmp_path / "bar.step").of_dim(2)]
    geo.selections.append(NamedSelection(name="Outside", entity="face", members=faces))
    ends.selection = "Bar/Outside"
    _, _, run = _write(tmp_path, project, comp, study)
    spec = json.loads((run.parent / "spec.json").read_text(encoding="utf-8"))
    facets = json.loads((run.parent / "dagmc" / "facets.json").read_text(encoding="utf-8"))
    assert sorted(spec["reflecting"]) == sorted(int(s) for s in facets["surfaces"])
    assert len(spec["reflecting"]) == 6
    (m,) = spec["materials"].values()
    assert m["temperature_K"] == 900.0 and m["thermal_scattering"] == ["c_Fe56"]
    hot.values["T"] = Quantity(value=-1.0, unit="K")
    with pytest.raises(InputError, match="above 0 K"):
        _write(tmp_path, project, comp, study)


def test_no_bound_atoms_keep_older_hashes():
    from puzzle.project.graph import _own

    with_none = Material(name="Steel", composition={"fractions": {"Fe": 1.0}})
    assert "thermal_scattering" not in _own(with_none)["composition"]
    bound = Material(
        name="Water",
        composition={"fractions": {"H1": 2.0, "O16": 1.0}, "thermal_scattering": ["c_H_in_H2O"]},
    )
    assert _own(bound)["composition"]["thermal_scattering"] == ["c_H_in_H2O"]
