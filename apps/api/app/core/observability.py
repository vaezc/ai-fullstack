import logging
import uuid
from contextvars import ContextVar
from dataclasses import dataclass, field
from time import perf_counter

from app.core.config import get_settings

logger = logging.getLogger("uvicorn.error")


@dataclass
class RequestTrace:
    request_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    started_at: float = field(default_factory=perf_counter)
    steps: list[dict] = field(default_factory=list)


current_trace: ContextVar[RequestTrace | None] = ContextVar("request_trace", default=None)


def record_step(event: str, *, statement: str | None = None) -> None:
    if get_settings().app_env != "development":
        return
    trace = current_trace.get()
    if trace is None:
        return
    elapsed = round((perf_counter() - trace.started_at) * 1000, 2)
    step = {"event": event, "elapsed_ms": elapsed}
    if statement is not None:
        step["statement"] = " ".join(statement.split())
    trace.steps.append(step)
    logger.info(
        "request_id=%s stage=%s elapsed_ms=%s%s",
        trace.request_id,
        event,
        elapsed,
        f" sql={step['statement']}" if statement is not None else "",
    )


def trace_payload() -> dict:
    trace = current_trace.get()
    if trace is None:
        return {}
    payload = {"request_id": trace.request_id}
    if get_settings().app_env == "development":
        payload["trace"] = trace.steps.copy()
    return payload
