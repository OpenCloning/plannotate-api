# pLannotate API
# https://github.com/OpenCloning/plannotate-api
#
# Production: docker build -t plannotate-api .
#
# The image has the API, pLannotate (the version in uv.lock), BLAST, DIAMOND and Infernal (the versions in
# environment.yml) and the pLannotate databases. It is distroless: no shell or package manager. To get a busybox
# shell when troubleshooting, build locally with the runtime tag changed to debug-nonroot.
#
# Built for linux/amd64 and linux/arm64 (e.g. Apple Silicon Macs): docker build --platform linux/arm64 ...
#
# Base images are pinned by digest (multi-arch index) for reproducible builds; Dependabot (docker ecosystem) bumps
# the digests.

# TOOLS — DIAMOND and Infernal from bioconda, in /opt/tools. Conda environments only need glibc and libstdc++ from
# the system (the rest is in the environment), so the runtime stage can copy it as is.
FROM mambaorg/micromamba:2.4.0@sha256:10bd2dd2e7bfae77e529c76a71f4126c222d74e99b908abc6e210da9eda0f6af AS tools

COPY environment.yml /tmp/environment.yml
# The image runs as mambauser, which cannot write to /opt. Only this stage runs as root; the runtime does not.
USER root
# BLAST comes from NCBI instead (see the blast stage): bioconda has no linux/arm64 build of the version we use
RUN grep -v -- '- blast=' /tmp/environment.yml > /tmp/environment-no-blast.yml \
    && micromamba create --yes --prefix /opt/tools --file /tmp/environment-no-blast.yml \
    && micromamba clean --all --yes \
    # Only the binaries pLannotate runs (and their libraries) are needed: drop the conda metadata and headers
    && rm -rf /opt/tools/conda-meta /opt/tools/include /opt/tools/share/man /opt/tools/share/doc

# BLAST — blastn (the only BLAST program pLannotate runs to annotate) from NCBI's builds, which exist for both
# architectures. Same version as in environment.yml (checked below), and gives the same annotations as bioconda's.
FROM debian:bookworm-slim@sha256:e67eeead736ff7bbe258ef088bff683635c561b1fcfefad0806c1df4ab49ce0e AS blast

# Set by docker buildx: amd64 or arm64
ARG TARGETARCH
ARG BLAST_VERSION=2.17.0
# sha256sum of ncbi-blast-<version>+-<x64|aarch64>-linux.tar.gz: update them with BLAST_VERSION
ARG BLAST_SHA256_AMD64=3888112d8207831aa47371d93583c601f058f88b5db22dc782438b039a3a411b
ARG BLAST_SHA256_ARM64=cb9ac252a1ac8767d90b0bf0a38486f3cb94f71ef9b6b8d194ded19b30250daf

