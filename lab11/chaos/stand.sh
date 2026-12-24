#!/bin/bash
set -e
cd "$(dirname "$0")"
RUN=/tmp/shopeasy-stand
PY=/usr/bin/python3.12
WEB_CHECK=${WEB_CHECK:-"inter 15s fall 2 rise 3"}
API_CHECK=${API_CHECK:-"inter 10s fall 2 rise 3"}
CHECK_TIMEOUT=${CHECK_TIMEOUT:-5s}
DB_MODE=${DB_MODE:-direct}
TTL=${TTL:-30}; LOOP=${LOOP:-10}; RETRY=${RETRY:-10}

app() {
  DB_MODE=$DB_MODE ip netns exec az$2 setsid $PY app.py $1 az$2 10.99.$2.10 >/dev/null 2>&1 &
  echo $! > $RUN/$1-$2.pid
}

down() {
  for z in 1 2 3; do ip netns pids az$z 2>/dev/null | xargs -r kill -9 || true; done
  [ -f $RUN/haproxy.pid ] && kill -9 $(cat $RUN/haproxy.pid) 2>/dev/null || true
  sleep 1
  for z in 1 2 3; do ip link del veth$z 2>/dev/null || true; ip netns del az$z 2>/dev/null || true; done
  ip link del br-region 2>/dev/null || true
  rm -rf $RUN
}

up() {
  down
  mkdir -p $RUN; chmod 777 $RUN
  ip link add br-region type bridge
  ip addr add 10.99.0.1/16 dev br-region
  ip link set br-region up
  for z in 1 2 3; do
    ip netns add az$z
    ip link add veth$z type veth peer name eth0 netns az$z
    ip link set veth$z master br-region up
    ip -n az$z addr add 10.99.$z.10/16 dev eth0
    ip -n az$z link set eth0 up
    ip -n az$z link set lo up
  done
  C="az1=http://10.99.1.10:2380,az2=http://10.99.2.10:2380,az3=http://10.99.3.10:2380"
  for z in 1 2 3; do
    ip netns exec az$z setsid etcd --name az$z --data-dir $RUN/etcd$z \
      --listen-peer-urls http://10.99.$z.10:2380 --initial-advertise-peer-urls http://10.99.$z.10:2380 \
      --listen-client-urls http://10.99.$z.10:2379,http://127.0.0.1:2379 --advertise-client-urls http://10.99.$z.10:2379 \
      --initial-cluster $C --initial-cluster-state new >$RUN/etcd$z.log 2>&1 &
  done
  sleep 3
  for z in 1 2 3; do
    mkdir -p $RUN/sock$z; chmod 777 $RUN/sock$z
    cat > $RUN/patroni$z.yml <<Y
scope: shopeasy
name: pg-az$z
restapi: {listen: "10.99.$z.10:8008", connect_address: "10.99.$z.10:8008"}
etcd3: {hosts: ["10.99.1.10:2379", "10.99.2.10:2379", "10.99.3.10:2379"]}
bootstrap:
  dcs:
    ttl: $TTL
    loop_wait: $LOOP
    retry_timeout: $RETRY
    synchronous_mode: true
    postgresql: {use_pg_rewind: true, use_slots: true}
  initdb: [{encoding: UTF8}, data-checksums]
postgresql:
  listen: "0.0.0.0:5432"
  connect_address: "10.99.$z.10:5432"
  data_dir: $RUN/pg$z
  bin_dir: /usr/lib/postgresql/16/bin
  pgpass: $RUN/pgpass$z
  pg_hba: ["local all all trust", "host all all 127.0.0.1/32 trust", "host all all 10.99.0.0/16 scram-sha-256", "host replication all 127.0.0.1/32 trust", "host replication all 10.99.0.0/16 scram-sha-256"]
  authentication:
    superuser: {username: postgres, password: postgres}
    replication: {username: replicator, password: replicator}
  parameters: {unix_socket_directories: $RUN/sock$z, max_connections: 200}
Y
    ip netns exec az$z setsid setpriv --reuid postgres --regid postgres --init-groups \
      env HOME=$RUN $PY /usr/bin/patroni $RUN/patroni$z.yml >$RUN/patroni$z.log 2>&1 &
    [ $z = 1 ] && sleep 12
  done
  for z in 1 2 3; do app frontend $z; app api $z; done
  cat > $RUN/haproxy.cfg <<H
global
  stats socket $RUN/haproxy.sock mode 600
  log $RUN/log.sock local0
defaults
  mode http
  retries 0
  timeout connect 10s
  timeout client 60s
  timeout server 60s
  timeout check $CHECK_TIMEOUT
frontend alb
  bind 127.0.0.1:8000
  use_backend tg-api if { path_beg /api/ }
  default_backend tg-frontend
backend tg-frontend
  balance roundrobin
  option httpchk GET /health
  default-server check $WEB_CHECK
  server az1 10.99.1.10:80
  server az2 10.99.2.10:80
  server az3 10.99.3.10:80
backend tg-api
  balance leastconn
  option httpchk GET /api/health
  default-server check $API_CHECK
  server az1 10.99.1.10:8080
  server az2 10.99.2.10:8080
  server az3 10.99.3.10:8080
listen nlb-db-write
  bind 10.99.0.1:5000
  mode tcp
  timeout connect 2s
  option httpchk GET /primary
  default-server check port 8008 inter 5s fall 2 rise 2 on-marked-down shutdown-sessions
  server az1 10.99.1.10:5432
  server az2 10.99.2.10:5432
  server az3 10.99.3.10:5432
listen nlb-db-read
  bind 10.99.0.1:5001
  mode tcp
  timeout connect 2s
  option httpchk GET /read-only
  default-server check port 8008 inter 5s fall 2 rise 2 on-marked-down shutdown-sessions
  server az1 10.99.1.10:5432
  server az2 10.99.2.10:5432
  server az3 10.99.3.10:5432
H
  haproxy -f $RUN/haproxy.cfg -D -p $RUN/haproxy.pid
}

sql() { PGPASSWORD=postgres psql -h $1 -U postgres -d ${3:-shopeasy} -Atc "$2"; }

"$@"
