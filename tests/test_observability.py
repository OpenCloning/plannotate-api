"""Tests for structured logging, request IDs, generic 500 responses and the gunicorn configuration."""

import importlib
import io
import json
import logging
import os
import re
import subprocess
import sys
import time
import uuid
from importlib.metadata import version

import httpx2
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient

from plannotate_api.observability.logging_config import (
    PlannotateApiJsonFormatter,
    RequestContextFilter,
    build_logging_config,
)
from plannotate_api.observability.middleware import RequestContextMiddleware, register_error_handlers

test_logger = logging.getLogger('plannotate_api.tests')


@pytest.fixture
def log_output():
    """Attach a handler configured like production (JSON formatter + filters) to the root logger."""
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(PlannotateApiJsonFormatter())
    handler.addFilter(RequestContextFilter())
    root = logging.getLogger()
    previous_level = root.level
    root.addHandler(handler)
    root.setLevel(logging.INFO)
    # The TestClient's httpx2 logs each request at INFO
    httpx_logger = logging.getLogger('httpx2')
    previous_httpx_level = httpx_logger.level
    httpx_logger.setLevel(logging.WARNING)

    class Output:
        @property
        def text(self) -> str:
            return stream.getvalue()

        @property
        def records(self) -> list[dict]:
            # Every line must be a single JSON object
            return [json.loads(line) for line in self.text.splitlines()]

        def by_message(self, message: str) -> list[dict]:
            return [r for r in self.records if r['message'] == message]

    yield Output()
    root.removeHandler(handler)
    root.setLevel(previous_level)
    httpx_logger.setLevel(previous_httpx_level)


def _create_test_app() -> FastAPI:
    app = FastAPI()
    register_error_handlers(app)

    @app.get('/items/{item_id}')
    async def get_item(item_id: int):
        test_logger.info('item_requested', extra={'item_id': item_id})
        return {'item_id': item_id}

    @app.get('/sync')
    def sync_route():
        # Runs in the threadpool (copied context)
        test_logger.info('sync_route_called')
        return {'ok': True}

    @app.get('/unavailable')
    async def unavailable():
        raise HTTPException(503, 'Too many annotations waiting, try again later')

    @app.get('/missing/{name}')
    async def missing(name: str):
        raise HTTPException(404, f'Sequence {name} not found')

    @app.get('/stream-crash')
    async def stream_crash():
        async def body():
            yield b'partial'
            raise RuntimeError('stream failed')

        return StreamingResponse(body())

    @app.get('/boom')
    async def boom():
        raise RuntimeError('kaboom')

    return app


@pytest.fixture
def test_client() -> TestClient:
    return TestClient(RequestContextMiddleware(_create_test_app()))


def _assert_uuid(value: str) -> None:
    assert str(uuid.UUID(value)) == value


def test_success_returns_request_id_and_logs_completion(test_client, log_output):
    response = test_client.get('/items/42', params={'q': 'secret-search-term'})
    assert response.status_code == 200
    request_id = response.headers['x-request-id']
    _assert_uuid(request_id)

    [completed] = log_output.by_message('request_completed')
    assert completed['request_id'] == request_id
    assert completed['level'] == 'info'
    assert completed['method'] == 'GET'
    # Path parameters are logged as a template
    assert completed['route'] == '/items/{item_id}'
    assert completed['status'] == 200
    assert isinstance(completed['duration_ms'], float)
    assert isinstance(completed['pid'], int)
    assert completed['version'] == version('plannotate-api')
    assert completed['logger'] == 'plannotate_api.request'
    assert completed['timestamp'].endswith('+00:00')

    # A custom logger also gets the request context, and keeps its own fields
    [item_log] = log_output.by_message('item_requested')
    assert item_log['request_id'] == request_id
    assert item_log['item_id'] == 42

    # Query values are never logged
    assert 'secret-search-term' not in log_output.text


def test_each_request_gets_a_new_id(test_client, log_output):
    first = test_client.get('/items/1').headers['x-request-id']
    second = test_client.get('/items/1').headers['x-request-id']
    assert first != second


def test_not_found_has_request_id(test_client, log_output):
    response = test_client.get('/does-not-exist')
    assert response.status_code == 404
    [completed] = log_output.by_message('request_completed')
    assert completed['request_id'] == response.headers['x-request-id']
    assert completed['route'] == 'unmatched'
    assert completed['status'] == 404


