"""Model → Cracks (ADR 0111): a crack added or edited in one form and one Edit, removed,
and its G and K along each front read from a run (`puzzle.cracks`, as MCP `crack_add`
and `crack_results`)."""

from __future__ import annotations

import re

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QLabel,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from puzzle import cracks
from puzzle.commands.model import Edit, EditOp
from puzzle.errors import PuzzleError
from puzzle.gui.quick_form import Ask
from puzzle.gui.theme import role
from puzzle.model.schema import Component, Crack, Quantity
from puzzle.model.units import parse_number, parse_quantity

SHAPES = [("Rectangle", "rectangle"), ("Ellipse", "ellipse")]
INTRO = (
    "A flat crack meshed open in a solid part: a rectangle or an ellipse at its centre, "
    "its normal pointing into the upper lip, its length along the axis and its width "
    "across. Whatever lies outside the part is cut away, so an edge crack is a rectangle "
    "running past the faces it opens on. Its front must be open and smooth: an embedded "
    "crack is cut by a symmetry plane. Solved on Code_Aster in a static step with "
    "second-order elements."
)


def _vector(text: str, what: str) -> tuple[float, float, float]:
    """Three numbers typed as "1, 0, 0" or "1 0 0"; ValueError in words."""
    parts = [p for p in re.split(r"[;,\s]+", text.strip()) if p]
    if len(parts) != 3:
        raise ValueError(f"{what}: type three numbers, x, y, z")
    return tuple(parse_number(p, what) for p in parts)  # type: ignore[return-value]


def _shown_vector(v, scale: float = 1.0) -> str:
    return ", ".join(f"{x * scale:.6g}" for x in v)


def _quantity(q: Quantity | None, unit: str) -> str:
    return "" if q is None else f"{q.value:g} {q.unit}" if q.unit != unit else f"{q.value:g}"


def _unique(comp: Component) -> str:
    names = {c.name for c in comp.cracks}
    return next(n for n in (f"Crack {k}" if k > 1 else "Crack" for k in range(1, 999))
                if n not in names)  # fmt: skip


def _crack(comp: Component, v: dict) -> Crack:
    """The form's values as a crack; ValueError or PuzzleError in words."""
    from puzzle.settings import current, length_unit

    unit = current().display_units()["length"]
    _shown, per_metre = length_unit()

    def size(key: str, what: str) -> Quantity:
        try:
            value, typed = parse_quantity(v[key], unit, "length")
        except ValueError as exc:
            raise ValueError(f"{what}: {exc}") from None
        return Quantity(value=value, unit=typed)

    name = v["name"].strip()
    if not name:
        raise ValueError("give the crack a name")
    length, width = size("length", "length"), size("width", "width")
    if length.to_si() <= 0 or width.to_si() <= 0:
        raise ValueError("its length and width must be more than zero")
    front = size("front_size", "front size") if v["front_size"].strip() else None
    if front is not None and front.to_si() <= 0:
        raise ValueError("the front's element size must be more than zero, or empty")
    centre = tuple(x / per_metre for x in _vector(v["centre"], "centre"))
    return cracks.made(comp, dict(
        name=name, part=v["part"], shape=v["shape"], centre=centre,
        normal=_vector(v["normal"], "normal"), axis=_vector(v["axis"], "axis"),
        length=length, width=width, front_size=front))  # fmt: skip


