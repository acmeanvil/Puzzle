"""Dosimetry reactions on OpenMC (ADR 0112 step 4): IRDFF-II's cross sections folded with
the flux in a body, against the same cross sections folded here.

A 10 mm sphere of nickel diluted a millionfold, a point source at its centre (the sphere
cut in octants so a vertex sits there): every neutron crosses it once, uncollided, so the
flux spectrum in it is the source's and its track length per source neutron the radius.
Each reaction's rate per target atom is then S <sigma> R / V, and its flux-averaged cross
section <sigma> the source spectrum folded with IRDFF-II's sigma(E), read here by
Puzzle's own ENDF reader (`nuclear_data.dosimetry`), which a unit test checks against
step 0's openmc.data reading (Ni-58(n,p) 364.0 mb at 14 MeV).

1. 14.1 MeV, Ni-58(n,p): <sigma> = sigma(14.1 MeV).
2. A Watt fission spectrum (OpenMC's U-235 parameters), Ni-58(n,p), Al-27(n,alpha) and
   In-115(n,n')In-115m (a product state, MF10), each with steps in its table: <sigma>
   against a quadrature of the same spectrum and table.

Measured 2026-12-09 (Puzzle's image of OpenMC 0.15.3, FENDL-3.2c, IRDFF-II): see the
verification page, Radiation transport.
"""

import json
from pathlib import Path

import gmsh
import numpy as np
import pytest
from solvers import available

from puzzle import nuclear_data
from puzzle.geometry import gmsh_session, import_step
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
from puzzle.nuclear_data import dosimetry
from puzzle.solve import run_study

pytestmark = pytest.mark.skipif(not available("openmc"), reason="openmc not available")

R = 0.01  # m
S = 1e12  # 1/s
NI58_NP, AL27_NA, IN115_NN_M = 69, 26, 103  # the shipped list's numbers
WATT = (0.988e6, 2.249e-6)  # a (eV), b (1/eV): openmc_job's U-235 thermal fission


def _endf() -> Path:
    entry = nuclear_data.get(dosimetry.LIBRARY)
    if entry is None or nuclear_data.get("fendl-3.2c") is None:
        pytest.skip("irdff-ii and fendl-3.2c are needed")
    return next(Path(entry.path).glob("*.endf"))


def _project(tmp_path, reactions: list[int], spectrum: int, energy_ev: float = 0.0):
    path = tmp_path / "ball.step"
    with gmsh_session("foil-ball"):
        occ = gmsh.model.occ
        parts = []
        for sx in (-1, 1):  # octants: a vertex at the centre for the source
            for sy in (-1, 1):
                for sz in (-1, 1):
                    ball = occ.addSphere(0, 0, 0, R)
                    box = occ.addBox(0, 0, 0, sx * 2 * R, sy * 2 * R, sz * 2 * R)
                    parts += occ.intersect([(3, ball)], [(3, box)])[0]
        occ.fragment(parts[:1], parts[1:])
        occ.synchronize()
        gmsh.write(str(path))
    model = import_step(path)
    centre = next(v.name for v in model.of_dim(0) if max(abs(c) for c in v.bbox[:3]) < 1e-9)
    p = Project(name="foil")
    geo = p.add(Geometry(name="Ball", source="ball.step", selections=[
        NamedSelection(name="Foil", entity="body", members=[b.name for b in model.of_dim(3)]),
        NamedSelection(name="Centre", entity="vertex", members=[centre]),
    ]))  # fmt: skip
    nickel = p.add(
        Material(
            name="Dilute nickel",
            properties={"density": Quantity(value=8.9e-3, unit="kg/m^3")},
            composition=Composition(basis="atom", fractions={"Ni": 1.0}),
        )
    )
    mesh = p.add(MeshRecipe(name="Tets", element_order=1,
                            global_size=Quantity(value=4, unit="mm")))  # fmt: skip
    one = "dimensionless"
    source = Feature(type="point_source", selection="Ball/Centre", values={
        "spectrum": Quantity(value=spectrum, unit=one), "E": Quantity(value=energy_ev, unit="eV"),
        "strength": Quantity(value=S, unit="1/s")})  # fmt: skip
    foils = [Feature(type="dosimetry_reaction", selection="Ball/Foil",
                     values={"reaction": Quantity(value=n, unit=one)})
             for n in reactions]  # fmt: skip
    comp = p.add(Component(
        name="Ball", parts=[PartInstance(name="Ball", geometry=geo.id)], mesh=mesh.id,
        materials=[MaterialAssignment(material=nickel.id, selection="Ball/Foil")],
        physics=[Physics(type="radiation_transport", features=[source, *foils])],
    ))  # fmt: skip
    settings = {"particles": 200_000, "batches": 10, "photon_transport": False}
    study = p.add(Study(name="Foil", component=comp.id, solver="openmc",
                        steps=[SolveStep(type="stationary")],
                        nuclear_data=NuclearDataChoice(library="fendl-3.2c"),
                        solver_settings={"openmc": settings}))  # fmt: skip
    return p, study


