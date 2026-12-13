"""Write Puzzle's installer from the lock file, and build it (ADR 0068, step 2).

    pixi run -e packaging make-installer [--platform P] [--packages DIR | --channel URL]
                                         [--type sh|pkg|exe] [--out DIR] [--build]

An installer is exactly the lock: `construct.yaml` names no specs to solve, only explicit
package lists (`@EXPLICIT`, every package by URL and md5) written from `pixi.lock`.

- **Base environment:** pixi's `app` environment (Puzzle and its GUI, the same versions as
  `dev` by its solve group). The lock has Puzzle, py-slvs and manifold3d from PyPI; here
  they are Puzzle's own conda packages instead (step 1), from a local build
  (`--packages packaging/output`), else the channel on GitHub (`--channel`). Their
  dependencies must already be in the environment, or the installer would be broken;
  that is checked.
- **Extra environments:** each solver's, with pixi's names (`EXTRA`), so the installed
  Puzzle finds them as `<prefix>/envs/<name>` (`jobs.runtime.environment`). Those the
  lock has no packages for on a platform (Code_Aster on macOS) are left out.

Written into `<out>/<platform>/`: construct.yaml, base.txt, envs/<name>.txt and the
licence. `--build` then runs conda constructor there, which fetches every package once
and writes `Puzzle-<version>-<platform>.<sh|pkg|exe>` into `<out>/`.
"""

from __future__ import annotations

import argparse
import json
import os
import platform as host
import re
import subprocess
import sys
import tomllib
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOCK = ROOT / "pixi.lock"
CHANNEL = "https://github.com/acmeanvil/Puzzle/releases/download"
BASE = "app"
# Solver and helper environments shipped beside Puzzle, by their pixi names.
# calculix-pardiso holds the compilers, MKL and libraries only: CalculiX with PARDISO is
# built from them on the user's machine (step 4, `puzzle.solver_builds`), never shipped
# linked. The lock has none for Apple silicon (no MKL), so it is left out there.
CORE_ENVS = (
    "calculix",
    "calculix-pardiso",
    "fenicsx",
    "code-aster",
    "netgen",
    "mmg",
    "scripts",
    "runner",
)
EXTRA = CORE_ENVS  # the name tests and older scripts use
# ADR 0114: extended solvers that come as conda environments are not installed: their
# explicit lists ship as <prefix>/solver-lists/<name>.txt, for `puzzle.solver_install`
# to create when the user chooses them (PyNite, ADR 0079). Their packages are named by
# URL, so Puzzle's own (pynitefea) come from the published channel when it has them.
CHOSEN_ENVS = ("pynite",)
SOLVER_LISTS = "solver-lists"
# Puzzle's channel, for the lock's PyPI ones (hidapi on osx-arm64 only, ADR 0069).
OURS = ("puzzle-fem", "py-slvs", "manifold3d", "hidapi", "pynitefea")
TYPES = {"linux": "sh", "osx": "pkg", "win": "exe"}
# macOS's Installer stops a package script after 600 s, and constructor's one script
# linking the base and every solver environment needed more on an Intel Mac (ADR 0068
# decision 10). So in a .pkg this runs before it: constructor's script finds the
# environments to link under pkgs/envs, and with that folder renamed it links the base
# alone; Puzzle links the rest on first launch (`puzzle.solver_setup`, which reads
# pkgs/envs-later), from the package cache, kept for it (`keep_pkgs`). It also removes a
# shortcut an earlier install left: menuinst refuses to replace one.
DEFER = """#!/bin/sh
# Written by scripts/make_installer.py: see DEFER there.
set -eu
if [ -d "$PREFIX/pkgs/envs" ]; then
    rm -rf "$PREFIX/pkgs/envs-later"
    mv "$PREFIX/pkgs/envs" "$PREFIX/pkgs/envs-later"
fi
if [ -d "$HOME/Applications/Puzzle.app" ]; then
    rm -rf "$HOME/Applications/Puzzle.app"
fi
"""
# ADR 0114 on Linux: a .sh has no pages, so a scripted install says its extended solvers
# in PUZZLE_SOLVERS (pynite,moose or all) and PUZZLE_INSTALL_NUCLEAR_DATA=1; unset, Puzzle asks
# when it first opens.
SH_CHOICE = """#!/bin/sh
# Written by scripts/make_installer.py: see SH_CHOICE there.
if [ -n "${PUZZLE_SOLVERS:-}" ]; then
    printf '{"solvers": "%s", "data": %s}\\n' "$PUZZLE_SOLVERS" \\
        "${PUZZLE_INSTALL_NUCLEAR_DATA:-0}" > "$PREFIX/solver-choice.json"
fi
"""
# Signing (step 3) is on only when these are set, as CI does from its secrets once the
# certificates exist; until then installers are unsigned test builds.
#   macOS: the "Developer ID Installer: ..." identity signs the .pkg (productsign), the
#     "Developer ID Application: ..." one every Mach-O file constructor puts in it, for
#     notarization (the workflow then submits and staples it).
#   Windows: a .pfx certificate for signtool (its password in
#     CONSTRUCTOR_PFX_CERTIFICATE_PASSWORD), or PUZZLE_WIN_SIGNTOOL=azuresigntool for a
#     certificate in Azure, configured by AZURE_SIGNTOOL_* variables.
SIGNING = {
    "osx": {"signing_identity_name": "PUZZLE_MAC_INSTALLER_IDENTITY",
            "notarization_identity_name": "PUZZLE_MAC_APP_IDENTITY"},
    "win": {"signing_certificate": "PUZZLE_WIN_CERTIFICATE",
            "windows_signing_tool": "PUZZLE_WIN_SIGNTOOL"},
}  # fmt: skip


