"""Model → Cracks and Results → Result tools → Crack results (ADR 0111): a crack added,
edited in place and removed through one form each, as MCP `crack_add` makes them, and a
run's fronts shown in the display units."""

import os
import shutil
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication  # noqa: E402

from puzzle import cracks  # noqa: E402
from puzzle.gui.window import MainWindow  # noqa: E402
from puzzle.model.schema import Component  # noqa: E402

EXAMPLE = Path(__file__).parents[1] / "examples" / "cantilever"


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def _tidy(app):
    yield
    from conftest import delete_windows

    delete_windows(app)


@pytest.fixture
def window(app, tmp_path, engineering_units):
    root = tmp_path / "c"
    skip = shutil.ignore_patterns("results*", ".puzzle", "history.jsonl")
    shutil.copytree(EXAMPLE, root, ignore=skip)
    w = MainWindow(root)
    yield w
    while w.tasks:
        app.processEvents()
    w.close()


def _comp(window) -> Component:
    return window.session.project.of_type(Component)[0]


def test_a_crack_is_added_edited_in_place_and_removed(window):
    from forms import fill

    from puzzle.gui.crack_dialog import add_crack, edit_crack, remove_crack

    comp = _comp(window)
    part = comp.parts[0].name
    fill(window, centre="10, 0, 0", normal="0 0 1", axis="0, 1, 0", length="4",
         width="0.5 in", front_size="")  # fmt: skip
    assert add_crack(window, comp) is not None
    crack = _comp(window).cracks[0]
    assert (crack.name, crack.part, crack.shape) == ("Crack", part, "rectangle")
    assert np.allclose(crack.centre, (0.01, 0, 0))  # typed in mm, stored in metres
    assert crack.length.value == 4 and crack.length.unit == "mm"  # as typed
    assert crack.width.unit == "in" and crack.front_size is None

    fill(window, name="Crack")  # the lengths left empty are named
    assert add_crack(window, _comp(window)) is None
    assert window.last_form.problem() == "length: type a number"
    fill(window, name="Crack", length="4", width="4")  # a second under the same name
    assert add_crack(window, _comp(window)) is None
    assert "already" in window.last_form.problem()

    fill(window, name="Root crack", shape="ellipse", front_size="0.2")
    assert edit_crack(window, _comp(window)) is not None
    [edited] = _comp(window).cracks  # in place, renamed
    assert (edited.name, edited.shape, edited.front_size.value) == ("Root crack", "ellipse", 0.2)
    assert np.allclose(edited.centre, crack.centre)  # untouched fields kept

    fill(window, axis="0, 0, 5")  # along the normal
    assert edit_crack(window, _comp(window)) is None
    assert "in its plane" in window.last_form.problem()

    assert remove_crack(window, _comp(window)) is not None
    assert _comp(window).cracks == []
    window.session.undo()
    assert [c.name for c in window.session.project.of_type(Component)[0].cracks] == ["Root crack"]


def test_the_menus_reach_cracks(window):
    from puzzle.gui import main_menu

    paths = set(main_menu.paths(window))
    assert {"Model → Cracks → Add crack…", "Model → Cracks → Edit crack…",
            "Model → Cracks → Remove crack…",
            "Results → Result tools → Crack results…"} <= paths  # fmt: skip


def _field():
    """Two cracks' fronts as Code_Aster's reader stores them, points out of order."""
    comps = ["crack", "front", "s", "x", "y", "z", "K_I", "K_II", "K_III", "G", "G_outer"]
    rows = [[1, 1, 0.002, 0, 0, 0, 2e6, 1e5, 0, 20.0, 20.1],
            [1, 1, 0.000, 0, 0, 0, 1e6, -1e5, 0, 10.0, 10.0],
            [2, 1, 0.000, 0, 0, 0, 3e6, 0, 0, 40.0, 40.0]]  # fmt: skip
    f = SimpleNamespace(components=comps, values=np.array(rows, float))
    return SimpleNamespace(last=lambda name: f if name == "crack_front" else None)


def test_fronts_and_their_window(window):
    from puzzle.gui.crack_dialog import CrackResults

    fronts = cracks.fronts(["Edge", "Root"], _field(), points=True)
    assert [(f["crack"], f["points"]) for f in fronts] == [("Edge", 2), ("Root", 1)]
    assert fronts[0]["K_I"] == {"mean": 1.5e6, "min": 1e6, "max": 2e6}
    assert [p["s"] for p in fronts[0]["along"]] == [0.0, 0.002]  # along the front
    assert cracks.fronts(["Edge", "Root"], _field(), crack="Root")[0]["G"]["mean"] == 40.0

    record = SimpleNamespace(
        study_name="S",
        solver="code_aster",
        recorded_at=__import__("datetime").datetime.now().astimezone(),
    )
    dialog = CrackResults(window, record, fronts)
    assert dialog.table.item(0, 3).text() == "1.5 (1 to 2)"  # MPa·√m in engineering units
    assert dialog.along.rowCount() == 2 and dialog.along.item(1, 0).text() == "2"  # mm
