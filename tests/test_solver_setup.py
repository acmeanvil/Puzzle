"""The solver environments linked on first launch (ADR 0068 decision 10, macOS): the
package leaves them under `pkgs/envs-later`; Puzzle links each with the app's conda,
takes it off the list, and removes the package cache after the last. Conda is a
stand-in script here (it writes a marker into the environment it was asked to fill)."""

import os
import sys

import pytest

from puzzle import solver_setup as ss


def _app(tmp_path, conda_body: str, names=("fenicsx", "calculix", "odd", "calculix-pardiso")):
    base = tmp_path / "app"
    for name in names:
        env = base / "envs" / name
        (env / "conda-meta").mkdir(parents=True)
        (env / ss.LIST).write_text("@EXPLICIT\nhttps://example/a.conda#00\n", encoding="utf-8")
        (env / "conda-meta" / "history").write_text("as the installer wrote it", encoding="utf-8")
        (base / ss.LATER / name).mkdir(parents=True)
        (base / ss.LATER / name / "channels.txt").write_text("conda-forge", encoding="utf-8")
    (base / "pkgs" / "a-1.0").mkdir()
    script = tmp_path / "fake_conda.py"
    script.write_text(conda_body, encoding="utf-8")
    if os.name == "nt":
        exe = base / "Scripts" / "conda.bat"
        exe.parent.mkdir(parents=True)
        exe.write_text(f'@"{sys.executable}" "{script}" %*\n', encoding="utf-8")
    else:
        exe = base / "bin" / "conda"
        exe.parent.mkdir(parents=True)
        exe.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n', encoding="utf-8")
        exe.chmod(0o755)
    return base, exe


# Fills the environment, rewrites its history as conda does, and notes what it was given.
GOOD = """import os, sys, pathlib
a = sys.argv
p = pathlib.Path(a[a.index("-yp") + 1])
assert "--offline" in a and "--no-shortcuts" in a, a
assert pathlib.Path(a[a.index("--file") + 1]).is_file()
assert os.environ["CONDA_PKGS_DIRS"].endswith("pkgs") and "CONDARC" not in os.environ
assert os.environ["CONDA_CHANNELS"] == "conda-forge"
(p / "conda-meta" / "a-1.0.json").write_text("{}")
(p / "conda-meta" / "history").write_text("conda's own")
"""
ONE_BAD = (
    GOOD
    + """if p.name == "odd":
    print("LinkError: no room", file=sys.stderr)
    sys.exit(1)
"""
)


@pytest.fixture
def conda(monkeypatch):
    def use(exe):
        monkeypatch.setattr(ss, "conda", lambda base: exe)

    monkeypatch.setenv("CONDARC", "somewhere")  # the user's, kept from conda here
    return use


def test_nothing_waits_where_the_installer_linked_everything(tmp_path):
    assert ss.waiting(tmp_path) == [] and ss.status(tmp_path).state == "none"
    assert ss.start(tmp_path) is False


def test_the_most_used_environment_is_linked_first(tmp_path):
    base, _ = _app(tmp_path, GOOD)
    assert ss.waiting(base) == ["calculix", "fenicsx", "calculix-pardiso", "odd"]
    s = ss.status(base)
    assert s.state == "waiting" and s.left == ss.waiting(base)


def test_every_environment_is_linked_and_the_cache_goes(tmp_path, conda):
    base, exe = _app(tmp_path, GOOD)
    conda(exe)
    lines = []
    done = ss.run(say=lines.append, prefix=base)
    assert done.state == "none" and not (base / "pkgs").exists()
    for name in ("calculix", "fenicsx", "odd", "calculix-pardiso"):
        env = base / "envs" / name
        assert (env / "conda-meta" / "a-1.0.json").exists()
        # the installer's history, not the one conda wrote over it
        assert (env / "conda-meta" / "history").read_text(encoding="utf-8").startswith("as the")
    assert lines[0] == "setting up calculix" and lines[-1].startswith("every solver")


def test_a_failure_leaves_that_one_waiting_and_the_rest_are_linked(tmp_path, conda):
    base, exe = _app(tmp_path, ONE_BAD)
    conda(exe)
    done = ss.run(say=lambda _line: None, prefix=base)
    assert done.state == "failed" and done.left == ["odd"]
    assert "no room" in done.errors["odd"] and "odd" in done.detail
    assert (base / "pkgs").is_dir()  # kept: the one left is linked from it next time
    assert (base / "envs" / "calculix" / "conda-meta" / "a-1.0.json").exists()


def test_a_setup_running_elsewhere_is_left_to_it(tmp_path, conda):
    base, exe = _app(tmp_path, GOOD)
    conda(exe)
    import time

    ss._write_state(base, state="running", pid=os.getpid(), started=time.time(),
                    current="calculix", errors={})  # fmt: skip
    s = ss.status(base)
    assert s.state == "running" and s.current == "calculix"
    assert ss.start(base) is False and ss.run(prefix=base).state == "running"
    assert len(ss.waiting(base)) == 4  # nothing was touched
    # one whose process is gone is over at once
    ss._write_state(base, state="running", pid=2**22 + 12345, started=time.time(), current="x")
    assert ss.status(base).state == "waiting"


def test_an_environment_waiting_is_not_found_as_installed(tmp_path, monkeypatch):
    from puzzle import solver_builds
    from puzzle.jobs import runtime

    base, _ = _app(tmp_path, GOOD)
    monkeypatch.setattr(sys, "prefix", str(base))
    assert runtime.environment("calculix") is None  # its folder is there, with no program
    built = solver_builds.status()
    assert built.state == "unavailable" and "set up" in built.detail
    assert solver_builds.should_build() is False
    import shutil

    shutil.rmtree(base / ss.LATER / "calculix")
    assert runtime.environment("calculix") == (base / "envs" / "calculix").resolve()


def test_a_solve_before_its_solver_is_ready_says_so(tmp_path, monkeypatch):
    from puzzle.jobs import runtime

    base, _ = _app(tmp_path, GOOD)
    monkeypatch.setattr(sys, "prefix", str(base))
    with pytest.raises(runtime.SolverNotFound, match="isn't set up yet"):
        runtime.NativeRuntime(search_path=str(tmp_path)).wrap(["no-such-solver-xyz"], tmp_path)


def test_the_standalone_conda_is_used_and_only_it_is_told_to_skip_rc_files(tmp_path):
    """The base environment's bin/conda refuses --no-rc: the first Mac build's set-up
    failed on every environment with "unrecognized arguments"."""
    base = tmp_path / "app"
    (base / "bin").mkdir(parents=True)
    (base / "Scripts").mkdir()
    for name in ("bin/conda", "Scripts/conda.exe"):
        (base / name).write_text("", encoding="utf-8")
    plain = ss.conda(base)
    assert plain is not None and "--no-rc" not in ss.command(base, "calculix", plain)
    alone = base / ("_conda.exe" if os.name == "nt" else "_conda")
    alone.write_text("", encoding="utf-8")
    assert ss.conda(base) == alone and ss.command(base, "calculix", alone)[-1] == "--no-rc"
