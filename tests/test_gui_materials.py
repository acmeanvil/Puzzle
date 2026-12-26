"""The material builder in the GUI (ADR 0020): browse, make, vary and check materials."""

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication  # noqa: E402

from puzzle.gui.material_builder import MaterialBuilder  # noqa: E402
from puzzle.materials import library_keys, library_material  # noqa: E402
from puzzle.materials.store import LibraryStore  # noqa: E402

# Values typed in MPa and mm (Settings > Units: engineering).
pytestmark = pytest.mark.usefixtures("engineering_units")


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def choose(builder, key):
    """Select a library material by key, wherever the grouped tree files it."""
    stack = [builder.tree.invisibleRootItem()]
    while stack:
        item = stack.pop()
        if item.data(0, 256) == key:
            builder.tree.setCurrentItem(item)
            return
        stack += [item.child(i) for i in range(item.childCount())]
    raise LookupError(key)


def report(builder):
    t = builder.editor.report
    return {
        (t.item(r, 0).text(), t.item(r, 1).text()): t.item(r, 2).text() for r in range(t.rowCount())
    }


def test_a_library_material_shows_in_display_units_with_its_completeness(app):
    b = MaterialBuilder()
    choose(b, "structural_steel")
    e = b.editor
    assert (
        e.values["youngs_modulus"].text() == "210000" and e.units["youngs_modulus"].text() == "MPa"
    )
    assert e.table_buttons["youngs_modulus"].text().startswith("Table (")
    rows = report(b)
    assert rows[("CalculiX", "Static structural")] == "Complete"
    assert rows[("Code_Saturne", "Steady flow")] == "Needs dynamic viscosity"


def test_make_a_plastic_material_with_a_table_and_a_variant(app):
    b = MaterialBuilder()
    b.new()
    e = b.editor
    e.name.setText("Bilinear steel")
    e.values["youngs_modulus"].setText("200000")
    e.values["poissons_ratio"].setText("0.3")
    assert report(b)[("CalculiX", "Modal")] == "Needs density"
    e.values["density"].setText("7850")
    # A conductivity table typed in °C; stored in kelvin.
    e.ask_table = lambda *a: [(20.0, 50.0), (400.0, 40.0)]
    e.edit_table("thermal_conductivity")
    assert e.table_buttons["thermal_conductivity"].text() == "Table (2)…"
    # A hardening curve in MPa: yield at 250, then 300 at 10 % plastic strain.
    e.ask_table = lambda *a: [(0.0, 250.0), (0.1, 300.0)]
    e.edit_curve()
    assert e.model_on["plasticity"].isChecked()
    assert "Yield 250 MPa" in e.curve_list.text()
    rows = report(b)
    assert rows[("CalculiX", "Static structural")] == "Complete"  # it writes plasticity
    assert rows[("Elmer", "Static structural")] == "Refuses plasticity (isotropic hardening)"
    # ADR 0091 item 3: saved only with a group, one of the library's or a new one.
    assert b.save() is None and "Group" in b.status.text()
    assert e.group.findText("Carbon Steel") >= 0 and e.group.isEditable()
    e.group.setCurrentText("Carbon Steel")
    key = b.save()
    assert key == "bilinear_steel" and key in library_keys()
    m = library_material(key)
    assert m.info["group"] == "Carbon Steel" and m.info["type"] == "Metal"
    assert m.models.plasticity.curves[0].points == [(0.0, 250e6), (0.1, 300e6)]
    assert m.tables["thermal_conductivity"].curve()[0] == pytest.approx((293.15, 50.0))

    # A variant: only its hardening differs, and only that is stored for it.
    b.new_variant()
    e.name.setText("Bilinear steel, hardened")
    e.ask_table = lambda *a: [(0.0, 400.0), (0.05, 450.0)]
    e.edit_curve()
    vkey = b.save()
    stored = LibraryStore().entries()[vkey]
    assert stored["parent"] == "bilinear_steel"
    assert set(stored) <= {"name", "parent", "models", "modified"}  # its family's group
    assert library_material(vkey).info["group"] == "Carbon Steel"
    v = library_material(vkey)
    assert v.properties["youngs_modulus"].to_si() == pytest.approx(200e9)  # inherited
    assert v.models.plasticity.curves[0].points[0] == (0.0, 400e6)


