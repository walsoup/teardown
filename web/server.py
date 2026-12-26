"""Process entry: reload finished guides, expire stale reservations, serve."""
import os
import shutil
import threading
import time
from http.server import ThreadingHTTPServer

from config import DATA, JOB_TTL_S
from handler import H
from http_util import is_loopback
from jobs import _ACTIVE_STATUSES, ADMIT, JOBS, RATE, load_plan
from teardown import budget


def sweep(now):
    """Delete expired guides and forget visitors with no recent uploads."""
    for name in os.listdir(DATA):
        path = os.path.join(DATA, name)
        if JOBS.get(name, {}).get("status") in _ACTIVE_STATUSES:
            continue
        try:
            if os.path.isdir(path) and now - os.path.getmtime(path) > JOB_TTL_S:
                shutil.rmtree(path, ignore_errors=True)
                JOBS.pop(name, None)
        except OSError:
            pass
    with ADMIT:
        for ip in [ip for ip, hits in RATE.items() if not hits or now - max(hits) > 3600]:
            del RATE[ip]


def reaper():
    while True:
        time.sleep(900)
        try:
            sweep(time.time())
        except Exception as exc:
            print(f"cleanup skipped: {exc}", flush=True)


def main():
    host = os.environ.get("HOST", "127.0.0.1")
    if not is_loopback() and not os.environ.get("TD_COOKIE_SECRET"):
        raise SystemExit("TD_COOKIE_SECRET is required when HOST is not loopback")
    os.makedirs(DATA, exist_ok=True)
    try:
        expired = budget.expire_stale()
        if expired:
            print(f"expired {expired} stale budget reservations", flush=True)
    except Exception as exc:
        print(f"budget expire skipped: {exc}", flush=True)
    for name in os.listdir(DATA):
        plan = load_plan(name)
        if plan:
            JOBS[name] = {"status": "done", "device": plan["device"], "steps": len(plan["steps"])}
    threading.Thread(target=reaper, daemon=True).start()
    port = int(os.environ.get("PORT", "8377"))
    print(f"serving on http://{host}:{port}", flush=True)
    ThreadingHTTPServer((host, port), H).serve_forever()
