"""Tests with the real pLannotate: they need BLAST, DIAMOND, Infernal and the databases (see the README)."""

import io

import pytest
from Bio import SeqIO

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures('real_plannotate')]


def annotate(client, test_files, file_name: str, **params):
    with open(test_files / file_name, 'rb') as handle:
        response = client.post('/annotate', files={'file': (file_name, handle.read(), 'text/plain')}, params=params)
    assert response.status_code == 200, response.text
    return SeqIO.read(io.StringIO(response.text), 'genbank')


def labels(record) -> set[str]:
    return {feature.qualifiers['label'][0] for feature in record.features}


def db_xrefs(record) -> set[str]:
    return {xref for feature in record.features for xref in feature.qualifiers.get('db_xref', [])}


def test_annotate_genbank(client, test_files):
    record = annotate(client, test_files, 'pUC19.gb')
    expected = SeqIO.read(test_files / 'pUC19.gb', 'genbank')
    assert str(record.seq) == str(expected.seq)
    assert record.name == 'pUC19'
    assert record.annotations['topology'] == 'circular'
    assert record.annotations['comment'].startswith('Annotated with pLannotate v')
    assert {'AmpR', 'ori', 'RNAI', 'lac promoter'} <= labels(record)


def test_db_xrefs(client, test_files):
    # Swiss-Prot and Rfam hits have their ids as /db_xref (OpenCloning links to them)
    record = annotate(client, test_files, 'pACYC184.fa', circular=True)
    assert {'CmR', 'tetA', 'p15A ori'} <= labels(record)
    assert any(xref.startswith('UniProtKB/Swiss-Prot:') for xref in db_xrefs(record))
    assert 'RFAM:RF00106' in db_xrefs(record)


def test_annotate_fast(client, test_files):
    record = annotate(client, test_files, 'pACYC184.fa', circular=True, fast=True)
    assert {'CmR', 'p15A ori'} <= labels(record)
    # The fast search does not use Swiss-Prot or Rfam
    assert not db_xrefs(record)
