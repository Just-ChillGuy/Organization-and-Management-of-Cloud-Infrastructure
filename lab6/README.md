# Лаба 6 — Репликация БД: PostgreSQL для каталога ShopEasy

Товарный каталог ShopEasy живёт в PostgreSQL: primary + standby со streaming
replication, сервис с read/write splitting, замер replication lag, ручной
failover и мониторинг. Всё поднимается через Docker Compose, изменения — правкой
конфига и переприменением; ручные команды — только там, где без них никак
(промоушен реплики при failover — это операция восстановления, а не настройки).

## Выбор СУБД — PostgreSQL

1. Streaming replication — классический механизм, детали полностью прозрачны:
   видно, что реплика получает WAL и применяет его к своей копии данных.
2. Ручной failover разворачивается шаг за шагом: отказ записи → чтение живёт →
   промоушен → переключение сервиса. Каждый шаг наблюдаем.
3. Опыт ручной эксплуатации ближе к тому, что происходит в проде под капотом
   автоматических решений (Patroni делает то же самое, но с кворумом и fencing).

## Что поднято

| Компонент | Роль | Порт |
|---|---|---|
| postgres-primary | Основной узел: запись и чтение | 15432 |
| postgres-standby | Реплика: только чтение (hot_standby) | 15433 |
| app | FastAPI: запись → primary, чтение → standby | 8005 |
| postgres-exporter | Метрики PostgreSQL для Prometheus | 9188 |
| prometheus | Сбор метрик, алерты | 9095 |
| grafana | Дашборд | 3002 |
| alertmanager + webhook-echo | Доставка уведомлений | 9096 |

Порты не пересекаются со стеками Лаб 2 (8080/3000/9090/9093) и Лаб 4
(8001–8004, 8085, 9091/9094/9308) — всё живёт на одной VM.

## Как это работает

```
postgres-primary (запись + чтение)
        │ WAL по TCP (streaming replication)
        ▼
postgres-standby (только чтение)
        ▲
        │ SELECT
app: INSERT/LOAD → primary · SELECT → standby
```

1. Приложение пишет товары через `POST /api/products` и `POST /api/load` — в primary.
2. Primary фиксирует изменения в WAL (write-ahead log).
3. Standby получает WAL по сети и применяет к своей копии данных.
4. Список товаров `GET /api/products` читается со standby.
5. Пока WAL не доигран — standby отдаёт устаревшие данные (replication lag).

## Репликация через конфигурацию

**Primary** — параметры в docker-compose.yml:

- `wal_level=replica` — в WAL пишется всё, что нужно реплике;
- `max_wal_senders=5` / `max_replication_slots=5` — до пяти подключений реплик;
- `hot_standby=on` — реплика доступна для чтения.

**Инициализация** (`postgres/primary/`, docker-entrypoint-initdb.d, выполняется
один раз при первом старте):

- SQL-скрипт создаёт роль `repluser` с правом REPLICATION;
- shell-скрипт дописывает правила в `pg_hba.conf` и создаёт таблицу `products`.
  Таблица создаётся именно здесь, а не в приложении: она попадает в pg_basebackup,
  и реплика стартует уже со схемой — нет гонки «чтение до появления таблицы».

**Standby** — entrypoint-скрипт при пустой директории данных:

1. ждёт готовности primary (`pg_isready`);
2. делает базовую копию `pg_basebackup -h postgres-primary -U repluser -Fp -Xs -R -P`;
3. флаг `-R` создаёт `standby.signal` и прописывает `primary_conninfo` —
   после запуска узел сам входит в режим standby и начинает стримить WAL
   (в логах: `started streaming WAL from primary`).

Изменения конфигурации — правка docker-compose.yml и `docker compose up -d`.

## Как запустить

```bash
cd lab6
docker compose up -d --build
docker compose ps
docker compose logs postgres-standby | grep streaming
```

Проверка репликации руками:

```bash
# запись в primary
docker compose exec postgres-primary psql -U appuser -d shopdb \
  -c "INSERT INTO products (name, price) VALUES ('проверка', 1);"
# чтение со standby — запись уже там
docker compose exec postgres-standby psql -U appuser -d shopdb \
  -c "SELECT * FROM products ORDER BY id DESC LIMIT 3;"
# запись напрямую в standby падает: cannot execute INSERT in a read-only transaction
```

![Логи standby: streaming WAL](screenshots/02-streaming.png)
![Запись в primary, чтение со standby, read-only реплика](screenshots/03-standby-ro.png)

## Сервис (read/write splitting)

| Эндпоинт | Что делает | Куда идёт |
|---|---|---|
| `POST /api/products` | Создать товар | **primary** |
| `GET /api/products` | Список товаров | **standby** |
| `POST /api/load?count=N` | Налить N записей | **primary** |
| `GET /health` | Health check | — |

Адреса узлов вынесены в env: `PRIMARY_DSN`, `STANDBY_DSN` — переключение сервиса
на другой узел это правка переменной и перезапуск контейнера.

![Страница сервиса](screenshots/01-app.png)

## Часть 3. Replication lag

Нажали «Налить нагрузку» (200 записей), сразу обновили список: только что
созданные товары какое-то время отсутствуют — реплика не успела доиграть WAL.
Причина: репликация асинхронная, primary подтвердил commit, не дожидаясь реплики.

**Как измеряется** (на primary):

```sql
SELECT application_name,
       pg_wal_lsn_diff(pg_current_wal_lsn(), replay_lsn) AS lag_bytes,
       replay_lag
FROM pg_stat_replication;
```

`lag_bytes` — сколько WAL реплика ещё не применила; `replay_lag` — отставание
по времени. Второй способ — сравнить `max(id)` в primary и на реплике.

**Почему lag в лабе маленький:** primary и реплика в одной Docker-сети на одном
хосте — сетевая задержка микросекунды, вставки простые. В реальности лаг растёт
от длинных транзакций, объёмных записей и медленного канала.

**Чем грозит:** read-your-own-writes — пользователь добавил товар и сразу не
видит его в каталоге (чтение идёт с реплики); при failover реплика продолжит
с той точки, до которой успела — всё, что не долетело, теряется.

![Нагрузка: реплика отстаёт](screenshots/04-lag.png)

## Часть 4. Теорема CAP

Наша настройка тяготеет к **A (доступности)**: запись подтверждается сразу после
фиксации на primary (synchronous_commit по умолчанию — локальный commit), реплика
догоняет асинхронно. Чтение со standby не блокируется ничем — даже когда primary
лежит, список товаров продолжает отдаваться. Система всегда отвечает, но иногда
устаревшими данными — классический AP-уклон.

Сместиться к **C**: включить синхронную репликацию —
`synchronous_commit=on` + `synchronous_standby_names=*`. Тогда primary ждёт
подтверждения реплики перед ответом «записано». Цена: каждая запись медленнее
на сетевой обмен, а если реплика недоступна — **записи падают целиком**:
согласованность куплена доступностью записи.

Вывод: выбор между A и C — это выбор нагрузки, а не «правильности». Для каталога
товаров устаревание на доли секунды терпимо, потеря доступности записи при падении
реплики — нет, поэтому здесь асинхронная репликация — осознанный AP-выбор.

## Часть 5. Failover (ручной)

1. `docker compose stop postgres-primary` → создание записи падает (503,
   connection refused).
2. **Чтение продолжает работать** — standby жив, `hot_standby` отдаёт данные.
3. Промоушен: `docker compose exec -u postgres postgres-standby pg_ctl promote -D /var/lib/postgresql/data`
   — реплика выходит из режима standby и становится полноценным primary
   (`server promoted`, `pg_is_in_recovery() = f`).
4. Переключаем сервис: правим `PRIMARY_DSN` в docker-compose.yml на
   `postgres-standby:5432`, `docker compose up -d app` — запись снова работает.

