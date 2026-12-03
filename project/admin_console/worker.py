"""Single worker with fixed argv, bounded logs and process-group cancellation."""
import fcntl
import os
from pathlib import Path
import selectors
import signal
import subprocess
import threading
import time

from .build_results import inspect_result
from .commands import build_command
from .preflight import preflight
from .models import now


class Worker:
    def __init__(self, store, policy, trusted_install_roots=None):
        self.store, self.policy = store, policy
        self.jobs_root = store.path.parent / "jobs"
        self.jobs_root.mkdir(mode=0o700, exist_ok=True)
        self._lock = threading.Lock()
        self.stop = threading.Event()
        self.trusted_install_roots = None if trusted_install_roots is None else {str(p.resolve()) for p in trusted_install_roots}

    def _busy(self, project):
        root = self.policy.resolve(project["install_root"], kind="install_root")
        path = root / "data/.rebuild.lock"
        if not path.exists():
            return False
        with path.open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
        return False

    def run_once(self) -> bool:
        if not self._lock.acquire(blocking=False):
            return False
        try:
            for project in self.store.list_projects():
                try:
                    if self._busy(project):
                        return False
                except (OSError, ValueError):
                    # A missing unrelated installation must not freeze the queue.
                    continue
            job = self.store.claim_next()
            if job is None:
                return False
            try:
                self._execute(job)
            except Exception as exc:
                current = self.store.get_job(job["id"])
                if current["status"] in {"preflight", "running", "cancelling"}:
                    self.store.transition(job["id"], current["status"], "failed", {"error": str(exc)})
            return True
        finally:
            self._lock.release()

    def _execute(self, job):
        project = job["config"]
        if self.trusted_install_roots is not None and str(Path(project["install_root"]).resolve()) not in self.trusted_install_roots:
            raise ValueError("installation is not trusted by this service")
        result = preflight(project, self.policy)
        if result["blocking"]:
            self.store.transition(job["id"], "preflight", "failed", {"preflight": result})
            return
        # Revalidate the original registered paths immediately before use.
        self.policy.resolve(project["install_root"], kind="install_root")
        for item in project["inputs"]:
            self.policy.validate_tree(self.policy.resolve(item["path"], kind=item["kind"]))
        directory = self.jobs_root / job["id"]
        argv, env = build_command(project, directory)
        events = directory / "events.jsonl"
        env.update(ADMIN_JOB_ID=job["id"], ADMIN_EVENT_FILE=str(events))
        started_at = now()
        if not self.store.transition(job["id"], "preflight", "running", {"preflight": result, "started_at": started_at}):
            return
        log_path = directory / "stdout.log"
        with log_path.open("wb") as log:
            log_path.chmod(0o600)
            process = subprocess.Popen(argv, cwd=project["install_root"], env=env, stdin=subprocess.DEVNULL,
                                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
            written, truncated, cancelled_at = 0, False, None
            try:
                with selectors.DefaultSelector() as selector:
                    selector.register(process.stdout, selectors.EVENT_READ)
                    while selector.get_map() or process.poll() is None:
                        status = self.store.get_job(job["id"])["status"]
                        if (status == "cancelling" or self.stop.is_set()) and cancelled_at is None:
                            cancelled_at = time.monotonic()
                            self._signal(process, signal.SIGTERM)
                        if cancelled_at is not None and time.monotonic() - cancelled_at >= 10:
                            self._signal(process, signal.SIGKILL)
                        for key, _ in selector.select(.1):
                            data = os.read(key.fileobj.fileno(), 65536)
                            if not data:
                                selector.unregister(key.fileobj)
                                continue
                            remaining = max(0, 50 * 1024 * 1024 - written)
                            log.write(data[:remaining])
                            log.flush()
                            written += min(len(data), remaining)
                            truncated |= len(data) > remaining
                code = process.wait()
            except BaseException:
                self._signal(process, signal.SIGKILL)
                process.wait()
                raise
            finally:
                process.stdout.close()
        result = inspect_result(project, {**job, "events": str(events)}, code)
        current = self.store.get_job(job["id"])
        status = "succeeded" if result["published"] else ("cancelled" if cancelled_at is not None else "failed")
        self.store.transition(job["id"], current["status"], status, {**result, "log_truncated": truncated, "started_at": started_at})

    @staticmethod
    def _signal(process, sig):
        # A reaped leader can leave descendants holding pipes/locks. killpg remains
        # scoped to the session created by this worker; no persisted PID is used.
        try:
            os.killpg(process.pid, sig)
        except ProcessLookupError:
            pass

    def run(self):
        while not self.stop.is_set():
            try:
                ran = self.run_once()
            except (OSError, ValueError):
                ran = False
            if not ran:
                self.stop.wait(.5)
