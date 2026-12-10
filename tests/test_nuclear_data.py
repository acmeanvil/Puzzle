"""Nuclear data libraries (ADR 0112 decision 2, step 1): catalogue, resumable downloads,
the store's manifests and checksums, every install path, the CLI. No network, no NJOY:
a local HTTP server stands in for the hosts and a fake job for the NJOY run (the real
paths were run end to end in step 1 against the real hosts and OpenMC's image)."""

from __future__ import annotations

import dataclasses
import http.server
import io
import json
import os
import tarfile
import threading
import zipfile
from pathlib import Path

import pytest

from puzzle import nuclear_data as nd
from puzzle.nuclear_data import catalog, download, installer, process, store

# --- fixtures ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _root(tmp_path, monkeypatch):
    monkeypatch.setenv("PUZZLE_NUCLEAR_DATA", str(tmp_path / "nd"))
    monkeypatch.setattr(download.time, "sleep", lambda s: None)


class _Files(http.server.BaseHTTPRequestHandler):
    files: dict[str, bytes] = {}
    honour_range = True
    log: list[str] = []

    def do_GET(self):  # noqa: N802
        data = self.files.get(self.path)
        self.log.append(f"{self.path} {self.headers.get('Range', '')}")
        if data is None:
            self.send_response(404)
            self.end_headers()
            return
        start = 0
        rng = self.headers.get("Range")
        if rng and self.honour_range:
            start = int(rng.split("=")[1].split("-")[0])
            self.send_response(206)
            self.send_header("Content-Range", f"bytes {start}-{len(data) - 1}/{len(data)}")
        else:
            self.send_response(200)
        self.send_header("Content-Length", str(len(data) - start))
        self.end_headers()
        self.wfile.write(data[start:])

    def log_message(self, *args):
        pass


@pytest.fixture()
def server():
    _Files.files, _Files.log, _Files.honour_range = {}, [], True
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Files)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}", _Files
    httpd.shutdown()


def _library_dir(folder: Path, names=("H1", "O16")) -> Path:
    """A small processed library: cross_sections.xml and an .h5 per nuclide."""
    (folder / "neutron").mkdir(parents=True)
    lines = ["<cross_sections>"]
    for n in names:
        (folder / "neutron" / f"{n}.h5").write_bytes(n.encode() * 100)
        lines.append(f'  <library materials="{n}" path="neutron/{n}.h5" type="neutron"/>')
    (folder / "cross_sections.xml").write_text(
        "\n".join(lines + ["</cross_sections>"]), encoding="utf-8"
    )
    return folder


# --- catalogue --------------------------------------------------------------------------


def test_every_library_says_where_it_comes_from_and_under_what_terms():
    assert set(nd.LIBRARIES) == {
        "endf-b-vii.1",
        "endf-b-viii.0",
        "fendl-3.2c",
        "tendl-2025",
        "irdff-ii",
        "chain-tendl-2025-fns",
        "chain-endf-b7.1-pwr",
        "chain-endf-b8.0-pwr",
    }
    for lib in nd.LIBRARIES.values():
        assert lib.terms and lib.acknowledge and lib.cite, lib.id
        if lib.source == "download":
            assert lib.downloads and all(d.size > 0 for d in lib.downloads)
        if lib.source == "files":
            assert lib.files and lib.page.startswith("https://")
    # FENDL's photons need relaxation data, which it doesn't ship (step 0)
    assert catalog.LIBRARIES["fendl-3.2c"].needs == ("endf-b-viii.0-atomic-relax",)
    assert catalog.LIBRARIES["tendl-2025"].licence == "CC-BY-4.0"
    # chains are pinned to one commit of openmc_data, never its moving main branch
    chains = [lib for lib in nd.LIBRARIES.values() if lib.role == "chain"]
    assert len(chains) == 3 and all("/raw/77d381e7" in c.downloads[0].url for c in chains)