def test_unhandled_exception_logged_once_with_generic_body(test_client, log_output):
    response = test_client.get('/boom')
    assert response.status_code == 500
    request_id = response.headers['x-request-id']
    assert response.json() == {'detail': 'Internal Server Error', 'request_id': request_id}

    [error] = [r for r in log_output.records if r['level'] == 'error']
    assert error['message'] == 'unhandled_exception'
    assert error['request_id'] == request_id
    assert error['exc_info'].startswith('Traceback')
    assert 'RuntimeError: kaboom' in error['exc_info']

    [completed] = log_output.by_message('request_completed')
    assert completed['status'] == 500
    assert completed['level'] == 'warning'


def test_crash_after_response_started_is_logged_as_failure(test_client, log_output):
    test_client.get('/stream-crash')
    [error] = [r for r in log_output.records if r['level'] == 'error']
    assert error['message'] == 'unhandled_exception'
    assert 'RuntimeError: stream failed' in error['exc_info']
    [completed] = log_output.by_message('request_completed')
    # The 200 was already sent, but the request is not a success
    assert completed['status'] == 200
    assert completed['level'] == 'warning'


def test_crash_before_response_gets_generic_500(log_output):
    # A bare ASGI app that fails before sending anything: the middleware itself answers with the generic 500
    async def app(scope, receive, send):
        raise RuntimeError('kaboom')

    response = TestClient(RequestContextMiddleware(app)).get('/boom')
    assert response.status_code == 500
    assert response.json() == {'detail': 'Internal Server Error', 'request_id': response.headers['x-request-id']}
    assert len(log_output.by_message('unhandled_exception')) == 1


def test_handled_5xx_logs_detail(test_client, log_output):
    response = test_client.get('/unavailable')
    assert response.status_code == 503
    [completed] = log_output.by_message('request_completed')
    assert completed['level'] == 'warning'
    assert completed['detail'] == 'Too many annotations waiting, try again later'
    # A handled error is not a crash: no stack, no error event
    assert not log_output.by_message('unhandled_exception')
    assert 'Traceback' not in log_output.text


def test_4xx_detail_is_not_logged(test_client, log_output):
    response = test_client.get('/missing/my-secret-construct')
    assert response.status_code == 404
    [completed] = log_output.by_message('request_completed')
    assert 'detail' not in completed
    assert 'my-secret-construct' not in log_output.text


def test_context_in_threadpool_route(test_client, log_output):
    response = test_client.get('/sync')
    [route_log] = log_output.by_message('sync_route_called')
    assert route_log['request_id'] == response.headers['x-request-id']


def test_inbound_request_id_is_ignored(test_client, log_output):
    response = test_client.get('/items/1', headers={'X-Request-ID': 'client-chosen-id'})
    _assert_uuid(response.headers['x-request-id'])
    assert 'client-chosen-id' not in log_output.text


def test_nested_middleware_is_pass_through(log_output):
    # Wrapping the app twice by accident does not create two IDs
    app = RequestContextMiddleware(RequestContextMiddleware(_create_test_app()))
    response = TestClient(app).get('/items/1')
    assert response.headers.get_list('x-request-id') == [response.headers['x-request-id']]
    assert len(log_output.by_message('request_completed')) == 1


# The API itself


def test_annotate_logs_completion(client, fake_annotation, test_files, log_output):
    with open(test_files / 'pUC19.fa', 'rb') as f:
        response = client.post('/annotate', files={'file': ('pUC19.fa', f)})
    assert response.status_code == 200
    [completed] = log_output.by_message('request_completed')
    assert completed['request_id'] == response.headers['x-request-id']
    assert completed['method'] == 'POST'
    assert completed['route'] == '/annotate'
    assert completed['status'] == 200
    # Neither the sequence nor its name are logged
    assert 'pUC19' not in log_output.text


def test_annotation_failure_logs_detail(client, fake_annotation, test_files, log_output):
    fake_annotation('annotate_fail')
    with open(test_files / 'pUC19.fa', 'rb') as f:
        response = client.post('/annotate', files={'file': ('pUC19.fa', f)})
    assert response.status_code == 500
    [completed] = log_output.by_message('request_completed')
    assert completed['level'] == 'warning'
    assert completed['detail'] == 'pLannotate failed: RuntimeError: blastn failed (exit code 2): BLAST Database error'


def test_annotation_process_logs_json_with_the_request_id(client, fake_annotation, test_files, monkeypatch):
    # pLannotate runs in a process of its own, which does not inherit the API's logging: it sets it up again
    monkeypatch.setenv('LOG_LEVEL', 'warning')
    fake_annotation('annotate_report_logging')
    with open(test_files / 'pUC19.fa', 'rb') as f:
        response = client.post('/annotate', files={'file': ('pUC19.fa', f)})
    assert response.status_code == 200
    request_id = response.headers['x-request-id']
    for line in json.loads(response.text).values():
        record = json.loads(line)
        assert record['message'] == 'pLannotate_warning'
        assert record['level'] == 'warning'
        assert record['logger'] == 'plannotate.fake'
        assert record['request_id'] == request_id


