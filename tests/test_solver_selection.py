"""Solvers chosen at install (ADR 0114): the catalogue and the user's choice, what the
background install fetches, the registry reader that fills Puzzle's WSL machine with no
Docker, and how a missing solver is told: problems, the Advisor, the run refused, the
form."""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import shutil
import tarfile
import urllib.error
from pathlib import Path

import pytest

from puzzle import solver_catalog as cat
from puzzle import solver_install
from puzzle.jobs import registry

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def _own_user_dir(tmp_path, monkeypatch):
    """Each test its own choice and install states (conftest's folder is the session's)."""
    monkeypatch.setenv("PUZZLE_USER_DIR", str(tmp_path / "user"))


@pytest.fixture
def installed(monkeypatch):
    """An installed app (the installer's .installer.info), its prefix a scratch one."""
    monkeypatch.setenv("PUZZLE_INSTALLED_APP", "1")


# --- the catalogue and the choice ---------------------------------------------------


def test_the_groups_are_the_six_and_the_six():
    assert set(cat.CORE) == {"calculix", "elmer", "code_aster", "fenicsx", "code_saturne",
                             "openfoam"}  # fmt: skip
    assert set(cat.EXTENDED) == {"pynite", "opencourant", "moose", "palace", "openmc",
                                 "cardinal"}  # fmt: skip
    from puzzle.adapters import SOLVER_NAMES

    assert set(cat.CATALOG) <= set(SOLVER_NAMES)  # every catalogued solver has an adapter
    assert cat.with_needs(["cardinal"]) == ["openmc", "cardinal"]
    assert cat.size_text("elmer") == "590 MB" and cat.size_text("moose") == "8.1 GB"
    assert cat.size_text("opencourant") == ""  # not measured: no size claimed


def test_a_checkout_counts_every_solver_as_chosen(monkeypatch):
    monkeypatch.setenv("PUZZLE_INSTALLED_APP", "0")
    assert all(cat.state(s).ready for s in cat.CATALOG)
    assert cat.refusal("moose") is None and cat.label("moose") == "MOOSE"


def test_an_installed_app_has_the_core_and_what_was_chosen(installed):
    assert cat.state("calculix").ready and cat.state("openfoam").ready
    s = cat.state("moose")
    assert s.state == "not_chosen"
    assert "Settings > Solvers > Choose solvers…" in s.reason and "8.1 GB" in s.reason
    assert cat.label("moose") == "MOOSE (not installed)"
    cat.save(cat.Choice(chosen=["cardinal"], asked=True))
    assert cat.load().chosen == ["openmc", "cardinal"]  # Cardinal brings OpenMC
    assert cat.state("openmc").ready and not cat.chosen("moose")


def test_the_installer_page_is_read_once_on_first_launch(installed, monkeypatch, tmp_path):
    monkeypatch.setattr(cat.sys, "prefix", str(tmp_path))
    (tmp_path / cat.CHOICE_FILE).write_text('{"solvers": ",pynite,palace", "data": 0}',
                                            encoding="utf-8")  # fmt: skip
    choice = cat.load()
    assert choice.chosen == ["pynite", "palace"] and choice.asked and not choice.data
    (tmp_path / cat.CHOICE_FILE).write_text('{"solvers": "all", "data": 1}', encoding="utf-8")
    assert cat.load().chosen == ["pynite", "palace"]  # the user's file wins from then on
    every = cat.from_page({"solvers": "all", "data": 1})
    assert every.chosen == list(cat.EXTENDED) and every.data == ["endf-b-vii.1"]
    assert cat.from_page({"solvers": "pynite", "data": 1}).data == []  # nothing needs it


def test_installing_and_failed_states_come_from_the_background_install(installed):
    cat.save(cat.Choice(chosen=["palace"], asked=True))
    solver_install.queue(["palace"])
    assert cat.state("palace").state == "installing"
    assert cat.label("palace") == "Palace (installing)"
    solver_install._write("palace", state="failed", detail="no network")
    s = cat.state("palace")
    assert s.state == "missing" and "no network" in s.reason and "Retry" in s.reason
    solver_install._write("palace", state="installed", detail="docker image")
    assert cat.state("palace").ready


