"""Tests of the API, with pLannotate replaced by the functions of fake_annotation.py."""

import asyncio
import io
import json
import threading
import time
import uuid

import pytest
from Bio import SeqIO
from fake_annotation import child_pid_file, wait_until_gone

from plannotate_api import main
from plannotate_api.settings import settings


def post_file(client, file_name: str, content: str | bytes, **params):
    return client.post('/annotate', files={'file': (file_name, content, 'text/plain')}, params=params)


def read_genbank(response):
    """The record of the response, and the arguments the fake annotation was called with."""
    assert response.status_code == 200, response.text
    record = SeqIO.read(io.StringIO(response.text), 'genbank')
    return record, json.loads(record.annotations['comment'].replace('\n', ' '))


def test_root_redirects_to_docs(client):
    response = client.get('/', follow_redirects=False)
    assert response.status_code == 307
    assert response.headers['location'] == '/docs'


def test_annotate_fasta(client, fake_annotation, test_files):
    response = post_file(client, 'pUC19.fa', (test_files / 'pUC19.fa').read_text())
    record, arguments = read_genbank(response)
    assert response.headers['content-type'].startswith('text/plain')
    assert response.headers['content-disposition'] == 'attachment; filename="pUC19.gbk"'

    assert record.features[0].qualifiers['label'] == ['fake']
    expected = SeqIO.read(test_files / 'pUC19.fa', 'fasta')
    assert str(record.seq) == str(expected.seq)
    assert arguments == {
        'name': 'pUC19',
        # FASTA files are linear unless circular=true
        'circular': False,
        'fast': False,
        'cores': settings.PLANNOTATE_CORES,
    }


def test_annotate_options(client, fake_annotation, test_files, monkeypatch):
    monkeypatch.setattr(settings, 'PLANNOTATE_CORES', 3)
    response = post_file(client, 'pUC19.fa', (test_files / 'pUC19.fa').read_text(), circular=True, fast=True)
    _, arguments = read_genbank(response)
    assert arguments['circular'] is True
    assert arguments['fast'] is True
    assert arguments['cores'] == 3


def test_annotate_circular_genbank(client, fake_annotation, test_files):
    # The name of the file and of the record differ: the record names the construct, the file the download
    response = post_file(client, 'my plasmid.gb', (test_files / 'pUC19.gb').read_text())
    _, arguments = read_genbank(response)
    assert response.headers['content-disposition'] == 'attachment; filename="my_plasmid.gbk"'
    assert arguments['name'] == 'pUC19'
    # Circular, from the topology of the GenBank file
    assert arguments['circular'] is True


def test_annotate_snapgene(client, fake_annotation, test_files):
    response = post_file(client, 'circularize.dna', (test_files / 'circularize.dna').read_bytes())
    _, arguments = read_genbank(response)
    # The record has no name, so the file names the construct
    assert arguments['name'] == 'circularize'
    assert arguments['circular'] is True


@pytest.mark.parametrize(
    'file_name, content, message',
    [
        ('seq.txt', '>seq\nACGT\n', 'Invalid file type, only .gbk, .gb, .gbf, .gbff, .fa, .fasta, .fas, .fna, .dna'),
        ('seq.gb', 'not a genbank file', 'Error reading file'),
        ('seq.fa', '>seq1\nACGT\n>seq2\nACGT\n', 'Error reading file'),
        ('seq.fa', b'\xff\xfe', 'Error reading file'),
        ('seq.fa', '>seq\n\n', 'Sequence is empty'),
        ('seq.fa', '>seq\nACGTXX\n', 'Sequence contains invalid characters'),
    ],
)
def test_invalid_input(client, fake_annotation, file_name, content, message):
    response = post_file(client, file_name, content)
    assert response.status_code == 400
    assert response.json()['detail'].startswith(message)


def test_sequence_too_long(client, fake_annotation, monkeypatch):
    monkeypatch.setattr(settings, 'MAX_SEQUENCE_LENGTH', 10)
    assert post_file(client, 'seq.fa', '>seq\n' + 'A' * 10).status_code == 200
    response = post_file(client, 'seq.fa', '>seq\n' + 'A' * 11)
    assert response.status_code == 400
    assert 'must be 10 bases or less' in response.json()['detail']


