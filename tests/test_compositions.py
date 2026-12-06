"""Material compositions (ADR 0112 decision 3): the schema's checks, the library's entries,
the store's round trip, project hashes kept, what radiation transport needs, the builder."""

from __future__ import annotations

import os

import pytest

from puzzle.materials import library_entry, library_material, material_from_entry
from puzzle.materials.registry import COMPOSITION, label, missing, needs_for
from puzzle.materials.store import entry_of
from puzzle.model.elements import parse
from puzzle.model.schema import Composition, Material, Quantity
from puzzle.project.graph import _own

WITH = ["structural_steel", "stainless_steel_304", "duplex_2205", "lean_duplex_2101",
        "aluminium_6061_t6", "titanium_ti6al4v", "copper", "air", "water", "helium",
        "nitrogen", "carbon_dioxide", "argon", "neon", "hydrogen", "sea_water", "ptfe"]  # fmt: skip


@pytest.mark.parametrize(("name", "want"), [("Fe", ("Fe", None, 0)), ("Fe56", ("Fe", 56, 0)),
                                            ("U235", ("U", 235, 0)),
                                            ("Am242_m1", ("Am", 242, 1))])  # fmt: skip
def test_element_and_nuclide_names(name, want):
    assert parse(name) == want


@pytest.mark.parametrize("bad", ["Xx", "fe", "Fe-56", "Fe_m1", "U2", "56Fe", ""])
def test_names_refused(bad):
    with pytest.raises(ValueError):
        parse(bad)


def test_a_composition_checks_itself():
    c = Composition(fractions={"Fe": 70, "Cr": 20, "Ni": 10})
    assert c.basis == "weight" and c.normalised() == pytest.approx(
        {"Fe": 0.7, "Cr": 0.2, "Ni": 0.1}
    )
    with pytest.raises(ValueError, match="neither an element"):
        Composition(fractions={"Steel": 1})
    with pytest.raises(ValueError, match="above zero"):
        Composition(fractions={"Fe": 1, "C": 0})
    with pytest.raises(ValueError):
        Composition(fractions={})
    with pytest.raises(ValueError, match="uranium"):
        Composition(fractions={"Fe": 1}, enrichment=4.95)
    uo2 = Composition(basis="atom", fractions={"U": 1, "O": 2}, enrichment=4.95)
    assert uo2.enrichment == 4.95


@pytest.mark.parametrize("key", WITH)
def test_library_compositions_are_complete_and_sourced(key):
    m = library_material(key)
    c = m.composition
    assert c is not None and c.source, key
    if c.basis == "weight" and len(c.fractions) > 2:  # alloys, air, sea water: percentages
        assert sum(c.fractions.values()) == pytest.approx(100, abs=1e-3), key
    assert "density" in m.properties and missing(m, needs_for("radiation_transport", set())) == []


def test_a_variant_inherits_its_familys_composition():
    impact = library_material("structural_steel_impact")
    assert impact.composition == library_material("structural_steel").composition


def test_radiation_transport_needs_density_and_a_composition():
    assert needs_for("radiation_transport", {"stationary"}) == {"density", COMPOSITION}
    bare = Material(name="x", properties={"density": Quantity(value=7850, unit="kg/m^3")})
    assert missing(bare, needs_for("radiation_transport", set())) == [COMPOSITION]
    assert label(COMPOSITION) == "Composition"
    # other physics are unchanged
    assert COMPOSITION not in needs_for("solid_mechanics", {"modal"})


def test_store_round_trip_keeps_the_composition():
    m = library_material("stainless_steel_304")
    again = material_from_entry({**library_entry("stainless_steel_304"), **entry_of(m)})
    assert again.composition == m.composition
    plain = Material(name="plain")
    assert "composition" not in entry_of(plain)


def test_a_material_without_one_hashes_as_before():
    """No composition: the hashed data has no such key, so no study goes stale."""
    m = Material(name="m", properties={"density": Quantity(value=1.0, unit="kg/m^3")})
    assert "composition" not in _own(m)
    m2 = m.model_copy(update={"composition": Composition(fractions={"Fe": 1})})
    assert _own(m2)["composition"]["fractions"] == {"Fe": 1.0}


def test_the_builder_edits_a_composition():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    from puzzle.gui.material_builder import MaterialEditor

    _app = QApplication.instance() or QApplication([])
    form = MaterialEditor(lambda: None)
    form.load(library_material("stainless_steel_304"))
    assert "Cr 19" in form.comp_text.toPlainText()
    form.comp_text.setPlainText("U 88.15\nO 11.85")
    form.comp_enrichment.setText("4.95")
    form.comp_source.setText("UO2, by weight")
    c = form.material().composition
    assert c.fractions == {"U": 88.15, "O": 11.85} and c.enrichment == 4.95
    form.comp_text.setPlainText("Steel 1")
    with pytest.raises(ValueError, match="Composition"):
        form.material()
    form.comp_text.setPlainText("")
    assert form.material().composition is None
