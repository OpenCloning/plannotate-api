"""Gunicorn configuration, loaded with ``gunicorn -c python:plannotate_api.observability.gunicorn_conf``.

Environment variables: GUNICORN_WORKERS (default 1), GUNICORN_TIMEOUT (default 30), LOG_LEVEL, plus the
logging variables documented in :mod:`plannotate_api.observability.logging_config`.
"""

import os

from plannotate_api.observability.logging_config import build_logging_config

wsgi_app = 'plannotate_api.main:app'
bind = '0.0.0.0:8000'
# One worker is enough: annotations run in processes of their own, and the worker only waits for them. Each
# worker has its own PLANNOTATE_WORKERS and PLANNOTATE_MAX_WAITING, so more workers multiply those limits.
workers = int(os.getenv('GUNICORN_WORKERS', '1'))
# Seconds a worker may stop answering gunicorn before it is restarted. Not a limit on requests: annotations run
# in other processes while the worker keeps answering (PLANNOTATE_TIMEOUT limits them).
timeout = int(os.getenv('GUNICORN_TIMEOUT', '30'))
worker_class = 'uvicorn_worker.UvicornWorker'
control_socket_disable = True
# The process that starts the annotation processes is started by each worker, after fork
preload_app = False

# Gunicorn and uvicorn access logs are replaced by the ``request_completed`` event of
# RequestContextMiddleware. The worker copies gunicorn's (empty) access handlers to uvicorn.access.
accesslog = None
errorlog = '-'
loglevel = (os.getenv('LOG_LEVEL') or 'info').lower()
logconfig_dict = build_logging_config()
