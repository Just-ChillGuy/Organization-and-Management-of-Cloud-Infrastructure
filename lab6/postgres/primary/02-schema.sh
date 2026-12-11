#!/bin/bash
set -e

# Правила доступа для репликации и приложений
echo "host replication repluser all scram-sha-256" >> "$PGDATA/pg_hba.conf"
echo "host all all all scram-sha-256" >> "$PGDATA/pg_hba.conf"

# Схема создаётся здесь, а не в приложении: так она попадает в pg_basebackup,
# и реплика стартует уже с таблицей — без гонки «чтение до появления таблицы»
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<-EOSQL
    CREATE TABLE IF NOT EXISTS products (
        id SERIAL PRIMARY KEY,
        name TEXT NOT NULL,
        price INT NOT NULL,
        created_at TIMESTAMPTZ NOT NULL DEFAULT now()
    );
EOSQL

echo "Replication user and products table are ready."
