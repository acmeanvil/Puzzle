"""The menu bar: every ribbon tool and right-click action, in one place.

Project, Edit, Geometry, Materials, Mesh, Model, Results, Window and Help: the tree's
order (Geometry before Materials); Edit holds Undo, Redo and what acts on the tree's
selection (ADR 0090 UX-4). Model and Results hold fly-outs of like items (Components,
Contacts, Bolts and fasteners, Run...). The ribbons and the tree's menus stay; these
menus reach the same functions, so nothing is only a right-click away. An action that
needs a part, component or study takes the one selected in the tree (or open in its
tab), else the only one, else asks with one form.
Geometry and mesh tools open their tab first. Submenus that depend on the project (a
component's physics and features) are rebuilt each time the menu opens.
"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import QMenu, QMessageBox

from puzzle.model.schema import Component, Geometry, ParameterSet, Study

HELP_URL = "https://github.com/acmeanvil/Puzzle"


def build(window, agent: QAction, messages: QAction) -> dict[str, QMenu]:
    """Fill the window's menu bar; returns the menus by title (tests look them up)."""
    bar = window.menuBar()
    bar.clear()
    menus: dict[str, QMenu] = {}
    for title, fill in (
        ("Project", _project),
        ("Edit", _edit),
        ("Geometry", _geometry),  # the tree's order: Geometry, then Materials
        ("Materials", _materials),
        ("Mesh", _mesh),
        ("Model", _model),
        ("Results", _results),
    ):
        menu = bar.addMenu(f"&{title}")
        menu.setToolTipsVisible(True)
        menus[title] = menu
        fill(window, menu)
        # What needs a project is greyed out without one.
        menu.aboutToShow.connect(lambda m=menu: _enable(window, m))
    window_menu = _sub(bar, "&Window")
    _window(window, window_menu, agent, messages)
    menus["Window"] = window_menu
    help_menu = _sub(bar, "&Help")
    _help(window, help_menu)
    menus["Help"] = help_menu
    return menus


# --- helpers -----------------------------------------------------------------------------


def _add(menu: QMenu, text: str, slot: Callable, tip: str = "", keys=None, free=False):
    action = menu.addAction(text)
    from puzzle.gui.timing import named

    run = named(f"{menu.title().replace('&', '')} → {text}", slot)  # stalls say which item
    action.triggered.connect(lambda _=False: run())
    if tip:
        action.setToolTip(tip)
    if keys is not None:
        action.setShortcut(QKeySequence(keys))
    action.setProperty("needs_project", not free)
    return action


def _sub(menu: QMenu, title: str) -> QMenu:
    """A submenu parented to its menu, so Qt owns it: one PySide made by
    `addMenu(title)` can be collected with its Python wrapper, leaving a dead entry."""
    sub = QMenu(title, menu)
    sub.setToolTipsVisible(True)
    menu.addMenu(sub)
    return sub


def _enable(window, menu: QMenu) -> None:
    has = window.session is not None
    for action in menu.actions():
        if action.property("needs_project"):
            action.setEnabled(has)
        if action.menu() is not None:
            action.menu().setEnabled(has)


def paths(window) -> dict[str, list]:
    """Every menu path the menu bar holds, as the manual writes it ("Model → Studies →
    New study…"), each with its chain of (menu, action) from the bar down (the bar's
    title first, with no menu); dynamic menus filled as when opened. The manual's menu
    pictures and its check of menu locations read it (ADR 0083)."""
    out: dict[str, list] = {}

    def walk(menu: QMenu, chain: list, names: list[str]) -> None:
        menu.aboutToShow.emit()
        for action in menu.actions():
            if action.isSeparator() or not action.text():
                continue
            here = [*names, action.text().replace("&", "")]
            out[" → ".join(here)] = [*chain, (menu, action)]
            if action.menu() is not None:
                walk(action.menu(), [*chain, (menu, action)], here)

    for top in window.menuBar().actions():
        walk(top.menu(), [(None, top)], [top.text().replace("&", "")])
    return out


def slug(menu_path: str) -> str:
    """A menu path as a link names it (`puzzle:menu/model-studies-new-analysis`, ADR 0083
    decision 2): the words of its picture's name (`pictures.menu_file`)."""
    from puzzle.help import pictures

    return pictures.menu_file(menu_path)[len("menu/") : -len(".png")]


def action_for(window, target: str):
    """The menu bar's action a `puzzle:` link names, or None: a menu path's slug
    (`menu/<slug>`), the menu path itself, or a toolbar action's name."""
    named = getattr(window, "actions_by_name", {}).get(target)
    if named is not None:
        return named
    wanted = target[len("menu/") :] if target.startswith("menu/") else target
    for path, chain in paths(window).items():
        if wanted in (path, slug(path)):
            return chain[-1][1]
    return None


def path_of(window, action, menu: QMenu | None = None) -> str | None:
    """The menu path of an action on the menu bar (F1 on an open menu, ADR-E-2): from
    the open menu up through its parents, so a dynamic menu isn't refilled under it."""
    if menu is not None:
        words, at = [action.text().replace("&", "")], menu
        while isinstance(at, QMenu):
            words.insert(0, at.title().replace("&", ""))
            at = at.parentWidget()
        if words[0] in TOP_TITLES:
            return " → ".join(words)
    for path, chain in paths(window).items():
        if chain[-1][1] is action:
            return path
    return None


TOP_TITLES = ("Project", "Edit", "Geometry", "Materials", "Mesh", "Model", "Results",
              "Window", "Help")  # fmt: skip


def _choose(window, title: str, objects: list, what: str):
    """The one object of a kind, or the user's choice in one form."""
    if not objects:
        return None
    if len(objects) == 1:
        return objects[0]
    from puzzle.gui.quick_form import Ask

    got = window.ask_form(
        title,
        [Ask("which", what, choices=[(o.name, str(o.id)) for o in objects])],
    )
    if got is None:
        return None
    return next(o for o in objects if str(o.id) == got["which"])


def current_component(window, title: str = "Component") -> Component | None:
    """The component selected (or owning the selection), the Mesh tab's, else asked."""
    comp = window._component_of(window.tree.current())
    if comp is None and window.left_tabs.currentWidget() is window.mesh_bench:
        comp = window.mesh_bench.component_obj()
    if isinstance(comp, Component) and comp.id in window.session.project.objects:
        return comp
    comps = window.session.project.of_type(Component)
    if not comps:
        window.statusBar().showMessage(
            "Make a component first: Model → Components → New component…", 8000)  # fmt: skip
        return None
    return _choose(window, title, comps, "Component")


def current_geometry(window, title: str = "Part") -> Geometry | None:
    obj = window._object(window.tree.current())
    if isinstance(obj, Geometry):
        return obj
    geo = window.workbench.geometry()
    if geo is not None:
        return geo
    geos = window.session.project.of_type(Geometry)
    if not geos:
        window.statusBar().showMessage(
            "Make a part first: Geometry → New part… or Import geometry…", 8000
        )
        return None
    return _choose(window, title, geos, "Part")


