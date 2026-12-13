"""The main window: model tree, properties, 3D view, output, and (next) the agent.

Every change goes through the project's `Session` as a command (ADR 0015), so edits
made here are undoable and logged like a script's or an agent's. The window watches
history.jsonl, so changes another client makes (an agent over MCP, the CLI) show up.
"""

from __future__ import annotations

import copy
import datetime
import json
import threading
from pathlib import Path

from PySide6.QtCore import QFileSystemWatcher, QSize, Qt, QTimer
from PySide6.QtGui import QAction, QKeySequence, QPainter
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLayout,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from puzzle.commands import Session
from puzzle.commands.model import AddLibraryMaterial, Edit, EditOp, RunStudy
from puzzle.errors import PuzzleError
from puzzle.gui.agent_panel import AgentPanel
from puzzle.gui.properties import PropertiesPanel
from puzzle.gui.stack import ShownStack
from puzzle.gui.tasks import Task, start
from puzzle.gui.theme import role
from puzzle.gui.tree import ROLE, ModelTree, Node
from puzzle.gui.viewport import Viewport
from puzzle.mesh.mesh import Mesh
from puzzle.model.schema import (
    Component,
    ConstructionGeometry,
    CoordinateSystem,
    Geometry,
    ImportedField,
    ResultDefinition,
    ResultProbe,
    Study,
)
from puzzle.project.layout import HISTORY, RESULTS_DIR, WORK_DIR
from puzzle.results.model import Results
from puzzle.results.store import ResultStore

CONTEXT_NAMES = {
    "model": "Model",
    "geometry": "Geometry",
    "sketch": "Sketch",
    "mesh": "Mesh",
    "results": "Results",
    "schematic": "Schematic",
}


class ElidedLabel(QLabel):
    """A one-line label that never asks for width: long text (many picked names) is
    cut with an ellipsis, in full in its tooltip. A plain QLabel's minimum width is its
    text's, which made the view push the docks aside."""

    def __init__(self, text: str = "") -> None:
        super().__init__(text)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

    def setText(self, text: str) -> None:  # noqa: N802 (Qt's name)
        super().setText(text)
        self.setToolTip(text)

    def minimumSizeHint(self) -> QSize:  # noqa: N802
        return QSize(0, super().minimumSizeHint().height())

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(0, super().sizeHint().height())

    def paintEvent(self, _event) -> None:  # noqa: N802
        rect = self.contentsRect()
        shown = self.fontMetrics().elidedText(
            self.text(), Qt.TextElideMode.ElideRight, rect.width()
        )
        painter = QPainter(self)
        painter.drawText(rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, shown)


class ResultsBar(QWidget):
    """Which result to show (every one the run's fields give: total deformation, its
    components, equivalent and principal stresses, ...), the step, and deformation."""

    def minimumSizeHint(self):  # noqa: N802 - Qt's name
        from PySide6.QtCore import QSize

        return QSize(300, super().minimumSizeHint().height())

    def __init__(self, on_change, on_axes=None) -> None:
        super().__init__()
        row = QHBoxLayout(self)
        row.setContentsMargins(6, 2, 6, 2)
        self.field = QComboBox()  # the result: data is a post.quantities key
        self.field.setMinimumWidth(240)
        self.items: dict = {}
        # ADR 0049: components along a coordinate system's axes (global unless chosen).
        self.axes = QComboBox()
        self.axes.addItem("Global", None)
        self.axes.setToolTip(
            "Components along a coordinate system's axes: in a cylindrical system the "
            "normal stress along θ is the hoop stress"
        )
        self.step = QSpinBox()
        self.deform = QCheckBox("Deformed")
        self.deform.setChecked(True)
        self.title = ElidedLabel("")
        role(self.title, "muted")
        self.labels: dict[str, QLabel] = {}
        for label, widget in (("Result", self.field), ("In axes", self.axes), ("Step", self.step)):
            self.labels[label] = QLabel(label)
            row.addWidget(self.labels[label])
            row.addWidget(widget)
        # Hidden with its control while there is no coordinate system (UX-19).
        self.labels["In axes"].setVisible(False)
        self.axes.setVisible(False)
        # Its width comes from the window: never wider than the view lets it be (UX-1).
        row.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        row.addWidget(self.deform)
        # Animation (ADR 0038): over the deformation, or over the steps when there are
        # several; saved as a GIF.
        self.play = QPushButton("▶ Animate")
        self.play.setCheckable(True)
        self.save_gif = QPushButton("Save GIF…")
        row.addWidget(self.play)
        row.addWidget(self.save_gif)
        row.addWidget(self.title, 1)
        # ADR 0033: a result made before the model changed says so, with a way back.
        self.stale = QLabel("")
        role(self.stale, "needed")
        self.rerun = QPushButton("Run again")
        for w in (self.stale, self.rerun):
            row.addWidget(w)
            w.hide()
        self.field.currentIndexChanged.connect(lambda _: on_change())
        self.axes.currentIndexChanged.connect(lambda _: (on_axes or on_change)())
        self.step.valueChanged.connect(lambda _: on_change())
        self.deform.toggled.connect(lambda _: on_change())

    def set_systems(self, project, keep: str | None = None) -> None:
        """Global, then the project's coordinate systems by name; `keep` stays chosen."""
        from puzzle.model.schema import CoordinateSystem

        self.axes.blockSignals(True)
        self.axes.clear()
        self.axes.addItem("Global", None)
        for system in project.of_type(CoordinateSystem):
            self.axes.addItem(system.name, str(system.id))
        i = self.axes.findData(keep)
        self.axes.setCurrentIndex(i if i >= 0 else 0)
        self.axes.setVisible(self.axes.count() > 1)
        self.labels["In axes"].setVisible(self.axes.count() > 1)
        self.axes.blockSignals(False)

    def load(
        self, results: Results, chosen: str | None = None, items=None, axes: str | None = None
    ) -> None:
        """The run's results, grouped by field; `chosen` (a key) or the last choice stays
        selected when the run has it, else the default (deformation, temperature, ...).
        `items` lists them when the fields alone don't say (a derived result's)."""
        from puzzle.post.quantities import catalog, default

        if items is None:
            fields: dict = {}
            for s in results.steps:
                for f in s.fields.values():
                    fields.setdefault(f.name, (f.name, f.location, f.components))
            items = catalog(list(fields.values()), axes)
        chosen = chosen or self.field.currentData()
        for w in (self.field, self.step):
            w.blockSignals(True)
        self.field.clear()
        self.items = {i.key: i for i in items}
        group = None
        for item in items:
            if group is not None and item.group != group:
                self.field.insertSeparator(self.field.count())
            group = item.group
            self.field.addItem(item.label, item.key)
        pick = chosen if chosen in self.items else (default(items).key if items else None)
        if pick:
            self.field.setCurrentIndex(self.field.findData(pick))
        self.step.setRange(1, max(1, len(results.steps)))
        self.step.setValue(self.step.maximum())
        for w in (self.field, self.step):
            w.blockSignals(False)

    def item(self):
        return self.items.get(self.field.currentData())

    def set_stale(self, reason: str | None) -> None:
        """Out of date (with why), or current: the banner and Run again show or hide."""
        self.stale.setText(f"Out of date: {reason}" if reason else "")
        self.stale.setVisible(bool(reason))
        self.rerun.setVisible(bool(reason))


def _holds_project(folder: Path) -> str | None:
    """Why a new project can't go in `folder` (it holds one already), else None: the
    New project form says so before anything is written (GUI-19)."""
    from puzzle.project.layout import PROJECT_FILE

    if not (folder / PROJECT_FILE).exists():
        return None
    try:
        from puzzle.project.store import _toml

        name = _toml(folder / PROJECT_FILE).get("name", "")
    except (PuzzleError, OSError):
        name = ""
    what = f"the project '{name}'" if name else "a project"
    return f"That folder already holds {what}: open it, or choose another folder"


def _measure(value: float, unit: str) -> str:
    """A measurement (SI) in the display units (ADR 0024): "10 mm", "0.3937 in"."""
    from puzzle.model.units import pretty, shown
    from puzzle.settings import current

    v, u = shown(value, unit, current().display_units())
    return f"{v:.4g} {pretty(u)}"


# Files a drop imports as geometry (UX-10), as Geometry → Import geometry… reads them.
CAD_FILES = (".step", ".stp", ".iges", ".igs", ".brep", ".stl", ".obj", ".3mf")

# The selection filter: entity kind -> what the pick bar calls it.
FILTERS = {"face": "Faces", "edge": "Edges", "body": "Bodies", "vertex": "Points"}
ONE = {"face": "face", "edge": "edge", "body": "body", "vertex": "point"}
# In a 2D model (ADR 0048 decision 3) a region is a face entity, as a body is in 3D;
# edges take supports and loads; there are no bodies to pick.
FILTERS_2D = {"face": "Regions", "edge": "Edges", "vertex": "Points"}
ONE_2D = {"face": "region", "edge": "edge", "vertex": "point"}


def filters(planar: bool = False) -> dict[str, str]:
    return FILTERS_2D if planar else FILTERS


def _count(n: int, kind: str, planar: bool = False) -> str:
    one = (ONE_2D if planar else ONE).get(kind, ONE[kind])
    many = filters(planar).get(kind, FILTERS[kind]).lower()
    return f"{n} {one if n == 1 else many}"


class PickBar(QWidget):
    """What is picked in the view, and what to do with it."""

    def minimumSizeHint(self):  # noqa: N802 - Qt's name
        from PySide6.QtCore import QSize

        return QSize(300, super().minimumSizeHint().height())

    def __init__(self, window) -> None:
        super().__init__()
        self.window = window
        row = QHBoxLayout(self)
        row.setContentsMargins(6, 2, 6, 2)
        # Never wider than the view lets it be: in a narrow window the row clips its
        # last buttons rather than pushing the docks aside.
        from PySide6.QtWidgets import QLayout

        row.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        self.label = ElidedLabel("")
        self.filter = QComboBox()  # what a double-click picks
        self.planar = False
        for kind, label in FILTERS.items():
            self.filter.addItem(label, kind)
        self.filter.currentIndexChanged.connect(self._kind_chosen)
        row.addWidget(self.filter)
        # The selection tools (ADR 0034): extend across smooth joins, pick alike, a
        # whole part, a box; undo while picking.
        self.box = QPushButton("Box")
        self.box.setCheckable(True)
        self.box.setToolTip("Drag a box to pick what is inside (B)")
        self.box.toggled.connect(window.viewport.set_box_mode)
        from PySide6.QtWidgets import QMenu

        tools = QPushButton("Select")  # a push button like its neighbours, with a menu
        tools.setToolTip("Extend, same as these, whole part, undo pick")
        menu = QMenu(tools)
        self.tool_actions = {}
        for key, text, tip, slot in (
            ("extend", "Extend across smooth joins",
             "Faces: add those across joins under 20° (tangent). Edges: follow the chain.",
             lambda: window.viewport.extend_picks()),
            ("alike", "Same as these",
             "Every face or edge of the same kind and size (all M10 holes)", window.pick_alike),
            ("part", "Whole part", "Every face of the picked faces' parts",
             window.pick_whole_part),
            ("undo", "Undo pick", "Step back one pick", lambda: window.viewport.undo_pick()),
            ("rule", "Selection by rule…",
             "A selection described, not picked: in a box, near a point, facing a way, "
             "by area, or a union, intersection or difference", window.selection_by_rule),
        ):  # fmt: skip
            action = menu.addAction(text)
            action.setToolTip(tip)
            action.triggered.connect(slot)
            self.tool_actions[key] = action
        menu.setToolTipsVisible(True)
        tools.setMenu(menu)
        for w in (self.box, tools):
            row.addWidget(w)
        new, add, clear = (
            QPushButton("New selection…"),
            QPushButton("Add to selection"),
            QPushButton("Clear"),
        )
        measure = QPushButton("Measure")
        measure.setToolTip("Exact length, area, volume, distance and angle of the picks")
        measure.clicked.connect(lambda: window.start_measuring())
        row.addWidget(measure)
        load = QPushButton("Add load or support…")
        load.setToolTip("A support or load on the picks, its values in the same form")
        load.clicked.connect(lambda: window.add_load_on_picks())
        row.addWidget(load)
        new.clicked.connect(self._new)
        add.clicked.connect(lambda: window.add_picks_to_selection())
        clear.clicked.connect(lambda: window.viewport.clear_picks())
        row.addWidget(self.label, 1)
        for b in (new, add, clear):
            row.addWidget(b)
        # One size for the bar's buttons (the largest's), and the filter as tall.
        from puzzle.gui.theme import same_size

        buttons = [self.box, tools, measure, load, new, add, clear]
        same_size(buttons)
        self.filter.setFixedHeight(buttons[0].height())
        window.viewport.picked_changed.connect(self.update_picks)

    def _kind_chosen(self) -> None:
        if self.filter.currentData() is not None:
            self.window.viewport.set_pick_kind(self.filter.currentData())

    def set_planar(self, planar: bool) -> None:
        """The filter's words for a 2D model (Regions, Edges, Points) or a 3D one."""
        if planar == self.planar:
            return
        self.planar = planar
        kind = self.window.viewport.pick_kind
        self.filter.blockSignals(True)
        self.filter.clear()
        for k, label in filters(planar).items():
            self.filter.addItem(label, k)
        index = self.filter.findData(kind)
        self.filter.setCurrentIndex(max(index, 0))
        self.filter.blockSignals(False)
        if index < 0:  # a body filter in a 2D model: regions
            self._kind_chosen()

    def update_picks(self, picked) -> None:
        names = self.window.picked_names()
        shown = ", ".join(f"{p}/{n}" for p, n in names[:6]) + (" …" if len(names) > 6 else "")
        kind = self.window.viewport.pick_kind
        words = filters(self.planar).get(kind, FILTERS[kind]).lower()
        text = (
            f"{_count(len(names), kind, self.planar)} picked: {shown}"
            if names
            else f"Click {words} to pick (Shift adds, Ctrl or ⌘ removes)"
        )
        size = self.window.viewport.measure(self.window.viewport.picked) if names else {}
        if size.get("area"):
            text += f"  ·  area {_measure(size['area'], 'm^2')}"
        if size.get("length"):
            text += f"  ·  length {_measure(size['length'], 'm')}"
        if "distance" in size:
            apart = "centres" if self.window.viewport.pick_kind == "face" else "points"
            text += f"  ·  {apart} {_measure(size['distance'], 'm')} apart"
        self.label.setText(text)
        self.setVisible(self.window.viewport.picking or bool(names))

    def _new(self) -> None:
        kind = self.window.viewport.pick_kind
        kinds = filters(self.planar).get(kind, FILTERS[kind]).lower()
        name = self.window.ask_text("New selection", f"Name for the picked {kinds}:", "Selection")
        if name:
            self.window.selection_from_picks(name)


