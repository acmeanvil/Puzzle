"""OpenMC benchmarks (ADR 0112 step 2): answers known without OpenMC.

1. Uncollided flux in an absorber. A cube of boron-10 diluted to a gas (2.16 kg/m^3), a
   0.0253 eV point source at a corner. B-10 at thermal energy absorbs (n,alpha) about
   3840 b against some 2 b of scattering, so the flux is the uncollided one to ~5e-4:
       phi(r) = S exp(-Sigma r) / (4 pi r^2),
   the cube convex in vacuum (nothing comes back). Absorption is 1/v, so the free-gas
   motion of the nuclei leaves the rate, and Sigma = N sigma(0.0253 eV), unchanged
   (ENDF/B-VII.1's 2200 m/s values). The track length in each shell of elements about
   the source (flux times volume, summed: element by element the collision estimator's
   own error estimates are too noisy to weigh a fit) against the closed form integrated
   over the same elements (sampled): the source's place, its strength, cm and m, per
   element volume, and the exponential's Sigma across shells from 0.5 to 3 cm.
2. Godiva, ICSBEP HEU-MET-FAST-001: a bare sphere of HEU, R = 8.7407 cm, k_eff 1.0000
   +/- 0.0010; on ENDF/B-VII.1 and ENDF/B-VIII.0, side by side.

Measured 2026-12-08 (Puzzle's image of OpenMC 0.15.3, Docker on Windows): see the
verification page, Radiation transport.
"""

import gmsh
import numpy as np
import pytest
from solvers import available

from puzzle import nuclear_data
from puzzle.geometry import gmsh_session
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
B10_MASS = 10.0129370  # g/mol
B10_SIGMA_T = 3842.6 + 0.5 + 2.14  # b at 2200 m/s: (n,alpha), (n,gamma), elastic (VII.1)
L = 0.04  # m, the cube's side
RHO = 2.16  # kg/m^3: Sigma about 0.5 /cm, a mean free path of 2 cm
S = 1e12  # 1/s


def _needs(*libs):
    for lib in libs:
        if nuclear_data.get(lib) is None:
            pytest.skip(f"{lib} not installed (puzzle nuclear-data install {lib})")


def _project(tmp_path, build, material, features, step, size_mm, library, settings,
             selections=()):  # fmt: skip
    path = tmp_path / "part.step"
    with gmsh_session("openmc-benchmark"):
        build()
        gmsh.model.occ.synchronize()
        gmsh.write(str(path))
    p = Project(name="benchmark")
    geo = p.add(Geometry(name="Part", source="part.step", selections=[
        NamedSelection(name="Body", entity="body", members=["body-1"]), *selections]))  # fmt: skip
    mat = p.add(material)
    mesh = p.add(MeshRecipe(name="Tets", global_size=Quantity(value=size_mm, unit="mm")))
    comp = p.add(Component(
        name="Model", parts=[PartInstance(name="Part", geometry=geo.id)], mesh=mesh.id,
        materials=[MaterialAssignment(material=mat.id, selection="Part/Body")],
        physics=[Physics(type="radiation_transport", features=features)],
    ))  # fmt: skip
    study = p.add(Study(name="Transport", component=comp.id, solver="openmc", steps=[step],
                        nuclear_data=NuclearDataChoice(library=library),
                        solver_settings={"openmc": settings}))  # fmt: skip
    return p, study


def _element_average(corners: np.ndarray, sigma: float, n: int = 64) -> np.ndarray:
    """exp(-sigma r) / r^2 (cm) averaged over each tetrahedron (corners in cm), by the
    same n barycentric points in each."""
    w = np.random.default_rng(7).dirichlet(np.ones(4), size=n)  # (n, 4)
    points = np.einsum("pk,ekx->epx", w, corners)
    r = np.linalg.norm(points, axis=2)
    return (np.exp(-sigma * r) / r**2).mean(axis=1)