def test_an_install_whose_process_died_reads_failed(installed):
    solver_install._write("moose", state="installing", detail="layer 3", pid=999_999_999)
    job = solver_install.status("moose")
    assert job.state == "failed" and "stopped" in job.detail


def test_automatic_prefers_an_installed_solver(installed):
    cat.save(cat.Choice(asked=True))
    assert cat.ready_first(["moose", "calculix", "pynite"]) == ["calculix", "moose", "pynite"]


def test_a_physics_only_an_extended_solver_runs_is_told(installed):
    cat.save(cat.Choice(asked=True))
    text, runs = cat.physics_note("porous_flow")
    assert runs == ["moose"] and "MOOSE" in text and "Choose solvers" in text
    assert cat.physics_note("solid_mechanics") is None
    cat.save(cat.Choice(chosen=["moose"], asked=True))
    assert cat.physics_note("porous_flow") is None


# --- what the background install fetches --------------------------------------------


def test_the_plan_is_the_core_images_then_the_chosen_missing_ones(installed):
    cat.save(cat.Choice(chosen=["palace", "pynite"], asked=True))
    here = {"elmer", "pynite"}
    assert solver_install.plan(detect=lambda s: s in here) == ["code_saturne", "openfoam",
                                                               "palace"]  # fmt: skip
    assert solver_install.status("elmer").state == "none"  # nothing was said of it
    solver_install._write("openfoam", state="failed", detail="x")
    assert "openfoam" not in solver_install.plan(detect=lambda s: s in here)  # waits for Retry
    solver_install.queue(["openfoam"])
    assert "openfoam" in solver_install.plan(detect=lambda s: s in here)


def test_a_solver_found_here_is_marked_installed(installed):
    cat.save(cat.Choice(chosen=["palace"], asked=True))
    solver_install.queue(["palace"])
    solver_install.plan(detect=lambda s: True)
    assert solver_install.status("palace").state == "installed"


def test_nuclear_data_is_planned_only_with_openmc_or_cardinal(installed, monkeypatch):
    from puzzle.nuclear_data import store

    monkeypatch.setattr(store, "get", lambda lib: None)
    cat.save(cat.Choice(chosen=["moose"], data=["endf-b-vii.1"], asked=True))
    assert solver_install.data_plan() == []
    cat.save(cat.Choice(chosen=["openmc"], data=["endf-b-vii.1"], asked=True))
    assert solver_install.data_plan() == ["endf-b-vii.1", "chain-endf-b7.1-pwr"]


def test_an_environment_comes_from_its_list_under_a_temporary_name(tmp_path, monkeypatch):
    """`conda create` into envs/<env>.part, renamed when complete; a failure leaves
    neither (the old one stays)."""
    from puzzle import solver_setup

    (tmp_path / "solver-lists").mkdir()
    (tmp_path / "solver-lists" / "pynite.txt").write_text("@EXPLICIT\n", encoding="utf-8")
    calls = []

    def fake_run(argv, **_kw):
        calls.append(argv)
        part = Path(argv[argv.index("-yp") + 1])
        part.mkdir(parents=True)
        (part / "ok").write_text("", encoding="utf-8")
        return type("Done", (), {"returncode": 0, "stdout": "", "stderr": ""})()

    monkeypatch.setattr(solver_setup, "conda", lambda base: tmp_path / "_conda.exe")
    monkeypatch.setattr(solver_install.subprocess, "run", fake_run)
    env = solver_install.install_env("pynite", say=lambda _t: None, prefix=tmp_path)
    assert env == tmp_path / "envs" / "pynite" and (env / "ok").is_file()
    assert not (tmp_path / "envs" / "pynite.part").exists()
    assert "--no-rc" in calls[0] and str(tmp_path / "solver-lists" / "pynite.txt") in calls[0]

    def failing(argv, **_kw):
        Path(argv[argv.index("-yp") + 1]).mkdir(parents=True)
        return type("Done", (), {"returncode": 1, "stdout": "", "stderr": "a\nb\nno space"})()

    monkeypatch.setattr(solver_install.subprocess, "run", failing)
    with pytest.raises(solver_install.InstallError, match="no space"):
        solver_install.install_env("pynite", say=lambda _t: None, prefix=tmp_path)
    assert (env / "ok").is_file() and not (tmp_path / "envs" / "pynite.part").exists()


