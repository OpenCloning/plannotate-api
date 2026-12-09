"""Stand-ins for plannotate_api.annotation.annotate_to_genbank, so that the API can be tested without pLannotate's
tools and databases. They run in a process of their own, like the real one, so they must be importable there:
conftest.py puts this directory in sys.path."""

import io
import json
import os
import subprocess
import tempfile
import time
from pathlib import Path

from Bio import SeqIO
from Bio.Seq import Seq
from Bio.SeqFeature import SeqFeature, SimpleLocation
from Bio.SeqRecord import SeqRecord


def annotate_ok(sequence: str, name: str, circular: bool, fast: bool, cores: int) -> str:
    """A GenBank file of the sequence, with one feature, and the other arguments as JSON in the COMMENT."""
    record = SeqRecord(Seq(sequence), id=name, name=name)
    record.annotations['molecule_type'] = 'DNA'
    record.annotations['topology'] = 'circular' if circular else 'linear'
    record.annotations['comment'] = json.dumps({'name': name, 'circular': circular, 'fast': fast, 'cores': cores})
    record.features = [SeqFeature(SimpleLocation(0, 3, 1), type='CDS', qualifiers={'label': ['fake']})]
    output = io.StringIO()
    SeqIO.write(record, output, 'genbank')
    return output.getvalue()


def annotate_large(sequence: str, name: str, circular: bool, fast: bool, cores: int) -> str:
    """A result much larger than a pipe's buffer."""
    return 'x' * 10_000_000


def annotate_slow(sequence: str, name: str, circular: bool, fast: bool, cores: int) -> str:
    """annotate_ok, after 2 seconds."""
    time.sleep(2)
    return annotate_ok(sequence, name, circular, fast, cores)


def annotate_fail(sequence: str, name: str, circular: bool, fast: bool, cores: int) -> str:
    raise RuntimeError('blastn failed (exit code 2): BLAST Database error')


def annotate_crash(sequence: str, name: str, circular: bool, fast: bool, cores: int) -> str:
    """The process dies without a result (as if killed for using too much memory)."""
    os._exit(3)


def child_pid_file(name: str) -> Path:
    return Path(tempfile.gettempdir()) / f'fake-annotation-{name}.pid'


def annotate_hang(sequence: str, name: str, circular: bool, fast: bool, cores: int) -> str:
    """Starts a process that would run for a minute (like BLAST), writes its pid to child_pid_file(name), and waits."""
    child = subprocess.Popen(['sleep', '60'])
    child_pid_file(name).write_text(str(child.pid))
    child.wait()
    time.sleep(60)
    return ''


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


def annotate_report_logging(sequence: str, name: str, circular: bool, fast: bool, cores: int) -> str:
    """Return, as JSON, the lines that a warning is written as by the logging of the process: in its main thread,
    and in another thread (pLannotate runs its searches in threads)."""
    import logging
    from concurrent.futures import ThreadPoolExecutor

    [handler] = logging.getLogger().handlers

    def log_line() -> str:
        record = logging.LogRecord('plannotate.fake', logging.WARNING, __file__, 1, 'pLannotate_warning', None, None)
        for log_filter in handler.filters:
            log_filter.filter(record)
        return handler.format(record)

    with ThreadPoolExecutor(1) as executor:
        in_thread = executor.submit(log_line).result()
    return json.dumps({'main_thread': log_line(), 'other_thread': in_thread})
