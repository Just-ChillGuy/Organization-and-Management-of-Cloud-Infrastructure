import json
import os
import random
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from aiokafka import AIOKafkaProducer
from fastapi import FastAPI
from fastapi.responses import HTMLResponse, JSONResponse

KAFKA_BOOTSTRAP = os.getenv("KAFKA_BOOTSTRAP_SERVERS", "kafka:9092")
KAFKA_TOPIC = os.getenv("KAFKA_TOPIC", "orders")
INSTANCE_NAME = os.getenv("INSTANCE_NAME", "user-service-1")

PRODUCTS = ["Холодильник", "Стиральная машина", "Смартфон", "Наушники"]

producer: AIOKafkaProducer | None = None
sent_orders: list[dict] = []


@asynccontextmanager
async def lifespan(app: FastAPI):
    global producer
    producer = AIOKafkaProducer(
        bootstrap_servers=KAFKA_BOOTSTRAP,
        value_serializer=lambda v: json.dumps(v, ensure_ascii=False).encode("utf-8"),
    )
    await producer.start()
    try:
        yield
    finally:
        await producer.stop()


app = FastAPI(title="user-service", lifespan=lifespan)


@app.get("/", response_class=HTMLResponse)
async def index():
    return HTML_PAGE.replace("__INSTANCE__", INSTANCE_NAME)


@app.post("/api/orders")
async def create_order():
    order = {
        "order_id": str(uuid.uuid4()),
        "items": random.sample(PRODUCTS, k=random.randint(1, len(PRODUCTS))),
        "created_at": datetime.now(timezone.utc).isoformat(),
        "created_by": INSTANCE_NAME,
    }
    metadata = await producer.send_and_wait(KAFKA_TOPIC, value=order)
    record = {
        **order,
        "partition": metadata.partition,
        "offset": metadata.offset,
    }
    sent_orders.append(record)
    return JSONResponse(record)


@app.get("/api/orders")
async def list_orders():
    return list(reversed(sent_orders[-20:]))


@app.get("/health")
async def health():
    return {"status": "ok", "instance": INSTANCE_NAME}


HTML_PAGE = """
<!DOCTYPE html>
<html lang="ru">
<head>
  <meta charset="utf-8">
  <title>ShopEasy · Новые заказы</title>
  <style>
    * { box-sizing: border-box; }
    body {
      margin: 0; min-height: 100vh; padding: 40px 20px;
      font-family: 'Segoe UI', system-ui, sans-serif;
      background: #1a1d29; color: #e8e9f0;
      display: flex; flex-direction: column; align-items: center;
    }
    .panel {
      background: #242738; border: 1px solid #363a52;
      border-radius: 12px; padding: 24px 28px; width: 100%; max-width: 720px;
    }
    h1 { font-size: 19px; margin: 0 0 4px; color: #7c9cff; }
    .sub { font-size: 13px; color: #8b8fa8; margin-bottom: 20px; }
    .sub code { background: #1a1d29; padding: 2px 6px; border-radius: 4px; }
    #send {
      background: linear-gradient(135deg, #5b6cff, #8a5bff);
      color: #fff; border: none; border-radius: 8px;
      padding: 12px 26px; font-size: 15px; font-weight: 600; cursor: pointer;
    }
    #send:hover { filter: brightness(1.15); }
    #send:disabled { opacity: .5; cursor: wait; }
    #flash {
      margin-top: 16px; padding: 10px 14px; border-radius: 8px;
      font-size: 13px; font-family: monospace; display: none;
    }
    #flash.ok { display: block; background: #17321f; border: 1px solid #2e7d4f; color: #7ee2a8; }
    .cards { display: flex; flex-wrap: wrap; gap: 10px; margin-top: 24px; }
    .card {
      background: #1a1d29; border: 1px solid #363a52; border-radius: 8px;
      padding: 10px 14px; font-size: 13px; min-width: 210px;
    }
    .card .id { color: #7c9cff; font-family: monospace; }
    .card .meta { color: #8b8fa8; margin-top: 4px; font-family: monospace; }
    .card .items { color: #c9cbe0; margin-top: 4px; }
  </style>
</head>
<body>
  <div class="panel">
    <h1>Оформление заказа</h1>
    <div class="sub">инстанс <code>__INSTANCE__</code> · топик <code>orders</code></div>
    <button id="send" onclick="createOrder(this)">Оформить заказ</button>
    <div id="flash"></div>
    <div class="cards" id="cards"></div>
  </div>

<script>
async function createOrder(btn) {
  btn.disabled = true;
  const flash = document.getElementById('flash');
  flash.className = '';
  try {
    const r = await fetch('/api/orders', {method: 'POST'});
    const j = await r.json();
    flash.className = 'ok';
    flash.textContent = `событие ушло в Kafka → offset ${j.offset} · партиция ${j.partition}`;
  } catch (e) {
    flash.className = 'ok';
    flash.textContent = 'ошибка отправки: ' + e;
  }
  btn.disabled = false;
  refresh();
}
async function refresh() {
  const rows = await (await fetch('/api/orders')).json();
  document.getElementById('cards').innerHTML = rows.map(o => `
    <div class="card">
      <div class="id">#${o.order_id.slice(0,8)}</div>
      <div class="meta">offset ${o.offset} · partition ${o.partition}</div>
      <div class="items">${o.items.join(' · ')}</div>
    </div>`).join('');
}
setInterval(refresh, 2000);
refresh();
</script>
</body>
</html>
"""
