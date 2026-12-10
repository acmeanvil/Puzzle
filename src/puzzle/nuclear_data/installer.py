"""Installing a nuclear data library, by how it is got (ADR 0112 decision 2, step 0):

- ENDF/B-VII.1, ENDF/B-VIII.0: ready HDF5 downloaded (resumable), extracted, used as is.
- FENDL-3.2c: the two ENDF zips the user downloaded from the IAEA (`--from`: its site
  turns scripts away), processed with NJOY at six temperatures, photons with ENDF/B-VIII.0's
  atomic relaxation data (fetched by script).
- IRDFF-II: the ENDF zip the user downloaded, kept as ENDF (dosimetry, not transported),
  stored as ASCII: one Windows-1252 byte in it stops openmc.data reading it (step 0).
- TENDL-2025: a fill, processed per nuclide when needed (`--nuclides`), added to over time.
- Any of them already on disk: `--from-dir`, registered in place (`store.register_dir`).
"""

from __future__ import annotations

import re
import shutil
import tarfile
import zipfile
from pathlib import Path

from puzzle.nuclear_data import process, store
from puzzle.nuclear_data.catalog import SHARED, Library, library
from puzzle.nuclear_data.download import fetch
from puzzle.nuclear_data.store import Installed, NuclearDataError

SYMBOLS = [
    "n",
    "H",
    "He",
    "Li",
    "Be",
    "B",
    "C",
    "N",
    "O",
    "F",
    "Ne",
    "Na",
    "Mg",
    "Al",
    "Si",
    "P",
    "S",
    "Cl",
    "Ar",
    "K",
    "Ca",
    "Sc",
    "Ti",
    "V",
    "Cr",
    "Mn",
    "Fe",
    "Co",
    "Ni",
    "Cu",
    "Zn",
    "Ga",
    "Ge",
    "As",
    "Se",
    "Br",
    "Kr",
    "Rb",
    "Sr",
    "Y",
    "Zr",
    "Nb",
    "Mo",
    "Tc",
    "Ru",
    "Rh",
    "Pd",
    "Ag",
    "Cd",
    "In",
    "Sn",
    "Sb",
    "Te",
    "I",
    "Xe",
    "Cs",
    "Ba",
    "La",
    "Ce",
    "Pr",
    "Nd",
    "Pm",
    "Sm",
    "Eu",
    "Gd",
    "Tb",
    "Dy",
    "Ho",
    "Er",
    "Tm",
    "Yb",
    "Lu",
    "Hf",
    "Ta",
    "W",
    "Re",
    "Os",
    "Ir",
    "Pt",
    "Au",
    "Hg",
    "Tl",
    "Pb",
    "Bi",
    "Po",
    "At",
    "Rn",
    "Fr",
    "Ra",
    "Ac",
    "Th",
    "Pa",
    "U",
    "Np",
    "Pu",
    "Am",
    "Cm",
    "Bk",
    "Cf",
    "Es",
    "Fm",
    "Md",
    "No",
    "Lr",
    "Rf",
    "Db",
    "Sg",
    "Bh",
    "Hs",
    "Mt",
    "Ds",
    "Rg",
    "Cn",
    "Nh",
    "Fl",
    "Mc",
    "Lv",
    "Ts",
    "Og",
]


def install(
    lib_id: str,
    files: list[Path] | None = None,
    from_dir: Path | None = None,
    nuclides: list[str] | None = None,
    workers: int | None = None,
    say=None,
    runner: process.Runner | None = None,
) -> Installed:
    """Install `lib_id` (see the module's list); returns its manifest."""
    lib = library(lib_id)
    say = say or (lambda line: None)
    if from_dir is not None:
        return store.register_dir(lib.id, from_dir, say)
    existing = store.get(lib.id)
    if existing is not None and lib.source != "per_nuclide":
        raise NuclearDataError(
            f"{lib.id} is installed already ({existing.path}); "
            f"`puzzle nuclear-data remove {lib.id}` first"
        )
    if lib.source == "download":
        return _install_download(lib, say)
    if lib.source == "files":
        if not files:
            wanted = "; ".join(lib.files)
            raise NuclearDataError(
                f"{lib.id} can't be downloaded by Puzzle (its site turns scripts away). "
                f"Download from {lib.page}: {wanted}; then `puzzle nuclear-data install "
                f"{lib.id} --from FILE...`"
            )
        if lib.process == "ascii":
            return _install_dosimetry(lib, files, say)
        return _install_njoy_files(lib, files, workers, say, runner)
    if lib.source == "per_nuclide":
        if not nuclides:
            raise NuclearDataError(
                f"{lib.id} is a fill, processed per nuclide: name them, e.g. --nuclides Fe56,W184"
            )
        return _install_nuclides(lib, nuclides, workers, say, runner)
    raise NuclearDataError(f"don't know how to install {lib.id}")


