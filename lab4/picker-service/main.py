import asyncio
import json
import os
import random
from contextlib import asynccontextmanager
from datetime import datetime, timezone

from aiokafka import AIOKafkaConsumer
from fastapi import FastAPI
from fastapi.responses import HTMLResponse

KAFKA_BOOTSTRAP = os.getenv("KAFKA_BOOTSTRAP_SERVERS", "kafka:9092")
KAFKA_TOPIC = os.getenv("KAFKA_TOPIC", "orders")
GROUP_ID = os.getenv("KAFKA_GROUP_ID", "picker-group")
# Имя инстанса берём из hostname контейнера — оно уникально у каждой реплики
INSTANCE_NAME = os.getenv("INSTANCE_NAME") or os.getenv("HOSTNAME", "picker-unknown")

processed: list[dict] = []


async def consume_loop():
    consumer = AIOKafkaConsumer(
        KAFKA_TOPIC,
        bootstrap_servers=KAFKA_BOOTSTRAP,
        group_id=GROUP_ID,
        auto_offset_reset="earliest",
        value_deserializer=lambda v: json.loads(v.decode("utf-8")),
    )
    await consumer.start()
    try:
        async for msg in consumer:
            await asyncio.sleep(random.uniform(0.5, 2.0))  # имитация сборки заказа
            record = {
                "order_id": msg.value.get("order_id"),
                "items": msg.value.get("items", []),
                "partition": msg.partition,
                "offset": msg.offset,
                "picked_by": INSTANCE_NAME,
                "picked_at": datetime.now(timezone.utc).isoformat(),
            }
            processed.append(record)
            print(
                f"[{INSTANCE_NAME}] picked order {record['order_id']} "
                f"partition={msg.partition} offset={msg.offset}",
                flush=True,
            )
    finally:
        await consumer.stop()


@asynccontextmanager
async def lifespan(app: FastAPI):
    task = asyncio.create_task(consume_loop())
    try:
        yield
    finally:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


app = FastAPI(title="picker-service", lifespan=lifespan)


@app.get("/", response_class=HTMLResponse)
async def index():
    return HTML_PAGE.replace("__INSTANCE__", INSTANCE_NAME)


@app.get("/api/processed")
async def list_processed():
    return list(reversed(processed[-20:]))


@app.get("/health")
async def health():
    return {"status": "ok", "instance": INSTANCE_NAME}


HTML_PAGE = """
<!DOCTYPE html>
<html lang="ru">
<head>
  <meta charset="utf-8">
  <title>ShopEasy · Сборка заказов</title>
  <style>
    * { box-sizing: border-box; }
    body {
      margin: 0; padding: 0 20px 40px;
      font-family: 'Segoe UI', system-ui, sans-serif;
      background: #f4f6f3; color: #2b2f2a;
    }
    header {
      background: #1e7d43; color: #fff; padding: 18px 32px;
      margin: 0 -20px 24px;
    }
    header h1 { font-size: 19px; margin: 0; }
    header .sub { font-size: 13px; opacity: .85; margin-top: 4px; }
    header code { background: rgba(255,255,255,.18); padding: 2px 6px; border-radius: 4px; }
    .stats { display: flex; gap: 14px; max-width: 760px; margin: 0 auto 20px; }
    .stat {
      background: #fff; border: 1px solid #dde1d8; border-radius: 10px;
      padding: 12px 18px; text-align: center;
    }
    .stat b { font-size: 22px; color: #1e7d43; display: block; }
    .stat span { font-size: 12px; color: #7a7f75; }
    .feed { max-width: 760px; margin: 0 auto; }
    .entry {
      background: #fff; border: 1px solid #dde1d8; border-left: 4px solid #1e7d43;
      border-radius: 8px; padding: 10px 14px; margin-bottom: 8px; font-size: 13px;
    }
    .entry .id { font-family: monospace; font-weight: 600; color: #1e7d43; }
    .entry .row { color: #7a7f75; font-family: monospace; margin-top: 3px; }
    .entry .who { float: right; font-size: 12px; background: #e4f2e9; color: #1e7d43;
                  padding: 2px 8px; border-radius: 10px; }
  </style>
</head>
<body>
  <header>
    <h1>Сборщик заказов ShopEasy</h1>
    <div class="sub">инстанс <code>__INSTANCE__</code> · группа <code>picker-group</code></div>
  </header>

  <div class="stats">
    <div class="stat"><b id="total">0</b><span>собрано всего</span></div>
    <div class="stat"><b>1.5с</b><span>на заказ</span></div>
  </div>

  <div class="feed" id="feed"></div>

<script>
let total = 0;
async function refresh() {
  const rows = await (await fetch('/api/processed')).json();
  if (rows.length) total = Math.max(total, rows.length);
  document.getElementById('total').textContent = total;
  document.getElementById('feed').innerHTML = rows.map(o => `
    <div class="entry">
      <span class="who">${o.picked_by}</span>
      <span class="id">#${o.order_id.slice(0,8)}</span> — ${o.items.join(', ')}
      <div class="row">partition ${o.partition} · offset ${o.offset} · ${new Date(o.picked_at).toLocaleTimeString()}</div>
    </div>`).join('');
}
setInterval(refresh, 2000);
refresh();
</script>
</body>
</html>
"""
