"""Couplings in the model's words, the Couplings form, the tree's folder and the
schematic's coupling wires (ADR 0111)."""

from __future__ import annotations

import os

import pytest

from puzzle import couplings, schematic
from puzzle.commands import Session
from puzzle.model.schema import Component
from puzzle.project import load_project, save_project
from puzzle.schematic import links


def _comp(p) -> Component:
    return p.of_type(Component)[0]


def test_options_say_what_each_coupling_needs_and_who_solves_it(bracket):
    comp = _comp(bracket)
    found = {o.name: o for o in couplings.options(comp)}
    assert set(found) == {"thermal_expansion", "temperature_dependent_elasticity",
                          "joule_heating", "electromagnetic_force",
                          "non_isothermal_flow", "poroelasticity",
                          "fluid_structure_interaction", "neutronics_feedback"}  # fmt: skip
    soft = found["temperature_dependent_elasticity"]
    assert soft.joins == ("heat_transfer", "solid_mechanics") and soft.solvers == ["moose"]
    te = found["thermal_expansion"]
    assert te.joins == ("heat_transfer", "solid_mechanics") and not te.missing
    assert {"calculix", "moose"} <= set(te.solvers) and not te.chosen
    joule = found["joule_heating"]
    assert joule.missing == ["electric_currents"]
    assert {"moose", "elmer", "fenicsx"} <= set(joule.solvers)
    assert not found["electromagnetic_force"].possible  # no solver yet: a transfer
    assert couplings.between("solid_mechanics", "heat_transfer") == "thermal_expansion"
    assert couplings.joining("solid_mechanics", "heat_transfer") == [
        "thermal_expansion", "temperature_dependent_elasticity"]  # fmt: skip
    assert couplings.between("solid_mechanics", "fluid_flow") == "fluid_structure_interaction"
    assert couplings.between("solid_mechanics", "electrostatics") is None


def test_a_coupling_adds_the_physics_it_needs_in_one_edit(bracket, tmp_path):
    comp = _comp(bracket)
    cmds = couplings.commands(comp, ["joule_heating", "thermal_expansion"])
    assert len(cmds) == 1
    ops = cmds[0]["ops"]
    assert ops[0] == {"op": "append", "path": "physics", "value": {"type": "electric_currents"}}
    assert ops[-1] == {"op": "set", "path": "couplings",
                       "value": ["thermal_expansion", "joule_heating"]}  # fmt: skip
    assert couplings.commands(comp, []) == []  # nothing changes, nothing sent
    root = tmp_path / "p"
    save_project(bracket, root)
    s = Session(root)
    s.submit_batch(cmds)
    comp = _comp(load_project(root))
    assert [p.type for p in comp.physics][-1] == "electric_currents"
    assert comp.couplings == ["thermal_expansion", "joule_heating"]
    rows = couplings.describe(comp, "joule_heating")
    assert rows["Joins"] == "Electric currents → Heat transfer"
    assert "MOOSE" in rows["Solved together by"]


def test_physics_are_nodes_and_a_coupling_is_a_wire_between_them(bracket):
    comp = _comp(bracket)
    s = schematic.build(bracket)
    heat = s.nodes[schematic.physics_id(comp, "heat_transfer")]
    solid = s.nodes[schematic.physics_id(comp, "solid_mechanics")]
    assert heat.kind == solid.kind == "physics" and heat.label == "Heat transfer"
    assert heat.port("coupling:thermal_expansion").side == "out"
    assert solid.port("coupling:thermal_expansion").side == "in"
    assert not [w for w in s.wires if w.source_port.startswith("coupling:")]  # none yet
    assert any(w.source == heat.id and w.target == str(comp.id) and w.kind == "use"
               for w in s.wires)  # fmt: skip

    comp.couplings = ["thermal_expansion"]
    s = schematic.build(bracket)
    wire = next(w for w in s.wires if w.source_port == "coupling:thermal_expansion")
    assert (wire.source, wire.target, wire.kind) == (heat.id, solid.id, "data")
    assert wire.flow == "temperature" and wire.label == "Thermal expansion"
    assert "Heat transfer -> Solid mechanics (Thermal expansion)" in s.flow_lines()

    cmds, label = links.data_wire_removal(bracket, wire, str(comp.id), solid.path)
    assert cmds == [{"command": "edit", "object": str(comp.id),
                     "ops": [{"op": "remove", "path": "couplings.0"}]}]  # fmt: skip
    assert label.startswith("Stop solving them together")


