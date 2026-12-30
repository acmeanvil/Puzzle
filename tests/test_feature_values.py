"""A feature's value names are checked at the command (ADR 0091 item 2, amending ADR
0015): an unknown one is refused with the names its type takes, never dropped."""

import shutil
from pathlib import Path

import pytest

from puzzle.commands import Session
from puzzle.commands.session import _refuse_unknown_values
from puzzle.errors import CODES, PuzzleError
from puzzle.model.catalog import CATALOG, OPTIONAL_VALUES, value_names
from puzzle.model.schema import Component
from puzzle.project.store import load_project

REPO = Path(__file__).parent.parent
EXAMPLE = REPO / "examples" / "cantilever"
PROJECTS = [EXAMPLE, REPO / "examples" / "bracket_assembly",
            *sorted(p.parent for p in (REPO / "benchmarks").glob("*/project.toml"))]  # fmt: skip


@pytest.fixture
def root(tmp_path) -> Path:
    dest = tmp_path / "cantilever"
    shutil.copytree(
        EXAMPLE, dest, ignore=shutil.ignore_patterns("results*", ".puzzle", "history.jsonl")
    )
    return dest


def _q(value=0.0, unit="m/s^2") -> dict:
    return {"value": value, "unit": unit}


def _append(feature: dict) -> dict:
    return {"command": "edit", "object": "Cantilever",
            "ops": [{"op": "append", "path": "physics.0.features", "value": feature}]}  # fmt: skip


def test_gravity_given_z_is_refused_with_its_names(root):
    s = Session(root)
    with pytest.raises(PuzzleError) as err:
        s.submit(_append({"type": "gravity", "selection": "Bar/Body",
                          "values": {"z": _q(-9.81)}}))  # fmt: skip
    e = err.value
    assert e.code == "unknown_value" and e.code in CODES
    assert str(e) == "unknown value 'z' for gravity; its values are gx, gy, gz"
    assert e.details["names"] == ["gx", "gy", "gz"]
    assert e.path.endswith("values.z")
    comp = next(iter(Session(root).project.of_type(Component)))
    assert all(f.type != "gravity" for f in comp.physics[0].features)  # nothing written


def test_a_value_set_on_an_existing_feature_is_checked(root):
    s = Session(root)
    with pytest.raises(PuzzleError) as err:  # the tip force is x, y, z
        s.submit({"command": "edit", "object": "Cantilever",
                  "ops": [{"op": "set", "path": "physics.0.features.1.values.Fy",
                           "value": _q(5, "N")}]})  # fmt: skip
    assert err.value.code == "unknown_value" and err.value.details["names"] == ["x", "y", "z"]
    with pytest.raises(PuzzleError) as err:  # a fixed support takes none
        s.submit({"command": "edit", "object": "Cantilever",
                  "ops": [{"op": "set", "path": "physics.0.features.0.values.x",
                           "value": _q(0, "mm")}]})  # fmt: skip
    assert str(err.value) == "unknown value 'x' for fixed; it takes no values"


def test_catalog_names_and_optional_ones_are_taken(root):
    s = Session(root)
    s.submit(_append({"type": "gravity", "selection": "Bar/Body", "values": {"gz": _q(-9.81)}}))
    s.submit(_append({"type": "remote_force", "selection": "Bar/Tip",
                      "values": {"Fx": _q(1, "N"), "px": _q(0, "m"), "py": _q(0, "m"),
                                 "pz": _q(1, "m")}}))  # fmt: skip


def test_a_name_already_held_still_edits(root):
    """An older project with a name the catalog doesn't list keeps editing (the name
    stays; only new unknown names are refused)."""
    project = load_project(root)
    comp = next(iter(project.of_type(Component)))
    data = comp.model_dump(mode="json")
    data["physics"][0]["features"][1]["values"]["old"] = _q(1, "N")
    old = Component.model_validate(data)
    _refuse_unknown_values(old, old)  # held: fine
    with pytest.raises(PuzzleError):
        _refuse_unknown_values(old, comp)


def test_every_catalog_feature_is_accepted(root):
    """A component holding every catalog feature with its default values (and the
    optional names) is created without a refusal."""
    s = Session(root)
    physics = []
    for kind, specs in CATALOG.items():
        features = []
        for spec in specs:
            f = spec.feature("Bar/Body").model_dump(mode="json")
            for k in OPTIONAL_VALUES.get(spec.type, ()):
                f["values"][k] = _q(0, "m")
            features.append(f)
        p = {"type": kind, "features": features}
        if kind == "custom_pde":
            p["equation"] = {"unknowns": [{"name": "u"}], "weak_form": "u*v_u*dx"}
            features.append({"type": "dirichlet", "selection": "Bar/Tip",
                             "values": {"u": _q(1, "dimensionless")}})  # fmt: skip
        physics.append(p)
    cantilever = next(iter(load_project(root).of_type(Component)))
    part = {"name": "Bar", "geometry": str(cantilever.parts[0].geometry)}
    data = {"name": "Everything", "physics": physics, "mesh": str(cantilever.mesh),
            "parts": [part]}  # fmt: skip
    out = s.submit({"command": "create", "kind": "component", "data": data})
    assert out.status == "applied"


def test_custom_pde_conditions_are_named_by_unknowns():
    class _Eq:
        unknowns = [type("U", (), {"name": "T"})()]

    class _Physics:
        type = "custom_pde"
        equation = _Eq()

    assert "T" in value_names("dirichlet", _Physics()) and "x" in value_names("neumann", _Physics())
    assert value_names("no_such_feature") is None


@pytest.mark.parametrize("project", PROJECTS, ids=lambda p: p.name)
def test_examples_and_benchmarks_use_known_names(project):
    loaded = load_project(project)
    comps = list(loaded.of_type(Component))
    assert comps
    for comp in comps:
        _refuse_unknown_values(comp, None)
