# Cardinal image for Puzzle (ADR 0112 decision 8): OpenMC inside MOOSE (LGPL-2.1), built
# from source at a pinned release with OpenMC and DAGMC on and NekRS off. Cardinal has no
# binary, package or published image (v0.1 removed its Dockerfile), so Puzzle builds one,
# following Cardinal's "without conda" route: PETSc, libMesh and WASP from Cardinal's own
# MOOSE submodule, then `make`. Only the public submodules it needs are fetched (moose,
# openmc, DAGMC, moab, nuclear_data, embree, double-down); BISON, SAM and Sockeye are
# access-controlled, NekRS is off. DAGMC tracks through Double-Down (Embree's ray tracing).
# Modules built in (Cardinal's Makefile): heat transfer, solid mechanics, Navier-Stokes,
# fluid and solid properties, ray tracing, reactor, stochastic tools, subchannel,
# thermal hydraulics.
# Build:  docker build -t ghcr.io/acmeanvil/puzzle-cardinal:0.1 containers/cardinal
#         (JOBS defaults to 14; --build-arg JOBS=N to change)
# Built locally in ADR 0112 step 0, then by .github/workflows/solvers.yml; publishing it
# waits for the maintainer's word, as Palace's and MOOSE's.
# Puzzle mounts the job directory at /work and runs `cardinal-opt -i job.i`; nuclear data
# is mounted read-only and named by OPENMC_CROSS_SECTIONS (none is baked in).
ARG CARDINAL_TAG=v0.1
ARG JOBS=14
# openmc-plasma-source pinned as in route A's environment (ADR 0112 decision 5).
ARG PLASMA_SOURCE_VERSION=0.9.1