def test_one_physics_shows_no_physics_node(bracket):
    comp = _comp(bracket)
    comp.physics = comp.physics[1:]
    s = schematic.build(bracket)
    assert not [n for n in s.nodes.values() if n.kind == "physics"]


def test_a_drawn_coupling_wire_adds_it_or_says_why_not(bracket):
    comp = _comp(bracket)
    cid = str(comp.id)
    cmds, what = links.coupling_wire(bracket, cid, "physics.0", cid, "physics.1")
    assert cmds[0]["ops"] == [{"op": "set", "path": "couplings", "value": ["thermal_expansion"]}]
    assert what == "Solve heat transfer and solid mechanics together"
    comp.couplings = ["thermal_expansion"]  # a second wire: the other coupling of the pair
    cmds, _what = links.coupling_wire(bracket, cid, "physics.1", cid, "physics.0")
    both = ["thermal_expansion", "temperature_dependent_elasticity"]
    assert cmds[0]["ops"] == [{"op": "set", "path": "couplings", "value": both}]
    comp.couplings = both
    cmds, why = links.coupling_wire(bracket, cid, "physics.1", cid, "physics.0")
    assert not cmds and "already" in why
    cmds, why = links.coupling_wire(bracket, cid, "physics.0", "another", "physics.0")
    assert not cmds and "transfer" in why


# --- the window ----------------------------------------------------------------------

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture
def window(tmp_path, bracket):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    from puzzle.gui.window import MainWindow

    app = QApplication.instance() or QApplication([])
    root = tmp_path / "bracket"
    save_project(bracket, root)
    w = MainWindow(root)
    yield w
    import time

    from conftest import delete_windows

    end = time.monotonic() + 30  # its background work finished before it goes
    while w.tasks and time.monotonic() < end:
        app.processEvents()
        time.sleep(0.02)
    delete_windows(app)


def _comp_now(w) -> Component:
    return _comp(w.session.project)


def test_the_form_ticks_couplings_and_one_undo_takes_them_back(window):
    from forms import fill

    from puzzle.gui.couplings import edit_couplings

    w = window
    fill(w, thermal_expansion=True, joule_heating=True)
    edit_couplings(w, _comp_now(w))
    offered = set(w.last_form.asks)
    # none solves the others yet
    assert offered == {"thermal_expansion", "temperature_dependent_elasticity", "joule_heating",
                       "poroelasticity", "fluid_structure_interaction",
                       "neutronics_feedback"}  # fmt: skip
    comp = _comp_now(w)
    assert comp.couplings == ["thermal_expansion", "joule_heating"]
    assert "electric_currents" in {p.type for p in comp.physics}
    w.session.undo()
    w.refresh()
    assert _comp_now(w).couplings == [] and len(_comp_now(w).physics) == 2


def test_the_tree_has_a_couplings_folder_with_each_coupling(window):
    from puzzle.gui.menus import build_menu

    w = window
    cid = str(_comp_now(w).id)
    op = {"op": "set", "path": "couplings", "value": ["thermal_expansion"]}
    w.submit({"command": "edit", "object": cid, "ops": [op]})
    w.refresh()
    assert w.select_in_tree(("coupling", cid, "couplings.0"))
    node = w.tree.current()
    assert node.label == "Thermal expansion"
    menu = build_menu(w, node)
    assert [a.text() for a in menu.actions() if a.text()][:2] == ["Couplings…", "Remove"]
    from puzzle.gui.deleting import plan

    cmds = plan(w.session.project, [node]).commands
    w.submit_batch(cmds) if len(cmds) > 1 else w.submit(cmds[0])
    assert _comp_now(w).couplings == []


def test_drawing_between_physics_nodes_couples_them(window):
    w = window
    w.left_tabs.setCurrentWidget(w.schematic_side)
    comp = _comp_now(w)
    heat = w.schematic.items[schematic.physics_id(comp, "heat_transfer")].node
    solid = w.schematic.items[schematic.physics_id(comp, "solid_mechanics")].node
    fits = w.schematic.sockets_for(heat, "coupling:thermal_expansion")
    assert fits == {solid.id: {"coupling:thermal_expansion"}}
    w.schematic.couple(heat, solid)
    assert _comp_now(w).couplings == ["thermal_expansion"]
    w.schematic.refresh()
    item = next(x for x in w.schematic.wires if x.wire.source_port.startswith("coupling:"))
    w.schematic.remove_wire(item)
    assert _comp_now(w).couplings == []
