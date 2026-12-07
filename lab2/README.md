# Лаба 2 — Полный мониторинг сервиса ShopEasy API
 
Для API-бэкенда интернет-магазина ShopEasy (проект из Лабы 1) поднят стек observability: метрики, логи, трейсы и алерты. Всё разворачивается через Docker Compose на одной локальной VM (Debian 13).
 
## Что поднято
 
| Компонент | Роль | Порт |
|---|---|---|
| shopeasy-api | Заглушка API-бэкенда (FastAPI) | 8080 |
| Prometheus | Сбор метрик (pull), вычисление правил алертов | 9090 |
| Grafana | Дашборд RED, просмотр логов (Loki) и трейсов (Jaeger) | 3000 |
| Loki | Хранилище логов | 3100 |
| Promtail | Агент: читает логи Docker-контейнеров и отправляет в Loki | 9080 (внутри сети) |
| Jaeger (all-in-one) | Приём трейсов по OTLP, UI трейсов | 16686 |
| Alertmanager | Группировка и доставка алертов | 9093 |
| webhook-echo | Получатель алертов: печатает входящие уведомления в лог | внутри сети |
 
Сервисы находятся в одной сети Docker Compose и обращаются друг к другу по имени (например, `shopeasy-api:8080`).
 
## Структура
 
```
lab2/
├── README.md
├── docker-compose.yml
├── app/                  # main.py, requirements.txt, Dockerfile
├── prometheus/           # prometheus.yml, alerts.yml
├── alertmanager/         # alertmanager.yml
├── loki/                 # loki-config.yml
├── promtail/             # promtail-config.yml
├── grafana/
│   ├── provisioning/     # datasources, провайдер дашбордов
│   └── dashboards/       # shopeasy-red.json
└── screenshots/
```
 
## Как запустить
 
```bash
cd lab2
docker compose up -d --build
docker compose ps
```
 
Адреса (`<IP-VM>` — адрес виртуальной машины, в моём случае `192.168.100.198`):
 
- Сервис с кнопками: `http://<IP-VM>:8080`
- Grafana: `http://<IP-VM>:3000` (admin / admin)
- Prometheus: `http://<IP-VM>:9090`
- Alertmanager: `http://<IP-VM>:9093`
- Jaeger: `http://<IP-VM>:16686`
 
Источники данных (Prometheus, Loki, Jaeger) и дашборд подключаются автоматически через provisioning.
 
## Заглушка сервиса
 
На странице `/` три кнопки для провокации ситуаций:
 
- «Создать ошибку» — `POST /api/orders/fail`: возвращает 500, помечает спан как error, пишет лог уровня error;
- «Создать задержку» — `POST /api/orders/slow`: отвечает за 1–3 с, медленная часть обёрнута во вложенный спан `slow-dependency`;
- «Нагрузка» — `POST /api/orders/load`: сервис делает 50 запросов `POST /api/orders` к самому себе.
 
Остальные эндпоинты: `GET /api/products`, `GET /api/products/{id}`, `POST /api/orders`, `GET /api/orders/{id}`, `GET /api/health`, `GET /metrics`.
 
Метрики на `/metrics`: `http_requests_total{method,handler,status}`, `http_request_errors_total{method,handler}`, гистограмма `http_request_duration_seconds` и бизнес-счётчик `orders_created_total{status}`.
 
## Метрики (Prometheus)
 
Prometheus опрашивает `shopeasy-api:8080/metrics` каждые 15 секунд. В `Status → Targets` оба job (`prometheus` и `shopeasy-api`) находятся в состоянии UP.
 
![Prometheus Targets](screenshots/prometheus-targets.png)
 
## Дашборд (Grafana, RED)
 
| Панель | Запрос | Что показывает |
|---|---|---|
| RPS | `sum(rate(http_requests_total{job="shopeasy-api"}[1m]))` | Интенсивность запросов (Rate) |
| Доля ошибок | `sum(rate(http_request_errors_total{job="shopeasy-api"}[1m])) / sum(rate(http_requests_total{job="shopeasy-api"}[1m]))` | Доля ответов 5xx (Errors) |
| p95 | `histogram_quantile(0.95, sum(rate(http_request_duration_seconds_bucket{job="shopeasy-api"}[1m])) by (le))` | 95-й перцентиль времени ответа (Duration) |
 
**Почему RED.** Сервис обрабатывает пользовательские запросы, и три метрики отвечают на главные вопросы: сколько нас используют, ломается ли и насколько быстро отвечает. Метрики хоста (USE) для этой лабы не нужны.
 
**Почему p95, а не среднее.** Среднее скрывает хвост медленных запросов, а p95 показывает опыт 5% самых неудачливых пользователей.
 
**Результат.** После нажатия кнопок графики отреагировали: доля ошибок поднялась до 0.5 после «Создать ошибку», RPS выросла примерно до 2.3 req/s после «Нагрузки», p95 подскочил примерно до 1.9 с после «Создать задержку».
 
![Дашборд RED](screenshots/dashboard.png)
 
## Логи (Loki + Promtail)
 
Сервис пишет структурированные JSON-логи (structlog): `level`, `event`, `timestamp`, `trace_id`. Promtail через Docker socket читает stdout выбранных контейнеров и отправляет в Loki с лейблами `container` и `service`.
 
`trace_id` не вынесен в лейбл Loki: у него огромная кардинальность, и это раздуло бы индекс. Он остаётся в теле строки и извлекается через `| json`.
 
Запрос для поиска ошибки:
 
