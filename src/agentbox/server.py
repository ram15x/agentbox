"""Local dashboard: `agentbox serve` (live) and `agentbox export` (static files).

Binds to 127.0.0.1 by default, answers GET only, rejects requests whose Host header is not this
machine (so a web page cannot reach it through DNS rebinding), and never runs the intent audit
(that sends code to an LLM provider, so it stays an explicit CLI action).
"""

from __future__ import annotations

import json
import re
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

from . import report, views
from .store import connect, db_path

ID = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")


def dashboard_html(rows, link: str, api: str | None) -> str:
    tpl = (Path(__file__).parent / "dashboard_template.html").read_text(encoding="utf-8")
    data = {"sessions": rows, "link": link, "api": api, "store": str(db_path())}
    return tpl.replace("__DATA__", report._embed(data))


def stamp(con, sid: str) -> dict:
    r = con.execute("SELECT COUNT(*) n, MAX(ts) last FROM events WHERE session_id=?", (sid,)).fetchone()
    snap = con.execute("SELECT MAX(id) FROM snapshots WHERE session_id=?", (sid,)).fetchone()[0]
    aud = con.execute("SELECT MAX(id) FROM audits WHERE session_id=?", (sid,)).fetchone()[0]
    end = con.execute("SELECT end_ts FROM sessions WHERE session_id=?", (sid,)).fetchone()
    last = r["last"] or 0
    live = (time.time() - last) < views.LIVE_WINDOW and not (end and end["end_ts"] and end["end_ts"] >= last)
    return {"stamp": f"{r['n']}:{snap}:{aud}", "live": live}


class Handler(BaseHTTPRequestHandler):
    server_version = "agentbox"
    allowed_hosts: set = set()

    def log_message(self, fmt, *args):  # quiet
        pass

    def _send(self, code, body, ctype="text/html; charset=utf-8"):
        b = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(b)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
            "connect-src 'self'; img-src 'self' data:; base-uri 'none'; form-action 'none'",
        )
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):  # noqa: N802
        host = (self.headers.get("Host") or "").lower()
        if host not in self.allowed_hosts:
            return self._send(403, "Forbidden: AgentBox only answers requests addressed to this machine.", "text/plain")
        path = unquote(urlparse(self.path).path)
        con = connect()
        try:
            if path == "/":
                return self._send(200, dashboard_html(views.session_rows(con), "/s/{id}", "/api/sessions"))
            if path == "/api/ping":
                from . import __version__

                return self._send(200, json.dumps({"agentbox": __version__}), "application/json")
            if path == "/api/sessions":
                return self._send(200, json.dumps({"sessions": views.session_rows(con)}), "application/json")
            m = re.match(r"^/(s|api/s)/([^/]+)(/stamp)?$", path)
            if m and ID.match(m.group(2)):
                sid = m.group(2)
                if not con.execute("SELECT 1 FROM sessions WHERE session_id=?", (sid,)).fetchone():
                    return self._send(404, "No such session.", "text/plain")
                if m.group(1) == "api/s" and m.group(3):
                    return self._send(200, json.dumps(stamp(con, sid)), "application/json")
                if m.group(1) == "s" and not m.group(3):
                    from .cli import session_html

                    return self._send(200, session_html(con, sid, links={"index": "/", "stamp": f"/api/s/{sid}/stamp"}))
            return self._send(404, "Not found.", "text/plain")
        except Exception as e:  # show the problem instead of a dropped connection
            return self._send(500, f"AgentBox could not build this page: {type(e).__name__}: {e}", "text/plain")
        finally:
            con.close()

    def _reject(self, code, body=""):
        """Refuse a POST. Read the (small) request body first: closing a socket that still has unread data
        makes Windows reset the connection, and the client then sees an abort instead of the status code."""
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if 0 < n <= 65_536:
                self.rfile.read(n)
        except Exception:
            pass
        return self._send(code, body, "text/plain")

    def do_POST(self):  # noqa: N802
        """Hook events from coding agents (HTTP hooks): POST /hook/<agent>.
        Requires the custom header X-AgentBox, which a web page cannot send to this server without a
        CORS preflight this server never approves, so other sites cannot inject events."""
        host = (self.headers.get("Host") or "").lower()
        path = urlparse(self.path).path
        m = re.match(r"^/hook(?:/(claude|codex|gemini|cursor))?$", path)
        if host not in self.allowed_hosts:
            return self._reject(403)
        if not m:
            return self._reject(405, "Read-only. Hook events go to POST /hook/<agent>.")
        if self.headers.get("X-AgentBox") != "1":
            return self._reject(403)
        try:
            n = int(self.headers.get("Content-Length") or 0)
            if n <= 0 or n > 8_000_000:
                return self._reject(413 if n else 400)
            payload = json.loads(self.rfile.read(n).decode("utf-8"))
            if not isinstance(payload, dict):
                return self._send(400, "", "text/plain")
            if self.headers.get("X-AgentBox-Dry") != "1":
                from .collector import record

                record(payload, agent=m.group(1))
        except Exception:  # never make the agent show an error for a recording problem
            pass
        self.send_response(204)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_OPTIONS(self):  # noqa: N802  (no CORS: browsers may not POST events)
        self._send(405, "", "text/plain")

    def do_PUT(self):  # noqa: N802
        self._send(405, "Read-only.", "text/plain")

    do_DELETE = do_PATCH = do_PUT


def make_server(host="127.0.0.1", port=8765):
    ThreadingHTTPServer.daemon_threads = True
    srv = ThreadingHTTPServer((host, port), Handler)
    p = srv.server_address[1]
    Handler.allowed_hosts = {f"127.0.0.1:{p}", f"localhost:{p}", f"[::1]:{p}"}
    if host not in ("127.0.0.1", "localhost", "::1"):
        Handler.allowed_hosts.add(f"{host}:{p}")
    return srv


def serve(host="127.0.0.1", port=8765, open_browser=True) -> int:
    if host not in ("127.0.0.1", "localhost", "::1"):
        print(f"Warning: listening on {host} exposes your recorded prompts and code to that network.", file=sys.stderr)
    try:
        srv = make_server(host, port)
    except OSError as e:
        print(f"Could not listen on {host}:{port} ({e}). Try another port: agentbox serve --port 8770", file=sys.stderr)
        return 1
    url = f"http://127.0.0.1:{srv.server_address[1]}/"
    print(f"AgentBox dashboard: {url}   (Ctrl+C to stop)")
    if open_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
    return 0


def export(out: Path) -> int:
    from .cli import session_html

    con = connect()
    out.mkdir(parents=True, exist_ok=True)
    (out / "s").mkdir(exist_ok=True)
    rows = views.session_rows(con)
    n = 0
    for r in rows:
        if not ID.match(r["id"]):
            continue
        try:
            html = session_html(con, r["id"], links={"index": "../index.html"})
        except Exception as e:  # one broken session must not stop the export
            html = f"<!doctype html><meta charset=utf-8><p>Could not build this session: {type(e).__name__}</p>"
        (out / "s" / f"{r['id']}.html").write_text(html, encoding="utf-8")
        n += 1
    (out / "index.html").write_text(dashboard_html(rows, "s/{id}.html", None), encoding="utf-8")
    return n
