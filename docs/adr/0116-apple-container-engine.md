# 0116. Run solver images with Apple's `container` on Apple silicon

- Status: Accepted (the maintainer, 2026-12-24)
- Date: 2026-12-16

## Context

Every solver Puzzle runs in an image (ADR 0007; first on some platforms, `jobs.runtime.CONTAINER_FIRST`; published by digest, ADR 0114) goes through Docker or Podman: `ContainerRuntime` writes their command line (`run --rm --name … --label … -v folder:/work -w /work --user uid:gid -e …`), probes them with `image inspect` and `info --format`, kills and removes a run's container by name on Stop, timeout and exit (ADR 0090 package 3), and warm batches `exec` into one running container per image (ADR 0072). On a Mac both engines run every container inside one Linux VM that stays up: Docker Desktop (a paid licence at larger organisations; its VM holds a fixed share of memory, which `_engine_memory` reads) or Podman's machine.

On a Mac, Code_Aster, OpenFOAM, Elmer and Code_Saturne run only in their images, as do MOOSE, Palace, OpenMC, Cardinal and OpenCourant everywhere. A user who installs Puzzle on a Mac must install an engine before any of them runs.

Apple's `container` (github.com/apple/container, Apache-2.0; 1.8.0 on 2026-12-15) runs OCI images from any registry, ghcr.io included, each container in its own lightweight VM (Virtualization.framework) that starts in about a second. Intel images run under Rosetta (`--rosetta`), so Puzzle's Intel-only images (Code_Aster, MOOSE, OpenMC, Palace, Cardinal) run translated, not emulated. It needs Apple silicon and macOS 26; its maintainers don't support older macOS. Its command reference has the flags Puzzle writes, with differences that matter:

- `run` takes `--rm`, `--name`, `-l/--label`, `-v/--volume`, `--mount type=…,source=…,target=…,readonly`, `-w`, `-u/--user uid:gid`, `-e`, `--entrypoint`, `--arch`/`--platform`, and `-c/--cpus` and `-m/--memory` per container: each container is its own VM, so its cores and memory are set per run, not shared from one engine VM.
- `exec`, `kill`, `delete (rm)`, `list --label`, named volumes (`volume create`) and `system status` exist; there is no `docker info --format {{.MemTotal}}` equivalent, and no daemon to ask whether it answers apart from `system status`.
- It is a separate command (`container`), not a Docker-compatible one: Puzzle can't point its Docker path at it.

Not yet known, and measured before anything is built (step 0): how a solve's run time compares with Docker Desktop's on the same Mac (native ARM images and Rosetta-translated Intel ones); whether a bind mount keeps file ownership with `--user` as Docker's does, and how fast virtiofs is for solvers that write many files (OpenFOAM's time folders, Elmer's VTU series); whether `-v source:target:ro` is accepted or only `--mount …,readonly`; what a container gets when `--memory` and `--cpus` are not given; whether MPI inside one container (Elmer, Code_Aster MPI, Palace) runs as it does under Docker; and how long the first start after boot takes (`system start`).

## Decision

1. **A third engine, `container`, beside `podman` and `docker`.** `jobs.runtime.ENGINES` becomes `("container", "podman", "docker")` on macOS when the machine is Apple silicon on macOS 26 or later, and stays `("podman", "docker")` elsewhere: on such a Mac `auto` takes Apple's engine first when it is installed and its service runs, then Podman, then Docker. `PUZZLE_RUNTIME=container` (or `PUZZLE_<SOLVER>_RUNTIME`) asks for it by name, as `docker` and `podman` are asked for now. Docker and Podman stay the engines that work on every platform; nothing that runs today changes.

