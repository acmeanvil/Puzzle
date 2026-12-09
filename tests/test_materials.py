import json

import pytest

from puzzle.materials import (
    add_library_material,
    library_keys,
    library_material,
    library_paths,
    search_library,
    user_library_path,
)
from puzzle.model import Project, Quantity

# Bolting steels (ASTM bolt and stud specifications, SAE J429, ISO 898-1)
BOLTING = {
    "astm_a193_b7", "astm_a193_b16", "astm_a193_b8_cl1", "astm_a193_b8m_cl2", "astm_a320_l7",
    "astm_a307_a", "astm_a449", "astm_a354_bd", "astm_f3125_a325", "astm_f3125_a490",
    "sae_j429_grade_2", "sae_j429_grade_5", "sae_j429_grade_8", "iso_898_1_class_4_6",
    "iso_898_1_class_8_8", "iso_898_1_class_10_9", "iso_898_1_class_12_9",
    # from Lacewing Lab (Shigley Tables 8-9 to 8-11)
    "sae_j429_grade_1", "sae_j429_grade_2_large", "sae_j429_grade_4", "sae_j429_grade_5_large",
    "sae_j429_grade_5_2", "sae_j429_grade_7", "sae_j429_grade_8_2", "astm_f3125_a325_large",
    "astm_a354_bc", "iso_898_1_class_4_8", "iso_898_1_class_5_8", "iso_898_1_class_8_8_large",
    "iso_898_1_class_9_8",
    # from Lacewing Lab's bolt grades (Portland Bolt's ASTM summaries, ASME II-D)
    "astm_f3125_144", "astm_f1554_36", "astm_f1554_55", "astm_f1554_105", "astm_a193_b7m",
    "astm_a193_b8m_cl1", "astm_a193_b8_cl2", "astm_a320_l43", "astm_f593_group1_cw1",
    "astm_f593_group1_cw2", "astm_f593_group2_cw1", "astm_f593_group2_cw2",
}  # fmt: skip

GENERIC = {
    "structural_steel",
    "stainless_steel_304",
    "aluminium_6061_t6",
    "titanium_ti6al4v",
    "copper",
    "electrical_steel",
    "ptfe",
    "air",
    "water",
    "sea_water",
    "vacuum",  # ADR 0112 step 4: empty space for radiation transport
} | BOLTING
GASES = {  # molar mass, kg/mol
    "helium": 4.0026e-3,
    "nitrogen": 28.0134e-3,
    "carbon_dioxide": 44.0095e-3,
    "argon": 39.948e-3,
    "neon": 20.1797e-3,
    "hydrogen": 2.01588e-3,
}
GENERIC |= set(GASES)
# Filler metals (ADR 0078 step 2): AWS classifications' minimum strengths.
FILLERS = {"filler_e60xx": 413.7, "filler_e70xx": 482.6, "filler_e80xx": 551.6,
           "filler_er70s_6": 482.6, "filler_e71t_1": 482.6, "filler_e308l": 517.1,
           "filler_e309l": 517.1, "filler_e316l": 482.6, "filler_e2209": 689.5,
           "filler_er4043": 165.0, "filler_er5356": 240.0}  # fmt: skip
GENERIC |= set(FILLERS)
# Structural grades for member checks (ADR 0079 steps 3 and 5): (F_y, F_u) in MPa.
STRUCTURAL = {"astm_a992": (344.7, 448.2), "astm_a36": (248.2, 399.9),
              "astm_a572_gr50": (344.7, 448.2), "astm_a500_gr_c_rect": (344.7, 427.5),
              "astm_a500_gr_c_round": (317.2, 427.5), "astm_a53_gr_b": (241.3, 413.7),
              "duplex_2205": (450, 655), "lean_duplex_2101": (450, 650)}  # fmt: skip
GENERIC |= set(STRUCTURAL)
GENERIC.add("structural_steel_impact")
# Fusion and fission materials (ADR 0112), each with a variant
FUSION = {"ss316ln_ig", "ss316ln_ig_activation", "eurofer97", "eurofer97_activation", "flibe",
          "flibe_li7"}  # fmt: skip
GENERIC |= FUSION


