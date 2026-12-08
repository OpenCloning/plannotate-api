"""Tests of the API, with a fake `plannotate` command (see fake_plannotate.py)."""

import io
import time
from pathlib import Path

import pytest
from Bio import SeqIO

from plannotate_api.settings import settings


def post_file(client, file_name: str, content: str | bytes, **params):
    return client.post('/annotate', files={'file': (file_name, content, 'text/plain')}, params=params)


def test_root_redirects_to_docs(client):
    response = client.get('/', follow_redirects=False)
    assert response.status_code == 307
    assert response.headers['location'] == '/docs'


def test_annotate_fasta(client, fake_plannotate, test_files):
    response = post_file(client, 'pUC19.fa', (test_files / 'pUC19.fa').read_text())
    assert response.status_code == 200, response.text
    assert response.headers['content-type'].startswith('text/plain')
    assert response.headers['content-disposition'] == 'attachment; filename="pUC19.gbk"'

    record = SeqIO.read(io.StringIO(response.text), 'genbank')
    assert record.features[0].qualifiers['label'] == ['fake']
    expected = SeqIO.read(test_files / 'pUC19.fa', 'fasta')
    assert str(record.seq) == str(expected.seq)

    arguments = fake_plannotate.arguments
    assert arguments['command'] == 'batch'
    assert arguments['name'] == 'pUC19'
    assert arguments['sequence'] == str(expected.seq)
    # FASTA files are linear unless circular=true
    assert arguments['linear'] is True
    assert arguments['fast'] is False
    assert arguments['cores'] == settings.PLANNOTATE_CORES


def test_annotate_options(client, fake_plannotate, test_files, monkeypatch):
    monkeypatch.setattr(settings, 'PLANNOTATE_CORES', 3)
    response = post_file(client, 'pUC19.fa', (test_files / 'pUC19.fa').read_text(), circular=True, fast=True)
    assert response.status_code == 200, response.text
    arguments = fake_plannotate.arguments
    assert arguments['linear'] is False
    assert arguments['fast'] is True
    assert arguments['cores'] == 3


def test_annotate_circular_genbank(client, fake_plannotate, test_files):
    # The name of the file and of the record differ: the record names the construct, the file the download
    response = post_file(client, 'my plasmid.gb', (test_files / 'pUC19.gb').read_text())
    assert response.status_code == 200, response.text
    assert response.headers['content-disposition'] == 'attachment; filename="my_plasmid.gbk"'
    arguments = fake_plannotate.arguments
    assert arguments['name'] == 'pUC19'
    # Circular, from the topology of the GenBank file
    assert arguments['linear'] is False


def test_annotate_snapgene(client, fake_plannotate, test_files):
    response = post_file(client, 'circularize.dna', (test_files / 'circularize.dna').read_bytes())
    assert response.status_code == 200, response.text
    arguments = fake_plannotate.arguments
    # The record has no name, so the file names the construct
    assert arguments['name'] == 'circularize'
    assert arguments['linear'] is False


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
def test_invalid_input(client, fake_plannotate, file_name, content, message):
    response = post_file(client, file_name, content)
    assert response.status_code == 400
    assert response.json()['detail'].startswith(message)
    assert not fake_plannotate.log.exists()


def test_sequence_too_long(client, fake_plannotate, monkeypatch):
    monkeypatch.setattr(settings, 'MAX_SEQUENCE_LENGTH', 10)
    assert post_file(client, 'seq.fa', '>seq\n' + 'A' * 10).status_code == 200
    response = post_file(client, 'seq.fa', '>seq\n' + 'A' * 11)
    assert response.status_code == 400
    assert 'must be 10 bases or less' in response.json()['detail']


def test_names_are_sanitized(client, fake_plannotate):
    response = post_file(client, '../../evil name;x.fa', '>../weird/name\nACGT\n')
    assert response.status_code == 200, response.text
    assert response.headers['content-disposition'] == 'attachment; filename="evil_name_x.gbk"'
    assert fake_plannotate.arguments['name'] == 'weird_name'


def test_plannotate_fails(client, fake_plannotate):
    fake_plannotate.mode('fail')
    response = post_file(client, 'seq.fa', '>seq\nACGT\n')
    assert response.status_code == 500
    detail = response.json()['detail']
    assert detail.startswith('pLannotate failed: ')
    assert 'Databases not downloaded' in detail


def test_plannotate_not_installed(client, monkeypatch):
    monkeypatch.setattr(settings, 'PLANNOTATE_EXECUTABLE', '/does/not/exist/plannotate')
    response = post_file(client, 'seq.fa', '>seq\nACGT\n')
    assert response.status_code == 500
    assert 'could not be run (No such file or directory)' in response.json()['detail']


def test_timeout_kills_plannotate_and_its_tools(client, fake_plannotate, monkeypatch):
    fake_plannotate.mode('hang')
    monkeypatch.setattr(settings, 'PLANNOTATE_TIMEOUT', 2)
    start = time.monotonic()
    response = post_file(client, 'seq.fa', '>seq\nACGT\n')
    assert time.monotonic() - start < 10
    assert response.status_code == 504
    assert response.json()['detail'] == 'pLannotate did not finish in 2 seconds'

    # The process it started (like BLAST would be) was killed too
    assert wait_until_gone(fake_plannotate.child_pid)


def wait_until_gone(pid: int, seconds: float = 5) -> bool:
    """Whether the process ends within the given time (a zombie, killed but not yet reaped, counts as ended)."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            state = Path(f'/proc/{pid}/stat').read_text().rsplit(')', 1)[1].split()[0]
        except FileNotFoundError:
            return True
        if state == 'Z':
            return True
        time.sleep(0.1)
    return False
