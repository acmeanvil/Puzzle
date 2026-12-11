"""Settings > Solvers for radiation transport (ADR 0112 step 1): the OpenMC and Cardinal
rows, and the Nuclear data section (list, install on a thread, remove). No dialogs: the
section's install and remove take their answers, as the solvers page's repair does."""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication  # noqa: E402

from puzzle import nuclear_data as nd  # noqa: E402
from puzzle.gui import nuclear_data_panel as panel  # noqa: E402


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def _root(tmp_path, monkeypatch):
    monkeypatch.setenv("PUZZLE_NUCLEAR_DATA", str(tmp_path / "nd"))
    panel._STATE.update(line="", busy=False, changed=panel._STATE["changed"] + 1)


def _library(folder: Path) -> Path:
    (folder / "neutron").mkdir(parents=True)
    (folder / "neutron" / "H1.h5").write_bytes(b"h5")
    (folder / "cross_sections.xml").write_text(
        '<cross_sections><library materials="H1" path="neutron/H1.h5" type="neutron"/>'
        "</cross_sections>", encoding="utf-8")  # fmt: skip
    return folder


def _rows(section) -> dict[str, str]:
    lay = section.list
    return {lay.itemAt(i, lay.ItemRole.LabelRole).widget().text():
            lay.itemAt(i, lay.ItemRole.FieldRole).widget().text()
            for i in range(lay.rowCount())}  # fmt: skip


def _wait():
    for _ in range(200):
        if not panel._STATE["busy"]:
            return
        time.sleep(0.05)
    raise AssertionError("the install thread didn't finish")


def test_the_section_lists_every_library(app):
    s = panel.NuclearDataSection()
    rows = _rows(s)
    assert len(rows) == len(nd.LIBRARIES)
    fendl = next(v for k, v in rows.items() if k.startswith("FENDL"))
    assert "download its files from https://nds.iaea.org/fendl/" in fendl


def test_register_install_and_remove(app, tmp_path):
    s = panel.NuclearDataSection()
    assert s.install("endf-b-vii.1", folder=_library(tmp_path / "vii1"))
    _wait()
    s.refresh()
    assert "endf-b-vii.1 installed" in s.line.text()
    vii1 = next(v for k, v in _rows(s).items() if k.startswith("ENDF/B-VII.1"))
    assert "1 neutron" in vii1 and "registered" in vii1
    assert s.remove("endf-b-vii.1") and nd.get("endf-b-vii.1") is None
    assert (tmp_path / "vii1" / "cross_sections.xml").is_file()  # a registered folder stays


def test_install_runs_the_librarys_route(app, monkeypatch, tmp_path):
    asked = {}

    def fake(lib_id, files=None, from_dir=None, nuclides=None, say=None, **_):
        asked.update(lib=lib_id, files=files, nuclides=nuclides)
        say("processing")
        return None

    monkeypatch.setattr(nd, "install", fake)
    s = panel.NuclearDataSection()
    zips = [tmp_path / "n.zip", tmp_path / "a.zip"]
    assert s.install("fendl-3.2c", files=zips)
    _wait()
    assert asked == {"lib": "fendl-3.2c", "files": zips, "nuclides": None}
    assert s.install("tendl-2025", nuclides=["Fe56"])
    _wait()
    assert asked["nuclides"] == ["Fe56"]


def test_one_install_at_a_time(app):
    panel._STATE["busy"] = True
    try:
        assert not panel.start(lambda say: None, "second")
    finally:
        panel._STATE["busy"] = False


def test_openmc_and_cardinal_rows(monkeypatch):
    from puzzle import adapters, solver_builds
    from puzzle.jobs import runtime

    monkeypatch.setattr(runtime.ContainerRuntime, "available", lambda self, exe: False)
    monkeypatch.setenv("PUZZLE_OPENMC_RUNTIME", "docker")
    monkeypatch.setenv("PUZZLE_CARDINAL_RUNTIME", "docker")
    # both adapters (ADR 0112 steps 2 and 6) list them with the solvers
    assert solver_builds.runtime_rows() == []
    every = adapters.available_adapters()
    monkeypatch.setattr(adapters, "available_adapters",
                        lambda: {k: v for k, v in every.items() if k != "cardinal"})  # fmt: skip
    rows = {r.solver: r for r in solver_builds.runtime_rows()}
    assert rows["cardinal"].how == "missing" and "containers/cardinal" in rows["cardinal"].where
    assert "openmc" not in rows
    monkeypatch.setattr(runtime.ContainerRuntime, "available", lambda self, exe: True)
    rows = {r.solver: r for r in solver_builds.runtime_rows()}
    assert rows["cardinal"].how == "container" and "puzzle-cardinal" in rows["cardinal"].where
    assert "studies to come" in rows["cardinal"].name
