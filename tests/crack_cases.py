"""Cracked plates and blocks for the crack benchmarks (ADR 0111): a single-edge crack
against Tada's K_I, an inclined centre crack against σ√(πa) cos²β and sin β cos β, and
a penny crack (half of it, cut by a symmetry plane) against Sneddon's 2σ√(a/π)."""

from __future__ import annotations

import math

import numpy as np
from conftest_geometry import bar_project

from puzzle.geometry import gmsh_session, import_step
from puzzle.model import NamedSelection, Quantity, SolveStep, Study
from puzzle.model.schema import Crack, Feature, Physics

SIGMA = 1.0e6  # Pa, the remote tension


def _box(path, low, high):
    import gmsh

    with gmsh_session("crack-box"):
        gmsh.model.occ.addBox(*low, *(h - lo for h, lo in zip(high, low, strict=True)))
        gmsh.model.occ.synchronize()
        gmsh.write(str(path))
    return path


def _project(tmp_path, low, high, faces, vertices, features, crack, solver, size, order=2):
    step = _box(tmp_path / "block.step", low, high)
    model = import_step(step)

    def where(test, dim):
        return [e.name for e in model.of_dim(dim) if test(np.asarray(e.center))]

    physics = Physics(type="solid_mechanics", features=features,
                      settings={"temperature_dependent_materials": False})  # fmt: skip
    project, comp = bar_project(step, [physics], size * 1e3, element_order=order)
    geo = project.objects[comp.parts[0].geometry]
    geo.selections = [s for s in geo.selections if s.entity == "body"]
    for name, test in faces.items():
        members = where(test, 2)
        assert members, name
        geo.selections.append(NamedSelection(name=name, entity="face", members=members))
    for name, test in vertices.items():
        members = where(test, 0)
        assert len(members) == 1, (name, members)
        geo.selections.append(NamedSelection(name=name, entity="vertex", members=members))
    comp.cracks = [crack]
    study = project.add(Study(name="Crack", component=comp.id, solver=solver,
                              steps=[SolveStep(type="stationary")]))  # fmt: skip
    return project, comp, study


def _front(front):
    return None if front is None else Quantity(value=front, unit="m")


def _held(selection, axis):
    return Feature(type="displacement", selection=selection,
                   values={axis: Quantity(value=0.0, unit="m")})  # fmt: skip


def _pulled(selection):
    return Feature(type="pressure", selection=selection,
                   values={"p": Quantity(value=-SIGMA, unit="Pa")})  # fmt: skip


def edge_crack(tmp_path, solver="code_aster", a=0.03, width=0.1, thickness=0.01,
               front=None, coarse=0.025, order=2):  # fmt: skip
    """A plate W wide, 6W tall and B thick in plane strain (both large faces held along z),
    pulled at σ on its ends, with an edge crack a deep across its thickness at mid-height,
    from the face x = 0."""
    W, H, B = width, 3 * width, thickness
    tol = 1e-6
    crack = Crack(name="Edge", part="Bar", shape="rectangle", centre=(0.0, 0.0, B / 2),
                  normal=(0.0, 1.0, 0.0), axis=(1.0, 0.0, 0.0),
                  length=Quantity(value=2 * a, unit="m"), width=Quantity(value=2 * B, unit="m"),
                  front_size=_front(front))  # fmt: skip
    features = [_held("Bar/Bottom", "y"), _held("Bar/Corner", "x"), _pulled("Bar/Top"),
                _held("Bar/Front", "z"), _held("Bar/Back", "z")]  # fmt: skip
    return _project(
        tmp_path, (0, -H, 0), (W, H, B),
        {"Top": lambda c: abs(c[1] - H) < tol, "Bottom": lambda c: abs(c[1] + H) < tol,
         "Front": lambda c: abs(c[2]) < tol, "Back": lambda c: abs(c[2] - B) < tol},
        {"Corner": lambda c: np.linalg.norm(c - [W, -H, 0]) < tol},
        features, crack, solver, coarse, order)  # fmt: skip


def inclined_crack(tmp_path, solver="code_aster", a=0.02, beta=30.0, width=0.2,
                   thickness=0.01, front=None, coarse=0.04):  # fmt: skip
    """A plate 2W wide, 4W tall and B thick in plane strain, pulled at σ along y, with a
    centre crack 2a long through its thickness at β to x: two fronts, mixed mode."""
    W, H, B = width, 2 * width, thickness
    t = math.radians(beta)
    tol = 1e-6
    crack = Crack(name="Inclined", part="Bar", shape="rectangle", centre=(0.0, 0.0, B / 2),
                  normal=(-math.sin(t), math.cos(t), 0.0), axis=(math.cos(t), math.sin(t), 0.0),
                  length=Quantity(value=2 * a, unit="m"), width=Quantity(value=2 * B, unit="m"),
                  front_size=_front(front))  # fmt: skip
    features = [_held("Bar/Bottom", "y"), _held("Bar/Corner", "x"), _pulled("Bar/Top"),
                _held("Bar/Front", "z"), _held("Bar/Back", "z")]  # fmt: skip
    return _project(
        tmp_path, (-W, -H, 0), (W, H, B),
        {"Top": lambda c: abs(c[1] - H) < tol, "Bottom": lambda c: abs(c[1] + H) < tol,
         "Front": lambda c: abs(c[2]) < tol, "Back": lambda c: abs(c[2] - B) < tol},
        {"Corner": lambda c: np.linalg.norm(c - [W, -H, 0]) < tol},
        features, crack, solver, coarse, 2)  # fmt: skip


def half_penny(tmp_path, solver="code_aster", a=0.01, front=None, coarse=None):
    """Half of a penny crack of radius a in a block 16a on a side, cut by a symmetry plane
    x = 0 (held along x), pulled at σ along z on both ends (free to contract):
    K_I = 2σ√(a/π) all round (Sneddon)."""
    L = 8 * a
    tol = 1e-6
    crack = Crack(name="Penny", part="Bar", shape="ellipse", centre=(0.0, 0.0, 0.0),
                  normal=(0.0, 0.0, 1.0), axis=(1.0, 0.0, 0.0),
                  length=Quantity(value=2 * a, unit="m"), width=Quantity(value=2 * a, unit="m"),
                  front_size=_front(front))  # fmt: skip
    features = [Feature(type="symmetry", selection="Bar/Cut"), _held("Bar/Bottom", "z"),
                _held("Bar/Corner", "y"), _pulled("Bar/Top")]  # fmt: skip
    return _project(
        tmp_path, (0, -L, -L), (L, L, L),
        {"Top": lambda c: abs(c[2] - L) < tol, "Bottom": lambda c: abs(c[2] + L) < tol,
         "Cut": lambda c: abs(c[0]) < tol},
        {"Corner": lambda c: np.linalg.norm(c - [0, -L, -L]) < tol},
        features, crack, solver, coarse or L / 4, 2)  # fmt: skip


def tada(a, width):
    """Tada's single-edge crack in tension, K_I / σ√(πa) (within 0.5 % for any a/W)."""
    x = math.pi * a / (2 * width)
    return (
        math.sqrt(math.tan(x) / x)
        * (0.752 + 2.02 * a / width + 0.37 * (1 - math.sin(x)) ** 3)
        / math.cos(x)
    )
