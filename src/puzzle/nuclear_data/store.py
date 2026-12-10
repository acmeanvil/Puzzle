"""Installed nuclear data libraries: where they live, their manifests and checksums.

A library lives in `<user data dir>/nuclear-data/<id>/` with a `library.json` manifest, or
stays where it already is (`register_dir`: a library processed elsewhere, checksummed in
place and never copied), the manifest then naming its folder. The manifest's checksum
covers every data file by content, so it can be part of a run's key (ADR 0112 decision 2).
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

MANIFEST = "library.json"
FORMAT = 1
CHUNK = 1 << 20
SCRATCH = {"_staging", "_njoy"}  # job inputs and NJOY's work folders


class NuclearDataError(RuntimeError):
    """A library that can't be installed, found or used, said in words."""


def root() -> Path:
    """Where libraries are installed: PUZZLE_NUCLEAR_DATA, else the user data dir's."""
    if os.environ.get("PUZZLE_NUCLEAR_DATA"):
        return Path(os.environ["PUZZLE_NUCLEAR_DATA"])
    from puzzle.materials import user_data_dir

    return user_data_dir() / "nuclear-data"


def shared_dir() -> Path:
    """Inputs several libraries share (e.g. ENDF/B-VIII.0's atomic relaxation data)."""
    return root() / "_shared"


@dataclass
class Installed:
    id: str
    path: Path  # the folder holding the data (the install folder, or a registered one)
    cross_sections: Path | None  # None for a dosimetry library (ENDF kept)
    checksum: str
    bytes: int
    files: int
    temperatures: list[float]
    installed: str
    external: bool = False
    sources: list[dict] = field(default_factory=list)
    nuclides: list[str] = field(default_factory=list)  # a per-nuclide fill's processed ones
    counts: dict[str, int] = field(default_factory=dict)  # library type -> entries

    def to_json(self) -> dict:
        return {
            "format": FORMAT,
            "id": self.id,
            "path": str(self.path),
            "cross_sections": str(self.cross_sections) if self.cross_sections else None,
            "checksum": self.checksum,
            "bytes": self.bytes,
            "files": self.files,
            "temperatures": self.temperatures,
            "installed": self.installed,
            "external": self.external,
            "sources": self.sources,
            "nuclides": self.nuclides,
            "counts": self.counts,
        }

    @classmethod
    def from_json(cls, data: dict) -> Installed:
        cs = data.get("cross_sections")
        return cls(
            id=data["id"],
            path=Path(data["path"]),
            cross_sections=Path(cs) if cs else None,
            checksum=data["checksum"],
            bytes=data["bytes"],
            files=data["files"],
            temperatures=list(data.get("temperatures", [])),
            installed=data["installed"],
            external=data.get("external", False),
            sources=list(data.get("sources", [])),
            nuclides=list(data.get("nuclides", [])),
            counts=dict(data.get("counts", {})),
        )


def library_dir(lib_id: str) -> Path:
    return root() / lib_id


def installed() -> list[Installed]:
    """Every installed library, by id."""
    found = []
    base = root()
    if base.is_dir():
        for manifest in sorted(base.glob(f"*/{MANIFEST}")):
            try:
                found.append(Installed.from_json(json.loads(manifest.read_text(encoding="utf-8"))))
            except (OSError, ValueError, KeyError):
                continue
    return found


def get(lib_id: str) -> Installed | None:
    manifest = library_dir(lib_id) / MANIFEST
    if not manifest.is_file():
        return None
    return Installed.from_json(json.loads(manifest.read_text(encoding="utf-8")))


def write_manifest(entry: Installed) -> None:
    folder = library_dir(entry.id)
    folder.mkdir(parents=True, exist_ok=True)
    tmp = folder / (MANIFEST + ".tmp")
    tmp.write_text(json.dumps(entry.to_json(), indent=1), encoding="utf-8")
    tmp.replace(folder / MANIFEST)


def remove(lib_id: str) -> Installed:
    """Uninstall: the install folder goes; a registered folder is left alone (only the
    manifest goes)."""
    entry = get(lib_id)
    if entry is None:
        raise NuclearDataError(f"{lib_id} isn't installed")
    folder = library_dir(lib_id)
    if entry.external:
        (folder / MANIFEST).unlink()
        if folder.is_dir() and not any(folder.iterdir()):
            folder.rmdir()
    else:
        shutil.rmtree(folder)
    return entry


# --- checksums and checks -------------------------------------------------------------


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while chunk := fh.read(CHUNK):
            h.update(chunk)
    return h.hexdigest()


def data_files(folder: Path) -> list[Path]:
    """The files that make up a library's data (not its manifest, staging or logs)."""
    skip = {MANIFEST, MANIFEST + ".tmp", "done.json", ".puzzle-container"}
    return sorted(
        p
        for p in folder.rglob("*")
        if p.is_file()
        and p.name not in skip
        and not SCRATCH.intersection(p.parts)
        and p.suffix not in {".log", ".part", ".tmp"}
    )