class MainWindow(QMainWindow):
    def __init__(self, root: Path | None = None, *, provider_factory=None) -> None:
        super().__init__()
        from puzzle.gui import theme

        theme.apply()  # Fusion, coloured by the chosen theme (ADR 0045)
        self.setWindowTitle("Puzzle")
        self.resize(1400, 900)
        # Menus show words only: the few actions shared with the toolbar would otherwise
        # bring their icons and push their text out of line with the rest.
        QApplication.instance().setAttribute(Qt.ApplicationAttribute.AA_DontShowIconsInMenus)
        self.session: Session | None = None
        self.meshes: dict[str, Mesh] = {}  # component id -> its last generated mesh
        # component id -> what that mesh was made from (graph.mesh_hash): once the
        # geometry, a file, the recipe or a parameter it reads changes, it is dropped
        # for the preview (GUI-22), and picks name faces from the shape as it is.
        self.mesh_keys: dict[str, str] = {}
        self.mesh_names: dict[str, dict] = {}  # component id -> (dim, tag) -> (part, name)
        self.mesh_boundaries: dict[str, dict] = {}  # component id -> body -> its faces
        self.mesh_vertices: dict[str, dict] = {}  # component id -> vertex -> position
        self.mesh_anchors: dict[str, dict] = {}  # id -> (part, entity, name) -> anchor
        self.mesh_selections: dict[str, dict] = {}  # component id -> part -> reports
        self.mesh_quality: dict[str, dict] = {}  # component id -> quality report (ADR 0019)
        self.mesh_element_quality: dict[str, tuple] = {}  # id -> (element ids, shape)
        self._selections_checked: dict[str, str] = {}  # component id -> what was checked
        self._selections_checking: dict[str, str] = {}
        self.mesh_component: str | None = None  # whose mesh the view shows
        self.previews: dict[str, tuple[str, object]] = {}  # component id -> (key, MeshResult)
        self._previewing: tuple[str, str] | None = None
        self.geometry_findings: dict[str, list[dict]] = {}  # geometry name -> its check
        self._standalones: dict[str, tuple] = {}  # geometry id -> (component, recipe)
        self.measuring = None  # the Measure panel while it is open (ADR 0042)
        self.result: tuple[Mesh, Results] | None = None
        self.tasks: list[Task] = []  # keep running tasks alive
        self._history_seen = None  # history.jsonl's size and time when last shown
        # A tool's pending history (geometry id, steps as dicts): previewed, not saved.
        self.pending: tuple | None = None
        self.slider_overrides: dict = {}  # a slider being dragged: operator id -> SI value

        self.tree = ModelTree()
        self.properties = PropertiesPanel()
        self.viewport = Viewport()
        self.viewport.construction_planes = self._construction_planes  # for section cuts
        self.viewport.hidden_parts = self._hidden_parts  # hidden or suppressed geometry
        self.viewport.hidden_bodies = self._hidden_bodies  # bodies hidden one by one (D2)
        self.viewport.part_colours = self._part_colours  # the user's colours (D4)
        from puzzle.gui.visibility import Visibility

        self.visibility = Visibility("")  # what the view draws besides (D2), per project
        self.viewport.beam_members = self._beam_members  # beams with their outline (ADR 0055)
        if getattr(self.viewport, "view_bar", None) is not None:
            self.viewport.view_bar.on_refresh = self.refresh_view
        from puzzle.gui.timing import StallWatch

        self.stalls = StallWatch(self)  # the window held: how long, in what (Help → Log)
        self.stalls.start()
        self.mouse3d = None  # a SpaceMouse or similar steering the view (ADR 0069)
        from puzzle.gui.spacemouse import hid as mouse_hid

        if self.viewport.plotter is not None and mouse_hid.why_not() is None:
            from puzzle.gui.spacemouse.controller import Controller

            self.mouse3d = Controller(self)
            self.mouse3d.found.connect(
                lambda name: name and self.statusBar().showMessage(f"3D mouse: {name}", 5000)
            )
            self.mouse3d.start()
        self.results_bar = ResultsBar(self._redraw_result, self._axes_changed)
        self.results_bar.hide()
        # Which part of the work is on screen (ADR 0029): model, geometry, sketch or
        # results. Panels that belong to one context show only in it.
        self.context = "model"
        self.states: dict = {}  # object id -> its state (ADR 0033)
        self.running: set[str] = set()  # study ids being run here
        # Solves started here and not ended: (study name, its cancel), by study id; they
        # outlive the project being open, so opening another can offer to stop them.
        self.solves: dict[str, tuple[str, threading.Event]] = {}
        # Several studies one after another (ADR 0073): those still to start, the
        # running one's cancel, and the outcomes so far for the summary.
        self.run_queue: list[str] = []
        self._queue_cancel = None
        self._queue_study = None
        self._queue_done: list = []
        self.last_run_selection: list[str] = []  # Run selected…'s last ticks
        # Study id -> when its last run here failed (UTC); cleared by a newer stored run.
        self.failed_studies: dict[str, datetime.datetime] = {}
        self.pick_bar = PickBar(self)
        self.pick_bar.hide()
        box = QAction("Box select", self)
        box.setShortcut(QKeySequence("B"))
        box.setShortcutContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        box.triggered.connect(lambda: self.pick_bar.box.toggle() if self.viewport.picking else None)
        (self.viewport.view if self.viewport.plotter is not None else self.viewport).addAction(box)
        self.log = QPlainTextEdit(readOnly=True)
        self.log.setMaximumBlockCount(20000)
        self.history = QListWidget()
        self.problems = QListWidget()

        centre = QWidget()
        column = QVBoxLayout(centre)
        # A few pixels clear of the dock separators: on macOS the separator handles
        # overlap the view's native OpenGL surface and smear marks along its edge.
        column.setContentsMargins(0, 0, 0, 6)
        column.addWidget(self.results_bar)
        from puzzle.gui.results_ribbon import ResultsRibbon

        self.results_ribbon = ResultsRibbon(self)  # the result tools (ADR 0042)
        self.results_ribbon.hide()
        column.addWidget(self.results_ribbon)
        from puzzle.gui.model_ribbon import ModelRibbon

        self.model_ribbon = ModelRibbon(self)  # UX-9: the Model tab's own tools
        self.model_ribbon.hide()
        column.addWidget(self.model_ribbon)
        column.addWidget(self.pick_bar)
        column.addWidget(self.viewport, 1)
        self.probes_panel = ProbesPanel(self)
        column.addWidget(self.probes_panel)
        self.viewport.probes_changed.connect(self.probes_panel.show_probes)
        # The centre is the 3D view, or the sketch canvas while sketching (ADR 0017).
        self.centre = ShownStack()  # as large as the page shown (gui.stack)
        self.centre.addWidget(centre)
        from puzzle.gui.start_page import StartPage

        self.start_page = StartPage(self)  # before a project is open
        self.centre.addWidget(self.start_page)
        self.centre.setCurrentWidget(self.start_page)
        self.setCentralWidget(self.centre)
        left, right = Qt.DockWidgetArea.LeftDockWidgetArea, Qt.DockWidgetArea.RightDockWidgetArea
        # Left: the model tree, and the Geometry tab beside it, with the properties of
        # what is selected (or the open tool's options) beneath. Right: the agent, full
        # height. Bottom: messages.
        from puzzle.gui.workbench import Workbench

        self.workbench = Workbench(self)
        from puzzle.gui.docking import ScrollTabs

        self.left_tabs = ScrollTabs()  # pages scroll on a short window, never overlap
        self.left_tabs.addTab(self.tree, "Model", scroll=False)  # a tree scrolls itself
        self.left_tabs.addTab(self.workbench, "Geometry")
        from puzzle.gui.mesh_bench import MeshBench

        self.mesh_bench = MeshBench(self)
        self.left_tabs.addTab(self.mesh_bench, "Mesh")
        # ADR 0058: the schematic, in the centre while its tab is open, and as a dock.
        from puzzle.gui.schematic_view import SchematicPanel, SchematicSide

        self.schematic = SchematicPanel(self)
        self.centre.addWidget(self.schematic)
        self.schematic_side = SchematicSide(self.schematic)
        self.left_tabs.addTab(self.schematic_side, "Schematic")
        self.left_tabs.currentChanged.connect(lambda _: self._tab_changed())
        column.insertWidget(0, self.workbench.ribbon)  # the geometry tools, above the view
        self.workbench.ribbon.hide()
        column.insertWidget(1, self.mesh_bench.ribbon)  # the mesh tools (ADR 0019)
        self.mesh_bench.ribbon.hide()
        from puzzle.gui.docking import Docks

        self.docks = Docks(self)  # every panel, tab group and layout (ADR 0045)
        self.model_dock = self.docks.add("model", "Model", self.left_tabs, left)
        self.side = ShownStack()  # the properties, or a tool's options
        self.side.addWidget(self.properties)
        self.properties_dock = self.docks.add("properties", "Properties", self.side, left)
        self.docks.split("model", "properties")
        from puzzle.gui.sections_panel import SectionsPanel

        self.sections = SectionsPanel(self)  # saved section cuts (ADR 0038)
        self.sections_dock = self.docks.add("sections", "Sections", self.sections, left)
        self.docks.tab("properties", "sections")
        self.properties_dock.raise_()  # Properties in front; Sections a tab beside it
        tabs = QTabWidget()
        tabs.addTab(self.log, "Output")
        from puzzle.gui.solution_panel import SolutionPanel

        self.solution = SolutionPanel(self)  # progress and convergence (ADR 0054)
        tabs.addTab(self.solution, "Solution")
        tabs.addTab(self.history, "History")
        tabs.addTab(self.problems, "Problems")
        self.plots = PlotsPanel(self)
        tabs.addTab(self.plots, "Plots")
        from puzzle.gui.table_viewer import TableViewer

        self.table_view = TableViewer(self)  # ADR 0064: a table operator's rows
        tabs.addTab(self.table_view, "Table")
        self.output_tabs = tabs
        from PySide6.QtWidgets import QToolButton

        from puzzle.gui import text_viewer

        # The output in a larger window with search and colours (the Solution tab: the
        # run's whole solver logs).
        bigger = QToolButton(text="Open in window", autoRaise=True)
        bigger.setToolTip("The Output in a window of its own, with search and colours; "
                          "on the Solution tab, the run's whole solver logs")  # fmt: skip
        bigger.clicked.connect(
            lambda: (
                text_viewer.solver_output(self)
                if tabs.currentWidget() is self.solution
                else text_viewer.output_window(self)
            )
        )
        tabs.setCornerWidget(bigger, Qt.Corner.TopRightCorner)
        self.output_window_button = bigger
        # Its pages' minimum (the plots') would hold the dock open even when folded.
        tabs.setMinimumHeight(tabs.tabBar().sizeHint().height())
        self.messages_dock = self.docks.add(
            "messages", "Messages", tabs, Qt.DockWidgetArea.BottomDockWidgetArea
        )
        self.agent = AgentPanel(self, provider_factory)
        self.agent_dock = self.docks.add("agent", "Agent", self.agent, right)
        # The model gets the room (ADR 0031): the agent opens when wanted or when a
        # proposal arrives; messages fold to their tab bar until there is news. It is
        # hidden once the Advisor is tabbed with it (Qt groups only shown docks).
        # ADR 0040: what to do next; it opens for new projects until closed once.
        from puzzle.gui.advisor_panel import AdvisorPanel

        self.advisor = AdvisorPanel(self)
        self.advisor_dock = self.docks.add("advisor", "Advisor", self.advisor, right)
        self.docks.tab("agent", "advisor")  # one place on the right, as tabs
        # ADR 0050: every bolt's properties and results, tabbed with the messages.
        from puzzle.gui.bolt_table import BoltPanel

        self.bolts = BoltPanel(self)
        self.bolts_dock = self.docks.add(
            "bolts", "Bolts", self.bolts, Qt.DockWidgetArea.BottomDockWidgetArea
        )
        self.docks.tab("messages", "bolts")
        self.bolts_dock.visibilityChanged.connect(lambda shown: shown and self.bolts.refresh())
        self.bolts_dock.hide()  # Window → Bolts, or Model → Bolt table
        # ADR 0056: every contact's setup and initial state, tabbed there too.
        from puzzle.gui.contact_tool import ContactPanel

        self.contacts = ContactPanel(self)
        self.contacts_dock = self.docks.add(
            "contacts", "Contacts", self.contacts, Qt.DockWidgetArea.BottomDockWidgetArea
        )
        self.docks.tab("messages", "contacts")
        self.contacts_dock.visibilityChanged.connect(
            lambda shown: shown and self.contacts.refresh()
        )
        self.contacts_dock.hide()  # Window → Contacts, or Model → Contact tool
        # ADR 0059: the project's versions, tabbed with the messages too.
        from puzzle.gui.versions_panel import VersionsPanel

        self.versions = VersionsPanel(self)
        self.versions_dock = self.docks.add(
            "versions", "Versions", self.versions, Qt.DockWidgetArea.BottomDockWidgetArea
        )
        self.docks.tab("messages", "versions")
        self.versions_dock.visibilityChanged.connect(
            lambda shown: shown and self.versions.refresh()
        )
        self.versions_dock.hide()  # Window → Versions, or Project → Versions…
        from puzzle.gui.optimisation_panel import OptimisationPanel  # ADR 0063

        self.optimisation = OptimisationPanel(self)
        self.optimisation_dock = self.docks.add(
            "optimisation", "Optimisation", self.optimisation,
            Qt.DockWidgetArea.BottomDockWidgetArea)  # fmt: skip
        self.docks.tab("messages", "optimisation")
        self.optimisation_dock.visibilityChanged.connect(
            lambda shown: shown and self.optimisation.refresh())  # fmt: skip
        self.optimisation_dock.hide()  # Window → Optimisation, or an optimisation's menu
        from puzzle.gui.convergence_panel import ConvergencePanel  # ADR 0066

        self.convergence = ConvergencePanel(self)
        self.convergence_dock = self.docks.add(
            "convergence", "Convergence", self.convergence,
            Qt.DockWidgetArea.BottomDockWidgetArea)  # fmt: skip
        self.docks.tab("messages", "convergence")
        self.convergence_dock.visibilityChanged.connect(
            lambda shown: shown and self.convergence.refresh())  # fmt: skip
        self.convergence_dock.hide()  # a study's Check mesh convergence…, or Window
        from puzzle.gui.jobs_panel import JobsPanel  # ADR 0067: solves with a job runner

        self.jobs = JobsPanel(self)
        self.jobs_dock = self.docks.add(
            "jobs", "Jobs", self.jobs, Qt.DockWidgetArea.BottomDockWidgetArea)  # fmt: skip
        self.docks.tab("messages", "jobs")
        self.jobs_dock.hide()  # Window → Jobs, or the note when a project opens with some
        from puzzle.gui.member_design import MemberTable  # ADR 0079 step 3

        self.members = MemberTable(self)
        self.members_dock = self.docks.add(
            "members", "Members", self.members, Qt.DockWidgetArea.BottomDockWidgetArea)  # fmt: skip
        self.docks.tab("messages", "members")
        self.members_dock.visibilityChanged.connect(
            lambda shown: shown and self.members.refresh())  # fmt: skip
        self.members_dock.hide()  # Window → Members, or Results → Result tools → Member checks
        from puzzle.gui.weld_table import WeldTable  # ADR 0078

        self.welds = WeldTable(self)
        self.welds_dock = self.docks.add(
            "welds", "Welds", self.welds, Qt.DockWidgetArea.BottomDockWidgetArea)  # fmt: skip
        self.docks.tab("messages", "welds")
        self.welds_dock.visibilityChanged.connect(lambda shown: shown and self.welds.refresh())
        self.welds_dock.hide()  # Window → Welds, or Results → Result tools → Weld results
        from puzzle.gui.modes_panel import ModesPanel  # ADR 0111

        self.modes = ModesPanel(self)
        bottom = Qt.DockWidgetArea.BottomDockWidgetArea
        self.modes_dock = self.docks.add("modes", "Modes and matrices", self.modes, bottom)
        self.docks.tab("messages", "modes")
        self.modes_dock.visibilityChanged.connect(lambda shown: shown and self.modes.refresh())
        self.modes_dock.hide()  # Window → Modes and matrices, or Results → Result tools
        self.schematic_panel = SchematicPanel(self)  # beside the 3D view (ADR 0058)
        self.schematic_dock = self.docks.add(
            "schematic", "Schematic", self.schematic_panel, Qt.DockWidgetArea.BottomDockWidgetArea
        )
        self.docks.tab("messages", "schematic")
        self.schematic_dock.visibilityChanged.connect(
            lambda shown: shown and self.schematic_panel.refresh()
        )
        self.schematic_dock.hide()  # Window → Schematic
        self.agent_dock.hide()
        self.advisor_dock.hide()
        self.docks.builtin("modelling", "Modelling", lambda: self._layout("modelling"))
        self.docks.builtin("results", "Results", lambda: self._layout("results"))
        self.docks.builtin("agent", "Agent beside the model", lambda: self._layout("agent"))
        self.advisor_dock.installEventFilter(self)
        self.advisor_dock.visibilityChanged.connect(
            lambda shown: self.advisor.refresh() if shown else None
        )
        self._proposals_seen = 0
        tabs.tabBarClicked.connect(lambda _i: self.fold_messages(False))
        self._messages_open_height = 170
        # Resizes before the layout is applied (the first show) are Qt's, not drags.
        self._resizing_messages = True
        self.messages_dock.installEventFilter(self)
        self._sized = False  # dock sizes are applied once the window is on screen
        # Wide, visible separators (Qt's default ones on macOS are a hairline that is
        # hard to find and grab) come from the theme's style sheet.

        self._actions()
        from puzzle.gui.feedback import StatusProgress, Toasts

        self.toasts = Toasts(self)  # notes when work finishes (ADR 0045)
        self.setAcceptDrops(True)  # a .puzzle archive dropped on the window (ADR 0061)
        self.progress = StatusProgress()  # long work, with Cancel when it can stop
        self.statusBar().addPermanentWidget(self.progress)
        self.context_label = QLabel("")
        self.context_label.setContentsMargins(8, 0, 8, 0)
        theme.role(self.context_label, "muted")
        self.statusBar().addPermanentWidget(self.context_label)
        self.fold_messages(True)
        self.tree.currentItemChanged.connect(lambda *_: self._selected())
        from puzzle.gui import organise

        self.tree.renamed.connect(lambda node, text: organise.rename(self, node, text))
        self.tree.moved.connect(lambda keys, group, section: organise.move(self, keys, group,
                                                                           section))  # fmt: skip
        self.tree.itemDoubleClicked.connect(lambda *_: self._open_item())
        self.tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._context_menu)
        self.properties.edited.connect(self._edit)
        self.properties.refused.connect(
            lambda why: self.statusBar().showMessage(f"Not changed: {why}", 10000))  # fmt: skip
        self.problems.itemDoubleClicked.connect(self._problem_chosen)
        self.viewport.redraw_needed.connect(
            lambda: self._redraw_result() if self.context == "results" else self.refresh_view()
        )
        self._anim_factor = 1.0
        self._anim_timer = QTimer(self, interval=70)
        self._anim_timer.timeout.connect(self._next_frame)
        self.results_bar.play.toggled.connect(self.animate)
        self.results_bar.save_gif.clicked.connect(lambda: self.save_animation())
        self.results_bar.rerun.clicked.connect(self._rerun_shown)
        self.watcher = QFileSystemWatcher(self)
        self.watcher.fileChanged.connect(lambda _: self._reload_soon())
        self._reload_timer = QTimer(self, singleShot=True, interval=300)
        self._reload_timer.timeout.connect(self._reload_if_changed)
        self._follow_timer = QTimer(self, singleShot=True, interval=400)  # UXA-1
        self._follow_timer.timeout.connect(self._follow_agent)
        # CalculiX with PARDISO, built here once in the background (ADR 0068 decision 5),
        # a little after start so the window is up first.
        QTimer.singleShot(1000, self._set_up_solvers)
        self._gate_project_actions()
        if root is not None:
            self.open(root)

    # The toolbar's actions that act on a project: greyed out on the start page (GUI-6).
    PROJECT_ACTIONS = ("save_as", "save_version", "undo", "redo", "import", "new_analysis",
                       "mesh", "run",
                       "material", "delete", "reload", "pick")  # fmt: skip

    def _gate_project_actions(self) -> None:
        has = self.session is not None
        for name in self.PROJECT_ACTIONS:
            action = self.actions_by_name[name]
            action.setProperty("needs_project", True)  # the menus' gate (main_menu._enable)
            busy = name in ("mesh", "run") and any(t.lock for t in self.tasks)
            action.setEnabled(has and not busy)
        if has:  # Redo only with an undo to take back
            self._aside("undo and redo", self._name_undo)

    def _set_up_solvers(self) -> None:
        """Link the solver environments the installer left for first launch (macOS,
        `puzzle.solver_setup`), saying so and when each is ready; then the PARDISO
        build, which needs one of them. Not on Qt's offscreen platform."""
        from PySide6.QtGui import QGuiApplication

        from puzzle import solver_setup

        if QGuiApplication.platformName() == "offscreen":
            return
        before = solver_setup.status()
        if before.state == "none":
            self._fetch_solvers()
            QTimer.singleShot(8000, self._build_solvers)
            return
        if before.state != "running" and not solver_setup.start():
            return
        self.toasts.show(solver_setup.STARTED, state="info")
        timer = QTimer(self, interval=5000)
        left = set(before.left)

        def check() -> None:
            nonlocal left
            s = solver_setup.status()
            ready = sorted(left - set(s.left))
            left = set(s.left)
            if ready and s.state == "running":
                self.toasts.show(f"Ready to use: {', '.join(solver_setup.label(n) for n in ready)}")
            if s.state == "running":
                return
            timer.stop()
            if s.state == "none":
                self.toasts.show("The solvers are set up")
                self._fetch_solvers()
                QTimer.singleShot(8000, self._build_solvers)
            else:
                self.toasts.show(f"Some solvers could not be set up ({s.detail}). Puzzle "
                                 "tries again when it next opens.", state="error")  # fmt: skip

        timer.timeout.connect(check)
        timer.start()

    def _fetch_solvers(self) -> None:
        """ADR 0114: on an installed app, ask once which extended solvers to install
        (when the installer's page didn't), then fetch in the background what the
        install lacks, saying when each is ready or why it failed."""
        from PySide6.QtGui import QGuiApplication

        from puzzle import solver_catalog as cat
        from puzzle import solver_install
        from puzzle.gui.solver_choice import first_launch

        if QGuiApplication.platformName() == "offscreen" or not cat.installed_app():
            return
        first_launch(self)
        seen = {s: solver_install.status(s).state for s in cat.CATALOG}
        timer = QTimer(self, interval=10000)

        def check() -> None:
            for s in cat.CATALOG:
                now = solver_install.status(s).state
                if now != seen[s] and now == "installed":
                    self.toasts.show(f"{cat.name(s)} is installed and ready")
                elif now != seen[s] and now == "failed":
                    why = solver_install.status(s).detail
                    self.toasts.show(f"{cat.name(s)} didn't install: {why}", state="error")
                seen[s] = now
            if not solver_install.running():
                timer.stop()
                if self.session is not None:
                    self.refresh_problems()

        timer.timeout.connect(check)
        timer.start()

    def _build_solvers(self) -> None:
        """Start the PARDISO build if it is due (`solver_builds.should_build`), and say
        when it ends. Not on Qt's offscreen platform (tests, scripts)."""
        from PySide6.QtGui import QGuiApplication

        from puzzle import solver_builds
        from puzzle.gui import solvers_panel

        if QGuiApplication.platformName() == "offscreen" or not solver_builds.should_build():
            return
        if not solvers_panel.start_build():
            return
        words = (
            "Building CalculiX with PARDISO in the background (faster contact solves); "
            "the plain CalculiX is used until it's done"
        )
        self.toasts.show(words, state="info")
        timer = QTimer(self, interval=10000)

        def check() -> None:
            if solvers_panel.building():
                return
            timer.stop()
            s = solver_builds.status()
            if s.state == "built":
                self.toasts.show("CalculiX with PARDISO is built: solves use it from now on")
            else:
                self.toasts.show(f"Building CalculiX with PARDISO failed: {s.detail}. The "
                                 "plain CalculiX stays in use.", state="error")  # fmt: skip

        timer.timeout.connect(check)
        timer.start()

    # --- project -----------------------------------------------------------------

    def open(self, root: Path) -> None:
        try:
            session = Session(Path(root))
        except PuzzleError as exc:
            QMessageBox.warning(self, "Open project", exc.message)
            return
        if self.session is not None and Path(root).resolve() != self.session.root.resolve():
            self._offer_to_stop_solves()
        self._leave_project()
        self.session = session
        self._upgrade_store()  # first: anything below may read the store
        self.meshes.clear()
        self.mesh_keys.clear()
        self.contacts.initial.found.clear()
        self.contacts.initial.warnings.clear()
        self.result = None
        self.viewport.clear()
        self.set_context("model")
        history = self.session.root / HISTORY
        history.parent.mkdir(parents=True, exist_ok=True)
        history.touch()
        if self.watcher.files():
            self.watcher.removePaths(self.watcher.files())
        self.watcher.addPath(str(history))
        self.setWindowTitle(f"Puzzle — {self.session.project.name}")
        from puzzle.gui.start_page import remember

        remember(self.session.root)
        self.start_page.fill()
        if self.centre.currentWidget() is self.start_page:
            self.centre.setCurrentIndex(0)  # the 3D view
        from puzzle.gui.visibility import Visibility

        self.visibility = Visibility.load(self.session.root)
        self._gate_project_actions()
        self.agent.project_opened()
        self.refresh()
        # Open on the model, not an empty view: select the first component.
        first = next(iter(self.session.project.of_type(Component)), None)
        if first is not None:
            self.tree.select(Node("object", str(first.id)))
        self._offer_pending()

    def _offer_to_stop_solves(self) -> None:
        """Another project is opening while a solve started here runs. With the job
        runner on, the solve is the runner's and goes on (package 10). Without it, the
        solve lives in this window's thread: ask once whether to stop it."""
        from puzzle.jobs import service

        live = [(n, c) for n, c in self.solves.values() if not c.is_set()]
        if not live or service.enabled():
            return
        names = ", ".join(n for n, _ in live)
        if self.ask_yes("Stop the run?", f"{names} is still running in "
                        f"{self.session.project.name}. Stop it before opening the other "
                        "project? If not, it goes on and keeps its results in its own "
                        "project."):  # fmt: skip
            for _name, cancel in live:
                cancel.set()

    def _leave_project(self) -> None:
        """What belongs to the project open so far, let go before another opens: a
        tool, a sketch, a point being picked, the run queue (GUI-2, GUI-9, GUI-18,
        GUI-27). A solve still running goes on and keeps its results in its own folder."""
        if self.session is None:
            return
        if self.workbench.sketching is not None:
            self.workbench._end_sketch()
        self.workbench.close_tool(refresh=False)
        self.workbench.geo_id = None
        self.pending = None
        self.viewport.cancel_capture()
        if self._queue_cancel is not None:
            self._queue_cancel.set()
        self.run_queue, self._queue_cancel, self._queue_study = [], None, None
        self.running.clear()
        self.failed_studies = {}
        self.previews.clear()
        self.slider_overrides = {}
        self._failed_preview = None
        self._result_run = None
        self.viewport.ranges.clear()  # a legend's custom ranges were this project's (GUI-14)

    def reload(self, retry: bool = True) -> bool:
        """Re-read the project from disk: another client may have changed it. A file
        that can't be read (another writer mid-write, a sync tool) is said, the project
        as it was kept, and tried once more shortly (GUI-8)."""
        if self.session is None:
            return False
        try:
            session = Session(self.session.root)
        except PuzzleError as exc:
            self.report(exc)
            if retry:
                QTimer.singleShot(1000, lambda: self.reload(retry=False))
            return False
        self.session = session
        self.refresh()
        return True

    def _history_stamp(self):
        try:
            st = (self.session.root / HISTORY).stat()
        except (OSError, AttributeError):
            return None
        return st.st_size, st.st_mtime_ns

    def _reload_if_changed(self) -> None:
        """The watcher's reload: only for what another client wrote, never for this
        window's own edit, which is shown already (GUI-7)."""
        if self.session is not None and self._history_stamp() == self._history_seen:
            return
        self.reload()

    def refresh(self) -> None:
        s = self.session
        if s is None:
            return
        from puzzle import settings

        settings.use_project(s.project)  # its own units, if switched on (ADR 0030)
        self._history_seen = self._history_stamp()  # what is shown: no reload for it (GUI-7)
        self._show_units()
        try:
            runs = self._store().runs()
        except PuzzleError as exc:  # an old results store: the model still opens
            runs = []
            if exc.code == "store_upgrading":  # shown as progress meanwhile
                pass
            elif getattr(self, "_reported_store", None) != str(s.root):
                self._reported_store = str(s.root)
                if exc.code in ("stale_store", "store_too_new") and self._offer_new_store(
                        newer=exc.code == "store_too_new"):  # fmt: skip
                    return self.refresh()
                self.report(exc)
        from puzzle.project.status import status

        # A study whose solve is with a job runner shows running (ADR 0067), here or not.
        running = self.running | self._pending_studies()
        from puzzle.project.status import still_failed

        # A run that finished after a failure here (the agent's, the CLI's) clears it.
        self.failed_studies = still_failed(self.failed_studies, runs)
        from puzzle.schematic import run_keys_of

        # Worked out once a refresh, for status, the schematic and its values (SCH-1).
        self.run_records, self.run_keys = runs, run_keys_of(s.project, s.root)
        self.run_records_of = s.project  # what they were worked out for
        self.states = status(s.project, runs, running, set(self.failed_studies),
                             keys=self.run_keys)  # fmt: skip
        self.tree.visibility = self.visibility  # shown and hidden marks (D2)
        self.tree.run_keys = self.run_keys
        # Each panel on its own: one that fails is logged and the rest still follow the
        # project, Properties and the view last of all (GUI-24).
        panel = self._aside
        panel("the model tree", lambda: self.tree.populate(
            s.project, runs, self._field_catalogs(runs), self.states))  # fmt: skip
        panel("the history", lambda: self._fill_history(s))
        panel("undo and redo", self._name_undo)
        panel("the problems", self.refresh_problems)
        panel("the plots", self.plots.refresh)
        panel("the sections", self.sections.refresh)
        panel("the bolts", self.bolts.refresh)
        panel("the contacts", self.contacts.refresh)
        if self.versions_dock.isVisible():
            panel("the versions", self.versions.refresh)
        for dock, view, name in ((self.optimisation_dock, "optimisation", "the optimisation"),
                                 (self.convergence_dock, "convergence", "the convergence"),
                                 (self.jobs_dock, "jobs", "the jobs"),
                                 (getattr(self, "welds_dock", None), "welds", "the welds"),
                                 (getattr(self, "modes_dock", None), "modes",
                                  "the modes and matrices"),
                                 (getattr(self, "members_dock", None), "members",
                                  "the members")):  # fmt: skip
            if dock is not None and not dock.isHidden() and hasattr(self, view):
                panel(name, getattr(self, view).refresh)
        panel("the agent", self._refresh_agent)
        panel("the Geometry tab", self.workbench.refresh)
        if self.centre.currentWidget() is self.schematic:
            panel("the schematic", self.schematic.refresh)
        if not self.schematic_dock.isHidden():
            panel("the schematic", self.schematic_panel.refresh)
        self._selected()  # refreshes the Advisor too, when it is shown

    def _name_undo(self) -> None:
        """Undo and Redo say what they act on (UX-4: "Undo: added force Tip"), and Redo
        is greyed out with nothing to redo."""
        s = self.session
        names = {str(o.id): o.name for o in s.project.objects.values()}
        entries = {e["seq"]: e for e in s.history_entries() if "seq" in e}
        for name, target in (("undo", s.undo_target()), ("redo", s.redo_target())):
            action = self.actions_by_name[name]
            entry = entries.get(target) if target is not None else None
            if name == "redo" and entry is not None:  # what the undo took back
                entry = entries.get(entry.get("undoes"), entry)
            words = _describe(entry.get("command") or {}, names) if entry else ""
            tip = self._undo_tips[name]
            action.setToolTip(f"{tip}: {words}" if words else tip)
            action.setStatusTip(action.toolTip())
            if name == "redo":
                action.setEnabled(entry is not None)

    def _import_geometry(self) -> None:
        from puzzle.gui import menus

        menus.import_step_file(self)

    def _new_analysis(self) -> None:
        from puzzle.gui import menus

        menus.new_analysis(self)

    def _fill_history(self, s) -> None:
        self.history.clear()
        names = {str(o.id): o.name for o in s.project.objects.values()}
        for entry in s.history(limit=200):  # newest first
            self.history.addItem(_history_line(entry, names))

    def _refresh_agent(self) -> None:
        self.agent.refresh()
        waiting = self.agent.proposals.count()
        if waiting > self._proposals_seen:  # a new proposal: open the agent, no focus
            self.docks.show("agent")
        self._proposals_seen = waiting

    def _show_units(self) -> None:
        """The status bar's unit button: the system in effect, and whose it is."""
        from puzzle.model.units import pretty
        from puzzle.settings import current, project_system

        if not hasattr(self, "units_button"):
            from PySide6.QtWidgets import QPushButton

            self.units_button = QPushButton()
            self.units_button.setFlat(True)
            self.units_button.setToolTip("Units shown in this project: click to change")
            self.units_button.clicked.connect(self.edit_units)
            self.statusBar().addPermanentWidget(self.units_button)
        u = current().display_units()
        kinds = ("length", "force", "pressure", "temperature")
        text = " · ".join(pretty(u[k]) for k in kinds)
        whose = "project" if project_system() is not None else "yours"
        self.units_button.setText(f"{text}  ({whose})")

    def edit_units(self):
        """The project's unit switch: its own system for everyone, or each user's."""
        from puzzle.commands.model import Create, Edit, EditOp
        from puzzle.gui.settings_dialog import ProjectUnitsDialog
        from puzzle.model.schema import ProjectUnits

        if self.session is None:
            return None
        current = next(iter(self.session.project.of_type(ProjectUnits)), None)
        dialog = ProjectUnitsDialog(current, self)
        if not self.run_dialog(dialog):
            return None
        use, system = dialog.choice()
        if current is None:
            if not use:
                return None
            return self.submit(Create(kind="units", data={"use": True, "system": system}))
        ops = [
            EditOp(op="set", path=k, value=v)
            for k, v in (("use", use), ("system", system))
            if getattr(current, k) != v
        ]
        return self.submit(Edit(object=str(current.id), ops=ops)) if ops else None

    def _offer_new_store(self, newer: bool = False) -> bool:
        """Results this Puzzle can't read (an older Puzzle's that can't be updated, or a
        newer one's): offer to move them aside (kept, not deleted) and start a new
        store. Results are a cache of the studies, which can be run again."""
        old = self.session.root / RESULTS_DIR
        age = "newer" if newer else "older"
        if not self.ask_yes(
            f"Results from {'a newer' if newer else 'an older'} Puzzle",
            f"This project's results were saved by {'a newer' if newer else 'an older'} "
            "version of Puzzle and can't be read here.\n\nMove them aside (into a folder "
            "next to it, nothing is deleted) and start with no results? You can run the "
            "studies again to get them back"
            + (", or open the project in the newer Puzzle to see them." if newer else "."),
        ):
            return False
        n = 1
        while (aside := old.with_name(f"{old.name}-{age}-puzzle-{n}")).exists():
            n += 1
        old.rename(aside)
        self.log.appendPlainText(f"Old results moved to {aside.name}; run the studies again.")
        self.statusBar().showMessage("Started a new results store", 8000)
        self._reported_store = None
        return True

    def _upgrade_store(self) -> None:
        """A results store an older Puzzle wrote in a format this one migrates (ADR 0090
        package 14: format 2 to 3) is updated on a worker as the project opens, with
        progress in the status bar, never on the GUI thread: meanwhile the model opens,
        its results show as soon as it is done, and Mesh and Run wait."""
        from puzzle.results import store as results_store

        root = self.session.root / RESULTS_DIR
        if not results_store.needs_upgrade(root):
            return
        results_store.hold_upgrade(root)  # other readers here are told, never kept waiting
        seen = {"done": 0, "total": 0}
        opened = self.session.root

        def work(emit):
            emit("Updating the results store to the current format (once; nothing is lost)…")
            try:  # released here, so a window closed meanwhile never leaves it held
                ResultStore(root).upgrade(progress=lambda d, t: seen.update(done=d, total=t))
            except Exception as exc:
                why = getattr(exc, "message", None) or str(exc) or type(exc).__name__
                results_store.release_upgrade(root, failed=why)
                raise
            results_store.release_upgrade(root)

        def finished(_):
            self.toasts.show("Results updated to the current store format")
            if self.session is not None and self.session.root == opened:
                self.refresh()

        def failed(exc):
            if self.session is not None and self.session.root == opened:
                self._reported_store = None
                self.refresh()  # offers to move the store aside, as an unreadable one

        self.background("Updating the results store…", work, finished, failed=failed,
                        fraction=lambda: seen["done"] / seen["total"] if seen["total"]
                        else None)  # fmt: skip

    def _field_catalogs(self, runs) -> dict:
        """Each run's stored fields (metadata only), for the tree's result listing; runs
        never change, so each is read once."""
        cache = self.__dict__.setdefault("_catalogs", {})
        try:
            store = self._store()
            for r in runs:
                if r.run_id not in cache:
                    cache[r.run_id] = store.field_catalog(r.run_id)
        except PuzzleError:
            return {}
        return cache

    def refresh_problems(self) -> None:
        s = self.session
        self.problems.clear()
        for p in s.project.problems():
            item = QListWidgetItem(f"{p.object}: {p.message}")
            item.setData(Qt.ItemDataRole.UserRole, p.object)  # double-click selects it
            self.problems.addItem(item)
        for w in self._contact_warnings():  # ADR 0056: warnings, not blocking
            item = QListWidgetItem(f"{w.object} (contact warning): {w.message}")
            item.setData(Qt.ItemDataRole.UserRole, w.object)
            self.problems.addItem(item)
        from puzzle.magnetics import warnings as magnetic_warnings

        for w in magnetic_warnings(s.project):  # ADR 0047: the skin depth, not blocking
            item = QListWidgetItem(f"{w.object} (mesh warning): {w.message}")
            item.setData(Qt.ItemDataRole.UserRole, w.object)
            self.problems.addItem(item)
        from puzzle.solver_catalog import warnings as solver_warnings

        for w in solver_warnings(s.project):  # ADR 0114: this machine's, not the model's
            item = QListWidgetItem(f"{w.object} (solver): {w.message}")
            item.setData(Qt.ItemDataRole.UserRole, w.object)
            self.problems.addItem(item)
        for geo, findings in self.geometry_findings.items():  # from "Check geometry"
            for f in findings:
                self.problems.addItem(f"{geo} (geometry {f['severity']}): {f['message']}")
        for line in self.detached_lines():
            self.problems.addItem(line)
        n = self.problems.count()  # UX-37: a count only when there is something to read
        self.output_tabs.setTabText(
            self.output_tabs.indexOf(self.problems), f"Problems ({n})" if n else "Problems"
        )

    def _contact_warnings(self) -> list:
        """The Contact tool's last check, and how each component's bodies are held
        (that needs no mesh), each once."""
        from puzzle.contact_check import held_by_contact_only
        from puzzle.model.schema import Component

        out = list(self.contacts.warnings()) if hasattr(self, "contacts") else []
        seen = {(w.code, w.object) for w in out}
        for comp in self.session.project.of_type(Component):
            for w in held_by_contact_only(self.session.project, comp):
                if (w.code, w.object) not in seen:
                    out.append(w)
        return out

    def show_optimisation(self, opt_id: str) -> None:
        """The Optimisation panel on one optimisation's points (ADR 0063)."""
        self.docks.show("optimisation")
        self.optimisation.show(opt_id)

    def show_convergence(self, study_id: str, mode: str = "convergence") -> None:
        """The Convergence panel on one study's mesh convergence check, or its adaptive
        refinement passes (`mode` "adapt"; ADR 0066)."""
        self.docks.show("convergence")
        self.convergence.show(study_id, mode)

    def open_operator_palette(self, at=None):
        """Find an operator by name and make it (ADR 0062), wired from the schematic's
        selected node when it has an output that fits."""
        from puzzle.gui import operators

        source, port = self.schematic.palette_source()
        return operators.open_palette(self, at, source, port)

    def select_in_tree(self, key: tuple) -> bool:
        """Select the tree item of (kind, object), so Properties shows it (the schematic's
        click, ADR 0058). The tab stays as it is."""
        kind, obj, path = (*key, "")[:3]  # a feature names its path in the component too
        for tree_item in self.tree._items():
            node = tree_item.data(0, ROLE)
            if (node is not None and node.kind == kind and node.object == obj
                    and (not path or node.path == path)):  # fmt: skip
                self.tree.setCurrentItem(tree_item)
                return True
        return False

    def show_results_of(self, run_id: str) -> None:
        """A run's results in the 3D view, its item selected in the Model tab."""
        self.left_tabs.setCurrentIndex(0)
        self.select_in_tree(("run", run_id))

    def _problem_chosen(self, item) -> None:
        """A problem's object, selected in the tree (ADR 0033)."""
        name = item.data(Qt.ItemDataRole.UserRole)
        for tree_item in self.tree._items():
            node = tree_item.data(0, ROLE)
            if node.kind in ("object", "derived") and node.label == name:
                self.left_tabs.setCurrentIndex(0)
                self.tree.setCurrentItem(tree_item)
                return

    def _mark_problems(self, name: str | None) -> None:
        """The selected object's problems, highlighted in the Problems list."""
        for i in range(self.problems.count()):
            item = self.problems.item(i)
            item.setSelected(name is not None and item.data(Qt.ItemDataRole.UserRole) == name)

    def _rerun_shown(self) -> None:
        """Run again the study whose (out-of-date) result is shown."""
        run_id = getattr(self, "_result_run", "") or ""
        if run_id.startswith("derived:") or not run_id:
            return
        record = self._store().get_run(run_id)
        for item in self.tree._items():
            node = item.data(0, ROLE)
            if node.kind == "object" and node.object == record.study_id:
                self.tree.setCurrentItem(item)
                self.run_selected()
                return

    def detached_lines(self) -> list[str]:
        """Detached selection members of the components meshed or previewed so far."""
        lines = []
        seen = set()
        for cid, parts in self.mesh_selections.items():
            comp = self.session.project.objects.get(_uuid(cid)) or next(
                (c for c, _ in self._standalones.values() if str(c.id) == cid), None
            )
            if comp is None:
                continue
            for part in comp.parts:
                geo = self.session.project.objects.get(part.geometry)
                for report in parts.get(part.name, []):
                    for m in report["members"]:
                        key = (geo.name if geo else part.name, report["selection"], m["name"])
                        if m["status"] != "detached" or key in seen:
                            continue
                        seen.add(key)
                        near = m["candidates"][0]["name"] if m["candidates"] else None
                        lines.append(
                            f"{key[0]}, selection {key[1]}: '{m['name']}' was not found"
                            + (f" (nearest: {near})" if near else "")
                            + ". Right-click the geometry: Reattach selections…"
                        )
        return lines

    def submit(self, command, **kwargs):
        """Submit a command; errors go to the status bar and the log. Returns the Outcome.
        Undo then means this command, not the picks before it (ADR 0034)."""
        self.viewport.pick_history.clear()
        try:
            outcome = self.session.submit(command, **kwargs)
        except PuzzleError as exc:
            self.report(exc)
            self.refresh()
            return None
        self.refresh()
        return outcome

    def submit_batch(self, commands, **kwargs):
        """Submit model edits together (one history entry, one undo); as `submit`."""
        self.viewport.pick_history.clear()
        try:
            outcome = self.session.submit_batch(commands, **kwargs)
        except PuzzleError as exc:
            self.report(exc)
            self.refresh()
            return None
        self.refresh()
        return outcome

    def show_faces(self, comp, faces) -> None:
        """Highlight faces by (part, face name) on the component's mesh or preview
        (contact search, ADR 0039)."""
        mesh = self.current_mesh(comp) or self._preview(comp)
        if mesh is None:
            return
        wanted = set(faces)
        names = self.mesh_names.get(str(comp.id), {})
        entities = [
            e
            for e, named in names.items()
            if e[0] == 2 and any((named[0], n) in wanted for n in _as_list(named[1]))
        ]
        self.viewport.show_mesh(mesh, None, entities)

    # --- actions -----------------------------------------------------------------

    # The toolbar's groups (ADR 0031); None separates them. Delete and Reload act on
    # what is selected, so they live in the Project menu and the context menus.
    TOOLBAR = [  # UX-12: the core task's path; the material builder is in its menu
        "new",
        "open",
        "save_version",
        None,
        "undo",
        "redo",
        None,
        "import",
        "new_analysis",
        "material",
        None,
        "mesh",
        "run",
        None,
        "pick",
    ]

    def _actions(self) -> None:
        from puzzle.gui.icons import icon

        bar = self.addToolBar("Main")
        bar.setObjectName("Main toolbar")
        bar.setMovable(False)
        self.toolbar = bar
        self.actions_by_name: dict[str, QAction] = {}
        for name, text, key, slot in (
            ("new", "New…", QKeySequence.StandardKey.New, lambda: self._new_dialog()),
            ("open", "Open…", QKeySequence.StandardKey.Open, self._open_dialog),
            (
                "save_as",
                "Save as new project…",
                QKeySequence.StandardKey.SaveAs,
                lambda: self._save_as_dialog(),
            ),
            (
                "save_version",
                "Save version…",
                QKeySequence.StandardKey.Save,
                lambda: self.save_version_dialog(),
            ),
            ("undo", "Undo", QKeySequence.StandardKey.Undo, self.undo),
            ("redo", "Redo", QKeySequence.StandardKey.Redo, self.redo),
            ("import", "Import geometry…", "Ctrl+I", self._import_geometry),
            ("new_analysis", "New analysis…", None, self._new_analysis),
            ("mesh", "Mesh", "Ctrl+M", self.mesh_selected),
            ("run", "Run", "Ctrl+R", self.run_selected),
            ("material", "Add material…", None, self._add_material_dialog),
            ("builder", "Material builder…", None, lambda: self.open_material_builder()),
            ("delete", "Delete", QKeySequence.StandardKey.Delete, self.delete_selected),
            ("reload", "Reload from disk", QKeySequence.StandardKey.Refresh, lambda: self.reload()),
            ("pick", "Pick", "P", self.toggle_picking),
            ("settings", "Settings…", QKeySequence.StandardKey.Preferences, self.open_settings),
        ):
            action = QAction(icon(name), text, self)
            if key is not None:
                action.setShortcut(key)
            shortcut = action.shortcut().toString(QKeySequence.SequenceFormat.NativeText)
            action.setToolTip(f"{text.rstrip('…')}  ({shortcut})" if shortcut else text.rstrip("…"))
            action.triggered.connect(slot)
            self.actions_by_name[name] = action
        # Ctrl+Y and Ctrl+Shift+Z both redo, whatever the platform's own (UX-4).
        redo = self.actions_by_name["redo"]
        keys = [*redo.shortcuts(), QKeySequence("Ctrl+Y"), QKeySequence("Ctrl+Shift+Z")]
        redo.setShortcuts(list(dict.fromkeys(k for k in keys if not k.isEmpty())))
        self._undo_tips = {n: self.actions_by_name[n].toolTip() for n in ("undo", "redo")}
        for name in self.TOOLBAR:
            if name is None:
                bar.addSeparator()
            else:
                bar.addAction(self.actions_by_name[name])
        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        bar.addWidget(spacer)
        # The docks that open when needed (ADR 0031), and Settings, at the right.
        agent = self.agent_dock.toggleViewAction()
        agent.setIcon(icon("agent"))
        agent.setText("Agent")
        agent.setToolTip("The AI agent: chat and proposals")
        messages = QAction(icon("messages"), "Messages", self)
        messages.setCheckable(True)
        messages.setToolTip("Solver output, history and problems")
        messages.toggled.connect(lambda on: self.fold_messages(not on))
        self.actions_by_name["agent"] = agent
        self.actions_by_name["messages"] = messages
        for action in (agent, messages, self.actions_by_name["settings"]):
            bar.addAction(action)
        # The menu bar: every ribbon tool and right-click action (gui/main_menu.py).
        from puzzle.gui import main_menu

        self.menus = main_menu.build(self, agent, messages)
        # ADR 0083: F1 opens the help for what has focus; each tab and the view say
        # which page is theirs (panels say it through their dock's key)
        from puzzle.gui import help_viewer

        help_viewer.install(self)
        for widget, key in ((self.workbench, "panel:geometry"), (self.mesh_bench, "panel:mesh"),
                            (self.schematic_side, "panel:schematic"),
                            (self.schematic, "panel:schematic"), (self.viewport, "panel:view"),
                            (self.results_bar, "panel:results")):  # fmt: skip
            widget.setProperty("help", key)
        self.apply_toolbar_style()
        # On macOS, Settings… moves to the application menu, where Mac users look for it.
        self.actions_by_name["settings"].setMenuRole(QAction.MenuRole.PreferencesRole)
        pick = self.actions_by_name["pick"]
        pick.setCheckable(True)
        pick.setToolTip("Double-click faces in the view to pick them; drag still rotates")

    def open_material_builder(self, material=None) -> None:
        """The material builder (ADR 0020); with a project material, to save it as yours."""
        dialog = self.material_builder()
        if material is not None:
            dialog.key = dialog.parent_key = None
            dialog._load(material)
        dialog.exec()

    def material_builder(self):
        """The builder to show (tests replace this)."""
        from puzzle.gui.material_builder import MaterialBuilder

        return MaterialBuilder(self, self)

    def open_settings(self) -> None:
        """The Settings dialog (ADR 0024); what it changes shows at once."""
        if self.settings_dialog().exec():
            self.settings_changed()

    def settings_dialog(self):
        """The dialog to show (tests replace this)."""
        from puzzle.gui.settings_dialog import SettingsDialog

        return SettingsDialog(parent=self)

    def settings_changed(self) -> None:
        from puzzle.settings import reload

        reload()
        self.apply_theme()
        self.apply_toolbar_style()
        self.agent.agent = None  # the next message builds the agent with the new settings
        self.agent.input.update_hint()  # the send keys may have changed
        from puzzle.post.legend import Legend

        self.viewport.legend = Legend.from_settings()  # Settings > Results
        self._redraw_result()
        if self.session is not None:
            self.refresh()
        self.statusBar().showMessage("Settings saved", 5000)

    def apply_theme(self) -> None:
        """The chosen theme on the window, its icons and the 3D view (ADR 0045)."""
        from puzzle.gui import theme
        from puzzle.gui.icons import icon

        t = theme.apply()
        for name, action in self.actions_by_name.items():
            if not icon(name).isNull():  # redrawn in the new text colour
                action.setIcon(icon(name))
        from PySide6.QtWidgets import QToolButton

        for b in self.findChildren(QToolButton):  # the ribbons' tools
            if b.property("tool_icon"):
                b.setIcon(icon(b.property("tool_icon")))
        if self.viewport.plotter is not None:
            theme.view_background(self.viewport.plotter, t)
            self.viewport.view.refresh()

    def pick_view_background(self, colour: str | None = None) -> str | None:
        """Window → 3D view background…: a colour of the user's own behind the model,
        kept as a preference (Settings > Interface > 3D background) and shown now."""
        from PySide6.QtGui import QColor
        from PySide6.QtWidgets import QColorDialog

        from puzzle.gui import theme
        from puzzle.settings import current

        prefs = current()
        if colour is None:
            chosen = QColorDialog.getColor(QColor(prefs.get("interface.view_colour")), self,
                                           "3D view background")  # fmt: skip
            if not chosen.isValid():
                return None
            colour = chosen.name()
        prefs.set("interface.view_colour", colour)
        prefs.set("interface.view_background", "colour")
        prefs.save()
        if self.viewport.plotter is not None:
            theme.view_background(self.viewport.plotter)
            self.viewport.view.refresh()
        self.viewport.shown["background"] = colour
        return colour

    def new_project(self, root: Path, name: str, units: str | None = None) -> None:
        """Create an empty project in `root` and open it; `units` (a unit system) makes
        the project show those units to everyone who opens it (ADR 0030). A folder
        that holds a project already is refused, never replaced (GUI-19)."""
        from puzzle.model.schema import Project, ProjectUnits
        from puzzle.project.store import create_project

        project = Project(name=name)
        if units is not None:
            project.add(ProjectUnits(system=units))
        try:
            root.mkdir(parents=True, exist_ok=True)
            create_project(project, root)
        except (PuzzleError, OSError) as exc:
            self.report(exc)
            return
        self.open(root)
        from puzzle.settings import current

        if current().get("advisor.open_new"):  # a new project: the Advisor shows the way
            self.docks.show("advisor")
            if self.agent_dock.isHidden():  # alone on its side: narrow, the view keeps room
                self.resizeDocks([self.advisor_dock], [320], Qt.Orientation.Horizontal)

    def _new_dialog(self, then=None, folder: Path | None = None) -> None:
        """The New project form; `then()` after the project opens (a dropped CAD file's
        import), `folder` its suggested place."""
        from puzzle.gui.quick_form import Ask, folder_name
        from puzzle.model.units import SYSTEMS
        from puzzle.settings import current

        mine = current().get("units.system")
        systems = [(label, key) for key, (label, _) in SYSTEMS.items()]
        systems.sort(key=lambda p: p[1] != mine)  # the user's own first
        got = self.ask_form(
            "New project",
            [
                Ask(
                    "folder",
                    "Folder",
                    kind="folder",
                    help="Where the project's files go",
                    default=str(folder) if folder else None,
                ),
                Ask("name", "Name", kind="text", follow=lambda v: folder_name(v["folder"])),
                Ask("units", "Units", choices=systems),
            ],
            check=lambda v: (
                "Choose a folder"
                if not v["folder"]
                else _holds_project(Path(v["folder"]))
                or ("Give it a name" if not v["name"] else None)
            ),
        )
        if got is not None:
            self.new_project(Path(got["folder"]), got["name"], got["units"])
            if then is not None and self.session is not None:
                then()

    # --- jobs with a runner (ADR 0067) -------------------------------------------

    def _pending_studies(self) -> set[str]:
        """Study ids with a solve that is with a job runner (the pending file: cheap)."""
        from puzzle.jobs import pending

        if self.session is None:
            return set()
        return {e["study"] for e in pending.entries(self.session.root) if e.get("study")}

    def open_jobs(self) -> None:
        self.docks.show("jobs")
        self.jobs.refresh()

    def _offer_pending(self) -> None:
        """A project opened with solves that went on without a Puzzle: say so, and offer
        to pick them all up."""
        from puzzle.jobs import pending

        waiting = [e for e in pending.entries(self.session.root)
                   if e.get("study") not in self.running and not pending.followed(e)]  # fmt: skip
        if not waiting:
            return
        n = len({e.get("workdir") for e in waiting})
        words = f"{n} solve{'s' if n != 1 else ''} went on while Puzzle was closed"
        self.toasts.show(words, ("Pick them up", self.resume_all_jobs), state="info")

    def resume_all_jobs(self) -> None:
        """Every pending job, finished ones first (their results are waiting)."""
        from puzzle.jobs import overview

        root = self.session.root

        def done(rows) -> None:
            from puzzle.jobs import pending

            busy = {e["job"] for e in pending.entries(root) if pending.followed(e)}
            self.resume_jobs([r.job for r in overview.resume_order(rows) if r.job not in busy])

        self.background("Asking the job runner…", lambda _emit: overview.jobs(root), done,
                        lock=False)  # fmt: skip

    def resume_jobs(self, jobs: list[str]) -> Task | None:
        """Pick jobs up one after another, each like a run: the Solution panel and the
        Output log follow it, and its results show as a run's do."""
        from puzzle.jobs import pending

        queue = list(jobs)
        s = self.session

        def next_one(_ok: bool = True) -> Task | None:
            while queue:
                job = queue.pop(0)
                entry = next((e for e in pending.entries(s.root) if e["job"] == job), None)
                if entry is None:  # brought home with a sibling, or dismissed meanwhile
                    continue
                study = s.project.objects.get(_uuid(entry.get("study") or ""))
                if not isinstance(study, Study):
                    try:
                        s.resume(job)  # says the study is gone and drops the entry
                    except PuzzleError as exc:
                        self.report(exc)
                    continue
                if str(study.id) in self.running:
                    continue  # already followed here
                return self._start_run(
                    study, lambda emit, event, cancel, j=job: s.resume(
                        j, on_output=emit, on_event=event, cancel=cancel),
                    verb="Picking up", then=next_one)  # fmt: skip
            if not self.jobs_dock.isHidden():
                self.jobs.refresh()
            return None

        return next_one()

    def open_url(self, url) -> None:
        """A file or page in the system's own viewer (tests replace this)."""
        from PySide6.QtGui import QDesktopServices

        QDesktopServices.openUrl(url)

    # --- versions (ADR 0059) ----------------------------------------------------

    def open_versions(self) -> None:
        self.docks.show("versions")
        self.versions.refresh()

    def save_version(self, label: str = "", note: str = "", good: bool = False):
        try:
            v = self.session.save_version(label=label, note=note, good=good)
        except PuzzleError as exc:
            self.report(exc)
            return None
        words = f"Saved version {v.number}" + (f": {v.label}" if v.label else "")
        self.statusBar().showMessage(words, 6000)
        self.versions.refresh()
        return v

    def save_version_dialog(self) -> None:
        from puzzle.gui.quick_form import Ask

        if self.session is None:
            return
        got = self.ask_form(
            "Save version",
            [
                Ask("label", "Label", kind="text",
                    help="A few words, such as 'Before the redesign'"),
                Ask("note", "Note", kind="multiline"),
                Ask("good", "Known good",
                    choices=[("Not marked", False), ("Mark it known good", True)]),
            ],
            intro="Keeps the project as it is now, to come back to (Project → Versions…). "
            "Puzzle also keeps versions itself, before runs and after a run of changes.",
        )  # fmt: skip
        if got is not None:
            self.save_version(got["label"], got["note"], bool(got["good"]))

    def restore_version(self, number, confirm: bool = True) -> bool:
        """Make the project version `number`'s (or "good") after asking; undo takes it
        back."""
        from puzzle.gui.quick_form import Ask
        from puzzle.project import versions

        try:
            v = versions.get(self.session.root, number)
        except PuzzleError as exc:
            self.report(exc)
            return False
        if confirm:
            got = self.ask_form(
                f"Restore version {v.number}?",
                [Ask("sure", "Restore", choices=[("Restore it", True), ("Cancel", False)])],
                intro=f"{v.what} ({v.when.astimezone():%Y-%m-%d %H:%M}, by {v.by}). The "
                "project as it is now is kept as a version first, and Undo takes the "
                "restore back. Results stay.",
            )
            if got is None or not got["sure"]:
                return False
        try:
            self.session.restore_version(v.number)
        except PuzzleError as exc:
            self.report(exc)
            return False
        self.reload()
        self.statusBar().showMessage(f"Restored version {v.number}: {v.what}", 8000)
        self.versions.refresh()
        return True

    def roll_back_good(self, confirm: bool = True) -> bool:
        return self.restore_version("good", confirm)

    def save_as(self, dest: Path, name: str, open_copy: bool = True, version=None):
        """Save as New Project: a full, independent copy of the open project in `dest`
        (puzzle.project.copy), then open the copy if asked."""
        from puzzle.project.copy import save_as

        try:
            done = save_as(self.session.root, dest, name, version=version)
        except PuzzleError as exc:
            self.report(exc)
            return None
        self.statusBar().showMessage(done.summary(), 8000)
        if open_copy:
            self.open(done.root)
        return done

    def _save_as_dialog(self, version=None) -> None:
        from puzzle.gui.quick_form import Ask

        if self.session is None:
            return
        here = self.session.root
        got = self.ask_form(
            "Save as new project",
            [
                Ask("name", "Name", kind="text", default=f"{self.session.project.name} copy"),
                Ask("folder", "Folder", kind="folder",
                    help="A new or empty folder outside this project's"),
                Ask("open", "Then", choices=[("Open the copy", True),
                                             ("Stay in this project", False)]),
            ],
            intro=(f"A new project from version {version}: " if version is not None
                   else "A full copy: ")
            + "geometry and its files, meshes, results, imported fields, versions and "
            "history. The two projects are independent afterwards.",
            check=lambda v: (
                "Choose a folder"
                if not v["folder"]
                else (
                    "Choose a folder outside this project's"
                    if Path(v["folder"]).resolve() == here.resolve()
                    or here.resolve() in Path(v["folder"]).resolve().parents
                    else ("Give it a name" if not v["name"] else None)
                )
            ),
        )  # fmt: skip
        if got is not None:
            self.save_as(Path(got["folder"]), got["name"], bool(got["open"]), version)

    def _open_dialog(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "Open a Puzzle project")
        if path:
            self.open(Path(path))

    def undo(self) -> None:
        """Undo the latest action: a pick, while picking and since the last project
        change (ADR 0034), else the project's last command."""
        if self.viewport.picking and self.viewport.undo_pick():
            return
        if self.session is None:
            return
        if self.workbench.sketching is not None:  # Ctrl+Z belongs to the sketch (GUI-26)
            self.statusBar().showMessage(
                "Finish or cancel the sketch first: Undo acts on the project", 8000)  # fmt: skip
            return
        try:
            self.session.undo()
        except PuzzleError as exc:
            self.report(exc)
        self.refresh()

    def redo(self) -> None:
        """Take back the last undo (UX-4): the project's, never a pick's or a sketch's."""
        if self.session is None:
            return
        if self.workbench.sketching is not None:
            self.statusBar().showMessage(
                "Finish or cancel the sketch first: Redo acts on the project", 8000)  # fmt: skip
            return
        try:
            self.session.redo()
        except PuzzleError as exc:
            self.report(exc)
        self.refresh()

    def delete_selected(self) -> None:
        """Delete what the tree has selected: one item as before (results asked first),
        several as one batch, so one undo, after one question naming them."""
        from puzzle.gui import deleting
        from puzzle.gui.tree import ROLE as TREE_ROLE

        if self.session is None:
            return
        if self.workbench.sketching is not None:  # Delete belongs to the sketch (GUI-26)
            self.workbench.workspace.delete_selected()
            return
        from PySide6.QtWidgets import QApplication

        focus = QApplication.focusWidget()
        for panel in (self.schematic, self.schematic_panel):  # its own selection (SCH-UX-1)
            if focus is not None and (focus is panel.canvas or panel.canvas.isAncestorOf(focus)):
                panel.delete_selection()
                return
        if not self._delete_acts_on_tree():
            return
        nodes = [i.data(0, TREE_ROLE) for i in self.tree.selectedItems()]
        node = self.tree.current()
        if node is not None and node not in nodes:
            nodes = [node]
        runs = self._store().runs() if any(n.kind == "run" for n in nodes) else []
        names = {
            r.run_id: f"the results of {r.study_name} ({r.started_at.astimezone():%Y-%m-%d %H:%M})"
            for r in runs
        }
        plan = deleting.plan(self.session.project, nodes, lambda r: names.get(r, "results"))
        if not plan:
            return
        if len(plan.names) == 1 and plan.runs:  # one run: its own question
            self.delete_run(plan.runs[0])
            return
        if len(plan.names) > 1 and not self.ask_yes("Delete", deleting.question(plan)):
            return
        if plan.commands:
            done = (self.submit(plan.commands[0]) if len(plan.commands) == 1
                    else self.submit_batch(plan.commands))  # fmt: skip
            if done is None:  # refused (say, a part still used): nothing deleted
                return
        for run_id in plan.runs:
            self.delete_run(run_id, confirm=False)
        undo = self.actions_by_name["undo"].shortcut().toString(
            QKeySequence.SequenceFormat.NativeText)  # fmt: skip
        what = plan.names[0] if len(plan.names) == 1 else f"{len(plan.names)} items"
        back = f"{undo or 'Undo'} brings {'it' if len(plan.names) == 1 else 'them'} back"
        if plan.runs:  # results are a cache: undo restores the model, never a run
            back = f"{undo or 'Undo'} brings back all but the results"
        self.statusBar().showMessage(f"Deleted {what}; {back}", 8000)

    def _delete_acts_on_tree(self) -> bool:
        """Delete takes the Model tree's selection only while the tree is shown, and not
        when another list, table or canvas has the focus: its Delete is its own (GUI-1)."""
        from PySide6.QtWidgets import QAbstractScrollArea, QApplication

        if self.left_tabs.currentWidget() is not self.tree:
            self.statusBar().showMessage(
                "Delete removes what the Model tab has selected: open the Model tab", 8000
            )
            return False
        focus = QApplication.focusWidget()
        inside = focus is self.tree or (focus is not None and self.tree.isAncestorOf(focus))
        return inside or not isinstance(focus, QAbstractScrollArea)

    def delete_run(self, run_id: str, confirm: bool = True) -> bool:
        """Delete a stored result set (asked first): results are a cache, so the study
        runs again to make them, but that may take long."""
        from puzzle.gui.choices import solver_label

        store = self._store()
        try:
            record = store.get_run(run_id)
        except KeyError:
            return False
        when = f"{record.started_at.astimezone():%Y-%m-%d %H:%M}"
        question = (
            f"Delete the results of {record.study_name} ({solver_label(record.solver)}, "
            f"{when})? The study keeps its setup; running it again makes them anew."
        )
        if confirm and not self.ask_yes("Delete results", question):
            return False
        if getattr(self, "_result_run", None) == run_id:  # not on screen any more
            self.result = None
            self._result_run = None
            self.viewport.clear()
            self.set_context("model")
        store.delete_run(run_id)
        self.refresh()
        self.statusBar().showMessage(f"Deleted the results of {record.study_name} ({when})", 8000)
        return True

    def add_material(self, key: str) -> None:
        self.submit(AddLibraryMaterial(key=key))

    def _add_material_dialog(self) -> None:
        """The library grouped by type, group and alloy, with a search (MaterialPicker)."""
        if self.session is None:
            return
        key = self.pick_material()
        if key:
            self.add_material(key)

    def pick_material(self) -> str | None:
        """A library key from the picker, or None (tests replace this)."""
        from puzzle.gui.material_builder import MaterialPicker

        picker = MaterialPicker(self)
        return picker.key if picker.exec() else None

    def mesh_selected(self) -> Task | None:
        if self.session is None:
            return None
        comp = self._component_of(self.tree.current())
        if self.left_tabs.currentWidget() is self.mesh_bench:
            comp = self.mesh_bench.component_obj()
        comps = self.session.project.of_type(Component)
        if comp is None and len(comps) == 1:  # UX-13: the only one needs no selecting
            comp = comps[0]
        if comp is None and comps:
            from puzzle.gui.quick_form import Ask

            got = self.ask_form(
                "Mesh",
                [Ask("component", "Component", choices=[(c.name, str(c.id)) for c in comps])],
            )
            comp = (
                None if got is None else self.session.project.objects.get(_uuid(got["component"]))
            )
            if comp is None:
                return None
        if comp is None:
            from puzzle.gui import menus

            self.toasts.show("Nothing to mesh yet: make a component first", (
                "New component…", lambda: menus.new_component(self)), state="info")  # fmt: skip
            return None
        return self.start_meshing(comp)

    def start_meshing(self, comp, then=None) -> Task | None:
        """Mesh a component in the background; keep the mesh, its maps and its quality
        report (ADR 0019); `then(meshed)` after."""
        from puzzle.mesh import generate_mesh

        s = self.session
        out = s.root / WORK_DIR / "gui-mesh" / str(comp.id)
        from puzzle.suppress import applied

        # The GUI may edit while this meshes; suppressed geometry is left out, as in a run.
        project = applied(copy.deepcopy(s.project))
        key = self._mesh_key(comp)  # what it is made from, before any edit meanwhile

        def work(_emit):
            return generate_mesh(project, comp.id, s.root, out)

        def done(meshed) -> None:
            self.meshes[str(comp.id)] = meshed.mesh
            self.mesh_keys[str(comp.id)] = key
            self.mesh_names[str(comp.id)] = meshed.names
            self.mesh_boundaries[str(comp.id)] = meshed.boundaries
            self.mesh_vertices[str(comp.id)] = meshed.vertices
            self.mesh_anchors[str(comp.id)] = meshed.anchors
            self.mesh_selections[str(comp.id)] = meshed.selections
            self.mesh_quality[str(comp.id)] = meshed.quality
            self.mesh_element_quality[str(comp.id)] = meshed.element_quality
            # A new mesh: the last contact check was on the old one.
            self.contacts.initial.found.pop(str(comp.id), None)
            self.contacts.initial.warnings.pop(str(comp.id), None)
            self.refresh_problems()
            for w in meshed.warnings:
                self.log.appendPlainText(f"mesh: {w}")
            cells = sum(len(b.ids) for b in meshed.mesh.blocks if b.dim == 3)
            self.statusBar().showMessage(f"Meshed {comp.name}: {cells:,} elements", 8000)
            self.toasts.show(f"Meshed {comp.name}: {cells:,} elements")
            if then is not None:
                then(meshed)
            else:
                self._selected()

        def failed(exc) -> None:  # the log has why (`report`); the note says it failed
            def why() -> None:
                self.fold_messages(False)
                self.output_tabs.setCurrentWidget(self.log)

            self.toasts.show(f"Meshing {comp.name} failed", ("Show why", why), state="error")

        return self.background(f"Meshing {comp.name}…", work, done, failed=failed)

    def run_studies(self, ids: list[str] | None) -> None:
        """Run studies one after another (ADR 0073): every study when `ids` is None,
        sources of transfers first; one that fails goes on to the next."""
        from puzzle import run_queue

        if self.session is None:
            return
        busy = self.running | set(self.run_queue)
        order = run_queue.in_order(self.session.project, ids)
        self.run_queue += [str(s.id) for s in order if str(s.id) not in busy]
        if self._queue_cancel is None:  # nothing of the queue running yet: start it
            self._queue_done = []
            self._run_next()

    def queue_busy(self) -> bool:
        return self._queue_cancel is not None or bool(self.run_queue)

    def _run_next(self, ok: bool | None = None) -> None:
        from uuid import UUID

        from puzzle import run_queue

        if ok is not None and self._queue_study is not None:
            self._queue_done.append(run_queue.Outcome(
                self._queue_study, error=None if ok else RuntimeError("failed")))  # fmt: skip
        self._queue_cancel, self._queue_study = None, None
        while self.run_queue:
            study = self.session.project.objects.get(UUID(self.run_queue.pop(0)))
            if not isinstance(study, Study):
                continue  # deleted while it waited

            def call(emit, event, cancel, s=self.session, sid=str(study.id)):
                return s.submit(RunStudy(study=sid), on_output=emit, on_event=event,
                                cancel=cancel)  # fmt: skip

            # The queue holds the run's cancel from the start: Stop all before the solve's
            # thread is up still stops it.
            self._queue_study, self._queue_cancel = study, threading.Event()
            self._start_run(study, call, then=self._run_next, cancel=self._queue_cancel)
            return
        if len(self._queue_done) > 1:
            text = run_queue.summary(self._queue_done)
            failed = any(not o.ok for o in self._queue_done)
            self.toasts.show(text, state="error" if failed else "info")
            self.statusBar().showMessage(text, 10000)
        self._queue_done = []

    def stop_all(self) -> None:
        """Stop the running study of the queue and start no more (ADR 0073)."""
        left = len(self.run_queue)
        self.run_queue.clear()
        if self._queue_cancel is not None:
            self._queue_cancel.set()
        if left:
            self.statusBar().showMessage(f"Stopped; {left} studies not started", 8000)

    def study_to_run(self) -> Study | None:
        """The study Run means (UX-13): the selected one; else the study of the selected
        run or result, or of the selected component when it has one; else the project's
        only study; else one asked for in a form. None (said in a toast with New
        study… or New analysis…) when there is none."""
        from puzzle.gui.quick_form import Ask

        project = self.session.project
        studies = project.of_type(Study)
        node = self.tree.current()
        obj = self._object(node)
        if isinstance(obj, Study):
            return obj
        if node is not None and node.kind in ("run", "result", "result_group"):
            record = next((r for r in self._store().runs() if r.run_id == node.object), None)
            found = project.objects.get(_uuid(record.study_id)) if record else None
            if isinstance(found, Study):
                return found
        from puzzle.gui.result_tools import current_source

        shown = current_source(self) if getattr(self, "context", "") == "results" else None
        found = next((s for s in studies if str(s.id) == shown), None)
        if found is not None:  # the results in the view
            return found
        comp = self._component_of(node)
        if comp is not None:
            mine = [s for s in studies if s.component == comp.id]
            if len(mine) == 1:
                return mine[0]
            studies = mine or studies
        if len(studies) == 1:
            return studies[0]
        if not studies:
            from puzzle.gui import menus

            self.toasts.show("Nothing to run yet: make a study first", (
                "New study…", lambda: menus.new_study(self)), state="info")  # fmt: skip
            return None
        got = self.ask_form("Run", [Ask("which", "Study", choices=[(s.name, str(s.id))
                                                                  for s in studies])])  # fmt: skip
        return None if got is None else project.objects.get(_uuid(got["which"]))

    def run_selected(self) -> Task | None:
        if self.session is None:
            return None
        study = self.study_to_run()
        if study is None:
            return None
        s, sid = self.session, str(study.id)
        return self._start_run(study, lambda emit, event, cancel: s.submit(
            RunStudy(study=sid), on_output=emit, on_event=event, cancel=cancel))  # fmt: skip

    def _start_run(
        self,
        study: Study,
        call,
        *,
        verb: str = "Running",
        then=None,
        cancel: threading.Event | None = None,
    ) -> Task:
        """A run in the background, followed by the Solution panel and the Output log:
        `call(emit, emit_event, cancel)` runs it (a submit, or a resume, ADR 0067);
        `then(ok)` afterwards (the next job to pick up)."""
        self.fold_messages(False)
        # The Solution tab comes forward (ADR 0054); the log is one tab away.
        self.output_tabs.setCurrentWidget(self.solution)
        self.log.appendPlainText(f"--- {study.name}: {study.solver}")
        from puzzle.gui.choices import solver_label

        cancel = cancel if cancel is not None else threading.Event()
        self.solution.start(f"{study.name}: {solver_label(study.solver)}", cancel)

        sid = str(study.id)
        root = self.session.root  # the project it ran for: another may be open by its end

        def work(emit, emit_event):
            return call(emit, emit_event, cancel)

        def here() -> bool:
            if self.session is not None and self.session.root == root:
                return True
            self.log.appendPlainText(f"{study.name} ended in {root.name}, no longer open "
                                     "here: its results are kept there")  # fmt: skip
            return False

        def done(outcome) -> None:
            self.solves.pop(sid, None)
            if not here():  # GUI-2: never selected in another project's store
                return
            self._after_run(outcome, study, sid)
            if then is not None:
                then(True)

        def failed(exc) -> None:
            self.solves.pop(sid, None)
            if not here():
                return
            self._run_failed(exc, study, sid)
            if then is not None:
                then(False)

        self.running.add(sid)
        self.solves[sid] = (study.name, cancel)
        self.refresh()  # the tree shows it running
        from puzzle import progress

        return self.background(
            f"{verb} {study.name}…",
            work,
            done,
            failed=failed,
            on_event=self.solution.add,
            cancel=cancel,
            fraction=lambda: progress.state(self.solution.events).fraction(),
        )

    def _after_run(self, outcome, study: Study, sid: str) -> None:
        self.running.discard(sid)
        self.failed_studies.pop(sid, None)
        self.refresh()
        run = outcome.run
        cached = " (reused an identical run)" if run is not None and run.cached else ""
        self.solution.finish(True, "Reused an identical earlier run" if cached else "")
        self.statusBar().showMessage(f"{study.name} finished{cached}", 8000)
        self.fold_messages(True)  # good news needs no log; it stays one click away
        if run is not None and run.run_id:
            self.tree.select(Node("run", run.run_id, "", ""))
            self._select_run(run.run_id)
            rid = run.run_id
            self.toasts.show(
                f"{study.name} finished{cached}",
                ("Show results", lambda: self._show_run(rid)),
            )
        else:
            self.toasts.show(f"{study.name} finished{cached}")

    def _run_failed(self, exc, study: Study, sid: str) -> None:
        self.running.discard(sid)
        self.failed_studies[sid] = datetime.datetime.now(datetime.UTC)
        stopped = getattr(exc, "code", "") == "stopped"
        self.solution.finish(
            False, "Stopped" if stopped else "Failed: see the messages and the Output log"
        )
        if self.solution.events:  # how it got there explains more than the log tail
            self.output_tabs.setCurrentWidget(self.solution)
        self.refresh()
        loose = [p for p in self.session.project.problems()
                 if p.code == "unconstrained" and p.object == study.name]  # fmt: skip
        if not stopped and getattr(exc, "code", "") == "inconsistent":
            self.output_tabs.setCurrentWidget(self.problems)  # refused before solving (UX-37)
        if stopped:
            self.toasts.show(f"{study.name} stopped", state="info")
        elif loose:  # UX-8: the action the message names, one click away
            self.toasts.show(f"{study.name} has no support", (
                "Add fixed support…", lambda: self._add_support(study)), state="error")  # fmt: skip
        else:
            self.toasts.show(f"{study.name} failed", ("Show why", self.open_solution),
                             state="error")  # fmt: skip

    def _add_support(self, study: Study) -> None:
        """A fixed support on the study's component's solid mechanics (UX-8)."""
        from puzzle.gui import menus
        from puzzle.model.catalog import spec

        comp = self.session.project.objects.get(study.component)
        index = next((i for i, p in enumerate(getattr(comp, "physics", []))
                      if p.type == "solid_mechanics"), None)  # fmt: skip
        if index is not None:
            menus.add_feature(self, comp, index, spec("solid_mechanics", "fixed"))

    # --- selection ---------------------------------------------------------------

    def refresh_view(self) -> None:
        """Draw the view again from what is selected (the view bar's Refresh view, F5;
        Window → Refresh view), for when a change didn't show."""
        plotter = self.viewport.plotter
        camera = plotter.camera_position if plotter is not None else None
        self._selected()
        if camera is not None:
            plotter.camera_position = camera  # a refresh doesn't move the view
            self.viewport.view.refresh()

    def _aside(self, what: str, work) -> None:
        """Side work of a selection (the Advisor, marks): a failure is logged, never
        left to stop Properties showing what was picked (I5)."""
        try:
            work()
        except Exception:  # noqa: BLE001 - logged with its traceback (gui.errors)
            import logging

            logging.getLogger("puzzle.gui").exception("%s failed", what)

    def _selected(self) -> None:
        """Show what the tree has selected: Properties, the view, its symbols. Timed, so
        a slow one says in the log which part took the time (gui/timing.py)."""
        from puzzle.gui import timing

        node = self.tree.current()
        with timing.action(f"showing {node.label if node is not None else 'nothing'}"):
            self._show_selected()
        if getattr(self, "agent", None) is not None:
            self._aside("the agent's context", self.agent.show_context)  # UXA-3

    def _show_selected(self) -> None:
        from puzzle.gui.timing import step

        if getattr(self, "advisor_dock", None) is not None and self.advisor_dock.isVisible():
            with step("Advisor"):
                self._aside("the Advisor", self.advisor.refresh)  # about what is selected
        if self.left_tabs.currentWidget() is self.workbench:
            self.show_workbench_part()
            return
        if self.left_tabs.currentWidget() is self.mesh_bench:
            self.show_mesh_bench()
            return
        node = self.tree.current()
        s = self.session
        if s is None or node is None:
            return
        names = {str(o.id): o.name for o in s.project.objects.values()}
        if node.kind in ("run", "result", "result_group"):
            with step("results"):
                self._select_run(node.object, node.path if node.kind == "result" else None)
            return
        if node.kind in ("sweep", "compare"):
            runs = [r for r in self._store().runs() if r.study_id == node.object and r.point]
            self.properties.show_text(
                {"Points run": len({r.point for r in runs}), "Compare": "double-click Compare…"}
            )
            return
        obj = s.project.objects.get(_uuid(node.object)) if node.object else None
        if not isinstance(obj, ResultProbe):
            self._aside("closing the linearization", self._drop_linearization)
        if node.kind == "group" and obj is not None:  # a folder: what it holds, by name
            self.properties.show_text(self._group_rows(obj))
            return
        if node.kind == "folder":  # a default folder (gui.tree): what it holds
            item = self.tree.item_for(node)
            held = [] if item is None else [item.child(i).text(0)
                                            for i in range(item.childCount())]  # fmt: skip
            owner = obj.name if obj is not None else ""
            self.properties.show_text({"Folder": node.label, "In": owner,
                                       "Holds": ", ".join(held) or "nothing yet "
                                       "(right-click to add)"})  # fmt: skip
            return
        if obj is None:
            self.properties.show_text({"project": s.project.name} if node.kind == "project" else {})
            return
        if node.kind == "coupling" and isinstance(obj, Component):  # ADR 0111: in words
            from puzzle.couplings import describe

            name = obj.couplings[int(node.path.split(".")[1])]
            self.properties.show_text(describe(obj, name))
            return
        from puzzle.gui.choices import choices
        from puzzle.model.schema import Operator

        project = s.project
        with step("problems"):
            self._aside("marking problems", lambda: self._mark_problems(obj.name))

        def options(path):
            if isinstance(obj, Operator):  # ADR 0062: from the results it reads
                from puzzle.gui import operators

                found = operators.choices(self, obj, path)
                if found is not None:
                    return found
            return choices(project, obj, path)

        with step("Properties"):
            self.properties.show_object(
                str(obj.id), obj.model_dump(mode="json"), node.path, names, options
            )
        if isinstance(obj, Operator):
            from puzzle.gui import operators

            operators.show(self, obj)
            self.set_context("model")
            self._show_driven(obj)  # a Number or Slider: the geometry it drives
            return
        from puzzle.gui import field_view

        with step("Properties"):
            field_view.show_properties(self, obj, node)  # ADR 0044: uses, and the chain
            parts = node.path.split(".")
            if isinstance(obj, Component) and len(parts) == 2 and parts[0] == "parts":
                from puzzle.gui.element_choice_dialog import add_to_properties

                add_to_properties(self, obj, obj.parts[int(parts[1])].name)  # ADR 0082 7
            if isinstance(obj, Component) and len(parts) == 2 and parts[0] == "contacts":
                from puzzle.gui import thread_profile

                thread_profile.add_to_properties(self, obj.contacts[int(parts[1])])  # 0076
        if isinstance(obj, ResultDefinition):
            self.show_derived(obj)
            return
        if isinstance(obj, ResultProbe):
            self._show_kept_probe(obj)
            return
        self.set_context("model")
        if isinstance(obj, ImportedField) and field_view.show_field(self, obj, node):
            return  # its values on the faces it feeds, or its points (ADR 0044)
        comp = self._component_of(node)
        built = obj if isinstance(obj, ConstructionGeometry | CoordinateSystem) else None
        if comp is None and built is not None:  # drawn over the first component
            comps = s.project.of_type(Component)
            comp = comps[0] if comps else None
        if comp is None:
            return
        mesh = self.current_mesh(comp)
        if mesh is None:
            with step("geometry preview"):
                mesh = self._preview(comp)
        if mesh is None:
            return
        highlight = None
        if node.kind == "selection" and isinstance(obj, Geometry):
            for part in comp.parts:
                if str(part.geometry) == str(obj.id):
                    highlight = f"{part.name}/{node.label}"
                    break
        elif node.kind in ("feature", "assignment"):
            highlight = self._feature_selection(obj, node.path)
        entities = self._entities_of(comp, highlight) if highlight else []
        if node.kind == "operation":  # the faces this step made (its pattern copies too)
            names = self.mesh_names.get(str(comp.id), {})
            mine = (f"{node.label}/", f"{node.label}#")
            entities = [e for e, (_, n) in names.items() if e[0] == 2 and n.startswith(mine)]
        self.mesh_component = str(comp.id)
        self.pick_bar.set_planar(comp.dimension != "3d")
        self.viewport.boundaries = self.mesh_boundaries.get(str(comp.id), {})
        self.viewport.vertices = self.mesh_vertices.get(str(comp.id), {})
        with step("view"):
            self.viewport.show_mesh(mesh, highlight if highlight in mesh.groups else None, entities)
        if isinstance(built, CoordinateSystem):  # its triad (ADR 0049)
            import numpy as np

            size = 0.25 * float(np.linalg.norm(np.ptp(mesh.coords, axis=0)))
            self.viewport.show_triad(built, size)
            built = None
        if built is not None:  # a construction path or plane (ADR 0046) over the model
            import numpy as np

            a, b = built.frame(s.project)
            # A plane wider than the model is across it, and never lost inside a slender
            # part: at least a quarter of the model's size.
            size = 0.0
            if built.type == "plane":
                across = np.ptp(mesh.coords - np.outer(mesh.coords @ b, b), axis=0).max()
                whole = np.linalg.norm(np.ptp(mesh.coords, axis=0))
                size = float(max(1.6 * across, 0.25 * whole))
            self.viewport.show_construction(built.type, a, b, size)
        with step("supports and loads"):
            self._show_symbols(comp, mesh, node)
        with step("shown always"):
            self._show_extras(mesh, obj)
        if node.kind == "feature":  # a field-fed one: its mapped values (ADR 0044)
            with step("field values"):
                field_view.show_feature(self, comp, node, mesh)

    # --- the Geometry tab (ADR 0017) --------------------------------------------------

    def set_context(self, context: str) -> None:
        """What is on screen: "model", "geometry", "sketch" or "results" (ADR 0029).
        The results bar belongs to results, the ribbon to geometry and sketches. While
        the schematic fills the centre, it stays the context (a selection made there
        still fills Properties, ADR 0058)."""
        if getattr(self, "schematic", None) is not None and self.centre.currentWidget() is \
                self.schematic:  # fmt: skip
            context = "schematic"
        self.context = context
        if hasattr(self, "context_label"):
            self.context_label.setText(CONTEXT_NAMES.get(context, context))
        self.results_bar.setVisible(context == "results" and self.result is not None)
        self.results_ribbon.setVisible(context == "results" and self.result is not None)
        self.workbench.ribbon.setVisible(context in ("geometry", "sketch"))
        self.mesh_bench.ribbon.setVisible(context == "mesh")
        if hasattr(self, "model_ribbon"):
            self.model_ribbon.setVisible(context == "model" and self.session is not None)

    def _tab_changed(self) -> None:
        current = self.left_tabs.currentWidget()
        sketch = self.workbench.workspace if self.workbench.sketching is not None else None
        if sketch is not None:  # the canvas only with its tab; back where it was (GUI-27)
            if current is self.workbench:
                self.centre.setCurrentWidget(sketch)
                self.set_context("sketch")
                return
            if self.centre.currentWidget() is sketch:
                self.centre.setCurrentIndex(0)
        on = current is self.schematic_side
        if on:
            self.schematic.refresh()
            self.centre.setCurrentWidget(self.schematic)
        elif self.centre.currentWidget() is self.schematic:
            self.centre.setCurrentIndex(0)  # the 3D view again
        if on:
            self.set_context("schematic")
        elif current is self.workbench:
            self.set_context("geometry")
            self.workbench.refresh()
        elif current is self.mesh_bench:
            self.set_context("mesh")
            self.mesh_bench.refresh()
        else:
            self.set_context("model")
        self._selected()

    def show_tool_panel(self, panel) -> None:
        self.show_tool(panel)

    def close_tool_panel(self) -> None:
        self.show_tool(None)

    def show_mesh_bench(self) -> None:
        """The Mesh tab's component: its mesh coloured by element shape quality once
        meshed (ADR 0019), else its preview."""
        comp = self.mesh_bench.component_obj()
        if comp is None:
            self.viewport.clear()
            return
        recipe = self.session.project.objects.get(comp.mesh)
        if recipe is not None and self.mesh_bench.tool is None:  # its settings, editable
            from puzzle.gui.choices import choices

            project = self.session.project
            names = {str(o.id): o.name for o in project.objects.values()}
            self.properties.show_object(
                str(recipe.id),
                recipe.model_dump(mode="json"),
                "",
                names,
                lambda path: choices(project, recipe, path),
            )
        mesh = self.current_mesh(comp)
        shape = self.mesh_element_quality.get(str(comp.id))
        if mesh is not None and shape:
            from puzzle.results.model import Field, Results, StepResult

            ids, values = shape
            field = Field("shape_quality", "element", ["value"], ids, values.reshape(-1, 1))
            results = Results(
                "mesh", [StepResult(1, "quality", 0.0, None, {"shape_quality": field})]
            )
            self.viewport.show_result(mesh, results, "shape_quality", deform=False)
            return
        mesh = mesh or self._preview(comp)
        if mesh is not None:
            rows = self.mesh_bench.body_methods()
            blocks = [f for _b, way, _w, faces in rows if way == "hexahedra" for f in faces]
            self.viewport.show_mesh(mesh, None, blocks)
            self.mesh_bench.show_methods()

    def show_workbench_part(self) -> None:
        """The Geometry tab's part on its own (with a tool's pending step, if any)."""
        geo = self.workbench.geometry()
        if geo is None:
            self.viewport.clear()
            return
        if self.workbench.sketching is not None:
            return
        steps = self.pending[1] if self.pending and self.pending[0] == geo.id else None
        kinds = [s["kind"] for s in steps if not s.get("suppressed")] if steps else None
        if kinds is None:
            kinds = [s.kind for s in geo.history if not s.suppressed]
        if geo.history and all(k == "sketch" for k in kinds):  # nothing solid to show yet
            self.viewport.clear()
            self.statusBar().showMessage(
                f"{geo.name} has only sketches so far: extrude or revolve one", 8000
            )
            return
        if self.workbench.tool is None:
            from puzzle.gui.choices import choices

            project = self.session.project
            names = {str(o.id): o.name for o in project.objects.values()}
            self.properties.show_object(
                str(geo.id),
                geo.model_dump(mode="json"),
                "",
                names,
                lambda path: choices(project, geo, path),
            )
        comp = self._standalone(geo)
        mesh = self._preview(comp)
        if mesh is None:
            return
        cid = str(comp.id)
        self.mesh_component = cid
        self.pick_bar.set_planar(comp.dimension != "3d")
        self.viewport.boundaries = self.mesh_boundaries.get(cid, {})
        self.viewport.vertices = self.mesh_vertices.get(cid, {})
        self.viewport.show_mesh(mesh, None, [])

    def highlight_part_selection(self, index: int) -> None:
        """The Geometry tab: one of the part's selections lit in the view."""
        geo = self.workbench.geometry()
        if geo is None or not 0 <= index < len(geo.selections):
            return
        comp = self._standalone(geo)
        mesh = self._preview(comp)
        if mesh is None:
            return
        name = f"{comp.parts[0].name}/{geo.selections[index].name}"
        self.mesh_component = str(comp.id)
        self.pick_bar.set_planar(comp.dimension != "3d")
        self.viewport.boundaries = self.mesh_boundaries.get(str(comp.id), {})
        self.viewport.vertices = self.mesh_vertices.get(str(comp.id), {})
        self.viewport.show_mesh(mesh, name if name in mesh.groups else None,
                                self._entities_of(comp, name))  # fmt: skip

    def preview_history(self, geo_id, history) -> None:
        """Preview the part with `history` instead of its own (None: its own again)."""
        self.pending = (geo_id, history) if geo_id is not None else None
        self._selected()

    def show_tool(self, panel) -> None:
        """A tool's options in the Properties dock (None: the properties again)."""
        if panel is None:
            self.side.setCurrentWidget(self.properties)
            self.properties_dock.setWindowTitle("Properties")
            return
        if self.side.indexOf(panel) < 0:
            self.side.addWidget(panel)
        self.side.setCurrentWidget(panel)
        self.properties_dock.setWindowTitle("Tool")
        self.properties_dock.show()  # a tool's options live here: never open it unseen
        self.properties_dock.raise_()

    def show_sketch(self, workspace) -> None:
        """The sketch canvas in the centre (None: the 3D view again)."""
        if workspace is None:  # the sketch canvases go, wherever the centre is (GUI-27)
            from puzzle.gui.sketcher import SketchWorkspace

            showing = self.centre.currentWidget()
            for i in reversed(range(self.centre.count())):
                old = self.centre.widget(i)
                if isinstance(old, SketchWorkspace):
                    self.centre.removeWidget(old)
                    old.deleteLater()
            if isinstance(showing, SketchWorkspace):
                self.centre.setCurrentIndex(0)
            if self.context == "sketch":
                self.set_context("geometry")
            return
        self.left_tabs.setCurrentWidget(self.workbench)
        self.set_context("sketch")
        self.centre.addWidget(workspace)
        self.centre.setCurrentWidget(workspace)

    def panels_in_order(self) -> list:
        """The panels F6 moves between, as they sit: the tree (or the Geometry and Mesh
        tabs' own), Properties, the 3D view, the messages, the agent's prompt."""
        view = getattr(self.viewport, "view", self.viewport)  # offscreen: no OpenGL view
        out = [self.left_tabs.currentWidget(), self.side, view,
               self.output_tabs.currentWidget(), getattr(self.agent, "input", None)]  # fmt: skip
        return [w for w in out if w is not None and w.isVisibleTo(self)]

    def focus_panel(self, step: int) -> object:
        """The keyboard focus to the next (or previous) panel; the widget focused."""
        from PySide6.QtWidgets import QApplication

        panels = self.panels_in_order()
        if not panels:
            return None
        now = QApplication.focusWidget()
        at = next((i for i, w in enumerate(panels) if now is not None and
                   (now is w or w.isAncestorOf(now))), -1)  # fmt: skip
        target = panels[(at + step) % len(panels)]
        chain = target if target.focusPolicy() != Qt.FocusPolicy.NoFocus else None
        if chain is None:  # a container: its first control that takes focus
            chain = next((c for c in target.findChildren(QWidget)
                          if c.focusPolicy() != Qt.FocusPolicy.NoFocus and c.isVisible()
                          and c.isEnabled()), target)  # fmt: skip
        dock = next((d for d in self.docks.panels.values() if d.isAncestorOf(target)), None)
        if dock is not None and dock.isHidden():
            dock.show()
        chain.setFocus(Qt.FocusReason.ShortcutFocusReason)
        self.focused_panel = target
        return chain

    def dragEnterEvent(self, event) -> None:  # noqa: N802 - Qt's name
        """A .puzzle archive (ADR 0061) or a CAD or faceted file (UX-10) dragged onto
        the window."""
        urls = event.mimeData().urls() if event.mimeData().hasUrls() else []
        if any(u.toLocalFile().lower().endswith((".puzzle", *CAD_FILES)) for u in urls):
            event.acceptProposedAction()
        else:
            super().dragEnterEvent(event)

    def dropEvent(self, event) -> None:  # noqa: N802 - Qt's name
        urls = event.mimeData().urls() if event.mimeData().hasUrls() else []
        archives = [u.toLocalFile() for u in urls if u.toLocalFile().endswith(".puzzle")]
        cad = [Path(u.toLocalFile()) for u in urls
               if u.toLocalFile().lower().endswith(CAD_FILES)]  # fmt: skip
        if cad and not archives:
            event.acceptProposedAction()
            self.drop_cad(cad)
            return None
        if not archives:
            return super().dropEvent(event)
        event.acceptProposedAction()
        from puzzle.gui.archive_dialog import open_archive

        open_archive(self, archives[0])
        return None

    def drop_cad(self, paths: list[Path]) -> None:
        """CAD files dropped (UX-10): imported into the open project, or a new project
        made for them first (the New project form, beside the first file)."""
        from puzzle.gui import menus

        def bring_in() -> None:
            for path in paths:
                menus.import_step_file(self, path)

        if self.session is not None:
            bring_in()
        else:
            first = paths[0]
            self._new_dialog(then=bring_in, folder=first.parent / first.stem)

    def _show_run(self, run_id: str) -> None:
        """A run's results in the view, from a toast's Show results."""
        self.raise_()
        self.tree.select(Node("run", run_id, "", ""))
        self._select_run(run_id)

    def _select_run(self, run_id: str, key: str | None = None) -> None:
        """A run's results in the view; `key` picks one of them (from the model tree)."""
        from puzzle.gui.choices import solver_label

        store = self._store()
        try:
            record = store.get_run(run_id)
        except KeyError:  # deleted, or another project open since (GUI-2)
            self.statusBar().showMessage("Those results are no longer there", 8000)
            return
        self._run_rows = {
            "Study": record.study_name,
            "Solver": solver_label(record.solver),
            "Ran": "natively" if record.runtime == "native" else f"in {record.runtime}",
            **({"Solver version": record.solver_version} if record.solver_version else {}),
            **({"Image": record.image_digest[:19]} if record.image_digest else {}),
            "Started": f"{record.started_at.astimezone():%Y-%m-%d %H:%M:%S}",
            "Duration (s)": round(record.duration_s, 2),
            "Result steps": record.steps,
        }
        self.properties.show_text(self._run_rows)
        if getattr(self, "_result_run", None) != run_id or self.result is None:
            self.result = (store.read_mesh(record.mesh_id), store.read_results(run_id))
            self._result_run = run_id
            if not self.solution.running:  # how this run converged (ADR 0054)
                self.solution.show_history(
                    f"{record.study_name}: {solver_label(record.solver)}, "
                    f"{record.started_at.astimezone():%Y-%m-%d %H:%M}",
                    store.read_progress(run_id),
                )
        study = self.session.project.objects.get(_uuid(record.study_id))
        self._result_component = getattr(study, "component", None)
        from puzzle.post.revolve import mark_dimension  # the store keeps no dimension

        mark_dimension(self.result[0], self.session.project.objects.get(self._result_component))
        from puzzle.post.expand import mark as mark_copies  # ADR 0081: drawn whole

        mark_copies(self.result[0], self.session.project.objects.get(self._result_component))
        # A result shown afresh starts in global axes (ADR 0049), or the plot's own.
        self.results_bar.set_systems(self.session.project, getattr(self, "_plot_axes", None))
        self._plot_axes = None
        self.results_bar.blockSignals(True)
        self.results_bar.load(self.result[1], key, axes=self._axes_type())
        self.results_bar.blockSignals(False)
        from puzzle.project.status import run_state

        state = run_state(record, self.session.project)
        self.results_bar.set_stale(state.reason if state.state == "out_of_date" else None)
        self.set_context("results")
        self._redraw_result()

    def show_derived(self, definition, key: str | None = None) -> None:
        """A derived result (ADR 0025), evaluated from its runs, in the view."""
        from puzzle.post.derived import evaluate

        try:
            d = evaluate(self.session.project, self._store(), definition)
        except PuzzleError as exc:
            self.result = None
            self.set_context("model")
            self.viewport.clear()
            self.report(exc)
            return
        for w in d.warnings:
            self.log.appendPlainText(f"{definition.name}: {w}")
        if d.warnings:
            self.statusBar().showMessage(f"{definition.name}: {d.warnings[0]}", 10000)
        self.result = (d.mesh, d.results)
        self._result_run = f"derived:{definition.id}"
        self._run_rows = {"Derived result": definition.name}
        self.results_bar.blockSignals(True)
        self.results_bar.load(d.results, key, items=d.items)
        self.results_bar.blockSignals(False)
        state = self.states.get(str(definition.id))
        stale = state is not None and state.state == "out_of_date"
        self.results_bar.set_stale(state.reason if stale else None)
        self.results_bar.rerun.setVisible(False)  # several studies may feed it
        self.set_context("results")
        self._redraw_result()

    def new_derived(self, method: str = "linear", study=None, definition=None):
        """The combination or equation dialog; OK makes (or changes) the derived result
        in one command."""
        from puzzle.commands.model import Create, Edit, EditOp
        from puzzle.gui.derived_dialog import CombinationDialog, EquationDialog, FatigueDialog

        project, store = self.session.project, self._store()
        if method == "error_estimate":  # ADR 0066: one short form
            from puzzle.gui.convergence_panel import error_estimate

            return error_estimate(self, study, definition)
        if method == "fatigue":
            dialog = FatigueDialog(project, store, self, definition=definition, study=study)
        elif method == "equation":
            dialog = EquationDialog(project, store, self, definition=definition, source=study)
        else:
            dialog = CombinationDialog(project, store, self, definition=definition, study=study)
        if not self.run_dialog(dialog):
            return None
        data = dialog.data()
        if definition is None:
            outcome = self.submit(Create(kind="result", data=data))
        else:
            current = definition.model_dump(mode="json")
            ops = [
                EditOp(op="set", path=k, value=v)
                for k, v in {
                    **{
                        k: None
                        for k in (
                            "quantity",
                            "source",
                            "expression",
                            "unit",
                            "source_point",
                            "fatigue",
                        )
                    },
                    **data,
                }.items()
                if current.get(k) != v
            ]
            outcome = self.submit(Edit(object=str(definition.id), ops=ops)) if ops else None
        if outcome is not None:
            name = data["name"]
            made = next(
                (o for o in self.session.project.of_type(ResultDefinition) if o.name == name), None
            )
            if made is not None:
                self.tree.select(Node("derived", str(made.id)))
        return outcome

    def _axes_system(self):
        from puzzle.model.schema import CoordinateSystem

        chosen = self.results_bar.axes.currentData()
        if self.session is None or chosen is None:  # global
            return None
        found = self.session.project.objects.get(_uuid(chosen))
        if not isinstance(found, CoordinateSystem):
            return None
        from puzzle.axes import absolute  # one that follows geometry or a part (ADR 0049)

        return absolute(self.session.project, found, self.session.root)

    def _axes_type(self) -> str | None:
        system = self._axes_system()
        return system.type if system is not None else None

    def _axes_changed(self) -> None:
        """Another coordinate system for the components: relabel, keep the result."""
        if self.result is None:
            return
        key = self.results_bar.field.currentData()
        self.results_bar.blockSignals(True)
        self.results_bar.load(self.result[1], key, axes=self._axes_type())
        self.results_bar.blockSignals(False)
        self._redraw_result()

    def _results_in_axes(self, mesh, results):
        """The shown results with vectors and tensors in the chosen system (cached for
        this run and system: the rotation is per node)."""
        system = self._axes_system()
        if system is None:
            return results
        from puzzle.post.axes import in_axes

        key = (id(results), str(system.id), system.model_dump_json())
        cache = getattr(self, "_axes_cache", None)
        if cache is None or cache[0] != key:
            self._axes_cache = (key, in_axes(mesh, results, system))
        return self._axes_cache[1]

    def _redraw_result(self) -> None:
        if self.result is None:
            return
        mesh, results = self.result
        results = self._results_in_axes(mesh, results)
        item = self.results_bar.item()
        field = item.field if item is not None else None
        steps = [s for s in results.steps if field in s.fields]
        if not field or not steps:
            return
        index = min(self.results_bar.step.value(), len(steps)) - 1
        try:
            self.viewport.show_result(
                mesh,
                results,
                field,
                step_index=index,
                deform=self.results_bar.deform.isChecked(),
                item=item,
                deform_factor=self._anim_factor,
            )
        except (KeyError, ValueError) as exc:
            self.statusBar().showMessage(str(exc), 8000)
            return
        self._show_fastener_forces(mesh)
        shown = self.viewport.shown
        self.results_bar.title.setText(shown.get("title", ""))
        unit = f" {shown['unit']}" if shown.get("unit") else ""
        self.statusBar().showMessage(
            f"{shown['scalar']} ({shown['step']}): {shown['min']:.4g} … {shown['max']:.4g}{unit}"
        )
        self._result_properties()

    def _show_fastener_forces(self, mesh) -> None:
        """Fasteners over a result (ADR 0027): tubes, red in tension and blue in
        compression, each labelled with its axial force in the display unit."""
        from puzzle.model.units import convert, pretty
        from puzzle.post.symbols import _fastener_symbols
        from puzzle.settings import current

        comp = self.session.project.objects.get(getattr(self, "_result_component", None))
        state = self.viewport.result_state or {}
        step = state.get("step")
        field = step.fields.get("fastener") if step is not None else None
        if comp is None or field is None or not getattr(comp, "connectors", None):
            return
        unit = current().display_units()["force"]
        hidden = self._hidden_bolt_names(comp)
        axial = field.values[:, field.components.index("axial")]
        tubes = []
        for g, c, value in zip(
            # One tube per bolt; heads and nuts aren't labelled.
            [g for g in _fastener_symbols(comp, mesh, self.session.project) if g.kind == "tube"],
            comp.connectors,
            axial,
            strict=False,
        ):
            if c.name in hidden:  # hidden in the view (its tube is still counted above)
                continue
            shown = convert(float(value), "N", unit)
            kind = "tension" if value >= 0 else "compression"
            tubes.append((g, f"{c.name}: {shown:.4g} {pretty(unit)} {kind}", value >= 0))
        self.viewport.show_fasteners(tubes)

    # --- animation (ADR 0038) ------------------------------------------------------

    def animation_frames(self) -> list[tuple[str, float | int]]:
        """("steps", index) for each step when the result has several, else
        ("deform", factor) over one loop of the deformation."""
        from puzzle.post.cuts import deformation_frames

        if self.result is None:
            return []
        item = self.results_bar.item()
        steps = [s for s in self.result[1].steps if item and item.field in s.fields]
        if len(steps) > 1:
            return [("steps", i + 1) for i in range(len(steps))]
        return [("deform", f) for f in deformation_frames()]

    def show_frame(self, frame) -> None:
        kind, value = frame
        if kind == "steps":
            self._anim_factor = 1.0
            self.results_bar.step.setValue(int(value))  # redraws
        else:
            self._anim_factor = float(value)
            self._redraw_result()

    def animate(self, on: bool) -> None:
        self._frames = self.animation_frames() if on else []
        self._frame_index = 0
        if on and self._frames:
            self._anim_timer.start()
        else:
            self._anim_timer.stop()
            self._anim_factor = 1.0
            self._redraw_result()

    def _next_frame(self) -> None:
        if not self._frames:
            return
        self.show_frame(self._frames[self._frame_index % len(self._frames)])
        self._frame_index += 1

    def save_animation(self, path=None):
        """One loop of the animation as a GIF (frames rendered off screen)."""
        from puzzle.post.cuts import save_gif

        if path is None:
            from PySide6.QtWidgets import QFileDialog

            path, _ = QFileDialog.getSaveFileName(
                self, "Save animation", "result.gif", "GIF (*.gif)"
            )
            if not path:
                return None
        playing = self.results_bar.play.isChecked()
        self.results_bar.play.setChecked(False)
        frames = []
        for frame in self.animation_frames():
            self.show_frame(frame)
            pixels = self.viewport.pixels()
            if pixels is not None:
                frames.append(pixels)
        self._anim_factor = 1.0
        self._redraw_result()
        if playing:
            self.results_bar.play.setChecked(True)
        if not frames:
            self.statusBar().showMessage("No 3D view here to record", 8000)
            return None
        out = save_gif(frames, Path(path))
        self.statusBar().showMessage(f"Saved {out.name} ({len(frames)} frames)", 8000)
        return out

    def _result_properties(self) -> None:
        """The shown result in Properties: its run, its range and where each extreme is
        (ADR 0032)."""
        shown = self.viewport.shown
        if shown.get("kind") != "result":
            return
        unit = f" {shown['unit']}" if shown.get("unit") else ""
        rows = dict(getattr(self, "_run_rows", {}))
        rows.update(
            {
                "Result": shown.get("scalar", ""),
                "Step": shown.get("step", ""),
                "Maximum": f"{shown['max']:.4g}{unit}",
                "Maximum at": _position(shown["max_at"]),
                "Minimum": f"{shown['min']:.4g}{unit}",
                "Minimum at": _position(shown["min_at"]),
            }
        )
        if shown.get("scale"):
            rows["Deformation scale"] = f"×{shown['scale']:.3g}"
        self.properties.show_text(rows)

    def keep_probe(self, probe: dict):
        """A view probe kept as a project object, read again for each run (ADR 0032)."""
        from puzzle.commands.model import Create
        from puzzle.model.schema import ResultProbe

        run_id = getattr(self, "_result_run", "") or ""
        if run_id.startswith("derived:"):
            source = run_id.removeprefix("derived:")
        elif run_id:
            source = self._store().get_run(run_id).study_id
        else:
            return None
        n = len(self.session.project.of_type(ResultProbe)) + 1
        steps = self.result[1].steps if self.result else []
        index = self.results_bar.step.value() - 1
        data = {
            "name": f"Probe {n}",
            "source": source,
            "quantity": probe["quantity"],
            "point": probe["point"],
            "step": -1 if index >= len(steps) - 1 else index,
        }
        return self.submit(Create(kind="probe", data=data))

    def show_probe(self, probe) -> None:
        """A kept probe: its value now, and its source's result with the probe marked."""
        from puzzle.post.probes import evaluate

        try:
            found = evaluate(self.session.project, self._store(), probe)
        except PuzzleError as exc:
            self.report(exc)
            self.properties.show_text({"Tool": probe.name, "Value": "not available"})
            return
        if probe.type == "linearized":  # the ASME breakdown, in its own panel
            from puzzle.gui.linearization_panel import LinearizationPanel
            from puzzle.post.probes import placed

            self._drop_linearization()
            self.linearization_panel = LinearizationPanel(
                self, placed(self.session.project, probe), found
            )
            self.show_tool(self.linearization_panel)
            self.properties_dock.setWindowTitle("Linearized stress")
            self.linearization_panel.show_report()
            return
        self._drop_linearization()
        if probe.type != "point":  # result tools (ADR 0042)
            from puzzle.gui.result_tools import rows
            from puzzle.post.probes import placed

            shown = rows(self, placed(self.session.project, probe), found)
            built = self.session.project.objects.get(probe.construction)
            if built is not None and probe.type in ("path", "linearized"):
                shown = {"Along": built.name} | shown
            self.properties.show_text(shown)
            return
        import numpy as np

        from puzzle.gui.viewport import _display

        value, unit = _display(np.array([found["value"]]), found["unit"])
        source = self.session.project.objects.get(probe.source)
        rows = {
            "Probe": probe.name,
            "Reads": found["label"],
            "Of": source.name if source is not None else "?",
            "At": _position(probe.point),
            "Value": f"{value[0]:.4g}" + (f" {unit}" if unit else ""),
        }
        if found["distance"] > 0:
            rows["Note"] = f"outside the mesh: read {_position_delta(found['distance'])} away"
        self.properties.show_text(rows)

    def _group_rows(self, group) -> dict:
        from puzzle.gui.tree import ROLE

        held = []
        for item in self.tree._items():
            parent = item.parent()
            up = parent.data(0, ROLE) if parent is not None else None
            if up is not None and up.kind == "group" and up.object == str(group.id):
                held.append(item.text(0))
        from puzzle.gui.tree import scope_name

        rows = {"Group": group.name, "Under": scope_name(self.session.project, group.section)}
        rows["Holds"] = ", ".join(held) if held else "nothing yet: drag items here"
        rows["Tip"] = "Drag items in or out, or right-click → Move to group; F2 renames"
        return rows

    def _drop_linearization(self) -> None:
        """Back to Properties from a linearization's panel (another item is shown)."""
        panel = getattr(self, "linearization_panel", None)
        if panel is None:
            return
        if self.side.currentWidget() is panel:
            self.show_tool(None)
        self.side.removeWidget(panel)
        panel.drop_report()
        panel.hide()
        panel.deleteLater()
        self.linearization_panel = None

    def open_contacts(self, tab: str = "setup") -> None:
        """Show the Contact tool (ADR 0056) at its Setup, Initial state or Results tab."""
        self.contacts_dock.show()
        self.contacts_dock.raise_()
        self.contacts.tabs.setCurrentWidget(
            {"initial": self.contacts.initial, "results": self.contacts.results}.get(
                tab, self.contacts.setup
            )
        )
        self.contacts.refresh()

    def open_bolts(self, tab: str = "properties") -> None:
        """Show the bolt table (ADR 0050) at its Properties or Results tab."""
        self.bolts_dock.show()
        self.bolts_dock.raise_()
        self.bolts.tabs.setCurrentWidget(
            self.bolts.results if tab == "results" else self.bolts.properties
        )
        self.bolts.refresh()

    def _shown_component(self, mesh):
        """The component (or a lone geometry's stand-in) whose mesh is drawn, and the
        names its mesh gives entities."""
        cid = next((c for c, m in self.meshes.items() if m is mesh), self.mesh_component)
        if self.session is None or cid is None:
            return None, {}
        comp = self.session.project.objects.get(_uuid(cid))
        if comp is None:
            comp = next((c for c, _ in getattr(self, "_standalones", {}).values()
                         if str(c.id) == cid), None)  # fmt: skip
        return comp, self.mesh_names.get(cid, {})

    def _part_geometries(self, comp) -> dict:
        from puzzle.model.schema import Geometry

        project = self.session.project
        return {p.name: g for p in getattr(comp, "parts", [])
                if isinstance(g := project.objects.get(p.geometry), Geometry)}  # fmt: skip

    def _hidden_bodies(self, mesh) -> set[tuple[int, int]]:
        """The shown mesh's bodies hidden one by one (`Geometry.hidden_bodies`)."""
        comp, names = self._shown_component(mesh)
        geos = self._part_geometries(comp)
        if not any(g.hidden_bodies for g in geos.values()):
            return set()
        return {e for e, (part, name) in names.items() if e[0] == 3 and part in geos
                and name in geos[part].hidden_bodies}  # fmt: skip

    def _part_colours(self, mesh) -> dict:
        """(dim, tag) -> "#rrggbb" for the shown mesh: a body's own colour, else its
        geometry's, for the body and the faces that bound it (D4)."""
        comp, names = self._shown_component(mesh)
        geos = self._part_geometries(comp)
        if not any(g.colour or g.body_colours for g in geos.values()):
            return {}
        boundaries = self.mesh_boundaries.get(str(comp.id), {}) if comp is not None else {}
        out: dict = {}
        for e, (part, name) in sorted(names.items(), key=lambda kv: -kv[0][0]):
            g = geos.get(part)
            if g is None or e[0] < 2:
                continue
            colour = (g.body_colours.get(name) if e[0] == 3 else None) or g.colour
            if colour is None:
                continue
            out.setdefault(e, colour)
            for face in boundaries.get(e, []):
                out.setdefault(face, colour)
        # Geometry with one colour: every face of its part, named or not.
        for part, g in geos.items():
            if g.colour and part in getattr(mesh, "groups", {}):
                for e in mesh.groups[part].entities:
                    out.setdefault(tuple(e), g.colour)
                    for face in boundaries.get(tuple(e), []):
                        out.setdefault(face, g.colour)
        return out

    def _show_extras(self, mesh, selected) -> None:
        """Coordinate systems and construction geometry shown always (D2), but the
        selected one, which is drawn already."""
        import numpy as np

        from puzzle.model.schema import ConstructionGeometry, CoordinateSystem

        project = self.session.project
        shown = [project.objects.get(_uuid(i)) for i in sorted(self.visibility.shown)]
        shown = [o for o in shown if isinstance(o, CoordinateSystem | ConstructionGeometry)
                 and o is not selected]  # fmt: skip
        whole = float(np.linalg.norm(np.ptp(mesh.coords, axis=0))) if len(mesh.coords) else 1.0
        items = []
        for o in shown:
            try:
                if isinstance(o, CoordinateSystem):
                    from puzzle.axes import absolute

                    system = absolute(project, o, self.session.root)
                    items.append((o.name, "triad", system, None, 0.2 * whole))
                else:
                    a, b = o.frame(project)
                    items.append((o.name, o.type, a, b, 0.6 * whole))
            except Exception:  # noqa: BLE001 - one that can't be placed isn't drawn
                import logging

                logging.getLogger("puzzle.gui").warning("can't draw %s", o.name)
        self.viewport.show_extras(items)

    def _hidden_parts(self, mesh) -> set[str]:
        """The parts in this mesh made of hidden or suppressed geometry: not drawn."""
        from puzzle.model.schema import Geometry

        session = self.session
        if session is None:
            return set()
        project = session.project
        out = set()
        for comp in project.of_type(Component):
            for part in comp.parts:
                g = project.objects.get(part.geometry)
                if isinstance(g, Geometry) and (g.hidden or g.suppressed):
                    out.add(part.name)
        for gid, (comp, _recipe) in getattr(self, "_standalones", {}).items():
            g = project.objects.get(_uuid(gid))
            if isinstance(g, Geometry) and (g.hidden or g.suppressed):
                out |= {p.name for p in comp.parts}
        return {p for p in out if p in mesh.groups}

    def _beam_members(self, mesh) -> list:
        """The shown component's beam members with their sections and first axes, as
        the solver gets them (ADR 0055): the view sweeps each section along them. Kept
        while the mesh and the sections are the same."""
        from puzzle.model.schema import CoordinateSystem
        from puzzle.post.beam_shapes import members

        session = self.session
        if session is None:
            return []
        project = session.project
        on_result = self.viewport.result_state is not None
        cid = getattr(self, "_result_component", None) if on_result else self.mesh_component
        comp = project.objects.get(_uuid(str(cid))) if cid is not None else None
        if not isinstance(comp, Component) or not comp.beam_sections:
            return []
        systems = [cs.model_dump_json() for cs in project.of_type(CoordinateSystem)]
        key = (str(comp.id), json.dumps([b.model_dump(mode="json") for b in comp.beam_sections]),
               tuple(systems))  # fmt: skip
        cached = getattr(self, "_beam_cache", None)
        if cached is not None and cached[0] is mesh and cached[1] == key:
            return cached[2]
        found, _problems = members(project, comp, mesh, session.root)
        self._beam_cache = (mesh, key, found)
        return found

    def _construction_planes(self) -> list[tuple]:
        """(name, id, origin, normal) of the project's construction planes, which a
        section cut can follow (ADR 0038, 0046); one that can't be placed is left out."""
        out = []
        project = self.session.project if self.session is not None else None
        for obj in project.objects.values() if project is not None else []:
            if isinstance(obj, ConstructionGeometry) and obj.type == "plane":
                try:
                    origin, normal = obj.frame(project)
                except (PuzzleError, ValueError):
                    continue
                out.append((obj.name, str(obj.id), tuple(origin), tuple(normal)))
        return sorted(out)

    def _show_kept_probe(self, probe) -> None:
        """Its source's result, with the probe marked, and its value in Properties."""
        from puzzle.post.cuts import Cut
        from puzzle.post.probes import placed

        try:
            at = placed(self.session.project, probe)  # its construction's line or plane
        except PuzzleError as exc:
            self.report(exc)
            at = probe
        # A plane tool shows the result cut at its plane; leaving it removes that cut.
        if probe.type in ("plane", "section") and at.point is not None:
            self.viewport.cut = Cut(origin=tuple(at.point), normal=tuple(at.end))
        elif self.viewport.cut is not None and self.viewport.cut.origin is not None:
            self.viewport.cut = None
        src = self.session.project.objects.get(probe.source)
        if isinstance(src, ResultDefinition):
            self.show_derived(src, probe.quantity)
        elif isinstance(src, Study):
            runs = [r for r in self._store().runs() if r.study_id == str(src.id)]
            if runs:
                self._select_run(runs[-1].run_id, probe.quantity)
        if self.viewport.result_state is not None and probe.type == "point":
            try:
                self.viewport.probe_undeformed(probe.point)
            except PuzzleError as exc:
                self.report(exc)
        elif self.viewport.result_state is not None and probe.type in ("path", "linearized"):
            self.viewport.mark_point(at.point, "Path start")
        self.show_probe(probe)
        if probe.type == "path":  # plotted against the distance (Plots)
            self.plots.show_path(probe)
        elif probe.type == "linearized":  # its plot is ready behind the breakdown
            self.plots.show_path(probe)
            if getattr(self, "linearization_panel", None) is not None:
                self.linearization_panel.show_report()

    # --- picking -------------------------------------------------------------------

    def toggle_picking(self, on: bool | None = None) -> None:
        on = self.actions_by_name["pick"].isChecked() if on is None else on
        self.actions_by_name["pick"].setChecked(on)
        if on and self.viewport.mesh is None:
            self.statusBar().showMessage("Mesh a component and select it to pick faces", 8000)
        self.viewport.set_picking(on)
        self.pick_bar.update_picks(self.viewport.picked)

    def edit_legend(self) -> None:
        """Legend… in the Properties dock: the colour bar's range, colours and place."""
        from puzzle.gui.legend_panel import LegendPanel

        if getattr(self, "legend_panel", None) is None:
            self.legend_panel = LegendPanel(self)
        self.legend_panel.load()
        self.show_tool(self.legend_panel)

    def start_measuring(self) -> None:
        """The Measure panel in the Properties dock, with picking on (ADR 0042)."""
        from puzzle.gui.measure_panel import MeasurePanel

        if self.measuring is None:
            self.measuring = MeasurePanel(self)
        self.show_tool(self.measuring)
        self.toggle_picking(True)
        self.measuring.update()

    def measure_picked(self, cache: dict | None = None):
        """Exact measurements of the picks (`geometry.measure`), or None with no picks."""
        from puzzle.geometry.measure import measure_placed

        comp = self.session.project.objects.get(_uuid(self.mesh_component or "")) or next(
            (c for c, _ in self._standalones.values() if str(c.id) == self.mesh_component), None
        )
        picks = self.picked_names()
        if comp is None or not picks:
            return None
        kind = self.viewport.pick_kind
        return measure_placed(
            self.session.project,
            comp,
            self.session.root,
            [(part, kind, name) for part, name in dict.fromkeys(picks)],
            cache,
        )

    def selection_by_rule(self, geometry=None):
        """Selection by rule… (ADR 0072 section 10): one form, its members lit live."""
        from puzzle.gui.selection_rule import selection_by_rule

        return selection_by_rule(self, geometry)

    def picked_names(self) -> list[tuple[str, str]]:
        """The picked entities as (part, geometry name)."""
        names = self.mesh_names.get(self.mesh_component or "", {})
        return [names[e] for e in self.viewport.picked if e in names]

    def add_load_on_picks(self):
        """The pick bar's Add load or support… (UX-2): the shown component's physics
        that takes loads on what is picked, then one form (`gui.load_form`)."""
        from puzzle.gui.load_form import add_load, specs_for

        comp = self.session.project.objects.get(_uuid(self.mesh_component or ""))
        if not isinstance(comp, Component):
            self.toasts.show("Show a component's mesh or preview to pick on it first",
                             state="info")  # fmt: skip
            return None
        kind = self.viewport.pick_kind
        index = next((i for i in range(len(comp.physics)) if specs_for(comp, i, kind)), None)
        if index is None:
            from puzzle.gui import menus

            self.toasts.show(f"{comp.name} solves nothing yet: add its physics first", (
                "New analysis…", lambda: menus.new_analysis(self)), state="info")  # fmt: skip
            return None
        return add_load(self, comp, index, entity=kind)

    def selection_from_picks(self, name: str):
        """A new selection of the filter's kind on the picked entities' geometry (one
        geometry at a time)."""
        geo, members = self._picked_geometry()
        if geo is None:
            return None
        if any(s.name == name for s in geo.selections):
            self.statusBar().showMessage(f"{geo.name} already has a selection '{name}'", 8000)
            return None
        value = {
            "name": name,
            "entity": self.viewport.pick_kind,
            "members": members,
            "anchors": self._anchors_of(members),
        }
        out = self.submit(
            Edit(object=str(geo.id), ops=[EditOp(op="append", path="selections", value=value)])
        )
        if out is not None:
            self.viewport.clear_picks()
            self.viewport.pick_history.clear()  # the selection is what undo takes back
        return out

    def add_picks_to_selection(self, node: Node | None = None):
        """Add the picked entities to the selection chosen in the tree (of the same kind)."""
        node = node or self.tree.current()
        if node is None or node.kind != "selection":
            self.statusBar().showMessage("Select a selection in the tree first", 8000)
            return None
        geo = self.session.project.objects.get(_uuid(node.object))
        return self.edit_selection(geo, int(node.path.split(".")[1]), "add")

    def edit_selection(self, geo, index: int, mode: str):
        """A selection from the picks: `mode` "replace" (the picks become it), "add" or
        "remove" (the picks join it or leave it). One command; undo takes it back."""
        geo = self.session.project.objects.get(geo.id, geo)  # the project's current copy
        picked_geo, members = self._picked_geometry()
        if picked_geo is None:
            return None
        sel = geo.selections[index]
        if picked_geo.id != geo.id:
            self.statusBar().showMessage(
                f"The picks are on {picked_geo.name}; '{sel.name}' belongs to {geo.name}", 8000
            )
            return None
        if sel.entity != self.viewport.pick_kind:
            words = filters(self.pick_bar.planar)
            kind = words.get(sel.entity, FILTERS[sel.entity])
            self.statusBar().showMessage(
                f"'{sel.name}' holds {kind.lower()}; set the filter to {kind} and pick again",
                8000,
            )
            return None
        picked = list(dict.fromkeys(members))
        current = list(sel.members)
        if mode == "replace":
            new, anchors = picked, self._anchors_of(picked)
        elif mode == "add":
            new = current + [m for m in picked if m not in current]
            anchors = {**self._anchors_of(picked), **sel.anchors}
        else:
            new = [m for m in current if m not in picked]
            anchors = {m: a for m, a in sel.anchors.items() if m in new}
        if not new:
            self.statusBar().showMessage(
                f"That would leave '{sel.name}' empty; remove the selection instead", 8000
            )
            return None
        if new == current:
            self.statusBar().showMessage(f"'{sel.name}' already is that", 6000)
            return None
        ops = [
            EditOp(op="set", path=f"selections.{index}.members", value=new),
            EditOp(op="set", path=f"selections.{index}.anchors", value=anchors),
        ]
        out = self.submit(Edit(object=str(geo.id), ops=ops))
        if out is not None:
            self.viewport.clear_picks()
            self.viewport.pick_history.clear()  # the selection is what undo takes back
            n = len(new)
            self.statusBar().showMessage(
                f"'{sel.name}' now holds {_count(n, sel.entity, self.pick_bar.planar)}", 6000
            )
        return out

    def edit_selection_in_view(self, geo, index: int) -> None:
        """Pick a selection's members in the view, its filter set: double-click to add
        or take away, then right-click it → Replace with picked."""
        from puzzle.gui.viewport import KIND_DIM

        geo = self.session.project.objects.get(geo.id, geo)
        sel = geo.selections[index]
        self.tree.select(Node("selection", str(geo.id), f"selections.{index}", sel.name))
        self._selected()
        comp = self.session.project.objects.get(_uuid(self.mesh_component or "")) or next(
            (c for c, _ in self._standalones.values() if str(c.id) == self.mesh_component), None
        )
        parts = [p.name for p in getattr(comp, "parts", []) if p.geometry == geo.id]
        if comp is None or not parts:
            self.statusBar().showMessage(f"Show a component with {geo.name} first", 8000)
            return
        names = self.mesh_names.get(str(comp.id), {})
        dim = KIND_DIM[sel.entity]
        entities = [e for e, (p, n) in names.items()
                    if p in parts and n in sel.members and e[0] == dim]  # fmt: skip
        box = self.pick_bar.filter
        box.setCurrentIndex(box.findData(sel.entity))
        self.toggle_picking(True)
        self.viewport.pick(entities, "replace")
        self.statusBar().showMessage(
            f"'{sel.name}' is picked: double-click to add or take away (Shift adds, ⌘ or "
            "Ctrl takes away), then right-click it → Replace with picked",
            15000,
        )

    def pick_alike(self, tolerance: float = 1e-3) -> None:
        """Every entity of the picked ones' kind and size (G3 anchors: kind and measure,
        the same within `tolerance`), on the same parts: all holes of one size."""
        names = self.mesh_names.get(self.mesh_component or "", {})
        anchors = self.mesh_anchors.get(self.mesh_component or "", {})
        kind = self.viewport.pick_kind

        def anchor(entity):
            part, name = names.get(entity, (None, None))
            return anchors.get((part, kind, name)) if part else None

        wanted = [a for a in (anchor(e) for e in self.viewport.picked) if a]
        if not wanted:
            self.statusBar().showMessage("Pick a face or edge first, then Same as", 8000)
            return
        alike = []
        for entity in names:
            a = anchor(entity)
            if a and any(
                a[0] == w[0] and abs(a[1] - w[1]) <= tolerance * max(abs(w[1]), 1e-30)
                for w in wanted
            ):
                alike.append(entity)
        self.viewport.pick(alike, "add")

    def pick_whole_part(self) -> None:
        """Every face of the parts the picked faces belong to."""
        names = self.mesh_names.get(self.mesh_component or "", {})
        parts = {names[e][0] for e in self.viewport.picked if e in names}
        dim = self.viewport.picked[0][0] if self.viewport.picked else 2
        same = [e for e, (p, _) in names.items() if p in parts and e[0] == dim]
        self.viewport.pick(same, "add")

    def _anchors_of(self, members: list[str]) -> dict[str, list]:
        """Where the picked members are (from the shown mesh's geometry): stored with
        the selection so it can be re-found if its names stop fitting (G3)."""
        anchors = self.mesh_anchors.get(self.mesh_component or "", {})
        parts, kind = {n: p for p, n in self.picked_names()}, self.viewport.pick_kind
        return {
            m: anchors[(parts[m], kind, m)] for m in members if (parts.get(m), kind, m) in anchors
        }

    def _picked_geometry(self):
        comp = self.session.project.objects.get(_uuid(self.mesh_component or "")) or next(
            (c for c, _ in self._standalones.values() if str(c.id) == self.mesh_component), None
        )  # a part shown on its own is picked on too
        picks = self.picked_names()
        if comp is None or not picks:
            self.statusBar().showMessage("Pick first (Pick, then double-click)", 8000)
            return None, []
        parts = {p.name: p for p in comp.parts}
        geometries = {str(parts[part].geometry) for part, _ in picks}
        if len(geometries) > 1:
            self.statusBar().showMessage(
                "The picks span several geometries; pick on one part", 8000
            )
            return None, []
        geo = self.session.project.objects.get(_uuid(geometries.pop()))
        return geo, list(dict.fromkeys(name for _, name in picks))

    def _show_symbols(self, comp, mesh, node) -> None:
        """The component's supports and loads as symbols (ADR 0035): all of them for the
        component, its physics or a study; one, emphasised, for a selected feature."""
        from puzzle.post.symbols import symbols

        only = None
        if node.kind == "feature":
            i, j = int(node.path.split(".")[1]), int(node.path.split(".")[3])
            only = sum(len(p.features) for p in comp.physics[:i]) + j
        elif node.kind not in ("object", "physics"):
            return
        from puzzle.gui.visibility import feature_key

        keys = [feature_key(comp, ph, f) for ph in comp.physics for f in ph.features]
        skip = {n for n, k in enumerate(keys) if k in self.visibility.hidden_features}
        bolts = self._hidden_bolt_names(comp)
        try:
            glyphs = symbols(
                comp,
                mesh,
                lambda sel: self._entities_of(comp, sel),
                only,
                project=self.session.project,
                skip=skip,
                skip_bolts=bolts,
            )
        except (KeyError, ValueError):  # a selection not on this mesh yet: no symbol
            return
        self.viewport.show_symbols(glyphs)
        self.viewport.shown["hidden_symbols"] = len(skip) if only is None else 0
        self.viewport.shown["hidden_bolts"] = sorted(bolts) if only is None else []

    def _hidden_bolt_names(self, comp) -> set[str]:
        """The component's bolts hidden in the view (view state, `visibility.bolt_key`)."""
        from puzzle.gui.visibility import bolt_key

        hidden = self.visibility.hidden_bolts
        return {c.name for c in getattr(comp, "connectors", []) if bolt_key(comp, c) in hidden}

    def _entities_of(self, comp, selection: str) -> list[tuple[int, int]]:
        """A selection's face entities in the shown mesh, through the names it was made with."""
        part_name, _, sel_name = selection.partition("/")
        part = next((p for p in comp.parts if p.name == part_name), None)
        geo = self.session.project.objects.get(part.geometry) if part else None
        sel = next((s for s in geo.selections if s.name == sel_name), None) if geo else None
        if sel is None:
            return []
        names = self.mesh_names.get(str(comp.id), {})
        hits = [e for e, (p, n) in names.items() if p == part_name and n in sel.members]
        # A body shows through the faces that bound it.
        boundaries = self.mesh_boundaries.get(str(comp.id), {})
        faces = [f for e in hits if e[0] == 3 for f in boundaries.get(e, [])]
        return [e for e in hits if e[0] < 3] + faces

    # --- questions (tests replace these) -----------------------------------------

    def pick_colour(self, initial: str | None = None) -> str | None:
        """A colour from Qt's colour dialog (its standard palette first), as #rrggbb;
        None when cancelled (D4)."""
        from PySide6.QtGui import QColor
        from PySide6.QtWidgets import QColorDialog

        start = QColor(initial) if initial else self.palette().color(self.backgroundRole())
        chosen = QColorDialog.getColor(start, self, "Colour")
        return chosen.name() if chosen.isValid() else None

    def choose(self, title: str, label: str, items: list):
        """One of `items`: plain strings, or (shown name, value) pairs so that people
        read names while the value (a key, an id) is what comes back."""
        if not items:
            return None
        pairs = [i if isinstance(i, tuple) else (str(i), i) for i in items]
        shown = [p[0] for p in pairs]
        item, ok = QInputDialog.getItem(self, title, label, shown, 0, False)
        return pairs[shown.index(item)][1] if ok else None

    def edit_step(self, kind: str, args: dict, name: str, features: list[str]):
        """The step dialog: (name, args) when accepted, else None."""
        from puzzle.gui.step_dialog import StepDialog
        from puzzle.operators import parameter_values

        params = parameter_values(self.session.project)
        from puzzle.model.schema import Geometry

        parts = [(g.name, str(g.id)) for g in self.session.project.of_type(Geometry)]
        dialog = StepDialog(kind, args, name, features, self, params=params, parts=parts)
        if dialog.exec() and dialog.result_args is not None:
            return dialog.name.text().strip() or name, dialog.result_args
        return None

    def choose_reattachment(self, geometry: str, reports: list[dict], rules: dict):
        """The reattach dialog: choices for `naming.reattach_ops`, or None."""
        from puzzle.gui.reattach import ReattachDialog

        dialog = ReattachDialog(geometry, reports, rules, self)
        return dialog.choices() if dialog.exec() else None

    def compare_cases(self, study_id: str) -> list:
        """A swept study's points as Compare cases: the newest run of each point."""
        from puzzle.post.compare import Case
        from puzzle.sweep import title

        store = self._store()
        seen, cases = set(), []
        for r in reversed(store.runs()):  # newest first
            labels = r.point_labels()
            if r.study_id != study_id or not labels or title(labels) in seen:
                continue
            seen.add(title(labels))
            cases.append(
                Case(
                    title(labels),
                    store.read_mesh(r.mesh_id),
                    store.read_results(r.run_id),
                    r.run_id,
                )
            )
        # In the study's own order (its sweep's points), not by run time: points run
        # in the same second may come back in either order.
        from puzzle.operators import resolved
        from puzzle.sweep import labels

        study = resolved(self.session.project).objects.get(_uuid(study_id))
        order = []
        if isinstance(study, Study):
            order = [title(labels(self.session.project, p)) for p in study.sweep_points()]
        rank = {t: i for i, t in enumerate(order)}
        return sorted(cases[::-1], key=lambda c: rank.get(c.label, len(rank)))

    def open_compare(self, study_id: str):
        """The Compare window for a swept study (side by side, difference, summary)."""
        from puzzle.gui.compare import CompareWindow

        cases = self.compare_cases(study_id)
        if len(cases) < 2:
            self.statusBar().showMessage("Compare needs at least two runs of the study", 8000)
            return None
        study = self.session.project.objects.get(_uuid(study_id))
        window = CompareWindow(study.name if study else cases[0].label, cases, self)
        window.show()
        self._compare = window  # kept open beside the main window
        return window

    def run_dialog(self, dialog) -> bool:
        """Show a dialog and say whether it was accepted (tests replace this to fill it)."""
        return bool(dialog.exec())

    def ask_yes(self, title: str, text: str) -> bool:
        """A yes or no question (tests replace this)."""
        reply = QMessageBox.question(self, title, text)
        return reply == QMessageBox.StandardButton.Yes

    def ask_form(self, title: str, asks: list, intro: str = "", check=None,
                 help_key: str = "") -> dict | None:  # fmt: skip
        """Every question an action has, in one dialog (`gui.quick_form`)."""
        from puzzle.gui.quick_form import ask_form

        return ask_form(self, title, asks, intro, check, help_key)

    def ask_save_path(self, title: str, default: str, filters: str) -> str | None:
        """Where to save a file (tests replace this)."""
        chosen, _ = QFileDialog.getSaveFileName(self, title, default, filters)
        return chosen or None

    def ask_open_path(self, title: str, filters: str) -> str | None:
        """A file to read (tests replace this)."""
        start = str(self.session.root) if self.session is not None else str(Path.home())
        chosen, _ = QFileDialog.getOpenFileName(self, title, start, filters)
        return chosen or None

    # --- sliders (ADR 0062 item 4): dragged values preview, never solve -------------

    def slide(self, op_id: str, value: float) -> None:
        """A slider dragged to `value` (SI): the geometry it drives previewed with it;
        nothing is written until it is let go (`slide_done`)."""
        from uuid import UUID

        oid = UUID(op_id)
        self.slider_overrides = {oid: value}
        self.slider_overrides = {oid: self.slider_value(op_id)}  # snapped and held in range
        op = self.session.project.objects.get(oid)
        if op is not None:
            self._show_driven(op)

    def slider_value(self, op_id: str) -> float:
        from uuid import UUID

        from puzzle.operators import evaluate as ev

        op = self.session.project.objects[UUID(op_id)]
        ctx = ev.Context(self.session.project, None, overrides=dict(self.slider_overrides))
        return ev.value(ctx, op).value

    def slider_text(self, op_id: str) -> str:
        from uuid import UUID

        from puzzle.operators import evaluate as ev

        op = self.session.project.objects[UUID(op_id)]
        ctx = ev.Context(self.session.project, None, overrides=dict(self.slider_overrides))
        return ev.value(ctx, op).text()

    def slide_done(self, op_id: str):
        """The slider let go: its value written as one command (in the display unit)."""
        from uuid import UUID

        from puzzle.model.units import DIMENSIONS, shown
        from puzzle.operators import evaluate as ev
        from puzzle.settings import current

        oid = UUID(op_id)
        if oid not in self.slider_overrides:
            return None
        op = self.session.project.objects[oid]
        ctx = ev.Context(self.session.project, None, overrides=dict(self.slider_overrides))
        got = ev.value(ctx, op)
        self.slider_overrides = {}
        si = DIMENSIONS[got.kind][1] if got.kind else "dimensionless"
        v, unit = shown(got.value, si, current().display_units()) if got.kind else (
            got.value, si)  # fmt: skip
        typed = {"value": {"value": float(f"{v:.10g}"), "unit": unit}}
        return self.submit(Edit(object=op_id, ops=[EditOp(op="set", path="inputs.value",
                                                          value=typed)]))  # fmt: skip

    def _show_driven(self, op) -> None:
        """The first component an operator drives, previewed in the 3D view."""
        from puzzle.gui.operators import driven_components

        comps = driven_components(self.session.project, op)
        if not comps:
            return
        mesh = self._preview(comps[0])
        if mesh is not None:
            self.mesh_component = str(comps[0].id)
            self.pick_bar.set_planar(comps[0].dimension != "3d")
            self.viewport.show_mesh(mesh, None, [])

    def ask_text(self, title: str, label: str, default: str = "") -> str | None:
        text, ok = QInputDialog.getText(self, title, label, text=default)
        return text.strip() if ok and text.strip() else None

    def _open_item(self) -> None:
        """A double-click on a history step edits it in its dialog; on a coordinate
        system or construction geometry, in its panel (D1, D3)."""
        from puzzle.gui import menus

        node = self.tree.current()
        obj = self._object(node)
        if node is not None and node.kind == "operation" and isinstance(obj, Geometry):
            menus.edit_step(self, obj, int(node.path.split(".")[1]))
        elif node is not None and node.kind == "object" and isinstance(obj, CoordinateSystem):
            from puzzle.gui.axes_panel import edit_axes

            edit_axes(self, obj)
        elif node is not None and node.kind == "object" and isinstance(obj, ConstructionGeometry):
            from puzzle.gui.construction import edit_construction

            edit_construction(self, obj)
        elif node is not None and node.kind == "compare":
            self.open_compare(node.object)

    def _context_menu(self, pos) -> None:
        from PySide6.QtWidgets import QMenu

        from puzzle.gui.menus import build_menu

        item = self.tree.itemAt(pos)
        if self.session is None:
            return
        menu = None
        if item is not None:
            if not item.isSelected():  # keep a multiple selection (Move to group takes it all)
                self.tree.setCurrentItem(item)
            menu = build_menu(self, self.tree.current())
        menu = menu or QMenu(self)
        if menu.actions():
            menu.addSeparator()
        if item is not None and item.data(0, ROLE) is not None:
            asked = item.data(0, ROLE)
            menu.addAction("Ask the agent about this…").triggered.connect(
                lambda: self.ask_agent_about(asked)
            )  # UXA-3
        if item is not None and item.childCount():
            below = item.data(0, ROLE)  # found again when asked: a rebuild deletes items
            menu.addAction("Expand all below").triggered.connect(lambda: self._expand_below(below))
        menu.addAction("Expand all").triggered.connect(self.tree.expandAll)
        menu.addAction("Collapse all").triggered.connect(self._collapse_tree)
        menu.exec(self.tree.viewport().mapToGlobal(pos))

    def _expand_below(self, node: Node) -> None:
        item = self.tree.item_for(node)
        if item is not None:
            self.tree.expandRecursively(self.tree.indexFromItem(item))

    def _collapse_tree(self) -> None:
        """Everything folded but the project and its section headings, so the tree
        still shows what is in it."""
        self.tree.collapseAll()
        root = self.tree.invisibleRootItem()
        for i in range(root.childCount()):
            root.child(i).setExpanded(True)

    # --- helpers -----------------------------------------------------------------

    def _edit(self, object_id: str, path: str, value) -> None:
        self.submit(Edit(object=object_id, ops=[EditOp(op="set", path=path, value=value)]))

    def background(
        self,
        message: str,
        work,
        done,
        *,
        failed=None,
        output=None,
        lock=True,
        on_event=None,
        cancel=None,
        fraction=None,
        quiet=False,
    ) -> Task:
        """Run `work(emit)` on the thread pool; `done(result)` back on the GUI thread.

        `lock` greys out Mesh and Run meanwhile (one solve at a time); `output` takes
        the lines `emit` sends (default: the Output log). With `on_event`, work is
        called as `work(emit, emit_event)` and the events arrive there (ADR 0054).
        The status bar shows it (ADR 0045): Cancel sets `cancel` (a threading.Event the
        work watches), and `fraction()` (None while it can't tell) fills the bar.
        `quiet` work (the schematic's values, ADR 0090 package 13) shows in neither: it
        is short and comes back often.
        """
        if not quiet:
            self.statusBar().showMessage(message)
        task = Task(work, events=on_event is not None)
        if not quiet:
            self.progress.start(task, message.rstrip("…"), cancel)
        if fraction is not None:
            ticker = QTimer(self, interval=500)
            ticker.timeout.connect(lambda: self.progress.update(task, fraction()))
            ticker.start()
            task.ticker = ticker
        if on_event is not None:
            task.signals.event.connect(on_event)
        task.lock = lock
        if lock:
            for name in ("mesh", "run"):
                self.actions_by_name[name].setEnabled(False)
        task.signals.output.connect(output or self.log.appendPlainText)

        def finish(result) -> None:
            self._finished(task)
            if not quiet:
                self.statusBar().clearMessage()
            done(result)

        def fail(exc) -> None:
            self._finished(task)
            self.report(exc)
            if failed is not None:
                failed(exc)

        task.signals.done.connect(finish)
        task.signals.failed.connect(fail)
        self.tasks.append(task)
        return start(task)

    def _finished(self, task: Task) -> None:
        self.tasks.remove(task)
        self.progress.stop(task)
        if getattr(task, "ticker", None) is not None:
            task.ticker.stop()
            task.ticker.deleteLater()  # one per job: parented to the window, so free it
            task.ticker = None
        if not any(t.lock for t in self.tasks):
            for name in ("mesh", "run"):
                self.actions_by_name[name].setEnabled(self.session is not None)

    def open_solution(self) -> None:
        """The messages area open on the Solution tab (Window → Solution)."""
        self.messages_dock.show()
        self.fold_messages(False)
        self.output_tabs.setCurrentWidget(self.solution)

    def report(self, exc: Exception) -> None:
        """An error in words: the reason the session gave (`details["errors"]`) in the
        status bar, with no internal code; the log keeps the code too (GUI-5)."""
        from puzzle.gui.errors import plain

        self.fold_messages(False)
        self.output_tabs.setCurrentWidget(self.log)
        text = plain(exc)
        code = f" [{exc.code}]" if isinstance(exc, PuzzleError) else ""
        self.log.appendPlainText(f"error{code}: {text}")
        self.statusBar().showMessage(text.splitlines()[0] if text else "", 10000)

    def _store(self) -> ResultStore:
        return ResultStore(self.session.root / RESULTS_DIR)

    def _object(self, node: Node | None):
        if (
            node is None
            or not node.object
            or node.kind
            in (
                "run",
                "result",
                "result_group",
                "sweep",
                "compare",
                "folder",
            )
        ):
            return None
        return self.session.project.objects.get(_uuid(node.object))

    def _component_of(self, node: Node | None) -> Component | None:
        """The component a tree item belongs to: itself, its study's, or one using it."""
        obj = self._object(node)
        project = self.session.project
        if isinstance(obj, Component):
            return obj
        if isinstance(obj, Study):
            return project.objects.get(obj.component)
        if isinstance(obj, Geometry):
            users = [
                c for c in project.of_type(Component) if any(p.geometry == obj.id for p in c.parts)
            ]
            meshed = [c for c in users if str(c.id) in self.meshes]
            return (meshed or users or [self._standalone(obj)])[0]
        return None

    def _standalone(self, geo: Geometry) -> Component:
        """A stand-in component for a geometry no component uses yet, so it can be
        shown and picked; it lives only in the preview's copy of the project."""
        from puzzle.model.schema import MeshRecipe, PartInstance

        held = self._standalones.get(str(geo.id))
        if held is None:
            recipe = MeshRecipe(name=f"{geo.name} preview")
            comp = Component(
                name=geo.name, parts=[PartInstance(name=geo.name, geometry=geo.id)], mesh=recipe.id
            )
            held = self._standalones[str(geo.id)] = (comp, recipe)
        return held[0]

    def _preview(self, comp: Component):
        """The component's geometry as a quick surface mesh, made once per shape.

        Returns it when ready; otherwise starts making it and shows it when done.
        """
        cid = str(comp.id)
        key = self._preview_key(comp)
        cached = self.previews.get(cid)
        if cached is not None and cached[0] == key:
            if cid not in self.meshes:  # the real mesh's maps win once it exists
                self.mesh_names[cid] = cached[1].names
                self.mesh_boundaries[cid] = cached[1].boundaries
                self.mesh_vertices[cid] = cached[1].vertices
                self.mesh_anchors[cid] = cached[1].anchors
            self._check_selections(comp)
            return cached[1].mesh
        if self._previewing == (cid, key):
            return None  # already being made
        if getattr(self, "_failed_preview", None) == (cid, key):
            return None  # failed for this key: not tried again until it changes (GUI-28)
        from puzzle.mesh import generate_mesh

        s = self.session
        project = copy.deepcopy(s.project)
        if self.slider_overrides:  # a slider being dragged (ADR 0062): its value only
            from puzzle.operators import with_values

            project = with_values(project, self.slider_overrides)
        if self._pending() is not None:  # a tool's step, previewed before it is applied
            from pydantic import ValidationError

            from puzzle.model.schema import HistoryStep

            geo_id, steps = self.pending
            geo = project.objects.get(geo_id)
            if geo is not None:
                try:  # a tool's form says why it can't be made; the part as it is here
                    history = [HistoryStep(**step) for step in steps]
                    update = {"history": history, "source": None} if history else {}
                    project.objects[geo_id] = geo.model_copy(update=update)
                except ValidationError:
                    pass
        if comp.id not in project.objects:  # a geometry shown on its own
            _, recipe = self._standalones[str(comp.parts[0].geometry)]
            project.add(recipe)
            project.add(comp)
        out = s.root / WORK_DIR / "gui-preview" / cid
        self._previewing = (cid, key)

        def done(result) -> None:
            self._previewing = None
            self.previews[cid] = (key, result)
            self._selected()

        def failed(_exc) -> None:  # reported by background(): the step that failed
            if self._previewing == (cid, key):  # not a preview already superseded
                self._previewing = None
                self._failed_preview = (cid, key)
                self.viewport.clear()

        self.background(
            f"Showing {comp.name}…",
            lambda _emit: generate_mesh(project, comp.id, s.root, out, preview=True),
            done,
            failed=failed,
            lock=False,
        )
        return None

    def _mesh_key(self, comp: Component) -> str:
        """What a component's mesh is made from, now (graph.mesh_hash)."""
        from puzzle.project.graph import mesh_hash

        return mesh_hash(self.session.project, comp.id, self.session.root)

    def current_mesh(self, comp: Component):
        """The component's generated mesh while it still is the model's (GUI-22); a
        stale one is dropped with its maps, so the view falls back to the preview."""
        cid = str(comp.id)
        mesh = self.meshes.get(cid)
        # A mesh kept with no key (only start_meshing makes them; a test may set one)
        # is taken as it is.
        if mesh is None or cid not in self.mesh_keys or self.mesh_keys[cid] == self._mesh_key(comp):
            return mesh
        for held in (self.meshes, self.mesh_keys, self.mesh_names, self.mesh_boundaries,
                     self.mesh_vertices, self.mesh_anchors, self.mesh_selections,
                     self.mesh_quality, self.mesh_element_quality):  # fmt: skip
            held.pop(cid, None)
        self.statusBar().showMessage(
            f"{comp.name}'s mesh is out of date: the model changed since; mesh it again", 8000
        )
        return None

    def _preview_key(self, comp: Component) -> str:
        """What the preview depends on: the parts and their geometries' shape (not their
        selections), and the parameters a history geometry may use."""
        import hashlib
        import json

        project = self.session.project
        parts = [p.model_dump(mode="json") for p in comp.parts]
        shapes = []
        for p in comp.parts:
            geo = project.objects.get(p.geometry)
            if isinstance(geo, Geometry):
                # Hidden and suppressed only change what is drawn: no new preview.
                shown = {"selections", "name", "hidden", "suppressed"}
                shapes.append(geo.model_dump(mode="json", exclude=shown))
                shapes.append(self._files_stamp(geo))  # a file replaced outside Puzzle
        from puzzle.operators import parameter_values

        params = sorted(parameter_values(project, self.slider_overrides).items())
        pending = None
        held = self._pending()
        if held is not None and any(p.geometry == held[0] for p in comp.parts):
            pending = [str(held[0]), held[1]]
        text = json.dumps([parts, shapes, params, pending], sort_keys=True, default=str)
        return hashlib.sha256(text.encode()).hexdigest()

    def _pending(self) -> tuple | None:
        """A tool's unapplied step, while the Geometry tab shows it: never in the Model
        or Mesh tab's views (GUI-28)."""
        if self.pending is None or self.left_tabs.currentWidget() is not self.workbench:
            return None
        return self.pending

    def _files_stamp(self, geo: Geometry) -> list:
        """Size and time of the files a geometry reads (its source, its import steps)."""
        files = [geo.source] if geo.source else []
        files += [s.args.get("file") for s in geo.history if s.kind == "import"]
        out = []
        for f in files:
            path = self.session.root / str(f)
            try:
                st = path.stat()
                out.append([str(f), st.st_size, st.st_mtime_ns])
            except OSError:
                out.append([str(f), None])
        return out

    def _check_selections(self, comp: Component) -> None:
        """Resolve the shown parts' selections in the background whenever they (or the
        shape) change, so detached members reach Problems without a remesh (G3)."""
        import copy
        import json

        from puzzle.geometry.meshfile import is_mesh_file
        from puzzle.geometry.naming import check_selections

        cid, project, root = str(comp.id), self.session.project, self.session.root
        geos = {p.name: project.objects.get(p.geometry) for p in comp.parts}
        key = self._preview_key(comp) + json.dumps(
            {n: [s.model_dump(mode="json") for s in g.selections] for n, g in geos.items() if g},
            sort_keys=True,
        )
        if key in (self._selections_checked.get(cid), self._selections_checking.get(cid)):
            return
        self._selections_checking[cid] = key
        snapshot = copy.deepcopy(project)

        def work(_emit):
            out = {}
            for name, geo in geos.items():
                geo = snapshot.objects.get(geo.id) if geo is not None else None
                if (
                    geo is None
                    or not geo.selections
                    or (not geo.history and is_mesh_file(geo.source))
                ):
                    out[name] = []
                    continue
                out[name] = [r.to_dict() for r in check_selections(snapshot, geo, root).reports]
            return out

        def done(result) -> None:
            self._selections_checking.pop(cid, None)
            self._selections_checked[cid] = key
            self.mesh_selections[cid] = result
            self.refresh_problems()

        def failed(_exc) -> None:
            self._selections_checking.pop(cid, None)

        self.background("Checking selections…", work, done, lock=False, failed=failed)

    @staticmethod
    def _feature_selection(obj, path: str) -> str | None:
        node = obj
        for part in path.split("."):
            node = node[int(part)] if isinstance(node, list) else getattr(node, part)
        return getattr(node, "selection", None)

    def agent_turn(self, on: bool) -> None:
        """The agent is working (ADR 0074): its changes reload the whole window once,
        when its turn ends, not after each one (a reload redraws the view, seconds on a
        large model). Meanwhile the tree, history and problems follow each change
        (`_follow_agent`, ADR 0090 package 12, UXA-1), the view keeping still. A new
        turn starts with no object marked as touched."""
        self._agent_turn = on
        if on:
            self.agent_touched([], clear=True)
        if not on and getattr(self, "_reload_held", False):
            self._reload_held = False
            self._follow_timer.stop()
            self.reload()

    def agent_touched(self, objects: list[dict], clear: bool = False) -> None:
        """Objects the agent's turn added, changed or deleted: marked in the tree until
        the next turn (UXA-1)."""
        if clear:
            self.tree.touched = {}
        for o in objects:
            self.tree.touched[o["id"]] = o.get("how", "changed")
        if objects:
            self._follow_timer.start()

    def _follow_agent(self) -> None:
        """The tree, history and problems as the agent's turn leaves them, now; the view
        and Properties wait for the turn's end."""
        if self.session is None:
            return
        try:
            self.session = Session(self.session.root)
        except PuzzleError:
            return  # read again at the turn's end
        s = self.session
        try:
            runs = self._store().runs()
        except PuzzleError:
            runs = []
        from puzzle.project.status import status
        from puzzle.schematic import run_keys_of

        self.run_records, self.run_keys = runs, run_keys_of(s.project, s.root)
        self.run_records_of, self.tree.run_keys = s.project, self.run_keys
        self.states = status(s.project, runs, self.running | self._pending_studies(),
                             set(self.failed_studies), keys=self.run_keys)  # fmt: skip
        self._aside("the model tree", lambda: self.tree.populate(
            s.project, runs, self._field_catalogs(runs), self.states))  # fmt: skip
        self._aside("the history", lambda: self._fill_history(s))
        self._aside("the problems", self.refresh_problems)
        self._aside("the agent", self._refresh_agent)

    def show_object(self, object_id: str) -> bool:
        """Select an object in the Model tab's tree (a tool line's link, UXA-1)."""
        if self.session is None:
            return False
        item = self.tree.item_for(Node("object", object_id))
        if item is None:
            self.statusBar().showMessage("That object is no longer in the project", 8000)
            return False
        self.left_tabs.setCurrentIndex(0)
        self.tree.setCurrentItem(item)
        self.tree.scrollToItem(item)
        return True

    def show_proposal(self, pid: str) -> bool:
        """A proposal's changes in the view (UXA-2): a geometry's new history previewed
        in the Geometry tab (`preview_history`, never written), else the first object it
        changes selected, which shows it."""
        from puzzle.commands.changes import changes

        s = self.session
        if s is None:
            return False
        found = next((p for p in s.proposals() if p["id"] == pid), None)
        if found is None:
            return False
        trial = copy.deepcopy(s.project)
        from puzzle.commands import parse_command
        from puzzle.commands.session import _execute

        try:
            for raw in found["commands"]:
                cmd = parse_command(raw)
                if cmd.edits_model:
                    _execute(trial, cmd)
        except PuzzleError as exc:
            self.report(exc)
            return False
        for oid, obj in trial.objects.items():
            old = s.project.objects.get(oid)
            if (isinstance(obj, Geometry) and old is not None
                    and obj.history != old.history):  # fmt: skip
                self.left_tabs.setCurrentWidget(self.workbench)
                self.workbench.geo_id = oid
                self.workbench.refresh()
                self.preview_history(oid, [step.model_dump(mode="json") for step in obj.history])
                self.statusBar().showMessage(
                    f"Previewing {obj.name} as the proposal would make it (not applied)", 8000
                )
                return True
        touched = [o for c in changes(s.project, found["commands"])["commands"]
                   for o in c["objects"] if o["how"] != "deleted"]  # fmt: skip
        return any(self.show_object(o["id"]) for o in touched)

    def agent_context(self) -> dict:
        """What the user is looking at, for the agent (UXA-3): the tab, the tree's
        selection by name and place, the result shown. Names only."""
        out: dict = {"tab": self.left_tabs.tabText(self.left_tabs.currentIndex())}
        selected = []
        for item in self.tree.selectedItems()[:8]:
            names, at = [], item
            while at is not None and at.parent() is not None:
                node = at.data(0, ROLE)
                if node is not None and node.kind not in ("section", "folder"):
                    names.append(at.text(0))
                at = at.parent()
            if names:
                selected.append(" › ".join(reversed(names)))
        out["selected"] = selected
        run = getattr(self, "_result_run", None)
        if run and self.result is not None and self.results_bar.isVisible():
            rows = getattr(self, "_run_rows", {}) or {}
            out["result"] = {"study": rows.get("Study", ""), "solver": rows.get("Solver", ""),
                             "quantity": self.results_bar.field.currentText(),
                             "step": self.results_bar.step.value(),
                             "steps": rows.get("Result steps", "")}  # fmt: skip
        return out

    def ask_agent_about(self, node: Node | None = None) -> None:
        """The tree's "Ask the agent about this…": the agent opened with the item named
        in the message box, ready to finish and send (nothing sent by itself)."""
        node = node or self.tree.current()
        if node is None:
            return
        self.docks.show("agent")
        self.agent.context_chip.setChecked(True)
        self.agent.input.setText(f"About {node.label or 'this'}: ")
        self.agent.input.setFocus()

    def _reload_soon(self) -> None:
        if getattr(self, "_agent_turn", False):
            self._reload_held = True
            self._follow_timer.start()  # the tree follows the turn (UXA-1)
            if self.session is not None and not self.watcher.files():
                self.watcher.addPath(str(self.session.root / HISTORY))
            return
        self._reload_timer.start()
        # Some editors replace the file; keep watching the new one.
        if self.session is not None and not self.watcher.files():
            self.watcher.addPath(str(self.session.root / HISTORY))

    def showEvent(self, event) -> None:  # noqa: N802 - Qt's name
        super().showEvent(event)
        if not self._sized:  # Qt ignores dock sizes set before the first show
            self._sized = True
            QTimer.singleShot(0, self._restore_layout)

    # --- layout (ADR 0031) ----------------------------------------------------------

    def fold_messages(self, folded: bool, resize: bool = True) -> None:
        """Messages as just their tab bar (folded), or open with the selected tab.

        Folding resizes the dock; it never caps its height, so the separator above it
        can always be dragged, and dragging it open (or shut) unfolds (or folds) it
        (`_messages_resized`). A height cap squeezed a restored layout at startup and
        left the separator stuck."""
        from PySide6.QtWidgets import QStackedWidget as Stack

        dock = self.messages_dock
        if not folded and dock.isHidden():
            # Closed with its ×: opening Messages (the button, a run's news, a tab, the
            # linearization's breakdown) brings the dock back too, docked at the bottom
            # if it had been floating (a closed floating window is easily lost).
            # Re-docking resizes it: not a drag to fold (`_messages_resized`), until the
            # layout settles and the open height is set.
            self._resizing_messages = True
            if dock.isFloating():
                dock.setFloating(False)
            dock.show()
            dock.raise_()

            def settle() -> None:
                if not self.messages_folded:
                    self.resizeDocks([dock], [self._messages_open_height], Qt.Orientation.Vertical)
                self._resizing_messages = False

            QTimer.singleShot(60, settle)
        stack = self.output_tabs.findChild(Stack)
        if stack is not None:
            stack.setVisible(not folded)
        was = getattr(self, "messages_folded", None)
        self.messages_folded = folded
        if resize and was is not None and was != folded and dock.isVisible():
            height = self._folded_height() if folded else self._messages_open_height
            held, self._resizing_messages = self._resizing_messages, True
            if dock.isFloating():  # its own window: resize that, not the dock area
                dock.resize(dock.width(), height)
            else:
                self.resizeDocks([dock], [height], Qt.Orientation.Vertical)
            self._resizing_messages = held
        action = self.actions_by_name.get("messages") if hasattr(self, "actions_by_name") else None
        if action is not None and action.isChecked() == folded:
            action.blockSignals(True)
            action.setChecked(not folded)
            action.blockSignals(False)

    def _folded_height(self) -> int:
        """The dock's height showing just its title and tab bar."""
        return self.output_tabs.tabBar().sizeHint().height() + 34

    def _messages_resized(self, height: int) -> None:
        """A drag of the separator: open past the tab bar unfolds, back down to it folds;
        an open height is remembered for the next unfold."""
        if getattr(self, "_resizing_messages", False):
            return
        folded = self._folded_height()
        # The drag sets the height: folding or unfolding here never resizes the dock,
        # or it would jump away from the separator under the mouse.
        if self.messages_folded and height > folded + 24:
            self.fold_messages(False, resize=False)
        elif not self.messages_folded and height <= folded + 8:
            self.fold_messages(True, resize=False)
        if not self.messages_folded and height > folded + 24:
            self._messages_open_height = height

    def apply_toolbar_style(self) -> None:
        """Labels under the icons, or icons only (Settings → Interface)."""
        from puzzle.settings import current

        under = current().get("interface.toolbar_labels") == "under"
        style = Qt.ToolButtonStyle.ToolButtonTextUnderIcon
        self.toolbar.setToolButtonStyle(style if under else Qt.ToolButtonStyle.ToolButtonIconOnly)

    def _restore_layout(self) -> None:
        """The layout this user left, else the default sizes."""

        from puzzle.settings import window_state_path

        path = window_state_path()
        try:
            data = path.read_bytes() if path.exists() else b""
            self._resizing_messages = True  # the restore's own resizes aren't drags
            if data and self.docks.restore(data):
                QTimer.singleShot(0, lambda: self._sync_messages_fold(restored=True))
                return
        except OSError:
            pass
        self._size_docks()
        QTimer.singleShot(0, self._sync_messages_fold)

    def _sync_messages_fold(
        self, restored: bool = False, tries: int = 10, decided: bool | None = None
    ) -> None:
        """Once the layout is applied: Messages folded or open as a restored layout left
        them (by its height), else folded, sized to match. Qt lays the dock area out
        after the first show, so the size is set again until it holds. The fold is
        decided once; if the user opens or folds Messages meanwhile, the pass stops."""
        folded_height = self._folded_height()
        if decided is None:
            height = self.messages_dock.height()
            decided = not restored or height <= folded_height + 24
            if restored and not decided:
                self._messages_open_height = height
            self.messages_folded = decided
            self.fold_messages(decided)
        elif self.messages_folded != decided:  # the user's own fold or unfold won
            self._resizing_messages = False
            return
        target = folded_height if decided else self._messages_open_height
        self._resizing_messages = True
        self.resizeDocks([self.messages_dock], [target], Qt.Orientation.Vertical)
        if abs(self.messages_dock.height() - target) > 4 and tries > 0:
            QTimer.singleShot(20, lambda: self._sync_messages_fold(restored, tries - 1, decided))
            return
        self._resizing_messages = False

    def save_layout(self) -> None:
        from puzzle.settings import window_state_path

        path = window_state_path()
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(self.docks.state())
        except OSError:
            pass  # a layout is a convenience; never fail closing over it

    def reset_layout(self) -> None:
        """Window → Reset layout: the default docks and sizes, and forget the saved one."""
        from puzzle.settings import window_state_path

        window_state_path().unlink(missing_ok=True)
        self.docks.apply("modelling")

    def _layout(self, name: str) -> None:
        """A built-in layout (Window → Layouts): the model and its properties on the
        left; Messages folded (Modelling) or open on the plots (Results); the agent
        beside the model (Agent)."""
        for key in ("model", "properties", "messages"):
            self.docks.show(key, front=False)
        self.advisor_dock.hide()
        if name == "agent":
            self.docks.show("agent")
        else:
            self.agent_dock.hide()
        self.fold_messages(name != "results")
        if name == "results":
            self.output_tabs.setCurrentWidget(self.plots)
        self._size_docks()

    def eventFilter(self, watched, event) -> bool:  # noqa: N802 - Qt's name
        from PySide6.QtCore import QEvent

        if watched is getattr(self, "advisor_dock", None) and event.type() == QEvent.Type.Close:
            from puzzle.settings import current

            current().set("advisor.open_new", False)  # closed once: it stays out of the way
        if watched is getattr(self, "messages_dock", None) and event.type() == QEvent.Type.Resize:
            self._messages_resized(event.size().height())
        return super().eventFilter(watched, event)

    def _size_docks(self) -> None:
        vertical, horizontal = Qt.Orientation.Vertical, Qt.Orientation.Horizontal
        height = self._folded_height() if self.messages_folded else self._messages_open_height
        held, self._resizing_messages = self._resizing_messages, True
        self.resizeDocks([self.messages_dock], [height], vertical)
        self._resizing_messages = held
        self.resizeDocks([self.model_dock, self.properties_dock], [380, 320], vertical)
        self.resizeDocks([self.model_dock], [360], horizontal)  # one area per call
        self.resizeDocks([self.agent_dock], [420], horizontal)
        if not self.advisor_dock.isHidden() and self.agent_dock.isHidden():
            self.resizeDocks([self.advisor_dock], [320], horizontal)  # alone: narrow

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt's name
        if getattr(self, "mouse3d", None) is not None:
            self.mouse3d.stop()
        if self._sized:  # only a window that was on screen has a layout to keep
            self.save_layout()
        self.viewport.close_plotter()
        super().closeEvent(event)


