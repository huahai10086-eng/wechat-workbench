"""The shared, read-only health entry point used by HTTP and MCP."""
from contextvars import ContextVar

from modules.health_service import build_health_object

health_runtime: ContextVar[dict] = ContextVar("health_runtime", default={})


def collect_health() -> dict:
    return build_health_object(**health_runtime.get())
