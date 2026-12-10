"""A phase field in MOOSE's input (ADR 0111: `adapters/moose/phasefield.py`), without the
solver: the solved checks are tests/integration/test_phase_field.py."""

import pytest
from phase_field_cases import ENERGY, WIDTH, q, slab

from puzzle.adapters.common import InputError
from puzzle.adapters.moose import phasefield
from puzzle.model import Component, Feature, SolveStep, Study

STEP = {"time_step": q(1, "s"), "end_time": q(2, "s")}


def _written(where, change=lambda p, comp: None, step=None, model="allen_cahn"):
    from puzzle.adapters.moose import inputfile
    from puzzle.mesh.generate import generate_mesh

    step = step or SolveStep(type="transient", settings=dict(STEP))
    p, _study = slab(where, step, model=model, size=WIDTH / 2)
    comp = p.of_type(Component)[0]
    change(p, comp)
    study = p.of_type(Study)[0]
    mesh = generate_mesh(p, comp.id, where, where / "mesh").mesh
    inputfile.write(p, study, mesh, where / "run", study.steps[0])
    return (where / "run" / "job.i").read_text(encoding="utf-8")


def test_the_interface_gives_the_constants():
    """sigma = sqrt(2 kappa W)/6 and the tanh profile's width; L and M from the rates."""
    from types import SimpleNamespace

    ac = phasefield.settings(SimpleNamespace(settings={
        "interface_width": q(WIDTH, "m"), "interface_energy": q(ENERGY, "J/m^2"),
        "interface_mobility": q(1e-9, "m^4/(J*s)")}))  # fmt: skip
    assert (2 * ac["kappa"] * ac["W"]) ** 0.5 / 6 == pytest.approx(ENERGY)
    assert 2 * (2 * ac["kappa"] / ac["W"]) ** 0.5 == pytest.approx(WIDTH)
    assert ac["L"] * ac["kappa"] == pytest.approx(1e-9 * ENERGY)  # v = L kappa H
    ch = phasefield.settings(SimpleNamespace(settings={
        "phase_model": "cahn_hilliard", "diffusivity": q(1e-8, "m^2/s")}))  # fmt: skip
    assert ch["M"] * 2 * ch["W"] == pytest.approx(1e-8)
    with pytest.raises(InputError, match="model"):
        phasefield.settings(SimpleNamespace(settings={"phase_model": "elastic"}))


def test_the_input_for_each_model(tmp_path):
    ac = _written(tmp_path / "ac")
    assert "type = AllenCahn" in ac and "type = ACInterface" in ac
    assert "type = DerivativeParsedMaterial" in ac and "W*phase^2*(1-phase)^2" in ac
    assert ac.count("type = ConstantIC") == 2 and "type = TotalFreeEnergy" in ac
    assert "nl_abs_tol = 1e-12" not in ac  # a floor at this model's scale
    ch = _written(tmp_path / "ch", model="cahn_hilliard")
    assert "type = SplitCHParsed" in ch and "type = SplitCHWRes" in ch
    assert "type = CoupledTimeDerivative" in ch and "automatic_scaling = true" in ch
    noisy = _written(tmp_path / "noise", lambda p, comp: comp.physics[0].features[1]
                     .values.update(phi=q(0.5), noise=q(0.05)))  # fmt: skip
    assert "type = RandomIC" in noisy and "min = 0.45" in noisy and "max = 0.55" in noisy


def test_what_it_refuses(tmp_path):
    with pytest.raises(InputError, match="a transient step"):
        _written(tmp_path / "steady", step=SolveStep(type="stationary"))
    with pytest.raises(InputError, match="backward Euler or BDF2"):
        _written(tmp_path / "cn", step=SolveStep(type="transient", settings={
            **STEP, "time_scheme": "crank_nicolson"}))  # fmt: skip
    with pytest.raises(InputError, match="two initial phases"):
        _written(
            tmp_path / "twice",
            lambda p, comp: comp.physics[0].features.append(
                Feature(type="initial_phase", selection="Slab/Disc", values={"phi": q(0.5)})
            ),
        )
    with pytest.raises(InputError, match="positive"):
        _written(
            tmp_path / "w",
            lambda p, comp: comp.physics[0].settings.update(interface_width=q(0, "m")),
        )
    with pytest.raises(InputError, match="phase field alone"):
        from puzzle.model import Physics

        _written(
            tmp_path / "with", lambda p, comp: comp.physics.append(Physics(type="heat_transfer"))
        )
