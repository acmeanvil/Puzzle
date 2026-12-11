"""Mosteller's Doppler-defect benchmark on OpenMC through Puzzle (ADR 0112 step 6): a PWR
pin cell, mirrored on every face (an infinite lattice), its k at hot zero power (fuel,
clad and water at 600 K) and hot full power (fuel at 900 K), and the fuel temperature
coefficient between them.

The specification is Mosteller's (LA-UR-06-2968, reproduced in LA-UR-07-1000 Appendix
A): UO2 at 3.1 wt.% U-235 (the number densities of Tables A-3 and A-4, at each state's
temperature), its radius 0.39398 cm at HZP and 0.39433 cm at HFP (thermal expansion), a
void gap to the cladding at 0.40226 cm, pure zirconium (0.0421838 /b-cm) to 0.45972 cm,
water with 1400 ppm boron at 600 K (Table A-2) to a square pitch of 1.26678 cm. The
temperatures are each body's `transport_temperature`, the water's hydrogen bound
(`thermal_scattering`: c_H_in_H2O), the cell's faces `reflective_boundary`.

Reference: MCNP6.2 on ENDF/B-VII.1 without resonance-scattering corrections (as OpenMC
by default), Brown, LA-UR-19-24824 Table 1: k 1.17705 +/- 9 pcm (HZP), 1.16759 +/- 9 pcm
(HFP), FTC -2.29 +/- 0.03 pcm/K; the 44 solutions Mosteller gathered averaged -2.30.
Checks: each k within 200 pcm + 3 sigma (the codes' and processing's differences, and
the faceted cylinders), the coefficient within 0.15 pcm/K + 3 sigma.
"""

from __future__ import annotations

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

LIBRARY = "endf-b-vii.1"
PITCH, CLAD_IN, CLAD_OUT = 1.26678, 0.40226, 0.45972  # cm
FUEL_R = {600: 0.39398, 900: 0.39433}  # cm: HZP, HFP
HEIGHT = 0.2  # cm: mirrored above and below, so any
# atoms/b-cm (Tables A-3, A-4: 3.1 wt.%), the water (A-2), the cladding
FUEL = {
    600: {"O16": 4.61297e-2, "U234": 5.81576e-6, "U235": 7.23867e-4, "U238": 2.23352e-2},
    900: {"O16": 4.60093e-2, "U234": 5.80057e-6, "U235": 7.21977e-4, "U238": 2.22768e-2},
}
WATER = {"H1": 4.42326e-2, "B10": 1.02133e-5, "B11": 4.11098e-5, "O16": 2.21163e-2}
ZR = 0.0421838
MASS = {"He4": 4.002602, "O16": 15.99491, "U234": 234.04095, "U235": 235.04393, "U238": 238.05079,
        "H1": 1.007825, "B10": 10.012937, "B11": 11.009305, "Zr": 91.224}  # fmt: skip
AVOGADRO = 6.02214076e23
REFERENCE = {600: (1.17705, 9e-5), 900: (1.16759, 9e-5)}  # MCNP6.2, ENDF/B-VII.1
FTC = (-2.29, 0.03)  # pcm/K


def _density(n: dict[str, float]) -> float:
    """kg/m^3 of number densities (atoms/b-cm)."""
    return sum(v * MASS[k] for k, v in n.items()) * 1e24 / AVOGADRO * 1000.0


