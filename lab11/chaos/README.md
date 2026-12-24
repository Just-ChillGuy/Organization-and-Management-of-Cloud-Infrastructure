# Стенд для chaos-эксперимента

Три «зоны» на сетевых пространствах Linux: в каждой фронтенд, API, PostgreSQL 16 под Patroni и узел etcd. Перед ними HAProxy в роли ALB и NLB.

Нужны Ubuntu 24.04 и root (запускать в отдельной ВМ):

```bash
apt-get install haproxy postgresql-16 etcd-server patroni python3-psycopg2 python3-etcd3 postgresql-client
systemctl disable --now haproxy postgresql etcd patroni
python3 experiment.py instance-base-1 zone-base-1 instance-tuned-1 zone-tuned-1
python3 analyze.py
python3 plot.py
```

Имя прогона: `сценарий-настройки-номер`. Сценарии: `instance` (остановка фронтенда в AZ1), `zone` (отключение AZ1 на 90 с). Настройки: `base` (исходные), `tuned` (после исправлений). `plot.py` ждёт по 3 прогона `zone-base` и `zone-tuned`.

| Файл | Что делает |
|---|---|
| `stand.sh` | `up` поднимает стенд, `down` убирает |
| `app.py` | фронтенд и API |
| `load.py` | нагрузка, пишет каждый запрос в `.tsv` |
| `experiment.py` | прогон: стенд, нагрузка, отказ, журнал событий, сверка заказов |
| `analyze.py`, `plot.py` | сводка и график |
| `results/` | сырые данные 12 прогонов, сводка в `summary.txt` |

Столбцы `.tsv`: время начала, тип запроса, HTTP-код (0 — нет ответа), длительность, зона, id заказа.
