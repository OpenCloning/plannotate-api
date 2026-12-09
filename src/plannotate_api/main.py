"""The API: POST /annotate takes a sequence file and returns it annotated by pLannotate, as GenBank."""

import asyncio
import io
import re
from importlib.metadata import version
from pathlib import Path
from typing import Annotated

from Bio import SeqIO
from Bio.SeqRecord import SeqRecord
from fastapi import FastAPI, File, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import RedirectResponse
from plannotate.validation import VALID_FASTA_EXTS, VALID_GENBANK_EXTS, InvalidSequenceError, validate_sequence

from .annotation import AnnotationCancelled, AnnotationError, AnnotationTimeout, annotate_to_genbank, run_in_process
from .settings import settings

# pLannotate's extensions, plus SnapGene files
GENBANK_EXTENSIONS = VALID_GENBANK_EXTS
FASTA_EXTENSIONS = VALID_FASTA_EXTS
SNAPGENE_EXTENSIONS = ['.dna']

# Status of requests whose client disconnected (the nginx convention). Nobody receives the response: it is only
# for the access log.
CLIENT_CLOSED_REQUEST = 499

# The function that annotates, run in a process of its own (the tests replace it)
annotate_function = annotate_to_genbank

app = FastAPI(
    title='pLannotate API',
    version=version('plannotate-api'),
    # Larger requests are refused (413) while they are received, before they are read into memory
    max_body_size=int(settings.MAX_REQUEST_BODY_SIZE_MB * 1024 * 1024),
)

# Annotations running at the same time
annotation_slots = asyncio.Semaphore(settings.PLANNOTATE_WORKERS)
# Requests waiting for a slot. Each holds its sequence in memory, so their number is limited too.
waiting_requests = 0


@app.get('/', include_in_schema=False)
def root() -> RedirectResponse:
    return RedirectResponse(url='/docs')


def read_record(file_name: str, contents: bytes) -> SeqRecord:
    """Read the single record of an uploaded file, raising HTTP 400 if it cannot."""
    extension = Path(file_name).suffix.lower()
    if extension in GENBANK_EXTENSIONS:
        file_format = 'genbank'
    elif extension in FASTA_EXTENSIONS:
        file_format = 'fasta'
    elif extension in SNAPGENE_EXTENSIONS:
        file_format = 'snapgene'
    else:
        supported = ', '.join(GENBANK_EXTENSIONS + FASTA_EXTENSIONS + SNAPGENE_EXTENSIONS)
        raise HTTPException(400, f'Invalid file type, only {supported} are supported')
    try:
        handle = io.BytesIO(contents) if file_format == 'snapgene' else io.StringIO(contents.decode())
        # read() raises unless the file has exactly one record
        return SeqIO.read(handle, file_format)
    except Exception as exc:
        raise HTTPException(400, 'Error reading file') from exc


def safe_name(name: str) -> str:
    """The name, with only characters that are safe in file names and headers."""
    return re.sub(r'[^A-Za-z0-9._-]+', '_', name).strip('_.') or 'construct'


@app.post(
    '/annotate',
    response_class=Response,
    responses={200: {'content': {'text/plain': {}}, 'description': 'GenBank file'}},
)
async def annotate_sequence(
    request: Request,
    file: Annotated[UploadFile, File(description='GenBank, FASTA or SnapGene (.dna) file with one sequence')],
    circular: Annotated[
        bool, Query(description='Treat the sequence as circular (a GenBank file marked circular is anyway)')
    ] = False,
    fast: Annotated[bool, Query(description='Faster, lower-coverage search (SnapGene and FPbase only)')] = False,
) -> Response:
    """Annotate a sequence with pLannotate. Returns the annotated GenBank file, with only the features found by
    pLannotate (those of the uploaded file are not kept)."""
    file_name = file.filename or ''
    record = read_record(file_name, await file.read())
    sequence = str(record.seq)
    try:
        validate_sequence(sequence, settings.MAX_SEQUENCE_LENGTH)
    except InvalidSequenceError as exc:
        raise HTTPException(400, str(exc)) from exc
    circular = circular or record.annotations.get('topology') == 'circular'
    # The name of the record (LOCUS of GenBank files, header of FASTA files), or else of the file
    record_name = record.name if record.name not in ('', '<unknown name>') else Path(file_name).stem
    name = safe_name(record_name)

    # Refuse the request if it would have to wait and the queue is full, instead of letting requests pile up.
    # No await between this check and the increment below, so no other request can run in between.
    global waiting_requests
    if annotation_slots.locked() and waiting_requests >= settings.PLANNOTATE_MAX_WAITING:
        raise HTTPException(503, 'Too many annotations waiting, try again later', headers={'Retry-After': '10'})
    waiting_requests += 1
    try:
        await annotation_slots.acquire()
    finally:
        waiting_requests -= 1

    try:
        # The client may have given up while the request waited for its turn: then there is nothing to annotate for
        if await request.is_disconnected():
            raise HTTPException(CLIENT_CLOSED_REQUEST, 'the client disconnected')
        try:
            genbank = await run_in_process(
                annotate_function,
                sequence,
                name,
                circular,
                fast,
                settings.PLANNOTATE_CORES,
                timeout=settings.PLANNOTATE_TIMEOUT,
                # Stops the annotation if the client goes away, instead of running it until it ends or times out
                is_disconnected=request.is_disconnected,
            )
        except AnnotationCancelled as exc:
            raise HTTPException(CLIENT_CLOSED_REQUEST, str(exc)) from exc
        except AnnotationTimeout as exc:
            raise HTTPException(504, str(exc)) from exc
        except AnnotationError as exc:
            raise HTTPException(500, f'pLannotate failed: {exc}') from exc
    finally:
        annotation_slots.release()

    return Response(
        content=genbank,
        media_type='text/plain',
        headers={'Content-Disposition': f'attachment; filename="{safe_name(Path(file_name).stem)}.gbk"'},
    )


def serve() -> None:  # pragma: no cover
    """Run the API with uvicorn (the `plannotate-api` command)."""
    import argparse

    import uvicorn

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=8000)
    arguments = parser.parse_args()
    uvicorn.run(app, host=arguments.host, port=arguments.port)
