"""The Modes and matrices panel (ADR 0111 decision 6, Window → Modes and matrices), in
three tabs, each shown when the run has it:

- Modes: a row per mode with its frequency and quality factor (Palace's eigenmodes;
  structural modes have no Q), each lumped port's external Q; a double-click shows that
  mode's field in the view.
- S-parameters: a frequency sweep through ports, |S| in dB and the phase against
  frequency for the pairs ticked (ports named by their faces, numbered as Palace numbers
  them), the table beneath, Export Touchstone….
- Matrices: the capacitance or inductance matrix, by terminal name.

Read from the stored run (`post.em_results`), as MCP `em_results`. The panel's name
stays Modes and matrices rather than decision 6's "RF results": it shows structural
modes too."""

from __future__ import annotations

import csv
import math

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from puzzle.gui.choices import run_label
from puzzle.gui.theme import role

MODES = ["Mode", "Frequency", "Quality factor"]
WANTED = {"quality_factor", "capacitance", "inductance", "s_parameters"}
NAMES = {"capacitance": "Capacitance", "inductance": "Inductance"}
# the features whose order numbers a matrix's rows (`adapters.palace.output`)
TERMINALS = {"capacitance": ("electrostatics", "electric_potential"),
             "inductance": ("magnetic_fields", "surface_current")}  # fmt: skip
FIRST_PAIRS = 4  # pairs ticked when a run is shown: all up to this many, else port 1's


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


def _scale(hz: list[float]) -> tuple[str, float]:
    top = max(hz, default=0.0)
    for unit, scale in (("GHz", 1e9), ("MHz", 1e6), ("kHz", 1e3)):
        if top >= scale:
            return unit, scale
    return "Hz", 1.0