# --- ready HDF5 by download -------------------------------------------------------------


def _install_download(lib: Library, say) -> Installed:
    folder = store.library_dir(lib.id)
    if lib.process == "keep":
        return _install_kept(lib, folder, say)
    staging = folder / "_staging"
    sources = []
    for d in lib.downloads:
        archive = staging / d.name
        say(f"downloading {d.name} ({d.size / 1e9:.2f} GB) from {d.url}")
        digest = fetch(d.url, archive, d.size, say)
        sources.append(
            {"name": d.name, "url": d.url, "bytes": archive.stat().st_size, "sha256": digest}
        )
        say(f"extracting {d.name}")
        _extract(archive, folder)
    cs = store.find_cross_sections(folder)
    if cs is None:
        raise NuclearDataError(f"no cross_sections.xml in what {lib.id}'s download held")
    return _finish(lib, cs.parent, cs, sources, say, staging)


def _install_kept(lib: Library, folder: Path, say) -> Installed:
    """Files used as downloaded (a depletion chain's XML), each checked for what it is."""
    import xml.etree.ElementTree as ET

    sources = []
    for d in lib.downloads:
        dest = folder / d.name
        say(f"downloading {d.name} from {d.url}")
        digest = fetch(d.url, dest, d.size, say)
        try:
            root = ET.parse(dest).getroot()
        except ET.ParseError as exc:
            dest.unlink(missing_ok=True)
            raise NuclearDataError(f"{d.name} isn't XML ({exc}): the download went wrong") from None
        if lib.role == "chain" and root.tag != "depletion_chain":
            dest.unlink(missing_ok=True)
            raise NuclearDataError(f"{d.name} isn't a depletion chain (its root is <{root.tag}>)")
        say(f"{d.name}: {len(root.findall('nuclide'))} nuclides")
        sources.append({"name": d.name, "url": d.url, "bytes": dest.stat().st_size,
                        "sha256": digest})  # fmt: skip
    return _finish(lib, folder, None, sources, say, None)


def _extract(archive: Path, dest: Path) -> None:
    """A .tar(.xz/.gz) or .zip into `dest`, refusing members that would land outside it."""
    dest = dest.resolve()
    if zipfile.is_zipfile(archive):
        with zipfile.ZipFile(archive) as z:
            for name in z.namelist():
                if not (dest / name).resolve().is_relative_to(dest):
                    raise NuclearDataError(f"{archive.name}: unsafe path {name}")
            z.extractall(dest)
        return
    with tarfile.open(archive) as tar:
        tar.extractall(dest, filter="data")  # refuses absolute paths, links out and devices


# --- ENDF files the user downloaded, processed with NJOY --------------------------------


def _classify(files: list[Path]) -> dict[str, Path]:
    """FENDL's two zips by what they hold: neutron (n_*.endf) and photo-atomic (ph_*.endf)."""
    found: dict[str, Path] = {}
    for f in map(Path, files):
        if not f.is_file():
            raise NuclearDataError(f"{f} isn't a file")
        if not zipfile.is_zipfile(f):
            raise NuclearDataError(f"{f.name} isn't a zip; FENDL's ENDF downloads are zips")
        with zipfile.ZipFile(f) as z:
            names = [Path(n).name for n in z.namelist() if n.endswith(".endf")]
        if any(n.startswith("n_") for n in names):
            found["neutron"] = f
        elif any(n.startswith("ph_") for n in names):
            found["photon"] = f
        else:
            raise NuclearDataError(
                f"{f.name} holds neither neutron (n_*.endf) nor photo-atomic (ph_*.endf) ENDF files"
            )
    return found


