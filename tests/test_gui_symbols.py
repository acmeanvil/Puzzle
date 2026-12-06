"""ADR 0035: supports and loads drawn as symbols, from the model.

On the cantilever: the component shows every feature's symbols (cones on the fixed
root, one arrow for the tip force, the temperature faces tinted); a selected feature
shows only its own; the force arrow points along the force (−y), and pressure arrows
point into the face; the view toolbar hides them.
"""

import os
import shutil
import time
from pathlib import Path

import numpy as np
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication  # noqa: E402

from puzzle.gui.tree import ROLE  # noqa: E402
from puzzle.gui.window import MainWindow  # noqa: E402
from puzzle.model.schema import Component, Feature, Quantity  # noqa: E402
from puzzle.post.symbols import symbols  # noqa: E402

EXAMPLE = Path(__file__).parents[1] / "examples" / "cantilever"


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture
def window(app, tmp_path):
    root = tmp_path / "cantilever"
    shutil.copytree(
        EXAMPLE, root, ignore=shutil.ignore_patterns("results*", ".puzzle", "history.jsonl")
    )
    w = MainWindow(root)
    select(w, "object", "Cantilever")
    w.mesh_selected()
    end = time.monotonic() + 300
    while w.tasks:
        app.processEvents()
        assert time.monotonic() < end
        time.sleep(0.02)
    yield w
    w.close()


def select(w, kind, label):
    for item in w.tree._items():
        node = item.data(0, ROLE)
        if node.kind == kind and node.label == label:
            w.tree.setCurrentItem(item)
            return


def test_component_feature_and_toggle(window):
    w = window
    select(w, "object", "Cantilever")
    shown = {name: (kind, n) for name, kind, n in w.viewport.shown["symbols"]}
    assert shown["Fixed on Bar/Root"][0] == "cone" and shown["Fixed on Bar/Root"][1] > 0
    assert shown["Force on Bar/Tip"] == ("arrow", 1)
    assert shown["Temperature on Bar/Root"][0] == "tint"

    select(w, "feature", "Bar/Tip")  # the first feature on Bar/Tip: the force
    names = [name for name, _, _ in w.viewport.shown["symbols"]]
    assert len(names) == 1 and names[0].endswith("on Bar/Tip")

    w.viewport.view_bar.actions_by_name["symbols"].trigger()
    assert w.viewport.shown["symbols"] == []


def test_directions(window):
    w = window
    comp = w.session.project.of_type(Component)[0]
    mesh = w.meshes[str(comp.id)]
    comp.physics[0].features.append(
        Feature(type="pressure", selection="Bar/Tip", values={"p": Quantity(value=1, unit="MPa")})
    )
    glyphs = {g.feature: g for g in symbols(comp, mesh, lambda s: w._entities_of(comp, s))}
    force = glyphs["Force on Bar/Tip"]
    assert np.allclose(force.directions[0], [0, -1, 0])
    tip = glyphs["Pressure on Bar/Tip"]
    centre = mesh.coords.mean(axis=0)
    # Into the face: from the tip end towards the bar's middle.
    assert np.all(np.einsum("ij,ij->i", tip.directions, centre - tip.points) > 0)


def test_a_traction_and_a_body_force_point_along_themselves(window):
    """ADR 0044 stage 2: traction arrows on the face along it; one arrow for a body force."""
    w = window
    comp = w.session.project.of_type(Component)[0]
    mesh = w.meshes[str(comp.id)]
    comp.physics[0].features += [
        Feature(type="traction", selection="Bar/Tip", values={"tz": Quantity(value=-2, unit="Pa")}),
        Feature(type="body_force", selection="Bar/Body",
                values={"fy": Quantity(value=3, unit="N/m^3")}),
    ]  # fmt: skip
    glyphs = {g.feature: g for g in symbols(comp, mesh, lambda s: w._entities_of(comp, s))}
    traction = glyphs["Traction on Bar/Tip"]
    assert len(traction.points) > 1 and np.allclose(traction.directions, [0, 0, -1])
    body = glyphs["Body force on Bar/Body"]
    assert len(body.points) == 1 and np.allclose(body.directions, [[0, 1, 0]])


def test_ports_are_numbered_and_point_across_their_faces(window):
    """ADR 0111: a port's face tinted and labelled in the solver's numbering (lumped and
    wave together), its direction an arrow along the face, red when excited."""
    from puzzle.model.schema import Physics
    from puzzle.post.symbols import PURPLE, RED

    w = window
    comp = w.session.project.of_type(Component)[0]
    mesh = w.meshes[str(comp.id)]
    q = lambda v, unit="": Quantity(value=v, unit=unit)  # noqa: E731
    comp.physics.append(Physics(type="electromagnetic_waves", features=[
        Feature(type="perfect_conductor", selection="Bar/Body"),
        Feature(type="lumped_port", selection="Bar/Root",
                values={"R": q(75, "ohm"), "excited": q(1), "z": q(1)}),
        Feature(type="wave_port", selection="Bar/Tip", values={"mode": q(2), "y": q(1)}),
    ]))  # fmt: skip
    glyphs = symbols(comp, mesh, lambda s: w._entities_of(comp, s))
    labels = {g.label: g for g in glyphs if g.label}
    assert set(labels) == {"Port 1 · 75 Ω · excited", "Port 2 · mode 2"}
    assert all(g.kind == "tint" and g.colour == PURPLE for g in labels.values())
    across = {g.feature: g for g in glyphs if g.kind == "across"}
    root, tip = across["Lumped port on Bar/Root"], across["Wave port on Bar/Tip"]
    assert root.colour == RED and tip.colour not in (RED, PURPLE)  # darker than its tint
    assert np.allclose(root.directions, [[0, 0, 1]]) and np.allclose(tip.directions, [[0, 1, 0]])
    # the label at the face's centre, the arrow centred just off it, across most of it
    at = labels["Port 1 · 75 Ω · excited"].label_at
    assert np.linalg.norm(root.points[0] - at) < 0.05 * root.length
    face = mesh.coords[np.isin(mesh.node_ids, mesh.groups["Bar/Root"].node_ids)]
    assert 0.6 < root.length / np.ptp(face[:, 2]) < 1.0

    w.viewport.show_symbols(glyphs)
    assert {"Port 1 · 75 Ω · excited", "Port 2 · mode 2"} <= set(w.viewport.shown["marks"])
    w.viewport.view_bar.actions_by_name["symbols"].trigger()  # hidden with the symbols
    assert not {"Port 1 · 75 Ω · excited"} & set(w.viewport.shown["marks"])
