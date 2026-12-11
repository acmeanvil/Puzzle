"""Tritium breeding on OpenMC (ADR 0112 step 4): LA-7310's lithium deuteride sphere.

Los Alamos, 1978 (LA-7310, Hemmendinger, Wallace et al.): a sphere of 6LiD shells about a
14 MeV T(d,n) source, radii 22.2 to 300 mm with 1 mm gaps at 50, 76.15, 126 and 200 mm
where samples sat; tritons counted in 6LiH (95.5 % 6Li) and 7LiH (99.9 % 7Li) samples.
Measured f(r) = 4 pi r^2 x tritons per Li atom per source neutron, in 1e-24 mm^2 (Part I
Table VI, Part II Table VI); random 6 %, systematic 6 to 6.5 %.

Modelled: the shells (the inner three 95.59 at% 6Li at 0.753 g/cm^3, the outer two 95.68 %
at 0.751 and 0.755), the gaps filled by sample shells (6LiH the upper half, 7LiH the lower,
diluted a millionfold so they don't perturb), the outermost sample 299-300 mm; the cavity
inside 22.2 mm vacuum, cut in octants so a vertex sits at the centre for the 14.1 MeV
point source (MCN's Calc III); no target assembly, no room. Each sample's tritons from
its body's track length over its lithium atoms (its faceted volume).

Measured 2026-12-09 (Puzzle's image of OpenMC 0.15.3, FENDL-3.2c): see the verification
page, Radiation transport.
"""

import json

import gmsh
import numpy as np
import pytest
from solvers import available

from puzzle import nuclear_data
from puzzle.geometry import gmsh_session, import_step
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

AVOGADRO = 6.02214076e23
MASS = {"Li6": 6.0151228874, "Li7": 7.0160034366, "H1": 1.00782503207, "H2": 2.01410177812}
CAVITY = 22.2  # mm
# (inner, outer) mm, 6Li atom share, density g/cm^3 (Part II Table IV)
SHELLS = [(22.2, 50.0, 0.9559, 0.753), (51.0, 76.15, 0.9559, 0.753),
          (77.15, 126.0, 0.9559, 0.753), (127.0, 200.0, 0.9568, 0.751),
          (201.0, 299.0, 0.9568, 0.755)]  # fmt: skip
SAMPLES = [(50.0, 51.0), (76.15, 77.15), (126.0, 127.0), (200.0, 201.0), (299.0, 300.0)]
SAMPLE_LI6 = {"6": 0.955034, "7": 1 - 0.999058}  # 6Li share in the 6LiH and 7LiH samples
DILUTE = 1e-6  # of LiH's density, 0.78 g/cm^3
# Measured f(r), 1e-24 mm^2 per Li atom per source neutron, averaged at each gap
MEASURED = {
    "6": [(35.99 + 32.97) / 2, (51.42 + 51.13) / 2, (81.50 + 79.01 + 87.70) / 3,
          (77.24 + 81.21 + 81.21) / 3, (24.66 + 27.41 + 33.63) / 3],
    "7": [31.09, 30.10, 25.12, 19.46, 11.29],
}  # fmt: skip
# E/C bands at each gap, from what the report knows of its own calculations:
# - 7Li (a threshold reaction at 2.8 MeV: the source's neutrons): the inner three within
#   the measurement's 6 % random and 3 % normalisation; at 200 and 300 mm the report's
#   four calculations differ by up to 25 % (Part II, Table VI), so a looser band.
# - 6Li (most tritons below its 240 keV resonance): calculations short of the measured
#   low-energy captures (Calc IV's 238U(n,gamma) E/C 1.13 to 1.24 inside 200 mm, Table
#   XII); at 300 mm thermal neutrons back from the room add to the measurement (the three
#   samples there spread 24.7 to 33.6), none modelled here.
BANDS = {
    "7": [(0.92, 1.08)] * 3 + [(0.95, 1.30)] * 2,
    "6": [(1.0, 1.35)] * 4 + [(1.2, 1.8)],
}