def test_structural_grades_have_their_strengths():
    from puzzle.materials import library_material

    for key, (fy, fu) in STRUCTURAL.items():
        m = library_material(key)
        assert m.properties["yield_strength"].to_si() / 1e6 == pytest.approx(fy, abs=0.2), key
        assert m.properties["tensile_strength"].to_si() / 1e6 == pytest.approx(fu, abs=0.2), key


def test_generic_set_is_shipped():
    assert set(library_keys()) == GENERIC  # the test setup excludes any user library


@pytest.mark.parametrize("key", sorted(GASES))
def test_gas_densities_follow_the_ideal_gas_law(key):
    """At 20 °C and 1 atm, rho = p M / (R T); CO2 sits 0.5 % above it (Z = 0.9946)."""
    gas = library_material(key)
    assert gas.info["group"] == "Gas"
    ideal = 101325 * GASES[key] / (8.314462618 * 293.15)
    assert gas.properties["density"].to_si() == pytest.approx(ideal, rel=6e-3)
    for prop in ("dynamic_viscosity", "thermal_conductivity", "specific_heat"):
        assert gas.properties[prop].to_si() > 0


def test_every_value_converts_to_si():
    for key in library_keys():
        material = library_material(key)
        for prop, q in material.properties.items():
            assert isinstance(q.to_si(), float), (key, prop)
        for prop, table in material.tables.items():
            Quantity(value=1, unit=table.unit).to_si()  # unit parses
            assert all(p.temperature > 0 for p in table.points), (key, prop)


@pytest.mark.parametrize(
    ("key", "props"),
    [
        (
            "structural_steel",
            {
                "youngs_modulus",
                "poissons_ratio",
                "density",
                "thermal_conductivity",
                "specific_heat",
                "thermal_expansion",
            },
        ),
        ("copper", {"electrical_conductivity", "relative_permeability", "thermal_conductivity"}),
        ("electrical_steel", {"relative_permeability", "electrical_conductivity"}),
        ("ptfe", {"relative_permittivity", "thermal_conductivity"}),
        ("air", {"density", "dynamic_viscosity", "relative_permittivity", "relative_permeability"}),
        ("water", {"density", "dynamic_viscosity", "thermal_conductivity", "specific_heat"}),
    ],
)
def test_generics_cover_what_the_benchmarks_need(key, props):
    assert props <= set(library_material(key).properties)


def test_structural_steel_tables_follow_eurocode():
    steel = library_material("structural_steel")
    e = steel.tables["youngs_modulus"]
    assert e.at(293.15) == pytest.approx(210e9)
    assert e.at(873.15) == pytest.approx(0.31 * 210e9)  # k_E at 600 °C
    assert e.at(1.0) == e.curve()[0][1]  # held constant past the ends
    k = steel.tables["thermal_conductivity"]
    assert k.at(573.15) == pytest.approx(54 - 0.0333 * 300, rel=1e-4)
    cte = steel.tables["thermal_expansion"]
    assert cte.reference_temperature == pytest.approx(293.15)
    # Room-temperature values agree with the tables at 20 °C.
    for prop in ("youngs_modulus", "thermal_conductivity", "specific_heat", "thermal_expansion"):
        assert steel.properties[prop].to_si() == pytest.approx(
            steel.tables[prop].at(293.15), rel=1e-3
        )
    assert all(p.source == 0 for t in steel.tables.values() for p in t.points) and steel.sources


def test_user_library_adds_and_overrides(tmp_path, monkeypatch):
    user = {
        "materials": {
            "special_alloy": {
                "name": "Special alloy",
                "description": "",
                "info": {"group": "Test"},
                "properties": {"density": {"value": 8000, "unit": "kg/m^3"}},
                "tables": {
                    "youngs_modulus": {
                        "unit": "Pa",
                        "points": [[293.15, 2e11, 0], [773.15, 1.5e11, 0]],
                    }
                },
                "sources": ["A test source"],
            },
            "copper": {
                "name": "Copper (my data)",
                "description": "",
                "info": {},
                "properties": {"density": {"value": 8940, "unit": "kg/m^3"}},
                "tables": {},
                "sources": [],
            },
        }
    }
    path = tmp_path / "library.json"
    path.write_text(json.dumps(user), encoding="utf-8")
    monkeypatch.setenv("PUZZLE_MATERIALS", str(path))
    assert library_paths() == [path]
    assert set(library_keys()) == GENERIC | {"special_alloy"}
    assert library_material("copper").name == "Copper (my data)"
    alloy = library_material("special_alloy")
    assert alloy.tables["youngs_modulus"].at(533.15) == pytest.approx(1.75e11)
    assert "special_alloy" in search_library("test")


