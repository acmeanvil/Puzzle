# MOOSE image for Puzzle (ADR 0111): the official idaholab/moose image (LGPL-2.1, Rocky
# Linux 8, every module in `combined-opt`), pinned by digest, with an entrypoint that
# runs the given command after reading MOOSE's environment. The official one is
# `bash -l -c` with the command as one string, which Puzzle's runtimes (argv lists, warm
# containers' `docker exec` behind the image's entrypoint) don't pass. /opt/moose/bin, MPI
# and PETSc are set by the Apptainer environment the image was converted from
# (/.singularity.d/env/90-environment.sh), which root's login shell reads but another
# user's doesn't: Puzzle runs the container as the user on Linux and macOS (`--user`,
# HOME=/tmp), where a login shell left `combined-opt` off the path. So it is read here.
# Build:  docker build -t ghcr.io/acmeanvil/puzzle-moose:2026.08.15 containers/moose
# Puzzle mounts the job directory at /work and runs `sh run.sh` (combined-opt -i job.i).
FROM docker.io/idaholab/moose@sha256:47fc6c5bff5e86869e7c467f999e9585ece13af9ffd1f580fef5369728a93452
# Docker on Windows runs the container as root; OpenMPI's launcher refuses root unless
# told (as Elmer's and Palace's images).
ENV OMPI_ALLOW_RUN_AS_ROOT=1 \
    OMPI_ALLOW_RUN_AS_ROOT_CONFIRM=1
RUN echo "moose snapshot-20-10-27-55473-g167ee97da2 (image 2026-08-15)" > /etc/puzzle-solver-version
ENTRYPOINT ["/bin/bash", "-c", ". /.singularity.d/env/90-environment.sh; exec \"$@\"", "puzzle"]
CMD ["combined-opt", "--version"]
WORKDIR /work
