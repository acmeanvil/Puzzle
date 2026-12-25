# OpenMC image for Puzzle (ADR 0112 decision 9, step 1): the official openmc/openmc image
# (MIT; OpenMC 0.15.3 with DAGMC, libMesh, MPI and NJOY), pinned by digest, with what Puzzle
# adds: openmc-plasma-source pinned (ADR 0112 decision 5), and pymoab installed from the MOAB
# build the image carries but doesn't install (Puzzle writes DAGMC .h5m files with it).
# Build:  docker build -t ghcr.io/acmeanvil/puzzle-openmc:0.15.3 containers/openmc
# Puzzle mounts the job directory at /work; nuclear data is mounted read-only and named by
# OPENMC_CROSS_SECTIONS (the image's own NNDC copy has 294 K only and isn't used).
FROM docker.io/openmc/openmc@sha256:7dc2e35019dd45ec8808f5964e2721a2862e811b2f2e55b8f72b6aacc81919a6
ARG PLASMA_SOURCE_VERSION=0.9.1
# pymoab's build needs setuptools' older API (step 0: the build failed with setuptools 81).
RUN /openmc_venv/bin/pip install --no-cache-dir "setuptools<81" \
        "openmc-plasma-source==${PLASMA_SOURCE_VERSION}" \
    && cd /root/MOAB/build/pymoab \
    && /openmc_venv/bin/pip install --no-cache-dir --no-build-isolation --no-deps . \
    && /openmc_venv/bin/python -c "import openmc, openmc_plasma_source, pymoab.core" \
    && chmod a+rx /root
# The official image builds DAGMC, libMesh and MOAB under /root (LD_LIBRARY_PATH names
# /root/DAGMC/lib), and /root is closed to other users: Puzzle runs the container as the
# user on Linux and macOS (`--user`), where `import openmc.lib` failed on libdagmc.so. Root
# itself (Docker on Windows) never noticed.
# Docker on Windows runs the container as root; OpenMPI's launcher refuses root unless told.
ENV PATH=/openmc_venv/bin:$PATH \
    OMPI_ALLOW_RUN_AS_ROOT=1 \
    OMPI_ALLOW_RUN_AS_ROOT_CONFIRM=1 \
    OPENMC_CROSS_SECTIONS=/data/cross_sections.xml
RUN printf 'openmc %s (openmc-plasma-source %s)\n' \
        "$(openmc -v | sed -n 's/^OpenMC version //p')" "${PLASMA_SOURCE_VERSION}" \
        > /etc/puzzle-solver-version
WORKDIR /work
CMD ["openmc", "-v"]