def test_default_user_library_location(monkeypatch):
    monkeypatch.delenv("PUZZLE_MATERIALS")
    assert user_library_path().name == "library.json"
    assert user_library_path().parent.name == "materials"


def test_search():
    assert search_library("steel") == sorted(
        ["electrical_steel", "stainless_steel_304", "structural_steel", "duplex_2205",
         "lean_duplex_2101", "structural_steel_impact", "ss316ln_ig", "ss316ln_ig_activation",
         "eurofer97", "eurofer97_activation",
         *(k for k in STRUCTURAL if k.startswith("astm"))])  # fmt: skip
    assert search_library("fastener") == sorted(BOLTING)  # by their group, "Fastener"


def test_adding_copies_into_the_project():
    project = Project(name="p")
    steel = add_library_material(project, "structural_steel", name="Frame steel")
    assert project.objects[steel.id].name == "Frame steel"
    assert steel.tables and steel.sources


def test_project_copy_is_independent_of_the_library():
    project = Project(name="p")
    steel = add_library_material(project, "structural_steel")
    steel.properties["youngs_modulus"] = Quantity(value=190, unit="GPa")
    steel.tables.clear()
    fresh = library_material("structural_steel")
    assert fresh.properties["youngs_modulus"].to_si() == pytest.approx(210e9)
    assert fresh.tables


def test_two_copies_are_separate_materials():
    project = Project(name="p")
    assert add_library_material(project, "air").id != add_library_material(project, "air").id


def test_unknown_material():
    with pytest.raises(KeyError, match="unobtainium"):
        library_material("unobtainium")


def test_filler_metals_carry_their_classification_strength():
    from puzzle.materials import library_entry

    for key, mpa in FILLERS.items():
        entry = library_entry(key)
        assert entry["info"]["group"] == "Filler metal"
        assert entry["properties"]["tensile_strength"]["value"] == mpa


@pytest.mark.parametrize("key", ["structural_steel", "astm_a36"])
def test_the_generic_steel_carries_a36s_strain_life(key):
    """ASTM A36 plate's strain-life constants (Miller and Reemsnyder, SAE 830175), read
    from generic.toml as fatigue data, not as properties. With the E they were fitted
    with, 203 GPa, they give 1 % strain amplitude at about 4500 reversals, where that
    paper's six tests at 1.00-1.05 % broke at 3400 to 6300."""
    m = library_material(key)
    s = m.fatigue.strain_life
    assert s.model == "coffin_manson_basquin" and "A36" in s.source and "830175" in s.source
    assert "fatigue" not in m.properties and m.models.used() == []
    reversals = 4500.0
    strain = (s.fatigue_strength / 203e9 * reversals**s.strength_exponent
              + s.fatigue_ductility * reversals**s.ductility_exponent)  # fmt: skip
    assert strain == pytest.approx(0.0102, rel=0.02)


def test_the_impact_steel_is_the_generic_steel_with_johnson_cook():
    """A36 hot-rolled steel's Johnson-Cook constants (Schwer 2007, Table 1: 41.50 and
    72.54 ksi) on an entry of its own, so the generic steel stays usable by solvers that
    refuse the model; everything else is the generic steel's."""
    m, base = library_material("structural_steel_impact"), library_material("structural_steel")
    jc = m.models.johnson_cook
    assert jc.a == pytest.approx(41.50 * 6.894757e6, rel=1e-4)
    assert jc.b == pytest.approx(72.54 * 6.894757e6, rel=1e-4)
    assert (jc.n, jc.c, jc.reference_strain_rate) == (0.228, 0.017, 1.0)
    assert m.properties == base.properties and m.tables == base.tables
    assert m.fatigue == base.fatigue and base.models.used() == []
    assert any("A36" in s for s in m.sources) and m.info["group"] == "Carbon Steel"
