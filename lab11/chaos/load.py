import http.client, sys, threading, time, uuid

LOG = open(sys.argv[1], "w", buffering=1)
DURATION = float(sys.argv[2])
RATES = {"web": 10, "read": 10, "order": 5}
lock = threading.Lock()


def shot(kind):
    start = time.time()
    order_id = str(uuid.uuid4()) if kind == "order" else "-"
    status, zone = 0, "-"
    try:
        c = http.client.HTTPConnection("127.0.0.1", 8000, timeout=15)
        if kind == "order":
            c.request("POST", "/api/orders", body=order_id)
        else:
            c.request("GET", "/" if kind == "web" else "/api/products/1")
        r = c.getresponse()
        r.read()
        status, zone = r.status, r.getheader("X-Zone") or "-"
        c.close()
    except Exception:
        pass
    with lock:
        LOG.write(f"{start:.3f}\t{kind}\t{status}\t{time.time()-start:.3f}\t{zone}\t{order_id}\n")


def loop(kind, rate):
    t0 = time.time()
    n = 0
    while time.time() - t0 < DURATION:
        threading.Thread(target=shot, args=(kind,), daemon=True).start()
        n += 1
        time.sleep(max(0, t0 + n / rate - time.time()))


ts = [threading.Thread(target=loop, args=i) for i in RATES.items()]
[t.start() for t in ts]
[t.join() for t in ts]
time.sleep(16)
