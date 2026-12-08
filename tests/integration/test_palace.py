"""Palace (ADR 0111 step 3): a rectangular cavity's eigenmodes against the closed form.

An air-filled box a x b x d = 100 x 50 x 80 mm. With perfectly conducting walls its
modes are f = c / (2 sqrt(eps_r mu_r)) sqrt((m/a)^2 + (n/b)^2 + (p/d)^2), at least two
indices non-zero (TE and TM pairs where all three are). With copper walls the first
mode, TE101, has the quality factor of Pozar's Microwave Engineering (4th ed., Eq.
6.46):

    Q_c = (k a d)^3 b eta / (2 pi^2 R_s) / (2 a^3 b + 2 b d^3 + a^3 d + a d^3),

R_s = sqrt(omega mu0 / 2 sigma) the walls' surface resistance.

Measured 2026-12-04 (Puzzle's image of Palace v0.20.0, Docker on Windows; 12 mm tet10
mesh, order 2): the six modes +0.0023 % to +0.0134 % from the closed form (TE101
2.398847 GHz against 2.398791), TE101's E_y 5.5e-3 from its sine shape, copper walls'
Q 17208.3 against Pozar's 17205.3 (+0.017 %); 32 s for both.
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

C0 = 299792458.0
MU0 = 4e-7 * np.pi
A, B, D = 0.1, 0.05, 0.08
EPS_AIR = 1.0006  # the generic library's air
COPPER = 5.8e7  # S/m

palace = over("palace")


def _closed_form(count: int) -> list[float]:
    modes = []
    for m in range(4):
        for n in range(3):
            for p in range(4):
                if sum(i > 0 for i in (m, n, p)) < 2:
                    continue
                f = C0 / (2 * np.sqrt(EPS_AIR)) * np.sqrt((m / A) ** 2 + (n / B) ** 2
                                                          + (p / D) ** 2)  # fmt: skip
                modes += [f] * (2 if min(m, n, p) > 0 else 1)
    return sorted(modes)[:count]


def _cavity(tmp_path, solver, wall: Feature, modes: int = 6, on_event=None):
    path = tmp_path / "box.step"
    with gmsh_session("cavity"):
        gmsh.model.occ.addBox(0, 0, 0, A, B, D)
        gmsh.model.occ.synchronize()
        gmsh.write(str(path))
    model = import_step(path)
    walls = [f for axis, size in zip("xyz", (A, B, D), strict=True)
             for at in (0.0, size) for f in model.faces_on_plane(axis, at)]  # fmt: skip
    p = Project(name="cavity")
    geo = p.add(Geometry(name="Box", source="box.step", selections=[
        NamedSelection(name="Air", entity="body", members=["body-1"]),
        NamedSelection(name="Walls", entity="face", members=walls),
    ]))  # fmt: skip
    air = add_library_material(p, "air")
    mesh = p.add(MeshRecipe(name="Tets", global_size=Quantity(value=12, unit="mm")))
    wall = wall.model_copy(update={"selection": "Cavity/Walls"})
    comp = p.add(Component(
        name="Resonator",
        parts=[PartInstance(name="Cavity", geometry=geo.id)],
        mesh=mesh.id,
        materials=[MaterialAssignment(material=air.id, selection="Cavity/Air")],
        physics=[Physics(type="electromagnetic_waves", features=[wall])],
    ))  # fmt: skip
    study = p.add(Study(name="Modes", component=comp.id, solver=solver,
                        steps=[SolveStep(type="modal", settings={"modes": modes})]))  # fmt: skip
    return run_study(p, study.id, tmp_path, tmp_path / "run", timeout_s=1800, on_event=on_event)


@palace
def test_a_closed_cavity_resonates_at_its_modes(tmp_path, solver):
    run = _cavity(tmp_path, solver, Feature(type="perfect_conductor", selection="x"))
    got = [s.value for s in run.results.steps]
    want = _closed_form(len(got))
    errors = [g / w - 1 for g, w in zip(got, want, strict=True)]
    print("palace: modes (GHz)", [f"{g / 1e9:.6f}" for g in got],
          "closed form", [f"{w / 1e9:.6f}" for w in want],
          "errors", [f"{e:+.4%}" for e in errors])  # fmt: skip
    assert len(got) == 6
    assert max(abs(e) for e in errors) < 2e-4
    first = run.results.steps[0].fields
    # TE101: E along y only, sin(pi x / a) sin(pi z / d); its peak at the centre
    e = first["electric_field"].values
    assert np.abs(e[:, 1]).max() > 20 * max(np.abs(e[:, 0]).max(), np.abs(e[:, 2]).max())
    coords = run.mesh.node_coords(first["electric_field"].ids)
    shape = np.sin(np.pi * coords[:, 0] / A) * np.sin(np.pi * coords[:, 2] / D)
    fit = np.dot(shape, e[:, 1]) / np.dot(shape, shape)
    residual = np.linalg.norm(e[:, 1] - fit * shape) / np.linalg.norm(e[:, 1])
    print(f"palace: TE101's E_y against its sine shape, {residual:.2e} of its norm")
    assert residual < 0.01
    assert first["quality_factor"].values[0, 0] > 1e8  # lossless walls


@palace
def test_progress_follows_the_eigen_solve(tmp_path, solver):
    """ADR 0054 on Palace: the cavity's eigen solve as it runs, SLEPc's iterations
    against Eigenmode.Tol, one converged solve, ND's unknowns and its memory."""
    from puzzle import progress

    seen = []
    _cavity(tmp_path, solver, Feature(type="perfect_conductor", selection="x"),
            on_event=seen.append)  # fmt: skip
    steps = [e for e in seen if isinstance(e, progress.Step)]
    assert steps and steps[0].type == "modal"
    its = [e for e in seen if isinstance(e, progress.Iteration)]
    assert its and all("eigen error" in i.residuals for i in its)
    assert [c.iterations for c in seen if isinstance(c, progress.Converged)] == [len(its)]
    s = progress.state(seen)
    assert s.equations and s.memory_mb and not s.failed


@palace
def test_copper_walls_give_the_quality_factor_of_their_surface_resistance(tmp_path, solver):
    wall = Feature(type="surface_impedance", selection="x",
                   values={"sigma": Quantity(value=COPPER, unit="S/m")})  # fmt: skip
    run = _cavity(tmp_path, solver, wall, modes=2)
    first = run.results.steps[0]
    f = first.value
    omega, k, eta = 2 * np.pi * f, 2 * np.pi * f / C0, MU0 * C0
    rs = np.sqrt(omega * MU0 / (2 * COPPER))
    q = ((k * A * D) ** 3 * B * eta / (2 * np.pi**2 * rs)
         / (2 * A**3 * B + 2 * B * D**3 + A**3 * D + A * D**3))  # fmt: skip
    got = first.fields["quality_factor"].values[0, 0]
    print(f"palace: TE101 at {f / 1e9:.6f} GHz, Q {got:.1f}, Pozar {q:.1f}, {got / q - 1:+.3%}")
    assert got == pytest.approx(q, rel=1e-3)