def add_crack(window, comp: Component, now: Crack | None = None):
    """One form: the crack's place, shape and sizes; one Edit of the component's cracks.
    With `now`, that crack edited in place."""
    from puzzle.settings import current, length_unit

    solids = [p.name for p in comp.parts]
    if not solids:
        window.statusBar().showMessage(f"{comp.name} has no parts to put a crack in", 8000)
        return None
    unit = current().display_units()["length"]
    shown, per_metre = length_unit()
    asks = [
        Ask("name", "Name", kind="text", default=now.name if now else _unique(comp)),
        Ask("part", "In the part", choices=[(p, p) for p in solids],
            default=now.part if now else solids[0]),
        Ask("shape", "Shape", choices=SHAPES, default=now.shape if now else "rectangle"),
        Ask("centre", f"Centre, x, y, z ({shown})", kind="text",
            default=_shown_vector(now.centre, per_metre) if now else "0, 0, 0"),
        Ask("normal", "Normal (into the upper lip)", kind="text",
            default=_shown_vector(now.normal) if now else "0, 0, 1"),
        Ask("axis", "Axis (along its length, in its plane)", kind="text",
            default=_shown_vector(now.axis) if now else "1, 0, 0"),
        Ask("length", f"Length along the axis ({shown})", kind="text",
            default=_quantity(now.length, unit) if now else "",
            help="A rectangle's side or an ellipse's diameter"),
        Ask("width", f"Width across it ({shown})", kind="text",
            default=_quantity(now.width, unit) if now else ""),
        Ask("front_size", f"Element size at the front ({shown})", kind="text",
            default=_quantity(now.front_size, unit) if now else "",
            help="Empty: a tenth of the crack's depth"),
    ]  # fmt: skip

    def check(v):
        try:
            crack = _crack(comp, v)
        except (ValueError, PuzzleError) as exc:
            return str(exc)
        if crack.name != (now.name if now else None) and crack.name in {
                c.name for c in comp.cracks}:  # fmt: skip
            return f"{comp.name} has a crack named '{crack.name}' already"
        return None

    got = window.ask_form(f"{'Edit' if now else 'Add'} crack in {comp.name}", asks,
                          intro=INTRO, check=check, help_key="cracks")  # fmt: skip
    if got is None:
        return None
    crack = _crack(comp, got)
    ops = cracks.set_ops(comp, crack, replacing=now.name if now else None)
    return window.submit(Edit(object=str(comp.id), ops=[EditOp(**op) for op in ops]))


def _pick(window, comp: Component, title: str) -> Crack | None:
    if not comp.cracks:
        window.statusBar().showMessage(
            f"{comp.name} has no cracks: Model → Cracks → Add crack… first", 8000)  # fmt: skip
        return None
    if len(comp.cracks) == 1:
        return comp.cracks[0]
    name = window.choose(title, "Crack", [(c.name, c.name) for c in comp.cracks])
    return next((c for c in comp.cracks if c.name == name), None)


def edit_crack(window, comp: Component):
    crack = _pick(window, comp, f"Edit a crack in {comp.name}")
    return None if crack is None else add_crack(window, comp, crack)


def remove_crack(window, comp: Component):
    crack = _pick(window, comp, f"Remove a crack from {comp.name}")
    if crack is None:
        return None
    ops = cracks.set_ops(comp, removing=crack.name)
    return window.submit(Edit(object=str(comp.id), ops=[EditOp(**op) for op in ops]))


# --- results -----------------------------------------------------------------------------


def runs_with_cracks(window) -> list:
    """Completed runs whose results hold `crack_front`, newest first."""
    try:
        store = window._store()
        runs = [r for r in store.runs() if r.status == "completed"]
    except Exception:  # no results yet
        return []
    out = []
    for r in sorted(runs, key=lambda r: r.recorded_at, reverse=True):
        try:
            if any(f == "crack_front" for f, _loc, _c in store.field_catalog(r.run_id)):
                out.append(r)
        except Exception:
            continue
    return out