def _position(xyz) -> str:
    """A point in the display length unit: "(12.5, 0, 3) mm"."""
    from puzzle.settings import length_unit

    unit, per_metre = length_unit()
    return "(" + ", ".join(f"{c * per_metre:.4g}" for c in xyz) + f") {unit}"


def _position_delta(d: float) -> str:
    from puzzle.settings import length_unit

    unit, per_metre = length_unit()
    return f"{d * per_metre:.3g} {unit}"


class PlotsPanel(QWidget):
    """Kept probes over the steps (ADR 0038): against time, increment or frequency, or
    against another probe (load against deflection). Copied as CSV, saved as PNG."""

    def __init__(self, window) -> None:
        from puzzle.gui.material_builder import Curve

        super().__init__()
        self.window = window
        row = QHBoxLayout(self)
        side = QVBoxLayout()
        side.addWidget(QLabel("Kept probes to plot:"))
        self.probes = QListWidget()
        self.probes.itemChanged.connect(lambda _: self.redraw())
        side.addWidget(self.probes, 1)
        self.x = QComboBox()
        self.x.currentIndexChanged.connect(lambda _: self.redraw())
        side.addWidget(QLabel("Against:"))
        side.addWidget(self.x)
        for text, slot in (("Copy as CSV", self.copy_csv), ("Save PNG…", self.save_png)):
            b = QPushButton(text)
            b.clicked.connect(slot)
            side.addWidget(b)
        row.addLayout(side)
        self.curve = Curve("Step", "")
        row.addWidget(self.curve, 1)
        self.series: list[tuple[str, list]] = []

    def refresh(self) -> None:
        """The project's kept probes, keeping which are ticked."""
        from puzzle.model.schema import ResultProbe

        project = self.window.session.project
        ticked = {
            self.probes.item(i).data(ROLE)
            for i in range(self.probes.count())
            if self.probes.item(i).checkState() == Qt.CheckState.Checked
        }
        x = self.x.currentData()
        self.probes.blockSignals(True)
        self.x.blockSignals(True)
        self.probes.clear()
        self.x.clear()
        self.x.addItem("Step (time, increment or frequency)", None)
        for p in project.of_type(ResultProbe):
            item = QListWidgetItem(p.name)
            item.setData(ROLE, str(p.id))
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(
                Qt.CheckState.Checked if str(p.id) in ticked else Qt.CheckState.Unchecked
            )
            self.probes.addItem(item)
            self.x.addItem(p.name, str(p.id))
        from puzzle.model.schema import Operator

        for op in project.of_type(Operator):  # ADR 0062: plot operators, their own x
            if op.type != "plot":
                continue
            item = QListWidgetItem(f"{op.name} (plot)")
            item.setData(ROLE, str(op.id))
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(
                Qt.CheckState.Checked if str(op.id) in ticked else Qt.CheckState.Unchecked
            )
            self.probes.addItem(item)
        found = self.x.findData(x)
        self.x.setCurrentIndex(found if found >= 0 else 0)
        self.probes.blockSignals(False)
        self.x.blockSignals(False)
        self.redraw()

    def show_operator(self, op) -> None:
        """A plot operator's table (ADR 0062): ticked alone, the Plots tab opened."""
        self.show_path(op)

    def _operators(self, project, store, ops) -> None:
        """Ticked plot operators: every curve wired in (ADR 0071), in display units;
        limit lines dashed across the others' x, annotated points labelled."""
        import numpy as np

        from puzzle.gui.viewport import _display
        from puzzle.operators import evaluate as ev

        ctx = ev.Context(project, store)
        self.dashed: set[int] = set()
        self.notes: list[tuple[float, float, str]] = []
        for op in ops:
            curves = ev.outputs(ctx, op)["curves"]
            lines = curves.lines
            xs_all = [float(v) for c in lines for v in c.x if np.isfinite(v)]
            span = (min(xs_all), max(xs_all)) if xs_all else (0.0, 1.0)
            one = len(curves.curves) == 1
            for c in curves.curves:
                if c.style == "limit":
                    x, y = np.array(span, float), np.repeat(c.y[:1], 2)
                    self.dashed.add(len(self.series))
                else:
                    x, y = c.x, c.y
                    if x.size and not np.isfinite(x).any():  # points by name: their order
                        x = np.arange(1.0, len(y) + 1)
                x_shown, x_unit = _display(np.asarray(x, float), curves.x_kind)
                y_shown, _ = _display(np.asarray(y, float), curves.y_kind)
                pts = list(zip(map(float, x_shown), map(float, y_shown), strict=True))
                self.charts[len(self.series)] = op.chart  # line, bars or points (ADR 0064)
                self.series.append((op.name if one else c.label, pts))
                if c.mark is not None:
                    mx, _ = _display(np.array([c.mark[0]]), curves.x_kind)
                    my, _ = _display(np.array([c.mark[1]]), curves.y_kind)
                    self.notes.append((float(mx[0]), float(my[0]), c.note))
            if lines or curves.curves:
                self.curve.x_label = curves.x_label + (f" ({x_unit})" if x_unit else "")

    def show_path(self, probe) -> None:
        """A path's plot: ticked alone, the Plots tab opened (ADR 0042)."""
        self.refresh()
        self.probes.blockSignals(True)
        for i in range(self.probes.count()):
            item = self.probes.item(i)
            mine = item.data(ROLE) == str(probe.id)
            item.setCheckState(Qt.CheckState.Checked if mine else Qt.CheckState.Unchecked)
        self.probes.blockSignals(False)
        self.redraw()
        self.window.output_tabs.setCurrentWidget(self)
        self.window.fold_messages(False)

    def _paths(self, project, store, probes) -> None:
        """Ticked paths against the distance along each, in display units."""
        import numpy as np

        from puzzle.gui.viewport import _display
        from puzzle.post.probes import evaluate
        from puzzle.settings import length_unit

        unit, per_metre = length_unit()
        for probe in probes:
            found = evaluate(project, store, probe)
            lines = [(probe.name, found["values"])]
            if probe.type == "linearized":  # total, membrane, membrane + bending
                from puzzle.post.linearize import LABELS

                lines = [
                    (f"{probe.name}: {LABELS[k].lower()}", v) for k, v in found["series"].items()
                ]
            for name, series in lines:
                values, _ = _display(np.array(series, float), found["unit"])
                pts = [
                    (d * per_metre, float(v))
                    for d, v in zip(found["distance"], values, strict=True)
                    if np.isfinite(v)
                ]
                self.series.append((name, pts))
        self.curve.x_label = f"Distance along the path ({unit})"

    def redraw(self) -> None:
        from puzzle.post.probes import history

        project = self.window.session.project
        store = self.window._store()
        self.series = []
        against = None
        x_id = self.x.currentData()
        ticked = [
            project.objects.get(_uuid(self.probes.item(i).data(ROLE)))
            for i in range(self.probes.count())
            if self.probes.item(i).checkState() == Qt.CheckState.Checked
        ]
        plots = [p for p in ticked if p is not None and p.kind == "operator"]
        ticked = [p for p in ticked if p is not None and p.kind != "operator"]
        if plots and not ticked:  # plot operators carry their own x (ADR 0062)
            self.charts: dict[int, str] = {}
            try:
                self._operators(project, store, plots)
            except PuzzleError as exc:
                self.window.report(exc)
            self.curve.set_series(
                self.series, dots={i for i, c in self.charts.items() if c == "scatter"},
                bars={i for i, c in self.charts.items() if c == "bar"},
                dashed=getattr(self, "dashed", ()), notes=getattr(self, "notes", ()))  # fmt: skip
            return
        paths = [p for p in ticked if p is not None and p.type in ("path", "linearized")]
        if paths:  # paths plot against the distance; steps don't mix with them
            try:
                self._paths(project, store, paths)
            except PuzzleError as exc:
                self.window.report(exc)
            self.curve.set_series(self.series)
            return
        try:
            if x_id is not None:
                against = history(project, store, project.objects.get(_uuid(x_id)))
            for i in range(self.probes.count()):
                item = self.probes.item(i)
                if item.checkState() != Qt.CheckState.Checked:
                    continue
                probe = project.objects.get(_uuid(item.data(ROLE)))
                if probe is None or probe.kind == "operator":
                    continue
                values = history(project, store, probe)
                if against is not None:
                    xs = [a["value"] for a in against]
                    pts = list(zip(xs, [v["value"] for v in values], strict=False))
                else:
                    pts = [(v["step"], v["value"]) for v in values]
                self.series.append((probe.name, pts))
        except PuzzleError as exc:
            self.window.report(exc)
        self.curve.x_label = self.x.currentText().split(" (")[0]
        self.curve.set_series(self.series)

    def csv(self) -> str:
        lines = ["probe,x,value"]
        for name, pts in self.series:
            lines += [f"{name},{x:.6g},{y:.6g}" for x, y in pts]
        return "\n".join(lines)

    def copy_csv(self) -> None:
        from PySide6.QtWidgets import QApplication

        QApplication.clipboard().setText(self.csv())

    def save_png(self, path=None) -> None:
        if path is None:
            from PySide6.QtWidgets import QFileDialog

            path, _ = QFileDialog.getSaveFileName(self, "Save plot", "plot.png", "PNG (*.png)")
        if path:
            self.curve.grab().save(str(path))


