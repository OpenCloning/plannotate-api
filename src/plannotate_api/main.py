"""The API: POST /annotate takes a sequence file and returns it annotated by pLannotate, as GenBank."""

import asyncio
import io
import re
from importlib.metadata import version
from pathlib import Path
from typing import Annotated

from Bio import SeqIO
from Bio.SeqRecord import SeqRecord
from fastapi import FastAPI, File, HTTPException, Query, Response, UploadFile
from fastapi.responses import RedirectResponse

from .plannotate import AnnotationError, AnnotationTimeout, annotate
from .settings import settings

# Same extensions as pLannotate, plus SnapGene files
GENBANK_EXTENSIONS = ['.gbk', '.gb', '.gbf', '.gbff']
FASTA_EXTENSIONS = ['.fa', '.fasta', '.fas', '.fna']
SNAPGENE_EXTENSIONS = ['.dna']
# Bases and IUPAC ambiguity codes, as pLannotate accepts
IUPAC_NUCLEOTIDES = set('GATCRYWSMKHBVDNgatcrywsmkhbvdn')

app = FastAPI(title='pLannotate API', version=version('plannotate-api'))

# Annotations running at the same time
annotation_slots = asyncio.Semaphore(settings.PLANNOTATE_WORKERS)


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


def check_sequence(sequence: str) -> None:
    """Raise HTTP 400 unless pLannotate can annotate the sequence (same checks as pLannotate)."""
    if not sequence:
        raise HTTPException(400, 'Sequence is empty')
    if not set(sequence) <= IUPAC_NUCLEOTIDES:
        raise HTTPException(
            400, 'Sequence contains invalid characters -- must be ATCG and/or valid IUPAC nucleotide ambiguity code'
        )
    if len(sequence) > settings.MAX_SEQUENCE_LENGTH:
        raise HTTPException(
            400,
            'Are you sure this is an engineered plasmid? Entry size is too large '
            f'-- must be {settings.MAX_SEQUENCE_LENGTH} bases or less.',
        )


def safe_name(name: str) -> str:
    """The name, with only characters that are safe in file names and headers."""
    return re.sub(r'[^A-Za-z0-9._-]+', '_', name).strip('_.') or 'construct'


@app.post(
    '/annotate',
    response_class=Response,
    responses={200: {'content': {'text/plain': {}}, 'description': 'GenBank file'}},
)
async def annotate_sequence(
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
    check_sequence(sequence)
    circular = circular or record.annotations.get('topology') == 'circular'
    # The name of the record (LOCUS of GenBank files, header of FASTA files), or else of the file
    record_name = record.name if record.name not in ('', '<unknown name>') else Path(file_name).stem
    name = safe_name(record_name)

    async with annotation_slots:
        try:
            genbank = await annotate(
                sequence,
                name,
                circular=circular,
                fast=fast,
                cores=settings.PLANNOTATE_CORES,
                timeout=settings.PLANNOTATE_TIMEOUT,
                executable=settings.PLANNOTATE_EXECUTABLE,
            )
        except AnnotationTimeout as exc:
            raise HTTPException(504, str(exc)) from exc
        except AnnotationError as exc:
            raise HTTPException(500, f'pLannotate failed: {exc}') from exc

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
