"""Every material has a group (ADR 0020 amended, ADR 0091 item 3): the generic library
files each one, an import fills a missing group from the name, a project material with
none is the warning `material_group` (runs go ahead), and the checks that follow a
material's kind read its group, else its name."""

import json
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from puzzle.errors import CODES, WARNINGS
from puzzle.materials import _library, library_entry, library_material
from puzzle.materials.groups import from_name, group_of, known, type_for
from puzzle.model.schema import Material

EXAMPLE = Path(__file__).parents[1] / "examples" / "cantilever"


def test_every_generic_material_has_a_type_and_a_group():
    for key in _library():
        info = library_entry(key)["info"]
        assert info.get("type") and info.get("group"), key


def test_the_name_rules_file_every_generic_material_as_the_library_does():
    """The rules an import uses agree with the groups the library was given by hand."""
    for key, e in _library().items():
        assert from_name(e["name"]) is not None, e["name"]
        assert from_name(e["name"])[1] == library_entry(key)["info"]["group"], e["name"]


def test_names_that_say_no_kind_are_left_unknown():
    assert from_name("Alloy 7075") is None  # an alloy number alone could be several metals
    assert from_name("LE1 material") is None
    assert from_name("Aluminium 7075-T6") == ("Metal", "Aluminum")
    assert from_name("AISI 316L") == ("Metal", "Stainless Steel")
    assert from_name("Steel wire rope")[1] == "Carbon Steel"
    # names a broader rule would misfile: copper and ceramic before aluminium, and
    # tool and maraging steels, which no check here covers, left unknown
    assert from_name("Aluminium bronze") == ("Metal", "Copper")
    assert from_name("Nickel aluminium bronze") == ("Metal", "Copper")
    assert from_name("Aluminium oxide") == ("Ceramic", "Ceramic")
    assert from_name("Tool steel H13") is None
    assert from_name("Maraging steel 300") is None
    assert type_for("Aluminum") == "Metal" and type_for("Unobtainium") == "Other"
    assert {"Carbon Steel", "Stainless Steel", "Aluminum", "Gas"} <= set(known())


def test_the_checks_read_the_group_then_the_name():
    from puzzle.frames.design import code_for
    from puzzle.post.fatigue_tool import is_steel

    auto = SimpleNamespace(code="auto")
    stainless = Material(name="Stainless 316")  # no group: its name says
    assert group_of(stainless) == "Stainless Steel" and is_steel(stainless)
    assert code_for(stainless, auto) == "aisc370"
    aluminium = Material(name="Aluminium 6061-T6")
    assert not is_steel(aluminium) and code_for(aluminium, auto) == "adm"
    # A group given wins over the name.
    filed = Material(name="Steel-look panel", info={"type": "Metal", "group": "Aluminum"})
    assert group_of(filed) == "Aluminum" and not is_steel(filed)
    # A name that says nothing: no steel assumed; the member code as before.
    unknown = Material(name="Alloy 7075")
    assert group_of(unknown) == "" and not is_steel(unknown)
    assert code_for(unknown, auto) == "aisc360"


def test_a_weld_reads_its_base_metals_group_then_name():
    from puzzle.weld_strength import base_metals

    def joint(*materials):
        objects = {i: m for i, m in enumerate(materials)}
        comp = SimpleNamespace(materials=[SimpleNamespace(selection=f"P{i}/Body", material=i)
                                          for i in objects])  # fmt: skip
        weld = SimpleNamespace(name="W", faces=[f"P{i}/Face" for i in objects])
        return SimpleNamespace(objects=objects), comp, weld

    code, _, _ = base_metals(*joint(Material(name="Structural steel"),
                                    Material(name="ASTM A36")))  # fmt: skip
    assert code == "AISC 360-16 J2"
    code, _, note = base_metals(*joint(Material(name="Stainless steel 304"),
                                       Material(name="Structural steel")))  # fmt: skip
    assert code == "AISC 370-21 J2" and "stainless-to-carbon" in note
    with pytest.raises(ValueError, match="no group"):
        base_metals(*joint(Material(name="Alloy 7075"), Material(name="Structural steel")))


def test_a_material_with_no_group_is_a_warning_not_a_refusal(tmp_path):
    from puzzle.project.status import status
    from puzzle.project.store import load_project

    assert "material_group" in CODES and "material_group" in WARNINGS
    root = tmp_path / "c"
    shutil.copytree(EXAMPLE, root, ignore=shutil.ignore_patterns("results*", ".puzzle"))
    project = load_project(root)
    assert not [p for p in project.problems() if p.code == "material_group"]
    (steel,) = project.of_type(Material)
    steel.info = {"source": "made by hand"}
    steel.name = "Mystery"
    (found,) = [p for p in project.problems() if p.code == "material_group"]
    assert found.object == "Mystery" and "can't tell" in found.message
    steel.name = "Structural steel"
    (found,) = [p for p in project.problems() if p.code == "material_group"]
    assert "Carbon Steel" in found.message and found.details["inferred"] == "Carbon Steel"
    # The tree doesn't mark it as missing input (it is assigned, so complete).
    assert status(project)[str(steel.id)].state == "complete"


def test_an_ungrouped_material_still_solves(tmp_path):
    """solve.py leaves the warnings out of the problems that refuse a run."""
    from solvers import available

    from puzzle.model.schema import Study
    from puzzle.project.store import load_project
    from puzzle.solve import run_study

    if not available("calculix"):
        pytest.skip("CalculiX not available")
    root = tmp_path / "c"
    shutil.copytree(EXAMPLE, root, ignore=shutil.ignore_patterns("results*", ".puzzle"))
    project = load_project(root)
    (steel,) = project.of_type(Material)
    steel.info = {}
    study = next(s for s in project.of_type(Study) if s.solver == "calculix")
    run = run_study(project, study.id, root, tmp_path / "work", timeout_s=300)
    assert run.results.steps


def test_a_library_material_keeps_its_group_in_the_project():
    m = library_material("aluminium_6061_t6")
    assert m.info["group"] == "Aluminum" and m.info["type"] == "Metal"


def test_importing_a_library_fills_groups_from_names(tmp_path):
    from puzzle.materials import reload_library
    from puzzle.materials.exchange import import_file

    path = tmp_path / "theirs.json"
    path.write_text(json.dumps({"materials": {
        "al5083": {"name": "Aluminium 5083-H116", "info": {}, "properties": {
            "density": {"value": 2660, "unit": "kg/m^3"}}},
        "filed": {"name": "Aluminium bronze", "info": {"type": "Metal", "group": "Copper"},
                  "properties": {}},
        "mystery": {"name": "Mystery", "properties": {}},
        "al5083_soft": {"name": "Aluminium 5083-O", "parent": "al5083", "properties": {}},
    }}), encoding="utf-8")  # fmt: skip
    try:
        done = import_file(path, target="yours")
        assert set(done.added) == {"al5083", "filed", "mystery", "al5083_soft"}
        assert library_entry("al5083")["info"] == {"type": "Metal", "group": "Aluminum"}
        assert library_entry("filed")["info"]["group"] == "Copper"  # given: kept
        assert "group" not in library_entry("mystery")["info"]  # the name says nothing
        assert library_entry("al5083_soft")["info"]["group"] == "Aluminum"  # its family's
    finally:
        from puzzle.materials.store import LibraryStore

        for key in ("al5083_soft", "al5083", "filed", "mystery"):
            LibraryStore().remove(key)
        reload_library()
