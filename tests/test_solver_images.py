"""Solver images built here (ADR 0111 decision 6): a missing MOOSE or Palace says how to
get it, and Settings > Solvers and `puzzle solvers --image` build it from containers/."""

from __future__ import annotations

import os
import time

import pytest

from puzzle import solver_images as si
from puzzle.jobs.runtime import DEFAULT_IMAGES


def _checkout(tmp_path, *solvers):
    for s in solvers:
        (tmp_path / "containers" / s).mkdir(parents=True)
        (tmp_path / "containers" / s / "Dockerfile").write_text("FROM x\n", encoding="utf-8")
    return tmp_path


def test_the_repository_builds_moose_and_palace_but_pulls_opencourant():
    found = si.buildable()
    assert {"moose", "palace"} <= set(found)
    assert "opencourant" not in found  # published: pulled on first use
    assert si.folder("opencourant") is None


def test_a_missing_solver_says_how_to_get_it(tmp_path, monkeypatch):
    monkeypatch.delenv("PUZZLE_MOOSE_IMAGE", raising=False)
    here = _checkout(tmp_path / "src", "moose")
    said = si.hint("moose", here)
    assert "puzzle solvers --image moose" in said and "PUZZLE_MOOSE_PATH" in said
    installed = tmp_path / "app"  # no containers/ in an installed app
    said = si.hint("palace", installed)
    assert DEFAULT_IMAGES["palace"] in said and "isn't published yet" in said
    assert "containers/palace" in said and "PUZZLE_PALACE_PATH" in said
    assert si.hint("opencourant", installed) == ""
    assert si.hint("pynite", installed) == ""  # no image: a Python package


def test_a_build_tags_the_image_solves_look_for(tmp_path, monkeypatch):
    here = _checkout(tmp_path, "moose")
    monkeypatch.setenv("PUZZLE_MOOSE_IMAGE", "local/moose:mine")
    monkeypatch.setattr(si, "engine", lambda: "docker")
    calls = []

    class Fake:
        returncode = 0

        def __init__(self, argv, **kw):
            calls.append(argv)
            self.stdout = iter(["Step 1/2 : FROM x\n", "\n", "Successfully tagged it\n"])

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(si.subprocess, "Popen", Fake)
    lines = []
    assert si.build("moose", say=lines.append, root=here) == "local/moose:mine"
    argv = calls[0]
    assert argv[1:4] == ["build", "-t", "local/moose:mine"]
    assert argv[-1] == str(here / "containers" / "moose")
    assert "Successfully tagged it" in lines and lines[-1] == "built local/moose:mine"
    Fake.returncode = 2
    with pytest.raises(si.ImageError, match="docker build failed .2.: Successfully"):
        si.build("moose", say=lines.append, root=here)


def test_no_engine_or_no_recipe_is_said(tmp_path, monkeypatch):
    here = _checkout(tmp_path, "moose")
    monkeypatch.setattr(si, "engine", lambda: None)
    with pytest.raises(si.ImageError, match="start Docker or Podman"):
        si.build("moose", root=here)
    with pytest.raises(si.ImageError, match="no recipe"):
        si.build("palace", root=here)


def test_the_cli_builds_and_refuses(monkeypatch, capsys):
    from puzzle import cli

    monkeypatch.setattr(si, "build", lambda solver, say: say(f"built {solver}"))
    assert cli.main(["solvers", "--image", "moose"]) == 0
    assert "built moose" in capsys.readouterr().out

    def refuse(solver, say):
        raise si.ImageError("start Docker or Podman")

    monkeypatch.setattr(si, "build", refuse)
    assert cli.main(["solvers", "--image", "moose"]) != 0


def test_the_solvers_page_builds_an_image(monkeypatch):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    from puzzle import solver_builds as sb
    from puzzle.gui import solvers_panel

    rows = [sb.SolverRow("moose", "MOOSE", "missing", "'combined-opt' not found",
                         si.hint("moose"))]  # fmt: skip
    monkeypatch.setattr(sb, "solvers", lambda: rows)
    monkeypatch.setattr(sb, "status", lambda: sb.Status("ready", ""))
    monkeypatch.setitem(solvers_panel._STATE, "rows", rows)
    monkeypatch.setitem(solvers_panel._STATE, "line", "")
    monkeypatch.setitem(solvers_panel._STATE, "image_said", False)  # restored after
    built = []
    monkeypatch.setattr(si, "build", lambda solver, say: (built.append(solver),
                                                          say("built it")))  # fmt: skip
    panel = solvers_panel.SolversPanel()
    panel._show()
    text = panel.list.itemAt(0, panel.list.ItemRole.FieldRole).widget().text()
    assert "Not available" in text and "--image moose" in text
    assert panel._build_image("moose")
    deadline = time.time() + 5
    while solvers_panel._STATE["image"] and time.time() < deadline:
        app.processEvents()
    assert built == ["moose"] and solvers_panel._STATE["line"] == "built it"
    panel._show()
    assert panel.line.text() == "built it" and panel.image.isEnabled()
    panel.deleteLater()