def _unzip_endf(archive: Path, dest: Path) -> int:
    dest.mkdir(parents=True, exist_ok=True)
    n = 0
    with zipfile.ZipFile(archive) as z:
        for info in z.infolist():
            if info.filename.endswith(".endf") and not info.is_dir():
                (dest / Path(info.filename).name).write_bytes(z.read(info))
                n += 1
    return n


def _install_njoy_files(lib, files, workers, say, runner) -> Installed:
    parts = _classify(files)
    if "neutron" not in parts:
        raise NuclearDataError(f"{lib.id} needs its neutron ENDF zip among the files")
    folder = store.library_dir(lib.id)
    staging = folder / "_staging"
    sources = [
        {"name": f.name, "bytes": f.stat().st_size, "sha256": store.file_sha256(f)}
        for f in parts.values()
    ]
    n = _unzip_endf(parts["neutron"], staging / "neutron")
    say(f"{n} neutron ENDF files from {parts['neutron'].name}")
    args = ["--out", ".", "--neutron", "_staging/neutron"]
    if "photon" in parts:
        n = _unzip_endf(parts["photon"], staging / "photon")
        say(f"{n} photo-atomic ENDF files from {parts['photon'].name}")
        relax = _shared(lib, say)
        _unzip_endf(relax, staging / "relax")
        args += ["--photon", "_staging/photon", "--relax", "_staging/relax"]
        sources.append(
            {"name": relax.name, "bytes": relax.stat().st_size, "sha256": store.file_sha256(relax)}
        )
    return _process_and_finish(lib, folder, args, workers, sources, say, runner)


def _shared(lib: Library, say) -> Path:
    """The shared inputs `lib` needs (one today: ENDF/B-VIII.0's atomic relaxation)."""
    (need,) = lib.needs
    d = SHARED[need]
    dest = store.shared_dir() / d.name
    if not dest.is_file():
        say(f"downloading {d.name} ({d.size / 1e6:.1f} MB) from {d.url}")
    fetch(d.url, dest, d.size, say)
    return dest


def _process_and_finish(
    lib, folder, args, workers, sources, say, runner, nuclides=None
) -> Installed:
    run = runner or process.runner()
    temps = [f"{t:g}" for t in lib.temperatures]
    paths = [
        run.path(folder / a, folder) if a.startswith("_staging") or a == "." else a for a in args
    ]
    job = [*paths, "--temperatures", *temps]
    if workers:
        job += ["--workers", str(workers)]
    result = process.run_job(run, job, folder, say)
    failed = result.get("failed", [])
    if failed:
        listed = "; ".join(f"{f['file']}: {f['error']}" for f in failed[:5])
        raise NuclearDataError(
            f"{len(failed)} files failed to process ({listed}); run the install again to retry them"
        )
    cs = folder / "cross_sections.xml"
    entry = _finish(lib, folder, cs, sources, say, folder / "_staging", nuclides)
    for scratch in ("_njoy", "done.json"):
        target = folder / scratch
        if target.is_dir():
            shutil.rmtree(target, ignore_errors=True)
        elif target.is_file():
            target.unlink()
    return entry


# --- dosimetry: ENDF kept, as ASCII -----------------------------------------------------


def _install_dosimetry(lib: Library, files: list[Path], say) -> Installed:
    folder = store.library_dir(lib.id)
    folder.mkdir(parents=True, exist_ok=True)
    sources, written = [], 0
    for f in map(Path, files):
        if not f.is_file():
            raise NuclearDataError(f"{f} isn't a file")
        sources.append({"name": f.name, "bytes": f.stat().st_size, "sha256": store.file_sha256(f)})
        if zipfile.is_zipfile(f):
            with zipfile.ZipFile(f) as z:
                for info in z.infolist():
                    if info.filename.endswith(".endf"):
                        written += _write_ascii(
                            z.read(info), folder / Path(info.filename).name, say
                        )
        elif f.suffix == ".endf":
            written += _write_ascii(f.read_bytes(), folder / f.name, say)
    if not written:
        raise NuclearDataError(f"no .endf file in {', '.join(Path(f).name for f in files)}")
    return _finish(lib, folder, None, sources, say, None)


