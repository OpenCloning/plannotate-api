"""A stand-in for the `plannotate` command, so that the API can be tested without pLannotate.

It takes the arguments of `plannotate batch`, saves them as JSON in FAKE_PLANNOTATE_LOG, and then, depending
on FAKE_PLANNOTATE_MODE:
- ok (default): writes a GenBank file of the input sequence, with one feature, where pLannotate would.
- fail: prints an error and exits with status 1, as pLannotate does.
- hang: starts a child process that would run for a minute (like BLAST), writes its pid to FAKE_PLANNOTATE_LOG
  + '.child', and waits for it.
"""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

from Bio import SeqIO
from Bio.SeqFeature import SeqFeature, SimpleLocation


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument('command')
    parser.add_argument('--input', required=True)
    parser.add_argument('--output', required=True)
    parser.add_argument('--suffix', required=True)
    parser.add_argument('--cores', type=int, required=True)
    parser.add_argument('--linear', action='store_true')
    parser.add_argument('--fast', action='store_true')
    arguments = parser.parse_args()

    log = os.environ['FAKE_PLANNOTATE_LOG']
    record = SeqIO.read(arguments.input, 'fasta')
    Path(log).write_text(json.dumps({**vars(arguments), 'name': record.id, 'sequence': str(record.seq)}))

    mode = os.environ.get('FAKE_PLANNOTATE_MODE', 'ok')
    if mode == 'fail':
        print('INFO - Loading databases')
        print('ERROR - Databases not downloaded. Run \'plannotate setupdb\' to download databases.')
        sys.exit(1)
    if mode == 'hang':
        child = subprocess.Popen(['sleep', '60'])
        Path(log + '.child').write_text(str(child.pid))
        child.wait()
        return

    record.annotations['molecule_type'] = 'DNA'
    record.annotations['topology'] = 'linear' if arguments.linear else 'circular'
    record.annotations['comment'] = 'Annotated with pLannotate v2.0.0'
    record.features = [SeqFeature(SimpleLocation(0, 3, 1), type='CDS', qualifiers={'label': ['fake']})]
    output = Path(arguments.output) / f'{Path(arguments.input).stem}{arguments.suffix}.gbk'
    SeqIO.write(record, output, 'genbank')


if __name__ == '__main__':
    main()