@dataclass(frozen=True)
class Package:
    url: str
    md5: str
    name: str
    depends: tuple[str, ...] = ()

    def line(self) -> str:
        return f"{self.url}#{self.md5}"


def this_platform() -> str:
    machine = host.machine().lower()
    arm = machine in ("arm64", "aarch64")
    if sys.platform == "darwin":
        return "osx-arm64" if arm else "osx-64"
    if sys.platform == "win32":
        return "win-64"
    return "linux-aarch64" if arm else "linux-64"


def _name(url: str) -> str:
    """A conda file name's package name (`name-version-build.conda`)."""
    stem = url.rsplit("/", 1)[1].removesuffix(".conda").removesuffix(".tar.bz2")
    return stem.rsplit("-", 2)[0]


# --- the lock file ------------------------------------------------------------------


@dataclass
class Lock:
    envs: dict[tuple[str, str], list[tuple[str, str]]]  # (env, platform) -> [(kind, url)]
    records: dict[str, dict]  # url -> {md5, sha256, depends}
    virtual: dict[str, list[str]]  # lock platform -> its virtual packages
    # lock platform -> conda subdir: pixi names a platform with system requirements of
    # its own apart (osx-64-macos-14-0 for osx-64 once macOS 14 is required, ADR 0070)
    subdirs: dict[str, str] = field(default_factory=dict)

    def variants(self, platform: str) -> list[str]:
        """The lock's platforms for a conda subdir, strictest system first."""
        names = [n for n in self.virtual if self.subdirs.get(n, n) == platform]
        return sorted(names, key=lambda n: _osx(self.virtual[n]), reverse=True)

    def virtual_for(self, platform: str) -> list[str]:
        """The virtual packages an installer for `platform` needs: the strictest."""
        names = self.variants(platform)
        return self.virtual[names[0]] if names else []

    def packages(self, env: str, platform: str) -> tuple[list[Package], list[str]]:
        """An environment's conda packages, and the PyPI ones it also has (from its
        strictest variant of `platform` in the lock)."""
        conda, pypi = [], []
        found = next((n for n in self.variants(platform) if (env, n) in self.envs), platform)
        for kind, url in self.envs.get((env, found), []):
            if kind == "pypi":
                pypi.append(url)
                continue
            rec = self.records[url]
            conda.append(Package(url, rec["md5"], _name(url), tuple(rec.get("depends", ()))))
        return conda, pypi