def _write_ascii(data: bytes, dest: Path, say) -> int:
    """ENDF as ASCII, each byte above 127 replaced by '?' one for one, so the fixed
    columns don't move (IRDFF-II has one Windows-1252 en dash in a comment)."""
    bad = sum(b > 127 for b in data)
    if bad:
        say(f"{dest.name}: {bad} non-ASCII byte(s) replaced by '?' (openmc.data reads UTF-8)")
    dest.write_bytes(bytes(b if b < 128 else 63 for b in data))
    return 1


# --- a fill, per nuclide ----------------------------------------------------------------


def parse_nuclide(name: str) -> tuple[str, int]:
    """ "Fe56", "fe-56", "W184" -> ("Fe", 56); metastable states are refused for now."""
    m = re.fullmatch(r"([A-Za-z]{1,2})-?(\d{1,3})", name.strip())
    if not m:
        raise NuclearDataError(
            f"'{name}' isn't a nuclide like Fe56 (metastable states aren't "
            f"installed per nuclide yet)"
        )
    symbol = m.group(1).capitalize()
    if symbol not in SYMBOLS[1:]:
        raise NuclearDataError(f"'{name}': no element {symbol}")
    return symbol, int(m.group(2))


def _install_nuclides(lib, nuclides, workers, say, runner) -> Installed:
    existing = store.get(lib.id)
    if existing is not None and existing.external:
        raise NuclearDataError(
            f"{lib.id} is registered from {existing.path}; Puzzle adds "
            f"nuclides only to a library it installed"
        )
    have = set(existing.nuclides) if existing else set()
    folder = store.library_dir(lib.id)
    staging = folder / "_staging" / "neutron"
    staging.mkdir(parents=True, exist_ok=True)
    wanted, sources = [], list(existing.sources) if existing else []
    for name in nuclides:
        symbol, mass = parse_nuclide(name)
        key = f"{symbol}{mass}"
        if key in have:
            say(f"{key} is in {lib.id} already")
            continue
        url = lib.per_nuclide_url.format(El=symbol, AAA=f"{mass:03d}")
        dest = staging / f"n-{symbol}{mass:03d}.tendl"
        digest = fetch(url, dest, 0, say)
        sources.append(
            {"name": dest.name, "url": url, "bytes": dest.stat().st_size, "sha256": digest}
        )
        wanted.append(key)
    if not wanted:
        if existing is None:
            raise NuclearDataError("no nuclides to install")
        return existing
    say(f"processing {', '.join(wanted)} for {lib.id}")
    args = ["--out", ".", "--neutron", "_staging/neutron"]
    return _process_and_finish(
        lib, folder, args, workers, sources, say, runner, nuclides=sorted(have | set(wanted))
    )


# --- the end of every install -----------------------------------------------------------


def _finish(
    lib, folder: Path, cs: Path | None, sources, say, staging: Path | None, nuclides=None
) -> Installed:
    if cs:
        counts = store.read_cross_sections(cs)
    elif lib.role == "chain":
        counts = {"chain": len(list(folder.glob("*.xml")))}
    else:
        counts = {"dosimetry": len(list(folder.glob("*.endf")))}
    if staging is not None and staging.exists():
        shutil.rmtree(staging, ignore_errors=True)
    say(f"checksumming {folder}")
    digest, total, n = store.checksum(folder, say)
    entry = Installed(
        id=lib.id,
        path=folder,
        cross_sections=cs,
        checksum=digest,
        bytes=total,
        files=n,
        temperatures=list(lib.temperatures),
        installed=store.now(),
        sources=sources,
        nuclides=list(nuclides or []),
        counts=counts,
    )
    store.write_manifest(entry)
    return entry


def check(lib_id: str, say=None) -> tuple[bool, Installed]:
    """Re-read an installed library: whether its files still match its checksum."""
    entry = store.get(lib_id)
    if entry is None:
        raise NuclearDataError(f"{lib_id} isn't installed")
    if entry.cross_sections:
        store.read_cross_sections(entry.cross_sections)
    digest, _, _ = store.checksum(entry.path, say)
    return digest == entry.checksum, entry
