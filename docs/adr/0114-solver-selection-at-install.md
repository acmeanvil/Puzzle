# 0114. Install the six original solvers always and let the user choose the rest

- Status: Accepted (2026-12-12, the maintainer's answers below); being built
- Date: 2026-12-12

## Context

ADR 0068 ships one installer per system with every solver inside. Since then the list has
doubled. The six original solvers (CalculiX, Elmer, Code_Aster, FEniCSx, Code_Saturne,
OpenFOAM) cover structure, heat, fields and flow. Six more serve narrower work: PyNite
(frames, ADR 0079), OpenCourant (explicit dynamics, 0085), MOOSE and Palace (coupled
physics and electromagnetic waves, 0111), OpenMC and Cardinal (radiation transport, 0112).

What they weigh, measured on this Windows machine (2026-12-12):

| Solver | How it runs | Size |
| --- | --- | --- |
| PyNite | a conda environment (`pynite`) | 1.0 GB on disk (pixi's environment) |
| OpenCourant | its published image, or its release zip | not measured here |
| MOOSE | Puzzle's image over idaholab/moose | 8.1 GB |
| Palace | Puzzle's image, built from source | 1.1 GB |
| OpenMC | Puzzle's image (DAGMC, libMesh) | 8.4 GB |
| Cardinal | Puzzle's image (OpenMC inside MOOSE) | 14.6 GB |

OpenMC and Cardinal also need nuclear data (ADR 0112): ENDF/B-VII.1 (1.7 GB) and
ENDF/B-VIII.0 (3.4 GB) download by script; FENDL-3.2c and IRDFF-II only by hand (the
IAEA's site turns scripts away); depletion chains (about 30 MB each) by script.

Other facts that shape this:

- **No one needs all of it.** An installer with every extended solver inside would be
  over 30 GB. Windows installers (NSIS) can't pass about 2 GB in one file, and today's
  is already 1.1–1.5 GB.
- **constructor can't make an environment optional.** Every `extra_envs` entry is
  installed. It does allow custom pages: `.nsi` pages on Windows (`post_install_pages`),
  compiled Installer plug-ins on macOS, nothing on Linux's `.sh`.
- **Only OpenCourant's image is published.** Puzzle's images (`containers/`) are built
  on the maintainer's machine. A fresh machine can't get MOOSE, Palace, OpenMC or
  Cardinal at all. On Windows and macOS it can't get Elmer, Code_Saturne or OpenFOAM
  either, which have no native build there (ADR 0068 decision 4's Linux machine is built
  for Windows but needs an image to fill it).
- **A missing solver fails late today.** A study on MOOSE without MOOSE gets "solver not
  found" when it runs. Settings > Solvers lists it as missing, but nothing says so while
  the study is set up, and nothing tells an agent before it tries.

## Decision

### 1. Two groups of solvers

- **Core:** CalculiX (with the PARDISO build of ADR 0051), Elmer, Code_Aster, FEniCSx,
  Code_Saturne and OpenFOAM, with the helpers (Netgen, MMG, scripts, the job runner).
  Always installed.
- **Extended:** PyNite, OpenCourant, MOOSE, Palace, OpenMC and Cardinal. Each chosen or
  not, alone or as a group.

One table in code says it all: `puzzle/solver_catalog.py`. For each solver it holds:

- its group, its name and what it adds, in words ("Explicit dynamics: impact, crash,
  waves");
- how it is provided on each system: a conda environment from an explicit list, an
  image by digest, or a release;
- its download size;
- the solvers it needs (Cardinal needs OpenMC's image, which writes its geometry);
- the external data it can use (OpenMC and Cardinal: nuclear data libraries).

Puzzle's other parts read it: the installer script, the Solvers page, the first-launch
dialog, the problems, the menus, the Advisor and the agent.

### 2. The choice is the user's, made once, changed any time

- **In the installer on Windows.** A page after the files are in place, built by
  `make_installer.py` as constructor's `post_install_pages`. It lists the six extended
  solvers with their sizes, each a tick box, an "All extended solvers" box, and under
  OpenMC and Cardinal a box "Also install the nuclear data they need". The page writes
  `<prefix>/solver-choice.json`. A silent install takes the same choice from
  `/SOLVERS=pynite,moose` or `/SOLVERS=all` (default none), and `/NUCLEARDATA=1`.
- **At first launch on macOS and Linux**, and on Windows when the installer's page was
  skipped: a dialog in Puzzle with the same boxes, before the start page. Their
  installers can't show such a page cheaply (macOS wants a compiled plug-in; Linux's
  `.sh` has none). A silent `.sh` install takes `PUZZLE_SOLVERS` and
  `PUZZLE_INSTALL_NUCLEAR_DATA` from its environment.
- **Later, from Settings > Solvers > Choose solvers…**: the same dialog. Taking a solver
  away removes its environment or image after a confirmation. `puzzle solvers --choose
  moose,palace` and `--drop moose` do the same in a terminal.
- The choice lives in `<user data dir>/solvers.json` (`chosen`, `data`, `asked`). It is
  never in a project. The installer's file is read once, on first launch, into it.

### 3. Chosen solvers are fetched by Puzzle in the background

The installer records the choice and finishes. Puzzle fetches on first launch with
progress, as it already builds PARDISO (ADR 0051) and links macOS's environments (ADR 0068
decision 10). This is `puzzle/solver_install.py`:

- **Conda environments** (PyNite) come from the explicit
  package lists the installer carries (`<prefix>/solver-lists/<name>.txt`, written from
  the lock as today's are). The app's own conda creates them from Puzzle's channel and
  conda-forge. The packages are exactly the lock's, as with the core.
- **Images** are pulled by digest: with Docker or Podman by the engine, or, on Windows
  with neither, straight into a WSL distribution of Puzzle's (ADR 0068 step 5). Puzzle
  reads the image from the registry itself, applying each layer, and `wsl --import`s the
  result, so Docker is never needed.
- **OpenCourant** keeps its route: its image where an engine answers, else its release
  zip (ADR 0085).
- **Core solvers without a native build here** (Elmer, Code_Saturne and OpenFOAM on
  Windows and macOS; Code_Aster on macOS) are fetched the same way on first launch,
  without asking: they are part of the core.
- **Order and failure.** The core goes first, then the extended solvers in the order
  chosen, each its own task. A failure (offline, disk full, WSL off) leaves that solver
  "not installed: <why>" with Retry on the Solvers page. The rest go on. Nothing
  half-installed is left: an environment or a distribution is made under a temporary
  name and renamed when complete.
- **WSL off on Windows:** an image needing it fails with "turn on WSL in Settings >
  Solvers (Turn on WSL…), then Retry"; that button's one administrator prompt is the
  user's to accept, never started by a background process.
- The state is kept in `<user data dir>/solver-install/` (per solver: queued,
  installing with its fraction, installed, failed with the reason). It is shown by a
  toast, the status bar and Settings > Solvers.

### 4. External data is offered with the solver that needs it

When OpenMC or Cardinal is chosen (in the installer, the dialog or the command), Puzzle
asks whether to install the nuclear data too. It names each library with its size:

- ENDF/B-VII.1, for fission (1.7 GB): ticked by default;
- ENDF/B-VIII.0 (3.4 GB);
- the depletion chain each needs (about 30 MB): ticked with its library.

FENDL-3.2c (fusion) and IRDFF-II (dosimetry) can't be fetched by a script. The dialog
says where to download them by hand: Settings > Solvers' Nuclear data section (ADR 0112)
installs them from the files. Declining is remembered and never asked again. A study
that later needs a missing library is refused as now (`nuclear_data_missing`), its
message naming the Solvers page.

### 5. Puzzle knows what is installed and says so before a run

`solver_catalog.state(solver)` returns one of four states, with the reason:

- installed;
- being installed (queued or downloading);
- not chosen;
- missing: its install failed, with why (and, with detection, `rows(detect=True)`: not
  found here).

It reads only the choice and the install's state files, never a container engine, so
it is cheap enough for every refresh. A source checkout (pixi) has no installer: every
solver counts as chosen there, and only detection says one is missing.

It is read by:

- **Problems:** a study whose solver isn't installed gets the warning
  `solver_not_installed`: "MOOSE isn't installed: choose it in Settings > Solvers >
  Choose solvers… (8.1 GB)". It describes this machine, not the model, so it sits beside
  the project's problems (`solver_catalog.warnings`) and blocks no other study.
  `run_study` refuses the study before writing anything (a remote host's run is not
  checked here). A shoot-out's run on such a solver is refused the same way.
- **Choosing a solver:** the New study and New analysis forms and the study's solver
  dropdown mark a solver not installed "(not installed)" or "(installing)", and
  Automatic picks an installed solver whenever one will do (`ready_first`). Choosing one
  is allowed (a project can be set up for another machine), and the warning says what
  to do.
- **The Advisor:** its Study step offers "Choose solvers…" for a study whose solver isn't
  there. It opens the dialog with that solver ticked.
- **The agent:** MCP `solvers_list` (read-only) gives each solver's state, group, size
  and what it adds; `problems` carries the warnings. A run refused for this comes back
  with the code `solver_not_installed` and the same words. The skill
  `installed-solvers` says what to tell the user. Installing is the user's to do
  (gigabytes, disk space, possibly an administrator prompt), so no tool installs.
- **Physics with only extended solvers** (explicit dynamics, electromagnetic waves,
  radiation transport, porous flow, phase field, level set, frames): adding one where no
  solver for it is installed shows a toast naming the solver to install. The physics is
  still added.

### 6. The installer script

`scripts/make_installer.py`:

- splits `EXTRA` into `CORE_ENVS` (shipped as `extra_envs`, as now) and `CHOSEN_ENVS`
  (pynite), which go in as explicit lists under `solver-lists/` (constructor's
  `extra_files`); Puzzle's own packages in them (pynitefea) are named by the published
  channel's URL when it has them;
- writes the Windows page (`solvers.nsi`) from the catalogue, with the sizes and the
  silent switches (an `.onInstSuccess` reading `/SOLVERS=` and `/NUCLEARDATA=` when
  silent);
- on Linux's `.sh`, a post-install script writes the same file from `PUZZLE_SOLVERS` and
  `PUZZLE_INSTALL_NUCLEAR_DATA` when they are set;
- leaves no extended solver inside.

The installer shrinks by PyNite's environment (Python, NumPy, SciPy and PyNite).

### 7. Images published by digest

Puzzle's images are pushed to `ghcr.io/acmeanvil` as public packages (the maintainer's
yes, 2026-12-12; each push still checked with the maintainer first): Elmer,
Code_Saturne, OpenFOAM, Code_Aster, FEniCSx, MOOSE, Palace, OpenMC and Cardinal.
`DEFAULT_IMAGES` pins each by its digest, as OpenCourant's is, and `PUBLISHED_IMAGES`
holds them all. A workflow (`.github/workflows/images.yml`, run by hand) builds and pushes
an image from `containers/<solver>` and prints the digest to pin. Licences: each image
carries its solver's licence and source offer (all GPL, LGPL, MIT or Apache-2.0); the
Licences dialog lists the images installed.

## Consequences

- The default install is the six original solvers. A user who wants radiation transport
  ticks two boxes and gets about 23 GB more in the background; nobody else pays for it.
- A missing solver is said where the study is set up, with what to do, not as a failed
  run. The agent knows the same before it proposes a study.
- Installing now needs the network for the extended solvers and, on Windows and macOS,
  for three or four core ones. ADR 0068 decision 3's "nothing downloaded at first
  launch" is overtaken for them; the core's conda environments stay inside the
  installer.
- Puzzle reads images from a registry itself on Windows without Docker: OCI manifests,
  layer whiteouts and tokens are Puzzle's code to keep right.
- Publishing images is a running duty: each solver update is a push and a new digest.

## Alternatives considered

- **Every solver inside the installer.** Over 30 GB, past NSIS's size limit, and most of
  it unused by most users. Rejected.
- **Optional `extra_envs` with constructor's own options.** constructor has no such
  option; one script's checkbox (`post_install_desc`) can't hold six choices.
- **Downloads inside the installer.** The installer would wait for gigabytes and fail
  with the network. Puzzle's background fetch already exists, with progress and Retry.
- **Choosing only at first launch, everywhere.** Simpler, but the maintainer wants the
  choice in the installer where the installer can show it (Windows).
- **Shipping Elmer, Code_Saturne and OpenFOAM as WSL root file systems inside the Windows
  installer** (ADR 0068 decision 4 as written). About 2.4 GB more would pass NSIS's
  limit. Pulled at first launch instead, with no Docker needed.

## Steps

1. The catalogue, the states and the warnings (decisions 1 and 5): problems, forms, the
   Advisor, MCP `solvers_list`, the run refusal.
2. The choice (decision 2): `solvers.json`, the dialog, Settings > Solvers > Choose
   solvers…, the command, reading `solver-choice.json` on first launch.
3. The background install (decisions 3 and 4): conda lists, engine pulls, the registry
   to WSL path, nuclear data offered.
4. The installer (decision 6): the lists, the Windows page and silent switches; built and
   installed on Windows as the installation test.
5. Publishing the images (decision 7), with the maintainer's word at the push.

Steps 1-4 built (2026-12-12). The installation test on Windows: the installer is
1.88 GB; installed silently with `/SOLVERS=pynite /NUCLEARDATA=0` in 276 s, it wrote
`solver-choice.json`, shipped the core's environments and PyNite's list only; the
installed Puzzle read the choice, listed the five unchosen solvers as not chosen,
installed PyNite from its list in 20 s (then found natively), solved the cantilever's
conduction study on CalculiX, and refused the same study on MOOSE with
`solver_not_installed` before writing anything. PyNite's list named the PyNite package
built on this machine, since the published channel lacks it yet: publish it with the
next release. MOOSE, Palace, OpenMC and Cardinal can't be fetched on another machine
until step 5.

Step 5 begun (2026-12-13): MOOSE, Palace, OpenMC and Cardinal pushed to ghcr.io/acmeanvil
from this machine (the maintainer's word: ghcr.io keeps public packages free; the largest
layer, MOOSE's, is 6.1 GB uncompressed), pinned in `DEFAULT_IMAGES` as `tag@sha256:…` (Docker
and Podman resolve it by the digest) and added to `PUBLISHED_IMAGES`, so a checkout pulls
them rather than building and `solvers.yml` pulls them too. GitHub makes a new package
private and its API can't change that: each is made public on its settings page.
`.github/workflows/images.yml` builds and pushes the others (Elmer, Code_Saturne,
OpenFOAM, Code_Aster, FEniCSx, CalculiX) when asked; Cardinal's build is past GitHub's six
hours, so it is pushed from the maintainer's machine. Code_Saturne's and Elmer's are published for
Intel and ARM Linux under one tag, each tested on its own architecture before it was pushed.
Elmer's ARM build had read a winding's DC inductance −2.04 %. The cause was the flux linkage
moving with Elmer's tree gauge on ARM's mesh, not the build. A lone open winding now takes
2W/I² (ADR 0047, amended), and both builds passed. FEniCSx's and OpenFOAM's followed for
Intel and ARM (2026-12-17; FEniCSx built from the repository's `pixi.lock`, 144 tests on
each architecture, OpenFOAM 15), and Code_Aster's for Intel alone (conda-forge has no ARM
Linux build; Apple silicon runs it through Rosetta; 249 tests). Its first push was refused
at the tag, the moment the package was made, and went through on a rerun. CalculiX's is
the one left unpublished: CalculiX runs natively everywhere.

## Decided (2026-12-12, maintainer)

- Publish Puzzle's solver images to ghcr.io/acmeanvil, pinned by digest.
- Choose in the installer's page on Windows, at first launch on macOS and Linux, and
  from Settings > Solvers everywhere.
- Fetch in Puzzle, in the background, not in the installer.
- On Windows, Elmer, Code_Saturne and OpenFOAM are pulled at first launch into Puzzle's
  WSL machine, not shipped inside.
