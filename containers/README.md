# Solver container images

One image per solver and version (ADR 0007). Puzzle mounts each job's directory at `/work`, runs the solver command there as the current user, and reads the results back from the same directory.

| Solver | Directory | Default image |
| --- | --- | --- |
| CalculiX | [calculix/](calculix/Dockerfile) | `ghcr.io/acmeanvil/puzzle-calculix:2.23` |
| Elmer | [elmer/](elmer/Dockerfile) | `ghcr.io/acmeanvil/puzzle-elmer:26.2` |
| Code_Aster | [code_aster/](code_aster/Dockerfile) | `ghcr.io/acmeanvil/puzzle-code-aster:18.1` (macOS; Linux and Windows run it natively) |
| Code_Saturne | [code_saturne/](code_saturne/Dockerfile) | `ghcr.io/acmeanvil/puzzle-code-saturne:9.2` (built from source; no conda-forge or current distro package) |
| OpenFOAM | [openfoam/](openfoam/Dockerfile) | `ghcr.io/acmeanvil/puzzle-openfoam:2412` (OpenCFD's Ubuntu packages; conda-forge has linux-64 only) |
| MOOSE | [moose/](moose/Dockerfile) | `ghcr.io/acmeanvil/puzzle-moose:2026.08.15` (ADR 0111: a thin layer over the official `idaholab/moose`, pinned by digest, 8.0 GB; its entrypoint runs the command through a login shell) |
| Palace | [palace/](palace/Dockerfile) | `ghcr.io/acmeanvil/puzzle-palace:0.20.0` (ADR 0111: built from source with Palace's superbuild, about 25 min, 1.1 GB) |
| OpenMC | [openmc/](openmc/Dockerfile) | `ghcr.io/acmeanvil/puzzle-openmc:0.15.3` (ADR 0112: a thin layer over the official `openmc/openmc`, pinned by digest, adding openmc-plasma-source 0.9.1 and pymoab; 8.4 GB; Windows' route, as conda-forge has no Windows OpenMC; also where nuclear data is processed with NJOY when no native OpenMC is here) |
| Cardinal | [cardinal/](cardinal/Dockerfile) | `ghcr.io/acmeanvil/puzzle-cardinal:0.1` (ADR 0112: OpenMC inside MOOSE, built from source at v0.1 with OpenMC and DAGMC on, NekRS off; about 20 min after PETSc, 13.9 GB; no nuclear data inside, a library is mounted and named by `OPENMC_CROSS_SECTIONS`) |
| FEniCSx | [fenicsx/](fenicsx/Dockerfile) | `ghcr.io/acmeanvil/puzzle-fenicsx:0.11` (the locked linux-64 `fenicsx` pixi environment: PETSc with MUMPS and SLEPc, which conda-forge has no Windows build of) |

Status: every image but CalculiX's is published on ghcr.io/acmeanvil and pinned by digest in `jobs.runtime.DEFAULT_IMAGES` (ADR 0114): Elmer, Code_Saturne, FEniCSx and OpenFOAM for Intel and ARM Linux and Code_Aster for Intel, each built and tested by `.github/workflows/images.yml` before it was pushed; MOOSE, Palace, OpenMC and Cardinal pushed from the maintainer's machine. Puzzle pulls a published image when a solve needs it. Elmer's is built without MUMPS because Debian trixie doesn't package ParMETIS. To build one locally (a published image is pulled, never built, by `puzzle solvers --image`):

```sh
docker build -t ghcr.io/acmeanvil/puzzle-calculix:2.23 containers/calculix
docker build -t ghcr.io/acmeanvil/puzzle-elmer:26.2 containers/elmer
docker build -t ghcr.io/acmeanvil/puzzle-code-aster:18.1 containers/code_aster
docker build -t ghcr.io/acmeanvil/puzzle-code-saturne:9.2 containers/code_saturne   # ~10 min
docker build -t ghcr.io/acmeanvil/puzzle-openfoam:2412 containers/openfoam
docker build -t ghcr.io/acmeanvil/puzzle-moose:2026.08.15 containers/moose     # pulls the 8 GB official image
docker build -t ghcr.io/acmeanvil/puzzle-palace:0.20.0 containers/palace     # ~25 min
docker build -t ghcr.io/acmeanvil/puzzle-openmc:0.15.3 containers/openmc     # pulls the 8.4 GB official image
docker build -t ghcr.io/acmeanvil/puzzle-cardinal:0.1 containers/cardinal   # PETSc, libMesh, then Cardinal; 14 jobs
docker build -f containers/fenicsx/Dockerfile -t ghcr.io/acmeanvil/puzzle-fenicsx:0.11 .   # from the repo root: it reads pixi.lock
```

On Windows, "auto" tries the images of FEniCSx, Elmer and Code_Aster before a native install (`CONTAINER_FIRST` in `src/puzzle/jobs/runtime.py`, with the measurements): the Windows FEniCSx has no PETSc, the Windows Elmer build crashed on 19 of 31 integration tests, and Code_Aster ran 10-23 % faster in its image. CalculiX stays native (its image was about 1.4x slower). Without the image or a running engine, the native install is used as before. Docker on Windows runs containers as root, so the images that launch OpenMPI allow it (`OMPI_ALLOW_RUN_AS_ROOT`).

## Choosing how solvers run

| Variable | Effect |
| --- | --- |
| `PUZZLE_RUNTIME` | `auto` (default: native if installed, else a local container image), `native`, `docker` or `podman` |
| `PUZZLE_<SOLVER>_RUNTIME` | The same, for one solver |
| `PUZZLE_<SOLVER>_IMAGE` | Use another image, e.g. `PUZZLE_CALCULIX_IMAGE=local/ccx:dev` |
| `PUZZLE_SOLVER_PATH` | Extra directories searched for native solver executables |
| `PUZZLE_<SOLVER>_PATH` | A solver's own install, searched first (ADR 0111: `PUZZLE_MOOSE_PATH` the folder holding `combined-opt`, `PUZZLE_PALACE_PATH` the one holding `palace`) |

The long-term goal is to ship Puzzle itself as a prepackaged container (or set of containers) so users install it with minimal effort. How that is packaged is still open.
