"""Board-scoped exclusive Session Lease for Antigravity wakeup and DSH preemption."""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import fcntl
import json
import os
from pathlib import Path
import uuid

from .common import atomic_bytes, load_json_dict

LEASE_REL = "_internal/store/session_lease.json"
LEASE_LOCK_REL = "_internal/store/lease.lock"
DEFAULT_HEARTBEAT_SEC = 3.0
DEFAULT_TTL_SEC = 10.0


def _now():
    return datetime.now(timezone.utc)


def _iso(dt):
    return dt.isoformat()


def _parse_iso(raw):
    if not raw or not isinstance(raw, str):
        return None
    try:
        parsed = datetime.fromisoformat(raw)
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


@contextmanager
def _lease_lock(root):
    lock_path = Path(root).resolve() / LEASE_LOCK_REL
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with open(lock_path, "a+", encoding="utf-8") as handle:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def _is_expired(lease, now_dt=None):
    now_dt = now_dt or _now()
    exp = _parse_iso((lease or {}).get("expires_at"))
    if exp is None:
        return True
    return exp <= now_dt


def acquire_lease(
    root,
    *,
    session_id=None,
    bind_token=None,
    runtime="local",
    owner_pid=None,
    ttl_sec=DEFAULT_TTL_SEC,
    waiter=True,
):
    """Acquire or take over the exclusive project Session Lease."""
    root = Path(root).resolve()
    sid = str(session_id or f"sess_{uuid.uuid4().hex[:8]}").strip()
    token = str(bind_token or f"tok_{uuid.uuid4().hex}").strip()
    ttl = max(0.2, float(ttl_sec or DEFAULT_TTL_SEC))
    now_dt = _now()
    lease_path = root / LEASE_REL

    with _lease_lock(root):
        lease = {
            "session_id": sid,
            "bind_token": token,
            "runtime": str(runtime or "local"),
            "owner_pid": int(owner_pid or os.getpid()),
            "waiter": bool(waiter),
            "acquired_at": _iso(now_dt),
            "heartbeat_at": _iso(now_dt),
            "expires_at": _iso(now_dt + timedelta(seconds=ttl)),
            "superseded_by": None,
        }
        atomic_bytes(lease_path, (json.dumps(lease, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
        return {"ok": True, "lease": lease}


def read_lease(root, *, session_id=None, bind_token=None):
    """Inspect current project Session Lease and detect expiry or supersession."""
    root = Path(root).resolve()
    lease = load_json_dict(root / LEASE_REL)
    if not lease:
        return {"status": "none", "connected": False, "lease": None, "taken_by": None, "superseded_by": None}

    if (session_id is not None and lease.get("session_id") != session_id) or (
        bind_token is not None and lease.get("bind_token") != bind_token
    ):
        owner = lease.get("session_id")
        return {
            "status": "superseded",
            "connected": False,
            "lease": lease,
            "taken_by": owner,
            "superseded_by": owner,
        }

    expired = _is_expired(lease)
    if expired:
        return {"status": "expired", "connected": False, "lease": lease, "taken_by": None, "superseded_by": None}

    return {
        "status": "active",
        "connected": bool(lease.get("waiter")),
        "lease": lease,
        "taken_by": None,
        "superseded_by": None,
    }


def renew_lease(
    root,
    *,
    session_id,
    bind_token,
    owner_pid=None,
    ttl_sec=DEFAULT_TTL_SEC,
    waiter=True,
):
    """Renew an active Session Lease heartbeat if still owned by `(session_id, bind_token)`."""
    root = Path(root).resolve()
    lease_path = root / LEASE_REL
    ttl = max(0.2, float(ttl_sec or DEFAULT_TTL_SEC))
    now_dt = _now()

    with _lease_lock(root):
        lease = load_json_dict(lease_path)
        if not lease or lease.get("session_id") != session_id or lease.get("bind_token") != bind_token:
            owner = (lease or {}).get("session_id")
            return {
                "ok": False,
                "status": "superseded",
                "taken_by": owner,
                "superseded_by": owner,
            }
        lease["heartbeat_at"] = _iso(now_dt)
        lease["expires_at"] = _iso(now_dt + timedelta(seconds=ttl))
        lease["waiter"] = bool(waiter)
        if owner_pid is not None:
            lease["owner_pid"] = int(owner_pid)
        atomic_bytes(lease_path, (json.dumps(lease, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
        return {"ok": True, "status": "active", "lease": lease}


def release_waiter(root, *, session_id, bind_token):
    """Clear waiter online status cleanly on exit if still lease owner."""
    root = Path(root).resolve()
    lease_path = root / LEASE_REL
    now_dt = _now()

    with _lease_lock(root):
        lease = load_json_dict(lease_path)
        if not lease or lease.get("session_id") != session_id or lease.get("bind_token") != bind_token:
            return False
        lease["waiter"] = False
        lease["released_at"] = _iso(now_dt)
        atomic_bytes(lease_path, (json.dumps(lease, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
        return True


def takeover_dsh(root):
    """Take over project Session Lease for DSH sidebar mode, superseding any Antigravity waiter."""
    return acquire_lease(
        root,
        session_id="dsh-sidebar",
        bind_token=f"dsh_{uuid.uuid4().hex[:16]}",
        runtime="dsh",
        owner_pid=os.getpid(),
        ttl_sec=300.0,
        waiter=False,
    )


def public_lease_view(root):
    """Return sanitized lease status suitable for `state` and Workbench top-bar indicator."""
    info = read_lease(root)
    lease = info.get("lease")
    if info["status"] != "active" or not lease:
        return {
            "connected": False,
            "session_id": "",
            "short_id": "",
            "runtime": "",
            "waiter": False,
            "expires_at": "",
        }
    sid = str(lease.get("session_id") or "")
    return {
        "connected": bool(lease.get("waiter")),
        "session_id": sid,
        "short_id": sid[:8],
        "runtime": str(lease.get("runtime") or ""),
        "waiter": bool(lease.get("waiter")),
        "expires_at": str(lease.get("expires_at") or ""),
    }
