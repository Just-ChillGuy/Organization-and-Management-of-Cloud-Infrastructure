#!/bin/bash
set -e

DATA_DIR=/var/lib/postgresql/data

if [ ! -s "$DATA_DIR/PG_VERSION" ]; then
    echo "standby: data dir is empty, taking base backup from primary..."

    until PGPASSWORD=replpassword pg_isready -h postgres-primary -U repluser; do
        echo "standby: waiting for primary..."
        sleep 2
    done

    # -R: пишет standby.signal и primary_conninfo в postgresql.auto.conf,
    # после запуска узел сам входит в режим standby и начинает стримить WAL
    PGPASSWORD=replpassword pg_basebackup \
        -h postgres-primary \
        -U repluser \
        -D "$DATA_DIR" \
        -Fp -Xs -R -P

    chmod 0700 "$DATA_DIR"
    echo "standby: base backup done, starting as standby"
fi

exec docker-entrypoint.sh postgres