2. **Its own command line, through the one `ContainerRuntime`.** The runtime asks the engine how to write each piece (an `EngineCli` per engine: run, mounts read-only, user, environment, labels, probe, kill and remove, exec, memory) rather than growing `if engine == …` branches. For `container`:
   - each run passes `--cpus` and `--memory`: the cores are Settings > Solvers > Cores per run (`thread_environment`, already passed as variables), the memory what `Runtime.memory` gives a solve (ADR 0090; Code_Aster's export reads it) up to the Mac's physical memory less a reserve, so no container starts with too little;
   - Intel-only images run with `--rosetta` (and `--arch amd64`), chosen from the image's platforms;
   - read-only mounts use `--mount type=bind,source=…,target=…,readonly` unless step 0 shows `:ro` is accepted;
   - `available` is `image inspect` (or `image list`), the engine's liveness `system status`, `memory` the Mac's own (no shared VM to read).

3. **Found where its installer puts it.** `ENGINE_DIRS` gains `/usr/local/bin` (already listed, where its `.pkg` installs `container`), so an app started from the Dock finds it. The service is started by the user (`container system start`) or by Puzzle when a run needs it, asked once and remembered (Settings > Solvers), never silently.

4. **Warm batches and Stop work the same.** A warm batch (ADR 0072) starts one container per image and `exec`s each point into it; a run's container is named, labelled, killed and removed on Stop, timeout and exit; the job runner (ADR 0067) cancels it by name. Each of these is tested on the new engine before it is claimed.

5. **Images unchanged.** The same images on ghcr.io, pinned by digest (ADR 0114). Images built for ARM run natively, Intel-only ones under Rosetta; publishing ARM builds where the solver allows (ADR 0114 decision 7) matters more with this engine, not less.

6. **Shown and explained.** Settings > Solvers' rows say which engine a solver runs in (`puzzle solvers` too); the Solvers page offers Apple's engine on a Mac that can run it and has no engine yet, with a line on Docker's licence and Podman as the alternatives; `solver_images.hint` names it; the skill `installed-solvers` and the guide's section on how solvers run explain the choice; MCP `solvers_list` reports the engine.

7. **Claimed only when measured.** Steps: 0 measurements on the maintainer's Apple silicon Mac against Docker Desktop (the open questions above; Elmer's and Code_Saturne's integration tests on both engines; a warm sweep; Stop mid-solve); 1 the engine (`EngineCli`, `ENGINES` by platform, probes, kill, memory) with unit tests on recorded command lines; 2 warm batches and the job runner; 3 Settings, the Solvers page, help, skill; 4 the solver test files that run in images (Elmer, Code_Saturne, Code_Aster, OpenFOAM, MOOSE, Palace, OpenMC, OpenCourant) passing with `PUZZLE_RUNTIME=container`, recorded in this ADR. GitHub's macOS runners have no virtualization for it, so these runs are local.

   Step 0's measurements are `scripts/measure_container_engine.py` (2026-12-24): run on the Mac with Docker Desktop running and `container system start` done, it answers each open question above on both engines (service start, cold and warm starts, default cores and memory, ownership with `--user`, `-v …:ro` and `--mount …,readonly`, small- and large-file writes through the mount, MPI in one container, LE1 on Elmer natively and Code_Aster under Rosetta, timed and compared) and writes them to `container-engine.json`, recorded here before step 1.

## Consequences

- A Mac user on Apple silicon and macOS 26 runs every image solver with a free tool from Apple, without Docker Desktop's licence or an always-on VM; Intel-only images run under Rosetta rather than QEMU.
- Each container's memory and cores are Puzzle's to set: a run that asks too little fails where Docker's shared VM would have lent it more, so `Runtime.memory` must be right for every solver that reads it.
- A third engine is a third set of command lines to keep working as `container` changes; recorded command lines in tests catch Puzzle's side, and the step-4 runs are repeated on a new `container` release before Puzzle's pin of it in docs moves.
- Intel Macs and macOS 15 keep Docker or Podman; the Solvers page must say so rather than offer an engine that can't run.
- CI can't run it: GitHub's Macs don't nest virtualization, so this engine is checked on the maintainer's Mac only.

## Alternatives considered

- **Replace Docker and Podman with `container` on macOS.** It leaves out Intel Macs and macOS before 26, and it is the youngest of the three; keeping all three costs a small command-line table.
- **Point Puzzle's Docker path at a Docker-compatible shim over `container`.** No such shim is Apple's; a third-party one adds a layer whose gaps (exec, labels, info) would show up as Puzzle's bugs.
- **Podman only, as the free engine.** Already supported and free, but its machine is one shared VM like Docker Desktop's, and it runs Intel images through QEMU unless set up for Rosetta; `container` is simpler for a Mac user and native.
- **Native Mac builds instead of images.** Wanted where they exist (CalculiX, FEniCSx run natively already), but Code_Aster, OpenFOAM, MOOSE, Palace and OpenMC have no maintained macOS builds; images stay the way they reach a Mac.
