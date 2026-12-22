"""HTTP telemetry and infrastructure probes."""

import asyncio
from time import perf_counter

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse
from opentelemetry import propagate, trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from redis.exceptions import RedisError
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from src.database.config import settings
from src.database.database import RedisDep, SessionDep
from src.logger.logger import logger

router = APIRouter()
requests = Counter("business_http_requests", "HTTP responses", ["method", "route", "status"])
duration = Histogram("business_http_seconds", "Time to headers", ["route"])
provider = TracerProvider(resource=Resource.create({"service.name": "api-system-business"}))
if settings.app.otlp_endpoint:
    provider.add_span_processor(
        BatchSpanProcessor(OTLPSpanExporter(endpoint=settings.app.otlp_endpoint, timeout=3))
    )
tracer = provider.get_tracer(__name__)


async def observe(request: Request, call_next):
    start = perf_counter()
    status = 500
    method = request.method
    context = propagate.extract(request.headers)
    with tracer.start_as_current_span(
        method,
        context=context,
        kind=trace.SpanKind.SERVER,
        record_exception=False,
        set_status_on_exception=False,
    ) as span:
        try:
            response = await call_next(request)
            status = response.status_code
            response.headers["X-Trace-ID"] = format(span.get_span_context().trace_id, "032x")
            return response
        finally:
            route = getattr(request.scope.get("route"), "path", "other")
            elapsed = perf_counter() - start
            span.update_name(f"{method} {route}")
            span.set_attribute("http.response.status_code", status)
            if status >= 500:
                span.set_status(trace.StatusCode.ERROR)
            requests.labels(method, route, status).inc()
            duration.labels(route).observe(elapsed)
            logger.info(
                "request",
                extra={
                    "route": route,
                    "method": method,
                    "status": status,
                    "ms": round(elapsed * 1000, 2),
                },
            )


@router.get("/health")
async def health():
    return {"status": "ok"}


@router.get("/ready")
async def ready(session: SessionDep, redis: RedisDep):
    try:
        async with asyncio.timeout(3):
            await session.execute(text("SELECT id FROM activity LIMIT 1"))
    except (TimeoutError, SQLAlchemyError, OSError):
        return JSONResponse({"status": "unavailable", "database": "down"}, status_code=503)
    try:
        async with asyncio.timeout(1):
            await redis.ping()
    except (RedisError, TimeoutError, OSError):
        return {"status": "degraded", "database": "ok", "redis": "down"}
    return {"status": "ok", "database": "ok", "redis": "ok"}


@router.get("/metrics", include_in_schema=False)
async def metrics():
    return Response(generate_latest(), headers={"Content-Type": CONTENT_TYPE_LATEST})
