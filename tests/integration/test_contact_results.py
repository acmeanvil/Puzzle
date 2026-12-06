"""Contact results (ADR 0056) against closed-form answers, on CalculiX and Code_Aster
(and the stack on MOOSE, ADR 0111).

The frictionless stack of test_contact.py (a 10 mm aluminium cube pressed by 20 MPa on
a steel one, meshed apart): the interface carries p A = 2000 N, all of it in contact
and sliding (a closed frictionless contact slides). CalculiX's contact pressure is
20 MPa at every slave node; Code_Aster's, recovered from its nodal forces, is its own
Lagrange multiplier (LAGS_C) and averages 20 MPa.

The sliding block (cap pressed 1 um and dragged 10 um on the base, μ = 0.3): every
closed node slides, and the frictional force is μ times the normal one."""

import numpy as np
import pytest
from solvers import over
from test_contact import PRESSURE, SIDE, _stack

from puzzle.model import Contact, Feature, Quantity
from puzzle.post.contact import contact_results
from puzzle.solve import run_study


def _run(tmp_path, solver, contact, features=None, **kwargs):
    project, study = _stack(tmp_path, solver, contact, features, **kwargs)
    run = run_study(project, study.id, tmp_path, tmp_path / "run", timeout_s=900)
    comp = project.objects[study.component]
    return run, comp


@over("calculix", "code_aster", "moose")
def test_contact_pressure_through_a_stack(tmp_path, solver):
    _stack_carries_pa(tmp_path, solver)


@pytest.mark.parametrize("elements", ["tet4", "hex8", "hex20", "hex27"])
@over("moose")
def test_moose_carries_the_stack_on_each_element(tmp_path, solver, elements):
    """ADR 0111: MOOSE's mortar contact on first-order faces (dual multipliers) and
    second-order bricks (standard ones); tet10 is the test above's mesh. Measured: the
    force −0.006 % on each, nodes within 0.2 % (tet4, hex8) and 0.7 % (hex20, hex27)."""

    def recipe(project):
        from puzzle.model import MeshRecipe

        mesh = next(o for o in project.objects.values() if isinstance(o, MeshRecipe))
        mesh.element_order = 1 if elements in ("tet4", "hex8") else 2
        mesh.element_shape = "tetrahedra" if elements == "tet4" else "hexahedra"
        mesh.hexahedron_nodes = 27 if elements == "hex27" else 20

    _stack_carries_pa(tmp_path, solver, recipe)


def _stack_carries_pa(tmp_path, solver, recipe=None):
    contact = Contact(name="Interface", type="frictionless", source="Cap/Bottom",
                      target="Base/Top")  # fmt: skip
    project, study = _stack(tmp_path, solver, contact)
    if recipe is not None:
        recipe(project)
    run = run_study(project, study.id, tmp_path, tmp_path / "run", timeout_s=900)
    comp = project.objects[study.component]
    step = run.results.steps[-1]
    p = step.fields["contact_pressure"]
    assert set(p.ids) == set(run.mesh.groups["Cap/Bottom"].node_ids)
    [r] = contact_results(step, comp, run.mesh)
    print(f"{solver}: force {r.normal_force:.6g} N, pressure {p.values.min():.4g}.."
          f"{p.values.max():.4g} Pa, area share {r.area_share:.4f}")  # fmt: skip
    assert r.normal_force == pytest.approx(PRESSURE * SIDE**2, rel=1e-3)
    assert r.area_share == pytest.approx(1.0) and r.tangential_force == pytest.approx(0.0)
    assert set(step.fields["contact_status"].values[:, 0]) == {1.0}  # sliding
    if solver == "calculix":
        assert np.abs(p.values[:, 0] / PRESSURE - 1).max() < 1e-3
    elif solver == "moose":  # its multiplier, node to node (tet10 0.9981..1.0051)
        assert np.abs(p.values[:, 0] / PRESSURE - 1).max() < 0.01
    else:  # its multiplier: the pressure itself, compression negative
        from puzzle.adapters.code_aster.tables import read_table

        rows = [x for x in read_table(next((tmp_path / "run").glob("**/displacement.csv")))
                if x.get("LAGS_C", "-") not in ("-", "") and float(x["INST"]) == 1.0]  # fmt: skip
        lags = {int(x["NOEUD"]): -float(x["LAGS_C"]) for x in rows}
        ours = dict(zip(p.ids.tolist(), p.values[:, 0], strict=True))
        assert all(ours[n] == pytest.approx(v, rel=1e-6) for n, v in lags.items())
        # the plain mean over nodes follows the mesh (the force above is the
        # integral): +1.11 % on Linux's native Code_Aster, within 1 % in the image
        assert np.mean(p.values) == pytest.approx(PRESSURE, rel=0.02)


@over("calculix", "code_aster", "moose")
def test_a_sliding_block_slides_everywhere(tmp_path, solver):
    mu = 0.3
    zero = Quantity(value=0, unit="m")
    features = [
        Feature(type="fixed", selection="Base/Bottom"),
        Feature(type="displacement", selection="Base/SymY", values={"y": zero}),
        Feature(type="displacement", selection="Cap/Top", values={
            "x": Quantity(value=10, unit="um"), "y": zero, "z": Quantity(value=-1, unit="um")}),
    ]  # fmt: skip
    contact = Contact(name="Interface", type="frictional", friction=mu, source="Cap/Bottom",
                      target="Base/Top")  # fmt: skip
    order, overhang = {"code_aster": (1, 0.002), "moose": (1, 0.0)}.get(solver, (2, 0.0))
    run, comp = _run(tmp_path, solver, contact, features, overhang=overhang, order=order)
    step = run.results.steps[-1]
    [r] = contact_results(step, comp, run.mesh)
    status = step.fields["contact_status"].values[:, 0]
    print(f"{solver}: normal {r.normal_force:.4g} N, frictional {r.tangential_force:.4g} N, "
          f"sticking {r.sticking_share:.3f}, sliding up to {r.max_sliding:.3g} m")  # fmt: skip
    assert r.normal_force > 50
    assert r.tangential_force / r.normal_force == pytest.approx(mu, rel=0.02)
    assert r.sticking_share < 0.02 and (status[status > 0] == 1).mean() > 0.95
    assert r.max_sliding == pytest.approx(10e-6, rel=0.2)