def test_a_chain_is_kept_as_downloaded_and_checked(server, monkeypatch):
    url, files = server
    chain = b'<depletion_chain><nuclide name="Co60"/><nuclide name="Ni60"/></depletion_chain>'
    files.files["/chain.xml"] = chain
    files.files["/not.xml"] = b"<cross_sections/>"
    for name, path in (("chain-endf-b7.1-pwr", "/chain.xml"), ("chain-endf-b8.0-pwr", "/not.xml")):
        lib = dataclasses.replace(catalog.LIBRARIES[name], downloads=(catalog.Download(
            url=f"{url}{path}", size=len(files.files[path]), name="chain.xml"),))  # fmt: skip
        monkeypatch.setitem(catalog.LIBRARIES, name, lib)
    e = nd.install("chain-endf-b7.1-pwr")
    assert e.counts == {"chain": 1} and e.cross_sections is None
    assert (e.path / "chain.xml").read_bytes() == chain and len(e.sources[0]["sha256"]) == 64
    with pytest.raises(nd.NuclearDataError, match="isn't a depletion chain"):
        nd.install("chain-endf-b8.0-pwr")


def test_an_unknown_library_lists_the_known_ones():
    with pytest.raises(nd.NuclearDataError, match="known: endf-b-vii.1"):
        nd.library("jeff-4.0")


@pytest.mark.parametrize(
    ("text", "want"),
    [("Fe56", ("Fe", 56)), ("fe-56", ("Fe", 56)), ("W184", ("W", 184)), ("u235", ("U", 235))],
)
def test_nuclide_names(text, want):
    assert installer.parse_nuclide(text) == want


@pytest.mark.parametrize("bad", ["Fe56m", "Xx12", "56Fe", "Fe"])
def test_nuclide_names_refused(bad):
    with pytest.raises(nd.NuclearDataError):
        installer.parse_nuclide(bad)


# --- downloads --------------------------------------------------------------------------


def test_download_resumes_a_partial_file(server, tmp_path):
    url, files = server
    data = bytes(range(256)) * 4000
    files.files["/big.bin"] = data
    dest = tmp_path / "big.bin"
    dest.with_name("big.bin.part").write_bytes(data[:300_000])  # an interrupted earlier try
    digest = download.fetch(f"{url}/big.bin", dest, size=len(data))
    assert dest.read_bytes() == data
    assert digest == store.file_sha256(dest)
    assert files.log[-1].endswith("bytes=300000-")  # continued, not started again


def test_download_starts_again_when_the_server_ignores_range(server, tmp_path):
    url, files = server
    files.honour_range = False
    data = b"x" * 50_000
    files.files["/f"] = data
    dest = tmp_path / "f"
    dest.with_name("f.part").write_bytes(b"garbage")
    download.fetch(f"{url}/f", dest, size=len(data))
    assert dest.read_bytes() == data


def test_download_refuses_a_wrong_size_and_a_missing_file(server, tmp_path):
    url, files = server
    files.files["/short"] = b"abc"
    with pytest.raises(nd.NuclearDataError, match="3 bytes downloaded, 10 expected"):
        download.fetch(f"{url}/short", tmp_path / "short", size=10)
    with pytest.raises(nd.NuclearDataError, match="404"):
        download.fetch(f"{url}/nothing", tmp_path / "nothing")


# --- the store --------------------------------------------------------------------------


def test_register_in_place_checksums_and_never_copies(tmp_path):
    folder = _library_dir(tmp_path / "mine" / "lib-hdf5")
    e = nd.install("endf-b-vii.1", from_dir=tmp_path / "mine")  # found one level down
    assert e.external and e.path == folder.resolve()
    assert e.counts == {"neutron": 2} and e.files == 3
    assert not (store.library_dir("endf-b-vii.1") / "neutron").exists()  # not copied
    assert [i.id for i in nd.installed()] == ["endf-b-vii.1"]
    assert nd.check("endf-b-vii.1")[0]
    (folder / "neutron" / "H1.h5").write_bytes(b"changed")
    assert not nd.check("endf-b-vii.1")[0]
    nd.remove("endf-b-vii.1")
    assert folder.is_dir() and nd.get("endf-b-vii.1") is None  # its folder left alone


def test_register_refuses_a_library_with_missing_files(tmp_path):
    folder = _library_dir(tmp_path / "broken")
    (folder / "neutron" / "O16.h5").unlink()
    with pytest.raises(nd.NuclearDataError, match="1 files that aren't there.*O16"):
        nd.install("endf-b-viii.0", from_dir=folder)


def test_checksum_ignores_scratch_and_is_stable(tmp_path):
    folder = _library_dir(tmp_path / "lib")
    first = store.checksum(folder)
    for scratch in ("_staging/x.endf", "_njoy/12/tape20", "done.json", "run.log"):
        (folder / scratch).parent.mkdir(parents=True, exist_ok=True)
        (folder / scratch).write_text("scratch", encoding="utf-8")
    assert store.checksum(folder) == first