def current_study(window, title: str = "Study") -> Study | None:
    obj = window._object(window.tree.current())
    if isinstance(obj, Study):
        return obj
    from puzzle.gui.result_tools import current_source

    shown = current_source(window)
    studies = window.session.project.of_type(Study)
    found = next((s for s in studies if str(s.id) == shown), None)
    if found is not None:
        return found
    if not studies:
        window.statusBar().showMessage("Make a study first: Model → Studies → New study…", 8000)
        return None
    return _choose(window, title, studies, "Study")


def _in_geometry_tab(window, then: Callable[[], object]) -> None:
    """Open the Geometry tab on the current part, then do `then`."""
    geo = current_geometry(window)
    if geo is None:
        return
    window.left_tabs.setCurrentWidget(window.workbench)
    if window.workbench.geo_id != geo.id:
        window.workbench.show_part(geo.id)
    then()


def _in_mesh_tab(window, then: Callable[[], object]) -> None:
    comp = current_component(window)
    if comp is None:
        return
    window.left_tabs.setCurrentWidget(window.mesh_bench)
    if window.mesh_bench.comp_id != comp.id:
        window.mesh_bench.comp_id = comp.id
        window.mesh_bench.refresh()
    then()


def _with_geometry(window, action) -> Callable[[], None]:
    """The geometry selected in the tree, else one chosen by name."""

    def run() -> None:
        from puzzle.model.schema import Geometry

        project = window.session.project if window.session is not None else None
        if project is None:
            return
        node = window.tree.current()
        obj = project.objects.get(_uuid_or_none(node.object)) if node and node.object else None
        if not isinstance(obj, Geometry):
            items = [(g.name, str(g.id)) for g in project.of_type(Geometry)]
            chosen = window.choose("Geometry", "Which geometry?", items)
            obj = project.objects.get(_uuid_or_none(chosen)) if chosen else None
        if isinstance(obj, Geometry):
            action(obj)

    return run


def _uuid_or_none(text):
    from uuid import UUID

    try:
        return UUID(str(text))
    except ValueError:
        return None


def _with_component(window, action: Callable[[Component], object]) -> Callable[[], None]:
    def run() -> None:
        comp = current_component(window)
        if comp is not None:
            action(comp)

    return run


# --- the menus ---------------------------------------------------------------------------


def _project(window, menu: QMenu) -> None:
    from puzzle.gui import menus

    a = window.actions_by_name
    for name in ("new", "open", "save_as", "reload"):
        menu.addAction(a[name])
    menu.addSeparator()  # ADR 0059: versions in place of a Save
    menu.addAction(a["save_version"])
    _add(menu, "Export project archive…", lambda: _export_archive(window),
         "The project as one .puzzle file to send: model, and the results, versions and "
         "history you choose (ADR 0061)")  # fmt: skip
    _add(menu, "Open project archive…", lambda: _open_archive(window),
         "A .puzzle file someone sent, checked and opened as a project", free=True)  # fmt: skip
    _add(menu, "Versions…", lambda: window.open_versions(),
         "The project's versions: filter them, see what each held, restore one")  # fmt: skip
    _add(menu, "Remote hosts…", lambda: _hosts(window),
         "Machines studies can run on, reached by SSH: yours, not the project's (ADR 0021)",
         free=True)  # fmt: skip
    _add(menu, "Who may connect…", lambda: _who_may_connect(window),
         "What agents may do here, and who may drive the project over MCP")  # fmt: skip
    _add(menu, "Trust this project…", lambda: trust_project(window),
         "Let its Python scripts and custom equations run: only if you know where it came "
         "from (ADR 0062)")  # fmt: skip
    _add(menu, "Roll back to last known good…", lambda: window.roll_back_good(),
         "Restore the latest version marked known good (a solved state)")  # fmt: skip
    menu.addSeparator()
    _add(menu, "New parameter set", lambda: menus.new_parameter_set(window))
    _add(menu, "Add parameter…", lambda: _add_parameter(window),
         "A named value (8 mm) that geometry steps can use")  # fmt: skip
    _add(menu, "New amplitude…", lambda: menus.edit_amplitude(window),
         "A factor against time, for loads in transient steps")  # fmt: skip
    from puzzle.gui.field_wizard import import_field

    _add(menu, "Import field…", lambda: import_field(window),
         "Values at points from another tool or a test, as loads (ADR 0044)")  # fmt: skip
    axes = _sub(menu, "New coordinate system")
    _add(axes, "Cartesian…", lambda: menus.new_axes(window, "cartesian"))
    _add(axes, "Cylindrical…", lambda: menus.new_axes(window, "cylindrical"))
    _add(axes, "Spherical…", lambda: menus.new_axes(window, "spherical"))
    _add(menu, "Edit coordinate system…", lambda: _edit_built(window, "axes"),
         "Redefine a coordinate system: the selected one, or one you choose")  # fmt: skip
    from puzzle.gui import construction

    built = _sub(menu, "New construction geometry")
    _add(built, "Path…", lambda: construction.new_path(window),
         "A straight line for the Path and Linearized stress tools")  # fmt: skip
    _add(built, "Plane…", lambda: construction.new_plane(window),
         "A plane for a result over it, or the force across it")  # fmt: skip
    _add(menu, "Edit construction geometry…", lambda: _edit_built(window, "construction"),
         "Redefine a path or plane: the selected one, or one you choose")  # fmt: skip
    menu.addSeparator()
    menu.addAction(a["settings"])


def _edit_built(window, kind: str) -> None:
    """Edit a coordinate system (`axes`) or a construction path or plane: the one
    selected in the tree, else one chosen by name (D1, D3)."""
    if window.session is None:
        return
    objects = [o for o in window.session.project.objects.values() if o.kind == kind]
    node = window.tree.current()
    chosen = window._object(node) if node is not None else None
    if chosen is None or chosen.kind != kind:
        what = "coordinate system" if kind == "axes" else "path or plane"
        if not objects:
            window.statusBar().showMessage(f"There is no {what} to edit yet", 5000)
            return
        ref = window.choose(f"Edit {what}", "Which:", [(o.name, str(o.id)) for o in objects])
        chosen = next((o for o in objects if str(o.id) == ref), None)
    if chosen is None:
        return
    if kind == "axes":
        from puzzle.gui.axes_panel import edit_axes

        edit_axes(window, chosen)
    else:
        from puzzle.gui.construction import edit_construction

        edit_construction(window, chosen)


def _edit(window, menu: QMenu) -> None:
    """Undo, Redo, and what acts on the tree's selection (UX-4)."""
    a = window.actions_by_name
    menu.addAction(a["undo"])
    menu.addAction(a["redo"])
    menu.addSeparator()
    menu.addAction(a["delete"])
    rename = _add(menu, "Rename", lambda: _rename(window), "Rename what is selected in the tree",
                  "F2")  # fmt: skip
    window.actions_by_name["rename"] = rename
    _add(menu, "Duplicate…", lambda: duplicate(window),
         "A copy of the selected component or study under a new name", "Ctrl+D")  # fmt: skip
    _add(menu, "New group…", lambda: _group(window),
         "A folder in the tree for what is selected, under its heading")  # fmt: skip