class ProbesPanel(QWidget):
    """The view's probes under it (ADR 0032): point, value; copy as CSV, keep, clear."""

    def __init__(self, window) -> None:
        from PySide6.QtWidgets import QTableWidget

        super().__init__()
        self.window = window
        self.probes: list[dict] = []
        row = QHBoxLayout(self)
        row.setContentsMargins(6, 2, 6, 2)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["Probe", "At", "Value"])
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setMaximumHeight(110)
        row.addWidget(self.table, 1)
        buttons = QVBoxLayout()
        for text, slot in (
            ("Keep", self.keep),
            ("Copy as CSV", self.copy_csv),
            ("Clear", lambda: window.viewport.clear_probes()),
        ):
            b = QPushButton(text)
            b.clicked.connect(slot)
            buttons.addWidget(b)
        row.addLayout(buttons)
        self.hide()

    def show_probes(self, probes: list) -> None:
        self.probes = probes
        self.table.setRowCount(len(probes))
        for r, p in enumerate(probes):
            unit = f" {p['unit']}" if p["unit"] else ""
            note = " (nearest point)" if p.get("distance") else ""
            for c, text in enumerate(
                (p["label"], _position(p["point"]) + note, f"{p['shown']:.4g}{unit}")
            ):
                from PySide6.QtWidgets import QTableWidgetItem

                self.table.setItem(r, c, QTableWidgetItem(text))
        self.table.resizeColumnsToContents()
        self.setVisible(bool(probes))

    def keep(self) -> None:
        for p in self.probes:
            self.window.keep_probe(p)

    def csv(self) -> str:
        from puzzle.settings import length_unit

        unit, per_metre = length_unit()
        lines = [f"quantity,x ({unit}),y ({unit}),z ({unit}),value,unit"]
        for p in self.probes:
            xyz = ",".join(f"{c * per_metre:.6g}" for c in p["point"])
            lines.append(f"{p['label']},{xyz},{p['shown']:.6g},{p['unit'] or ''}")
        return "\n".join(lines)

    def copy_csv(self) -> None:
        from PySide6.QtWidgets import QApplication

        QApplication.clipboard().setText(self.csv())