# --- installs ---------------------------------------------------------------------------


def _tar_xz(folder: Path) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:xz") as tar:
        tar.add(folder, arcname=folder.name)
    return buf.getvalue()


def test_install_by_download_extracts_and_records_its_source(server, tmp_path, monkeypatch):
    url, files = server
    blob = _tar_xz(_library_dir(tmp_path / "src" / "endfb-vii.1-hdf5"))
    files.files["/vii1.tar.xz"] = blob
    lib = dataclasses.replace(
        catalog.LIBRARIES["endf-b-vii.1"],
        downloads=(catalog.Download(url=f"{url}/vii1.tar.xz", size=len(blob), name="vii1.tar.xz"),),
    )
    monkeypatch.setitem(catalog.LIBRARIES, "endf-b-vii.1", lib)
    e = nd.install("endf-b-vii.1")
    assert e.counts == {"neutron": 2} and not e.external
    assert e.sources[0]["bytes"] == len(blob) and len(e.sources[0]["sha256"]) == 64
    assert not (store.library_dir("endf-b-vii.1") / "_staging").exists()  # archive gone
    with pytest.raises(nd.NuclearDataError, match="installed already"):
        nd.install("endf-b-vii.1")


def _zip(path: Path, members: dict[str, bytes]) -> Path:
    with zipfile.ZipFile(path, "w") as z:
        for name, data in members.items():
            z.writestr(name, data)
    return path


def _fake_job(made: list):
    """Stands in for process.run_job: writes what NJOY would, records the arguments."""

    def run_job(run, args, workdir, say=None):
        made.append(args)
        out = Path(workdir)
        neutron = [p for p in (out / "_staging" / "neutron").glob("*") if p.is_file()]
        (out / "neutron").mkdir(exist_ok=True)
        lines = ["<cross_sections>"]
        for p in neutron:
            (out / "neutron" / f"{p.stem}.h5").write_bytes(b"h5")
            lines.append(
                f'<library materials="{p.stem}" path="neutron/{p.stem}.h5" type="neutron"/>'
            )
        if "--photon" in args:
            (out / "photon").mkdir(exist_ok=True)
            (out / "photon" / "Fe.h5").write_bytes(b"h5")
            lines.append('<library materials="Fe" path="photon/Fe.h5" type="photon"/>')
        (out / "cross_sections.xml").write_text(
            "\n".join(lines + ["</cross_sections>"]), encoding="utf-8"
        )
        (out / "done.json").write_text("{}", encoding="utf-8")
        return {"failed": []}

    return run_job


def test_fendl_from_the_users_zips_with_relaxation_fetched(server, tmp_path, monkeypatch):
    url, files = server
    relax = _zip(tmp_path / "relax.zip", {"r/atom-026_Fe_000.endf": b"relax"}).read_bytes()
    files.files["/relax.zip"] = relax
    monkeypatch.setitem(
        catalog.SHARED,
        "endf-b-viii.0-atomic-relax",
        catalog.Download(url=f"{url}/relax.zip", size=len(relax), name="relax.zip"),
    )
    made: list = []
    monkeypatch.setattr(process, "run_job", _fake_job(made))
    neutron = _zip(tmp_path / "a.zip", {"neutron/endf/n_2631_26-Fe-56.endf": b"n"})
    atom = _zip(tmp_path / "b.zip", {"atom/endf/ph_2600_26-Fe.endf": b"p"})
    with pytest.raises(nd.NuclearDataError, match="can't be downloaded by Puzzle"):
        nd.install("fendl-3.2c")
    e = nd.install("fendl-3.2c", files=[atom, neutron], runner=process.Runner("native", "py"))
    assert e.counts == {"neutron": 1, "photon": 1}
    assert sorted(s["name"] for s in e.sources) == ["a.zip", "b.zip", "relax.zip"]
    args = made[0]
    assert "--relax" in args and args[args.index("--temperatures") + 1 :] == [
        "250",
        "294",
        "600",
        "900",
        "1200",
        "2500",
    ]
    folder = store.library_dir("fendl-3.2c")
    assert not (folder / "_staging").exists() and not (folder / "done.json").exists()