FROM ubuntu:24.04
ARG CARDINAL_TAG
ARG JOBS
ARG PLASMA_SOURCE_VERSION
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential gfortran cmake git ca-certificates curl pkg-config \
        autoconf automake libtool m4 bison flex \
        libopenmpi-dev openmpi-bin zlib1g-dev libpng-dev libeigen3-dev \
        python3 python3-dev python3-venv python3-pip python3-yaml python3-packaging \
        python3-jinja2 python-is-python3 rsync \
    && rm -rf /var/lib/apt/lists/*

ENV CC=mpicc CXX=mpicxx FC=mpif90 F77=mpif77 \
    METHOD=opt \
    JOBS=${JOBS} LIBMESH_JOBS=${JOBS} MOOSE_JOBS=${JOBS} \
    ENABLE_NEK=false ENABLE_OPENMC=yes ENABLE_DAGMC=yes \
    NEKRS_HOME=/opt/cardinal/install \
    OMPI_ALLOW_RUN_AS_ROOT=1 OMPI_ALLOW_RUN_AS_ROOT_CONFIRM=1 \
    OMPI_MCA_rmaps_base_oversubscribe=1

# Cardinal at its tag, and only the submodules this image uses (at the tag's commits).
RUN git clone --depth 1 --branch ${CARDINAL_TAG} https://github.com/neams-th-coe/cardinal.git /opt/cardinal \
    && cd /opt/cardinal \
    && git submodule update --init --depth 1 contrib/moose contrib/openmc contrib/DAGMC contrib/moab \
    && git -C contrib/openmc submodule update --init --recursive --depth 1

WORKDIR /opt/cardinal
# PETSc (with the HDF5 OpenMC links against), libMesh and WASP from MOOSE's own scripts,
# each its own layer so a later failure doesn't rebuild the earlier ones.
RUN ./contrib/moose/scripts/update_and_rebuild_petsc.sh
# libMesh requires XDR, which Ubuntu 24.04's glibc no longer has: libtirpc gives it. (Its
# own layer after PETSc's, so adding it didn't rebuild PETSc; step 0 found it missing.)
RUN apt-get update && apt-get install -y --no-install-recommends libtirpc-dev \
    && rm -rf /var/lib/apt/lists/*
RUN ./contrib/moose/scripts/update_and_rebuild_libmesh.sh
RUN ./contrib/moose/scripts/update_and_rebuild_wasp.sh

# nuclear_data (header-only, LGPL-2.1): Cardinal's make stops without it when OpenMC is on
# (config/check_deps.mk). Its own layer so adding it didn't rebuild PETSc and libMesh;
# step 0 found it missing.
RUN git submodule update --init --depth 1 contrib/nuclear_data

# Embree and Double-Down: DAGMC's ray tracing on Embree, which Cardinal recommends for
# meshed geometry. Without it DAGMC tracked about 4.4 million particles an hour on four
# threads, a fifth of route A's speed (ADR 0112 step 6). Their own layer, after
# libMesh's, so adding them didn't rebuild PETSc and libMesh. MOAB's MOABConfig.cmake
# gives MOAB_LIBRARIES as one string, "-L<lib> -lMOAB " with a trailing space, which
# CMake 3.28 refuses as a link item (CMP0004, NEW under Double-Down's minimum of 3.4):
# split into arguments after Double-Down finds MOAB. Double-Down compiles with
# -march=native, which tied the image to the machine that built it: on GitHub's Linux
# machines DAGMC died with an illegal instruction building its trees (2026-12-28). It
# adds -mavx2 itself, so x86-64-v3 (AVX2, FMA) asks nothing more of a user's CPU.
RUN git submodule update --init --depth 1 contrib/embree contrib/double-down \
    && sed -i '/^find_package(MOAB REQUIRED/a separate_arguments(MOAB_LIBRARIES UNIX_COMMAND "${MOAB_LIBRARIES}")' \
        contrib/double-down/CMakeLists.txt \
    && grep -q '^separate_arguments(MOAB_LIBRARIES' contrib/double-down/CMakeLists.txt \
    && sed -i 's/-march=native/-march=x86-64-v3/g' contrib/double-down/CMakeLists.txt \
    && ! grep -q 'march=native' contrib/double-down/CMakeLists.txt

# Cardinal, OpenMC and DAGMC (and MOAB, Embree, Double-Down). HDF5_ROOT: PETSc's downloaded HDF5, as Cardinal's
# Apptainer recipe does. Object files go in the same layer they're made in.
# CPLUS_INCLUDE_PATH: MOAB's installed Matrix3.hpp includes "Eigen/Dense", but the
# eigen3 include directory MOAB found isn't passed on to DAGMC, which builds against
# MOAB's headers (step 0: DAGMC stopped on "Eigen/Dense: No such file").
RUN export PETSC_DIR=/opt/cardinal/contrib/moose/petsc PETSC_ARCH=arch-moose \
    && export HDF5_ROOT=${PETSC_DIR}/${PETSC_ARCH} \
    && export CPLUS_INCLUDE_PATH=/usr/include/eigen3 \
    && make -j${JOBS} MAKEFLAGS=-j${JOBS} ENABLE_DOUBLE_DOWN=yes \
    && test -x cardinal-opt \
    && find /opt/cardinal -name '*.o' -delete

# OpenMC's Python API (the same commit as the one built in) and the plasma source, for
# writing models and reading statepoints inside the image.
RUN python3 -m venv --system-site-packages /opt/venv \
    && /opt/venv/bin/pip install --no-cache-dir ./contrib/openmc \
        "openmc-plasma-source==${PLASMA_SOURCE_VERSION}"

ENV PATH=/opt/cardinal:/opt/cardinal/install/bin:/opt/venv/bin:$PATH \
    LD_LIBRARY_PATH=/opt/cardinal/install/lib:/opt/cardinal/contrib/moose/petsc/arch-moose/lib \
    OPENMC_CROSS_SECTIONS=/data/cross_sections.xml
RUN printf 'cardinal %s (openmc %s, moose %s, double-down %s)\n' "${CARDINAL_TAG}" \
        "$(git -C contrib/openmc describe --tags --always)" \
        "$(git -C contrib/moose rev-parse --short HEAD)" \
        "$(git -C contrib/double-down describe --tags --always)" > /etc/puzzle-solver-version
WORKDIR /work
CMD ["cardinal-opt", "--version"]