def read_lock(path: Path = LOCK) -> Lock:
    """pixi.lock (format 6+), read line by line: it is 2 MB of YAML that keeps to a few
    fixed shapes, and a YAML parser takes many seconds over it."""
    text = path.read_text(encoding="utf-8")
    head, _, packages = text.partition("\npackages:\n")
    _, _, environments = head.partition("\nenvironments:\n")
    virtual: dict[str, list[str]] = {}
    subdirs: dict[str, str] = {}
    name = None
    for line in head.partition("\nenvironments:\n")[0].splitlines():
        if m := re.match(r"^- name: (\S+)$", line):
            name = m.group(1)
            virtual[name] = []
        elif (m := re.match(r"^  subdir: (\S+)$", line)) and name:
            subdirs[name] = m.group(1)
        elif (m := re.match(r"^  - (__\S+)$", line)) and name:
            virtual[name].append(m.group(1))
    envs: dict[tuple[str, str], list[tuple[str, str]]] = {}
    env = plat = None
    for line in environments.splitlines():
        if m := re.match(r"^  ([A-Za-z0-9_-]+):$", line):
            env = m.group(1)
        elif m := re.match(r"^      ([a-z0-9-]+):$", line):
            plat = m.group(1)
        elif m := re.match(r"^      - (conda|pypi): (\S+)$", line):
            envs.setdefault((env, plat), []).append((m.group(1), m.group(2)))
    records: dict[str, dict] = {}
    rec: dict | None = None
    key = None
    for line in packages.splitlines():
        if m := re.match(r"^- (conda|pypi): (\S+)$", line):
            rec = records.setdefault(m.group(2), {"depends": []})
            key = None
        elif rec is None:
            continue
        elif m := re.match(r"^  (md5|sha256): (\S+)$", line):
            rec[m.group(1)] = m.group(2)
        elif re.match(r"^  depends:$", line):
            key = "depends"
        elif key == "depends" and (m := re.match(r"^  - (.+)$", line)):
            rec["depends"].append(m.group(1))
        elif re.match(r"^  \S", line):
            key = None
    return Lock(envs, records, virtual, subdirs)


def _osx(virtual: list[str]) -> tuple[int, ...]:
    for v in virtual:
        if v.startswith("__osx="):
            return tuple(int(p) for p in v.split("=")[1].split(".") if p.isdigit())
    return ()


# --- Puzzle's own packages ----------------------------------------------------------


def _repodata(source: str, subdir: str) -> dict:
    if re.match(r"^https?://", source):
        try:
            with urllib.request.urlopen(f"{source}/{subdir}/repodata.json", timeout=60) as r:
                return json.load(r)
        except OSError:
            return {}
    path = Path(source) / subdir / "repodata.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def _key(rec: dict) -> tuple:
    parts = [int(p) if p.isdigit() else p for p in re.split(r"[.+-]", rec["version"])]
    return tuple((0, p) if isinstance(p, int) else (-1, p) for p in parts), rec.get(
        "build_number", 0
    )


def ours(sources: list[str], platform: str, names=OURS) -> list[Package]:
    """The newest of each of Puzzle's packages `names` in the first channel (a folder or
    a URL) that has it: a local build first, then the published channel."""
    out = []
    for name in names:
        for source in sources:
            best = None
            for subdir in (platform, "noarch"):
                data = _repodata(source, subdir)
                for group in ("packages.conda", "packages"):
                    for fn, rec in data.get(group, {}).items():
                        if rec["name"] == name and (best is None or _key(rec) > _key(best[2])):
                            best = (subdir, fn, rec)
            if best is not None:
                break
        else:
            raise SystemExit(f"{name} is not in {' or '.join(sources)} for {platform}")
        subdir, fn, rec = best
        local = not re.match(r"^https?://", source)
        here = Path(source).resolve() / subdir / fn
        url = here.as_uri() if local else f"{source}/{subdir}/{fn}"
        out.append(Package(url, rec["md5"], name, tuple(rec.get("depends", ()))))
    return out


def unmet(added: list[Package], env: list[Package]) -> list[str]:
    """Dependencies of `added` that nothing in the environment provides (by name;
    virtual packages are the installer's to check)."""
    have = {p.name for p in env} | {p.name for p in added}
    missing = []
    for p in added:
        for dep in p.depends:
            name = dep.split()[0]
            if not name.startswith("__") and name not in have:
                missing.append(f"{p.name} needs {dep}")
    return missing


