import os
import random
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone

import asyncpg
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse

PRIMARY_DSN = os.getenv("PRIMARY_DSN", "postgresql://appuser:apppassword@postgres-primary:5432/shopdb")
STANDBY_DSN = os.getenv("STANDBY_DSN", "postgresql://appuser:apppassword@postgres-standby:5432/shopdb")
LOAD_DEFAULT = int(os.getenv("LOAD_DEFAULT", "200"))

PRODUCT_NAMES = ["Холодильник", "Стиральная машина", "Смартфон", "Наушники", "Пылесос", "Микроволновка"]

primary_pool: asyncpg.Pool | None = None
standby_pool: asyncpg.Pool | None = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global primary_pool, standby_pool
    primary_pool = await asyncpg.create_pool(PRIMARY_DSN, min_size=1, max_size=5)
    standby_pool = await asyncpg.create_pool(STANDBY_DSN, min_size=1, max_size=5)
    try:
        yield
    finally:
        if primary_pool:
            await primary_pool.close()
        if standby_pool:
            await standby_pool.close()


app = FastAPI(title="shopeasy-catalog", lifespan=lifespan)


@app.get("/health")
async def health():
    return {"status": "ok", "write": "primary", "read": "standby"}


@app.post("/api/products")
async def create_product():
    name = random.choice(PRODUCT_NAMES)
    price = random.randint(990, 59990)
    try:
        async with primary_pool.acquire() as conn:
            row = await conn.fetchrow(
                "INSERT INTO products (name, price) VALUES ($1, $2) RETURNING id, name, price, created_at",
                name, price,
            )
    except Exception as e:
        raise HTTPException(status_code=503, detail=f"запись не прошла: {type(e).__name__}: {e}")
    return {
        "id": row["id"], "name": row["name"], "price": row["price"],
        "created_at": row["created_at"].isoformat(), "written_to": "primary",
    }


@app.get("/api/products")
async def list_products():
    try:
        async with standby_pool.acquire() as conn:
            rows = await conn.fetch(
                "SELECT id, name, price, created_at FROM products ORDER BY id DESC LIMIT 20"
            )
    except Exception as e:
        raise HTTPException(status_code=503, detail=f"чтение не прошло: {type(e).__name__}: {e}")
    return {
        "read_from": "standby",
        "count": len(rows),
        "items": [
            {"id": r["id"], "name": r["name"], "price": r["price"],
             "created_at": r["created_at"].isoformat()} for r in rows
        ],
    }


@app.post("/api/load")
async def load(count: int = LOAD_DEFAULT):
    payload = [(f"{random.choice(PRODUCT_NAMES)}-{uuid.uuid4().hex[:6]}", random.randint(990, 59990)) for _ in range(count)]
    try:
        async with primary_pool.acquire() as conn:
            await conn.executemany("INSERT INTO products (name, price) VALUES ($1, $2)", payload)
    except Exception as e:
        raise HTTPException(status_code=503, detail=f"запись не прошла: {type(e).__name__}: {e}")
    return {"inserted": count, "written_to": "primary"}

HTML_PAGE = """
<!DOCTYPE html>
<html lang="ru">
<head>
  <meta charset="utf-8">
  <title>ShopEasy · Каталог товаров</title>
  <style>
    * { box-sizing: border-box; }
    body { margin: 0; font-family: 'Segoe UI', system-ui, sans-serif; background: #f5f4fb; color: #26243a; }
    header { background: #4338ca; color: #fff; padding: 20px 32px; }
    header h1 { font-size: 19px; margin: 0; }
    header .sub { font-size: 13px; opacity: .85; margin-top: 4px; }
    header code { background: rgba(255,255,255,.2); padding: 2px 7px; border-radius: 4px; }
    main { max-width: 780px; margin: 24px auto; padding: 0 16px; }
    .bar { display: flex; gap: 10px; flex-wrap: wrap; }
    button { border: none; border-radius: 8px; padding: 11px 20px; font-size: 14px; font-weight: 600; cursor: pointer; }
    .add  { background: #4338ca; color: #fff; }
    .load { background: #c7d2fe; color: #3730a3; }
    button:hover { filter: brightness(1.08); }
    #status {
      margin: 14px 0; padding: 9px 14px; border-radius: 8px; font-size: 13px;
      background: #ede9fe; border: 1px solid #c4b5fd; color: #4c1d95; display: none;
      font-family: monospace;
    }
    table { border-collapse: collapse; width: 100%; margin-top: 8px; font-size: 13px; background: #fff; }
    th, td { border: 1px solid #e2e0ef; padding: 7px 12px; text-align: left; }
    th { background: #ede9fe; color: #4c1d95; }
    .lbl { font-size: 12px; color: #6f6b93; margin-top: 26px; }
  </style>
</head>
<body>
  <header>
    <h1>ShopEasy · Каталог товаров</h1>
    <div class="sub">запись → <code>postgres-primary</code> · чтение → <code>postgres-standby</code></div>
  </header>
  <main>
    <div class="bar">
      <button class="add" onclick="createProduct()">Добавить товар</button>
      <button class="load" onclick="createLoad()">Налить нагрузку (200)</button>
    </div>
    <div id="status"></div>

    <div class="lbl">Последние товары (читаем со standby)</div>
    <table>
      <thead><tr><th>id</th><th>название</th><th>цена</th><th>создан</th></tr></thead>
      <tbody id="rows"></tbody>
    </table>
  </main>

<script>
const st = document.getElementById('status');
function show(text) { st.style.display = 'block'; st.textContent = text; }
async function createProduct() {
  const r = await fetch('/api/products', {method: 'POST'});
  const j = await r.json();
  show(r.ok ? `товар #${j.id} записан в primary` : `ошибка записи: ${j.detail}`);
  refresh();
}
async function createLoad() {
  show('наливаем нагрузку…');
  const r = await fetch('/api/load?count=200', {method: 'POST'});
  const j = await r.json();
  show(r.ok ? `налито ${j.inserted} товаров в primary. сразу жми «Обновить» — реплика ещё не догнала`
            : `ошибка записи: ${j.detail}`);
  setTimeout(refresh, 300);
}
async function refresh() {
  const r = await fetch('/api/products');
  if (!r.ok) { show(`чтение не прошло: ${(await r.json()).detail}`); return; }
  const j = await r.json();
  document.getElementById('rows').innerHTML = j.items.map(p =>
    `<tr><td>${p.id}</td><td>${p.name}</td><td>${p.price} ₽</td><td>${new Date(p.created_at).toLocaleTimeString()}</td></tr>`
  ).join('');
}
setInterval(refresh, 2000);
refresh();
</script>
</body>
</html>
"""


@app.get("/", response_class=HTMLResponse)
async def index():
    return HTML_PAGE