def test_names_are_sanitized(client, fake_annotation):
    response = post_file(client, '../../evil name;x.fa', '>../weird/name\nACGT\n')
    _, arguments = read_genbank(response)
    assert response.headers['content-disposition'] == 'attachment; filename="evil_name_x.gbk"'
    assert arguments['name'] == 'weird_name'


def test_large_result(client, fake_annotation):
    # Larger than the buffer of the pipe that brings it back from the annotation process
    fake_annotation('annotate_large')
    response = post_file(client, 'seq.fa', '>seq\nACGT\n')
    assert response.status_code == 200
    assert len(response.text) == 10_000_000


def test_annotation_fails(client, fake_annotation):
    fake_annotation('annotate_fail')
    response = post_file(client, 'seq.fa', '>seq\nACGT\n')
    assert response.status_code == 500
    assert (
        response.json()['detail']
        == 'pLannotate failed: RuntimeError: blastn failed (exit code 2): BLAST Database error'
    )


def test_annotation_process_dies(client, fake_annotation):
    fake_annotation('annotate_crash')
    response = post_file(client, 'seq.fa', '>seq\nACGT\n')
    assert response.status_code == 500
    assert response.json()['detail'] == 'pLannotate failed: pLannotate stopped unexpectedly (exit code 3)'


def test_timeout_kills_the_annotation_and_its_tools(client, fake_annotation, monkeypatch):
    fake_annotation('annotate_hang')
    monkeypatch.setattr(settings, 'PLANNOTATE_TIMEOUT', 2)
    name = f'test-{uuid.uuid4().hex}'
    start = time.monotonic()
    response = post_file(client, 'seq.fa', f'>{name}\nACGT\n')
    assert time.monotonic() - start < 10
    assert response.status_code == 504
    assert response.json()['detail'] == 'pLannotate did not finish in 2 seconds'

    # The process it started (like BLAST would be) was killed too
    pid_file = child_pid_file(name)
    assert wait_until_gone(int(pid_file.read_text()))
    pid_file.unlink()


def test_request_too_large(client, fake_annotation):
    # FastAPI's max_body_size (MAX_REQUEST_BODY_SIZE_MB, 5 MB by default) refuses it before the endpoint runs
    response = post_file(client, 'seq.fa', '>seq\n' + 'A' * (6 * 1024 * 1024))
    assert response.status_code == 413


def test_too_many_waiting(client, fake_annotation, monkeypatch):
    # One annotation at a time, and no request may wait for its turn
    fake_annotation('annotate_slow')
    monkeypatch.setattr(main, 'annotation_slots', asyncio.Semaphore(1))
    monkeypatch.setattr(settings, 'PLANNOTATE_MAX_WAITING', 0)

    responses = {}
    first = threading.Thread(target=lambda: responses.update(first=post_file(client, 'seq.fa', '>seq\nACGT\n')))
    first.start()
    # Wait until the first request holds the only slot
    deadline = time.monotonic() + 5
    while not main.annotation_slots.locked() and time.monotonic() < deadline:
        time.sleep(0.05)

    response = post_file(client, 'seq.fa', '>seq\nACGT\n')
    assert response.status_code == 503
    assert response.headers['retry-after'] == '10'
    assert response.json()['detail'] == 'Too many annotations waiting, try again later'

    first.join()
    assert responses['first'].status_code == 200
    assert main.waiting_requests == 0


def test_requests_wait_for_their_turn(client, fake_annotation, monkeypatch):
    # One annotation at a time, and one request may wait: both are annotated
    fake_annotation('annotate_slow')
    monkeypatch.setattr(main, 'annotation_slots', asyncio.Semaphore(1))
    monkeypatch.setattr(settings, 'PLANNOTATE_MAX_WAITING', 1)

    responses = {}
    threads = [
        threading.Thread(target=lambda key=key: responses.update({key: post_file(client, 'seq.fa', '>seq\nACGT\n')}))
        for key in ('first', 'second')
    ]
    start = time.monotonic()
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert [response.status_code for response in responses.values()] == [200, 200]
    # One after the other (2 seconds each), not at the same time
    assert time.monotonic() - start >= 4
    assert main.waiting_requests == 0
