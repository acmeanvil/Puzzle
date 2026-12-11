"""Radiation transport in the model (ADR 0112 step 2, decisions 1, 2 and 5): the physics and
its features, the eigenvalue step, a study's nuclear data, and hashes kept for studies
that don't use them."""

from __future__ import annotations

import uuid

import pytest

from puzzle.model.catalog import (
    CATALOG,
    OUTPUTS,
    SPECTRA,
    STEP_DEFAULTS,
    STEP_TYPES,
    VALUE_CHOICES,
    spec,
)
from puzzle.model.schema import NuclearDataChoice, Physics, SolveStep, Study
from puzzle.project.graph import _own


def test_the_physics_and_its_features():
    types = {f.type for f in CATALOG["radiation_transport"]}
    assert types == {"point_source", "volume_source", "plasma_source", "vacuum_boundary",
                     "reflective_boundary", "dosimetry_reaction",
                     "transport_temperature"}  # fmt: skip
    point = spec("radiation_transport", "point_source")
    assert (
        point.entity == "vertex" and spec("radiation_transport", "volume_source").entity == "body"
    )
    f = point.feature("source")
    assert f.values["E"].to_si() == pytest.approx(14.1e6 * 1.602176634e-19)
    assert f.values["strength"].unit == "1/s" and f.values["spectrum"].value == 1.0  # D-T
    words = dict(VALUE_CHOICES[("point_source", "spectrum")])
    assert [words[w] for w in words] == [float(n) for n in SPECTRA]
    assert "nuclear_heating" in OUTPUTS["radiation_transport"]


def test_physics_and_steps_validate():
    vacuum = spec("radiation_transport", "vacuum_boundary").feature("outside")
    p = Physics(type="radiation_transport", features=[vacuum])
    assert p.features[0].type == "vacuum_boundary"
    assert "eigenvalue" in STEP_TYPES and STEP_DEFAULTS["eigenvalue"] == {"power": 0.0}
    step = SolveStep(type="eigenvalue", settings=dict(STEP_DEFAULTS["eigenvalue"]))
    assert step.solves("radiation_transport")


def test_a_studys_nuclear_data_and_its_hash():
    plain = Study(name="s", component=uuid.uuid4(), solver="openmc")
    assert plain.nuclear_data is None and "nuclear_data" not in _own(plain)  # hashes as before
    chosen = plain.model_copy(
        update={"nuclear_data": NuclearDataChoice(library="fendl-3.2c", fill="tendl-2025")}
    )
    assert _own(chosen)["nuclear_data"] == {"library": "fendl-3.2c", "fill": "tendl-2025"}
    with pytest.raises(ValueError):
        NuclearDataChoice(library="fendl-3.2c", path="/data")  # a library by name, never a path