# curl to download, and the libraries blastn needs that the base image lacks (it has libz, libbz2 and libzstd):
# libgomp, and libsqlite3 for NCBI's arm64 build
RUN apt-get update \
    && apt-get install -y --no-install-recommends curl ca-certificates libgomp1 libsqlite3-0 \
    && rm -rf /var/lib/apt/lists/*

COPY environment.yml /tmp/environment.yml
RUN grep -q -- "- blast=${BLAST_VERSION}\$" /tmp/environment.yml \
    || { echo "BLAST_VERSION ${BLAST_VERSION} is not the version in environment.yml" >&2; exit 1; }

RUN case "${TARGETARCH}" in \
        amd64) ncbi_arch=x64; sha256="${BLAST_SHA256_AMD64}" ;; \
        arm64) ncbi_arch=aarch64; sha256="${BLAST_SHA256_ARM64}" ;; \
        *) echo "Unsupported architecture: ${TARGETARCH}" >&2; exit 1 ;; \
    esac \
    && archive="ncbi-blast-${BLAST_VERSION}+-${ncbi_arch}-linux.tar.gz" \
    && curl -fsSL -o "/tmp/${archive}" "https://ftp.ncbi.nlm.nih.gov/blast/executables/blast+/${BLAST_VERSION}/${archive}" \
    && echo "${sha256}  /tmp/${archive}" | sha256sum -c - \
    && mkdir -p /opt/blast/bin \
    && tar -xzf "/tmp/${archive}" -C /opt/blast/bin --strip-components=2 "ncbi-blast-${BLAST_VERSION}+/bin/blastn" \
    && rm "/tmp/${archive}"

# The libraries blastn needs, except those of the distroless runtime (glibc, libstdc++ and libgcc_s), as ldd lists
# them: they differ between NCBI's builds (the arm64 one also needs libsqlite3 and libzstd). Copied to the runtime
# stage below, keeping their path (/usr/lib/<arch>-linux-gnu/). Same Debian release as the runtime
# (bookworm = debian12). The build fails if blastn needs a library that is not installed.
RUN ldd /opt/blast/bin/blastn \
    && if ldd /opt/blast/bin/blastn | grep -q 'not found'; then \
        echo "blastn needs libraries that are not installed: add them to apt-get install above" >&2; exit 1; \
    fi \
    && mkdir /runtime-libs \
    && ldd /opt/blast/bin/blastn | awk '$2 == "=>" && $3 ~ /^\// {print $1}' \
       | grep -vE '^(libc|libm|libdl|libpthread|libresolv|librt|libstdc\+\+|libgcc_s)\.so' \
       | while read -r library; do \
           cp -L --parents "/usr/lib/$(uname -m)-linux-gnu/${library}" /runtime-libs/ || exit 1; \
       done \
    && find /runtime-libs -type f

# BUILDER — Python, the API and pLannotate, and the pLannotate databases
# Plain Debian, not a python image: Python comes from uv (see UV_PYTHON below), so the Python in a python:* image
# would be unused, and Dependabot would open pull requests to bump it. Same Debian release as the runtime.
FROM debian:bookworm-slim@sha256:e67eeead736ff7bbe258ef088bff683635c561b1fcfefad0806c1df4ab49ce0e AS builder

# git, to install pLannotate from its repository (it is not on PyPI), and ca-certificates, to clone it and to
# download the databases over HTTPS. Only in the builder stage.
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates git && rm -rf /var/lib/apt/lists/*

RUN useradd -m -s /bin/bash app
USER app
WORKDIR /home/app

ENV UV_COMPILE_BYTECODE=1

# Keep in sync with the uv version in .github/actions/setup-python
COPY --from=ghcr.io/astral-sh/uv:0.13.7@sha256:96f40d3904aad8d0bd010539001d36c8e2188b981e1334471a90c4a1d93bb490 /uv /uvx /usr/local/bin/

# Python itself comes from uv (python-build-standalone), installed under /home/app/python, so that the runtime
# stage can copy the interpreter together with the venv (its bin/python is a symlink to it). It only needs glibc.
ENV UV_PYTHON_INSTALL_DIR="/home/app/python"
ENV UV_PYTHON_PREFERENCE=only-managed
# The Python version of the image
ENV UV_PYTHON=3.12

# The standalone interpreter ships pip (and ensurepip's bundled wheel), which are not needed to run and show up
# in vulnerability scans. The venv has no pip (uv sync does not add it).
RUN uv python install \
    && rm -rf $UV_PYTHON_INSTALL_DIR/cpython-*/lib/python3*/site-packages/pip* \
       $UV_PYTHON_INSTALL_DIR/cpython-*/lib/python3*/ensurepip

ENV VIRTUAL_ENV="/home/app/venv"
ENV UV_PROJECT_ENVIRONMENT=$VIRTUAL_ENV
ENV PATH="$VIRTUAL_ENV/bin:$PATH"

COPY pyproject.toml uv.lock README.md LICENSE ./
COPY src src
# The API and pLannotate, without the development tools
RUN uv sync --frozen --no-default-groups --no-editable

# The pLannotate databases, in the pLannotate package of the venv. The checksum of the download is checked:
# update it when pLannotate's database bundle changes (sha256sum of plannotate-databases-v<N>.tar.gz)
ARG PLANNOTATE_DATABASE_SHA256=50b958f1e55119659a5df0eaafbbdfb0f34d29e3e48c8cdb8a50f9a344095589
RUN PLANNOTATE_DATABASE_SHA256=${PLANNOTATE_DATABASE_SHA256} plannotate setupdb

# RUNTIME
# cc = glibc + libstdc++/libgcc (needed by the conda tools and compiled wheels like numpy), plus ca-certificates
# and tzdata. Same Debian release as the builder (bookworm).
FROM gcr.io/distroless/cc-debian12:nonroot@sha256:9dac0a79194e45a7da0158a9c6da57b217585af0786db3845d1f0ec1a0dd182f AS production

WORKDIR /home/app
# Owned by root, so that the nonroot user that runs the API cannot modify them. Same paths as in the builder:
# the venv's python symlink points to the interpreter, and its scripts (plannotate) to the venv's python.
COPY --from=tools --chown=0:0 /opt/tools /opt/tools
COPY --from=blast --chown=0:0 /opt/blast /opt/blast
COPY --from=blast /runtime-libs/ /
COPY --from=builder --chown=0:0 /home/app/python /home/app/python
COPY --from=builder --chown=0:0 /home/app/venv /home/app/venv
ENV VIRTUAL_ENV="/home/app/venv"
ENV PATH="$VIRTUAL_ENV/bin:/opt/blast/bin:/opt/tools/bin:$PATH"
USER nonroot

# Fail the build (not the running container) if a tool or the databases cannot be used. Exec form, since there
# is no shell.
RUN ["blastn", "-version"]
RUN ["diamond", "version"]
RUN ["cmscan", "-h"]
RUN ["python", "-c", "from plannotate._package_data import databases_exist; assert databases_exist()"]

EXPOSE 8000

# The app, the port (8000) and the logs are set in gunicorn_conf
CMD ["gunicorn", "-c", "python:plannotate_api.observability.gunicorn_conf"]
