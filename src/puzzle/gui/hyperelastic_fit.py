"""Fit to test data… (ADR 0111): a rubber's strain-energy constants from its uniaxial,
equibiaxial and planar tests, by `puzzle.materials.hyperfit`.

Each test is pasted (two columns: strain, stress; a header's "[unit]" names the stress's
unit) or loaded from a CSV; the strain and stress kinds and the stress unit are shared.
Fit draws the tests as points and the fitted strain energy as lines, with each test's R²,
its RMS relative error and the stretches where it is stable (Drucker); Use these constants
hands the material back to the builder.
"""

from __future__ import annotations

import numpy as np
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
)

from puzzle.gui.theme import role
from puzzle.materials import hyperfit

STRESS_UNITS = ("MPa", "kPa", "Pa", "psi", "ksi", "N/mm^2")
STRAINS = [("Engineering strain", "engineering"), ("Stretch", "stretch"),
           ("True (logarithmic) strain", "true")]  # fmt: skip
STRESSES = [("Nominal (engineering) stress", False), ("True stress", True)]
ERRORS = [("Relative (small strains count as much)", True), ("Absolute", False)]
D1_WAYS = [("Incompressible (D1 = 0)", "none"), ("From Poisson's ratio", "poisson"),
           ("D1 as typed (1/Pa)", "d1")]  # fmt: skip