def _run(tmp_path, p, study):
    run = run_study(p, study.id, tmp_path, tmp_path / "run", timeout_s=3600)
    fields = run.results.steps[0].fields
    facets = json.loads((tmp_path / "run" / "dagmc" / "facets.json").read_text(encoding="utf-8"))
    volume = sum(v["faceted_m3"] for v in facets["volumes"]) * 1e6  # cm^3
    track = (3 * volume / (4 * np.pi)) ** (1 / 3)  # cm: the faceted sphere's radius
    rate = dict(zip(fields["dosimetry_rate"].components, fields["dosimetry_rate"].values[0],
                    strict=True))  # fmt: skip
    rel = dict(zip(fields["dosimetry_rate_rel_error"].components,
                   fields["dosimetry_rate_rel_error"].values[0], strict=True))  # fmt: skip
    sigma = dict(zip(fields["dosimetry_cross_section"].components,
                     fields["dosimetry_cross_section"].values[0], strict=True))  # fmt: skip
    return rate, rel, sigma, S * 1e-24 * track / volume  # per b, per target atom per second


def test_a_threshold_reaction_at_14_mev(tmp_path):
    endf = _endf()
    p, study = _project(tmp_path, [NI58_NP], spectrum=0, energy_ev=14.1e6)
    rate, rel, sigma, per_barn = _run(tmp_path, p, study)
    want = float(dosimetry.table(endf, dosimetry.by_number(NI58_NP))(14.1e6)[0])  # b
    (name,) = rate
    print(f"openmc: {name} at 14.1 MeV: <sigma> {sigma[name] * 1e31:.3f} mb against "
          f"{want * 1e3:.3f} mb; rate {rate[name] / (want * per_barn) - 1:+.2e} from S sigma R/V "
          f"(+/- {rel[name]:.1e})")  # fmt: skip
    assert sigma[name] * 1e28 == pytest.approx(want, rel=1e-6)
    assert rate[name] == pytest.approx(want * per_barn, rel=2e-3 + 4 * rel[name])


def test_reactions_folded_with_a_fission_spectrum(tmp_path):
    endf = _endf()
    reactions = [NI58_NP, AL27_NA, IN115_NN_M]
    p, study = _project(tmp_path, reactions, spectrum=3)
    rate, rel, sigma, per_barn = _run(tmp_path, p, study)
    a, b = WATT
    e = np.geomspace(1e-5, 150e6, 400_001)  # eV: the transport library's range
    w = np.exp(-e / a) * np.sinh(np.sqrt(b * e))
    for n in reactions:
        reaction = dosimetry.by_number(n)
        name = f"{reaction['label']} in Ball/Foil".replace(",", " ")
        table = dosimetry.table(endf, reaction)
        want = float(np.trapezoid(table(e) * w, e) / np.trapezoid(w, e))  # b
        got = sigma[name] * 1e28
        print(f"openmc: {reaction['label']} in a Watt spectrum: <sigma> {got * 1e3:.4g} mb, "
              f"quadrature {want * 1e3:.4g} mb ({got / want - 1:+.2%}, "
              f"+/- {rel[name]:.2%})")  # fmt: skip
        assert got == pytest.approx(want, rel=0.005 + 4 * rel[name]), reaction["label"]
        assert rate[name] == pytest.approx(got * per_barn, rel=2e-3 + 4 * rel[name])