def _table(headers: list[str]) -> QTableWidget:
    t = QTableWidget(0, len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.verticalHeader().hide()
    t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    return t


class CrackResults(QDialog):
    """Each front's K and G (mean, least, greatest) and, below, the selected front's
    points along it, in the display units."""

    def __init__(self, window, record, fronts: list[dict]) -> None:
        from puzzle.gui.choices import run_label
        from puzzle.model.units import to_display

        super().__init__(window)
        self.setWindowTitle(f"Crack results: {run_label(record)}")
        self.fronts = fronts
        _v, self.k_unit = to_display([0.0], "stress_intensity")
        _v, self.g_unit = to_display([0.0], "force_per_length")
        _v, self.l_unit = to_display([0.0], "length")
        layout = QVBoxLayout(self)
        note = role(
            QLabel(
                "K_II and K_III are in each front's own frame (ahead of the front, toward the "
                "upper lip), so a centre crack's two ends read opposite K_II. K falls off where "
                "a front meets a free face: quote the middle or the mean. G outer is G on a "
                "ring further out: close to G when the mesh is fine enough."
            ),
            "muted",
        )
        note.setWordWrap(True)
        layout.addWidget(note)
        split = QSplitter(Qt.Orientation.Vertical)
        k, g = self.k_unit, self.g_unit
        self.table = _table(["Crack", "Front", "Points", f"K_I ({k})", f"K_II ({k})",
                             f"K_III ({k})", f"G ({g})", "G outer / G"])  # fmt: skip
        self.along = _table([f"s ({self.l_unit})", f"K_I ({k})", f"K_II ({k})",
                             f"K_III ({k})", f"G ({g})"])  # fmt: skip
        split.addWidget(self.table)
        split.addWidget(self.along)
        layout.addWidget(split, 1)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        buttons.accepted.connect(self.accept)
        layout.addWidget(buttons)
        self.table.itemSelectionChanged.connect(self._points)
        self._fill()
        self.resize(820, 520)

    def _show(self, value: float, kind: str) -> float:
        from puzzle.model.units import to_display

        return float(to_display([value], kind)[0][0])

    def _fill(self) -> None:
        self.table.setRowCount(len(self.fronts))
        for r, f in enumerate(self.fronts):

            def span(c, kind, f=f):
                m, lo, hi = (self._show(f[c][x], kind) for x in ("mean", "min", "max"))
                return f"{m:.4g} ({lo:.4g} to {hi:.4g})"

            g = f["G"]["mean"]
            cells = [f["crack"], str(f["front"]), str(f["points"]),
                     span("K_I", "stress_intensity"), span("K_II", "stress_intensity"),
                     span("K_III", "stress_intensity"), span("G", "force_per_length"),
                     f"{f['G_outer']['mean'] / g:.4f}" if g else ""]  # fmt: skip
            for c, text in enumerate(cells):
                self.table.setItem(r, c, QTableWidgetItem(text))
        self.table.resizeColumnsToContents()
        if self.fronts:
            self.table.selectRow(0)

    def _points(self) -> None:
        rows = {i.row() for i in self.table.selectedItems()}
        f = self.fronts[min(rows)] if rows else None
        along = (f or {}).get("along", [])
        self.along.setRowCount(len(along))
        kinds = [("s", "length"), ("K_I", "stress_intensity"), ("K_II", "stress_intensity"),
                 ("K_III", "stress_intensity"), ("G", "force_per_length")]  # fmt: skip
        for r, p in enumerate(along):
            for c, (key, kind) in enumerate(kinds):
                self.along.setItem(r, c, QTableWidgetItem(f"{self._show(p[key], kind):.5g}"))
        self.along.resizeColumnsToContents()


def show_results(window):
    """A run with crack results (the newest, or chosen), its fronts in a window."""
    from puzzle.gui.choices import run_label
    from puzzle.model.schema import Study

    runs = runs_with_cracks(window)
    if not runs:
        window.statusBar().showMessage(
            "No run has crack results yet: solve a study with a crack on Code_Aster", 8000
        )
        return None
    record = runs[0] if len(runs) == 1 else None
    if record is None:
        chosen = window.choose("Crack results", "Run", [(run_label(r), r.run_id) for r in runs])
        record = next((r for r in runs if r.run_id == chosen), None)
        if record is None:
            return None
    project, store = window.session.project, window._store()
    try:  # a run whose study or component changed since is said, never a raise
        study = next(o for o in project.of_type(Study) if str(o.id) == record.study_id)
        names = [c.name for c in project.get(study.component, Component).cracks]
        fronts = cracks.fronts(names, store.read_results(record.run_id), points=True)
    except (StopIteration, KeyError, PuzzleError) as exc:
        window.statusBar().showMessage(f"That run's cracks can't be read: {exc}", 8000)
        return None
    dialog = CrackResults(window, record, fronts)
    window.run_dialog(dialog)
    return dialog
