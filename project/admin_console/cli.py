"""Start the WSL-local console; no external hosting or file uploads."""
import argparse
import fcntl
from pathlib import Path
import threading

from .paths import PathPolicy
from .server import create_server
from .store import AdminStore
from .worker import Worker


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project-root", required=True, type=Path)
    parser.add_argument("--allow-root", action="append", required=True, type=Path)
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--trusted-install-root", action="append", type=Path, default=[], help="Additional operator-trusted deployed project, not a source directory")
    parser.add_argument("--resume-queue", action="store_true", help="Resume pending jobs after inspecting interrupted builds")
    args = parser.parse_args()
    root = args.project_root.resolve(strict=True)
    if not 1024 <= args.port <= 65535:
        parser.error("port must be 1024..65535")
    trusted_roots = (root, *(path.resolve(strict=True) for path in args.trusted_install_root))
    policy = PathPolicy((*trusted_roots, *args.allow_root))
    state_root = root / "data/admin"
    state_root.mkdir(parents=True, exist_ok=True, mode=0o700)
    state_root.chmod(0o700)
    lock = (state_root / "service.lock").open("a")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        parser.error("a console is already using this state directory")
    store = AdminStore(state_root / "admin.sqlite")
    interrupted = store.recover_interrupted()
    pending_interrupted = False
    with store.connect() as db:
        pending_interrupted = bool(db.execute("SELECT 1 FROM job WHERE status='interrupted' LIMIT 1").fetchone())
    worker = Worker(store, policy, trusted_install_roots=trusted_roots)
    server = create_server(store, policy, port=args.port, trusted_install_roots=trusted_roots)
    thread = None
    if not pending_interrupted or args.resume_queue:
        thread = threading.Thread(target=worker.run, name="local-build-worker", daemon=True)
        thread.start()
    else:
        print("Queue paused: inspect interrupted builds, then restart with --resume-queue.", flush=True)
    print(f"Local console: http://127.0.0.1:{args.port}/#token={server.auth.bootstrap}", flush=True)
    print("Source/APK/graph data stays local. Stop with Ctrl+C.", flush=True)
    try:
        server.serve_forever(poll_interval=.25)
    except KeyboardInterrupt:
        pass
    finally:
        worker.stop.set()
        if thread:
            thread.join(timeout=12)
        server.server_close()
        lock.close()


if __name__ == "__main__":
    main()
