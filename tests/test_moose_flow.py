"""MOOSE's Navier-Stokes input as written (ADR 0111, `adapters/moose/flow.py`), without
the solver: the solved checks are tests/integration/test_channel_flow.py,
test_heated_channel.py and test_cfd_shootout.py."""

import importlib.util
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from puzzle.adapters.common import InputError
from puzzle.adapters.moose import flow, inputfile
from puzzle.mesh.generate import generate_mesh
from puzzle.model import Component, Feature, Quantity, Study

BENCHMARK = Path(__file__).parents[1] / "benchmarks" / "channel_flow"


@pytest.fixture(scope="module")
def channel(tmp_path_factory):
    """The channel benchmark at 2 mm cells: its project, component and mesh."""
    root = tmp_path_factory.mktemp("channel")
    spec = importlib.util.spec_from_file_location("channel_build", BENCHMARK / "build.py")
    build = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(build)
    p = build.build(root, mesh_size_mm=2.0)
    comp = p.of_type(Component)[0]
    return root, p, comp, generate_mesh(p, comp.id, root, root / "mesh").mesh


def _feature(comp, kind):
    return next(f for f in comp.physics[0].features if f.type == kind)


def test_each_inlet_points_into_the_fluid(channel):
    _root, _p, comp, mesh = channel
    outer = flow.outer_faces(mesh)
    inlet = _feature(comp, "velocity_inlet")
    np.testing.assert_allclose(flow.inward_normal(mesh, inlet, outer), [1, 0, 0], atol=1e-12)
    outlet = _feature(comp, "pressure_outlet")
    np.testing.assert_allclose(flow.inward_normal(mesh, outlet, outer), [-1, 0, 0], atol=1e-12)


def test_faces_left_without_a_condition_are_refused(channel):
    _root, _p, comp, mesh = channel
    outer = flow.outer_faces(mesh)
    given = [f for f in comp.physics[0].features if f.type != "symmetry"]
    with pytest.raises(InputError, match="lie in no selection"):
        flow.check_mesh(mesh, given, outer)
    flow.check_mesh(mesh, comp.physics[0].features, outer)


def test_the_input_holds_the_inlet_velocity_and_the_boundaries(channel, tmp_path):
    root, p, comp, mesh = channel
    study = p.of_type(Study)[0]
    inputfile.write(p, study, mesh, tmp_path, study.steps[0])
    text = (tmp_path / "job.i").read_text(encoding="utf-8")
    assert "momentum_inlet_types = 'fixed-velocity'" in text
    assert "momentum_inlet_functors = '0.001 0 0'" in text
    assert "momentum_wall_types = 'noslip symmetry'" in text
    assert "momentum_outlet_types = 'fixed-pressure'" in text
    assert "FluidHeatTransfer" not in text


def test_k_epsilon_is_written_for_simple(channel, tmp_path):
    """k-epsilon on the segregated path: the inlet's k and epsilon from its intensity
    and hydraulic diameter, wall functions on the no-slip walls, SIMPLE's iterations."""
    root, p, comp, mesh = channel
    study = p.of_type(Study)[0]
    comp.physics[0].settings["turbulence_model"] = "k-epsilon"
    try:
        inputfile.write(p, study, mesh, tmp_path, study.steps[0])
    finally:
        comp.physics[0].settings.pop("turbulence_model")
    text = (tmp_path / "job.i").read_text(encoding="utf-8")
    inlet = _feature(comp, "velocity_inlet")
    from puzzle.adapters.common import hydraulic_diameter

    k = 1.5 * (inlet.values["U"].to_si() * 0.05) ** 2
    eps = 0.09**0.75 * k**1.5 / (0.07 * hydraulic_diameter(mesh.groups[inlet.selection], mesh))
    assert "[TurbulenceSegregated]" in text and "type = SIMPLE" in text
    assert f"initial_tke = {k:.12g}" in text and f"initial_tked = {eps:.12g}" in text
    assert "wall_treatment_eps = eq_newton" in text
    assert "momentum_wall_types = 'noslip symmetry'" in text
    assert "type = LinearFVAdvectionDiffusionOutflowBC" in text


def test_sst_tolerances_and_second_order_meshes_are_refused(channel, tmp_path):
    root, p, comp, mesh = channel
    study = p.of_type(Study)[0]
    comp.physics[0].settings["turbulence_model"] = "k-omega-SST"
    try:
        with pytest.raises(InputError, match="is k-epsilon, not k-omega-SST"):
            inputfile.write(p, study, mesh, tmp_path, study.steps[0])
        comp.physics[0].settings["turbulence_model"] = "k-epsilon"
        study.steps[0].settings["tolerance"] = 1e-6
        with pytest.raises(InputError, match="SIMPLE, which takes no tolerance"):
            inputfile.write(p, study, mesh, tmp_path, study.steps[0])
    finally:
        comp.physics[0].settings.pop("turbulence_model")
        study.steps[0].settings.pop("tolerance", None)
    raised = [replace(b, element="hex20") if b.dim == 3 else b for b in mesh.blocks]
    with pytest.raises(InputError, match="first-order mesh"):
        flow.outer_faces(replace(mesh, blocks=raised))


def test_a_curved_inlet_is_refused(channel):
    """A velocity is written as one vector: an inlet whose faces turn is refused."""
    _root, _p, comp, mesh = channel
    outer = flow.outer_faces(mesh)
    # the inlet and a wall face as one inlet: two directions
    both = Feature(type="velocity_inlet", selection="Channel/Walls",
                   values={"U": Quantity(value=1, unit="m/s")})  # fmt: skip
    with pytest.raises(InputError, match="is curved"):
        flow.inward_normal(mesh, both, outer)