def test_uncollided_flux_from_a_corner_source_in_an_absorber(tmp_path):
    _needs("endf-b-vii.1")
    from puzzle.geometry import import_step

    def build():
        gmsh.model.occ.addBox(0, 0, 0, L, L, L)

    boron = Material(name="Boron-10 gas", properties={"density": Quantity(value=RHO,
                     unit="kg/m^3")}, composition=Composition(basis="atom",
                     fractions={"B10": 1.0}))  # fmt: skip
    p, study = _project(tmp_path, build, boron, [], SolveStep(type="stationary"), 3,
                        "endf-b-vii.1", {"particles": 2_000_000, "batches": 10,
                                         "photon_transport": False})  # fmt: skip
    corner = next(v.name for v in import_step(tmp_path / "part.step").of_dim(0)
                  if max(abs(c) for c in v.bbox[:3]) < 1e-9)  # fmt: skip
    p.get(next(iter(p.of_type(Geometry))).id, Geometry).selections.append(
        NamedSelection(name="Corner", entity="vertex", members=[corner]))  # fmt: skip
    source = Feature(type="point_source", selection="Part/Corner", values={
        "spectrum": Quantity(value=0, unit="dimensionless"),
        "E": Quantity(value=0.0253, unit="eV"),
        "strength": Quantity(value=S, unit="1/s"),
    })  # fmt: skip
    next(iter(p.of_type(Component))).physics[0].features.append(source)
    run = run_study(p, study.id, tmp_path, tmp_path / "run", timeout_s=3600)
    fields = run.results.steps[0].fields
    flux, rel = fields["neutron_flux"], fields["neutron_flux_rel_error"]
    rows = {}
    for b in (b for b in run.mesh.blocks if b.dim == 3):
        xyz = run.mesh.node_coords(b.connectivity[:, :4].ravel()).reshape(-1, 4, 3) * 100
        rows.update(zip(b.ids.tolist(), xyz, strict=True))
    corners = np.array([rows[int(i)] for i in flux.ids])  # cm
    vol = np.abs(np.linalg.det(corners[:, 1:] - corners[:, :1])) / 6  # cm^3
    phi = flux.values[:, 0] * 1e-4 / S  # per source particle, 1/cm^2
    sd = phi * rel.values[:, 0]
    sigma = RHO * 1e-3 / B10_MASS * AVOGADRO * B10_SIGMA_T * 1e-24  # 1/cm
    model = _element_average(corners, sigma) / (4 * np.pi)
    dist = np.linalg.norm(corners, axis=2)
    shells = [(0.5, 1.0), (1.0, 1.5), (1.5, 2.0), (2.0, 3.0)]
    for lo, hi in shells:
        inside = (dist.min(axis=1) >= lo) & (dist.max(axis=1) < hi)
        got = float(np.sum(phi[inside] * vol[inside]))  # cm of track per source particle
        want = float(np.sum(model[inside] * vol[inside]))
        err = float(np.sqrt(np.sum((sd[inside] * vol[inside]) ** 2))) / got
        print(f"openmc: B-10 absorber, {lo}-{hi} cm ({inside.sum()} elements): track length "
              f"{got / want - 1:+.3%} from the closed form (+/- {err:.2%})")  # fmt: skip
        assert got / want == pytest.approx(1.0, abs=0.01 + 3 * err), (lo, hi)


def _godiva(tmp_path, library):
    radius = 0.087407  # m
    tmp_path.mkdir(parents=True, exist_ok=True)

    def build():
        gmsh.model.occ.addSphere(0, 0, 0, radius)

    # ICSBEP HEU-MET-FAST-001's atom densities (1/(b cm)); 18.74 g/cm^3
    heu = Material(name="HEU", properties={"density": Quantity(value=18740, unit="kg/m^3")},
                   composition=Composition(basis="atom", fractions={
                       "U234": 4.9184e-4, "U235": 4.4994e-2, "U238": 2.4984e-3}))  # fmt: skip
    p, study = _project(tmp_path, build, heu, [], SolveStep(type="eigenvalue"), 20, library,
                        {"particles": 20_000, "batches": 120, "inactive": 20,
                         "photon_transport": False})  # fmt: skip
    run = run_study(p, study.id, tmp_path, tmp_path / "run", timeout_s=3600)
    f = run.results.steps[0].fields
    return f["k_eff"].values[0, 0], f["k_eff_std_dev"].values[0, 0]


def test_godiva_on_both_endf_libraries(tmp_path):
    _needs("endf-b-vii.1", "endf-b-viii.0")
    found = {lib: _godiva(tmp_path / lib, lib) for lib in ("endf-b-vii.1", "endf-b-viii.0")}
    for lib, (k, sd) in found.items():
        print(f"openmc: Godiva on {lib}: k_eff {k:.5f} +/- {sd:.5f} (benchmark 1.0000 +/- 0.0010)")
        assert sd < 6e-4
        assert abs(k - 1.0) < 3 * np.hypot(0.0010, sd), (lib, k, sd)
    (k1, s1), (k2, s2) = found.values()
    print(f"openmc: VIII.0 - VII.1 = {(k2 - k1) * 1e5:+.0f} pcm +/- {np.hypot(s1, s2) * 1e5:.0f}")