def pin_cell(tmp_path, fuel_temperature: float, physics_extra=(), name="pin", heat=False,
             temperatures=None, state=None):  # fmt: skip
    """The pin cell's project (HZP's or HFP's), its component and its materials. `heat`:
    each material's conductivity (W/(m K): UO2 3, zirconium 20, water 0.5) and helium in
    the gap (0.3), for Cardinal's heat solve; `temperatures`: each body's (K), else the
    benchmark's (the fuel's given, the rest at 600 K); `state`: the fuel's radius and
    densities, HZP's (600) or HFP's (900), else the nearer of the two."""
    state = state or (600 if fuel_temperature < 750 else 900)
    tmp_path.mkdir(parents=True, exist_ok=True)
    cm = 0.01
    path = tmp_path / f"{name}.step"
    with gmsh_session(name):
        occ = gmsh.model.occ
        box = occ.addBox(-PITCH / 2 * cm, -PITCH / 2 * cm, 0, PITCH * cm, PITCH * cm,
                         HEIGHT * cm)  # fmt: skip
        rods = [occ.addCylinder(0, 0, 0, 0, 0, HEIGHT * cm, r * cm)
                for r in (FUEL_R[state], CLAD_IN, CLAD_OUT)]  # fmt: skip
        occ.fragment([(3, box)], [(3, r) for r in rods])
        occ.synchronize()
        gmsh.write(str(path))
    model = import_step(path)
    by_size = sorted(model.of_dim(3), key=lambda b: b.bbox[3] - b.bbox[0])
    fuel, gap, clad, water = (b.name for b in by_size)
    half = PITCH / 2 * cm
    mirrors = [f for axis, v in (("x", -half), ("x", half), ("y", -half), ("y", half),
                                 ("z", 0.0), ("z", HEIGHT * cm))
               for f in model.faces_on_plane(axis, v)]  # fmt: skip
    # the clad's outer face (two halves) and the cell's sides: where a heat solve holds
    # 600 K; OCC pads a face's box by 1e-7 m each way, the radii are 80 um apart or more
    rim = [f.name for f in model.of_dim(2)
           if abs((f.bbox[3] - f.bbox[0]) - 2 * CLAD_OUT * cm) < 1e-6
           and abs((f.bbox[5] - f.bbox[2]) - HEIGHT * cm) < 1e-6]  # fmt: skip
    assert rim, "the clad's outer face wasn't found"
    sides = [f for axis, v in (("x", -half), ("x", half), ("y", -half), ("y", half))
             for f in model.faces_on_plane(axis, v)]  # fmt: skip
    p = Project(name=name)
    geo = p.add(Geometry(name="Pin", source=path.name, selections=[
        NamedSelection(name="Fuel", entity="body", members=[fuel]),
        NamedSelection(name="Gap", entity="body", members=[gap]),
        NamedSelection(name="Clad", entity="body", members=[clad]),
        NamedSelection(name="Water", entity="body", members=[water]),
        NamedSelection(name="Mirrors", entity="face", members=mirrors),
        NamedSelection(name="Cooled", entity="face", members=rim + sides),
    ]))  # fmt: skip

    def material(label, fractions, density, sab=(), **props):
        return p.add(Material(name=label, composition=Composition(
            basis="atom", fractions=fractions, thermal_scattering=list(sab)),
            properties={"density": Quantity(value=density, unit="kg/m^3"), **props}))  # fmt: skip

    mats = {
        "Fuel": material("UO2 3.1 %", FUEL[state], _density(FUEL[state])),
        "Clad": material("Zirconium", {"Zr": 1.0}, _density({"Zr": ZR})),
        "Water": material("Borated water", WATER, _density(WATER), sab=["c_H_in_H2O"]),
    }
    if heat:
        for b, kk in (("Fuel", 3.0), ("Clad", 20.0), ("Water", 0.5)):
            mats[b].properties["thermal_conductivity"] = Quantity(value=kk, unit="W/(m*K)")
        mats["Gap"] = material(
            "Helium", {"He4": 1.0}, 1.0, thermal_conductivity=Quantity(value=0.3, unit="W/(m*K)")
        )
    else:
        mats["Gap"] = add_library_material(p, "vacuum")
    temps = temperatures or {"Fuel": fuel_temperature, "Clad": 600.0, "Water": 600.0}
    features = [Feature(type="reflective_boundary", selection="Pin/Mirrors")]
    features += [
        Feature(
            type="transport_temperature",
            selection=f"Pin/{b}",
            values={"T": Quantity(value=t, unit="K")},
        )
        for b, t in temps.items()
    ]
    mesh = p.add(MeshRecipe(name="Tets", element_order=1,
                            global_size=Quantity(value=1.0, unit="mm")))  # fmt: skip
    comp = p.add(Component(
        name="Pin cell", parts=[PartInstance(name="Pin", geometry=geo.id)], mesh=mesh.id,
        materials=[MaterialAssignment(material=m.id, selection=f"Pin/{b}")
                   for b, m in mats.items()],
        physics=[Physics(type="radiation_transport", features=features),
                 *physics_extra],
        couplings=["neutronics_feedback"] if physics_extra else []))  # fmt: skip
    return p, comp, mats


def k_of(tmp_path, fuel_temperature: float, **more) -> tuple[float, float]:
    p, comp, *_ = pin_cell(tmp_path, fuel_temperature, name=f"pin{fuel_temperature:.0f}",
                           **more)  # fmt: skip
    study = p.add(Study(name=f"Pin at {fuel_temperature:g} K", component=comp.id,
                        solver="openmc", steps=[SolveStep(type="eigenvalue")],
                        nuclear_data=NuclearDataChoice(library=LIBRARY),
                        solver_settings={"openmc": {"particles": 100_000, "batches": 110,
                                                    "inactive": 10,
                                                    "photon_transport": False}}))  # fmt: skip
    run = run_study(p, study.id, tmp_path, tmp_path / f"run{fuel_temperature:.0f}",
                    timeout_s=3 * 3600)  # fmt: skip
    f = run.results.steps[0].fields
    return float(f["k_eff"].values[0, 0]), float(f["k_eff_std_dev"].values[0, 0])


def test_the_doppler_defect_of_a_uo2_pin_cell(tmp_path):
    if nuclear_data.get(LIBRARY) is None:
        pytest.skip(f"{LIBRARY} not installed")
    k = {t: k_of(tmp_path, float(t)) for t in (600, 900)}
    for t, (got, sd) in k.items():
        ref, ref_sd = REFERENCE[t]
        print(f"doppler: k at {t} K fuel {got:.5f} +/- {sd * 1e5:.0f} pcm, MCNP6.2 {ref:.5f} "
              f"({(got - ref) * 1e5:+.0f} pcm)")  # fmt: skip
        assert abs(got - ref) < 200e-5 + 3 * np.hypot(sd, ref_sd)
    (k0, s0), (k1, s1) = k[600], k[900]
    ftc = (k1 - k0) / (k0 * k1) / 300.0 * 1e5  # pcm/K
    sd = np.hypot(s0 / k0**2, s1 / k1**2) / 300.0 * 1e5
    print(f"doppler: FTC {ftc:.3f} +/- {sd:.3f} pcm/K, MCNP6.2 {FTC[0]} +/- {FTC[1]}")
    assert abs(ftc - FTC[0]) < 0.15 + 3 * np.hypot(sd, FTC[1])
