import asyncio
import os
import random
import time
import uuid

import httpx
import structlog
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, Response
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace import Status, StatusCode
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest

# ---------- Трейсы (OpenTelemetry -> OTLP/HTTP) ----------
# Адрес берётся из переменной OTEL_EXPORTER_OTLP_ENDPOINT (SDK сам добавляет /v1/traces)
provider = TracerProvider(
    resource=Resource.create({"service.name": os.getenv("OTEL_SERVICE_NAME", "shopeasy-api")})
)
provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
trace.set_tracer_provider(provider)
tracer = trace.get_tracer(__name__)


# ---------- Логи (JSON, с trace_id) ----------
def add_trace_id(_, __, event_dict):
    ctx = trace.get_current_span().get_span_context()
    event_dict["trace_id"] = format(ctx.trace_id, "032x") if ctx.is_valid else "-"
    return event_dict


structlog.configure(
    processors=[
        structlog.processors.add_log_level,
        structlog.processors.TimeStamper(fmt="iso"),
        add_trace_id,
        structlog.processors.JSONRenderer(),
    ],
    cache_logger_on_first_use=True,
)
log = structlog.get_logger()

# ---------- Метрики (RED) ----------
REQUESTS = Counter("http_requests_total", "HTTP requests", ["method", "handler", "status"])
ERRORS = Counter("http_request_errors_total", "HTTP 5xx responses", ["method", "handler"])
LATENCY = Histogram(
    "http_request_duration_seconds",
    "HTTP request latency",
    ["method", "handler"],
    buckets=[0.05, 0.1, 0.25, 0.5, 1.0, 2.0, 3.0, 5.0],
)
ORDERS_CREATED = Counter("orders_created_total", "Orders by result", ["status"])

# ---------- Приложение ----------
PRODUCTS = [
    {"id": 1, "name": "Холодильник", "price": 54990},
    {"id": 2, "name": "Стиральная машина", "price": 38990},
    {"id": 3, "name": "Смартфон", "price": 29990},
    {"id": 4, "name": "Наушники", "price": 4990},
]
ORDERS: dict[str, dict] = {}

app = FastAPI(title="ShopEasy API")
FastAPIInstrumentor.instrument_app(app, excluded_urls="metrics,api/health")


@app.middleware("http")
async def metrics_middleware(request: Request, call_next):
    if request.url.path == "/metrics":
        return await call_next(request)
    start = time.perf_counter()
    status = 500
    try:
        response = await call_next(request)
        status = response.status_code
        return response
    finally:
        route = request.scope.get("route")
        handler = route.path if route else "unmatched"
        REQUESTS.labels(request.method, handler, str(status)).inc()
        LATENCY.labels(request.method, handler).observe(time.perf_counter() - start)
        if status >= 500:
            ERRORS.labels(request.method, handler).inc()


@app.get("/metrics")
def metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.get("/", response_class=HTMLResponse)
async def index():
    btn = "fetch('{}', {{method:'POST'}}).then(r => alert('status: ' + r.status))"
    return f"""
    <html><head><title>ShopEasy API</title></head>
    <body style="font-family: sans-serif; max-width: 600px; margin: 40px auto;">
      <h1>ShopEasy API</h1>
      <button onclick="{btn.format('/api/orders/fail')}">Создать ошибку</button>
      <button onclick="{btn.format('/api/orders/slow')}">Создать задержку</button>
      <button onclick="{btn.format('/api/orders/load')}">Нагрузка</button>
      <p><a href="/docs">Swagger</a> · <a href="/metrics">Метрики</a></p>
    </body></html>
    """


@app.get("/api/health")
async def health():
    return {"status": "ok"}


@app.get("/api/products")
async def list_products():
    await asyncio.sleep(random.uniform(0.01, 0.08))
    log.info("products_listed", count=len(PRODUCTS))
    return {"items": PRODUCTS}


@app.get("/api/products/{product_id}")
async def get_product(product_id: int):
    for p in PRODUCTS:
        if p["id"] == product_id:
            log.info("product_viewed", product_id=product_id)
            return p
    raise HTTPException(status_code=404, detail="Product not found")


@app.post("/api/orders")
async def create_order(payload: dict | None = None):
    await asyncio.sleep(random.uniform(0.02, 0.1))
    order_id = str(uuid.uuid4())
    ORDERS[order_id] = {"id": order_id, "items": (payload or {}).get("items", []), "status": "created"}
    ORDERS_CREATED.labels(status="success").inc()
    log.info("order_created", order_id=order_id)
    return {"order_id": order_id, "status": "created"}


@app.get("/api/orders/{order_id}")
async def get_order(order_id: str):
    order = ORDERS.get(order_id)
    if not order:
        raise HTTPException(status_code=404, detail="Order not found")
    return order


# --- кнопки для провокации ситуаций ---
@app.post("/api/orders/fail")
async def fail_endpoint():
    trace.get_current_span().set_status(Status(StatusCode.ERROR, "Intentional failure"))
    ORDERS_CREATED.labels(status="failed").inc()
    log.error("order_failed", reason="intentional")
    raise HTTPException(status_code=500, detail="Intentional failure")


@app.post("/api/orders/slow")
async def slow_endpoint():
    delay = random.uniform(1.0, 3.0)
    with tracer.start_as_current_span("slow-dependency") as span:
        span.set_attribute("delay_seconds", delay)
        await asyncio.sleep(delay)
    log.info("slow_request_done", delay=round(delay, 2))
    return {"status": "ok", "delay": delay}


@app.post("/api/orders/load")
async def load_endpoint(count: int = 50):
    async with httpx.AsyncClient(base_url="http://localhost:8080") as client:
        await asyncio.gather(
            *[client.post("/api/orders", json={"items": [1]}) for _ in range(count)],
            return_exceptions=True,
        )
    log.info("load_generated", count=count)
    return {"status": "ok", "requests_sent": count}
