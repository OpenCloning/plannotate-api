"""Per-request context shared between the request middleware and log records."""

from contextvars import ContextVar, Token
from dataclasses import dataclass


@dataclass(slots=True)
class RequestContext:
    """Mutable on purpose: code running in a copied context (threadpool, task group) still updates the object
    created by the middleware, so what it sets is visible when the request is logged on completion."""

    request_id: str
    # Set for handled server errors (HTTPException with status >= 500), see middleware
    error_detail: str | None = None


_request_context: ContextVar[RequestContext | None] = ContextVar('plannotate_api_request_context', default=None)


def get_request_context() -> RequestContext | None:
    return _request_context.get()


def set_request_context(ctx: RequestContext) -> Token:
    return _request_context.set(ctx)


def reset_request_context(token: Token) -> None:
    _request_context.reset(token)


def current_request_id() -> str | None:
    ctx = _request_context.get()
    return ctx.request_id if ctx is not None else None