def test_a_zip_that_isnt_fendls_is_refused(tmp_path):
    other = _zip(tmp_path / "x.zip", {"readme.txt": b"hi"})
    with pytest.raises(nd.NuclearDataError, match="neither neutron"):
        nd.install("fendl-3.2c", files=[other])


def test_irdff_is_kept_as_ascii_endf(tmp_path):
    endf = b"IRDFF-II master library \x96 dosimetry" + b"\n" + b" 1.0+0 2.0+0" * 10
    z = _zip(tmp_path / "IRDFF-II_ENDF.zip", {"IRDFF-II.endf": endf})
    e = nd.install("irdff-ii", files=[z])
    data = (e.path / "IRDFF-II.endf").read_bytes()
    assert len(data) == len(endf) and max(data) < 128 and b"library ? dosimetry" in data
    assert e.cross_sections is None and e.counts == {"dosimetry": 1}


def test_tendl_grows_one_nuclide_at_a_time(server, monkeypatch):
    url, files = server
    files.files["/Fe/Fe056/n-Fe056.tendl"] = b"fe56"
    files.files["/W/W184/n-W184.tendl"] = b"w184"
    lib = dataclasses.replace(
        catalog.LIBRARIES["tendl-2025"], per_nuclide_url=url + "/{El}/{El}{AAA}/n-{El}{AAA}.tendl"
    )
    monkeypatch.setitem(catalog.LIBRARIES, "tendl-2025", lib)
    made: list = []
    monkeypatch.setattr(process, "run_job", _fake_job(made))
    run = process.Runner("native", "py")
    with pytest.raises(nd.NuclearDataError, match="name them"):
        nd.install("tendl-2025")
    assert nd.install("tendl-2025", nuclides=["Fe56"], runner=run).nuclides == ["Fe56"]
    e = nd.install("tendl-2025", nuclides=["fe56", "W184"], runner=run)  # Fe56 kept, W184 added
    assert e.nuclides == ["Fe56", "W184"] and len(made) == 2
    assert nd.install("tendl-2025", nuclides=["W184"], runner=run).nuclides == e.nuclides


def test_container_paths_are_under_work(tmp_path):
    run = process.Runner("docker", "/openmc_venv/bin/python", "img")
    assert run.path(tmp_path / "_staging" / "neutron", tmp_path) == "/work/_staging/neutron"
    assert process.Runner("native", "py").path(tmp_path / "x", tmp_path) == str(tmp_path / "x")


def test_openmc_runs_from_its_environment_or_puzzles_image(monkeypatch):
    from puzzle.jobs import runtime

    assert runtime.DEFAULT_IMAGES["openmc"].startswith("ghcr.io/acmeanvil/puzzle-openmc:")
    assert runtime.EXECUTABLES["openmc"] == "openmc" and "openmc" in runtime.PIXI_SOLVER_ENVS
    monkeypatch.setattr(runtime.ContainerRuntime, "available", lambda self, exe: True)
    assert process._image("docker") == runtime.DEFAULT_IMAGES["openmc"]  # built here: ours
    monkeypatch.setattr(runtime.ContainerRuntime, "available", lambda self, exe: False)
    assert process._image("docker") == process.OPENMC_IMAGE  # else the official, pulled
    monkeypatch.setenv("PUZZLE_OPENMC_IMAGE", "local/openmc:dev")
    assert process._image("docker") == "local/openmc:dev"


def test_native_runs_see_the_environments_programs(tmp_path, monkeypatch):
    """NJOY is found on PATH: a native run puts the environment's program folders first (its
    interpreter alone doesn't activate it, and the native Linux run found no `njoy`)."""
    from puzzle.jobs import runtime

    prefix = tmp_path / "envs" / "openmc"
    (prefix / "conda-meta").mkdir(parents=True)
    for d in runtime.env_bin_dirs(prefix):
        d.mkdir(parents=True, exist_ok=True)
    python = prefix / ("python.exe" if os.name == "nt" else "bin/python")
    python.parent.mkdir(parents=True, exist_ok=True)
    python.write_bytes(b"")
    monkeypatch.setattr(runtime, "activation_variables", lambda prefix, env: {})
    env = process.native_environment(str(python))
    first = env["PATH"].split(os.pathsep)[0]
    assert Path(first).resolve().is_relative_to(prefix.resolve())
    assert env["CONDA_PREFIX"] == str(prefix.resolve())


