import json
import os
import shutil
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from plannotate_api.main import app
from plannotate_api.settings import settings

TEST_FILES = Path(__file__).parent / 'test_files'


@pytest.fixture
def client():
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def test_files() -> Path:
    return TEST_FILES


class FakePlannotate:
    """The fake `plannotate` command (fake_plannotate.py) that the API runs instead of pLannotate."""

    def __init__(self, directory: Path, monkeypatch: pytest.MonkeyPatch):
        self.log = directory / 'arguments.json'
        self.monkeypatch = monkeypatch
        executable = directory / 'plannotate'
        script = Path(__file__).parent / 'fake_plannotate.py'
        executable.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n')
        executable.chmod(0o755)
        monkeypatch.setattr(settings, 'PLANNOTATE_EXECUTABLE', str(executable))
        monkeypatch.setenv('FAKE_PLANNOTATE_LOG', str(self.log))
        self.mode('ok')

    def mode(self, mode: str) -> None:
        self.monkeypatch.setenv('FAKE_PLANNOTATE_MODE', mode)

    @property
    def arguments(self) -> dict:
        """The arguments of the last run."""
        return json.loads(self.log.read_text())

    @property
    def child_pid(self) -> int:
        """The pid of the child process started in hang mode."""
        return int(Path(str(self.log) + '.child').read_text())


@pytest.fixture
def fake_plannotate(tmp_path, monkeypatch) -> FakePlannotate:
    return FakePlannotate(tmp_path, monkeypatch)


@pytest.fixture
def real_plannotate():
    """Skip unless the real pLannotate can run: the command, its tools and its databases. With
    REQUIRE_PLANNOTATE=1 (as in CI), fail instead, so that the integration tests are never skipped silently."""
    stop = pytest.fail if os.environ.get('REQUIRE_PLANNOTATE') == '1' else pytest.skip
    missing = [tool for tool in ('plannotate', 'blastn', 'diamond', 'cmscan') if shutil.which(tool) is None]
    if missing:
        stop(f'not on the PATH: {", ".join(missing)}')
    from plannotate._package_data import databases_exist

    if not databases_exist():
        stop('the pLannotate databases are not downloaded (uv run plannotate setupdb)')
