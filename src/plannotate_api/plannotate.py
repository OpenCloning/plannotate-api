"""Run the `plannotate batch` command on a sequence."""

import asyncio
import os
import signal
import tempfile
from pathlib import Path

# The --suffix of the output file, so that its name is predictable
OUTPUT_SUFFIX = '_pLann'


class AnnotationError(RuntimeError):
    """pLannotate failed: the message is the end of what it printed."""


class AnnotationTimeout(RuntimeError):
    """pLannotate did not finish in time, and was stopped."""


def _kill_process_group(process: asyncio.subprocess.Process) -> None:
    # pLannotate runs BLAST, DIAMOND and Infernal as processes of their own: killing the group stops
    # them too, instead of leaving them using CPU until they finish
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def _last_lines(text: bytes, n: int = 5) -> str:
    lines = [line for line in text.decode(errors='replace').splitlines() if line.strip()]
    return '\n'.join(lines[-n:]) or 'no output'


async def annotate(
    sequence: str,
    name: str,
    *,
    circular: bool,
    fast: bool,
    cores: int,
    timeout: float,
    executable: str,
) -> str:
    """Annotate a sequence with pLannotate, and return the GenBank file it writes.

    The whole run is bounded by `timeout` (seconds): when it is reached, pLannotate and the tools it
    runs are killed, and AnnotationTimeout is raised. They are also killed if the task is cancelled
    (e.g. the client went away).
    """
    with tempfile.TemporaryDirectory(prefix='plannotate-api-') as directory:
        input_file = Path(directory) / f'{name}.fasta'
        # The FASTA header names the construct (LOCUS line of the output)
        input_file.write_text(f'>{name}\n{sequence}\n')
        arguments = [
            'batch',
            '--input',
            str(input_file),
            '--output',
            directory,
            '--suffix',
            OUTPUT_SUFFIX,
            '--cores',
            str(cores),
        ]
        if not circular:
            arguments.append('--linear')
        if fast:
            arguments.append('--fast')

        try:
            process = await asyncio.create_subprocess_exec(
                executable,
                *arguments,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.STDOUT,
                # Its own process group, so that it can be killed with the tools it runs
                start_new_session=True,
            )
        except OSError as exc:
            raise AnnotationError(f'the pLannotate command could not be run ({exc.strerror}): {executable}') from exc
        try:
            output, _ = await asyncio.wait_for(process.communicate(), timeout)
        except TimeoutError as exc:
            raise AnnotationTimeout(f'pLannotate did not finish in {timeout:g} seconds') from exc
        finally:
            if process.returncode is None:
                _kill_process_group(process)
                await process.wait()

        output_file = Path(directory) / f'{name}{OUTPUT_SUFFIX}.gbk'
        if process.returncode != 0 or not output_file.is_file():
            raise AnnotationError(_last_lines(output))
        return output_file.read_text()