def _uuid(text: str):
    from uuid import UUID

    try:
        return UUID(text)
    except ValueError:
        return text


def _history_line(entry: dict, names: dict | None = None) -> str:
    """A history entry in words: who did what to which object, by name."""
    names = names or {}
    who = entry.get("actor", {})
    actor = (
        "You"
        if who.get("kind") == "user"
        else (f"Agent {who['name']}" if who.get("name") else "Agent")
    )
    if entry.get("approved_by"):
        actor += ", accepted by you"
    kind = entry.get("type", "")
    seq = entry.get("seq", "?")
    if kind == "decision":
        verb = "accepted" if entry.get("accepted") else "rejected"
        return f"#{seq}  {actor}: {verb} a proposal"
    if kind == "proposal":
        what = "; ".join(_describe(c, names) for c in entry.get("commands", []))
        return f"#{seq}  {actor}: proposed {what}"
    if kind == "confirmation_request":
        return f"#{seq}  {actor}: asked for a confirmation"
    cmd = entry.get("command", {})
    what = _describe(cmd, names) if isinstance(cmd, dict) else ""
    failed = (entry.get("result") or {}).get("failed")
    if failed:  # an agent's run that failed or was stopped: in the record for its cost
        what += f" (failed: {failed.get('code', 'error')})"
    return f"#{seq}  {actor}: {what}"


