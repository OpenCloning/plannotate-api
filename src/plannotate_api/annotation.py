"""Annotate sequences with pLannotate, each in a process of its own, so that it can be stopped."""

import asyncio
import logging.config
import multiprocessing
import os
import signal
from collections.abc import Awaitable, Callable
from multiprocessing.connection import Connection

from plannotate.models import Construct

from .observability.context import current_request_id
from .observability.logging_config import build_logging_config

# Processes are forked from a server process that has already imported pLannotate (and pandas, Biopython...),
# so they start in milliseconds. Not forked from the API process itself, which has threads and an event loop.
_context = multiprocessing.get_context('forkserver')
_context.set_forkserver_preload([__name__])

# How often (seconds) to check whether the annotation has finished
POLL_INTERVAL = 0.05


class AnnotationError(RuntimeError):
    """pLannotate failed."""


class AnnotationTimeout(RuntimeError):
    """pLannotate did not finish in time, and was stopped."""


class AnnotationCancelled(RuntimeError):
    """The client disconnected before pLannotate finished, so it was stopped."""


def annotate_to_genbank(sequence: str, name: str, circular: bool, fast: bool, cores: int) -> str:
    """Annotate a sequence with pLannotate, and return the GenBank file."""
    construct = Construct(sequence, linear=not circular, fast=fast, cores=cores, name=name)
    return construct.to_genbank()


def _child(connection: Connection, function: Callable[..., str], arguments: tuple, request_id: str | None) -> None:
    # A process group of its own, so that it can be killed with the processes it starts (BLAST, DIAMOND and
    # Infernal), instead of leaving them using CPU until they finish
    os.setsid()
    # The process does not inherit the logging of the API (it is forked from the forkserver, not from the API):
    # set it up again, with the ID of the request, so that pLannotate's logs are JSON and tied to the request
    logging.config.dictConfig(build_logging_config(request_id=request_id))
    try:
        connection.send(('ok', function(*arguments)))
    except Exception as exc:
        connection.send(('error', f'{type(exc).__name__}: {exc}'))
    finally:
        connection.close()


def _kill(process: multiprocessing.Process) -> None:
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        # It had not called setsid yet (or has ended): its group does not exist
        process.kill()


async def run_in_process(
    function: Callable[..., str],
    *arguments,
    timeout: float,
    is_disconnected: Callable[[], Awaitable[bool]] | None = None,
) -> str:
    """Run function(*arguments) in a new process, and return its result.

    Raises AnnotationError with the exception it raised, or if it died. The process and those it started are
    killed, and the waiting stops:
    - when the timeout (seconds) is reached: AnnotationTimeout is raised.
    - when is_disconnected() returns True (the client of the request went away): AnnotationCancelled is raised.
    - when the task is cancelled (e.g. the server is shutting down): the cancellation goes on.
    """
    receiver, sender = _context.Pipe(duplex=False)
    process = _context.Process(target=_child, args=(sender, function, arguments, current_request_id()), daemon=True)
    process.start()
    sender.close()
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    finished = False
    try:
        # The result is read as soon as it is ready, before the process ends: a large result fills the pipe,
        # and the process cannot end until it is read. poll() is also true when the process ended without
        # sending anything (end of file).
        while not receiver.poll():
            # Both leave through the `finally` below, which kills the child and the tools it started
            if loop.time() > deadline:
                raise AnnotationTimeout(f'pLannotate did not finish in {timeout:g} seconds')
            if is_disconnected is not None and await is_disconnected():
                raise AnnotationCancelled('the client disconnected')
            await asyncio.sleep(POLL_INTERVAL)
        try:
            status, result = receiver.recv()
        except EOFError:
            await asyncio.to_thread(process.join)
            raise AnnotationError(f'pLannotate stopped unexpectedly (exit code {process.exitcode})') from None
        finished = True
    finally:
        if not finished and process.is_alive():
            _kill(process)
        await asyncio.to_thread(process.join)
        receiver.close()
    if status == 'error':
        raise AnnotationError(result)
    return result