def duplicate(window):
    """Duplicate what is selected: a component (and its studies, if asked) or a study."""
    from puzzle.gui import menus

    obj = window._object(window.tree.current())
    if isinstance(obj, Component):
        return menus.copy_component(window, obj)
    if isinstance(obj, Study):
        return menus.copy_study(window, obj)
    window.toasts.show("Select a component or a study in the tree to duplicate it", state="info")
    return None


def _rename(window) -> None:
    from puzzle.gui.tree import RENAMABLE

    item = window.tree.currentItem()
    node = window.tree.current()
    if item is not None and node is not None and node.kind in RENAMABLE:
        window.tree.editItem(item)
    else:
        window.statusBar().showMessage("Select something in the tree to rename", 6000)


def _group(window) -> None:
    from puzzle.gui import organise

    item = window.tree.currentItem()
    section = window.tree.section_of(item) if item is not None else None
    if section is None:
        window.statusBar().showMessage("Select something under a heading in the tree", 6000)
        return
    organise.new_group(window, section, organise.selected_keys(window, section))


def _add_parameter(window) -> None:
    from puzzle.gui import menus

    sets = window.session.project.of_type(ParameterSet)
    if not sets:
        menus.new_parameter_set(window)
        sets = window.session.project.of_type(ParameterSet)
    params = _choose(window, "Add parameter", sets, "Parameter set")
    if params is not None:
        menus.add_parameter(window, params)


def _materials(window, menu: QMenu) -> None:
    from puzzle.gui import menus

    a = window.actions_by_name
    menu.addAction(a["material"])
    menu.addAction(a["builder"])
    menu.addSeparator()
    _add(menu, "Assign material…", _with_component(
        window, lambda c: menus.assign_material(window, c)),
        "Give a component's bodies a material")  # fmt: skip
    _add(menu, "Set group…", lambda: menus.set_material_group(window),
         "File the selected project material under a group: the checks that follow a "
         "material's kind read it (ADR 0091 item 3)")  # fmt: skip
    menu.addSeparator()
    from puzzle.gui import material_files

    _add(menu, "Import material library…", lambda: material_files.import_library(window),
         "Materials from a library file into your library", free=True)  # fmt: skip
    _add(menu, "Export material library…", lambda: material_files.export_library(window),
         "Your materials as one file, for another Puzzle", free=True)  # fmt: skip


def _geometry(window, menu: QMenu) -> None:
    from puzzle.gui import menus
    from puzzle.gui.workbench import GROUPS, tool_name

    _add(menu, "New part…", lambda: menus.new_part(window),
         "A new part: from a sketch, a box, a cylinder or a file")  # fmt: skip
    _add(menu, "Import geometry…", lambda: menus.import_step_file(window),
         "STEP, IGES, BREP, STL, OBJ or 3MF")  # fmt: skip
    from puzzle.gui.frame_editor import new_frame

    _add(
        menu,
        "New frame from a grid…",
        lambda: new_frame(window),
        "A frame of line members: bays, stories, columns, beams, bracing (ADR 0079)",
    )
    from puzzle.gui.frame_editor import new_frame_from_dxf

    _add(menu, "New frame from a DXF…", lambda: new_frame_from_dxf(window),
         "A frame's members from a drawing's lines, its layers as groups (ADR 0079)")  # fmt: skip
    menu.addSeparator()
    wb = window.workbench
    _add(menu, "New sketch…", lambda: _in_geometry_tab(window, wb.new_sketch),
         "Draw a profile on a plane or on a picked flat face")  # fmt: skip
    for title, kinds in GROUPS:
        sub = _sub(menu, title)
        sub.setToolTipsVisible(True)
        for kind in kinds:
            _add(
                sub,
                tool_name(kind),
                lambda k=kind: _in_geometry_tab(window, lambda: wb.start_tool(k)),
            )
        if title == "Prepare":
            _add(sub, "Check", lambda: _in_geometry_tab(window, wb._check),
                 "Gaps, slivers, short edges, overlapping bodies")  # fmt: skip
    menu.addSeparator()
    shown = _sub(menu, "Show and suppress")  # Ansys's hide and suppress, by geometry
    _add(shown, "Hide or show", _with_geometry(window, lambda g: menus.show_geometry(
        window, [g], g.hidden)), "The selected geometry: not drawn, still solved")  # fmt: skip
    _add(shown, "Hide all others", _with_geometry(window, lambda g: menus.hide_others(window, g)))
    _add(shown, "Show all", lambda: menus.show_all(window))
    _add(shown, "Swap hidden", lambda: menus.swap_hidden(window),
         "What is hidden is shown, and what is shown hidden")  # fmt: skip
    _add(shown, "Suppress or unsuppress", _with_geometry(window, lambda g: menus.suppress_geometry(
        window, g, not g.suppressed)), "Left out of meshing and solving")  # fmt: skip
    from puzzle.gui import visibility as vis  # D2, D4

    shown.addSeparator()
    _add(shown, "Show or hide the selected item", lambda: vis.toggle_selected(window),
         "A coordinate system or construction object drawn always, a load's or support's "
         "symbol, a part's geometry, a body selection's bodies, a bolt, or what a group "
         "holds")  # fmt: skip
    _add(shown, "Hide picked bodies", lambda: vis.hide_picked_bodies(window),
         "Pick with the Bodies filter, then hide those bodies (still solved)")  # fmt: skip
    _add(shown, "Show hidden bodies", lambda: vis.show_all_bodies(window))
    cs_kind, built_kind = vis._kinds()
    for kind, what in ((cs_kind, "coordinate systems"), (built_kind, "construction geometry")):
        for on in (True, False):
            _add(shown, f"{'Show' if on else 'Hide'} all {what}",
                 lambda k=kind, o=on: vis.show_objects(window, vis._of_kind(window, k), o),
                 "Drawn always over the model, or only while selected")  # fmt: skip
    _add(shown, "Show everything", lambda: vis.show_everything(window),
         "Every geometry, body and symbol, and every system and construction object")  # fmt: skip
    shown.addSeparator()
    _add(shown, "Colour…", _with_geometry(window, lambda g: vis.colour_geometry(window, [g])),
         "The selected geometry's colour in the view")  # fmt: skip
    _add(shown, "Colour picked bodies…", lambda: vis.colour_picked_bodies(window),
         "Pick with the Bodies filter, then give those bodies a colour")  # fmt: skip
    _add(shown, "Reset colour", _with_geometry(window, lambda g: vis.colour_geometry(
        window, [g], None)), "Back to the theme's colour")  # fmt: skip
    menu.addSeparator()
    menu.addAction(window.actions_by_name["pick"])
    filters = _sub(menu, "Pick filter")
    from puzzle.gui.window import FILTERS

    for kind, text in FILTERS.items():
        text = {"face": "Faces (regions in 2D)", "body": "Bodies (3D)"}.get(kind, text)
        _add(filters, text, lambda k=kind: _pick_filter(window, k))
    sel = _sub(menu, "Selections")
    _add(sel, "New from picks…", lambda: _in_geometry_tab(window, wb._from_picks),
         "Turn on Pick, double-click in the view, then make a selection")  # fmt: skip
    _add(sel, "Add picks to the selected selection", lambda: window.add_picks_to_selection())
    _add(sel, "Reattach…", lambda: _in_geometry_tab(window, wb._reattach),
         "Review selections an edit or a new file detached")  # fmt: skip
    _add(sel, "Selection by rule…", lambda: window.selection_by_rule(current_geometry(window)),
         "A selection described, not picked: box, near a point, facing, area, sets")  # fmt: skip
    menu.addSeparator()
    _add(menu, "Measure", window.start_measuring,
         "Exact length, area, volume, distance and angle of the picks", "Ctrl+Shift+M")  # fmt: skip


