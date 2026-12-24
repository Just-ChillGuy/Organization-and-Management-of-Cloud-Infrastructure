import json, os, random, socket, subprocess, sys, threading, time, urllib.request

RUN = "/tmp/shopeasy-stand"
HERE = os.path.dirname(os.path.abspath(__file__))
CONFIGS = {
    "base": {"WEB_CHECK": "inter 15s fall 2 rise 3", "API_CHECK": "inter 10s fall 2 rise 3",
             "CHECK_TIMEOUT": "5s", "TTL": "30", "LOOP": "10", "RETRY": "10", "DB_MODE": "direct"},
    "tuned": {"WEB_CHECK": "inter 5s fall 2 rise 2", "API_CHECK": "inter 5s fall 2 rise 2",
              "CHECK_TIMEOUT": "2s", "TTL": "20", "LOOP": "5", "RETRY": "5", "DB_MODE": "nlb"},
}


def sh(*a, env=None):
    return subprocess.run([f"{HERE}/stand.sh", *a], env={**os.environ, **(env or {})},
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True).stdout.strip()


def lb():
    s = socket.socket(socket.AF_UNIX)
    s.connect(f"{RUN}/haproxy.sock")
    s.sendall(b"show stat\n")
    d = b""
    while b := s.recv(65536):
        d += b
    return {f"{r[0]}/{r[1]}": r[17].split()[0] for l in d.decode().splitlines()
            if (r := l.split(",")) and r[0].startswith("tg-") and r[1].startswith("az")}


def role(z):
    try:
        with urllib.request.urlopen(f"http://10.99.{z}.10:8008/patroni", timeout=0.5) as r:
            d = json.load(r)
    except urllib.error.HTTPError as e:
        d = json.load(e)
    except Exception:
        return "unreachable"
    return "primary" if d.get("role") in ("master", "primary") and d.get("state") == "running" else \
        d.get("replication_state") or d.get("state", "?")


def run(scenario, config, n):
    env = CONFIGS[config]
    sh("up", env=env)
    for _ in range(120):
        r = [role(z) for z in (1, 2, 3)]
        if r[0] == "primary" and r[1:] == ["streaming"] * 2:
            break
        time.sleep(1)
    sh("sql", "10.99.1.10", "create database shopeasy", "postgres")
    sh("sql", "10.99.1.10", "create table products(id int primary key, name text); insert into products values (1,'tv');"
       "create table orders(id uuid primary key, created_at timestamptz default clock_timestamp())")
    for _ in range(120):
        sync = sh("sql", "10.99.1.10", "select application_name from pg_stat_replication where sync_state='sync'")
        if sync and all(v == "UP" for v in lb().values()):
            break
        time.sleep(1)
    else:
        raise SystemExit("stand is not ready")
    time.sleep(10)
    out = f"{HERE}/results/{scenario}-{config}-{n}"
    events, stop = [], threading.Event()

    def event(what):
        events.append((time.time(), what))

    def watch_lb():
        prev = lb()
        while not stop.is_set():
            cur = lb()
            for k in cur:
                if cur[k] != prev[k]:
                    event(f"lb {k} {cur[k]}")
                    if scenario == "instance" and k == "tg-frontend/az1" and cur[k] == "DOWN":
                        subprocess.Popen([f"{HERE}/stand.sh", "app", "frontend", "1"], env={**os.environ, **env})
                        event("asg launch frontend az1")
            prev = cur
            time.sleep(0.2)

    def watch_db(z):
        prev = role(z)
        while not stop.is_set():
            cur = role(z)
            if cur != prev:
                event(f"db az{z} {cur}")
            prev = cur
            time.sleep(0.2)

    ths = [threading.Thread(target=watch_lb)] + [threading.Thread(target=watch_db, args=(z,)) for z in (1, 2, 3)]
    [t.start() for t in ths]
    total = 100 if scenario == "instance" else 180
    load = subprocess.Popen([sys.executable, f"{HERE}/load.py", out + ".tsv", str(total)])
    time.sleep(15 + random.random() * 15)
    fault, old_primary = time.time(), None
    if scenario == "instance":
        subprocess.run(f"ip netns pids az1 | xargs ps -o pid=,args= -p | awk '/app.py frontend/{{print $1}}' | xargs kill -9", shell=True)
        event("FAULT kill -9 frontend az1")
    else:
        subprocess.run("ip link set veth1 down", shell=True)
        event("FAULT az1 isolated")
        time.sleep(60)
        old_primary = subprocess.run(
            ["ip", "netns", "exec", "az1", "psql", "-h", "127.0.0.1", "-U", "postgres", "-Atc",
             "select case when pg_is_in_recovery() then 'read-only' else 'read-write' end"],
            capture_output=True, text=True, timeout=20).stdout.strip() or "stopped"
        time.sleep(30)
        subprocess.run("ip link set veth1 up", shell=True)
        event("az1 restored")
    load.wait()
    stop.set()
    [t.join() for t in ths]
    prim = next(z for z in (1, 2, 3) if role(z) == "primary")
    acked = {l.split("\t")[5] for l in open(out + ".tsv").read().splitlines() if l.split("\t")[1:3] == ["order", "201"]}
    db = {z: set(sh("sql", f"10.99.{z}.10", "select id from orders").split()) for z in (1, 2, 3)}
    json.dump({"fault": fault, "sync_before": sync, "primary_after": prim, "old_primary_isolated": old_primary, "acked": len(acked),
               "lost": len(acked - db[prim]), "rows": {z: len(v) for z, v in db.items()},
               "roles_after": [role(z) for z in (1, 2, 3)],
               "events": [(round(t - fault, 1), e) for t, e in events]}, open(out + ".json", "w"), indent=1)
    sh("down")


os.makedirs(f"{HERE}/results", exist_ok=True)
if __name__ == "__main__":
    for spec in sys.argv[1:]:
        sc, cf, n = spec.split("-")
        run(sc, cf, n)
        print(spec, "done", flush=True)