def test_a_rubber_shows_its_own_strain_energy_constants(app):
    """ADR 0111: each model's constants only, typed in MPa; the others stored as 0."""
    b = MaterialBuilder()
    b.new()
    e = b.editor
    e.name.setText("Treloar rubber")
    e.model_on["hyperelasticity"].setChecked(True)
    e.hyper_kind.setCurrentIndex(e.hyper_kind.findData("ogden"))
    rows = e.hyper_form
    shown = {n for n, line in e.fields["hyperelasticity"].items() if rows.isRowVisible(line)}
    assert shown == {"mu1", "alpha1", "mu2", "alpha2", "mu3", "alpha3", "d1"}
    e.fields["hyperelasticity"]["c10"].setText("5")  # hidden: not Ogden's, left out
    e.fields["hyperelasticity"]["mu1"].setText("0.63")
    e.fields["hyperelasticity"]["alpha1"].setText("1.3")
    e.fields["hyperelasticity"]["d1"].setText("1e-9")
    h = e.material().models.hyperelasticity
    assert (h.model, h.mu1, h.alpha1, h.c10) == ("ogden", pytest.approx(0.63e6), 1.3, 0.0)
    assert h.shear_modulus() == pytest.approx(0.63e6)
    e.hyper_kind.setCurrentIndex(e.hyper_kind.findData("arruda_boyce"))
    e.fields["hyperelasticity"]["mu"].setText("0.8")
    e.fields["hyperelasticity"]["lambda_m"].setText("1")
    with pytest.raises(ValueError, match="lambda_m > 1"):
        e.material()


def test_constants_fitted_to_test_data_fill_the_rubber(app):
    """ADR 0111: Fit to test data… fits the pasted tests, draws them, and its constants
    go into the fields, kept exact behind the digits shown."""
    from puzzle.gui.hyperelastic_fit import HyperelasticFit
    from puzzle.materials import hyperfit
    from puzzle.model.schema import Hyperelasticity

    rubber = Hyperelasticity(model="mooney_rivlin", c10=0.3e6, c01=0.05e6)
    dialog = HyperelasticFit("mooney_rivlin")
    for mode, stretches in (("uniaxial", [1.2, 1.5, 2.0, 3.0]), ("planar", [1.2, 1.6, 2.2])):
        stress = hyperfit.nominal_stress(rubber, mode, stretches) / 1e6
        dialog.tests[mode].setPlainText(
            "strain, stress [MPa]\n" + "\n".join(f"{s - 1:.17g}, {p:.17g}" for s, p in
                                                 zip(stretches, stress, strict=True)))  # fmt: skip
    assert not dialog.ok.isEnabled()
    fitted = dialog.fit()
    assert fitted is not None, dialog.message.text()
    assert fitted.material.c01 == pytest.approx(0.05e6, rel=1e-9)
    assert dialog.ok.isEnabled() and len(dialog.plot.series) == 4
    assert "R² 1.00000" in dialog.report.text()
    dialog._accept()
    b = MaterialBuilder()
    b.new()
    e = b.editor
    e.ask_fit = lambda model: (dialog.result, dialog.note())
    e.fit_constants()
    assert e.model_on["hyperelasticity"].isChecked()
    assert e.hyper_kind.currentData() == "mooney_rivlin"
    h = e.material().models.hyperelasticity
    assert (h.c10, h.c01) == (fitted.material.c10, fitted.material.c01)  # exact
    assert "fitted to test data" in e.sources.toPlainText()
    dialog.tests["uniaxial"].setPlainText("")
    dialog.tests["planar"].setPlainText("")
    assert dialog.fit() is None and "at least one test" in dialog.message.text()
    dialog.deleteLater()


