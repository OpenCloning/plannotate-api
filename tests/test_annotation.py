"""Tests of run_in_process, with the functions of fake_annotation.py."""

import asyncio
import time
import uuid

import fake_annotation
import pytest
from fake_annotation import child_pid_file, wait_until_gone

from plannotate_api.annotation import AnnotationCancelled, run_in_process


def test_disconnect_kills_the_annotation_and_its_tools():
    name = f'test-{uuid.uuid4().hex}'
    start = time.monotonic()

    async def is_disconnected() -> bool:
        # The client goes away after a second
        return time.monotonic() - start > 1

    with pytest.raises(AnnotationCancelled, match='the client disconnected'):
        asyncio.run(
            run_in_process(
                fake_annotation.annotate_hang,
                'ACGT',
                name,
                False,
                False,
                1,
                timeout=60,
                is_disconnected=is_disconnected,
            )
        )
    assert time.monotonic() - start < 10

    # The process it started (like BLAST would be) was killed too
    pid_file = child_pid_file(name)
    assert wait_until_gone(int(pid_file.read_text()))
    pid_file.unlink()


def test_connected_client_gets_the_result():
    async def is_disconnected() -> bool:
        return False

    result = asyncio.run(
        run_in_process(
            fake_annotation.annotate_ok, 'ACGT', 'seq', False, False, 1, timeout=60, is_disconnected=is_disconnected
        )
    )
    assert '/label="fake"' in result