# --- construct.yaml -----------------------------------------------------------------


def version() -> str:
    return tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"][
        "version"
    ]


def _explicit(packages: list[Package]) -> str:
    return "@EXPLICIT\n" + "".join(p.line() + "\n" for p in packages)


def _yaml(value, indent: int = 0) -> str:
    """A small YAML writer for construct.yaml's plain shapes (strings quoted as JSON)."""
    pad = " " * indent
    if isinstance(value, dict):
        lines = []
        for k, v in value.items():
            if isinstance(v, (dict, list)) and v:
                lines.append(f"{pad}{k}:\n{_yaml(v, indent + 2)}")
            else:
                lines.append(f"{pad}{k}: {_yaml(v)}")
        return "\n".join(lines)
    if isinstance(value, list):
        if not value:
            return "[]"
        # a mapping in a list (extra_files' {source: destination}) in JSON's flow style
        return "\n".join(f"{pad}- {json.dumps(v) if isinstance(v, dict) else _yaml(v)}"
                         for v in value)  # fmt: skip
    if isinstance(value, bool):
        return "true" if value else "false"
    return json.dumps(value)


def signing(platform: str, environ: dict[str, str] | None = None) -> dict[str, str]:
    """construct.yaml's signing keys for `platform`, from the environment (`SIGNING`)."""
    environ = os.environ if environ is None else environ
    keys = SIGNING.get(platform.split("-")[0], {})
    out = {key: environ[var] for key, var in keys.items() if environ.get(var)}
    if "notarization_identity_name" in out and "signing_identity_name" not in out:
        raise SystemExit("notarizing needs the installer identity too "
                         "(PUZZLE_MAC_INSTALLER_IDENTITY)")  # fmt: skip
    if "signing_certificate" in out:
        out.setdefault("windows_signing_tool", "signtool")
    return out


