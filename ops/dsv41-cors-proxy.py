#!/usr/bin/env python3
"""Lightweight CORS gateway for the local vLLM server.

Listens on 0.0.0.0:8001 and forwards to the vLLM backend port.
The backend port is read from /home/ll/dsv41-gateway.conf (JSON, written by
dsv41-port-sync.sh) and re-read whenever the file's mtime changes, so a port
change made in the admin console takes effect without restarting the gateway.
OPTIONS preflights are answered locally with full CORS headers, including
Access-Control-Allow-Private-Network, which the vLLM/Starlette middleware
does not enable. All other requests are streamed through transparently.

[gateway-log 2026-12-01] Since 2026-11-30 the LAN :8000 traffic is iptables
REDIRECTed here, so this gateway (not vLLM) is the only place that still sees
the real caller address: the proxied connection to the backend leaves from
127.0.0.1. The access line below mirrors uvicorn's format on purpose, so the
console's "client IP" collector can parse it with the same regex, and
X-Forwarded-For is forwarded for backends that honour --proxy-headers.
"""
import http.client
import http.server
import json
import os
import socketserver

CONF_FILE = "/home/ll/dsv41-gateway.conf"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8000
LISTEN_PORT = 8001

# Access log for the console's "调用方 IP" collector: one uvicorn-shaped line per
# forwarded request. Rotated in place when it grows past ACCESS_LOG_MAX.
ACCESS_LOG = "/home/ll/deploy/dsv41-gateway-access.log"
ACCESS_LOG_MAX = 8 * 1024 * 1024

DEFAULT_METHODS = "GET, POST, PUT, PATCH, DELETE, OPTIONS, HEAD"
VARY = ("Origin, Access-Control-Request-Method, "
        "Access-Control-Request-Headers, Access-Control-Request-Private-Network")

SKIP_REQ = {"host", "connection", "proxy-connection", "content-length", "transfer-encoding"}
SKIP_RESP = {"connection", "transfer-encoding", "content-length"}

_backend = {"mtime": None, "host": DEFAULT_HOST, "port": DEFAULT_PORT}


def backend():
    """Current backend (host, port); hot-reloaded from the conf file by mtime."""
    try:
        st = os.stat(CONF_FILE)
        if st.st_mtime != _backend["mtime"]:
            with open(CONF_FILE, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            host = str(data.get("backend_host") or DEFAULT_HOST)
            port = int(data.get("backend_port") or DEFAULT_PORT)
            if 1024 <= port <= 65535:
                _backend.update(mtime=st.st_mtime, host=host, port=port)
    except Exception:
        pass
    return _backend["host"], _backend["port"]


def append_access(ip, port, method, path, status):
    """Append one uvicorn-shaped access line; never raise into the request path."""
    try:
        clean = str(path or "/")
        if " " in clean:
            clean = clean.split(" ", 1)[0]
        line = 'INFO:     %s:%d - "%s %s HTTP/1.1" %d OK\n' % (
            ip, int(port or 0), method, clean, int(status))
        try:
            if os.path.getsize(ACCESS_LOG) > ACCESS_LOG_MAX:
                os.replace(ACCESS_LOG, ACCESS_LOG + ".1")
        except OSError:
            pass
        with open(ACCESS_LOG, "a", encoding="utf-8") as fh:
            fh.write(line)
    except Exception:
        pass


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        pass

    def _preflight(self):
        body = b"OK"
        self.send_response(200)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods",
                         self.headers.get("Access-Control-Request-Method") or DEFAULT_METHODS)
        self.send_header("Access-Control-Allow-Headers",
                         self.headers.get("Access-Control-Request-Headers") or "*")
        self.send_header("Access-Control-Allow-Private-Network", "true")
        self.send_header("Access-Control-Max-Age", "600")
        self.send_header("Vary", VARY)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)
        self.close_connection = True

    def do_OPTIONS(self):
        self._preflight()

    def _proxy(self):
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else None
        host, port = backend()
        client_ip = self.client_address[0]
        client_port = self.client_address[1]
        headers = {}
        for k, v in self.headers.items():
            if k.lower() not in SKIP_REQ:
                headers[k] = v
        headers["Host"] = "%s:%d" % (host, port)
        headers["Connection"] = "close"
        # Real caller address for backends that honour --proxy-headers (vLLM only
        # does so when started with it; harmless when it does not).
        prior = self.headers.get("X-Forwarded-For")
        headers["X-Forwarded-For"] = ("%s, %s" % (prior, client_ip)) if prior else client_ip
        try:
            conn = http.client.HTTPConnection(host, port, timeout=900)
            conn.request(self.command, self.path, body=body, headers=headers)
            resp = conn.getresponse()
        except Exception as exc:
            append_access(client_ip, client_port, self.command, self.path, 502)
            self.send_error(502, "backend error: %s" % exc)
            return

        append_access(client_ip, client_port, self.command, self.path, resp.status)
        self.send_response(resp.status)
        for k, v in resp.getheaders():
            if k.lower() not in SKIP_RESP:
                self.send_header(k, v)
        if self.headers.get("Origin"):
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Private-Network", "true")
            self.send_header("Vary", VARY)
        self.send_header("Connection", "close")
        self.end_headers()
        try:
            while True:
                chunk = resp.read(4096)
                if not chunk:
                    break
                self.wfile.write(chunk)
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            conn.close()
            self.close_connection = True

    do_GET = _proxy
    do_POST = _proxy
    do_PUT = _proxy
    do_PATCH = _proxy
    do_DELETE = _proxy
    do_HEAD = _proxy


class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 128


if __name__ == "__main__":
    Server(("0.0.0.0", LISTEN_PORT), Handler).serve_forever()
