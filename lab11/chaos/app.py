import json, os, sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import psycopg2

ROLE, ZONE, IP = sys.argv[1], sys.argv[2], sys.argv[3]
PORT = 80 if ROLE == "frontend" else 8080
AUTH = "user=postgres password=postgres dbname=shopeasy connect_timeout=5 options='-c statement_timeout=5000'"
if os.environ.get("DB_MODE") == "nlb":
    WRITE = f"host=10.99.0.1 port=5000 {AUTH}"
    READ = f"host=10.99.0.1 port=5001 {AUTH}"
else:
    HOSTS = "host=10.99.1.10,10.99.2.10,10.99.3.10 port=5432"
    WRITE = f"{HOSTS} target_session_attrs=read-write {AUTH}"
    READ = f"{HOSTS} target_session_attrs=any {AUTH}"


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def reply(self, code, body):
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Zone", ZONE)
        self.end_headers()
        self.wfile.write(data)

    def query(self, dsn, sql, args):
        conn = psycopg2.connect(dsn)
        try:
            with conn, conn.cursor() as cur:
                cur.execute(sql, args)
                return cur.fetchone()
        finally:
            conn.close()

    def do_GET(self):
        if self.path in ("/health", "/api/health", "/"):
            return self.reply(200, {"zone": ZONE})
        try:
            row = self.query(READ, "select name from products where id=%s", (1,))
            self.reply(200, {"zone": ZONE, "name": row[0]})
        except Exception as e:
            self.reply(503, {"error": str(e)[:200]})

    def do_POST(self):
        order_id = self.rfile.read(int(self.headers["Content-Length"])).decode()
        try:
            self.query(WRITE, "insert into orders(id) values (%s) returning id", (order_id,))
            self.reply(201, {"zone": ZONE, "id": order_id})
        except Exception as e:
            self.reply(503, {"error": str(e)[:200]})

    def log_message(self, *a):
        pass


class Server(ThreadingHTTPServer):
    request_queue_size = 128
    daemon_threads = True


Server((IP, PORT), Handler).serve_forever()
