"""Porous flow in the model and MOOSE's input (ADR 0111), without the solver: the solved
checks are tests/integration/test_porous_flow.py."""

import pytest

from puzzle.adapters.common import InputError
from puzzle.adapters.moose import porous
from puzzle.materials.registry import BY_KEY, needs_for
from puzzle.model import Physics, Quantity
from puzzle.model.catalog import CATALOG, OUTPUTS, PHYSICS_DEFAULTS


def test_the_physics_its_features_and_properties():
    assert {f.type for f in CATALOG["porous_flow"]} == porous.FEATURES
    assert OUTPUTS["porous_flow"] == ["pore_pressure", "darcy_velocity"]
    assert BY_KEY["permeability"].unit == "m^2"
    assert needs_for("porous_flow", {"stationary"}) == {"permeability"}
    assert needs_for("porous_flow", {"transient"}) == {"permeability", "porosity"}
    Physics(type="porous_flow")  # the schema takes it


def test_the_fluid_defaults_to_water_and_settings_override_it():
    defaults = porous.settings(Physics(type="porous_flow"))
    assert defaults == {k: v for k, (v, _u) in PHYSICS_DEFAULTS["porous_flow"].items()}
    oil = Physics(type="porous_flow", settings={"fluid_viscosity": Quantity(value=50, unit="cP")})
    assert porous.settings(oil)["fluid_viscosity"] == pytest.approx(0.05)
    with pytest.raises(InputError, match="positive"):
        none = {"fluid_bulk_modulus": Quantity(value=0, unit="Pa")}
        porous.settings(Physics(type="porous_flow", settings=none))


def _written(tmp_path, properties, step_type="stationary"):
    """The column's input with the sandstone's properties replaced."""
    from porous_column import column

    from puzzle.adapters.moose import inputfile
    from puzzle.mesh.generate import generate_mesh
    from puzzle.model import Component, Feature, SolveStep, Study
    from puzzle.model.schema import Material

    p, _study = column(tmp_path, [
        Feature(type="fluid_flux", selection="Column/Inlet",
                values={"q": Quantity(value=1e-5, unit="m/s")}),
        Feature(type="pore_pressure", selection="Column/Outlet")])  # fmt: skip
    rock = p.of_type(Material)[0]
    rock.properties = {k: Quantity(value=v) if not isinstance(v, Quantity) else v
                       for k, v in properties.items()}  # fmt: skip
    comp = p.of_type(Component)[0]
    study = p.of_type(Study)[0]
    times = {"time_step": Quantity(value=1, unit="s"), "end_time": Quantity(value=2, unit="s")}
    study.steps = [SolveStep(type=step_type, settings={} if step_type == "stationary" else times)]
    mesh = generate_mesh(p, comp.id, tmp_path, tmp_path / "mesh").mesh
    inputfile.write(p, study, mesh, tmp_path / "run", study.steps[0])
    return (tmp_path / "run" / "job.i").read_text(encoding="utf-8")


def test_the_input_and_what_it_refuses(tmp_path):
    k = Quantity(value=1e-12, unit="m^2")
    text = _written(tmp_path / "a", {"permeability": k})
    assert "coupling_type = Hydro" in text and "simulation_type = steady" in text
    assert "permeability = '1e-12 0 0  0 1e-12 0  0 0 1e-12'" in text
    assert "type = NeumannBC" in text and "gravity = '0 0 0'" in text
    with pytest.raises(InputError, match="missing permeability"):
        _written(tmp_path / "b", {"porosity": 0.2})
    with pytest.raises(InputError, match="missing porosity"):
        _written(tmp_path / "c", {"permeability": k}, "transient")
    with pytest.raises(InputError, match="Young's modulus"):  # alpha < 1: the skeleton's K
        _written(tmp_path / "d", {"permeability": k, "porosity": 0.2, "biot_coefficient": 0.8},
                 "transient")  # fmt: skip
    text = _written(tmp_path / "e", {"permeability": k, "porosity": 0.2, "biot_coefficient": 0.8,
                                     "youngs_modulus": Quantity(value=10, unit="GPa"),
                                     "poissons_ratio": 0.25}, "transient")  # fmt: skip
    assert "solid_bulk_compliance = 1.5e-10" in text  # 3 (1 - 2 nu) / E


def test_poroelasticity_written_and_refused(tmp_path):
    """Biot's coupling: PorousFlow's HydroMechanical action carries the skeleton's stress
    divergence, so MOOSE's SolidMechanics action is not written; one linear solve a
    step; one Biot coefficient; no body loads."""
    from porous_column import column

    from puzzle.adapters.moose import inputfile
    from puzzle.mesh.generate import generate_mesh
    from puzzle.model import Component, Feature, Physics, SolveStep, Study
    from puzzle.model.schema import Material

    def written(where, change=lambda p, comp: None):
        p, _study = column(where, [Feature(type="pore_pressure", selection="Column/Inlet")])
        rock = p.of_type(Material)[0]
        rock.properties.update({"youngs_modulus": Quantity(value=10, unit="MPa"),
                                "poissons_ratio": Quantity(value=0.25)})  # fmt: skip
        comp = p.of_type(Component)[0]
        comp.physics.append(Physics(type="solid_mechanics", features=[
            Feature(type="fixed", selection="Column/Outlet"),
            Feature(type="pressure", selection="Column/Inlet",
                    values={"p": Quantity(value=1, unit="kPa")})]))  # fmt: skip
        comp.couplings = ["poroelasticity"]
        change(p, comp)
        study = p.of_type(Study)[0]
        times = {"time_step": Quantity(value=1, unit="s"),
                 "end_time": Quantity(value=2, unit="s")}  # fmt: skip
        study.steps = [SolveStep(type="transient", settings=times)]
        mesh = generate_mesh(p, comp.id, where, where / "mesh").mesh
        inputfile.write(p, study, mesh, where / "run", study.steps[0])
        return (where / "run" / "job.i").read_text(encoding="utf-8")

    text = written(tmp_path / "a")
    assert "coupling_type = HydroMechanical" in text and "add_stress_aux = false" in text
    assert "SolidMechanics" not in text and "solve_type = LINEAR" in text
    assert "type = ComputeSmallStrain" in text and "rank_two_tensor = stress" in text
    with pytest.raises(InputError, match="alone, or with the structure"):
        written(tmp_path / "b", lambda p, comp: setattr(comp, "couplings", []))
    with pytest.raises(InputError, match="gravity"):
        written(tmp_path / "c", lambda p, comp: comp.physics[1].features.append(
            Feature(type="gravity", selection="Column/Rock",
                    values={"z": Quantity(value=-9.81, unit="m/s^2")})))  # fmt: skip