```logql
{service="shopeasy-api"} | json | level="error"
```
 
После нажатия «Создать ошибку» в логах найдена запись с `event="order_failed"`, `level="error"` и `trace_id`:
 
![Ошибка в логах](screenshots/logs-error.png)
 
## Трейсы (OpenTelemetry → Jaeger)
 
Сервис инструментирован OpenTelemetry SDK. Автоинструментирование FastAPI создаёт корневой спан на каждый запрос, спан `slow-dependency` показывает, куда ушло время в «задержке», а спан ошибки получает status=error. Экспорт идёт по OTLP/HTTP (порт 4318) в Jaeger, адрес задаётся переменной `OTEL_EXPORTER_OTLP_ENDPOINT`.
 
**Задержка.** Трейс `POST /api/orders/slow` длится 1.49 с, в водопаде виден длинный вложенный спан `slow-dependency`:
 
![Трейс задержки](screenshots/jaeger-slow.png)
 
**Ошибка.** Трейс `POST /api/orders/fail` содержит помеченные красным спаны с ошибкой:
 
![Трейс ошибки](screenshots/jaeger-error.png)
 
**Связь лога и трейса.** `trace_id` из лога вставляется в поле Lookup by Trace ID в Jaeger, и открывается тот же трейс. Тот же трейс открывается и в Grafana (источник данных Jaeger, режим TraceID):
 
![Поиск по trace_id в Jaeger](screenshots/jaeger-lookup.png)
![Трейс в Grafana](screenshots/grafana-jaeger.png)
 
## Алерты
 
Три правила лежат в `prometheus/alerts.yml`. Prometheus вычисляет их каждые 15 секунд, сработавшие алерты уходят в Alertmanager, а тот отправляет уведомление на webhook (контейнер `webhook-echo`).
 
### 1. HighErrorRate (critical)
 
```promql
sum(rate(http_request_errors_total{job="shopeasy-api"}[1m]))
/
sum(rate(http_requests_total{job="shopeasy-api"}[1m])) > 0.05
```
 
`for: 30s`.
 
- **Что ловит:** доля ответов 5xx выше 5%.
- **Чем грозит:** покупатели не могут оформить заказ, магазин теряет деньги. Нужно вмешиваться сразу.
- **Почему так:** 5% достаточно мало, чтобы заметить проблему рано, и достаточно много, чтобы не реагировать на единичную ошибку; `for` отсекает кратковременные выбросы.
 
### 2. HighLatencyP95 (warning)
 
```promql
histogram_quantile(0.95,
  sum(rate(http_request_duration_seconds_bucket{job="shopeasy-api"}[2m])) by (le)
) > 0.5
```
 
`for: 30s`.
 
- **Что ловит:** 95-й перцентиль времени ответа выше 0.5 с.
- **Чем грозит:** сервис тормозит, даже если ошибок нет; пользователи уходят из-за медленных страниц, растёт доля брошенных корзин.
- **Почему так:** обычные запросы заглушки укладываются в 0.1 с, поэтому порог 0.5 с уверенно отделяет деградацию от нормы.
 
### 3. RequestRateSpike (info)
 
```promql
sum(rate(http_requests_total{job="shopeasy-api"}[1m])) > 0.5
```
 
`for: 15s`.
 
- **Что ловит:** резкий рост интенсивности запросов.
- **Чем грозит:** возможна атака, баг в клиенте или всплеск популярности; сервис может перестать справляться с нагрузкой.
- **Почему так:** в покое трафика почти нет, а «Нагрузка» даёт несколько req/s, поэтому порог 0.5 надёжно срабатывает. Для реального магазина порог подбирается по фактической статистике.
 
### Проверка срабатывания
 
Алерты проходят состояния Inactive → Pending (ждут `for`) → Firing. Так выглядит `HighErrorRate` в состоянии Pending после серии нажатий «Создать ошибку» (значение 100%):
 
![HighErrorRate в Pending](screenshots/alerts-prometheus-pending.png)
 
Сработавшие алерты в Prometheus и в Alertmanager (после «Нагрузки» `RequestRateSpike` достиг 3.67 req/s):
 
![Алерты в Prometheus](screenshots/alerts-prometheus.png)
![Алерты в Alertmanager](screenshots/alerts-alertmanager.png)
 
Доставка уведомления получателю подтверждается логом `webhook-echo`: Alertmanager отправил POST с данными алерта `HighErrorRate` (в том числе уведомление `status: resolved` после спада ошибок, так как включён `send_resolved`):
 
```
webhook-echo  | "receiver": "webhook",
webhook-echo  | "status": "resolved",
webhook-echo  | "alertname": "HighErrorRate", "severity": "critical"
webhook-echo  | "description": "Текущая доля ошибок: 100%"
webhook-echo  | ::ffff:172.18.0.8 - - [07/Dec/2026:13:48:38 +0000] "POST / HTTP/1.1" 200 2779 "-" "Alertmanager/0.27.0"
```
 
## Как проверить, что всё работает
 
1. Prometheus → Status → Targets: все job в состоянии UP.
2. Нажать кнопки на `http://<IP-VM>:8080`: графики на дашборде реагируют.
3. Grafana → Explore → Loki: найти ошибку запросом `level="error"` и скопировать `trace_id`.
4. Jaeger: найти тот же трейс по `trace_id`, в нём виден красный спан (ошибка) или спан `slow-dependency` (задержка).
5. Prometheus → Alerts: алерты проходят Inactive → Pending → Firing; уведомления видны в Alertmanager и в `docker compose logs webhook-echo`.
 