def test_editing_a_shipped_material_saves_your_copy(app):
    b = MaterialBuilder()
    choose(b, "structural_steel")
    b.editor.values["youngs_modulus"].setText("205000")
    assert b.save() == "structural_steel"
    assert library_material("structural_steel").properties["youngs_modulus"].to_si() == 205e9
    assert "(mine)" in b.tree.currentItem().text(0)
    b.remove()
    assert library_material("structural_steel").properties["youngs_modulus"].to_si() == 210e9
    b.undo()
    assert library_material("structural_steel").properties["youngs_modulus"].to_si() == 205e9


def test_mistakes_are_said_in_words(app):
    b = MaterialBuilder()
    b.new()
    b.editor.values["density"].setText("heavy")
    assert "Density: 'heavy' is not a number" in b.status.text()
    assert b.save() is None
    b.editor.values["density"].setText("7850")
    b.editor.model_on["plasticity"].setChecked(True)
    assert b.save() is None and "hardening curve" in b.status.text()


def test_add_a_built_material_to_the_project(app, tmp_path):
    from puzzle.gui.window import MainWindow
    from puzzle.model.schema import Material

    w = MainWindow()
    try:
        w.new_project(tmp_path / "p", "P")
        b = MaterialBuilder(w)
        choose(b, "copper")
        b.add_to_project()
        (m,) = w.session.project.of_type(Material)
        assert m.name == "Copper" and m.properties["thermal_conductivity"].value > 300
        assert w.session.history(limit=1)[0]["command"]["command"] == "create"  # one command
    finally:
        w.close()


def test_the_library_is_grouped_by_type_group_and_alloy(app):
    """Headings to open (type, group, ...), with counts; a search opens what matches."""
    from puzzle.gui.material_builder import MaterialPicker

    p = MaterialPicker()
    tops = [p.tree.topLevelItem(i).text(0) for i in range(p.tree.topLevelItemCount())]
    assert tops[0].startswith("Metal  (") and any(t.startswith("Fluid") for t in tops)
    metal = p.tree.topLevelItem(0)
    assert metal.isExpanded() and not metal.child(0).isExpanded()
    groups = [metal.child(i).text(0) for i in range(metal.childCount())]
    assert any(g.startswith("Aluminum  (") for g in groups)
    p.search.setText("PTFE")
    hits = []
    stack = [p.tree.invisibleRootItem()]
    while stack:
        item = stack.pop()
        if item.data(0, 256):
            hits.append(item)
        stack += [item.child(i) for i in range(item.childCount())]
    assert [h.data(0, 256) for h in hits] == ["ptfe"] and hits[0].parent().isExpanded()
    p.tree.setCurrentItem(hits[0])
    p._accept()
    assert p.key == "ptfe"


def test_the_curve_builder_makes_a_hardening_table(app):
    """Ramberg-Osgood from E, yield and n (MPa in the dialog), used as the material's
    hardening curve; the ASME model refuses a class it doesn't fit."""
    from puzzle.gui.material_builder import CurveBuilder

    d = CurveBuilder(200e9, 250e6, 400e6)
    assert d.fields["modulus"].text() == "200000" and d.fields["yield"].text() == "250"
    d.fields["n"].setText("8")
    assert d.error.text() == "" and "n = 8" in d.info.text()
    table = d.result.table
    assert table[0][0] == 0 and table[0][1] > 250e6  # engineering yield read as true
    d.model.setCurrentIndex(d.model.findData("asme_3d"))
    d.asme_class.setCurrentIndex(d.asme_class.findData("ALUMINUM"))
    d.fields["yield"].setText("399")
    assert "below" in d.error.text() and d.result is None

    b = MaterialBuilder()
    choose(b, "structural_steel")
    b.editor.values["yield_strength"].setText("250")
    b.editor.values["tensile_strength"].setText("400")
    seen = {}

    def ask(modulus, yield_strength, ultimate):
        seen["args"] = (modulus, yield_strength, ultimate)
        c = CurveBuilder(modulus, yield_strength, ultimate)
        c.fields["n"].setText("8")
        return c.result

    b.editor.ask_curve = ask
    b.editor.build_curve()
    assert seen["args"] == (pytest.approx(210e9), pytest.approx(250e6), pytest.approx(400e6))
    assert b.editor.model_on["plasticity"].isChecked()
    assert "Ramberg-Osgood, n = 8" in b.editor.sources.toPlainText()
    m = b.editor.material()
    assert m.models.plasticity.curves[0].points[0][0] == 0.0