# Logging and gunicorn configuration


def _run_logging_snippet(env_overrides: dict[str, str]) -> str:
    code = (
        'import logging, logging.config\n'
        'from plannotate_api.observability.logging_config import build_logging_config\n'
        'logging.config.dictConfig(build_logging_config())\n'
        "logging.getLogger('some.library').debug('debug_event')\n"
        "logging.getLogger('uvicorn.access').info('127.0.0.1 - \"GET /docs HTTP/1.1\" 200')\n"
        "logging.getLogger('gunicorn.error').info('Booting worker')\n"
    )
    env = {**os.environ, **env_overrides}
    result = subprocess.run([sys.executable, '-c', code], env=env, capture_output=True, text=True, check=True)
    return result.stdout


def test_log_level_debug_and_json_output():
    output = _run_logging_snippet({'LOG_LEVEL': 'debug'})
    records = [json.loads(line) for line in output.splitlines()]
    # Access logs are left out: request_completed replaces them
    assert [r['message'] for r in records] == ['debug_event', 'Booting worker']
    assert records[0]['level'] == 'debug'
    assert records[0]['version'] == version('plannotate-api')
    assert records[1]['logger'] == 'gunicorn.error'


def test_default_level_is_info():
    output = _run_logging_snippet({'LOG_LEVEL': ''})
    assert [json.loads(line)['message'] for line in output.splitlines()] == ['Booting worker']


def test_build_logging_config_levels(monkeypatch):
    monkeypatch.setenv('LOG_LEVEL', 'warning')
    assert build_logging_config()['root']['level'] == 'WARNING'
    assert build_logging_config('debug')['root']['level'] == 'DEBUG'
    monkeypatch.delenv('LOG_LEVEL')
    assert build_logging_config()['root']['level'] == 'INFO'


def test_gunicorn_conf(monkeypatch):
    import plannotate_api.observability.gunicorn_conf as gunicorn_conf

    monkeypatch.setenv('GUNICORN_WORKERS', '3')
    monkeypatch.setenv('GUNICORN_TIMEOUT', '5')
    monkeypatch.setenv('LOG_LEVEL', 'DEBUG')
    conf = importlib.reload(gunicorn_conf)
    assert conf.workers == 3
    assert conf.timeout == 5
    assert conf.loglevel == 'debug'
    assert conf.logconfig_dict['root']['level'] == 'DEBUG'
    assert conf.worker_class == 'uvicorn_worker.UvicornWorker'
    assert conf.wsgi_app == 'plannotate_api.main:app'
    monkeypatch.delenv('GUNICORN_WORKERS')
    monkeypatch.delenv('GUNICORN_TIMEOUT')
    conf = importlib.reload(gunicorn_conf)
    assert conf.workers == 1
    assert conf.timeout == 30


def test_gunicorn_serves_the_api_and_logs_json():
    """The real server, as the Docker image runs it (on a free port of localhost instead of 0.0.0.0:8000)."""
    command = [
        sys.executable,
        '-m',
        'gunicorn',
        '-c',
        'python:plannotate_api.observability.gunicorn_conf',
        '--bind',
        '127.0.0.1:0',
    ]
    env = {**os.environ, 'LOG_LEVEL': 'info'}
    server = subprocess.Popen(command, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    lines = []
    try:
        # Wait for the worker to be ready, reading the port from the log
        port = None
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            line = server.stdout.readline()
            if not line:
                break
            lines.append(line)
            message = json.loads(line)['message']
            if match := re.match(r'Listening at: http://127\.0\.0\.1:(\d+)', message):
                port = int(match.group(1))
            if message == 'Application startup complete.':
                break
        assert port is not None, ''.join(lines)
        # The redirect to /docs
        response = httpx2.get(f'http://127.0.0.1:{port}/', follow_redirects=False)
        assert response.status_code == 307
        request_id = response.headers['x-request-id']
    finally:
        server.terminate()
        output, _ = server.communicate(timeout=30)
        lines.extend(output.splitlines(keepends=True))

    # Every line the server wrote is a JSON object
    records = [json.loads(line) for line in lines]
    [completed] = [r for r in records if r['message'] == 'request_completed']
    assert completed['request_id'] == request_id
    assert completed['route'] == '/'
    assert any(r['logger'] == 'gunicorn.error' for r in records)
