"""Job state transitions shared by storage and worker."""
from datetime import datetime, timezone

ACTIVE = ("preflight", "running", "cancelling")
TRANSITIONS = {
    "queued": {"preflight", "cancelled"},
    "preflight": {"running", "failed", "cancelled", "interrupted"},
    "running": {"succeeded", "failed", "cancelling", "interrupted"},
    "cancelling": {"succeeded", "failed", "cancelled", "interrupted"},
}


def now() -> str:
    return datetime.now(timezone.utc).isoformat()