def test_fatigue_tab_holds_sn_curves_and_strain_life(app):
    """An S-N curve typed in MPa and a Langer model; saved and read back; Completeness
    says which life models the fatigue tool can use."""
    b = MaterialBuilder()
    choose(b, "astm_a992")  # a steel that ships with no fatigue data
    e = b.editor
    e.ask_table = lambda *a: [(1e6, 200.0), (1e3, 400.0)]  # any order; sorted by cycles
    e.new_sn_curve()
    e.sn_fields["name"].setText("R=-1 polished")
    e._keep_sn()
    assert e.sn_pick.currentText() == "R=-1 polished  (2 points)"
    assert e.sn_plot.log and len(e.sn_plot.points) == 2
    assert report(b)[("Fatigue tool", "Strain life")] == "Needs a strain-life model (Fatigue tab)"
    e.sl_model.setCurrentIndex(e.sl_model.findData("langer"))
    for key, value in (("langer_a", "6.891"), ("langer_b", "1.920"), ("langer_c", "0.112")):
        e.sl_fields[key].setText(value)
    assert e.sl_fields["fatigue_strength"].isHidden() and not e.sl_fields["langer_a"].isHidden()
    assert len(e.sl_plot.points) > 10
    rows = report(b)
    assert rows[("Fatigue tool", "Strain life")] == "Complete"
    assert rows[("Fatigue tool", "Measured S-N curve")] == "Complete"
    key = b.save()
    m = library_material(key)
    (curve,) = m.fatigue.sn_curves
    assert curve.name == "R=-1 polished" and curve.points == [(1e3, 400e6), (1e6, 200e6)]
    assert m.fatigue.strain_life.langer_b == pytest.approx(1.92)
    choose(b, key)
    assert b.editor.sn_pick.count() == 1 and b.editor.sl_fields["langer_a"].text() == "6.891"
    e.ask_table = lambda *a: [(1e3, 400.0)]
    e.edit_sn_points()
    assert b.save() is None and "two points or more" in b.status.text()


def _menu_item(window, text):
    for top in window.menuBar().actions():
        top.menu().aboutToShow.emit()
        for a in top.menu().actions():
            if a.text() == text:
                return a
    raise LookupError(text)


def test_the_materials_menu_exports_and_imports_a_library(app, tmp_path):
    from pathlib import Path

    from forms import fill

    from puzzle.gui.window import MainWindow

    LibraryStore().save("my_steel", {"name": "My steel", "parent": "structural_steel",
                                     "properties": {"density": {"value": 7800,
                                                                "unit": "kg/m^3"}}})  # fmt: skip
    w = MainWindow()  # no project: the library is the user's
    out = tmp_path / "mine.json"
    w.ask_save_path = lambda *a: str(out)
    fill(w, scope="yours")
    _menu_item(w, "Export material library…").trigger()
    # The variant's family goes with it.
    assert {"my_steel", "structural_steel"} <= set(__import__("json").loads(
        out.read_text(encoding="utf-8"))["materials"])  # fmt: skip

    LibraryStore().remove("my_steel")
    assert "my_steel" not in library_keys()
    w.ask_open_path = lambda *a: str(out)
    fill(w, target="yours", conflicts="keep")
    _menu_item(w, "Import material library…").trigger()
    assert "my_steel" in library_keys() and "1 added" in w.statusBar().currentMessage()
    assert Path(out).is_file()
    w.close()


