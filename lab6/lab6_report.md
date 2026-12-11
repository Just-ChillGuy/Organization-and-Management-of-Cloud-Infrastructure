## Лаба 6 — Репликация БД (PostgreSQL streaming replication)

Каталог товаров ShopEasy переехал в PostgreSQL: primary + standby, read/write
splitting, replication lag, ручной failover и мониторинг. Подробности —
в [lab6/README.md](https://github.com/Just-ChillGuy/Organization-and-Management-of-Cloud-Infrastructure/blob/main/lab6/README.md).

**Что сделано**

- **Streaming replication:** primary (`wal_level=replica`, `hot_standby=on`)
  и standby, который сам делает `pg_basebackup -R` и стримит WAL. Роль репликации,
  права доступа и схема таблицы — через init-скрипты primary.
- **Сервис каталога** (FastAPI + asyncpg): запись в primary, чтение со standby;
  адреса узлов — в переменных окружения, переключение — правкой конфига.
- **Replication lag:** после «Налить нагрузку» чтение с реплики не видит свежие
  товары, пока она не доиграла WAL; отставание замерено через `pg_stat_replication`
  (`lag_bytes`, `replay_lag`) и по разрыву `max(id)` между primary и репликой.
- **CAP:** конфигурация тяготеет к A — асинхронная реплика отвечает быстро и всегда,
  но чтение бывает устаревшим; сдвиг к C — синхронная репликация
  (`synchronous_standby_names`), плата — латентность записи и её отказ при
  недоступности реплики.
- **Failover:** остановка primary → запись падает, чтение живёт; `pg_ctl promote`
  поднимает реплику, сервис переключается правкой `PRIMARY_DSN`. Разобран
  split-brain при возврате старого primary и его автоматизация (Patroni, fencing).
- **Мониторинг:** postgres-exporter + Prometheus + Grafana; дашборд (доступность,
  lag в байтах WAL, число standby, интенсивность записи) и алерты PgPrimaryDown,
  StandbyNotStreaming, ReplayLagHigh.

**Выводы**

Streaming replication в PostgreSQL прозрачна до байта WAL: видно, что реплика
получает и доигрывает, и потому понятно, откуда берётся lag и чем он грозит —
устаревшими чтениями и риском потери записей при failover. Асинхронная реплика —
выбор в пользу доступности: чтения не останавливаются даже при смерти primary,
зато при промоушене последние недоехавшие записи пропадают. Ручной failover
показал главную опасность репликации — split-brain: PostgreSQL не разрешает
конфликт двух primary сам, этим занимаются кластерные менеджеры с кворумом и
fencing. Из метрик репликации главная — отставание WAL: оно одновременно
меряет свежесть чтений и готовность резерва к подхвату.