def _describe(cmd: dict, names: dict) -> str:
    from puzzle.gui.choices import label

    command = cmd.get("command", "")

    def name(ref) -> str:
        return names.get(str(ref), str(ref)) if ref else "?"

    if command == "batch":
        return "; ".join(_describe(c, names) for c in cmd.get("commands", []))
    if command == "create":
        data = cmd.get("data", {})
        return f"added {label(cmd.get('kind', 'object')).lower()} {data.get('name', '')}".rstrip()
    if command == "edit":
        fields = dict.fromkeys(
            label(op.get("path", "").split(".")[0]).lower() for op in cmd.get("ops", [])
        )
        return f"changed {name(cmd.get('object'))} ({', '.join(fields)})"
    if command == "delete":
        return f"deleted {name(cmd.get('object'))}"
    if command == "add_library_material":
        return f"added material {cmd.get('name') or label(cmd.get('key', ''))}"
    if command == "copy_component":
        return f"copied {name(cmd.get('component'))} as {cmd.get('name', '')}"
    if command == "undo":
        return f"undid #{cmd.get('seq', '?')}"
    if command == "redo":
        return f"redid (took back undo #{cmd.get('seq', '?')})"
    if command == "undo_turn":
        n = len(cmd.get("seqs") or [])
        return f"undid an agent's turn ({n} change{'s' * (n != 1)})"
    if command == "run_study":
        return f"ran {name(cmd.get('study'))}"
    if command == "set_autonomy":
        level = cmd.get("level")
        return f"set agents to {label(level).lower()}" if level else "changed agent settings"
    return label(command).lower()


def _as_list(name) -> list:
    """A mesh name map value's face name(s): faceted geometry maps one entity to several."""
    return list(name) if isinstance(name, (list, tuple)) else [name]