def _pick_filter(window, kind: str) -> None:
    bar = window.pick_bar
    bar.filter.setCurrentIndex(bar.filter.findData(kind))
    window.toggle_picking(True)


def _mesh(window, menu: QMenu) -> None:
    from puzzle.gui import menus
    from puzzle.gui.mesh_bench import TOOLS

    _add(menu, "New mesh recipe", lambda: menus.new_mesh(window))
    menu.addAction(window.actions_by_name["mesh"])
    menu.addSeparator()
    bench = window.mesh_bench
    for title, tools in TOOLS:
        sub = _sub(menu, title)
        for kind, name in tools:
            _add(sub, name, lambda k=kind: _in_mesh_tab(window, lambda: bench.start_tool(k)))
    menu.addSeparator()
    _add(menu, "Show seeds", lambda: _in_mesh_tab(window, bench.show_seeds),
         "Where the edges' nodes will fall, before meshing")  # fmt: skip
    mesher = _sub(menu, "Mesher")
    for name, value in (("Gmsh", "gmsh"), ("Netgen", "netgen")):
        _add(mesher, name, lambda v=value: _in_mesh_tab(window, lambda: bench.set_mesher(v)))
    _add(menu, "Gmsh options…", lambda: _in_mesh_tab(window, bench.edit_gmsh_options),
         "Any of Gmsh's own mesh options, searchable")  # fmt: skip
    menu.addSeparator()
    _add(menu, "Mesh shoot-out…", lambda: _mesh_shootout(window),
         "A study solved on Gmsh's and Netgen's meshes of its recipe, compared")  # fmt: skip


