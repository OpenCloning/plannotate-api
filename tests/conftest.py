import os
import shutil
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

# The fake annotation functions run in processes of their own, which import them by module name
sys.path.insert(0, str(Path(__file__).parent))

from plannotate_api import main  # noqa: E402

TEST_FILES = Path(__file__).parent / 'test_files'


@pytest.fixture
def client():
    with TestClient(main.app) as test_client:
        yield test_client


@pytest.fixture
def test_files() -> Path:
    return TEST_FILES


@pytest.fixture
def fake_annotation(monkeypatch):
    """Replace pLannotate by one of the functions of fake_annotation.py (annotate_ok unless the test sets another)."""
    import fake_annotation

    def use(name: str) -> None:
        monkeypatch.setattr(main, 'annotate_function', getattr(fake_annotation, name))

    use('annotate_ok')
    return use


@pytest.fixture
def real_plannotate():
    """Skip unless the real pLannotate can run: its tools and its databases. With REQUIRE_PLANNOTATE=1 (as in CI),
    fail instead, so that the integration tests are never skipped silently."""
    stop = pytest.fail if os.environ.get('REQUIRE_PLANNOTATE') == '1' else pytest.skip
    missing = [tool for tool in ('blastn', 'diamond', 'cmscan') if shutil.which(tool) is None]
    if missing:
        stop(f'not on the PATH: {", ".join(missing)}')
    from plannotate._package_data import databases_exist

    if not databases_exist():
        stop('the pLannotate databases are not downloaded (uv run plannotate setupdb)')
