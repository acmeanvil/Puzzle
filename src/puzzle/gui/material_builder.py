"""The material builder (ADR 0020): browse the library, make or edit your materials.

Left: every library material by family, the variants under it, with a search; yours
are marked. Right: the chosen material, in tabs:

- Properties, grouped (General, Structural, Thermal, Fluid, Electromagnetic) from the
  property registry, in the display units (Settings); each may have a temperature
  table, edited in a two-column grid with its curve drawn beside it.
- Models: plasticity (hardening curves, per temperature if given), orthotropic
  elasticity, hyperelasticity, anisotropic conductivity.
- Solver keywords: a solver's own material keywords, passed through (experts).
- Sources: where the values come from.
- Completeness: for every solver and analysis it runs, what the material still lacks
  and which of its models that solver would refuse; updated as you type.

Save keeps it in your materials (never in the shipped or imported library: a library
material you change is saved as your copy). New variant starts a material that
inherits everything from the chosen one. Add to project copies it into the project
(one command, as Add material does).
"""

from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from puzzle.gui.theme import current as tokens
from puzzle.gui.theme import role
from puzzle.materials.registry import BY_KEY, GROUPS, MODELS, PROPERTIES, completeness
from puzzle.materials.registry import label as property_label

KEY = Qt.ItemDataRole.UserRole


def _units():
    from puzzle.settings import current

    return current().display_units()


def _shown(value: float, unit: str) -> tuple[float, str]:
    from puzzle.model.units import shown

    return shown(value, unit, _units())


def _display_unit(kind: str | None, si: str) -> str:
    return _units().get(kind, si) if kind else si


def _number(text: str) -> float:
    return float(text.strip().replace(",", ""))


KEPT = 0x0100 + 11  # Qt.UserRole + 11: a table cell's (text shown, value stored)


def _cell(item, text: str) -> float:
    """A table cell's number: the value stored when its text is as shown (PANEL-8)."""
    kept = item.data(KEPT) if item is not None else None
    if kept and kept[0] == item.text() and isinstance(kept[1], (int, float)):
        return float(kept[1])
    return _number(text)