def test_puzzles_openmc_image_is_the_official_one_njoy_falls_back_to():
    dockerfile = Path(__file__).parents[1] / "containers" / "openmc" / "Dockerfile"
    base = next(
        line.split()[1]
        for line in dockerfile.read_text(encoding="utf-8").splitlines()
        if line.startswith("FROM ")
    )
    assert base.split("@")[1] == process.OPENMC_IMAGE.split("@")[1]


def test_coverage_by_nuclide_and_element(tmp_path):
    _library_dir(tmp_path / "lib", names=("H1", "O16", "C12", "C13", "Fe56"))
    nd.install("fendl-3.2c", from_dir=tmp_path / "lib")
    c = nd.coverage("fendl-3.2c", ["Fe56", "C", "O", "Cr", "U235"])
    assert c["found"] == {"Fe56": ["Fe56"], "C": ["C12", "C13"], "O": ["O16"]}
    assert c["missing"] == ["Cr", "U235"] and c["nuclides"] == 5
    with pytest.raises(nd.NuclearDataError, match="isn't installed"):
        nd.coverage("endf-b-viii.0", ["Fe"])


def _call(server, name, args):
    import asyncio

    return asyncio.run(server.call_tool(name, args))


def test_the_nuclear_data_tool_lists_and_checks(tmp_path):
    from mcp.server.mcpserver.exceptions import ToolError

    from puzzle.agent.mcp import build_server
    from puzzle.materials import add_library_material
    from puzzle.model.schema import Project
    from puzzle.project import save_project

    _library_dir(tmp_path / "lib", names=("H1", "O16"))
    nd.install("endf-b-vii.1", from_dir=tmp_path / "lib")
    project = tmp_path / "project"
    p = Project(name="n")
    add_library_material(p, "water")
    add_library_material(p, "copper")
    save_project(p, project)
    server = build_server(project, "test")

    listed = _call(server, "nuclear_data", {}).structured_content
    rows = {r["id"]: r for r in listed["libraries"]}
    assert rows["endf-b-vii.1"]["installed"] and rows["endf-b-vii.1"]["entries"] == {"neutron": 2}
    assert not rows["fendl-3.2c"]["installed"] and "--from FILE" in rows["fendl-3.2c"]["install"]
    assert "IAEA" in rows["irdff-ii"]["terms"]

    water = _call(server, "nuclear_data", {"library": "endf-b-vii.1", "material": "Water"})
    assert water.structured_content["coverage"]["found"] == {"H": ["H1"], "O": ["O16"]}
    copper = _call(server, "nuclear_data", {"library": "endf-b-vii.1", "material": "Copper"})
    assert copper.structured_content["coverage"]["missing"] == ["Cu"]
    with pytest.raises(ToolError, match="nuclear_data_missing"):
        _call(server, "nuclear_data", {"library": "fendl-3.2c", "nuclides": ["Fe56"]})
    with pytest.raises(ToolError, match="not_found"):
        _call(server, "nuclear_data", {"library": "jeff-4"})
    with pytest.raises(ToolError, match="invalid"):
        _call(server, "nuclear_data", {"library": "endf-b-vii.1", "nuclides": ["Steel"]})


# --- the command line -------------------------------------------------------------------


def test_cli_lists_and_explains(capsys, tmp_path):
    from puzzle.cli import main

    assert main(["nuclear-data", "list"]) == 0
    out = capsys.readouterr().out
    assert "fendl-3.2c" in out and "not installed (download from https://nds.iaea.org" in out
    assert main(["nuclear-data", "install", "fendl-3.2c"]) == 1
    assert "--from FILE" in capsys.readouterr().err
    _library_dir(tmp_path / "lib")
    assert (
        main(["nuclear-data", "install", "endf-b-vii.1", "--from-dir", str(tmp_path / "lib")]) == 0
    )
    capsys.readouterr()
    assert main(["nuclear-data", "info", "endf-b-vii.1", "--json"]) == 0
    info = json.loads(capsys.readouterr().out)
    assert info["installed"]["counts"] == {"neutron": 2} and "NNDC" in info["terms"]
    assert main(["nuclear-data", "list", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["endf-b-vii.1"]["external"] is True
    assert main(["nuclear-data", "remove", "endf-b-vii.1"]) == 0
    assert "left alone" in capsys.readouterr().out
