"""Solver images built here (ADR 0111 decision 6): a missing solver whose image isn't
published says how to get it, and Settings > Solvers and `puzzle solvers --image` build it
from containers/; published ones (ADR 0114) are pulled by digest, never built."""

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


def test_the_repository_builds_the_unpublished_and_pulls_the_published():
    found = si.buildable()
    assert "calculix" in found
    for solver in ("opencourant", "moose", "palace", "openmc", "cardinal", "code_saturne", "elmer",
                   "fenicsx", "openfoam", "code_aster"):  # fmt: skip
        assert solver not in found  # published: pulled, pinned by digest (ADR 0114)
        assert si.folder(solver) is None and "@sha256:" in DEFAULT_IMAGES[solver]


def test_a_missing_solver_says_how_to_get_it(tmp_path, monkeypatch):
    monkeypatch.delenv("PUZZLE_CALCULIX_IMAGE", raising=False)
    here = _checkout(tmp_path / "src", "calculix")
    assert "puzzle solvers --image calculix" in si.hint("calculix", here)
    installed = tmp_path / "app"  # no containers/ in an installed app
    said = si.hint("calculix", installed)
    assert DEFAULT_IMAGES["calculix"] in said and "isn't published yet" in said
    assert "containers/calculix" in said
    for solver in ("opencourant", "moose", "palace", "code_saturne", "elmer", "fenicsx",
                   "openfoam", "code_aster", "pynite"):  # fmt: skip
        assert si.hint(solver, installed) == ""


def test_a_build_tags_the_image_solves_look_for(tmp_path, monkeypatch):
    here = _checkout(tmp_path, "moose")
    monkeypatch.setattr(si, "folder", lambda solver, root=None: here / "containers" / solver)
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
    monkeypatch.setattr(si, "engine", lambda: None)
    with pytest.raises(si.ImageError, match="start Docker or Podman"):
        si.build("calculix", root=_checkout(tmp_path, "calculix"))
    with pytest.raises(si.ImageError, match="no recipe"):
        si.build("calculix", root=tmp_path / "empty")
    with pytest.raises(si.ImageError, match="pulled, not built"):
        si.build("moose", root=_checkout(tmp_path / "b", "moose"))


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

    rows = [sb.SolverRow("calculix", "CalculiX", "missing", "'ccx' not found",
                         si.hint("calculix"))]  # fmt: skip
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
    assert "Not available" in text and "--image calculix" in text
    assert panel._build_image("calculix")
    deadline = time.time() + 5
    while solvers_panel._STATE["image"] and time.time() < deadline:
        app.processEvents()
    assert built == ["calculix"] and solvers_panel._STATE["line"] == "built it"
    panel._show()
    assert panel.line.text() == "built it" and panel.image.isEnabled()
    panel.deleteLater()