def _model(window, menu: QMenu) -> None:
    """Fly-outs of like items, in the order a model is built."""
    from puzzle.gui import menus

    comps = _sub(menu, "Components")
    _add(comps, "New component…", lambda: menus.new_component(window))
    _add(comps, "Duplicate component…", _with_component(
        window, lambda c: menus.copy_component(window, c)),
        "A copy of the component, and of its studies if you choose")  # fmt: skip
    from puzzle.gui.element_choice_dialog import choose_element
    from puzzle.gui.split_dialog import split_part

    _add(comps, "Element formulation…", _with_component(
        window, lambda c: choose_element(window, c)),
        "The element a body is written with: incompatible modes, mixed u-p, "
        "Euler-Bernoulli, lumped (ADR 0082)")  # fmt: skip
    _add(comps, "One part per body…", _with_component(window, lambda c: split_part(window, c)),
         "A part holding several bodies (an imported assembly) as a part per body")  # fmt: skip

    loads = _sub(menu, "Physics and loads")
    physics = _sub(loads, "Add physics")
    from puzzle.gui.load_form import MENU_TITLE

    features = _sub(loads, MENU_TITLE)
    physics.aboutToShow.connect(lambda: _fill_physics(window, physics))
    features.aboutToShow.connect(lambda: _fill_features(window, features))
    from puzzle.gui.couplings import edit_couplings

    _add(loads, "Couplings…", _with_component(window, lambda c: edit_couplings(window, c)),
         "Physics solved together in one run: thermal expansion, Joule heating")  # fmt: skip

    from puzzle.gui.symmetry_dialog import (
        add_plane,
        clear_repeats,
        set_cyclic,
        set_model_type,
        set_periodic,
    )

    symmetry = _sub(menu, "Symmetry")
    _add(symmetry, "Symmetry plane…", _with_component(window, lambda c: add_plane(window, c)),
         "Model half (or a quarter): the cut face is a mirror, nothing moves through it "
         "(heat, fields and flow: nothing crosses it)")  # fmt: skip
    _add(symmetry, "Antisymmetry plane…", _with_component(
        window, lambda c: add_plane(window, c, "antisymmetry")),
        "The mirrored half carries the opposite load: nothing moves along the cut")  # fmt: skip
    _add(
        symmetry,
        "Cyclic symmetry…",
        _with_component(window, lambda c: set_cyclic(window, c)),
        "Model one sector of a disc, wheel or flange: its two cut faces joined, turned",
    )
    _add(symmetry, "Periodic symmetry…", _with_component(
        window, lambda c: set_periodic(window, c)),
        "Model one slice of something that repeats along a line: its cut faces joined")  # fmt: skip
    _add(symmetry, "Remove cyclic or periodic symmetry", _with_component(
        window, lambda c: clear_repeats(window, c)))  # fmt: skip
    _add(symmetry, "Model type (3D, 2D planar, axisymmetric)…", _with_component(
        window, lambda c: set_model_type(window, c)),
        "Plane stress, plane strain or axisymmetric models of faces at z = 0")  # fmt: skip

    from puzzle.gui.crack_dialog import add_crack, edit_crack, remove_crack

    cracked = _sub(menu, "Cracks")
    _add(cracked, "Add crack…", _with_component(window, lambda c: add_crack(window, c)),
         "A flat crack meshed open in a part: G and K along its front on Code_Aster "
         "(ADR 0111)")  # fmt: skip
    _add(cracked, "Edit crack…", _with_component(window, lambda c: edit_crack(window, c)))
    _add(cracked, "Remove crack…", _with_component(window, lambda c: remove_crack(window, c)))

    from puzzle.gui.contact_search import add_contact, find_contacts_dialog

    contacts = _sub(menu, "Contacts")
    _add(contacts, "Find contacts…", _with_component(
        window, lambda c: find_contacts_dialog(window, c)),
        "Where the parts, or the bodies of a part, touch: contacts to review and make")  # fmt: skip
    _add(contacts, "Add contact…", _with_component(window, lambda c: add_contact(window, c)),
         "One contact between two face selections")  # fmt: skip
    from puzzle.gui.thread_dialog import thread_contact

    _add(contacts, "Thread on a contact…", _with_component(
        window, lambda c: thread_contact(window, c)),
        "A contact between two coaxial cylinders acting along a thread's flanks "
        "(ADR 0076): each thread's load and the nut's wedge")  # fmt: skip
    _add(contacts, "Contact tool", lambda: window.open_contacts(),
         "Every contact's setup, what the solver is given, and its initial state")  # fmt: skip

    from puzzle.gui.bolt_generator_panel import generate_bolts
    from puzzle.gui.bolt_types import new_bolt_type
    from puzzle.gui.fastener_dialog import add_fastener, fasteners_from_holes

    bolts = _sub(menu, "Bolts and fasteners")
    _add(bolts, "New bolt type…", lambda: new_bolt_type(window),
         "A bolt's size, grade and preload, given once for every bolt of that kind")  # fmt: skip
    _add(bolts, "Generate bolts…", _with_component(window, lambda c: generate_bolts(window, c)),
         "Bolts for the holes a rule, two selections or picks find, previewed first")  # fmt: skip
    _add(bolts, "Add fastener…", _with_component(window, lambda c: add_fastener(window, c)))
    _add(bolts, "Fasteners from holes…", _with_component(
        window, lambda c: fasteners_from_holes(window, c)),
        "Coaxial holes in different parts or bodies, one fastener per stack")  # fmt: skip
    _add(bolts, "Bolt table", lambda: window.open_bolts(),
         "Every bolt's properties and results, in a docked table")  # fmt: skip
    from puzzle.gui.vdi2230_form import vdi_check
    from puzzle.gui.weld_forms import add_weld, weld_fatigue

    _add(bolts, "VDI 2230 check…", lambda: vdi_check(window),
         "A single-bolt joint by VDI 2230-1 by hand: preload, torque, Φ, stresses")  # fmt: skip
    _add(bolts, "Add weld…", _with_component(window, lambda c: add_weld(window, c)),
         "A light weld along picked edges or an edge selection (ADR 0078)")  # fmt: skip
    _add(bolts, "Weld fatigue…", lambda: weld_fatigue(window),
         "A weld's fatigue on a run: AISC 360 Appendix 3 or ASME VIII-2 5.5.5")  # fmt: skip
    from puzzle.gui.weld_forms import weld_bead

    _add(bolts, "Weld bead…", _with_component(window, lambda c: weld_bead(window, c)),
         "Draw a light weld as a modelled bead, or a bead back to a light weld")  # fmt: skip
    bolts.addSeparator()
    from puzzle.gui import visibility as vis

    _add(bolts, "Hide all bolts", _with_component(
        window, lambda c: vis.hide_bolts(window, c, c.connectors)),
        "Leave the component's bolts out of the view (the view's, not the model's)")  # fmt: skip
    _add(bolts, "Show all bolts", _with_component(
        window, lambda c: vis.hide_bolts(window, c, c.connectors, False)))  # fmt: skip

    from puzzle.gui.beam_dialog import add_beam_section, add_shell_thickness, orient_from_menu

    beams = _sub(menu, "Beams and shells")
    _add(beams, "Add beam section…", _with_component(
        window, lambda c: add_beam_section(window, c)),
        "A cross-section for a line body (a frame)")  # fmt: skip
    _add(beams, "Orient a beam section by a pick…", _with_component(
        window, lambda c: orient_from_menu(window, c)),
        "A beam section's first axis along a face's normal or an edge picked in the view",
    )  # fmt: skip
    _add(beams, "Add shell thickness…", _with_component(
        window, lambda c: add_shell_thickness(window, c)),
        "A thickness for a sheet body (a plate or thin wall)")  # fmt: skip
    from puzzle.gui.member_design import edit_design

    _add(
        beams,
        "Member design…",
        _with_component(window, lambda c: edit_design(window, c)),
        "How a frame's members are checked: LRFD or ASD, unbraced lengths, K, deflection",
    )

    menu.addSeparator()
    studies = _sub(menu, "Studies")
    _add(
        studies,
        "New analysis…",
        lambda: menus.new_analysis(window),
        "Mesh recipe, component, material, physics and study for a geometry, in one form",
    )
    _add(studies, "New study…", lambda: menus.new_study(window))
    _add(studies, "Duplicate study…", lambda: _duplicate_study(window),
         "A copy of the study under a new name: steps, settings, sweeps, solver")  # fmt: skip
    from puzzle.gui.sweep_form import sweep_step

    _add(studies, "Add sweep step…", lambda: _with_study(window, sweep_step),
         "Run a study once per value of its parameters: a list, a range, an operator")  # fmt: skip
    _add(studies, "New transfer…", lambda: menus.new_transfer(window),
         "One study's result into another (a temperature into a structural study)")  # fmt: skip
    _add(studies, "New coupled study…", lambda: menus.new_coupled_study(window),
         "Two studies on their own components and meshes solved together, heat crossing "
         "a joint both ways (MOOSE)")  # fmt: skip
    _add(studies, "Solver settings…", lambda: _solver_settings(window),
         "How each solver solves the study: linear solver, tolerances, output")  # fmt: skip
    _add(studies, "Load combinations…", lambda: _combinations(window),
         "A frame's load cases combined by ASCE 7 (LRFD or ASD), each a result")  # fmt: skip
    _add(studies, "Seismic design…", lambda: _seismic(window, "design"),
         "ASCE 7 seismic parameters of a frame study: spectrum, R, C_d, I_e")  # fmt: skip
    _add(studies, "ELF loads…", lambda: _seismic(window, "elf"),
         "ASCE 7's equivalent lateral forces written as story loads (Ex or Ey)")  # fmt: skip
    _add(studies, "New mesh study…", lambda: _mesh_study(window),
         "A mesh convergence check of its own: study, meshes, ratio, target, quantity")  # fmt: skip

    runs = _sub(menu, "Run")
    run = window.actions_by_name["run"]  # the toolbar's too: asks which study if none is selected
    run.triggered.disconnect()
    run.triggered.connect(lambda _=False: _run(window))
    run.setText("Run study")
    runs.addAction(run)
    _add(runs, "Run all", lambda: window.run_studies(None),
         "Every study, one after another; one that fails doesn't stop the rest")  # fmt: skip
    _add(runs, "Run selected…", lambda: menus.run_selected_studies(window),
         "Tick the studies to run, one after another")  # fmt: skip
    _add(runs, "Stop all", window.stop_all, "Stop the running study and the ones waiting")
    _add(runs, "Run on…", lambda: _run_on(window),
         "Here, or a remote host reached by SSH (ADR 0021)")  # fmt: skip
    _add(runs, "Run shoot-out…", lambda: _solver_shootout(window),
         "The study solved by its own solver and others on one mesh, compared")  # fmt: skip


def _export_archive(window) -> None:
    from puzzle.gui.archive_dialog import export_archive

    export_archive(window)


def _open_archive(window) -> None:
    from puzzle.gui.archive_dialog import open_archive

    open_archive(window)


def _hosts(window) -> None:
    from puzzle.gui.hosts_dialog import open_hosts

    open_hosts(window)


def _run_on(window) -> None:
    from puzzle.gui.hosts_dialog import run_on

    study = current_study(window, "Run on")
    if study is not None:
        run_on(window, study)