class ModesPanel(QWidget):
    def __init__(self, window) -> None:
        super().__init__()
        from puzzle.gui.solution_panel import Plot

        self.window = window
        self.found: dict = {"modes": [], "matrices": {}}
        self.names: dict[str, dict[str, str]] = {}  # ports and terminals by number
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
        self.touchstone_button = QPushButton("Export Touchstone…")
        self.touchstone_button.clicked.connect(lambda: self.export_touchstone())
        self.touchstone_button.hide()
        bar.addWidget(self.touchstone_button)
        layout.addLayout(bar)
        self.note = role(QLabel(""), "muted")
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)

        modes_page = QWidget()
        box = QVBoxLayout(modes_page)
        box.setContentsMargins(0, 4, 0, 0)
        self.modes = _table(MODES)
        self.modes.cellDoubleClicked.connect(lambda row, _c: self.show_mode(row))
        box.addWidget(self.modes, 1)
        hint = role(QLabel("Double-click a mode to show its field."), "muted")
        box.addWidget(hint)
        self.modes_tab = self.tabs.addTab(modes_page, "Modes")

        # ADR 0111 step 5: a sweep through lumped or wave ports, |S| (dB) and phase
        s_page = QWidget()
        box = QVBoxLayout(s_page)
        box.setContentsMargins(0, 4, 0, 0)
        split = QSplitter(Qt.Orientation.Horizontal)
        self.pairs = QListWidget()
        self.pairs.itemChanged.connect(lambda _item: self._plot_s())
        split.addWidget(self.pairs)
        plots = QWidget()
        stack = QVBoxLayout(plots)
        stack.setContentsMargins(0, 0, 0, 0)
        self.magnitude_plot = Plot("Frequency", "|S| (dB)")
        self.phase_plot = Plot("Frequency", "Phase (°)")
        for plot in (self.magnitude_plot, self.phase_plot):
            plot.empty = "Tick a pair of ports to plot it"
            stack.addWidget(plot, 1)
        split.addWidget(plots)
        split.setStretchFactor(1, 3)
        box.addWidget(split, 2)
        self.sparams = _table([])
        box.addWidget(self.sparams, 1)
        self.s_tab = self.tabs.addTab(s_page, "S-parameters")

        m_page = QWidget()
        box = QVBoxLayout(m_page)
        box.setContentsMargins(0, 4, 0, 0)
        self.matrix_title = QLabel("")
        box.addWidget(self.matrix_title)
        self.matrix = _table([])
        box.addWidget(self.matrix, 1)
        self.matrix_tab = self.tabs.addTab(m_page, "Matrices")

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

    def _names_of(self, run_id: str) -> dict[str, dict[str, str]]:
        """Ports and terminals by their number, "1 (Line/Near)", from the run's study's
        component as it is now; numbers alone when it has gone or no longer matches."""
        from puzzle import ports

        out: dict[str, dict[str, str]] = {"ports": {}}
        try:
            record = self.window._store().get_run(run_id)
            project = self.window.session.project
            study = project.objects.get(_uuid(record.study_id))
            comp = project.objects.get(study.component) if study is not None else None
        except Exception:
            return out
        if comp is None:
            return out
        out["ports"] = {str(p["number"]): f"{p['number']} ({p['selection']})"
                        for p in ports.listed(comp)}  # fmt: skip
        for name, (physics, kind) in TERMINALS.items():
            features = [f for ph in comp.physics if ph.type == physics
                        for f in ph.features if f.type == kind]  # fmt: skip
            out[name] = {str(k): f"{k} ({f.selection})" for k, f in enumerate(features, 1)}
        return out

    def _port(self, number: str) -> str:
        return self.names.get("ports", {}).get(number, number)

    def show_results(self) -> None:
        from puzzle.post.em_results import summary

        run_id = self.run.currentData()
        self.found = {"modes": [], "matrices": {}}
        self.names = {}
        if run_id is None:
            self.note.setText("Run a modal study, an electrostatic one on Palace, or a "
                              "frequency sweep through ports to see its modes, "
                              "capacitance matrix or S-parameters here.")  # fmt: skip
        else:
            try:  # a run deleted since it was listed is said, never a raise (PANEL-10)
                self.found = summary(self.window._store().read_results(run_id))
                self.names = self._names_of(run_id)
                self.note.setText("")
            except Exception as exc:
                self.note.setText(f"This run's modes can't be read: {exc}")
        self._show_modes(self.found["modes"])
        self._show_s_parameters(self.found.get("s_parameters") or {})
        self._show_matrices(self.found["matrices"])
        shown = [i for i in (self.modes_tab, self.s_tab, self.matrix_tab)
                 if self.tabs.isTabVisible(i)]  # fmt: skip
        self.tabs.setVisible(bool(shown))
        if shown and not self.tabs.isTabVisible(self.tabs.currentIndex()):
            self.tabs.setCurrentIndex(shown[0])

    def _show_modes(self, rows: list[dict]) -> None:
        self.tabs.setTabVisible(self.modes_tab, bool(rows))
        ports = list(dict.fromkeys(p for m in rows for p in m.get("port_q", {})))
        self.modes.setColumnCount(len(MODES) + len(ports))
        self.modes.setHorizontalHeaderLabels([*MODES, *(f"Port {self._port(p)} Q"
                                                        for p in ports)])  # fmt: skip
        self.modes.setRowCount(len(rows))
        for r, m in enumerate(rows):
            q = m["quality_factor"]
            own = m.get("port_q", {})
            cells = [str(m["mode"]), frequency_text(m["frequency_hz"]),
                     "" if q is None else f"{q:.6g}",
                     *(f"{own[p]:.6g}" if p in own else "" for p in ports)]  # fmt: skip
            for c, text in enumerate(cells):
                self.modes.setItem(r, c, QTableWidgetItem(text))
        self.modes.resizeColumnsToContents()

    def show_mode(self, row: int) -> None:
        """The mode in that row drawn in the view: the run shown, at its step."""
        run_id = self.run.currentData()
        if run_id is None or not 0 <= row < len(self.found["modes"]):
            return
        try:
            results = self.window._store().read_results(run_id)
        except Exception as exc:
            self.window.report(exc)
            return
        modal = [k for k, s in enumerate(results.steps, start=1) if s.kind == "modal"]
        if row >= len(modal):
            return
        self.window._show_run(run_id)
        self.window.results_bar.step.setValue(modal[row])

    def _pair_label(self, pair: str) -> str:
        i, j = pair.split("-")
        return f"S{i}{j}: port {self._port(i)} from port {self._port(j)}"

    def _show_s_parameters(self, table: dict) -> None:
        """The pairs to tick, the plots, and a row per frequency: |S_ij| in dB and its
        phase per pair (i answering, j excited)."""
        self.tabs.setTabVisible(self.s_tab, bool(table))
        self.touchstone_button.setVisible(bool(table))
        self.pairs.blockSignals(True)
        self.pairs.clear()
        pairs = table.get("pairs", [])
        first = pairs[0].split("-")[1] if pairs else ""
        for pair in pairs:
            item = QListWidgetItem(self._pair_label(pair))
            item.setData(Qt.ItemDataRole.UserRole, pair)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            ticked = len(pairs) <= FIRST_PAIRS or pair.split("-")[1] == first
            item.setCheckState(Qt.CheckState.Checked if ticked else Qt.CheckState.Unchecked)
            self.pairs.addItem(item)
        self.pairs.blockSignals(False)
        self._plot_s()
        if not table:
            self.sparams.setRowCount(0)
            return
        headers = ["Frequency"]
        for p in pairs:
            i, j = p.split("-")
            headers += [f"|S{i}{j}| (dB)", f"S{i}{j} phase (°)"]
        self.sparams.setColumnCount(len(headers))
        self.sparams.setHorizontalHeaderLabels(headers)
        self.sparams.setRowCount(len(table["rows"]))
        for r, row in enumerate(table["rows"]):
            cells = [frequency_text(row["frequency_hz"])]
            for p in pairs:
                cells += [f"{row['db'][p]:.4g}", f"{row['phase_deg'][p]:.4g}"]
            for c, text in enumerate(cells):
                self.sparams.setItem(r, c, QTableWidgetItem(text))
        self.sparams.resizeColumnsToContents()

    def ticked(self) -> list[str]:
        return [self.pairs.item(k).data(Qt.ItemDataRole.UserRole)
                for k in range(self.pairs.count())
                if self.pairs.item(k).checkState() == Qt.CheckState.Checked]  # fmt: skip

    def _plot_s(self) -> None:
        from puzzle.gui.solution_panel import _series_colours

        rows = (self.found.get("s_parameters") or {}).get("rows", [])
        unit, scale = _scale([r["frequency_hz"] for r in rows])
        colours = _series_colours()
        magnitude, phase = [], []
        for k, pair in enumerate(self.ticked()):
            i, j = pair.split("-")
            colour = colours[k % len(colours)]
            xs = [r["frequency_hz"] / scale for r in rows]
            magnitude.append((f"S{i}{j}", list(zip(xs, (r["db"][pair] for r in rows),
                                                   strict=True)), colour))  # fmt: skip
            phase.append((f"S{i}{j}", list(zip(xs, (r["phase_deg"][pair] for r in rows),
                                               strict=True)), colour))  # fmt: skip
        for plot, series in ((self.magnitude_plot, magnitude), (self.phase_plot, phase)):
            plot.x_label = f"Frequency ({unit})"
            plot.set_data([(n, [(x, y) for x, y in pts if math.isfinite(y)], c)
                           for n, pts, c in series])  # fmt: skip

    def _show_matrices(self, matrices: dict) -> None:
        name = next(iter(matrices), None)
        self.tabs.setTabVisible(self.matrix_tab, name is not None)
        if name is None:
            return
        grid = matrices[name]["rows"]
        n = len(grid)
        own = self.names.get(name, {})
        labels = [own.get(str(k), str(k)) if len(own) == n else str(k) for k in range(1, n + 1)]
        self.matrix_title.setText(f"{NAMES.get(name, name)} ({matrices[name]['unit']}), by "
                                  "terminal")  # fmt: skip
        self.matrix.setColumnCount(n + 1)
        self.matrix.setHorizontalHeaderLabels(["Terminal", *labels])
        self.matrix.setRowCount(n)
        for i, row in enumerate(grid):
            self.matrix.setItem(i, 0, QTableWidgetItem(labels[i]))
            for j, v in enumerate(row):
                self.matrix.setItem(i, j + 1, QTableWidgetItem(f"{v:.6g}"))
        self.matrix.resizeColumnsToContents()

    def export_touchstone(self, path: str | None = None) -> str | None:
        """The shown run's S-parameters as a Touchstone file (`post.em_results`)."""
        from puzzle.post.em_results import touchstone

        run_id = self.run.currentData()
        if run_id is None:
            return None
        try:
            ports, text = touchstone(self.window._store().read_results(run_id))
        except Exception as exc:
            self.window.report(exc)
            return None
        path = path or self.window.ask_save_path("Export Touchstone", f"ports.s{ports}p",
                                                 f"Touchstone files (*.s{ports}p)")  # fmt: skip
        if not path:
            return None
        with open(path, "w", newline="\n", encoding="utf-8") as f:
            f.write(text)
        return path

    def export(self, path: str | None = None) -> str | None:
        path = path or self.window.ask_save_path("Export modes", "modes.csv",
                                                 "CSV files (*.csv)")  # fmt: skip
        if not path:
            return None
        with open(path, "w", newline="", encoding="utf-8") as f:
            out = csv.writer(f)
            rows = self.found["modes"]
            ports = list(dict.fromkeys(p for m in rows for p in m.get("port_q", {})))
            out.writerow(["Mode", "Frequency (Hz)", "Quality factor",
                          *(f"Port {p} external Q" for p in ports)])  # fmt: skip
            for m in rows:
                own = m.get("port_q", {})
                out.writerow([m["mode"], m["frequency_hz"], m["quality_factor"],
                              *(own.get(p, "") for p in ports)])  # fmt: skip
            for name, matrix in self.found["matrices"].items():
                out.writerow([])
                out.writerow([f"{NAMES.get(name, name)} ({matrix['unit']})"])
                out.writerows(matrix["rows"])
        return path


def _uuid(text):
    from uuid import UUID

    try:
        return UUID(str(text))
    except ValueError:
        return text
