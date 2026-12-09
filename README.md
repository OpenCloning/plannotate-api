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

The image is built for amd64 (Intel and AMD processors) and arm64 (e.g. Apple Silicon Macs): Docker picks the
right one. BLAST comes from NCBI's builds in both, DIAMOND and Infernal from bioconda.

To run the container with a read-only root filesystem (`--read-only`, or `read_only: true` in docker compose),
give it a writable `/tmp`, e.g. `--tmpfs /tmp` (`tmpfs: [/tmp]` in docker compose). The API writes temporary files
there: uploads larger than 1 MB while they are received, the socket of the server that starts the annotation
processes, and the query and results files of each BLAST, DIAMOND and Infernal search.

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

| variable                   | default | what it does                                                                   |
| -------------------------- | ------- | ------------------------------------------------------------------------------ |
| `PLANNOTATE_WORKERS`       | `2`     | annotations run at the same time; other requests wait for their turn           |
| `PLANNOTATE_MAX_WAITING`   | `10`    | requests that may wait for their turn; further requests are refused (503)      |
| `PLANNOTATE_CORES`         | `1`     | cores that each annotation uses                                                |
| `PLANNOTATE_TIMEOUT`       | `300`   | seconds an annotation may run; then it is stopped and the request fails (504) |
| `MAX_SEQUENCE_LENGTH`      | `20000` | longest sequence accepted, in bases                                            |
| `MAX_REQUEST_BODY_SIZE_MB` | `5`     | largest request accepted, in MB (413 otherwise)                                |
| `GUNICORN_WORKERS`         | `1`     | gunicorn worker processes; each has its own `PLANNOTATE_WORKERS` and `PLANNOTATE_MAX_WAITING` |
| `GUNICORN_TIMEOUT`         | `30`    | seconds a worker may stop answering gunicorn before it is restarted (not a limit on requests) |
| `LOG_LEVEL`                | `info`  | `debug`, `info`, `warning` or `error`                                          |

Each annotation runs in a process of its own, so that when it takes longer than `PLANNOTATE_TIMEOUT` it can be
stopped, together with the BLAST, DIAMOND or Infernal search it is running. The API is served by
[gunicorn](https://gunicorn.org/) with uvicorn workers. One worker is enough, since it only waits for the
annotation processes; more workers multiply the number of annotations that run and wait at the same time.

## Logs

The logs are written to stdout as one JSON object per line, as in OpenCloning, with `timestamp`, `level`,
`message`, `logger`, `pid`, `version` and `request_id`. Each request gets an ID, returned in the `X-Request-ID`
header and added to every log line written while handling it, including those of pLannotate in the annotation
process. Instead of access logs, each request is logged once as `request_completed`, with its `method`, `route`,
`status` and `duration_ms`, and the reason of the failure for 5xx responses (`detail`). Query strings, file
contents, sequence names and client addresses are not logged. Unhandled errors are logged once, as
`unhandled_exception` with the traceback in `exc_info`, and answered with a generic 500 that has the request ID.

## Running it without Docker

pLannotate needs BLAST, DIAMOND and Infernal on the `PATH`, and its databases.

On Linux arm64, bioconda has no build of the BLAST version in `environment.yml`: remove it from the file, and
install `blastn` from [NCBI's builds](https://ftp.ncbi.nlm.nih.gov/blast/executables/blast+/) instead, as the
Dockerfile does.

```bash
# BLAST, DIAMOND and Infernal (the versions pLannotate uses), e.g. with conda / mamba / micromamba
mamba env create -f environment.yml
mamba activate plannotate-api-tools
# The API and pLannotate (the version in uv.lock), then the pLannotate databases
uv sync
uv run plannotate setupdb
# Serve on http://localhost:8000, as the Docker image does (which serves on 0.0.0.0:8000)
uv run gunicorn -c python:plannotate_api.observability.gunicorn_conf --bind 127.0.0.1:8000
```

Stop it with Ctrl-C, and start it again to use changes to the code: gunicorn's `--reload` does not restart
uvicorn workers.

## Development

Dependencies are managed with [uv](https://docs.astral.sh/uv/). pLannotate is not on PyPI: it is installed from
its repository, at the commit set in `[tool.uv.sources]` of `pyproject.toml`. To update it, change the `rev`
there and run `uv lock`.

```bash
uv sync
uv run pre-commit install
# Tests that do not need BLAST, DIAMOND, Infernal or the databases (pLannotate is replaced by fake_annotation.py)
uv run pytest -m "not integration"
# All tests: needs BLAST, DIAMOND and Infernal on the PATH, and `uv run plannotate setupdb`
uv run pytest
```

## Releases

Releases are made with [release-please](https://github.com/googleapis/release-please), from the
[conventional commit](https://www.conventionalcommits.org/) titles of the pull requests (they are
squash-merged). Each push to `master` updates the release pull request; merging it tags the version and
publishes the Docker image to Docker Hub (`manulera/plannotate-api-v2:<version>` and `:latest`).

## Licence

GPL-3.0, the licence of [pLannotate](https://github.com/mmcguffi/pLannotate), which the API imports and the
Docker image includes. See [LICENSE](LICENSE).