def _combinations(window) -> None:
    from puzzle.gui.combinations_dialog import edit_combinations

    study = current_study(window, "Load combinations")
    if study is not None:
        edit_combinations(window, study)


def _seismic(window, which: str) -> None:
    from puzzle.gui.seismic_dialog import edit_seismic, write_elf

    study = current_study(window, "Seismic design" if which == "design" else "ELF loads")
    if study is not None:
        (edit_seismic if which == "design" else write_elf)(window, study)


def _with_study(window, action) -> None:
    study = current_study(window)
    if study is not None:
        action(window, study)


def _duplicate_study(window) -> None:
    from puzzle.gui import menus

    study = current_study(window, "Duplicate study")
    if study is not None:
        menus.copy_study(window, study)


def _solver_settings(window) -> None:
    from puzzle.gui.solver_settings import edit_solver_settings

    study = current_study(window, "Solver settings")
    if study is not None:
        edit_solver_settings(window, study)


def _run(window) -> None:
    """The study Run means (`MainWindow.study_to_run`), selected in the tree, run."""
    if window.session is None:
        return
    study = window.study_to_run()
    if study is not None:
        from puzzle.gui.tree import Node

        window.tree.select(Node("object", str(study.id)))
        window.run_selected()


def _fill_physics(window, menu: QMenu) -> None:
    from puzzle.gui import menus
    from puzzle.gui.choices import label
    from puzzle.model.catalog import CATALOG

    menu.clear()
    for kind in CATALOG:
        _add(menu, label(kind), _with_component(
            window, lambda c, k=kind: menus.add_physics(window, c, k)))  # fmt: skip


def _fill_features(window, menu: QMenu) -> None:
    """The selected component's physics, each with its features (none selected: the
    only component's, else a hint)."""
    from puzzle.gui.choices import label

    menu.clear()
    comp = window._component_of(window.tree.current())
    comps = window.session.project.of_type(Component) if window.session else []
    if comp is None and len(comps) == 1:
        comp = comps[0]
    if comp is None:
        hint = menu.addAction("Select a component in the tree first")
        hint.setEnabled(False)
        return
    if not comp.physics:
        hint = menu.addAction(f"{comp.name} has no physics yet: Physics and loads → Add physics")
        hint.setEnabled(False)
        return
    from puzzle.gui.load_form import fill_menu

    if len(comp.physics) == 1:  # UX-15: no physics level when there is one
        fill_menu(window, menu, comp, 0, add=_add)
        return
    for i, ph in enumerate(comp.physics):
        sub = _sub(menu, label(ph.type))
        fill_menu(window, sub, comp, i, add=_add)


def _results(window, menu: QMenu) -> None:
    from puzzle.gui import result_tools as tools

    ribbon = window.results_ribbon
    probes = _sub(menu, "Result tools")
    _add(probes, "Probe", ribbon.probe, "Read a value: double-click the part")
    _add(probes, "Reaction…", lambda: tools.add_reaction(window),
         "The force and moment a support takes")  # fmt: skip
    _add(probes, "Result on a selection…", lambda: tools.add_selection_result(window),
         "Maximum, minimum, average or integral over a selection")  # fmt: skip
    _add(probes, "Path…", lambda: tools.add_path(window), "A result along a straight line")
    _add(
        probes,
        "Linearized stress…",
        lambda: tools.add_linearized(window),
        "Membrane, bending and peak stress through a wall (ASME VIII-2)",
    )
    _add(probes, "Result on a plane…", lambda: tools.add_plane_result(window),
         "A result's maximum, minimum, average or integral over a plane's cut")  # fmt: skip
    _add(probes, "Section force…", lambda: tools.add_section_force(window),
         "The force and moment carried across a plane")  # fmt: skip
    _add(probes, "Member checks", lambda: window.docks.show("members"),
         "A frame's members checked by their code: the governing ratio per member")  # fmt: skip
    _add(probes, "Weld results", lambda: window.docks.show("welds"),
         "Light welds' line forces, AISC 360 J2 and the instantaneous centre")  # fmt: skip
    _add(probes, "Modes and matrices", lambda: window.docks.show("modes"),
         "Each mode's frequency and quality factor; Palace's capacitance matrix")  # fmt: skip
    _add(probes, "Thread results", lambda: window.contacts.show_threads(),
         "Threaded contacts: each thread's share of the load, the wedge")  # fmt: skip
    from puzzle.gui.crack_dialog import show_results as crack_results

    _add(probes, "Crack results…", lambda: crack_results(window),
         "G and K_I, K_II, K_III along each crack's front (ADR 0111)")  # fmt: skip
    view = _sub(menu, "View")
    _add(view, "Section cut", ribbon.cut, "Cut the model by a plane to see inside")
    _add(view, "Animate", ribbon.animate, "Play the deformation, or the steps")
    _add(view, "Plots", ribbon.plots, "Result tools against time, steps or distance")
    _add(view, "Legend…", window.edit_legend, "The colour bar: its range, colours, size and place")
    _add(view, "Solver output…", lambda: _solver_output(window),
         "The run's whole solver logs: search, errors and warnings coloured")  # fmt: skip
    derived = _sub(menu, "Combinations and fatigue")
    _add(derived, "New combination…", lambda: window.new_derived("linear"),
         "Load cases added, enveloped or ranged")  # fmt: skip
    _add(derived, "New equation…", lambda: window.new_derived("equation"),
         "A result computed from others by a formula")  # fmt: skip
    _add(derived, "New fatigue tool…", lambda: window.new_derived("fatigue"),
         "Life, damage and safety factor from a duty")  # fmt: skip
    _add(derived, "Compare sweep points…", lambda: _compare(window),
         "A swept study's points side by side")  # fmt: skip
    from puzzle.gui import operators

    ops = _sub(menu, "Operators")
    sub = _sub(ops, "New operator")  # ADR 0062, by group in the order work flows (0064)
    groups = {}
    for t in operators.ordered():
        if t.group not in groups:
            groups[t.group] = _sub(sub, t.group)
        _add(groups[t.group], t.label, lambda k=t.key: operators.new_operator(window, k),
             t.help)  # fmt: skip
    _add(ops, "Find an operator…", lambda: window.open_operator_palette(),
         "Search the operators by name (Tab in the schematic)")  # fmt: skip
    from puzzle.gui.optimisation_panel import new_optimisation

    design = _sub(menu, "Optimise and check the mesh")
    _add(design, "New optimisation…", lambda: new_optimisation(window),
         "Run a study once per point of a plan: design of experiments, the best point")  # fmt: skip
    _add(design, "Check mesh convergence…", lambda: _convergence(window),
         "The study on finer and finer meshes: is the mesh fine enough?")  # fmt: skip
    _add(design, "Adapt the mesh…", lambda: _adapt(window),
         "Mesh again where the error is, pass after pass, until it is at a target")  # fmt: skip
    _add(design, "Add a skin-depth refinement", lambda: _skin(window),
         "Finer elements near each conductor's surface, for its skin depth")  # fmt: skip
    _add(design, "Size the mesh for the wavelength", lambda: _wavelength(window),
         "Elements small enough for each body's wavelength at the top frequency")  # fmt: skip
    out = _sub(menu, "Export")
    _add(out, "Open in ParaView", lambda: _paraview(window),
         "The result as shown, in ParaView: colours, range, deformation, cut, camera")  # fmt: skip
    _add(out, "Export…", lambda: _export(window),
         "Results for other software: ParaView, point clouds, the deformed shape")  # fmt: skip


