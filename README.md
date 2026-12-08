# pLannotate API

A small web API to annotate plasmid sequences with [pLannotate](https://github.com/mmcguffi/pLannotate).
It is used by [OpenCloning](https://github.com/OpenCloning/OpenCloning) to annotate sequences, but works
on its own too.

It has one endpoint, `POST /annotate`: send it a GenBank, FASTA or SnapGene (`.dna`) file with one
sequence, and it returns the GenBank file annotated by pLannotate. The interactive docs are at `/docs`.

## Running it with Docker

The easiest way. The image includes pLannotate, BLAST, DIAMOND, Infernal and the databases:

```bash
docker run --rm -p 8000:8000 manulera/plannotate-api-v2
```

The image is built for amd64 only, because bioconda has no arm64 build of BLAST. On an Apple Silicon
Mac, Docker runs it under emulation (add `--platform linux/amd64`), which is slower.

To annotate a file:

```bash
curl -F "file=@pUC19.gb" "http://localhost:8000/annotate" -o pUC19_annotated.gb
```

Query parameters:

| parameter  | default | what it does                                                                    |
| ---------- | ------- | ------------------------------------------------------------------------------- |
| `circular` | `false` | treat the sequence as circular (a GenBank file marked circular is treated so anyway) |
| `fast`     | `false` | faster, lower-coverage search (SnapGene and FPbase databases only)              |

The features of the uploaded file are not kept: the result has only those found by pLannotate.

## Settings

Environment variables (`docker run -e ...`):

| variable                | default                  | what it does                                                                    |
| ----------------------- | ------------------------ | ------------------------------------------------------------------------------- |
| `PLANNOTATE_WORKERS`    | `2`                      | annotations run at the same time; other requests wait for their turn            |
| `PLANNOTATE_CORES`      | `1`                      | cores that each annotation uses                                                 |
| `PLANNOTATE_TIMEOUT`    | `300`                    | seconds an annotation may run; then it is stopped and the request fails (504)  |
| `MAX_SEQUENCE_LENGTH`   | `20000`                  | longest sequence accepted, in bases                                             |
| `PLANNOTATE_EXECUTABLE` | `plannotate` on the PATH | the pLannotate command                                                          |

## Running it without Docker

The API runs pLannotate as a command (`plannotate batch`), so it needs pLannotate with its databases,
and BLAST, DIAMOND and Infernal, on the `PATH`. pLannotate is not on PyPI, so it is not a dependency of
this package.

```bash
# BLAST, DIAMOND and Infernal (the versions pLannotate uses), e.g. with conda / mamba / micromamba
mamba env create -f environment.yml
mamba activate plannotate-api-tools
# The API and pLannotate (the version in uv.lock), then the pLannotate databases
uv sync
uv run plannotate setupdb
# Serve on http://localhost:8000
uv run plannotate-api
```

The API itself is also on PyPI (`pip install plannotate-api`). It then needs a `plannotate` command
installed separately (see the [pLannotate installation instructions](https://github.com/mmcguffi/pLannotate#installation)),
or set `PLANNOTATE_EXECUTABLE` to it.

## Development

Dependencies are managed with [uv](https://docs.astral.sh/uv/). `uv sync` installs the API, the
development tools and pLannotate (the `plannotate` dependency group, locked in `uv.lock` but not part
of the published package).

```bash
uv sync
uv run pre-commit install
# Tests that do not need pLannotate (it is replaced by a fake command)
uv run pytest -m "not integration"
# All tests: needs BLAST, DIAMOND and Infernal on the PATH, and `uv run plannotate setupdb`
uv run pytest
```

The version of pLannotate is set in `[tool.uv.sources]` of `pyproject.toml`. To update it, change the
`rev` there and run `uv lock`.

## Releases

Releases are made with [release-please](https://github.com/googleapis/release-please), from the
[conventional commit](https://www.conventionalcommits.org/) titles of the pull requests (they are
squash-merged). Each push to `master` updates the release pull request; merging it tags the version,
publishes the package to PyPI and the Docker image to Docker Hub.