def test_a_run_installs_each_and_goes_on_past_a_failure(installed, monkeypatch):
    cat.save(cat.Choice(chosen=["palace", "moose"], asked=True))
    monkeypatch.setattr(solver_install, "plan", lambda: ["palace", "moose"])
    monkeypatch.setattr(solver_install, "data_plan", lambda: [])

    def install(solver, say):
        if solver == "palace":
            raise solver_install.InstallError("registry unreachable")
        return "docker image"

    monkeypatch.setattr(solver_install, "install", install)
    out = solver_install.run(say=lambda _t: None)
    assert out == {"palace": "failed: registry unreachable", "moose": "installed"}
    assert solver_install.status("palace").state == "failed"
    assert solver_install.status("moose").state == "installed"
    assert not solver_install.running()


# --- the registry, read with no engine ----------------------------------------------


def test_image_names_resolve_to_their_registry():
    assert registry.parse("ghcr.io/acmeanvil/puzzle-elmer:26.2") == registry.Reference(
        "ghcr.io", "acmeanvil/puzzle-elmer", "26.2"
    )
    assert registry.parse("ubuntu") == registry.Reference(
        "registry-1.docker.io", "library/ubuntu", "latest"
    )
    assert registry.parse("idaholab/moose@sha256:ab") == registry.Reference(
        "registry-1.docker.io", "idaholab/moose", "sha256:ab"
    )
    assert registry.parse("localhost:5000/x/y:1").registry == "localhost:5000"
    got = registry.challenge('Bearer realm="https://ghcr.io/token",service="ghcr.io",'
                             'scope="repository:a/b:pull"')  # fmt: skip
    assert got == {"realm": "https://ghcr.io/token", "service": "ghcr.io",
                   "scope": "repository:a/b:pull"}  # fmt: skip
    with pytest.raises(registry.RegistryError, match="Basic"):
        registry.challenge('Basic realm="x"')