def test_the_builder_removes_library_materials_and_finds_duplicates(app):
    b = MaterialBuilder()
    b.confirm = lambda text: True
    choose(b, "copper")
    for key in ("copper", "ptfe"):  # two picked in the tree
        stack = [b.tree.invisibleRootItem()]
        while stack:
            item = stack.pop()
            if item.data(0, 256) == key:
                item.setSelected(True)
            stack += [item.child(i) for i in range(item.childCount())]
    assert b.remove_from_library() == ["copper", "ptfe"]
    assert "copper" not in library_keys() and "Removed 2" in b.status.text()
    b.undo()
    assert "copper" in library_keys() and "ptfe" in library_keys()

    # The generic fasteners include grades with the same minimum properties.
    from puzzle.gui.material_builder import Duplicates

    d = Duplicates(b)
    groups = d.tree.topLevelItemCount()
    assert groups >= 1 and d.ticked() == []
    d.tick(["sae_j429_grade_5"])
    b.duplicates_dialog = lambda: type("D", (), {"exec": lambda s: True,
                                                 "ticked": lambda s: d.ticked()})()  # fmt: skip
    b.find_duplicates()
    assert "sae_j429_grade_5" not in library_keys()


def test_a_new_group_is_typed_and_an_unedited_material_keeps_its_info(app):
    """ADR 0091 item 3: a group typed that the library hasn't is kept, its type Other
    unless its name says; a material loaded and given back unedited keeps its info as it
    was, so a project material's hash never moves for being looked at."""
    from puzzle.model.schema import Material

    b = MaterialBuilder()
    e = b.editor
    m = Material(name="Old", info={"source": "a datasheet", "type": "Metal"})
    b._load(m)
    assert e.group.currentText() == "" and e.material().info == m.info
    choose(b, "copper")
    assert e.group.currentText() == "Copper"
    assert e.material().info == library_material("copper").info
    e.group.setCurrentText("Oxygen-free copper")
    assert e.material().info["group"] == "Oxygen-free copper"
    assert e.material().info["type"] == "Metal"  # the name says copper
    e.group.setCurrentText("Mystery things")
    assert e.material().info["type"] == "Other"


def test_set_group_files_a_project_material_in_one_form(app, tmp_path):
    import shutil
    from pathlib import Path

    from forms import fill

    from puzzle.gui import menus
    from puzzle.gui.window import MainWindow
    from puzzle.model.schema import Material

    root = tmp_path / "c"
    shutil.copytree(
        Path(__file__).parents[1] / "examples" / "cantilever",
        root,
        ignore=shutil.ignore_patterns("results*", ".puzzle", "history.jsonl"),
    )
    w = MainWindow(root)
    try:
        (steel,) = w.session.project.of_type(Material)
        fill(w, group=menus.NEW_GROUP, new="Weathering Steel")
        menus.set_material_group(w, steel)
        (steel,) = w.session.project.of_type(Material)
        assert steel.info["group"] == "Weathering Steel" and steel.info["type"] == "Metal"
        assert steel.info["source"]  # the rest of its info kept
        w.session.undo()
        (steel,) = w.session.project.of_type(Material)
        assert steel.info["group"] == "Carbon Steel"
        assert _menu_item(w, "Set group…") is not None  # the menu bar has it too
        from puzzle.commands import EditOp
        from puzzle.commands.model import Edit

        # a name that says no kind: nothing chosen, so OK alone files nothing; from the
        # menu bar with nothing selected, the project's one material is the one
        w.session.submit(Edit(object=str(steel.id), ops=[
            EditOp(op="set", path="name", value="Plate stock"),
            EditOp(op="set", path="info", value={})]))  # fmt: skip
        fill(w)
        assert menus.set_material_group(w) is None
        assert "material" not in w.last_form.asks  # one material: no need to ask
        (steel,) = w.session.project.of_type(Material)
        assert "group" not in steel.info
        fill(w, group="Stainless Steel")
        menus.set_material_group(w)
        (steel,) = w.session.project.of_type(Material)
        assert steel.info["group"] == "Stainless Steel"
    finally:
        w.close()