@over("moose")
def test_a_pressed_block_sticks(tmp_path, solver):
    """Friction well above what the drag needs (mu 2, pressed 1 um and dragged 0.3 um):
    no node slips, so the cap carries what a bonded interface carries (CalculiX's tie on
    the same mesh), and every closed node sticks. Measured 2026-12-06 on tet4: 28.41 N
    along and −556.0 N normal against the tie's 28.39 and −555.2, all of it sticking."""
    from puzzle.results.query import total

    zero = Quantity(value=0, unit="m")
    features = [
        Feature(type="fixed", selection="Base/Bottom"),
        Feature(type="displacement", selection="Base/SymY", values={"y": zero}),
        Feature(type="displacement", selection="Cap/Top", values={
            "x": Quantity(value=0.3, unit="um"), "y": zero, "z": Quantity(value=-1, unit="um")}),
    ]  # fmt: skip
    stuck = Contact(name="Interface", type="frictional", friction=2.0, source="Cap/Bottom",
                    target="Base/Top")  # fmt: skip
    (tmp_path / "stuck").mkdir()
    run, comp = _run(tmp_path / "stuck", solver, stuck, features, order=1)
    [r] = contact_results(run.results.steps[-1], comp, run.mesh)
    fx, _, fz = total(run.results, run.mesh, "reaction_force", "Cap/Top")["total"]
    bonded = Contact(name="Interface", type="bonded", meshing="nonconformal",
                     source="Cap/Bottom", target="Base/Top")  # fmt: skip
    (tmp_path / "bonded").mkdir()
    tied, _ = _run(tmp_path / "bonded", "calculix", bonded, features, order=1)
    bx, _, bz = total(tied.results, tied.mesh, "reaction_force", "Cap/Top")["total"]
    print(
        f"{solver}: {fx:.4g}/{fz:.4g} N, CalculiX's tie {bx:.4g}/{bz:.4g} N; sticking "
        f"{r.sticking_share:.3f}, shear/normal {r.tangential_force / r.normal_force:.3f}"
    )
    assert fx == pytest.approx(bx, rel=0.02) and fz == pytest.approx(bz, rel=0.02)
    assert abs(fx) > 0.02 * abs(fz)  # really dragged
    assert r.sticking_share > 0.95


def test_moose_refuses_a_held_frictional_source(tmp_path):
    """The stack's cap held on its symmetry planes, its bottom the frictional contact's
    source: MOOSE's Newton went singular there, so the writer refuses it before solving."""
    from puzzle.errors import PuzzleError

    contact = Contact(name="Interface", type="frictional", friction=0.3, source="Cap/Bottom",
                      target="Base/Top")  # fmt: skip
    project, study = _stack(tmp_path, "moose", contact, order=1)
    with pytest.raises(PuzzleError, match="can't hold a node") as caught:
        run_study(project, study.id, tmp_path, tmp_path / "run", timeout_s=60)
    assert caught.value.code == "unsupported"


@over("calculix")
def test_the_contact_tools_results_tab(tmp_path, solver, si_units):
    """The Results tab lists the stack's contact with its force, and shows the pressure
    on the source face (20 MPa)."""
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    from puzzle.gui.window import MainWindow
    from puzzle.project import save_project
    from puzzle.project.layout import RESULTS_DIR
    from puzzle.results.store import ResultStore

    app = QApplication.instance() or QApplication([])  # noqa: F841
    contact = Contact(name="Interface", type="frictionless", source="Cap/Bottom",
                      target="Base/Top")  # fmt: skip
    project, study = _stack(tmp_path, solver, contact)
    save_project(project, tmp_path)
    run_study(project, study.id, tmp_path, tmp_path / "run",
              store=ResultStore(tmp_path / RESULTS_DIR), timeout_s=900)  # fmt: skip
    window = MainWindow(tmp_path)
    window.open_contacts("results")
    tab = window.contacts.results
    assert tab.run.count() == 1 and tab.table.rowCount() == 1
    assert tab.table.item(0, 0).text() == "Interface"
    assert tab.table.item(0, 1).text() == "2000 N" and tab.table.item(0, 3).text() == "100%"
    tab.show_field("contact_pressure")
    shown = window.viewport.shown
    assert shown["scalar"] == "Contact pressure"
    assert shown["min"] == pytest.approx(PRESSURE, rel=1e-3)
    assert shown["max"] == pytest.approx(PRESSURE, rel=1e-3)
    # The agent reads the same numbers.
    import asyncio

    from puzzle.agent.mcp import build_server

    out = asyncio.run(build_server(tmp_path, "test").call_tool("contact_results",
                                                               {"study": "Press"}))  # fmt: skip
    data = out.structured_content.get("result", out.structured_content)
    [c] = data["contacts"]
    assert c["normal_force_N"] == pytest.approx(PRESSURE * SIDE**2, rel=1e-3)
    assert c["area_share"] == pytest.approx(1.0)
