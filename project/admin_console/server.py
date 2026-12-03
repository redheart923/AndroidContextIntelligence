"""Loopback-only HTTP transport, no uploads, arbitrary paths or shell endpoint."""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import secrets
import sqlite3
from urllib.parse import parse_qs, urlsplit

from .commands import validate_inputs
from .graph_queries import search_symbols, subgraph
from .job_logs import read_log
from .preflight import preflight
from .security import LocalAuth
from .build_results import job_view, publication_view

STATIC = Path(__file__).parent / "static"
ASSETS = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
          "/styles.css": ("styles.css", "text/css"), "/state.mjs": ("state.mjs", "text/javascript")}


def create_server(store, policy, *, port=8766, trusted_install_roots=()):
    trusted = {str(Path(root).resolve(strict=True)) for root in trusted_install_roots}
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.0"

        def setup(self):
            super().setup()
            self.connection.settimeout(5)

        def log_message(self, *_):
            pass  # Never log URL tokens, input paths or source content.

        def reply(self, status, value, *, content_type="application/json", cookie=None):
            body = value if isinstance(value, bytes) else json.dumps(value, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", content_type + "; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Security-Policy", "default-src 'self'; connect-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'")
            self.send_header("Referrer-Policy", "no-referrer")
            if cookie:
                self.send_header("Set-Cookie", f"aci_session={cookie}; HttpOnly; SameSite=Strict; Path=/api/v1")
            self.end_headers()
            self.wfile.write(body)

        def dispatch(self, write=False):
            try:
                host = self.headers.get("Host", "")
                if host not in {f"127.0.0.1:{self.server.server_port}", f"localhost:{self.server.server_port}"}:
                    return self.reply(403, {"error": "invalid local Host"})
                origin = f"http://{host}"
                if write and self.headers.get("Origin") != origin:
                    return self.reply(403, {"error": "same-origin request required"})
                parts = urlsplit(self.path)
                path, query = parts.path, parse_qs(parts.query)
                if not write and path in ASSETS:
                    name, mime = ASSETS[path]
                    return self.reply(200, (STATIC / name).read_bytes(), content_type=mime)
                csrf = self.server.auth.session(self.headers.get("Cookie"))
                if path != "/api/v1/session" and not csrf:
                    return self.reply(401, {"error": "open the local entry URL shown in your WSL terminal"})
                if write and path != "/api/v1/session" and not secrets.compare_digest(self.headers.get("X-CSRF-Token", ""), csrf):
                    return self.reply(403, {"error": "CSRF token required"})
                body = {}
                if write:
                    if self.headers.get("Content-Type", "").split(";")[0] != "application/json":
                        return self.reply(415, {"error": "JSON only; file uploads are disabled"})
                    size = int(self.headers.get("Content-Length", "0"))
                    if not 0 < size <= 65536 or self.headers.get("Transfer-Encoding"):
                        return self.reply(413, {"error": "request must be 1..65536 bytes"})
                    body = json.loads(self.rfile.read(size))
                    if not isinstance(body, dict):
                        raise ValueError("JSON object required")
                self.route(path, query, body, write, csrf)
            except PermissionError as exc:
                self.reply(401, {"error": str(exc)})
            except (ValueError, KeyError, TypeError, OSError, sqlite3.Error) as exc:
                self.reply(400, {"error": str(exc)})

        def fields(self, body, allowed, required=()):
            if set(body) - set(allowed) or set(required) - set(body):
                raise ValueError("unknown or missing request fields")

        def route(self, path, query, body, write, csrf):
            store, policy = self.server.store, self.server.policy
            if path == "/api/v1/session":
                if not write:
                    if not csrf:
                        return self.reply(401, {"error": "no local session"})
                    return self.reply(200, {"csrf": csrf})
                self.fields(body, ("token",), ("token",))
                session, token = self.server.auth.exchange(body["token"])
                return self.reply(200, {"csrf": token}, cookie=session)
            if path == "/api/v1/projects":
                if not write:
                    return self.reply(200, {"items": store.list_projects()})
                self.fields(body, ("name", "install_root", "inputs"), ("name", "install_root", "inputs"))
                policy.resolve(body["install_root"], kind="install_root")
                if str(Path(body["install_root"]).resolve(strict=True)) not in trusted:
                    raise ValueError("installation must be explicitly trusted at service startup")
                validate_inputs(body["inputs"])
                for item in body["inputs"]:
                    policy.resolve(item["path"], kind=item["kind"])
                return self.reply(201, store.create_project(**body))
            if path == "/api/v1/preflight" and write:
                self.fields(body, ("project_id",), ("project_id",))
                return self.reply(200, preflight(store.get_project(body["project_id"]), policy))
            if path == "/api/v1/jobs":
                if not write:
                    result = store.list_jobs(limit=int(query.get("limit", [100])[0]), cursor=int(query.get("cursor", [0])[0]),
                                             project_id=query.get("project_id", [None])[0], newest=True)
                    result["items"] = [job_view(job, store.path.parent / "jobs") for job in result["items"]]
                    return self.reply(200, result)
                self.fields(body, ("project_id",), ("project_id",))
                project = store.get_project(body["project_id"])
                checks = preflight(project, policy)
                if checks["blocking"]:
                    return self.reply(409, {"error": "preflight blocked", **checks})
                return self.reply(201, store.enqueue(project["id"], project))
            if path.startswith("/api/v1/jobs/"):
                tail = path.removeprefix("/api/v1/jobs/").split("/")
                job = store.get_job(tail[0])
                if len(tail) == 2 and tail[1] == "cancel" and write:
                    self.fields(body, ())
                    return self.reply(200, store.request_cancel(job["id"]))
                if len(tail) == 2 and tail[1] == "logs" and not write:
                    log = store.path.parent / "jobs" / job["id"] / "stdout.log"
                    return self.reply(200, read_log(log, int(query.get("offset", [0])[0])))
            if path in {"/api/v1/graph/search", "/api/v1/graph/subgraph", "/api/v1/builds"} and not write:
                project = store.get_project(query["project_id"][0])
                root = policy.resolve(project["install_root"], kind="install_root")
                database = root / "data/android_context.db"
                view = publication_view(root)
                if path == "/api/v1/builds":
                    return self.reply(200, view)
                if not view["current"]:
                    return self.reply(409, {"error": "no consistent published build; check recovery status", **view})
                if path.endswith("/search"):
                    result = search_symbols(database, query.get("q", [""])[0], query.get("cursor", [""])[0])
                    if result["build_id"] != view["current"]["build_id"]:
                        raise ValueError("build changed during search; retry")
                    return self.reply(200, result)
                if path.endswith("/subgraph"):
                    return self.reply(200, subgraph(database, query["root"][0], expected_build_id=query.get("build_id", [None])[0]))
            self.reply(404, {"error": "endpoint not found"})

        def do_GET(self):
            self.dispatch()

        def do_POST(self):
            self.dispatch(write=True)

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.auth, server.store, server.policy = LocalAuth(), store, policy
    return server