class Curve(QWidget):
    """A small plot of one or more curves (x, y), with the axes' ranges and a legend,
    for checking a curve at a glance."""

    def __init__(self, x_label: str = "", y_label: str = "", log: bool = False) -> None:
        super().__init__()
        self.series: list[tuple[str, list[tuple[float, float]]]] = []
        self.x_label, self.y_label = x_label, y_label
        self.log = log  # both axes logarithmic (S-N and strain-life curves)
        self.dots: set[int] = set()  # series drawn as points only
        self.bars: set[int] = set()  # series drawn as bars
        self.dashed: set[int] = set()  # series drawn dashed (a limit line, ADR 0071)
        self.notes: list[tuple[float, float, str]] = []  # labelled points (Annotate)
        self.setMinimumSize(220, 160)

    @property
    def points(self) -> list[tuple[float, float]]:
        return self.series[0][1] if self.series else []

    def set_points(self, points, label: str = "") -> None:
        self.set_series([(label, points)] if points else [])

    def set_series(self, series, dots=(), bars=(), dashed=(), notes=()) -> None:
        """Curves as (name, points); those whose index is in `dots` are drawn as points
        only (a scatter), in `bars` as bars from zero, in `dashed` as dashed lines, the
        others joined in order of x; `notes` (x, y, text) are marked and labelled."""

        def keep(x, y):
            return math.isfinite(x) and math.isfinite(y) and (not self.log or (x > 0 and y > 0))

        self.series = [(name, [(x, y) for x, y in pts if keep(x, y)]) for name, pts in series]
        self.dots = set(dots)
        self.bars = set(bars)
        self.dashed = set(dashed)
        self.notes = [(x, y, text) for x, y, text in notes if keep(x, y)]
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt's name
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        t = tokens()
        p.fillRect(self.rect(), QColor(t.canvas))
        every = [pt for _, pts in self.series for pt in pts]
        if len(every) < 2:
            p.setPen(QColor(t.canvas_muted))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "Two points or more to plot")
            return
        tx = math.log10 if self.log else (lambda v: v)
        xs, ys = [tx(x) for x, _ in every], [tx(y) for _, y in every]
        if self.log:
            x0, x1 = math.floor(min(xs)), math.ceil(max(xs))
            y0, y1 = math.floor(min(ys) * 4) / 4, math.ceil(max(ys) * 4) / 4
        else:
            x0, x1, y0, y1 = min(xs + [0.0]), max(xs), min(ys + [0.0]), max(ys)
        x1, y1 = (x1 if x1 > x0 else x0 + 1), (y1 if y1 > y0 else y0 + 1)
        left, top, right, bottom = 56, 14, 12, 30
        w, h = self.width() - left - right, self.height() - top - bottom

        def at(x, y):
            x, y = tx(x), tx(y)
            return QPointF(left + (x - x0) / (x1 - x0) * w, top + h - (y - y0) / (y1 - y0) * h)

        def shown(v):
            return f"{10**v:.3g}" if self.log else f"{v:.4g}"

        p.setPen(QPen(QColor(t.canvas_axis), 1))
        p.drawRect(left, top, w, h)
        if self.log:  # a line per decade of cycles
            for d in range(int(x0) + 1, int(x1)):
                gx = left + (d - x0) / (x1 - x0) * w
                p.drawLine(QPointF(gx, top), QPointF(gx, top + h))
        p.setPen(QColor(t.canvas_text))
        p.drawText(4, top + 10, shown(y1))
        p.drawText(4, top + h, shown(y0))
        p.drawText(left, top + h + 16, shown(x0))
        p.drawText(left + w - 50, top + h + 16, shown(x1))
        if self.x_label:
            p.drawText(left + w // 2 - 40, top + h + 26, self.x_label)
        if self.y_label:
            p.drawText(4, top + h // 2, self.y_label)
        for k, (name, pts) in enumerate(self.series):
            series = tokens().series
            colour = QColor(series[k % len(series)])
            style = Qt.PenStyle.DashLine if k in self.dashed else Qt.PenStyle.SolidLine
            p.setPen(QPen(colour, 2, style))
            q = [at(x, y) for x, y in sorted(pts)]
            if k in self.bars:  # a bar per point, from zero, a little narrower than its gap
                xs_ = sorted(x for x, _ in pts)
                gap = min((b - a for a, b in zip(xs_, xs_[1:], strict=False)), default=1.0)
                half = max(0.35 * (at(gap, 0).x() - at(0, 0).x()), 2.0)
                base = at(0, 0).y()
                p.setBrush(colour)
                for c in q:
                    p.drawRect(QRectF(c.x() - half, min(c.y(), base), 2 * half,
                                      abs(base - c.y())))  # fmt: skip
                p.setBrush(Qt.BrushStyle.NoBrush)
                if name:
                    p.drawText(left + 10, top + 16 + 16 * k, name)
                continue
            if k not in self.dots:
                for a, b in zip(q, q[1:], strict=False):
                    p.drawLine(a, b)
            if (len(q) <= 40 or k in self.dots) and k not in self.dashed:
                for c in q:
                    p.drawEllipse(c, 2.5, 2.5)
            if name:
                p.drawText(left + 10, top + 16 + 16 * k, name)
        p.setPen(QPen(QColor(t.canvas_text), 1.5))
        for x, y, text in self.notes:
            c = at(x, y)
            p.drawEllipse(c, 4, 4)
            p.drawText(QPointF(min(c.x() + 7, left + w - 7 * len(text)), max(c.y() - 7, top + 12)),
                       text)  # fmt: skip


class TableEditor(QDialog):
    """Two columns of numbers (and the curve they make)."""

    def __init__(self, title: str, headers: tuple[str, str], rows, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.grid = QTableWidget(0, 2)
        self.grid.setHorizontalHeaderLabels(list(headers))
        self.grid.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        for a, b in rows:
            self._row(a, b)
        self._row("", "")
        self.curve = Curve()
        self.grid.itemChanged.connect(self._changed)
        add = QPushButton("Add row")
        add.clicked.connect(lambda: self._row("", ""))
        remove = QPushButton("Remove row")
        remove.clicked.connect(lambda: self.grid.removeRow(max(self.grid.currentRow(), 0)))
        self.error = QLabel("")
        role(self.error, "error")
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        body = QHBoxLayout()
        body.addWidget(self.grid, 1)
        body.addWidget(self.curve, 1)
        row = QHBoxLayout()
        row.addWidget(add)
        row.addWidget(remove)
        row.addStretch()
        layout = QVBoxLayout(self)
        layout.addLayout(body)
        layout.addLayout(row)
        layout.addWidget(self.error)
        layout.addWidget(buttons)
        self.result_rows: list[tuple[float, float]] | None = None
        self._changed()

    def _row(self, a, b) -> None:
        r = self.grid.rowCount()
        self.grid.insertRow(r)
        for c, v in enumerate((a, b)):
            item = QTableWidgetItem(f"{v:.6g}" if isinstance(v, float) else str(v))
            item.setData(KEPT, (item.text(), v))  # unedited cells give the value back whole
            self.grid.setItem(r, c, item)

    def rows(self) -> list[tuple[float, float]]:
        out = []
        for r in range(self.grid.rowCount()):
            cells = [self.grid.item(r, c) for c in (0, 1)]
            texts = [c.text().strip() if c else "" for c in cells]
            if not any(texts):
                continue
            out.append(tuple(_cell(c, t) for c, t in zip(cells, texts, strict=True)))
        return out

    def _changed(self, *_):
        try:
            self.curve.set_points(self.rows())
            self.error.setText("")
        except ValueError:
            self.error.setText("Every cell is a number")

    def _accept(self) -> None:
        try:
            self.result_rows = self.rows()
        except ValueError:
            self.error.setText("Every cell is a number")
            return
        self.accept()


class CurveBuilder(QDialog):
    """A hardening curve from a model (materials.curves.hardening): Ramberg-Osgood, the
    ASME Annex 3-D curve, or bilinear; engineering or true parameters; drawn as the
    engineering and true curves; used as the material's table (true stress against
    true plastic strain), and exportable as CSV."""

    MODELS = [
        ("Ramberg-Osgood", "ramberg_osgood"),
        ("ASME VIII-2 Annex 3-D", "asme_3d"),
        ("Bilinear", "bilinear"),
    ]

    def __init__(self, modulus=None, yield_strength=None, ultimate=None, parent=None):
        super().__init__(parent)
        from puzzle.materials.curves import Asme3DClass

        self.setWindowTitle("Curve builder")
        self.resize(900, 560)
        unit = _display_unit("pressure", "Pa")
        self.unit = unit
        self.model = QComboBox()
        for text, key in self.MODELS:
            self.model.addItem(text, key)
        self.basis = QComboBox()
        self.basis.addItem("the engineering curve", "engineering")
        self.basis.addItem("the true curve", "true")
        self.fields: dict[str, QLineEdit] = {}
        form = QFormLayout()
        form.addRow("Model", self.model)
        form.addRow("Parameters describe", self.basis)
        rows = [
            ("modulus", f"Young's modulus ({_pretty(unit)})", modulus),
            ("yield", f"Yield strength, 0.2 % ({_pretty(unit)})", yield_strength),
            ("n", "Exponent n", None),
            ("fit_stress", f"or fit through: stress ({_pretty(unit)})", None),
            ("fit_strain", "... at total strain", None),
            ("ultimate", f"Ultimate strength ({_pretty(unit)})", ultimate),
            ("tangent", f"Tangent modulus after yield ({_pretty(unit)})", None),
            ("max_stress", f"Curve to stress ({_pretty(unit)}, optional)", None),
        ]
        self.rows = {}
        from puzzle.model.units import convert

        for key, text, value in rows:
            line = QLineEdit(
                ""
                if value is None
                else f"{convert(value, 'Pa', unit):.6g}"
                if key not in ("n", "fit_strain")
                else f"{value:.6g}"
            )
            line.textChanged.connect(lambda _: self.update_curve())
            self.fields[key] = line
            form.addRow(text, line)
            self.rows[key] = line
        self.asme_class = QComboBox()
        for c in Asme3DClass:
            self.asme_class.addItem(c.label, c.name)
        form.addRow("Material class (Table 3-D.1)", self.asme_class)
        self.points = QLineEdit("25")
        form.addRow("Table points", self.points)
        self.info = QLabel("")
        self.info.setWordWrap(True)
        self.error = QLabel("")
        role(self.error, "error")
        self.error.setWordWrap(True)
        self.plot = Curve("total strain", "stress")
        self.plot.setMinimumSize(420, 320)
        self.table_plot = Curve("true plastic strain", "true stress")
        export = QPushButton("Copy table as CSV")
        export.clicked.connect(self.copy_csv)
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Use as hardening curve")
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        left = QVBoxLayout()
        left.addLayout(form)
        left.addWidget(self.info)
        left.addWidget(self.error)
        left.addStretch()
        right = QVBoxLayout()
        right.addWidget(QLabel("Stress against total strain"))
        right.addWidget(self.plot, 2)
        right.addWidget(QLabel("Hardening table: true stress against true plastic strain"))
        right.addWidget(self.table_plot, 1)
        right.addWidget(export)
        body = QHBoxLayout()
        body.addLayout(left, 1)
        body.addLayout(right, 1)
        layout = QVBoxLayout(self)
        layout.addLayout(body, 1)
        layout.addWidget(buttons)
        for w in (self.model, self.basis, self.asme_class):
            w.currentIndexChanged.connect(lambda _: self.update_curve())
        self.points.textChanged.connect(lambda _: self.update_curve())
        self.result = None
        self.update_curve()

    def _value(self, key: str, stress: bool = True):
        from puzzle.model.units import convert

        text = self.fields[key].text().strip()
        if not text:
            return None
        number = _number(text)
        return convert(number, self.unit, "Pa") if stress else number

    def update_curve(self) -> None:
        from puzzle.materials.curves import Asme3DClass, RambergOsgood, hardening

        model = self.model.currentData()
        shown = {
            "ramberg_osgood": {
                "modulus",
                "yield",
                "n",
                "fit_stress",
                "fit_strain",
                "ultimate",
                "max_stress",
            },
            "asme_3d": {"modulus", "yield", "ultimate"},
            "bilinear": {"modulus", "yield", "tangent"},
        }[model]
        for key, line in self.rows.items():
            line.setEnabled(key in shown)
        self.asme_class.setEnabled(model == "asme_3d")
        self.basis.setEnabled(model != "asme_3d")
        try:
            h = hardening(
                model,
                self._value("modulus") or 0.0,
                self._value("yield") or 0.0,
                n=self._value("n", stress=False),
                fit_stress=self._value("fit_stress"),
                fit_strain=self._value("fit_strain", stress=False),
                ultimate_strength=self._value("ultimate"),
                material_class=Asme3DClass[self.asme_class.currentData()],
                tangent_modulus=self._value("tangent"),
                basis=self.basis.currentData(),
                max_stress=self._value("max_stress"),
                points=max(int(self.points.text() or 25), 2),
            )
        except ValueError as exc:
            self.result = None
            self.error.setText(
                str(exc).replace("could not convert string to float", "not a number")
            )
            self.plot.set_points([])
            self.table_plot.set_points([])
            return
        self.error.setText("")
        self.result = h
        from puzzle.model.units import convert

        scale = convert(1.0, "Pa", self.unit)
        self.plot.set_series(
            [
                ("Engineering", [(e, s * scale) for e, s in h.engineering_curve]),
                ("True", [(e, s * scale) for e, s in h.true_curve]),
            ]
        )
        self.table_plot.set_points([(e, s * scale) for e, s in h.table])
        info = h.note
        if model == "ramberg_osgood":
            n = self._value("n", stress=False)
            ro = (
                RambergOsgood(self._value("modulus"), self._value("yield"), n)
                if n
                else RambergOsgood.fit_through(
                    self._value("modulus"),
                    self._value("yield"),
                    self._value("fit_stress"),
                    self._value("fit_strain", stress=False),
                )
            )
            if ro is not None:
                info += (
                    f"; α = {ro.alpha:.4g}, K' = {ro.strength_coefficient * scale:.4g} "
                    f"{_pretty(self.unit)}"
                )
        top = h.table[-1]
        warning = ""
        if max(e for e, _ in h.engineering_curve) > 0.2 and model != "bilinear":
            warning = (
                " Beyond about 20 % engineering strain a specimen necks, and the true curve "
                "(which assumes uniform deformation) overstates the stress: end the curve at "
                "the uniform elongation (Curve to stress)."
            )
        self.info.setText(
            f"{info}. Table: {len(h.table)} points, to {top[1] * scale:.4g} {_pretty(self.unit)} "
            f"at plastic strain {top[0]:.4g}.{warning}"
        )

    def copy_csv(self) -> None:
        from PySide6.QtWidgets import QApplication

        from puzzle.materials.curves import csv

        if self.result is not None:
            QApplication.clipboard().setText(csv(self.result.table, "Plastic strain"))
            self.info.setText(self.info.text() + " Copied.")

    def _accept(self) -> None:
        if self.result is not None:
            self.accept()


class MaterialEditor(QWidget):
    """One material's fields; `material()` builds it back (raises ValueError when a
    field is wrong, with words saying which)."""

    def __init__(self, on_change) -> None:
        super().__init__()
        self.on_change = on_change
        self.name = QLineEdit()
        self.description = QLineEdit()
        # ADR 0091 item 3: every material is filed under a group, one of the library's
        # or a new one typed here; the checks that follow a material's kind read it.
        self.group = QComboBox()
        self.group.setEditable(True)
        self.group.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.group.lineEdit().setPlaceholderText("Choose a group, or type a new one")
        self.group.setToolTip(
            "How the library files it (Carbon Steel, Aluminum, Gas…). Fatigue's steel "
            "estimate and the weld and member codes follow it"
        )
        self.family = QLabel("")
        role(self.family, "muted")
        head = QFormLayout()
        head.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        head.addRow("Name", self.name)
        head.addRow("Description", self.description)
        head.addRow("Group", self.group)
        head.addRow("Family", self.family)
        self.tabs = QTabWidget()
        self.tabs.addTab(self._properties_tab(), "Properties")
        self.tabs.addTab(self._models_tab(), "Models")
        self.tabs.addTab(self._fatigue_tab(), "Fatigue")
        self.tabs.addTab(self._composition_tab(), "Composition")
        self.keywords = QPlainTextEdit()
        self.tabs.addTab(self._keywords_tab(), "Solver keywords")
        self.sources = QPlainTextEdit()
        self.sources.setPlaceholderText("One source per line: a datasheet, a standard, a page")
        self.tabs.addTab(self.sources, "Sources")
        self.report = QTableWidget(0, 3)
        self.report.setHorizontalHeaderLabels(["Solver", "Analysis", "Status"])
        header = self.report.horizontalHeader()
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.report.verticalHeader().hide()
        self.report.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.tabs.addTab(self.report, "Completeness")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(head)
        layout.addWidget(self.tabs, 1)
        for w in (self.name, self.description):
            w.textChanged.connect(lambda _: self.on_change())
        self.group.editTextChanged.connect(lambda _: self.on_change())
        self.base = None  # the Material being edited

    # --- tabs -------------------------------------------------------------------------

    def _properties_tab(self) -> QWidget:
        page = QWidget()
        column = QVBoxLayout(page)
        self.values: dict[str, QLineEdit] = {}
        self.units: dict[str, QLabel] = {}
        self.table_buttons: dict[str, QPushButton] = {}
        self.tables: dict[str, dict] = {}
        for group in GROUPS:
            box = QGroupBox(group)
            form = QFormLayout(box)
            for p in [p for p in PROPERTIES if p.group == group]:
                line = QLineEdit()
                line.setPlaceholderText("not set")
                line.textChanged.connect(lambda _: self.on_change())
                unit = QLabel("")
                table = QPushButton("Table…")
                table.setToolTip("Values at several temperatures")
                table.clicked.connect(lambda _=False, k=p.key: self.edit_table(k))
                row = QHBoxLayout()
                row.addWidget(line, 1)
                row.addWidget(unit)
                row.addWidget(table)
                form.addRow(p.label, row)
                self.values[p.key], self.units[p.key], self.table_buttons[p.key] = line, unit, table
            column.addWidget(box)
        column.addStretch()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(page)
        return scroll

    def _models_tab(self) -> QWidget:
        page = QWidget()
        column = QVBoxLayout(page)
        self.model_on: dict[str, QCheckBox] = {}
        # Plasticity: hardening curves (one per temperature, or one for all).
        self.curves: list[dict] = []
        plastic = QGroupBox()
        pl = QVBoxLayout(plastic)
        self.model_on["plasticity"] = QCheckBox(MODELS["plasticity"])
        pl.addWidget(self.model_on["plasticity"])
        self.curve_list = QLabel("No hardening curve yet")
        builder = QPushButton("Curve builder…")
        builder.setToolTip("From Ramberg-Osgood, the ASME Annex 3-D curve, or bilinear")
        builder.clicked.connect(self.build_curve)
        edit_curve = QPushButton("Hardening curve…")
        edit_curve.setToolTip(
            "True stress against equivalent plastic strain; the first row is the yield stress at 0"
        )
        edit_curve.clicked.connect(self.edit_curve)
        row = QHBoxLayout()
        row.addWidget(self.curve_list, 1)
        row.addWidget(builder)
        row.addWidget(edit_curve)
        pl.addLayout(row)
        column.addWidget(plastic)
        self.fields: dict[str, dict[str, QLineEdit]] = {}
        for model, names in (
            (
                "orthotropic_elasticity",
                ["e1", "e2", "e3", "nu12", "nu13", "nu23", "g12", "g13", "g23"],
            ),
            (
                "hyperelasticity",
                [
                    "c10",
                    "c01",
                    "c20",
                    "c30",
                    "mu1",
                    "alpha1",
                    "mu2",
                    "alpha2",
                    "mu3",
                    "alpha3",
                    "mu",
                    "lambda_m",
                    "d1",
                ],
            ),  # fmt: skip
            (
                "johnson_cook",
                ["a", "b", "n", "c", "reference_strain_rate", "max_stress", "rate_cutoff"],
            ),
            ("failure", ["strain", "d2", "d3", "d4", "reference_strain_rate"]),
            ("anisotropic_conductivity", ["k1", "k2", "k3"]),
        ):
            box = QGroupBox()
            form = QFormLayout(box)
            self.model_on[model] = QCheckBox(MODELS[model])
            form.addRow(self.model_on[model])
            if model == "hyperelasticity":
                self.hyper_kind = QComboBox()
                for value, label in HYPER_LABELS.items():
                    self.hyper_kind.addItem(label, value)
                self.hyper_kind.currentIndexChanged.connect(lambda _: self._hyper_rows())
                self.hyper_kind.currentIndexChanged.connect(lambda _: self.on_change())
                form.addRow("Model", self.hyper_kind)
                self.hyper_form = form
            self.fields[model] = {}
            for n in names:
                line = QLineEdit()
                line.textChanged.connect(lambda _: self.on_change())
                form.addRow(_field_label(n), line)
                self.fields[model][n] = line
            if model == "hyperelasticity":
                self._hyper_rows()
                fit = QPushButton("Fit to test data…")
                fit.setToolTip("Constants from uniaxial, equibiaxial and planar tests")
                fit.clicked.connect(lambda: self.fit_constants())
                form.addRow(fit)
            column.addWidget(box)
        for box in self.model_on.values():
            box.toggled.connect(lambda _: self.on_change())
        note = QLabel(
            "A solver that can't use a model refuses the study rather than ignoring it; the "
            "Completeness tab says which."
        )
        note.setWordWrap(True)
        role(note, "muted")
        column.addWidget(note)
        column.addStretch()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(page)
        return scroll

    def _fatigue_tab(self) -> QWidget:
        """S-N curves (stress amplitude against cycles) and a strain-life model, drawn
        log-log; the fatigue tool (ADR 0026) reads them, with the material's strengths."""
        page = QWidget()
        column = QVBoxLayout(page)
        self.sn: list[dict] = []
        sn_box = QGroupBox("S-N curves (measured)")
        sn = QFormLayout(sn_box)
        self.sn_pick = QComboBox()
        self.sn_pick.currentIndexChanged.connect(self._show_sn)
        buttons = QHBoxLayout()
        for text, slot in (
            ("New curve", self.new_sn_curve),
            ("Points…", self.edit_sn_points),
            ("Remove", self.remove_sn_curve),
        ):
            b = QPushButton(text)
            b.clicked.connect(slot)
            buttons.addWidget(b)
        row = QHBoxLayout()
        row.addWidget(self.sn_pick, 1)
        row.addLayout(buttons)
        sn.addRow("Curve", row)
        self.sn_fields = {k: QLineEdit() for k in ("name", "basis", "source", "reference")}
        self.sn_fields["basis"].setPlaceholderText("R = −1, room temperature, polished")
        for key, label in (
            ("name", "Name"),
            ("basis", "Basis"),
            ("source", "Source"),
            ("reference", "Reference"),
        ):
            self.sn_fields[key].textEdited.connect(self._keep_sn)
            sn.addRow(label, self.sn_fields[key])
        self.sn_plot = Curve("Cycles to failure", "", log=True)
        sn.addRow(self.sn_plot)
        column.addWidget(sn_box)

        sl_box = QGroupBox("Strain life")
        sl = QFormLayout(sl_box)
        self.sl_model = QComboBox()
        self.sl_model.addItem("(none)", None)
        self.sl_model.addItem("Coffin-Manson-Basquin", "coffin_manson_basquin")
        self.sl_model.addItem("Langer (NUREG/CR-6909)", "langer")
        self.sl_model.currentIndexChanged.connect(self._strain_changed)
        sl.addRow("Model", self.sl_model)
        self.sl_fields = {}
        for key, label in (
            ("fatigue_strength", "σf′ fatigue strength coefficient"),
            ("strength_exponent", "b fatigue strength exponent"),
            ("fatigue_ductility", "εf′ fatigue ductility coefficient"),
            ("ductility_exponent", "c fatigue ductility exponent"),
            ("langer_a", "A"),
            ("langer_b", "B"),
            ("langer_c", "C (strain, %)"),
            ("source", "Source"),
        ):
            line = QLineEdit()
            line.textChanged.connect(self._strain_changed)
            sl.addRow(label, line)
            self.sl_fields[key] = line
        self.sl_form = sl
        self.sl_plot = Curve("Cycles to failure", "Strain amplitude", log=True)
        sl.addRow(self.sl_plot)
        column.addWidget(sl_box)
        note = QLabel(
            "Shigley's S-N line needs only the tensile strength (Properties); Coffin-Manson-"
            "Basquin takes E from Young's modulus; Langer's ln N = A − B ln(εa% − C)."
        )
        note.setWordWrap(True)
        role(note, "muted")
        column.addWidget(note)
        column.addStretch()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(page)
        return scroll

    # S-N curves --------------------------------------------------------------------------

    def _sn_names(self, select: int | None = None) -> None:
        self.sn_pick.blockSignals(True)
        self.sn_pick.clear()
        for c in self.sn:
            self.sn_pick.addItem(f"{c['name']}  ({len(c['points'])} points)")
        if self.sn:
            self.sn_pick.setCurrentIndex(len(self.sn) - 1 if select is None else select)
        self.sn_pick.blockSignals(False)
        self._show_sn()

    def _show_sn(self, *_) -> None:
        from puzzle.model.units import convert

        i = self.sn_pick.currentIndex()
        c = self.sn[i] if 0 <= i < len(self.sn) else None
        for key, line in self.sn_fields.items():
            line.setEnabled(c is not None)
            line.setText(c.get(key, "") if c else "")
        unit = _display_unit("pressure", "Pa")
        self.sn_plot.y_label = f"Stress amplitude ({_pretty(unit)})"
        self.sn_plot.set_series(
            [(c["name"], [(n, convert(v, "Pa", unit)) for n, v in c["points"]]) for c in self.sn]
        )

    def _keep_sn(self, *_) -> None:
        i = self.sn_pick.currentIndex()
        if 0 <= i < len(self.sn):
            for key, line in self.sn_fields.items():
                self.sn[i][key] = line.text().strip()
            self.sn_pick.setItemText(
                i, f"{self.sn[i]['name']}  ({len(self.sn[i]['points'])} points)"
            )
            self.on_change()

    def new_sn_curve(self) -> None:
        self.sn.append({"name": f"S-N curve {len(self.sn) + 1}", "basis": "", "points": [],
                        "source": "", "reference": ""})  # fmt: skip
        self._sn_names()
        self.edit_sn_points()

    def edit_sn_points(self) -> None:
        from puzzle.model.units import convert

        i = self.sn_pick.currentIndex()
        if not 0 <= i < len(self.sn):
            return self.new_sn_curve()
        unit = _display_unit("pressure", "Pa")
        rows = [(n, convert(v, "Pa", unit)) for n, v in self.sn[i]["points"]]
        rows = self.ask_table(
            f"{self.sn[i]['name']}: stress amplitude against cycles",
            ("Cycles to failure", f"Stress amplitude ({_pretty(unit)})"),
            rows,
        )
        if rows is None:
            return None
        self.sn[i]["points"] = [(n, convert(v, unit, "Pa")) for n, v in sorted(rows)]
        self._sn_names(i)
        self.on_change()
        return None

    def remove_sn_curve(self) -> None:
        i = self.sn_pick.currentIndex()
        if 0 <= i < len(self.sn):
            del self.sn[i]
            self._sn_names()
            self.on_change()

    # strain life ------------------------------------------------------------------------

    def _strain_changed(self, *_) -> None:
        model = self.sl_model.currentData()
        for key, line in self.sl_fields.items():
            langer = key.startswith("langer")
            show = model is not None and (key == "source" or langer == (model == "langer"))
            line.setVisible(show)
            self.sl_form.labelForField(line).setVisible(show)
        try:
            sl = self._strain_life()
        except ValueError:
            sl = None
        pts = []
        if sl is not None:
            from puzzle.materials.fatigue import StrainLife

            e = None
            try:
                e = _number(self.values["youngs_modulus"].text())
                e = _to_si_kind("pressure", e)
            except ValueError:
                e = self.base.properties["youngs_modulus"].to_si() if self.base and (
                    "youngs_modulus" in self.base.properties) else None  # fmt: skip
            if sl.model == "langer" or e:
                model_ = StrainLife(sl.model, sl.fatigue_strength, sl.strength_exponent,
                                    sl.fatigue_ductility, sl.ductility_exponent, e,
                                    sl.langer_a, sl.langer_b, sl.langer_c)  # fmt: skip
                import numpy as np

                n = np.logspace(1, 12, 23)
                with np.errstate(all="ignore"):
                    pts = list(zip(n.tolist(), model_.strain_amplitude(n).tolist(), strict=True))
        self.sl_plot.set_points(pts, self.sl_model.currentText() if pts else "")
        self.on_change()

    def _strain_life(self):
        """The strain-life model from the fields, or None; ValueError in words."""
        from puzzle.model.schema import StrainLifeModel

        model = self.sl_model.currentData()
        if model is None:
            return None
        data = {"model": model, "source": self.sl_fields["source"].text().strip()}
        for key, line in self.sl_fields.items():
            text = line.text().strip()
            if key == "source" or not text or key.startswith("langer") != (model == "langer"):
                continue
            kept = getattr(self, "kept", {}).get(("strain_life", key))
            if kept is not None and kept[0] == line.text():
                data[key] = kept[1]  # untouched: as it was (PANEL-8)
                continue
            try:
                v = _number(text)
            except ValueError:
                raise ValueError(f"Strain life: '{text}' is not a number") from None
            data[key] = _to_si_kind("pressure", v) if key == "fatigue_strength" else v
        try:
            return StrainLifeModel(**data)
        except Exception as exc:  # noqa: BLE001 - schema checks, in their own words
            raise ValueError("Strain life: " + _first_error(exc)) from None

    def _keywords_tab(self) -> QWidget:
        from puzzle.gui.choices import SOLVERS

        page = QWidget()
        column = QVBoxLayout(page)
        warn = QLabel(
            "For experts: the solver's own material keywords, written as given into that "
            "solver's input. A solver that can't place them refuses the study."
        )
        warn.setWordWrap(True)
        role(warn, "needed")
        self.keyword_solver = QComboBox()
        for key, name in SOLVERS.items():
            self.keyword_solver.addItem(name, key)
        self.keyword_texts: dict[str, str] = {}
        self.keyword_solver.currentIndexChanged.connect(lambda _: self._show_keywords())
        self.keywords.textChanged.connect(self._keep_keywords)
        column.addWidget(warn)
        column.addWidget(self.keyword_solver)
        column.addWidget(self.keywords, 1)
        return page

    def _composition_tab(self) -> QWidget:
        """What the material is made of (ADR 0112 decision 3): elements or nuclides with
        their fractions, for radiation transport (density is on the Properties tab)."""
        page = QWidget()
        column = QVBoxLayout(page)
        note = QLabel(
            "For radiation transport: one component per line, an element (Fe: natural "
            "abundances) or a nuclide (U235, Am242_m1), then its fraction or percentage "
            "(normalised when used). Density is on the Properties tab."
        )
        note.setWordWrap(True)
        role(note, "muted")
        form = QFormLayout()
        self.comp_basis = QComboBox()
        self.comp_basis.addItem("By weight", "weight")
        self.comp_basis.addItem("By atom", "atom")
        self.comp_enrichment = QLineEdit()
        self.comp_enrichment.setPlaceholderText("percent of the nuclide in its element")
        self.comp_target = QLineEdit("U235")
        self.comp_target.setToolTip("The enriched nuclide: U235 in U, Li6 or Li7 in Li ...")
        self.comp_enrich_type = QComboBox()
        self.comp_enrich_type.addItem("by weight", "weight")
        self.comp_enrich_type.addItem("by atom", "atom")
        enrich = QHBoxLayout()
        enrich.addWidget(self.comp_enrichment, 1)
        enrich.addWidget(QLabel("% of"))
        enrich.addWidget(self.comp_target)
        enrich.addWidget(self.comp_enrich_type)
        self.comp_source = QLineEdit()
        self.comp_source.setPlaceholderText("Where the numbers come from")
        form.addRow("Fractions", self.comp_basis)
        form.addRow("Enrichment", enrich)
        form.addRow("Source", self.comp_source)
        self.comp_text = QPlainTextEdit()
        self.comp_text.setPlaceholderText("Fe 70.4\nCr 19\nNi 9.25\n...")
        self.comp_basis.currentIndexChanged.connect(lambda _: self.on_change())
        for w in (self.comp_enrichment, self.comp_source, self.comp_target):
            w.textChanged.connect(lambda _: self.on_change())
        self.comp_enrich_type.currentIndexChanged.connect(lambda _: self.on_change())
        self.comp_text.textChanged.connect(self.on_change)
        column.addWidget(note)
        column.addLayout(form)
        column.addWidget(self.comp_text, 1)
        return page

    def _show_composition(self, comp) -> None:
        widgets = (self.comp_basis, self.comp_enrichment, self.comp_source, self.comp_text,
                   self.comp_target, self.comp_enrich_type)  # fmt: skip
        for w in widgets:
            w.blockSignals(True)
        self.comp_basis.setCurrentIndex(self.comp_basis.findData(comp.basis if comp else "weight"))
        self.comp_enrichment.setText(f"{comp.enrichment:g}" if comp and comp.enrichment else "")
        self.comp_source.setText(comp.source if comp else "")
        self.comp_target.setText(comp.enrichment_target if comp else "U235")
        self.comp_enrich_type.setCurrentIndex(
            self.comp_enrich_type.findData(comp.enrichment_type if comp else "weight")
        )
        lines = [f"{k} {v:.6g}" for k, v in comp.fractions.items()] if comp else []
        self.comp_text.setPlainText("\n".join(lines))
        for w in widgets:
            w.blockSignals(False)

    def _composition(self):
        """The edited composition, or None when no components are given."""
        from puzzle.model.schema import Composition

        fractions: dict[str, float] = {}
        for n, line in enumerate(self.comp_text.toPlainText().splitlines(), 1):
            parts = line.replace(",", " ").replace(":", " ").split()
            if not parts:
                continue
            if len(parts) != 2:
                raise ValueError(f"Composition line {n}: give a component and its fraction")
            try:
                fractions[parts[0]] = _number(parts[1])
            except ValueError:
                raise ValueError(f"Composition line {n}: '{parts[1]}' is not a number") from None
        if not fractions:
            return None
        text = self.comp_enrichment.text().strip()
        try:
            enrichment = _number(text) if text else None
        except ValueError:
            raise ValueError(f"Composition: enrichment '{text}' is not a number") from None
        try:
            return Composition(
                basis=self.comp_basis.currentData(),
                fractions=fractions,
                enrichment=enrichment,
                enrichment_target=self.comp_target.text().strip() or "U235",
                enrichment_type=self.comp_enrich_type.currentData(),
                source=self.comp_source.text().strip(),
            )
        except Exception as exc:  # noqa: BLE001 - the schema's check, in words
            raise ValueError(f"Composition: {_first_error(exc)}") from None

    def _show_keywords(self) -> None:
        self.keywords.blockSignals(True)
        self.keywords.setPlainText(self.keyword_texts.get(self.keyword_solver.currentData(), ""))
        self.keywords.blockSignals(False)

    def _keep_keywords(self) -> None:
        self.keyword_texts[self.keyword_solver.currentData()] = self.keywords.toPlainText()
        self.on_change()

    # --- loading and building -----------------------------------------------------------

    def load(self, material, family: str = "") -> None:
        """Show a Material (SI inside, display units shown)."""
        self.base = material
        widgets = [self.name, self.description, self.group, *self.values.values()]
        for w in widgets:
            w.blockSignals(True)
        self.name.setText(material.name)
        self.description.setText(material.description)
        from puzzle.materials.groups import known

        self.group.clear()
        self.group.addItems(list(known()))
        self.group.setCurrentText(material.info.get("group", ""))
        self.family.setText(family or "(a family of its own)")
        from puzzle.model.units import convert

        self.kept = {}  # field -> (text shown, value stored): unedited, kept (PANEL-8)
        for key, line in self.values.items():
            p = BY_KEY[key]
            unit = _display_unit(p.kind, p.unit)
            self.units[key].setText(_pretty(unit))
            q = material.properties.get(key)
            if q is None:
                line.setText("")
            else:  # in the unit labelled, whatever it was stored in (PANEL-3)
                v = convert(q.value, q.unit, unit)
                line.setText(f"{v:.6g}")
                self.kept[("property", key)] = (line.text(), q)
        self.tables = {
            k: {
                "unit": t.unit,
                "points": list(t.curve()),
                "reference_temperature": t.reference_temperature,
            }
            for k, t in material.tables.items()
        }
        self._table_labels()
        m = material.models
        self.curves = (
            [{"temperature": c.temperature, "points": list(c.points)} for c in m.plasticity.curves]
            if m.plasticity
            else []
        )
        self.model_on["plasticity"].setChecked(m.plasticity is not None)
        for model, fields in self.fields.items():
            data = getattr(m, model)
            self.model_on[model].setChecked(data is not None)
            for n, line in fields.items():
                unused = model == "hyperelasticity" and data is not None and (
                    n not in HYPER_FIELDS[data.model])  # fmt: skip
                if data is None or unused:
                    line.setText("")
                    continue
                line.setText(f"{_to_display(n, getattr(data, n)):.6g}")
                if data is not None:
                    self.kept[(model, n)] = (line.text(), getattr(data, n))
        if m.hyperelasticity is not None:
            self.hyper_kind.setCurrentIndex(self.hyper_kind.findData(m.hyperelasticity.model))
        self._hyper_rows()
        self._curve_label()
        self.keyword_texts = dict(material.solver_keywords)
        self._show_keywords()
        self._show_composition(getattr(material, "composition", None))
        self.sn = [c.model_dump(mode="json") for c in material.fatigue.sn_curves]
        for c in self.sn:
            c["points"] = [tuple(p) for p in c["points"]]
        self._sn_names(0 if self.sn else None)
        sl = material.fatigue.strain_life
        self.sl_model.blockSignals(True)
        self.sl_model.setCurrentIndex(self.sl_model.findData(sl.model if sl else None))
        self.sl_model.blockSignals(False)
        for key, line in self.sl_fields.items():
            line.blockSignals(True)
            value = getattr(sl, key, None) if sl else None
            if key == "fatigue_strength" and value is not None:
                value = _shown(value, "Pa")[0]
            line.setText("" if value is None else (value if key == "source" else f"{value:.6g}"))
            if value is not None and key != "source":
                self.kept[("strain_life", key)] = (line.text(), getattr(sl, key))
            line.blockSignals(False)
        self._strain_changed()
        self.sources.setPlainText("\n".join(material.sources))
        for w in widgets:
            w.blockSignals(False)
        self.on_change()

    def _hyper_rows(self) -> None:
        """Show the chosen strain energy's constants only."""
        names = HYPER_FIELDS[self.hyper_kind.currentData()]
        for n, line in self.fields.get("hyperelasticity", {}).items():
            self.hyper_form.setRowVisible(line, n in names)

    def material(self):
        """The edited Material; ValueError (in words) when a field is wrong."""
        from puzzle.model.schema import (
            Material,
            MaterialModels,
            PropertyTable,
            Quantity,
            TablePoint,
        )
        from puzzle.model.units import convert

        properties = {}
        kept = getattr(self, "kept", {})
        for key, line in self.values.items():
            text = line.text().strip()
            if not text:
                continue
            p = BY_KEY[key]
            if kept.get(("property", key), ("",))[0] == line.text():
                properties[key] = kept[("property", key)][1]  # untouched: as it was
                continue
            try:
                value = _number(text)
            except ValueError:
                raise ValueError(f"{p.label}: '{text}' is not a number") from None
            unit = _display_unit(p.kind, p.unit)
            properties[key] = Quantity(value=convert(value, unit, p.unit), unit=p.unit)
        tables = {
            k: PropertyTable(
                unit=t["unit"],
                reference_temperature=t.get("reference_temperature"),
                points=[TablePoint(temperature=a, value=b) for a, b in t["points"]],
            )
            for k, t in self.tables.items()
            if t["points"]
        }
        models = {}
        if self.model_on["plasticity"].isChecked():
            if not self.curves:
                raise ValueError("Plasticity: give its hardening curve (Hardening curve…)")
            models["plasticity"] = {"curves": self.curves}
        for model, fields in self.fields.items():
            if not self.model_on[model].isChecked():
                continue
            data = {}
            for n, line in fields.items():
                text = line.text().strip()
                if model == "hyperelasticity" and (
                    not text or n not in HYPER_FIELDS[self.hyper_kind.currentData()]
                ):
                    continue  # unused or empty: 0, and the model's check says what it needs
                if not text and model == "failure" and n != "strain":
                    continue  # D2-D4 and ε̇0 left empty: their defaults
                if kept.get((model, n), ("",))[0] == line.text() and text:
                    data[n] = kept[(model, n)][1]  # untouched: as it was (PANEL-8)
                    continue
                try:
                    data[n] = _to_si(n, _number(text))
                except ValueError:
                    raise ValueError(
                        f"{MODELS[model]}: {_field_label(n)} is not a number"
                    ) from None
            if model == "hyperelasticity":
                data["model"] = self.hyper_kind.currentData()
            models[model] = data
        try:
            return Material(
                name=self.name.text().strip() or "Material",
                description=self.description.text().strip(),
                info=self._info(),
                properties=properties,
                tables=tables,
                sources=[s for s in self.sources.toPlainText().splitlines() if s.strip()],
                models=MaterialModels(**models),
                solver_keywords={k: v for k, v in self.keyword_texts.items() if v.strip()},
                fatigue=self._fatigue(),
                composition=self._composition(),
            )
        except ValueError as exc:
            raise ValueError(
                str(exc)
                if str(exc).startswith(("S-N", "Strain", "Composition"))
                else _first_error(exc)
            ) from None
        except Exception as exc:  # noqa: BLE001 - schema checks, in their own words
            raise ValueError(_first_error(exc)) from None

    def _info(self) -> dict:
        """The material's info with the group shown: the type follows a group changed
        (the library's for that group, else what the group's name says, else Other)."""
        from puzzle.materials.groups import type_for

        info = dict(self.base.info) if self.base else {}
        group = self.group.currentText().strip()
        if not group:
            info.pop("group", None)
        elif group != info.get("group"):
            info["group"], info["type"] = group, type_for(group)
        return info

    def _fatigue(self):
        from puzzle.model.schema import FatigueData, SnCurve

        curves = []
        for c in self.sn:
            if len(c["points"]) < 2:
                raise ValueError(f"S-N curve '{c['name']}': give two points or more (Points…)")
            try:
                curves.append(SnCurve(**c))
            except Exception as exc:  # noqa: BLE001
                raise ValueError(f"S-N curve '{c['name']}': {_first_error(exc)}") from None
        return FatigueData(sn_curves=curves, strain_life=self._strain_life())

    # --- tables and curves ---------------------------------------------------------------

    def edit_table(self, key: str) -> None:
        p = BY_KEY[key]
        t = self.tables.get(key, {"unit": p.unit, "points": []})
        rows = [(a - 273.15, b) for a, b in t["points"]]
        rows = self.ask_table(
            f"{p.label} against temperature",
            ("Temperature (°C)", f"{p.label} ({_pretty(t['unit'])})"),
            rows,
        )
        if rows is None:
            return
        self.tables[key] = {**t, "points": [(a + 273.15, b) for a, b in rows]}
        self._table_labels()
        self.on_change()

    def edit_curve(self) -> None:
        from puzzle.model.units import convert

        unit = _display_unit("pressure", "Pa")
        at = self._curve_to_edit()
        if at is None:
            return
        current = self.curves[at]["points"] if self.curves else []
        rows = [(e, convert(s, "Pa", unit)) for e, s in current]
        temperature = self.curves[at].get("temperature") if self.curves else None
        title = "Hardening curve" + (f" at {temperature - 273.15:g} °C"
                                     if temperature is not None else "")  # fmt: skip
        rows = self.ask_table(
            title, ("Equivalent plastic strain", f"True stress ({_pretty(unit)})"), rows
        )
        if rows is None:
            return
        points = [(e, convert(s, unit, "Pa")) for e, s in rows]
        shown = [(e, convert(s, "Pa", unit)) for e, s in current]
        if [tuple(r) for r in rows] == [tuple(r) for r in shown]:
            points = list(current)  # unedited: as it was
        # The one curve edited, its temperature and the others kept (PANEL-7).
        if not self.curves:
            self.curves = [{"temperature": None, "points": points}] if points else []
        elif points:
            self.curves[at] = {**self.curves[at], "points": points}
        else:
            del self.curves[at]
        self.model_on["plasticity"].setChecked(bool(self.curves))
        self._curve_label()
        self.on_change()

    def _curve_to_edit(self) -> int | None:
        """Which hardening curve to edit: the only one, or the temperature chosen."""
        if len(self.curves) <= 1:
            return 0
        window = self.window()
        choices = [(f"{c['temperature'] - 273.15:g} °C" if c.get("temperature") is not None
                    else "Any temperature", str(i)) for i, c in enumerate(self.curves)]  # fmt: skip
        from puzzle.gui.quick_form import Ask, QuickForm

        form = QuickForm("Hardening curve", [Ask("curve", "Temperature", choices=choices)],
                         parent=window)  # fmt: skip
        run = getattr(self, "run_dialog", None) or (lambda d: bool(d.exec()))
        return int(form.values()["curve"]) if run(form) else None

    def build_curve(self) -> None:
        """The curve builder, started from the material's modulus and strengths."""

        def si(key):
            q = self.base.properties.get(key) if self.base else None
            text = self.values[key].text().strip()
            if text:
                from puzzle.model.units import convert

                p = BY_KEY[key]
                return convert(_number(text), _display_unit(p.kind, p.unit), p.unit)
            return q.to_si() if q else None

        try:
            args = (si("youngs_modulus"), si("yield_strength"), si("tensile_strength"))
        except ValueError:
            args = (None, None, None)
        built = self.ask_curve(*args)
        if built is None:
            return
        self.curves = [{"temperature": None, "points": built.table}]
        self.model_on["plasticity"].setChecked(True)
        if built.note not in self.sources.toPlainText():
            self.sources.appendPlainText(f"Hardening curve: {built.note}")
        self._curve_label()
        self.on_change()

    def fit_constants(self) -> None:
        """Fit to test data…: the fitted strain energy's constants into the fields (the
        exact values kept behind the six digits shown), and a line in the sources."""
        fitted = self.ask_fit(self.hyper_kind.currentData())
        if fitted is None:
            return
        h, note = fitted
        if not hasattr(self, "kept"):
            self.kept = {}
        self.model_on["hyperelasticity"].setChecked(True)
        self.hyper_kind.setCurrentIndex(self.hyper_kind.findData(h.model))
        for n, line in self.fields["hyperelasticity"].items():
            if n not in HYPER_FIELDS[h.model] or (h.model == "ogden" and getattr(h, n) == 0
                                                   and n != "d1"):  # fmt: skip
                line.setText("")
                continue
            line.setText(f"{_to_display(n, getattr(h, n)):.6g}")
            self.kept[("hyperelasticity", n)] = (line.text(), getattr(h, n))
        if note not in self.sources.toPlainText():
            self.sources.appendPlainText(note)
        self._hyper_rows()
        self.on_change()

    def ask_fit(self, model: str):
        """(the fitted Hyperelasticity, a note for the sources), or None (tests replace
        this)."""
        from puzzle.gui.hyperelastic_fit import HyperelasticFit

        dialog = HyperelasticFit(model, self)
        return (dialog.result, dialog.note()) if dialog.exec() else None

    def ask_curve(self, modulus, yield_strength, ultimate):
        """The curve builder's result (materials.curves.Hardening), or None (tests
        replace this)."""
        dialog = CurveBuilder(modulus, yield_strength, ultimate, self)
        return dialog.result if dialog.exec() else None

    def ask_table(self, title, headers, rows):
        """The table editor's rows, or None if cancelled (tests replace this)."""
        dialog = TableEditor(title, headers, rows, self)
        return dialog.result_rows if dialog.exec() else None

    def _table_labels(self) -> None:
        for key, button in self.table_buttons.items():
            n = len(self.tables.get(key, {}).get("points", []))
            button.setText(f"Table ({n})…" if n else "Table…")

    def _curve_label(self) -> None:
        from puzzle.model.units import convert

        if not self.curves:
            self.curve_list.setText("No hardening curve yet")
            return
        pts = self.curves[0]["points"]
        unit = _display_unit("pressure", "Pa")
        y = convert(pts[0][1], "Pa", unit)
        extra = f", {len(self.curves)} temperatures" if len(self.curves) > 1 else ""
        self.curve_list.setText(f"Yield {y:.4g} {_pretty(unit)}, {len(pts)} points{extra}")

    def show_report(self) -> str | None:
        """Fill the Completeness tab; returns the error that stops building, if any."""
        from puzzle.gui.choices import solver_label

        try:
            material = self.material()
        except ValueError as exc:
            self.report.setRowCount(0)
            return str(exc)
        rows = completeness(material) + fatigue_completeness(material)
        self.report.setRowCount(len(rows))
        for i, r in enumerate(rows):
            if r["refused"]:
                status = "Refuses " + ", ".join(MODELS[m].lower() for m in r["refused"])
            elif r["missing"]:
                status = "Needs " + ", ".join(property_label(k).lower() for k in r["missing"])
            else:
                status = "Complete"
            if "status" in r:
                status = r["status"]
            solver = r["solver"] if r["solver"] == "Fatigue tool" else solver_label(r["solver"])
            for c, text in enumerate((solver, r["analysis"], status)):
                item = QTableWidgetItem(text)
                if c == 2:
                    item.setForeground(
                        QColor(tokens().done if status == "Complete" else tokens().needed)
                    )
                self.report.setItem(i, c, item)
        return None


class MaterialBuilder(QDialog):
    def __init__(self, window=None, parent=None) -> None:
        super().__init__(parent)
        from puzzle.materials.store import LibraryStore

        self.window = window
        self.store = LibraryStore()
        self.setWindowTitle("Material builder")
        self.resize(1100, 720)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search the library")
        self.search.textChanged.connect(lambda _: self.list())
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setSelectionMode(QTreeWidget.SelectionMode.ExtendedSelection)
        self.tree.currentItemChanged.connect(lambda *_: self._chosen())
        new, variant, delete, drop, twins, undo = (
            QPushButton("New"),
            QPushButton("New variant"),
            QPushButton("Remove mine"),
            QPushButton("Remove from library"),
            QPushButton("Find duplicates…"),
            QPushButton("Undo"),
        )
        variant.setToolTip("A material that inherits everything from the chosen one")
        delete.setToolTip("Your copy removed: the library's material shows again")
        drop.setToolTip(
            "The selected materials gone from your library (Ctrl- or Shift-click picks "
            "several); they stay gone when the library is imported again"
        )
        twins.setToolTip("Materials whose values are all the same, to remove the extra ones")
        new.clicked.connect(self.new)
        variant.clicked.connect(self.new_variant)
        delete.clicked.connect(self.remove)
        drop.clicked.connect(lambda: self.remove_from_library())
        twins.clicked.connect(self.find_duplicates)
        undo.clicked.connect(self.undo)
        left = QVBoxLayout()
        left.addWidget(self.search)
        left.addWidget(self.tree, 1)
        buttons = QGridLayout()  # two by two: the labels stay whole
        for i, b in enumerate((new, variant, delete, drop, twins, undo)):
            buttons.addWidget(b, i // 2, i % 2)
        left.addLayout(buttons)
        self.editor = MaterialEditor(self._edited)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        save, add, close = (
            QPushButton("Save to my materials"),
            QPushButton("Add to project"),
            QPushButton("Close"),
        )
        save.clicked.connect(self.save)
        add.clicked.connect(self.add_to_project)
        add.setEnabled(window is not None and getattr(window, "session", None) is not None)
        close.clicked.connect(self.close_builder)
        bottom = QHBoxLayout()
        bottom.addWidget(self.status, 1)
        for b in (save, add, close):
            bottom.addWidget(b)
        right = QVBoxLayout()
        right.addWidget(self.editor, 1)
        body = QHBoxLayout()
        lw = QWidget()
        lw.setLayout(left)
        lw.setFixedWidth(320)
        body.addWidget(lw)
        body.addLayout(right, 1)
        layout = QVBoxLayout(self)
        layout.addLayout(body, 1)
        layout.addLayout(bottom)
        self.key: str | None = None  # the library key being edited (None: new)
        self.parent_key: str | None = None
        self.dirty = False  # edits not saved anywhere yet (PANEL-33)
        self._loading = False
        self.list()

    # --- the library ---------------------------------------------------------------------

    def list(self, select: str | None = None) -> None:
        fill_library(self.tree, self.search.text(), set(self.store.mine()), select)

    def _chosen(self) -> None:
        from puzzle.materials import _library, library_material

        item = self.tree.currentItem()
        if item is None or item.data(0, KEY) is None:  # a heading (type, group, alloy)
            return
        if item.data(0, KEY) == self.key and not self.dirty:
            return
        if not self.may_discard():  # back to the material being edited
            self.tree.blockSignals(True)
            self.list(select=self.key)
            self.tree.blockSignals(False)
            return
        self.key = item.data(0, KEY)
        self.parent_key = _library()[self.key].get("parent")
        family = _library()[self.parent_key]["name"] if self.parent_key else ""
        self._load(library_material(self.key), f"a variant of {family}" if family else "")

    def _load(self, material, family: str = "") -> None:
        self._loading = True
        try:
            self.editor.load(material, family)
        finally:
            self._loading = False
        self.dirty = False

    def may_discard(self) -> bool:
        """Unsaved edits are dropped only when the user says so (PANEL-33)."""
        if not self.dirty:
            return True
        name = self.editor.name.text().strip() or "this material"
        return self.ask_yes("Unsaved changes",
                            f"Discard the changes to {name}? They are in neither your "
                            "materials nor the project.")  # fmt: skip

    def ask_yes(self, title: str, text: str) -> bool:
        """A yes or no question (tests replace this)."""
        from PySide6.QtWidgets import QMessageBox

        reply = QMessageBox.question(self, title, text)
        return reply == QMessageBox.StandardButton.Yes

    def close_builder(self) -> None:
        if self.may_discard():
            self.accept()

    def reject(self) -> None:  # Esc and the title bar's close ask the same
        if self.may_discard():
            super().reject()

    def _edited(self) -> None:
        if not self._loading:
            self.dirty = True
        problem = self.editor.show_report()
        self.status.setText(problem or "")
        role(self.status, "error" if problem else "plain")

    # --- actions -------------------------------------------------------------------------

    def new(self) -> None:
        from puzzle.model.schema import Material

        if not self.may_discard():
            return
        self.key, self.parent_key = None, None
        self.tree.clearSelection()
        self._load(Material(name="New material"))

    def new_variant(self) -> None:
        from puzzle.materials import library_material

        if self.key is None:
            self.status.setText("Choose the material to make a variant of")
            return
        if not self.may_discard():
            return
        base = library_material(self.key)
        base.name = f"{base.name} (variant)"
        family = self.parent_key or self.key
        self.key, self.parent_key = None, family
        self._load(base, f"a variant of {library_material(family).name}")

    def save(self) -> str | None:
        """Into your materials: a new key from the name, or the key being edited (a
        library material edited becomes your copy). Returns the key saved."""
        from puzzle.errors import PuzzleError
        from puzzle.materials.store import entry_of, key_for

        try:
            material = self.editor.material()
        except ValueError as exc:
            self.status.setText(str(exc))
            return None
        if not self._grouped(material):
            return None
        key = self.key or self._free_key(key_for(material.name))
        entry = entry_of(material, self.parent_key)
        if self.parent_key:  # a variant keeps only what differs from its family
            entry = _differences(entry, self.parent_key)
        try:
            self.store.save(key, entry)
        except PuzzleError as exc:
            self.status.setText(exc.message)
            return None
        self.key = key
        self.dirty = False
        self.status.setText(f"Saved '{material.name}' to your materials")
        self.tree.blockSignals(True)
        self.list(select=key)
        self.tree.blockSignals(False)
        return key

    def _grouped(self, material) -> bool:
        """A material is saved or added with a group (ADR 0091 item 3), or the status
        line asks for one."""
        if material.info.get("group"):
            return True
        self.status.setText("Group: choose one, or type a new one (fatigue's steel "
                            "estimate and the weld and member codes follow it)")  # fmt: skip
        role(self.status, "error")
        return False

    def _free_key(self, base: str) -> str:
        from puzzle.materials import _library

        key, n = base, 2
        while key in _library():
            key, n = f"{base}_{n}", n + 1
        return key

    def remove(self) -> None:
        if self.key is None or self.key not in self.store.mine():
            self.status.setText("Only your own materials can be removed")
            return
        self.store.remove(self.key)
        self.status.setText("Removed (Undo brings it back)")
        self.list(select=self.key)

    def selected_keys(self) -> list[str]:
        """The materials picked in the tree (headings left out)."""
        keys = {i.data(0, KEY) for i in self.tree.selectedItems()} - {None}
        return sorted(keys) or ([self.key] if self.key else [])

    def remove_from_library(self, keys: list[str] | None = None) -> list[str]:
        """Materials gone from the library (imported, generic or yours), as one Undo."""
        from puzzle.errors import PuzzleError
        from puzzle.materials import _library
        from puzzle.model.schema import Material

        keys = keys if keys is not None else self.selected_keys()
        if not keys:
            self.status.setText("Choose the materials to remove")
            return []
        names = [_library()[k]["name"] for k in keys if k in _library()]
        shown = ", ".join(names[:5]) + (f" and {len(names) - 5} more" if len(names) > 5 else "")
        question = (
            f"Remove {shown} from your material library?\n\n"
            "Projects keep their own copies. Undo brings them back."
        )
        if not self.confirm(question):
            return []
        try:
            done = self.store.remove_from_library(keys)
        except PuzzleError as exc:
            self.status.setText(exc.message)
            return []
        self.key = self.parent_key = None
        self._load(Material(name="New material"))
        self.status.setText(f"Removed {len(done)} from the library (Undo brings them back)")
        self.list()
        return done

    def confirm(self, text: str) -> bool:
        """Asks before removing (tests replace this)."""
        answer = QMessageBox.question(self, "Remove materials", text)
        return answer == QMessageBox.StandardButton.Yes

    def find_duplicates(self) -> None:
        dialog = self.duplicates_dialog()
        if dialog.exec() and dialog.ticked():
            self.remove_from_library(dialog.ticked())

    def duplicates_dialog(self):
        """The dialog to show (tests replace this)."""
        return Duplicates(self)

    def undo(self) -> None:
        key = self.store.undo()
        self.status.setText("Undone" if key else "Nothing to undo")
        self.list(select=key)

    def add_to_project(self) -> None:
        """A copy in the project, as one command."""
        from puzzle.commands.model import Create

        if self.window is None or self.window.session is None:
            return
        try:
            material = self.editor.material()
        except ValueError as exc:
            self.status.setText(str(exc))
            return
        if not self._grouped(material):
            return
        data = material.model_dump(mode="json", exclude={"id"})
        if self.window.submit(Create(kind="material", data=data)) is not None:
            self.dirty = False
            self.status.setText(f"Added '{material.name}' to the project")


class Duplicates(QDialog):
    """Materials whose values are all the same, a group each (`materials.duplicates`):
    tick the ones to remove; nothing is ticked to start with."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        from puzzle.materials import _library, duplicates

        lib = _library()
        self.setWindowTitle("Duplicate materials")
        self.resize(640, 520)
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        groups = duplicates()
        for keys in groups:
            head = QTreeWidgetItem(self.tree, [f"Same values ({len(keys)})"])
            head.setData(0, KEY, None)
            for key in keys:
                source = lib[key].get("info", {}).get("source", "")
                text = lib[key]["name"] + (f"   ({source})" if source else "")
                item = QTreeWidgetItem(head, [text])
                item.setData(0, KEY, key)
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(0, Qt.CheckState.Unchecked)
            head.setExpanded(True)
        intro = QLabel(
            f"{len(groups)} groups of materials have the same values. Often that is right "
            "(one grade under several standards, alloys with the same minimum properties); "
            "tick the ones you don't want, then Remove ticked. Undo in the builder brings "
            "them back."
            if groups
            else "No two materials in your library have the same values."
        )
        intro.setWordWrap(True)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        self.remove = buttons.addButton("Remove ticked", QDialogButtonBox.ButtonRole.AcceptRole)
        self.remove.setEnabled(bool(groups))
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(intro)
        layout.addWidget(self.tree, 1)
        layout.addWidget(buttons)

    def items(self) -> list[QTreeWidgetItem]:
        root = self.tree.invisibleRootItem()
        return [
            root.child(g).child(i)
            for g in range(root.childCount())
            for i in range(root.child(g).childCount())
        ]

    def tick(self, keys) -> None:
        for item in self.items():
            if item.data(0, KEY) in keys:
                item.setCheckState(0, Qt.CheckState.Checked)

    def ticked(self) -> list[str]:
        return [i.data(0, KEY) for i in self.items() if i.checkState(0) == Qt.CheckState.Checked]


def fill_library(
    tree: QTreeWidget, text: str = "", mine: set[str] = frozenset(), select: str | None = None
) -> None:
    """The library as headings to open: type, group, series and alloy (materials.tree),
    each family with its variants under it. A search shows only what matches, opened."""
    from puzzle.materials import _library, families, search_library
    from puzzle.materials import tree as filed

    lib = _library()
    wanted = set(search_library(text)) if text else None
    variants = families()
    tree.blockSignals(True)
    tree.clear()
    headings: dict[tuple[str, ...], QTreeWidgetItem] = {}
    chosen = None

    def heading(path: tuple[str, ...]) -> QTreeWidgetItem:
        if path not in headings:
            parent = heading(path[:-1]) if len(path) > 1 else tree.invisibleRootItem()
            item = QTreeWidgetItem(parent, [path[-1]])
            item.setData(0, KEY, None)
            font = item.font(0)
            font.setBold(len(path) <= 2)
            item.setFont(0, font)
            headings[path] = item
        return headings[path]

    def title(key: str) -> str:
        return f"{lib[key]['name']}  (mine)" if key in mine else lib[key]["name"]

    for path, family in filed():
        keys = [family, *variants.get(family, [])]
        if wanted is not None and not wanted & set(keys):
            continue
        top = QTreeWidgetItem(heading(path), [title(family)])
        top.setData(0, KEY, family)
        chosen = top if family == select else chosen
        for v in variants.get(family, []):
            item = QTreeWidgetItem(top, [title(v)])
            item.setData(0, KEY, v)
            chosen = item if v == select else chosen
    if wanted is not None:
        tree.expandAll()
    else:  # the types open, the rest closed: a few headings, not a long column
        for path, item in headings.items():
            item.setExpanded(len(path) == 1)
    for path, item in headings.items():  # how many materials each heading holds
        n = _count(item)
        item.setText(0, f"{path[-1]}  ({n})")
    tree.blockSignals(False)
    if chosen is not None:
        parent = chosen.parent()
        while parent is not None:
            parent.setExpanded(True)
            parent = parent.parent()
        tree.setCurrentItem(chosen)


def _count(item: QTreeWidgetItem) -> int:
    n = 0
    for i in range(item.childCount()):
        child = item.child(i)
        n += _count(child) if child.data(0, KEY) is None else 1 + child.childCount()
    return n


class MaterialPicker(QDialog):
    """Add material: the library grouped as in the builder, with a search."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Add material from the library")
        self.resize(520, 600)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search: a name, a group (Aluminum), a specification")
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.search.textChanged.connect(lambda t: fill_library(self.tree, t))
        self.tree.itemDoubleClicked.connect(lambda *_: self._accept())
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText("Add")
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(self.search)
        layout.addWidget(self.tree, 1)
        layout.addWidget(buttons)
        self.key: str | None = None
        fill_library(self.tree)

    def _accept(self) -> None:
        item = self.tree.currentItem()
        if item is None or item.data(0, KEY) is None:
            return  # a heading: open it instead
        self.key = item.data(0, KEY)
        self.accept()


def fatigue_completeness(material) -> list[dict]:
    """The Completeness tab's fatigue rows: which life models the material supports."""
    p, f = material.properties, material.fatigue
    rows = []

    def row(analysis, missing):
        status = "Complete" if not missing else "Needs " + missing
        rows.append({"solver": "Fatigue tool", "analysis": analysis, "status": status,
                     "refused": [], "missing": []})  # fmt: skip

    row("Shigley's S-N line", "" if "tensile_strength" in p else "tensile strength")
    row("Measured S-N curve", "" if f.sn_curves else "an S-N curve (Fatigue tab)")
    if f.strain_life is None:
        row("Strain life", "a strain-life model (Fatigue tab)")
    else:
        e = f.strain_life.model == "langer" or "youngs_modulus" in p
        row("Strain life", "" if e else "Young's modulus")
    return rows


def _to_si_kind(kind: str, value: float) -> float:
    """A number typed in the display unit of `kind`, in SI."""
    from puzzle.model.units import DIMENSIONS, convert

    si = DIMENSIONS[kind][1]
    return convert(value, _display_unit(kind, si), si)


def _differences(entry: dict, parent: str) -> dict:
    """A variant's entry: only what differs from its family (it inherits the rest)."""
    from puzzle.materials import library_entry

    family = library_entry(parent)
    out = {"name": entry["name"], "parent": parent}
    for part in ("properties", "tables", "info", "models", "solver_keywords", "fatigue"):
        changed = {k: v for k, v in entry.get(part, {}).items() if family.get(part, {}).get(k) != v}
        if changed:
            out[part] = changed
    if entry.get("description") and entry["description"] != family.get("description"):
        out["description"] = entry["description"]
    if entry.get("sources") and entry["sources"] != family.get("sources"):
        out["sources"] = entry["sources"]
    return out


HYPER_LABELS = {
    "neo_hookean": "Neo-Hookean",
    "mooney_rivlin": "Mooney-Rivlin",
    "yeoh": "Yeoh",
    "ogden": "Ogden",
    "arruda_boyce": "Arruda-Boyce",
}
# Each strain energy's constants (ADR 0111), the rest hidden and stored as 0
HYPER_FIELDS = {
    "neo_hookean": ("c10", "d1"),
    "mooney_rivlin": ("c10", "c01", "d1"),
    "yeoh": ("c10", "c20", "c30", "d1"),
    "ogden": ("mu1", "alpha1", "mu2", "alpha2", "mu3", "alpha3", "d1"),
    "arruda_boyce": ("mu", "lambda_m", "d1"),
}

FIELD_LABELS = {
    "e1": "E1",
    "e2": "E2",
    "e3": "E3",
    "nu12": "ν12",
    "nu13": "ν13",
    "nu23": "ν23",
    "g12": "G12",
    "g13": "G13",
    "g23": "G23",
    "c10": "C10",
    "c01": "C01",
    "c20": "C20",
    "c30": "C30",
    "mu1": "μ1",
    "alpha1": "α1",
    "mu2": "μ2",
    "alpha2": "α2",
    "mu3": "μ3",
    "alpha3": "α3",
    "mu": "μ",
    "lambda_m": "Locking stretch λm",
    "d1": "D1 (1/Pa; 0 incompressible)",
    # Johnson–Cook (ADR 0085): (A + B εpⁿ)(1 + C ln(ε̇/ε̇0))
    "a": "A (yield stress)",
    "b": "B (hardening)",
    "n": "n (hardening exponent)",
    "c": "C (strain rate)",
    "reference_strain_rate": "Reference strain rate (1/s)",
    "max_stress": "Largest flow stress (0: none)",
    "rate_cutoff": "Strain-rate filter (Hz; 0: none)",
    # failure (ADR 0085 step 5): εf = (D1 + D2 exp(D3 σ*))(1 + D4 ln(ε̇/ε̇0))
    "strain": "Failure strain D1",
    "d2": "D2 (triaxiality)",
    "d3": "D3 (triaxiality exponent)",
    "d4": "D4 (strain rate)",
    "k1": "k1",
    "k2": "k2",
    "k3": "k3",
}
# Model fields in a kind of unit (shown in the display units; stored in SI).
FIELD_KINDS = {
    **dict.fromkeys(
        [
            "e1",
            "e2",
            "e3",
            "g12",
            "g13",
            "g23",
            "c10",
            "c01",
            "c20",
            "c30",
            "mu1",
            "mu2",
            "mu3",
            "mu",
            "a",
            "b",
            "max_stress",
        ],  # fmt: skip
        ("pressure", "Pa"),
    ),
    **dict.fromkeys(["k1", "k2", "k3"], ("conductivity", "W/(m*K)")),
}


def _field_label(name: str) -> str:
    label = FIELD_LABELS.get(name, name)
    if name in FIELD_KINDS:
        kind, si = FIELD_KINDS[name]
        label += f" ({_pretty(_display_unit(kind, si))})"
    return label


def _to_display(name: str, value: float) -> float:
    from puzzle.model.units import convert

    if name not in FIELD_KINDS:
        return value
    kind, si = FIELD_KINDS[name]
    return convert(value, si, _display_unit(kind, si))


def _to_si(name: str, value: float) -> float:
    from puzzle.model.units import convert

    if name not in FIELD_KINDS:
        return value
    kind, si = FIELD_KINDS[name]
    return convert(value, _display_unit(kind, si), si)


def _pretty(unit: str) -> str:
    from puzzle.model.units import pretty

    return "" if unit == "dimensionless" else pretty(unit)


def _first_error(exc) -> str:
    """A schema error's first message, without Pydantic's framing."""
    errors = getattr(exc, "errors", None)
    if callable(errors):
        e = errors()[0]
        return str(e.get("msg", exc)).removeprefix("Value error, ")
    return str(exc)