def _layer(path: Path, files: dict[str, bytes | None], gz: bool = False) -> Path:
    """A layer tar: None makes a folder."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            if data is None:
                info.type = tarfile.DIRTYPE
                tar.addfile(info)
            else:
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
    raw = buf.getvalue()
    path.write_bytes(gzip.compress(raw) if gz else raw)
    return path


def test_layers_stack_as_an_engine_stacks_them(tmp_path):
    one = _layer(tmp_path / "1.tar", {"etc/": None, "etc/a": b"1", "etc/b": b"1",
                                      "opt/": None, "opt/x/": None, "opt/x/old": b"1",
                                      "./.profile": b"p", "usr/keep": b"k"}, gz=True)  # fmt: skip
    two = _layer(tmp_path / "2.tar", {"etc/a": b"2", "etc/.wh.b": b"",
                                      "opt/x/.wh..wh..opq": b"", "opt/x/new": b"2"})  # fmt: skip
    out = tmp_path / "rootfs.tar"
    registry.flatten([one, two], out)
    with tarfile.open(out) as tar:
        names = set(tar.getnames())
        assert tar.extractfile("etc/a").read() == b"2"
    assert "etc/b" not in names and "opt/x/old" not in names and "opt/x/new" in names
    assert ".profile" in names and "usr/keep" in names  # a dot file keeps its dot
    assert not any(".wh." in n for n in names)


class _Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def test_an_image_is_pulled_anonymously_into_one_root(tmp_path):
    """A 401 with a Bearer challenge, a token, an index resolved to linux/amd64, the
    config and layers by digest, checked."""
    layer = _layer(tmp_path / "l.tar", {"bin/": None, "bin/solver": b"#!/bin/sh\n"}, gz=True)
    blobs = {}

    def put(data: bytes) -> str:
        digest = "sha256:" + hashlib.sha256(data).hexdigest()
        blobs[digest] = data
        return digest

    config = put(json.dumps({"config": {"Entrypoint": ["/entry.sh"], "Env": ["A=1"],
                                        "WorkingDir": "/work"}}).encode())  # fmt: skip
    data = layer.read_bytes()
    manifest = {"config": {"digest": config},
                "layers": [{"digest": put(data), "size": len(data)}]}  # fmt: skip
    amd = put(json.dumps(manifest).encode())
    index = {"manifests": [{"digest": "sha256:arm", "platform": {"os": "linux",
                                                                 "architecture": "arm64"}},
                           {"digest": amd, "platform": {"os": "linux",
                                                        "architecture": "amd64"}}]}  # fmt: skip
    seen = []

    def opener(request, timeout=None):
        url = request.full_url
        seen.append(url)
        if url.startswith("https://ghcr.io/token"):
            assert "scope=repository%3Aacmeanvil%2Fpuzzle-elmer%3Apull" in url
            return _Response(b'{"token": "t0k"}')
        if request.headers.get("Authorization") != "Bearer t0k":
            raise urllib.error.HTTPError(url, 401, "Unauthorized", {
                "WWW-Authenticate": 'Bearer realm="https://ghcr.io/token",service="ghcr.io"'},
                None)  # fmt: skip
        ref = url.rsplit("/", 1)[1]
        if "/manifests/" in url:
            return _Response(json.dumps(index if ref == "26.2" else manifest).encode())
        return _Response(blobs[ref])

    fractions = []
    rootfs, got = registry.pull_rootfs("ghcr.io/acmeanvil/puzzle-elmer:26.2", tmp_path / "w",
                                       say=lambda _t: None, fraction=fractions.append,
                                       opener=opener)  # fmt: skip
    assert got["entrypoint"] == ["/entry.sh"] and got["env"] == ["A=1"]
    assert got["workdir"] == "/work"
    with tarfile.open(rootfs) as tar:
        assert tar.extractfile("bin/solver").read() == b"#!/bin/sh\n"
    assert fractions[-1] == 0.95 and not (tmp_path / "w" / "layer1.tar").exists()
    assert any(u.endswith(f"/manifests/{amd}") for u in seen)

    blobs[manifest["layers"][0]["digest"]] = b"damaged"
    with pytest.raises(registry.RegistryError, match="damaged"):
        registry.pull_rootfs("ghcr.io/acmeanvil/puzzle-elmer:26.2", tmp_path / "w2",
                             say=lambda _t: None, opener=opener)  # fmt: skip


# --- what the user sees ---------------------------------------------------------------


@pytest.fixture
def moose_project(tmp_path):
    """The cantilever with its studies on MOOSE (which solves them: no other problem)."""
    root = tmp_path / "cantilever"
    shutil.copytree(ROOT / "examples" / "cantilever", root,
                    ignore=shutil.ignore_patterns("results", ".puzzle", "versions"))  # fmt: skip
    for f in (root / "study").glob("*.toml"):
        text = f.read_text(encoding="utf-8")
        f.write_text(text.replace('solver = "calculix"', 'solver = "moose"'), encoding="utf-8")
    return root


def test_a_study_on_a_solver_not_installed_is_warned_and_refused(installed, moose_project,
                                                                 tmp_path):  # fmt: skip
    from puzzle.errors import PuzzleError
    from puzzle.model.schema import Study
    from puzzle.project.store import load_project
    from puzzle.solve import run_study

    project = load_project(moose_project)
    study = project.of_type(Study)[0]
    assert not [p for p in project.problems() if p.path == study.name]  # the model is fine
    found = cat.warnings(project)
    assert found and {p.code for p in found} == {"solver_not_installed"}
    assert found[0].details == {"solver": "moose", "state": "not_chosen"}
    with pytest.raises(PuzzleError) as err:
        run_study(project, study.id, moose_project, tmp_path / "work")
    assert err.value.code == "solver_not_installed" and "Choose solvers" in str(err.value)
    assert not (tmp_path / "work").exists()  # refused before anything is written

    from puzzle.advisor import advise

    steps = [s for s in advise(project) if s.action == "install:moose"]
    assert steps and steps[0].state == "needed"


def test_the_agent_sees_states_and_problems(installed, moose_project):
    import asyncio

    from puzzle.agent.mcp import build_server

    server = build_server(moose_project)

    def call(name, args=None):
        got = asyncio.run(server.call_tool(name, args or {}))
        return got.structured_content

    rows = {r["solver"]: r for r in call("solvers_list")["solvers"]}
    assert rows["moose"]["state"] == "not_chosen" and rows["moose"]["group"] == "extended"
    assert rows["calculix"]["group"] == "core"
    problems = call("problems")
    text = json.dumps(problems)
    assert "solver_not_installed" in text


class _Window:
    """What `choose_solvers` uses of the main window."""

    def __init__(self, values, yes=True):
        self.values, self.yes = values, yes
        self.toasts = self
        self.shown, self.asked, self.session = [], None, None
        self.background_jobs = []

    def ask_form(self, title, asks, **kw):
        self.asked = (title, asks, kw)
        return self.values

    def ask_yes(self, *_a):
        return self.yes

    def show(self, text, *_a, **_k):
        self.shown.append(text)

    def background(self, _label, work, then):
        self.background_jobs.append(work)


def test_the_form_offers_each_solver_and_data_with_openmc(installed, monkeypatch):
    from puzzle.gui import solver_choice

    started = []
    monkeypatch.setattr(solver_install, "start", lambda: started.append(1) or True)
    w = _Window({"all": False, "moose": True, "cardinal": True, "data:endf-b-vii.1": True})
    choice = solver_choice.choose_solvers(w, tick="palace")
    title, asks, kw = w.asked
    keys = [a.key for a in asks]
    assert keys[0] == "all" and keys[1:7] == list(cat.EXTENDED)
    assert {a.key: a.default for a in asks}["palace"]  # the Advisor's solver ticked
    data = [a for a in asks if a.key.startswith("data:")]
    assert data and not data[0].shown({"moose": True}) and data[0].shown({"openmc": True})
    assert kw["help_key"] == "solvers"
    assert choice.chosen == ["moose", "openmc", "cardinal"] and choice.data == ["endf-b-vii.1"]
    assert {s: solver_install.status(s).state for s in choice.chosen} == dict.fromkeys(
        choice.chosen, "queued"
    )
    assert started and "Installing MOOSE, OpenMC, Cardinal and nuclear data" in w.shown[0]

    # taken away: asked first; said no, it stays
    w = _Window({"moose": True}, yes=False)
    assert solver_choice.choose_solvers(w).chosen == ["moose", "openmc", "cardinal"]
    w = _Window({"moose": True}, yes=True)
    assert solver_choice.choose_solvers(w).chosen == ["moose"] and w.background_jobs


def test_first_launch_asks_once(installed, monkeypatch):
    from puzzle.gui import solver_choice

    monkeypatch.setattr(solver_install, "start", lambda: True)
    w = _Window(None)  # closed
    assert solver_choice.first_launch(w) is True
    assert cat.load().asked and cat.load().chosen == []
    assert solver_choice.first_launch(_Window(None)) is False  # not asked again


def test_the_cli_chooses_and_drops(installed, monkeypatch, capsys):
    from puzzle.cli import main

    removed = []
    monkeypatch.setattr(solver_install, "remove", lambda s, say: removed.append(s))
    assert main(["solvers", "--choose", "cardinal,palace", "--data", "endf-b-viii.0"]) == 0
    assert cat.load().chosen == ["palace", "openmc", "cardinal"]
    assert cat.load().data == ["endf-b-viii.0"]
    assert solver_install.status("palace").state == "queued"
    assert main(["solvers", "--drop", "openmc"]) == 0  # Cardinal still needs it
    assert cat.load().chosen == ["palace", "openmc", "cardinal"] and removed == []
    assert main(["solvers", "--drop", "palace,cardinal", "--data", "none"]) == 0
    assert cat.load().chosen == ["openmc"] and removed == ["palace", "cardinal"]
    assert cat.load().data == [] and cat.load().declined_data
    assert main(["solvers", "--choose", "nastran"]) != 0
    assert "not an extended solver" in capsys.readouterr().err