**Что было бы, если бы старый primary вернулся:** split-brain — два узла считают
себя primary, каждый принимает записи, данные расходятся необратимо. PostgreSQL
сам такой конфликт не разрешает. Поэтому перед возвратом старый primary нельзя
просто запустить: его данные уничтожаются, и узел заново подключается как реплика
через `pg_basebackup` с нового primary.

**Как это автоматизируют в проде:** Patroni (или Stolon) — держат кворум, сами
детектят отказ, повышают реплику и ограждают (fencing) старый primary от записи;
managed-решения (AWS RDS Multi-AZ) делают то же самое под капотом.

![Ошибка записи при упавшем primary](screenshots/05-write-fail.png)
![Чтение живо при мёртвом primary](screenshots/06-read-alive.png)
![Промоушен реплики](screenshots/07-promotion.png)
![Запись снова работает после failover](screenshots/08-after-failover.png)

## Часть 6. Мониторинг

Метрики отдаёт postgres-exporter (подключён к primary), Prometheus скрейпит
каждые 15 секунд, Grafana рисует дашборд, алерты уходят в Alertmanager → webhook.

### Дашборд «ShopEasy PostgreSQL Replication»

| Панель | Запрос | Что показывает |
|---|---|---|
| Primary доступен | `pg_up` | Экспортёр достучался до БД |
| Отставание реплики | `pg_stat_replication_pg_wal_lsn_diff{state="streaming"} or vector(0)` | Отставание в байтах WAL |
| Подключено standby | `count(...) or vector(0)` | Сколько реплик стримит |
| Записей в секунду | `rate(pg_stat_database_xact_commit{datname="shopdb"}[1m])` | Интенсивность записи |
| Соединения | `pg_stat_database_numbackends{datname="shopdb"}` | Нагрузка по подключениям |

### Три алерта

1. **PgPrimaryDown** — `pg_up == 0`, 1 минута, critical. Нет primary — нет записи:
   каталог перестаёт пополняться, сервис деградирует. Базовый health-check.
2. **StandbyNotStreaming** — `absent(pg_stat_replication_pg_wal_lsn_diff{state="streaming"})`,
   2 минуты, critical. Запись продолжает работать, но чтение падает (сервис читает
   с реплики), а резерв для failover исчез: следующая авария primary = потеря данных.
   Тихий инцидент: «всё работает» до первой настоящей аварии.
3. **ReplayLagHigh** — `pg_stat_replication_pg_wal_lsn_diff > 52428800` (50 МБ WAL),
   3 минуты, warning. Чтение с реплики всё более устаревшее; при failover тем
   дольше простоев и больше потерь, чем больше накопленный лаг.

![Дашборд](screenshots/09-dashboard.png)
![Алерты Firing](screenshots/10-alerts.png)

## Подводные камни

- `pg_ctl` в контейнере нельзя запускать от root — промоушен делается
  с `-u postgres`.
- После промоушена реплика больше не вернётся в standby сама — только через
  пересоздание из basebackup нового primary.
- Имена метрик postgres-exporter зависят от версии — проверить через
  `curl http://192.168.100.198:9188/metrics | grep replication`.
- Инициализация (`docker-entrypoint-initdb.d`) выполняется только при первом
  создании volume — при пересоздании с чистыми томами всё поднимется заново.

## Скриншоты

| Файл | Что на кадре |
|---|---|
| `01-app.png` | Страница сервиса, статус «записан в primary» |
| `02-streaming.png` | Логи standby: `started streaming WAL from primary` |
| `03-standby-ro.png` | Запись в primary, чтение со standby, ошибка INSERT на реплике |
| `04-lag.png` | Нагрузка: список без свежих записей + вывод `pg_stat_replication` |
| `05-write-fail.png` | Ошибка записи при остановленном primary |
| `06-read-alive.png` | Чтение живо при мёртвом primary |
| `07-promotion.png` | `pg_ctl promote` + `docker compose ps` |
| `08-after-failover.png` | Запись снова работает после переключения `PRIMARY_DSN` |
| `09-dashboard.png` | Дашборд Grafana |
| `10-alerts.png` | Алерты Firing |
