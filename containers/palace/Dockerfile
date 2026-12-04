# Palace image for Puzzle (ADR 0111): full-wave 3D electromagnetics on MFEM, Apache-2.0,
# built from source at a pinned release with its own superbuild (MFEM, libCEED, hypre,
# SuperLU_DIST, MUMPS, PETSc/SLEPc, GSLIB, SUNDIALS; static, so the runtime stage needs
# only the compilers' and MPI's shared libraries).
# Build:  docker build -t ghcr.io/acmeanvil/puzzle-palace:0.20.0 containers/palace
# Built locally and by .github/workflows/solvers.yml; publishing it to a registry waits
# for the maintainer's word (ADR 0111 decision 2).
# Puzzle mounts the job directory at /work and runs `palace -np P config.json`.
ARG PALACE_TAG=v0.20.0

FROM debian:trixie-slim AS build
ARG PALACE_TAG
RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential gfortran cmake git ca-certificates python3 pkg-config \
        libopenblas-dev libopenmpi-dev openmpi-bin zlib1g-dev libunwind-dev \
    && rm -rf /var/lib/apt/lists/*
RUN git clone --depth 1 --branch ${PALACE_TAG} https://github.com/awslabs/palace.git /src
# MAGMA is libCEED's GPU backend: off on a CPU image. MUMPS beside SuperLU_DIST, since
# Palace picks its direct solver by problem and either may suit.
RUN cmake -S /src -B /build \
        -DCMAKE_BUILD_TYPE=Release \
        -DCMAKE_INSTALL_PREFIX=/opt/palace \
        -DBLA_VENDOR=OpenBLAS \
        -DPALACE_WITH_MAGMA=OFF \
        -DPALACE_WITH_MUMPS=ON \
        -DPALACE_GIT_COMMIT_ID=${PALACE_TAG} \
    && cmake --build /build -j"$(nproc)"

FROM debian:trixie-slim
ARG PALACE_TAG
RUN apt-get update && apt-get install -y --no-install-recommends \
        libgfortran5 libopenblas0-serial libopenmpi40 openmpi-bin zlib1g libunwind8 \
        libgomp1 \
    && rm -rf /var/lib/apt/lists/*
COPY --from=build /opt/palace /opt/palace
ENV PATH=/opt/palace/bin:$PATH
# Docker on Windows runs the container as root; OpenMPI's launcher refuses root unless
# told (as Elmer's image).
ENV OMPI_ALLOW_RUN_AS_ROOT=1 \
    OMPI_ALLOW_RUN_AS_ROOT_CONFIRM=1
RUN echo "${PALACE_TAG}" > /etc/puzzle-solver-version
WORKDIR /work
