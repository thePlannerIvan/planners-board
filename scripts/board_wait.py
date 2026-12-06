"""Background wait listener for Antigravity auto-wakeup on Workbench submit/export."""
import copy
import os
from pathlib import Path
import signal
import sys
import threading
import time

SCRIPTS_DIR = Path(__file__).resolve().parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

from board_store import StoreError, read_wait_snapshot  # noqa: E402
from lib.session_lease import (  # noqa: E402
    DEFAULT_HEARTBEAT_SEC,
    DEFAULT_TTL_SEC,
    acquire_lease,
    read_lease,
    release_waiter,
    renew_lease,
)


def wait_for_board_event(
    project_dir,
    *,
    session_id=None,
    bind_token=None,
    timeout_ms=None,
    poll_ms=150,
    ttl_ms=None,
    runtime=None,
    stop_event=None,
):
    """Hold an exclusive Session Lease and block until a new task, export wakeup, supersession, or timeout."""
    if not project_dir:
        raise StoreError("missing_project", "Project root directory is required")
    root = Path(project_dir).expanduser().resolve()

    head0 = read_wait_snapshot(root)
    initial_pending_ids = {
        tid
        for tid, task in (head0.get("tasks") or {}).items()
        if isinstance(task, dict) and task.get("status") == "pending"
    }
    initial_export_id = str(((head0.get("latest_export_request") or {}).get("snapshot_id")) or "")

    resolved_runtime = runtime or "local"
    safe_poll_sec = max(0.01, (float(poll_ms) if poll_ms is not None else 150.0) / 1000.0)
    safe_ttl_sec = max(0.2, (float(ttl_ms) if ttl_ms is not None else DEFAULT_TTL_SEC * 1000.0) / 1000.0)
    heartbeat_sec = min(DEFAULT_HEARTBEAT_SEC, max(0.04, safe_ttl_sec / 2.0))
    timeout_sec = (float(timeout_ms) / 1000.0) if timeout_ms is not None and float(timeout_ms) >= 0 else None

    acquired = acquire_lease(
        root,
        session_id=session_id,
        bind_token=bind_token,
        runtime=resolved_runtime,
        owner_pid=os.getpid(),
        ttl_sec=safe_ttl_sec,
        waiter=True,
    )
    active_sid = acquired["lease"]["session_id"]
    active_token = acquired["lease"]["bind_token"]

    local_stop = stop_event or threading.Event()
    registered_signals = []
    if stop_event is None and threading.current_thread() is threading.main_thread():
        def _handle_sig(_signum, _frame):
            local_stop.set()

        for sig in (signal.SIGTERM, signal.SIGINT):
            prev = signal.getsignal(sig)
            signal.signal(sig, _handle_sig)
            registered_signals.append((sig, prev))

    started_mono = time.monotonic()
    last_hb_mono = started_mono
    release_on_exit = True

    try:
        while True:
            if local_stop.is_set():
                return {"ok": True, "event": "aborted", "session_id": active_sid}

            lease_state = read_lease(root, session_id=active_sid, bind_token=active_token)
            if lease_state["status"] == "superseded":
                release_on_exit = False
                owner = lease_state.get("superseded_by") or lease_state.get("taken_by")
                return {
                    "ok": True,
                    "event": "superseded",
                    "session_id": active_sid,
                    "taken_by": owner,
                    "superseded_by": owner,
                }

            head = read_wait_snapshot(root)
            tasks = head.get("tasks") or {}
            new_pending = [
                task
                for tid, task in tasks.items()
                if isinstance(task, dict) and task.get("status") == "pending" and tid not in initial_pending_ids
            ]
            if new_pending:
                new_pending.sort(key=lambda t: str(t.get("created_at") or ""))
                picked = copy.deepcopy(new_pending[0])
                return {
                    "ok": True,
                    "event": "task",
                    "session_id": active_sid,
                    "task": picked,
                    "theme_visual_audit": copy.deepcopy(head.get("theme_visual_audit") or {"pending": False}),
                }

            export_req = head.get("latest_export_request")
            if isinstance(export_req, dict):
                snap_id = str(export_req.get("snapshot_id") or "")
                if snap_id and snap_id != initial_export_id:
                    return {
                        "ok": True,
                        "event": "export",
                        "session_id": active_sid,
                        "export": copy.deepcopy(export_req),
                    }

            now_mono = time.monotonic()
            if timeout_sec is not None and (now_mono - started_mono) >= timeout_sec:
                return {"ok": True, "event": "timeout", "session_id": active_sid}

            if (now_mono - last_hb_mono) >= heartbeat_sec:
                renewed = renew_lease(
                    root,
                    session_id=active_sid,
                    bind_token=active_token,
                    owner_pid=os.getpid(),
                    ttl_sec=safe_ttl_sec,
                    waiter=True,
                )
                if not renewed.get("ok"):
                    release_on_exit = False
                    owner = renewed.get("superseded_by") or renewed.get("taken_by")
                    return {
                        "ok": True,
                        "event": "superseded",
                        "session_id": active_sid,
                        "taken_by": owner,
                        "superseded_by": owner,
                    }
                last_hb_mono = now_mono

            local_stop.wait(safe_poll_sec)
    finally:
        if release_on_exit:
            try:
                release_waiter(root, session_id=active_sid, bind_token=active_token)
            except OSError:
                pass
        for sig, prev in registered_signals:
            signal.signal(sig, prev)
