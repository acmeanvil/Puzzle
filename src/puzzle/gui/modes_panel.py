"""The Modes and matrices panel (ADR 0111, Window → Modes and matrices): for a run with
modes, one row per mode with its frequency and quality factor (Palace's eigenmodes;
structural modes have no Q); for a run with matrices, each matrix by terminal (Palace's
capacitance and inductance). Read from the stored run (`post.em_results`), as MCP `em_results`."""

from __future__ import annotations

import csv

from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from puzzle.gui.choices import run_label
from puzzle.gui.theme import role

MODES = ["Mode", "Frequency", "Quality factor"]
WANTED = {"quality_factor", "capacitance", "inductance"}
NAMES = {"capacitance": "Capacitance", "inductance": "Inductance"}


def _table(headers) -> QTableWidget:
    t = QTableWidget(0, len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.verticalHeader().hide()
    t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    return t


def frequency_text(hz: float) -> str:
    for unit, scale in (("GHz", 1e9), ("MHz", 1e6), ("kHz", 1e3)):
        if hz >= scale:
            return f"{hz / scale:.7g} {unit}"
    return f"{hz:.6g} Hz"


class ModesPanel(QWidget):
    def __init__(self, window) -> None:
        super().__init__()
        self.window = window
        self.found: dict = {"modes": [], "matrices": {}}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        bar = QHBoxLayout()
        self.run = QComboBox()
        self.run.currentIndexChanged.connect(lambda _i: self.show_results())
        self.export_button = QPushButton("Export CSV…")
        self.export_button.clicked.connect(lambda: self.export())
        bar.addWidget(QLabel("Run"))
        bar.addWidget(self.run, 1)
        bar.addWidget(self.export_button)
        layout.addLayout(bar)
        self.note = role(QLabel(""), "muted")
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        self.modes = _table(MODES)
        layout.addWidget(self.modes, 1)
        self.matrix_title = QLabel("")
        layout.addWidget(self.matrix_title)
        self.matrix = _table([])
        layout.addWidget(self.matrix, 1)

    def refresh(self) -> None:
        """Completed runs with modes or matrices, newest first."""
        session = self.window.session
        if session is None:
            return
        chosen = self.run.currentData()
        self.run.blockSignals(True)
        self.run.clear()
        try:
            store = self.window._store()
            runs = [r for r in store.runs() if r.status == "completed"]
        except Exception:  # no results yet
            runs = []
        for r in sorted(runs, key=lambda r: r.recorded_at, reverse=True):
            try:
                steps = store.outline(r.run_id).steps
            except Exception:
                continue
            names = {f for s in steps for f in s.fields}
            kinds = {s.kind for s in steps}
            if names & WANTED or "modal" in kinds:
                self.run.addItem(run_label(r), r.run_id)
        found = self.run.findData(chosen)
        self.run.setCurrentIndex(found if found >= 0 else 0)
        self.run.blockSignals(False)
        self.show_results()

    def show_results(self) -> None:
        from puzzle.post.em_results import summary

        run_id = self.run.currentData()
        self.found = {"modes": [], "matrices": {}}
        if run_id is None:
            self.note.setText("Run a modal study, or an electrostatic one on Palace, to see "
                              "its modes or capacitance matrix here.")  # fmt: skip
        else:
            try:  # a run deleted since it was listed is said, never a raise (PANEL-10)
                self.found = summary(self.window._store().read_results(run_id))
                self.note.setText("")
            except Exception as exc:
                self.note.setText(f"This run's modes can't be read: {exc}")
        rows = self.found["modes"]
        self.modes.setVisible(bool(rows))
        self.modes.setRowCount(len(rows))
        for r, m in enumerate(rows):
            q = m["quality_factor"]
            cells = [str(m["mode"]), frequency_text(m["frequency_hz"]),
                     "" if q is None else f"{q:.6g}"]  # fmt: skip
            for c, text in enumerate(cells):
                self.modes.setItem(r, c, QTableWidgetItem(text))
        self.modes.resizeColumnsToContents()
        matrices = self.found["matrices"]
        name = next(iter(matrices), None)
        self.matrix.setVisible(name is not None)
        self.matrix_title.setVisible(name is not None)
        if name is None:
            return
        grid = matrices[name]["rows"]
        n = len(grid)
        self.matrix_title.setText(f"{NAMES.get(name, name)} ({matrices[name]['unit']}), by "
                                  "terminal")  # fmt: skip
        self.matrix.setColumnCount(n + 1)
        self.matrix.setHorizontalHeaderLabels(["Terminal", *(str(j) for j in range(1, n + 1))])
        self.matrix.setRowCount(n)
        for i, row in enumerate(grid):
            self.matrix.setItem(i, 0, QTableWidgetItem(str(i + 1)))
            for j, v in enumerate(row):
                self.matrix.setItem(i, j + 1, QTableWidgetItem(f"{v:.6g}"))
        self.matrix.resizeColumnsToContents()

    def export(self, path: str | None = None) -> str | None:
        path = path or self.window.ask_save_path("Export modes", "modes.csv",
                                                 "CSV files (*.csv)")  # fmt: skip
        if not path:
            return None
        with open(path, "w", newline="", encoding="utf-8") as f:
            out = csv.writer(f)
            out.writerow(["Mode", "Frequency (Hz)", "Quality factor"])
            for m in self.found["modes"]:
                out.writerow([m["mode"], m["frequency_hz"], m["quality_factor"]])
            for name, matrix in self.found["matrices"].items():
                out.writerow([])
                out.writerow([f"{NAMES.get(name, name)} ({matrix['unit']})"])
                out.writerows(matrix["rows"])
        return path