def write(lock: Lock, platform: str, sources: list[str], out: Path, kind: str,
          environ: dict[str, str] | None = None,
          licences: Path | None = None) -> Path:  # fmt: skip
    """Write the installer's construct.yaml and explicit lists; returns its folder."""
    base, pypi = lock.packages(BASE, platform)
    if not base:
        raise SystemExit(f"pixi.lock has no '{BASE}' environment for {platform}: pixi lock")
    unknown = [u for u in pypi if not any(_pypi_name(u) == n for n in OURS)]
    if unknown:
        raise SystemExit(f"'{BASE}' has PyPI packages with no conda package: {unknown}")
    # Puzzle's own packages for what the lock has from PyPI on this platform (hidapi only
    # on osx-arm64), and Puzzle itself always.
    wanted = [n for n in OURS if n == "puzzle-fem" or any(_pypi_name(u) == n for u in pypi)]
    added = ours(sources, platform, wanted)
    if missing := unmet(added, base):
        raise SystemExit("Puzzle's packages need what the lock lacks:\n  " + "\n  ".join(missing))
    folder = out / platform
    (folder / "envs").mkdir(parents=True, exist_ok=True)
    (folder / "base.txt").write_text(_explicit(base + added), encoding="utf-8")
    extra = {}
    for name in CORE_ENVS:
        packages = _env_packages(lock, name, platform, sources)
        if not packages:
            continue
        (folder / "envs" / f"{name}.txt").write_text(_explicit(packages), encoding="utf-8")
        extra[name] = {"environment_file": f"envs/{name}.txt", "menu_packages": []}
    files: list[dict[str, str]] = []
    lists = folder / SOLVER_LISTS
    lists.mkdir(exist_ok=True)
    published = [s for s in sources if re.match(r"^https?://", s)]
    for name in CHOSEN_ENVS:  # ADR 0114: shipped as a list, installed when chosen
        packages = _env_packages(lock, name, platform, published + sources)
        if not packages:
            continue
        local = [p.name for p in packages if p.url.startswith("file:")]
        if local:
            print(f"note: {name}'s list names {', '.join(local)} on this computer only "
                  "(not in the published channel yet): fine for a test install here")  # fmt: skip
        (lists / f"{name}.txt").write_text(_explicit(packages), encoding="utf-8")
        files.append({f"{SOLVER_LISTS}/{name}.txt": f"{SOLVER_LISTS}/{name}.txt"})
    (folder / "LICENSE.txt").write_text(
        (ROOT / "LICENSE").read_text(encoding="utf-8"), encoding="utf-8"
    )
    info = {
        "name": "Puzzle",
        "version": version(),
        "company": "Puzzle",
        "installer_type": kind,
        "installer_filename": f"Puzzle-{version()}-{platform}.{kind}",
        "environment_file": "base.txt",
        "extra_envs": extra,
        "menu_packages": ["puzzle-fem"],
        "license_file": "LICENSE.txt",
        "initialize_conda": False,  # Puzzle is an app, not a conda for the shell
        "register_python": False,
        "keep_pkgs": False,
        # The systems the lock was solved for are the oldest its packages accept.
        "virtual_specs": [_at_least(v) for v in lock.virtual_for(platform) if _bounded(v)],
    }
    if licences is not None:  # ADR 0068 decision 9: <prefix>/licenses, Help → Licences
        files += _licence_files(Path(licences), folder)
    if files:
        info["extra_files"] = files
    if kind == "sh":  # ADR 0114: no page in a .sh; PUZZLE_SOLVERS when it is set
        (folder / "solver-choice.sh").write_text(SH_CHOICE, encoding="utf-8", newline="\n")
        info["post_install"] = "solver-choice.sh"
    if platform.startswith("win"):  # ADR 0114: the solvers page, /SOLVERS= when silent
        (folder / "solvers.nsi").write_text(solvers_page(), encoding="utf-8")
        info["post_install_pages"] = ["solvers.nsi"]
    if kind == "pkg" and extra:
        (folder / "defer-envs.sh").write_text(DEFER, encoding="utf-8", newline="\n")
        info["pre_install"] = "defer-envs.sh"
        info["pre_install_desc"] = "Leaves the solvers to be set up when Puzzle first opens"
        info["keep_pkgs"] = True  # the solver environments are linked from it later
    if platform.startswith("win"):
        info["default_prefix"] = "%LOCALAPPDATA%\\Puzzle"  # per user, no administrator
    info.update(signing(platform, environ))
    (folder / "construct.yaml").write_text(
        f"# Written by scripts/make_installer.py from pixi.lock ({platform}); do not edit.\n"
        + _yaml(info)
        + "\n",
        encoding="utf-8",
    )
    return folder


def _env_packages(lock: Lock, name: str, platform: str, sources: list[str]) -> list[Package]:
    """An extra environment's packages, its PyPI ones as Puzzle's own conda packages
    (PyNite in `pynite`); empty when the lock has none for `platform`."""
    packages, pypi = lock.packages(name, platform)
    if not packages or not pypi:
        return packages
    unknown = [u for u in pypi if not any(_pypi_name(u) == n for n in OURS)]
    if unknown:
        raise SystemExit(f"'{name}' has PyPI packages with no conda package: {unknown}")
    own = ours(sources, platform, [n for n in OURS if any(_pypi_name(u) == n for u in pypi)])
    if missing := unmet(own, packages):
        raise SystemExit(f"'{name}': Puzzle's packages need what the lock lacks: "
                         + ", ".join(missing))  # fmt: skip
    return packages + own


