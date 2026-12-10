"""Fluid–structure interaction and flow in time in MOOSE's input (ADR 0111: `fsi.py`),
without the solver: the solved checks are tests/integration/test_fsi.py."""

import pytest
from fsi_piston import piston, q

from puzzle.adapters.common import InputError
from puzzle.materials.registry import applies, is_fluid
from puzzle.model import Component, Feature, SolveStep, Study
from puzzle.model.schema import Material


def _written(where, change=lambda p, comp: None, step=None):
    from puzzle.adapters.moose import inputfile
    from puzzle.mesh.generate import generate_mesh

    step = step or SolveStep(type="transient", settings={
        "time_step": q(1, "ms"), "end_time": q(2, "ms")})  # fmt: skip
    p, _study = piston(where, step)
    comp = p.of_type(Component)[0]
    change(p, comp)
    study = p.of_type(Study)[0]
    mesh = generate_mesh(p, comp.id, where, where / "mesh").mesh
    inputfile.write(p, study, mesh, where / "run", study.steps[0])
    return (where / "run" / "job.i").read_text(encoding="utf-8")


def test_fluid_bodies_are_told_by_their_material():
    water = Material(name="w", info={"type": "Fluid"})
    oil = Material(name="o", properties={"dynamic_viscosity": q(1, "Pa*s")})
    steel = Material(name="s", properties={"youngs_modulus": q(200, "GPa")})
    assert is_fluid(water) and is_fluid(oil) and not is_fluid(steel)
    from types import SimpleNamespace

    fsi = SimpleNamespace(couplings=["fluid_structure_interaction"])
    plain = SimpleNamespace(couplings=[])
    assert applies("fluid_flow", water, fsi) and not applies("fluid_flow", steel, fsi)
    assert applies("solid_mechanics", steel, fsi) and not applies("solid_mechanics", water, fsi)
    assert applies("solid_mechanics", water, plain)  # every body, without the coupling


def test_each_body_needs_only_its_own_physics_properties(tmp_path):
    p, _study = piston(tmp_path, SolveStep(type="transient", settings={
        "time_step": q(1, "ms"), "end_time": q(2, "ms")}))  # fmt: skip
    assert not [x for x in p.problems() if x.code == "incomplete_material"]
    p.of_type(Component)[0].couplings = []  # each physics on every body again
    lacking = {(x.details["material"], x.details["physics"])
               for x in p.problems() if x.code == "incomplete_material"}  # fmt: skip
    assert ("Liquid", "solid_mechanics") in lacking and ("Soft bar", "fluid_flow") in lacking


def test_the_coupled_input(tmp_path):
    """One system: the fluid on its moving mesh, the structure's velocity a variable, the
    interface a penalty; the fluid's mesh held on its outer faces off the structure."""
    text = _written(tmp_path / "a")
    assert "type = SideSetsBetweenSubdomainsGenerator" in text
    assert "new_boundary = fsi_interface" in text
    assert "type = ADPenaltyVelocityContinuity" in text and "NewmarkBeta" not in text
    assert "type = ParsedGenerateNodeset" in text and "excluded_subdomains" in text
    assert "type = INSADMomentumMeshAdvection" in text
    assert "type = ADScaledCoupledTimeDerivative" in text  # rho dv/dt
    assert "family = LAGRANGE_VEC" in text and "use_displaced_mesh = true" in text
    assert "type = ADVectorFunctionNeumannBC" in text  # the outlet's -p n
    assert "SolidMechanics" not in text
    steady = _written(tmp_path / "b", step=SolveStep(type="stationary"))
    assert "INSADMomentumTimeDerivative" not in steady and "MeshAdvection" not in steady
    assert "ADScaledCoupledTimeDerivative" not in steady and "type = Steady" in steady


def test_what_it_refuses(tmp_path):
    def contact(p, comp):
        from puzzle.model.schema import Contact

        comp.contacts = [Contact(name="c", type="frictionless", source="Piston/BarY",
                                 target="Piston/LiquidY")]  # fmt: skip

    def tetrahedra10(p, comp):
        from puzzle.model import MeshRecipe

        p.of_type(MeshRecipe)[0].element_order = 2

    def solid_on_fluid(p, comp):
        comp.physics[0].features.append(Feature(type="fixed", selection="Piston/Outlet"))

    def bare_face(p, comp):
        comp.physics[1].features = comp.physics[1].features[:2]

    def all_solid(p, comp):
        for m in p.of_type(Material):
            m.info, m.properties["youngs_modulus"] = {}, q(1, "MPa")

    for k, (change, words) in enumerate([
        (contact, "takes no contacts"),
        (tetrahedra10, "first-order mesh"),
        (solid_on_fluid, "structure's faces"),
        (bare_face, "every boundary face"),
        (all_solid, "a fluid body"),
    ]):  # fmt: skip
        with pytest.raises(InputError, match=words):
            _written(tmp_path / f"r{k}", change)
    with pytest.raises(InputError, match="backward Euler or BDF2"):
        _written(tmp_path / "cn", step=SolveStep(type="transient", settings={
            "time_step": q(1, "ms"), "end_time": q(2, "ms"),
            "time_scheme": "crank_nicolson"}))  # fmt: skip
    with pytest.raises(InputError, match="not solved in a modal step"):
        _written(tmp_path / "modal", step=SolveStep(type="modal"))
