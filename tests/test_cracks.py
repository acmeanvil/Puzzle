"""Cracks (ADR 0111): the schema, the mesher's open lips and fronts, and what is refused."""

from __future__ import annotations

import numpy as np
import pytest
from crack_cases import edge_crack, half_penny

from puzzle.adapters.calculix import CalculixAdapter
from puzzle.adapters.code_aster import CodeAsterAdapter
from puzzle.adapters.common import InputError
from puzzle.errors import PuzzleError
from puzzle.mesh.generate import generate_mesh
from puzzle.model import Quantity
from puzzle.model.schema import Crack, MeshRecipe
from puzzle.project.graph import _own


def _crack(**kw):
    values = dict(name="C", part="Bar", shape="rectangle", centre=(0, 0, 0), normal=(0, 1, 0),
                  axis=(1, 0, 0), length=Quantity(value=0.02, unit="m"),
                  width=Quantity(value=0.02, unit="m"))  # fmt: skip
    return Crack(**{**values, **kw})


def test_a_crack_needs_a_normal_and_an_axis_in_its_plane():
    with pytest.raises(ValueError, match="normal is zero"):
        _crack(normal=(0, 0, 0))
    with pytest.raises(ValueError, match="in its plane"):
        _crack(axis=(0, 2, 0))
    centre, e1, e2, n = _crack(axis=(1, 0.5, 0)).frame()  # the axis is made square to n
    assert np.allclose(n, [0, 1, 0]) and np.allclose(e1, [1, 0, 0]) and np.allclose(e2, [0, 0, -1])
    assert _crack().group("front1") == "Bar/C~front1"


def test_a_component_without_cracks_keeps_its_hash(tmp_path):
    _project, comp, _study = edge_crack(tmp_path)
    assert _own(comp)["cracks"]
    assert "cracks" not in _own(comp.model_copy(update={"cracks": []}))


def test_the_mesh_opens_the_lips_and_names_the_front(tmp_path):
    project, comp, study = edge_crack(tmp_path, coarse=0.04)
    mesh = generate_mesh(project, comp.id, tmp_path, tmp_path / "mesh").mesh
    lower, upper = mesh.groups["Bar/Edge~lower"], mesh.groups["Bar/Edge~upper"]
    front = mesh.groups["Bar/Edge~front1"]
    assert "Bar/Edge~front2" not in mesh.groups  # one front: the crack runs from x = 0
    # Each lip its own nodes but at the same places, the front's nodes shared
    assert not set(lower.node_ids) & set(upper.node_ids) - set(front.node_ids)
    where = lambda g: {tuple(np.round(p, 9)) for p in mesh.node_coords(g.node_ids)}  # noqa: E731
    assert where(lower) == where(upper)
    assert set(front.node_ids) <= set(lower.node_ids) & set(upper.node_ids)
    # The front along z at x = a, y = 0
    xyz = mesh.node_coords(front.node_ids)
    assert np.allclose(xyz[:, :2], [0.03, 0.0], atol=1e-9)


def test_what_cracks_refuse(tmp_path):
    project, comp, study = edge_crack(tmp_path, coarse=0.04)
    recipe = project.get(comp.mesh, MeshRecipe)
    recipe.mesher = "netgen"
    with pytest.raises(PuzzleError, match="Gmsh"):
        generate_mesh(project, comp.id, tmp_path, tmp_path / "m1")
    recipe.mesher = "gmsh"
    comp.cracks[0] = comp.cracks[0].model_copy(update={"centre": (1.0, 0.0, 0.005)})
    with pytest.raises(PuzzleError, match="outside"):
        generate_mesh(project, comp.id, tmp_path, tmp_path / "m2")
    # A rectangle wholly inside: its front closes on itself
    comp.cracks[0] = comp.cracks[0].model_copy(update={
        "centre": (0.05, 0.0, 0.005), "width": Quantity(value=0.004, unit="m")})  # fmt: skip
    with pytest.raises(PuzzleError, match="closes on itself"):
        generate_mesh(project, comp.id, tmp_path, tmp_path / "m3")
    # A rectangle from one face, inside on three sides: corners on its front
    comp.cracks[0] = comp.cracks[0].model_copy(update={"centre": (0.0, 0.0, 0.005)})
    with pytest.raises(PuzzleError, match="turns"):
        generate_mesh(project, comp.id, tmp_path, tmp_path / "m4")


def test_solvers_that_read_no_crack_say_so(tmp_path):
    project, comp, study = edge_crack(tmp_path, coarse=0.04)
    assert any("Code_Aster does" in p for p in CalculixAdapter().check(project, study))
    assert not any("crack" in p for p in CodeAsterAdapter().check(project, study))


def test_code_aster_needs_second_order_elements(tmp_path):
    project, comp, study = edge_crack(tmp_path, coarse=0.04, order=1)
    mesh = generate_mesh(project, comp.id, tmp_path, tmp_path / "mesh").mesh
    with pytest.raises(InputError, match="second-order"):
        CodeAsterAdapter().write_input(project, study, mesh, tmp_path / "w")


def test_code_aster_writes_each_front_and_two_rings(tmp_path):
    project, comp, study = half_penny(tmp_path, a=0.01, coarse=0.04)
    mesh = generate_mesh(project, comp.id, tmp_path, tmp_path / "mesh").mesh
    work = tmp_path / "w"
    CodeAsterAdapter().write_input(project, study, mesh, work)
    comm = (work / "job.comm").read_text(encoding="utf-8")
    assert comm.count("DEFI_FOND_FISS") == 1 and comm.count("CALC_G") == 2
    assert "NOEUD_QUART" in comm


def test_agents_add_replace_and_remove_a_crack(tmp_path):
    import asyncio

    from conftest_geometry import bar_project, write_bar_step

    from puzzle.agent.mcp import build_server
    from puzzle.commands import Session
    from puzzle.model.schema import Physics
    from puzzle.project import load_project, save_project

    project, comp = bar_project(write_bar_step(tmp_path / "bar.step"),
                                [Physics(type="solid_mechanics")], 10.0)  # fmt: skip
    root = tmp_path / "p"
    save_project(project, root)
    (root / "bar.step").write_bytes((tmp_path / "bar.step").read_bytes())
    Session(root).submit({"command": "set_autonomy", "level": "act_in_budget"})
    server = build_server(root, "test")

    def call(**args):
        return asyncio.run(server.call_tool("crack_add", {"component": "Bar", **args}))

    edge = dict(part="Bar", name="Edge", centre=[0.1, 0, 0.005], normal=[1, 0, 0],
                axis=[0, 1, 0], length_m=0.004, width_m=0.02)  # fmt: skip
    assert not call(**edge).is_error
    assert not call(**{**edge, "length_m": 0.006}).is_error  # the same name replaces it
    cracks = load_project(root).objects[comp.id].cracks
    assert [(c.name, c.length.to_si()) for c in cracks] == [("Edge", 0.006)]
    with pytest.raises(Exception, match="no part 'Nothing'"):
        call(**{**edge, "part": "Nothing"})
    with pytest.raises(Exception, match="normal is zero"):
        call(**{**edge, "normal": [0, 0, 0]})
    assert not call(name="Edge", part="Bar", remove=True).is_error
    assert load_project(root).objects[comp.id].cracks == []
