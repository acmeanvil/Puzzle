"""Palace's magnetostatics (ADR 0111): surface currents and the inductance matrix.

A parallel-plate line shorted at its far end: plates h apart and w wide, length l along
x. The field lives between the plates (the box between them); the plates and the short
are perfect conductors (magnetic insulation: the flux stays tangential), the two sides
are left to Palace's natural boundary (magnetic symmetry: the flux crosses them
normally), and the source is a sheet of current from one plate to the other across the
open end. The field is then exactly uniform, B = mu0 I / w along y, with no fringing,
so

    L = mu0 h l / w,    W = L I^2 / 2.

Two such lines of different lengths, apart, in one run: each source's own L on the
diagonal in Index order, and no mutual inductance between them.

Measured 2026-12-05 (Puzzle's image of Palace v0.20.0, Docker on Windows; 1 mm tets,
order 2, 5 s): both inductances -1.3e-10 from the closed form (5.026548 and 7.539822
nH), the mutual 0, the energy at 3 A and 2 A equal to the closed form's to seven
digits, B_y's median equal to mu0 I / w to seven digits and its other components below
5e-11 T. A shorted coax driven by Palace's radial "+R" sheet diverged instead, so that
direction isn't written (`palace.config.surface_direction`).
"""

import gmsh
import numpy as np
import pytest
from solvers import over

from puzzle.geometry import gmsh_session, import_step
from puzzle.materials import add_library_material
from puzzle.model import (
    Component,
    Feature,
    Geometry,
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
from puzzle.solve import run_study

MU0 = 4e-7 * np.pi
WIDTH, GAP = 0.005, 0.001  # m
LENGTHS = (0.02, 0.03)  # m: the first line, the second
APART = 0.01  # m between the lines, along y
CURRENTS = (3.0, 2.0)  # A


def _inductance(length: float) -> float:
    return MU0 * GAP * length / WIDTH


palace = over("palace")


def _lines(tmp_path, solver, size_mm: float = 1.0):
    path = tmp_path / "lines.step"
    with gmsh_session("lines"):
        for k, length in enumerate(LENGTHS):
            gmsh.model.occ.addBox(0, k * (WIDTH + APART), 0, length, WIDTH, GAP)
        gmsh.model.occ.synchronize()
        gmsh.write(str(path))
    model = import_step(path)
    sources, conductors = [], []
    for k, length in enumerate(LENGTHS):
        y0 = k * (WIDTH + APART)
        faces = (e.name for e in model.of_dim(2))
        box = {f: model[f].bbox for f in faces}
        mine = {f for f, b in box.items() if b[1] >= y0 - 1e-6 and b[4] <= y0 + WIDTH + 1e-6}
        sources.append(sorted(set(model.faces_on_plane("x", 0.0)) & mine))
        conductors += sorted((set(model.faces_on_plane("z", 0.0)) | set(model.faces_on_plane(
            "z", GAP)) | set(model.faces_on_plane("x", length))) & mine)  # fmt: skip
    p = Project(name="lines")
    geo = p.add(Geometry(name="Lines", source="lines.step", selections=[
        NamedSelection(name="Field", entity="body", members=["body-1", "body-2"]),
        NamedSelection(name="Open end 1", entity="face", members=sources[0]),
        NamedSelection(name="Open end 2", entity="face", members=sources[1]),
        NamedSelection(name="Conductors", entity="face", members=conductors),
    ]))  # fmt: skip
    air = add_library_material(p, "air")
    mesh = p.add(MeshRecipe(name="Tets", global_size=Quantity(value=size_mm, unit="mm")))
    sheets = [Feature(type="surface_current", selection=f"Lines/Open end {k + 1}",
                      values={"I": Quantity(value=i, unit="A"), "x": Quantity(value=0.0),
                              "y": Quantity(value=0.0), "z": Quantity(value=1.0)})
              for k, i in enumerate(CURRENTS)]  # fmt: skip
    comp = p.add(Component(
        name="Shorted lines",
        parts=[PartInstance(name="Lines", geometry=geo.id)],
        mesh=mesh.id,
        materials=[MaterialAssignment(material=air.id, selection="Lines/Field")],
        physics=[Physics(type="magnetic_fields", features=[
            *sheets, Feature(type="magnetic_insulation", selection="Lines/Conductors")])],
    ))  # fmt: skip
    study = p.add(Study(name="Inductance", component=comp.id, solver=solver,
                        steps=[SolveStep(type="stationary")]))  # fmt: skip
    return run_study(p, study.id, tmp_path, tmp_path / "run", timeout_s=1800)


@palace
def test_shorted_lines_have_their_closed_form_inductances(tmp_path, solver):
    run = _lines(tmp_path, solver)
    fields = run.results.steps[0].fields
    got = fields["inductance"].values[0].reshape(2, 2)
    want = np.diag([_inductance(length) for length in LENGTHS])
    amps = np.array(CURRENTS)
    energy = fields["magnetic_energy"].values[0, 0]
    print(f"palace: L {np.diag(got)} H, closed form {np.diag(want)}, "
          f"{np.diag(got) / np.diag(want) - 1}; mutual {got[0, 1]:.2e} H; "
          f"W {energy:.6e} J against {0.5 * amps @ want @ amps:.6e}")  # fmt: skip
    assert np.diag(got) == pytest.approx(np.diag(want), rel=1e-8)
    assert abs(got[0, 1]) < 1e-9 * want[0, 0] and abs(got[1, 0]) < 1e-9 * want[0, 0]
    assert energy == pytest.approx(0.5 * amps @ want @ amps, rel=1e-8)
    b = fields["magnetic_flux_density"]
    xyz = run.mesh.node_coords(b.ids)
    first = xyz[:, 1] < WIDTH + APART / 2
    for on, i in ((first, CURRENTS[0]), (~first, CURRENTS[1])):
        exact = MU0 * i / WIDTH
        along = b.values[on, 1]
        print(f"palace: B_y {np.median(along):.6e} T (median), exact {exact:.6e}, the "
              f"rest {np.abs(b.values[on][:, [0, 2]]).max():.1e} T at most")  # fmt: skip
        assert np.median(along) == pytest.approx(exact, rel=1e-6)
        assert np.abs(b.values[on][:, [0, 2]]).max() < 1e-6 * exact