def checksum(folder: Path, say=None) -> tuple[str, int, int]:
    """(sha256 over every data file's path, size and content; total bytes; file count)."""
    lines, total = [], 0
    files = data_files(folder)
    for i, f in enumerate(files, 1):
        size = f.stat().st_size
        total += size
        lines.append(f"{f.relative_to(folder).as_posix()}\t{size}\t{file_sha256(f)}")
        if say and (i % 100 == 0 or i == len(files)):
            say(f"checksummed {i}/{len(files)} files ({total / 1e9:.2f} GB)")
    return hashlib.sha256("\n".join(lines).encode()).hexdigest(), total, len(files)


def read_cross_sections(path: Path) -> dict[str, int]:
    """Entries by type in a cross_sections.xml, every listed file checked present."""
    tree = ET.parse(path)
    base = path.parent
    directory = tree.getroot().findtext("directory")
    if directory:
        base = (base / directory) if not Path(directory).is_absolute() else Path(directory)
    counts: dict[str, int] = {}
    missing = []
    for e in tree.getroot().iter("library"):
        kind = e.get("type", "?")
        counts[kind] = counts.get(kind, 0) + 1
        p = Path(e.get("path", ""))
        if not (p if p.is_absolute() else base / p).is_file():
            missing.append(e.get("materials") or str(p))
    if missing:
        raise NuclearDataError(
            f"{path} lists {len(missing)} files that aren't there (first: {', '.join(missing[:5])})"
        )
    if not counts:
        raise NuclearDataError(f"{path} lists no libraries")
    return counts


def find_cross_sections(folder: Path) -> Path | None:
    """The cross_sections.xml in `folder` or one level down."""
    for candidate in [folder / "cross_sections.xml", *sorted(folder.glob("*/cross_sections.xml"))]:
        if candidate.is_file():
            return candidate
    return None


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def register_dir(lib_id: str, folder: Path, say=None) -> Installed:
    """Register a library already on disk, in place (`install --from-dir`): checked
    (cross_sections.xml and every file it lists, or the dosimetry ENDF file), checksummed,
    never copied. Removing it later leaves the folder alone."""
    from puzzle.nuclear_data.catalog import library

    lib = library(lib_id)
    folder = Path(folder).expanduser().resolve()
    if not folder.is_dir():
        raise NuclearDataError(f"{folder} isn't a folder")
    if get(lib.id) is not None:
        raise NuclearDataError(
            f"{lib.id} is installed already: `puzzle nuclear-data remove {lib.id}` first"
        )
    if lib.role == "dosimetry":
        endf = sorted(folder.glob("*.endf"))
        if not endf:
            raise NuclearDataError(f"no .endf file in {folder}")
        cs, counts = None, {"dosimetry": len(endf)}
    elif lib.role == "chain":
        chains = sorted(folder.glob("*.xml"))
        if not chains:
            raise NuclearDataError(f"no depletion chain (.xml) in {folder}")
        cs, counts = None, {"chain": len(chains)}
    else:
        cs = find_cross_sections(folder)
        if cs is None:
            raise NuclearDataError(f"no cross_sections.xml in {folder} or one level down")
        counts = read_cross_sections(cs)
        folder = cs.parent
    if say:
        say(f"checksumming {folder} (each file read once)")
    digest, total, n = checksum(folder, say)
    entry = Installed(
        id=lib.id,
        path=folder,
        cross_sections=cs,
        checksum=digest,
        bytes=total,
        files=n,
        temperatures=list(lib.temperatures),
        installed=now(),
        external=True,
        counts=counts,
    )
    write_manifest(entry)
    return entry


def nuclides(lib_id: str) -> set[str]:
    """The nuclides (and natural elements, "C0") an installed library has neutron data for."""
    entry = get(lib_id)
    if entry is None:
        raise NuclearDataError(f"{lib_id} isn't installed: `puzzle nuclear-data install {lib_id}`")
    if entry.cross_sections is None:  # a dosimetry library: its ENDF materials aren't listed
        return set()
    names = set()
    for e in ET.parse(entry.cross_sections).getroot().iter("library"):
        if e.get("type") == "neutron":
            names.update(e.get("materials", "").split())
    return names


def coverage(lib_id: str, names: list[str]) -> dict:
    """Whether each name (a nuclide, Fe56, or an element, Fe) is in the library: a nuclide
    by itself; an element by its natural entry ("C0") or its nuclides there, listed."""
    import re

    from puzzle.model.elements import parse

    have = nuclides(lib_id)
    found, missing = {}, []
    for name in names:
        symbol, mass, meta = parse(name)
        if mass is not None:
            key = name.strip()
            (found.__setitem__(key, [key]) if key in have else missing.append(key))
            continue
        isotopes = sorted(n for n in have if re.fullmatch(rf"{symbol}\d+(_m\d)?", n))
        natural = [f"{symbol}0"] if f"{symbol}0" in have else []
        if natural or isotopes:
            found[symbol] = natural or isotopes
        else:
            missing.append(symbol)
    return {"library": lib_id, "found": found, "missing": missing, "nuclides": len(have)}