def _catalog():
    """`puzzle.solver_catalog` read from the source (the packaging env has no Puzzle)."""
    import importlib.util

    path = ROOT / "src" / "puzzle" / "solver_catalog.py"
    spec = importlib.util.spec_from_file_location("_solver_catalog", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses look their module up
    spec.loader.exec_module(module)
    return module


NAMES = {"pynite": "PyNite", "opencourant": "OpenCourant", "moose": "MOOSE",
         "palace": "Palace", "openmc": "OpenMC", "cardinal": "Cardinal"}  # fmt: skip
# The page is 300 dialog units wide: each box says what its solver adds in a few words.
SHORT = {"pynite": "frames of beams and columns", "opencourant": "explicit dynamics, impact",
         "moose": "physics solved together, porous flow, phase field",
         "palace": "electromagnetic waves", "openmc": "radiation transport",
         "cardinal": "radiation transport with heat fed back"}  # fmt: skip


def _nsis(text: str) -> str:
    """A string for an NSIS command, in double quotes ($ and quotes escaped)."""
    return '"' + text.replace("$", "$$").replace('"', '$\\"') + '"'


def solvers_page() -> str:
    """The Windows installer's page (ADR 0114 decision 2): a box per extended solver and
    one for all, and the nuclear data; it writes `$INSTDIR\\solver-choice.json`, which
    Puzzle reads on first launch (`solver_catalog.load`). A silent install takes
    `/SOLVERS=pynite,moose|all` and `/NUCLEARDATA=1` instead; with neither, Puzzle asks
    when it first opens."""
    cat = _catalog()
    data = next(label for _lib, label, default, _c in cat.NUCLEAR_DATA if default)
    rows = []
    for k, s in enumerate(cat.EXTENDED):
        e = cat.CATALOG[s]
        size = cat.size_text(s)
        needs = f", brings {', '.join(NAMES[n] for n in e.needs)}" if e.needs else ""
        text = f"{NAMES[s]}: {SHORT[s]}" + (f" ({size}{needs})" if size else "")
        rows.append((s, text, 40 + 13 * k))
    out = ["# Written by scripts/make_installer.py (ADR 0114): the solvers page.",
           "Var PuzzleSolversAll", "Var PuzzleSolversData", "Var PuzzleSolversText",
           *[f"Var PuzzleSolver_{s}" for s, _t, _y in rows],
           "Page Custom PuzzleSolvers_Create PuzzleSolvers_Leave", "",
           "Function PuzzleSolvers_Create",
           '    !insertmacro MUI_HEADER_TEXT_PAGE "Choose solvers" '
           '"The six original solvers are installed. Tick the others you want."',
           "    nsDialogs::Create /NOUNLOAD 1018", "    Pop $0",
           "    ${NSD_CreateLabel} 0 0 100% 24u "
           + _nsis("CalculiX, Elmer, Code_Aster, FEniCSx, Code_Saturne and OpenFOAM are "
                   "always installed. Puzzle downloads the solvers ticked here in the "
                   "background when it first opens; Settings > Solvers changes this "
                   "later."),
           "    Pop $0",
           "    ${NSD_CreateCheckbox} 0 26u 100% 12u \"All extended solvers\"",
           "    Pop $PuzzleSolversAll"]  # fmt: skip
    for s, text, y in rows:
        out += [f"    ${{NSD_CreateCheckbox}} 12u {y}u 100% 12u {_nsis(text)}",
                f"    Pop $PuzzleSolver_{s}"]  # fmt: skip
    y = rows[-1][2] + 16
    out += [f"    ${{NSD_CreateCheckbox}} 0 {y}u 100% 12u "
            + _nsis(f"With OpenMC or Cardinal, also download nuclear data: {data}"),
            "    Pop $PuzzleSolversData",
            "    ${NSD_Check} $PuzzleSolversData",
            "    nsDialogs::Show",
            "FunctionEnd", "",
            "Function PuzzleSolvers_Leave",
            '    StrCpy $PuzzleSolversText ""',
            "    ${NSD_GetState} $PuzzleSolversAll $0",
            "    ${If} $0 == ${BST_CHECKED}",
            '        StrCpy $PuzzleSolversText "all"',
            "    ${Else}"]  # fmt: skip
    for s, _t, _y in rows:
        out += [f"        ${{NSD_GetState}} $PuzzleSolver_{s} $0",
                "        ${If} $0 == ${BST_CHECKED}",
                f'            StrCpy $PuzzleSolversText "$PuzzleSolversText,{s}"',
                "        ${EndIf}"]  # fmt: skip
    out += ["    ${EndIf}",
            "    ${NSD_GetState} $PuzzleSolversData $0",
            "    ${If} $0 == ${BST_CHECKED}",
            "        StrCpy $0 1",
            "    ${Else}",
            "        StrCpy $0 0",
            "    ${EndIf}",
            "    Push $0",
            "    Push $PuzzleSolversText",
            "    Call PuzzleSolvers_Write",
            "FunctionEnd", "",
            "# solvers text, then 0|1 on the stack: the file Puzzle reads on first launch",
            "Function PuzzleSolvers_Write",
            "    Pop $1",
            "    Pop $2",
            '    FileOpen $3 "$INSTDIR\\solver-choice.json" w',
            '    FileWrite $3 "{$\\"solvers$\\": $\\"$1$\\", $\\"data$\\": $2}"',
            "    FileClose $3",
            "FunctionEnd", "",
            "Function .onInstSuccess",
            "    ${If} ${Silent}",
            "        ${GetParameters} $R0",
            "        ClearErrors",
            '        ${GetOptions} $R0 "/SOLVERS=" $R1',
            "        ${IfNot} ${Errors}",
            "            ClearErrors",
            '            ${GetOptions} $R0 "/NUCLEARDATA=" $R2',
            "            ${If} ${Errors}",
            "                StrCpy $R2 0",
            "            ${EndIf}",
            "            Push $R2",
            "            Push $R1",
            "            Call PuzzleSolvers_Write",
            "        ${EndIf}",
            "    ${EndIf}",
            "FunctionEnd", ""]  # fmt: skip
    return "\n".join(out)


def _licence_files(source: Path, folder: Path) -> list[dict[str, str]]:
    """The licences folder (`scripts/collect_licences.py`) copied beside construct.yaml,
    as constructor's extra_files: each file to `licenses/<its path>` in the prefix."""
    import shutil

    if not (source / "index.json").is_file():
        raise SystemExit(f"{source} is no licences folder: run scripts/collect_licences.py")
    dest = folder / "licenses"
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(source, dest)
    return [{f.relative_to(folder).as_posix(): f.relative_to(folder).as_posix()}
            for f in sorted(dest.rglob("*")) if f.is_file()]  # fmt: skip


def _pypi_name(url: str) -> str:
    if url in ("./", "."):
        return "puzzle-fem"
    return url.rsplit("/", 1)[-1].split("-", 1)[0].replace("_", "-").lower()


def _bounded(virtual: str) -> bool:
    return virtual.split("=")[0] in ("__glibc", "__osx")


def _at_least(virtual: str) -> str:
    name, ver = virtual.split("=")[:2]
    return f"{name}>={ver}"


def build(folder: Path, out: Path) -> Path:
    conda = Path(sys.prefix) / "standalone_conda" / "conda.exe"
    argv = ["constructor", str(folder), "--output-dir", str(out)]
    if conda.exists():
        argv += ["--conda-exe", str(conda)]
    print("+", " ".join(argv), flush=True)
    subprocess.run(argv, check=True, cwd=folder)
    info = (folder / "construct.yaml").read_text(encoding="utf-8")
    filename = json.loads(re.search(r"^installer_filename: (.+)$", info, re.M).group(1))
    return out / filename


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--platform", default=this_platform())
    p.add_argument("--packages", type=Path, help="a local channel (build-packages' output), "
                   "taken before the published one")  # fmt: skip
    p.add_argument("--channel", default=CHANNEL, help="Puzzle's channel (default: GitHub's)")
    p.add_argument("--type", choices=("sh", "pkg", "exe"), help="default: pkg, exe or sh")
    p.add_argument("--out", type=Path, default=ROOT / "packaging" / "installer")
    p.add_argument("--build", action="store_true", help="run constructor too")
    p.add_argument("--licences", type=Path, help="the licences folder to ship as "
                   "<prefix>/licenses (scripts/collect_licences.py writes it)")  # fmt: skip
    args = p.parse_args(argv)
    kind = args.type or TYPES[args.platform.split("-")[0]]
    sources = [str(args.packages)] if args.packages else []
    sources.append(args.channel.rstrip("/"))
    steps = 2 if args.build else 1
    print(f"[progress] 1/{steps} writing construct.yaml for {args.platform}", flush=True)
    folder = write(read_lock(), args.platform, sources, args.out, kind,
                   licences=args.licences)  # fmt: skip
    print(f"wrote {folder / 'construct.yaml'}")
    if args.build:
        print(f"[progress] 2/{steps} building the {kind} installer", flush=True)
        built = build(folder, args.out)
        print(f"built {built} ({built.stat().st_size / 1e9:.2f} GB)")
    print(f"[progress] {steps}/{steps} done", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
