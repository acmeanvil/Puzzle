"""The Modes and matrices panel's tabs (ADR 0111 decision 6): Modes (a double-click shows
the mode), S-parameters (pairs ticked, plotted against frequency, ports named by their
faces) and Matrices (by terminal name), each shown when the run has it."""

from __future__ import annotations

import os
from datetime import UTC, datetime

import numpy as np
import pytest

from puzzle.model.schema import Component, Feature, Physics, Quantity, SolveStep, Study
from puzzle.project import save_project
from puzzle.results.model import Field, Results, StepResult

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def _global(name, components, values) -> Field:
    return Field(name, "global", components, np.array([0]), np.array([values], float))


def _port(selection: str, excited: float) -> Feature:
    return Feature(type="lumped_port", selection=selection,
                   values={"R": Quantity(value=50, unit="ohm"),
                           "excited": Quantity(value=excited)})  # fmt: skip


@pytest.fixture
def window(tmp_path, bracket):
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    from puzzle.gui.window import MainWindow

    app = QApplication.instance() or QApplication([])
    comp = bracket.of_type(Component)[0]
    comp.physics.append(Physics(type="electromagnetic_waves", features=[
        _port("Line/Near", 1.0), _port("Line/Far", 0.0)]))  # fmt: skip
    study = bracket.add(Study(name="Sweep", component=comp.id, solver="palace",
                              steps=[SolveStep(type="frequency_domain")]))  # fmt: skip
    root = tmp_path / "p"
    save_project(bracket, root)
    w = MainWindow(root)
    w.test_study = study
    yield w
    import time

    from conftest import delete_windows

    end = time.monotonic() + 30
    while w.tasks and time.monotonic() < end:
        app.processEvents()
        time.sleep(0.02)
    delete_windows(app)


def _store_run(w, results: Results) -> str:
    from test_em_results import _mesh

    return w._store().write_run(
        run_key=f"k{len(results.steps)}", study_id=str(w.test_study.id), study_name="Sweep",
        solver="palace", runtime="native", mesh=_mesh(), results=results,
        started_at=datetime(2026, 12, 8, tzinfo=UTC), duration_s=1.0)  # fmt: skip


def test_a_sweep_shows_its_s_parameters_tab_with_named_ports(window):
    w = window
    steps = []
    for f, s21 in ((1e9, 0.9), (2e9, 0.5), (3e9, 0.1)):
        pairs = ["1-1", "2-1"]
        steps.append(StepResult(1, "frequency_domain", f, fields={
            "s_parameters": _global("s_parameters", pairs, [0.1, s21]),
            "s_phase": _global("s_phase", pairs, [0.0, -90.0])}))  # fmt: skip
    _store_run(w, Results("palace", steps))
    panel = w.modes
    panel.refresh()
    assert panel.tabs.isTabVisible(panel.s_tab)
    assert not panel.tabs.isTabVisible(panel.modes_tab)
    assert not panel.tabs.isTabVisible(panel.matrix_tab)
    assert panel.tabs.currentIndex() == panel.s_tab
    labels = [panel.pairs.item(k).text() for k in range(panel.pairs.count())]
    assert labels == ["S11: port 1 (Line/Near) from port 1 (Line/Near)",
                      "S21: port 2 (Line/Far) from port 1 (Line/Near)"]  # fmt: skip
    assert panel.ticked() == ["1-1", "2-1"]
    (s11, s21) = panel.magnitude_plot.series
    assert s21[0] == "S21" and [x for x, _ in s21[1]] == [1.0, 2.0, 3.0]  # GHz
    assert s21[1][2][1] == pytest.approx(-20.0)
    assert panel.magnitude_plot.x_label == "Frequency (GHz)"
    from PySide6.QtCore import Qt

    panel.pairs.item(0).setCheckState(Qt.CheckState.Unchecked)
    assert [n for n, _, _ in panel.magnitude_plot.series] == ["S21"]
    assert [n for n, _, _ in panel.phase_plot.series] == ["S21"]
    assert panel.sparams.rowCount() == 3 and panel.touchstone_button.isVisibleTo(panel)


def test_modes_show_on_their_tab_and_a_double_click_shows_the_mode(window):
    w = window
    steps = [StepResult(1, "modal", f, mode=k,
                        fields={"quality_factor": _global("quality_factor", [""], [1e4])})
             for k, f in enumerate((2.4e9, 3.35e9), start=1)]  # fmt: skip
    run_id = _store_run(w, Results("palace", steps))
    panel = w.modes
    panel.refresh()
    assert panel.tabs.isTabVisible(panel.modes_tab)
    assert not panel.tabs.isTabVisible(panel.s_tab)
    assert panel.modes.rowCount() == 2
    panel.show_mode(1)
    assert w._result_run == run_id and w.results_bar.step.value() == 2


def test_a_capacitance_matrix_is_by_terminal_name(window):
    w = window
    comp = w.session.project.of_type(Component)[0]
    feature = {"type": "electric_potential", "selection": "Plate/Top",
               "values": {"V": {"value": 1.0, "unit": "V"}}}  # fmt: skip
    w.submit({"command": "edit", "object": str(comp.id), "ops": [
        {"op": "append", "path": "physics",
         "value": {"type": "electrostatics", "features": [feature]}}]})  # fmt: skip
    field = _global("capacitance", ["1-1"], [5e-12])
    _store_run(w, Results("palace", [StepResult(1, "stationary", 1.0,
                                                fields={"capacitance": field})]))  # fmt: skip
    panel = w.modes
    panel.refresh()
    assert panel.tabs.currentIndex() == panel.matrix_tab
    assert panel.matrix.item(0, 0).text() == "1 (Plate/Top)"
    assert panel.matrix.horizontalHeaderItem(1).text() == "1 (Plate/Top)"