def _mesh_study(window) -> None:
    from puzzle.gui import convergence_panel

    study = current_study(window, "New mesh study")
    if study is not None:
        convergence_panel.new_mesh_study(window, str(study.id))


def _solver_shootout(window) -> None:
    from puzzle.gui.solver_shootout import solver_shootout

    solver_shootout(window)


def _mesh_shootout(window) -> None:
    from puzzle.gui.mesh_shootout import mesh_shootout

    study = current_study(window, "Mesh shoot-out")
    if study is not None:
        mesh_shootout(window, str(study.id))


def _who_may_connect(window) -> None:
    """Settings, open on the Agent page and its This project box."""
    from puzzle.gui.settings_dialog import AGENT

    dialog = window.settings_dialog()
    rows = [dialog.groups.item(i).text() for i in range(dialog.groups.count())]
    dialog.groups.setCurrentRow(rows.index(AGENT))
    if window.run_dialog(dialog):
        window.settings_changed()


def _convergence(window) -> None:
    from puzzle.gui import convergence_panel

    study = current_study(window, "Check mesh convergence")
    if study is not None:
        convergence_panel.check(window, str(study.id))


def trust_project(window) -> bool:
    """Trust the open project, after saying what code it holds (ADR 0062)."""
    from puzzle import trust

    project = window.session.project
    if project.trusted:
        window.statusBar().showMessage(f"'{project.name}' is trusted already", 6000)
        return True
    held = trust.holds_code(project)
    what = ("It holds code: " + ", ".join(held) + ". ") if held else ""
    if not window.ask_yes(
        "Trust this project",
        f"{what}Trust '{project.name}' and let its "
        "scripts and equations run? Only if you know where it came from.",
    ):
        return False
    trust.trust(window.session.root)
    project.trusted = True
    window.refresh()
    return True


def _skin(window) -> None:
    from puzzle.gui.advisor_panel import add_skin_refinement

    study = current_study(window, "Add a skin-depth refinement")
    if study is None:
        return
    if add_skin_refinement(window, str(study.id)) is None:
        window.statusBar().showMessage(
            f"{study.name}: every conductor is already fine enough for its skin depth", 8000
        )


def _wavelength(window) -> None:
    from puzzle.gui.advisor_panel import size_for_wavelength

    study = current_study(window, "Size the mesh for the wavelength")
    if study is None:
        return
    if size_for_wavelength(window, str(study.id)) is None:
        window.statusBar().showMessage(
            f"{study.name}: every body is already fine enough for its wavelength (or the "
            "study is no frequency sweep or pulse)",
            8000,
        )


def _adapt(window) -> None:
    from puzzle.gui import convergence_panel

    study = current_study(window, "Adapt the mesh")
    if study is not None:
        convergence_panel.adapt_form(window, str(study.id))


def _compare(window) -> None:
    study = current_study(window, "Compare")
    if study is not None:
        window.open_compare(str(study.id))


def _solver_output(window) -> None:
    from puzzle.gui.text_viewer import solver_output

    solver_output(window)


def _output_window(window) -> None:
    from puzzle.gui.text_viewer import output_window

    output_window(window)


def _paraview(window) -> None:
    from puzzle.gui.paraview_open import open_in_paraview

    open_in_paraview(window)


def _export(window) -> None:
    from puzzle.gui.export_dialog import export_results
    from puzzle.gui.result_tools import current_source

    obj = window._object(window.tree.current())
    source = str(obj.id) if isinstance(obj, Study) else current_source(window)
    export_results(window, source)


def _window(window, menu: QMenu, agent: QAction, messages: QAction) -> None:
    from PySide6.QtGui import QKeySequence

    # Every panel can be closed with its ×; this menu brings each back.
    for dock, text, keys in (
        (window.model_dock, "Model", "Ctrl+1"),
        (window.properties_dock, "Properties", "Ctrl+2"),
        (window.advisor_dock, "Advisor", "Ctrl+3"),
        (window.sections_dock, "Sections", "Ctrl+4"),
        (window.bolts_dock, "Bolts", "Ctrl+5"),
        (window.contacts_dock, "Contacts", "Ctrl+7"),
        (window.versions_dock, "Versions", "Ctrl+8"),
        (window.schematic_dock, "Schematic", "Ctrl+9"),
        (window.optimisation_dock, "Optimisation", "Ctrl+0"),
        (window.convergence_dock, "Convergence", "Ctrl+Shift+0"),
        (window.jobs_dock, "Jobs", "Ctrl+Shift+J"),
        (window.members_dock, "Members", "Ctrl+Shift+K"),
        (window.welds_dock, "Welds", "Ctrl+Shift+L"),
        (window.modes_dock, "Modes and matrices", ""),
    ):
        # Not the dock's own toggle action: Qt renames that with the dock's title
        # (Properties reads "Tool" while a tool is open).
        action = QAction(text, window)
        action.setCheckable(True)
        action.setChecked(not dock.isHidden())
        action.setShortcut(QKeySequence(keys))
        action.setToolTip(f"Show or hide the {text} panel")
        key = next((k for k, d in window.docks.panels.items() if d is dock), None)
        action.toggled.connect(
            lambda on, d=dock, k=key: window.docks.show(k) if on and k else d.setVisible(on)
        )  # back in its tab
        dock.visibilityChanged.connect(lambda _v, a=action, d=dock: a.setChecked(not d.isHidden()))
        window.actions_by_name[text.lower()] = action
        menu.addAction(action)
    menu.addAction(agent)
    menu.addAction(messages)
    solution = QAction("Solution", window)
    solution.setShortcut(QKeySequence("Ctrl+6"))
    solution.setToolTip("A solve's progress and convergence (ADR 0054)")
    solution.triggered.connect(lambda: window.open_solution())
    window.actions_by_name["solution"] = solution
    menu.addAction(solution)
    _add(menu, "Output in a window", lambda: _output_window(window),
         "The Output tab in a window of its own, with search and colours", free=True)  # fmt: skip
    menu.addSeparator()
    # Keyboard paths between the panels (ADR 0045 decision 9): F6 forward, Shift+F6 back.
    _add(menu, "Next panel", lambda: window.focus_panel(1),
         "Move the keyboard focus to the next panel: tree, Properties, view, messages, agent",
         "F6", free=True)  # fmt: skip
    _add(menu, "Previous panel", lambda: window.focus_panel(-1),
         "Move the keyboard focus to the previous panel", "Shift+F6", free=True)  # fmt: skip
    menu.addSeparator()
    _add(menu, "Refresh view", window.refresh_view,
         "Draw the 3D view again from what is selected (F5 in the view)", free=True)  # fmt: skip
    _add(menu, "3D view background…", lambda: window.pick_view_background(),
         "A colour of your own behind the model (Settings > Interface for a gradient)")  # fmt: skip
    layouts = _sub(menu, "Layouts")  # ADR 0045: built-in and the user's own
    layouts.aboutToShow.connect(lambda: _fill_layouts(window, layouts))
    _fill_layouts(window, layouts)
    hide = _sub(menu, "Auto-hide")
    for key, text in (("model", "Model"), ("properties", "Properties"), ("agent", "Agent"),
                      ("advisor", "Advisor"), ("sections", "Sections"),
                      ("bolts", "Bolts")):  # fmt: skip
        action = QAction(text, window)
        action.setCheckable(True)
        action.setToolTip(f"Hide the {text} panel into a bar on its edge; click there to show it")
        action.toggled.connect(lambda on, k=key: window.docks.set_auto_hide(k, on))
        hide.aboutToShow.connect(lambda a=action, k=key: a.setChecked(k in window.docks.auto))
        hide.addAction(action)
        window.actions_by_name[f"auto_hide_{key}"] = action
    _add(menu, "Dock all panels", window.docks.dock_all,
         "Bring every floating panel back into the window", free=True)  # fmt: skip
    _add(menu, "Reset layout", window.reset_layout, free=True)