class HyperelasticFit(QDialog):
    """Test data in, a fitted Hyperelasticity out (`result`), or None when cancelled."""

    def __init__(self, model: str = "mooney_rivlin", parent=None) -> None:
        super().__init__(parent)
        from puzzle.gui.material_builder import HYPER_LABELS, Curve

        self.setWindowTitle("Fit hyperelastic constants to test data")
        self.resize(980, 640)
        self.result = None
        self.fitted: hyperfit.Fit | None = None
        self.model = QComboBox()
        for value, label in HYPER_LABELS.items():
            self.model.addItem(label, value)
        self.model.setCurrentIndex(max(self.model.findData(model), 0))
        self.terms = QComboBox()
        for n in (1, 2, 3):
            self.terms.addItem(f"{n} term{'s' if n > 1 else ''}", n)
        self.terms.setCurrentIndex(1)
        self.strain = _combo(STRAINS)
        self.stress = _combo(STRESSES)
        self.unit = QComboBox()
        self.unit.addItems(STRESS_UNITS)
        self.error = _combo(ERRORS)
        self.d1_way = _combo(D1_WAYS)
        self.d1_value = QLineEdit()
        self.d1_value.setPlaceholderText("e.g. 0.49, or D1 in 1/Pa")
        form = QFormLayout()
        form.addRow("Strain energy", self.model)
        form.addRow("Ogden terms", self.terms)
        form.addRow("First column", self.strain)
        form.addRow("Second column", self.stress)
        form.addRow("Stress unit (unless a header names it)", self.unit)
        form.addRow("Error measured", self.error)
        form.addRow("Compressibility", self.d1_way)
        form.addRow("Poisson's ratio or D1", self.d1_value)
        self.model.currentIndexChanged.connect(lambda _: self._rows())
        self.d1_way.currentIndexChanged.connect(lambda _: self._rows())
        self.form = form
        self.tests: dict[str, QPlainTextEdit] = {}
        left = QVBoxLayout()
        left.addLayout(form)
        for mode in hyperfit.MODES:
            box = QGroupBox(f"{hyperfit.MODE_LABELS[mode]} test")
            inner = QVBoxLayout(box)
            text = QPlainTextEdit()
            text.setPlaceholderText("strain, stress per line (paste from a spreadsheet)")
            text.setMaximumHeight(90)
            load = QPushButton("Load CSV…")
            load.clicked.connect(lambda _=False, m=mode: self.load(m))
            inner.addWidget(text)
            inner.addWidget(load)
            self.tests[mode] = text
            left.addWidget(box)
        fit = QPushButton("Fit")
        fit.clicked.connect(lambda: self.fit())
        left.addWidget(fit)
        self.plot = Curve("stretch", "nominal stress")
        self.plot.setMinimumSize(440, 320)
        self.report = QLabel("")
        self.report.setWordWrap(True)
        self.message = QLabel("")
        self.message.setWordWrap(True)
        role(self.message, "error")
        right = QVBoxLayout()
        right.addWidget(self.plot, 1)
        right.addWidget(self.report)
        right.addWidget(self.message)
        body = QHBoxLayout()
        body.addLayout(left, 1)
        body.addLayout(right, 1)
        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        self.ok = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.ok.setText("Use these constants")
        self.ok.setEnabled(False)
        self.buttons.accepted.connect(self._accept)
        self.buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(body)
        layout.addWidget(self.buttons)
        self._rows()

    def _rows(self) -> None:
        self.form.setRowVisible(self.terms, self.model.currentData() == "ogden")
        self.form.setRowVisible(self.d1_value, self.d1_way.currentData() != "none")
        self.ok.setEnabled(False)  # a changed choice needs a new fit

    def load(self, mode: str) -> None:
        path, _ = QFileDialog.getOpenFileName(self, f"{hyperfit.MODE_LABELS[mode]} test",
                                              "", "Test data (*.csv *.txt *.dat)")  # fmt: skip
        if path:
            with open(path, encoding="utf-8-sig") as f:
                self.tests[mode].setPlainText(f.read())

    def curves(self) -> list[hyperfit.TestCurve]:
        out = []
        for mode, text in self.tests.items():
            if text.toPlainText().strip():
                out.append(hyperfit.read_curve(
                    text.toPlainText(), mode, stress_unit=self.unit.currentText(),
                    strain_kind=self.strain.currentData(),
                    true_stress=self.stress.currentData()))  # fmt: skip
        if not out:
            raise ValueError("Paste or load at least one test")
        return out

    def fit(self) -> hyperfit.Fit | None:
        from puzzle.model.units import parse_number

        self.message.setText("")
        self.ok.setEnabled(False)
        try:
            curves = self.curves()
            way, d1, poisson = self.d1_way.currentData(), None, None
            if way != "none":
                value = parse_number(self.d1_value.text(), "Poisson's ratio or D1")
                d1, poisson = (value, None) if way == "d1" else (None, value)
            self.fitted = hyperfit.fit(curves, self.model.currentData(),
                                       terms=self.terms.currentData(),
                                       relative=self.error.currentData(), d1=d1,
                                       poisson=poisson)  # fmt: skip
        except ValueError as exc:
            self.fitted = None
            self.message.setText(str(exc))
            return None
        self._show(curves)
        self.ok.setEnabled(True)
        return self.fitted

    def _show(self, curves) -> None:
        from puzzle.model.units import convert, pretty

        unit = self.unit.currentText()
        h = self.fitted.material
        scale = convert(1.0, "Pa", unit)

        def points(xs, ys):
            return [(float(x), float(y) * scale) for x, y in zip(xs, ys, strict=True)]

        series, dots = [], []
        for c in curves:
            label = hyperfit.MODE_LABELS[c.mode]
            dots.append(len(series))
            series.append((f"{label} test", points(c.stretch, c.stress)))
            s = np.linspace(min(c.stretch.min(), 1.0), c.stretch.max(), 80)
            series.append((f"{label} fit", points(s, hyperfit.nominal_stress(h, c.mode, s))))
        self.plot.y_label = f"nominal stress ({pretty(unit)})"
        self.plot.set_series(series, dots=dots)
        lines = [_constants(h, unit)]
        for c in curves:
            lo, hi = self.fitted.stable[c.mode]
            lines.append(
                f"{hyperfit.MODE_LABELS[c.mode]}: R² {self.fitted.r2[c.mode]:.5f}, RMS error "
                f"{100 * self.fitted.error[c.mode]:.2f} %, stable from a stretch of "
                f"{lo:.3g} to {hi:.3g}"
            )
        lines += [f"Warning: {w}" for w in self.fitted.warnings]
        self.report.setText("\n".join(lines))

    def note(self) -> str:
        """A line for the material's sources: what it was fitted to."""
        f = self.fitted
        tests = ", ".join(f"{m} (R² {r:.4f})" for m, r in f.r2.items())
        return f"{f.material.label()} constants fitted to test data: {tests}"

    def _accept(self) -> None:
        if self.fitted is None:
            return
        self.result = self.fitted.material
        self.accept()


def _combo(items) -> QComboBox:
    box = QComboBox()
    for text, value in items:
        box.addItem(text, value)
    return box


def _constants(h, unit: str) -> str:
    from puzzle.gui.material_builder import FIELD_LABELS, HYPER_FIELDS
    from puzzle.model.units import convert, pretty

    parts = []
    for n in HYPER_FIELDS[h.model]:
        value = getattr(h, n)
        if n == "d1":
            parts.append(f"D1 {value:.4g} 1/Pa")
        elif n.startswith(("c", "mu")):
            if h.model == "ogden" and value == 0:
                continue
            parts.append(f"{FIELD_LABELS[n]} {convert(value, 'Pa', unit):.5g} {pretty(unit)}")
        elif not (h.model == "ogden" and value == 0):
            parts.append(f"{FIELD_LABELS[n]} {value:.5g}")
    return h.label() + ": " + ", ".join(parts)
