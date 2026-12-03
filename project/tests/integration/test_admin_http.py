from contextlib import contextmanager
import http.client
import json
import threading

from admin_console.paths import PathPolicy
from admin_console.server import create_server
from admin_console.store import AdminStore


@contextmanager
def running_server(tmp_path):
    store = AdminStore(tmp_path / "admin/state.sqlite")
    server = create_server(store, PathPolicy((tmp_path,)), port=0, trusted_install_roots=(tmp_path,))
    thread = threading.Thread(target=server.serve_forever)
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        thread.join()
        server.server_close()


def request(server, method, path, payload=None, headers=None):
    con = http.client.HTTPConnection("127.0.0.1", server.server_port)
    body = json.dumps(payload) if payload is not None else None
    headers = {"Content-Type": "application/json", **(headers or {})}
    con.request(method, path, body, headers)
    response = con.getresponse()
    result = response.status, dict(response.getheaders()), response.read()
    con.close()
    return result


def test_http_blocks_unauthorized_origin_host_upload_and_oversize(tmp_path):
    with running_server(tmp_path) as server:
        assert request(server, "GET", "/api/v1/projects")[0] == 401
        assert request(server, "GET", "/api/v1/projects", headers={"Host": "attacker.invalid"})[0] == 403
        assert request(server, "POST", "/api/v1/session", {"token": server.auth.bootstrap}, {"Origin": "http://attacker.invalid"})[0] == 403
        origin = f"http://127.0.0.1:{server.server_port}"
        status, headers, content = request(server, "POST", "/api/v1/session", {"token": server.auth.bootstrap}, {"Origin": origin})
        assert status == 200
        cookie = headers["Set-Cookie"]
        assert "HttpOnly" in cookie and "SameSite=Strict" in cookie
        csrf = json.loads(content)["csrf"]
        authenticated = {"Cookie": cookie.split(";")[0], "Origin": origin, "X-CSRF-Token": csrf}
        assert request(server, "GET", "/api/v1/projects", headers=authenticated)[0] == 200
        assert request(server, "POST", "/api/v1/projects", {}, {"Cookie": authenticated["Cookie"], "Origin": origin})[0] == 403
        assert request(server, "POST", "/api/v1/session", {"token": server.auth.bootstrap}, {"Origin": origin})[0] == 401
        assert request(server, "POST", "/api/v1/projects", {}, {**authenticated, "Content-Type": "multipart/form-data"})[0] == 415
        assert request(server, "POST", "/api/v1/projects", {"name": "x" * 70000}, authenticated)[0] == 413
        assert request(server, "GET", "/../README.md", headers=authenticated)[0] == 404


def test_api_creates_allowed_project_and_rejects_unknown_fields(tmp_path):
    with running_server(tmp_path) as server:
        origin = f"http://127.0.0.1:{server.server_port}"
        _, response_headers, body = request(server, "POST", "/api/v1/session", {"token": server.auth.bootstrap}, {"Origin": origin})
        headers = {"Cookie": response_headers["Set-Cookie"].split(";")[0], "Origin": origin, "X-CSRF-Token": json.loads(body)["csrf"]}
        status, _, body = request(server, "POST", "/api/v1/projects", {"name": "Demo", "install_root": str(tmp_path), "inputs": []}, headers)
        assert status == 201
        project = json.loads(body)
        assert request(server, "POST", "/api/v1/jobs", {"project_id": project["id"], "command": "bad"}, headers)[0] == 400
        assert request(server, "POST", "/api/v1/projects", {"name": "Outside", "install_root": "/etc", "inputs": []}, headers)[0] == 400
        untrusted = tmp_path / "untrusted-source"
        untrusted.mkdir()
        assert request(server, "POST", "/api/v1/projects", {"name": "Script", "install_root": str(untrusted), "inputs": []}, headers)[0] == 400