def _lithium(li6: float, partner: str, rho: float, name: str) -> tuple[Material, float]:
    """A lithium compound (Li + one H or D per Li), and its Li atoms per cm^3."""
    fractions = {"Li6": li6 / 2, "Li7": (1 - li6) / 2, partner: 0.5}
    mean = sum(f * MASS[k] for k, f in fractions.items())  # g/mol per atom
    li = 0.5 * rho / mean * AVOGADRO
    mat = Material(name=name, properties={"density": Quantity(value=rho * 1000, unit="kg/m^3")},
                   composition=Composition(basis="atom", fractions=fractions))  # fmt: skip
    return mat, li


def _sphere(tmp_path):
    path = tmp_path / "sphere.step"
    mm = 1e-3
    with gmsh_session("la-7310"):
        occ = gmsh.model.occ
        parts = []
        for sx in (-1, 1):  # the cavity in octants: a vertex at the centre
            for sy in (-1, 1):
                for sz in (-1, 1):
                    ball = occ.addSphere(0, 0, 0, CAVITY * mm)
                    box = occ.addBox(0, 0, 0, sx * 0.03, sy * 0.03, sz * 0.03)
                    parts += occ.intersect([(3, ball)], [(3, box)])[0]
        for lo, hi, *_ in SHELLS:
            outer, inner = occ.addSphere(0, 0, 0, hi * mm), occ.addSphere(0, 0, 0, lo * mm)
            parts += occ.cut([(3, outer)], [(3, inner)])[0]
        for lo, hi in SAMPLES:
            for sz in (-1, 1):
                outer, inner = occ.addSphere(0, 0, 0, hi * mm), occ.addSphere(0, 0, 0, lo * mm)
                shell = occ.cut([(3, outer)], [(3, inner)])[0]
                half = occ.addBox(-0.31, -0.31, 0, 0.62, 0.62, sz * 0.31)
                parts += occ.intersect(shell, [(3, half)])[0]
        occ.fragment(parts[:1], parts[1:])
        occ.synchronize()
        gmsh.write(str(path))
    return import_step(path)


def _classify(body) -> tuple[str, int]:
    """('cavity', 0), ('shell', i) or ('6'/'7', i) for a body, by its box (m)."""
    lo, hi = np.array(body.bbox[:3]) * 1e3, np.array(body.bbox[3:]) * 1e3  # mm
    r = max(np.abs(lo).max(), np.abs(hi).max())
    if r < CAVITY + 0.5:
        return "cavity", 0
    for i, (_, outer, *_rest) in enumerate(SHELLS):
        if abs(r - outer) < 0.2 and lo[2] < -outer + 1 and hi[2] > outer - 1:
            return "shell", i
    for i, (_, outer) in enumerate(SAMPLES):
        if abs(r - outer) < 0.2:
            return ("6" if lo[2] > -1 else "7"), i
    raise AssertionError(f"body {body.name} at {r:.2f} mm is none of the model's")