def _fill_layouts(window, menu: QMenu) -> None:
    """Window → Layouts: each layout, then save and delete."""
    from puzzle.gui.quick_form import Ask

    menu.clear()
    names = window.docks.names()
    for name, key in names:
        _add(menu, name, lambda k=key: window.docks.apply(k), free=True)
    menu.addSeparator()

    def save() -> None:
        got = window.ask_form("Save layout", [Ask("name", "Name", kind="text",
                                                   default="My layout")],
                              check=lambda v: None if v.get("name", "").strip()
                              else "Give it a name")  # fmt: skip
        if got is not None:
            window.docks.save(got["name"].strip())
            window.statusBar().showMessage(f"Layout '{got['name'].strip()}' saved", 5000)

    def delete() -> None:
        own = [(n, k) for n, k in window.docks.names() if k.startswith("user:")]
        got = window.ask_form("Delete a layout", [Ask("key", "Layout", choices=own)])
        if got is not None:
            window.docks.delete(got["key"])

    _add(menu, "Save current layout…", save, free=True)
    if any(k.startswith("user:") for _, k in names):
        _add(menu, "Delete a layout…", delete, free=True)


def _help(window, menu: QMenu) -> None:
    from puzzle.gui.help_viewer import show_help

    # ADR 0083: the manual; F1 opens it at what has focus (help_viewer.install)
    contents = _add(
        menu,
        "Help",
        lambda: show_help(window),
        free=True,
        tip="The manual: guides, reference, theory; F1 opens it at what has focus",
    )
    contents.setShortcut(QKeySequence(Qt.Key.Key_F1))
    contents.setShortcutContext(Qt.ShortcutContext.WidgetShortcut)  # F1 itself: install()
    window.actions_by_name["help"] = contents
    _add(menu, "Getting started", lambda: _getting_started(window), free=True)
    advisor = window.actions_by_name.get("advisor")
    if advisor is not None:
        menu.addAction(advisor)  # also in Window: what to do next (ADR 0040)
    _add(menu, "Keyboard shortcuts", lambda: _shortcuts(window), free=True)
    _add(
        menu,
        "Element library",
        lambda: _element_library(window),
        free=True,
        tip="Every solver's elements, grouped, and the ones Puzzle writes (ADR 0082)",
    )
    menu.addSeparator()  # UX-34: the maintainers' things, apart from the user's
    _add(menu, "Log", lambda: _log(window), free=True,
         tip="What Puzzle itself did: slow steps, errors, for a bug report")  # fmt: skip
    _add(menu, "Design decisions (ADRs)", lambda: _open_docs(window), free=True,
         tip="Why Puzzle works as it does: its design records, for developers")  # fmt: skip
    _add(menu, "Licences", lambda: _licences(window), free=True,
         tip="Every package Puzzle carries and its licence; where the source is")  # fmt: skip
    menu.addSeparator()
    about = _add(menu, "About Puzzle", lambda: _about(window), free=True)
    about.setMenuRole(QAction.MenuRole.AboutRole)  # macOS: the application menu


def _licences(window) -> None:
    from puzzle.gui.licences_dialog import show_licences

    show_licences(window)


def _element_library(window) -> None:
    from puzzle.gui.element_library import show_library

    show_library(window)


def _log(window) -> None:
    from puzzle.gui import log_viewer

    window._log_viewer = log_viewer.show(window)  # kept, or it is collected at once


def _getting_started(window) -> None:
    from puzzle.gui.help_viewer import START, show_help

    show_help(window, f"page:{START}")


def shortcut_rows(window) -> list[tuple[str, str]]:
    """(menu path, keys) for every menu action with a shortcut."""
    out, seen = [], set()

    def walk(menu: QMenu, path: str) -> None:
        for action in menu.actions():
            if action.menu() is not None:
                walk(action.menu(), f"{path} → {action.text()}")
            elif not action.shortcut().isEmpty() and id(action) not in seen:
                seen.add(id(action))  # an action in two menus (Advisor) is listed once
                keys = action.shortcut().toString(QKeySequence.SequenceFormat.NativeText)
                out.append((f"{path} → {action.text()}".replace("&", ""), keys))

    for action in window.menuBar().actions():
        if action.menu() is not None:
            walk(action.menu(), action.text().replace("&", ""))
    return out


def _shortcuts(window) -> None:
    rows = "".join(f"<tr><td>{p}</td><td><b>{k}</b></td></tr>" for p, k in shortcut_rows(window))
    QMessageBox.information(window, "Keyboard shortcuts", f"<table>{rows}</table>")


def _open_docs(window) -> None:
    from pathlib import Path

    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QDesktopServices

    local = Path(__file__).parents[3] / "docs" / "adr" / "README.md"
    url = (
        QUrl.fromLocalFile(str(local)) if local.exists() else QUrl(f"{HELP_URL}/tree/main/docs/adr")
    )
    QDesktopServices.openUrl(url)


def _about(window) -> None:
    from importlib.metadata import PackageNotFoundError, version

    try:
        v = version("puzzle")
    except PackageNotFoundError:
        v = "development"
    QMessageBox.about(
        window,
        "About Puzzle",
        f"<b>Puzzle</b> {v}<br>A finite element and CFD pre- and post-processor: one model, "
        "run on CalculiX, Elmer, Code_Aster, FEniCSx, Code_Saturne and OpenFOAM.<br><br>"
        "Free software under the GNU General Public License, version 3 or later.",
    )