def _project(tmp_path):
    for lib in ("fendl-3.2c",):
        if nuclear_data.get(lib) is None:
            pytest.skip(f"{lib} not installed")
    model = _sphere(tmp_path)
    kinds: dict[tuple[str, int], list[str]] = {}
    for b in model.of_dim(3):
        kinds.setdefault(_classify(b), []).append(b.name)
    assert len(kinds[("cavity", 0)]) == 8 and len(kinds) == 1 + 5 + 10, sorted(kinds)
    centre = next(v.name for v in model.of_dim(0) if max(abs(c) for c in v.bbox[:3]) < 1e-9)
    names = {k: f"{k[0]}{k[1]}" for k in kinds}
    p = Project(name="la-7310")
    geo = p.add(Geometry(name="Sphere", source="sphere.step", selections=[
        *(NamedSelection(name=names[k], entity="body", members=m) for k, m in kinds.items()),
        NamedSelection(name="Centre", entity="vertex", members=[centre]),
    ]))  # fmt: skip
    vacuum = add_library_material(p, "vacuum")
    assign = [MaterialAssignment(material=vacuum.id, selection="Sphere/cavity0")]
    atoms = {}  # sample selection -> Li atoms per cm^3
    for i, (_, _, li6, rho) in enumerate(SHELLS):
        mat, _ = _lithium(li6, "H2", rho, f"6LiD shell {i + 1}")
        assign.append(MaterialAssignment(material=p.add(mat).id, selection=f"Sphere/shell{i}"))
    for kind, li6 in SAMPLE_LI6.items():
        mat, li = _lithium(li6, "H1", 0.78 * DILUTE, f"{kind}LiH sample")
        mat = p.add(mat)
        for i in range(len(SAMPLES)):
            assign.append(MaterialAssignment(material=mat.id, selection=f"Sphere/{kind}{i}"))
            atoms[f"Sphere/{kind}{i}"] = li
    # 48 elements per turn, 20 mm at most: a chord sags at most ~0.25 mm, so the sample
    # gaps' two faces (1 mm apart) don't cross (12 per turn sagged 1.7 mm at 50 mm)
    mesh = p.add(MeshRecipe(name="Tets", element_order=1, curvature_points=48,
                            global_size=Quantity(value=20, unit="mm")))  # fmt: skip
    source = Feature(type="point_source", selection="Sphere/Centre", values={
        "spectrum": Quantity(value=0, unit="dimensionless"),
        "E": Quantity(value=14.1, unit="MeV"), "strength": Quantity(value=1.0, unit="1/s"),
    })  # fmt: skip
    comp = p.add(Component(
        name="Sphere", parts=[PartInstance(name="Sphere", geometry=geo.id)], mesh=mesh.id,
        materials=assign, physics=[Physics(type="radiation_transport", features=[source])],
    ))  # fmt: skip
    settings = {"particles": 200_000, "batches": 10, "photon_transport": False,
                "facet_angle": 2.0}  # fmt: skip
    study = p.add(Study(name="Breeding", component=comp.id, solver="openmc",
                        steps=[SolveStep(type="stationary")],
                        nuclear_data=NuclearDataChoice(library="fendl-3.2c"),
                        solver_settings={"openmc": settings}))  # fmt: skip
    return p, study, atoms


def test_tritium_in_lithium_samples_through_a_lithium_deuteride_sphere(tmp_path):
    p, study, atoms = _project(tmp_path)
    run = run_study(p, study.id, tmp_path, tmp_path / "run", timeout_s=7200)
    fields = run.results.steps[0].fields
    body = fields["body_tritium_production"]
    rel = fields["body_tritium_production_rel_error"]
    rate = dict(zip(body.components, body.values[0], strict=True))  # tritons/s at 1 n/s
    err = dict(zip(rel.components, rel.values[0], strict=True))
    facets = json.loads((tmp_path / "run" / "dagmc" / "facets.json").read_text(encoding="utf-8"))
    volume = {g: v["faceted_m3"] * 1e6 for v in facets["volumes"] for g in v["groups"]}  # cm^3
    tbr = fields["tritium_breeding_ratio"].values[0, 0]
    tbr_sd = fields["tritium_breeding_ratio_std_dev"].values[0, 0]
    print(f"openmc: LA-7310 sphere, tritons per source neutron {tbr:.4f} +/- {tbr_sd:.4f}")
    # the whole model's tally and the bodies' sum agree
    assert sum(rate.values()) == pytest.approx(tbr, abs=4 * tbr_sd)
    ratios = {}
    for kind in ("6", "7"):
        for i, (lo, hi) in enumerate(SAMPLES):
            name = f"Sphere/{kind}{i}"
            r_mm = (lo + hi) / 2
            per_atom = rate[name] / (atoms[name] * volume[name])
            f = 4 * np.pi * r_mm**2 * per_atom / 1e-24
            measured = MEASURED[kind][i]
            ratios[(kind, i)] = measured / f
            print(f"openmc: {kind}LiH at {r_mm:6.2f} mm: f {f:6.2f} (+/- {err[name]:.1%}) "
                  f"measured {measured:6.2f}, E/C {measured / f:.3f}")  # fmt: skip
            assert err[name] < 0.03, name
    for kind in ("6", "7"):
        mean = np.mean([ratios[(kind, i)] for i in range(len(SAMPLES))])
        print(f"openmc: {kind}Li mean E/C {mean:.3f}")
    for (kind, i), ratio in ratios.items():
        lo, hi = BANDS[kind][i]
        assert lo < ratio < hi, (kind, SAMPLES[i], ratio)
