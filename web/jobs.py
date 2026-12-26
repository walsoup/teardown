"""In-memory job table and on-disk plan/status helpers."""
import json
import math
import os
import threading

from config import DATA

JOBS = {}
ACTIVE_LOCK = threading.Lock()
RATE = {}
ADMIT = threading.Lock()
_ACTIVE_STATUSES = ("queued", "downloading", "processing")

def set_stage(job_id, stage, pct=None, detail=""):
    """pct is a bounded overall estimate shown only when it comes from real
    sub-progress (download %, transcript window i/n, step i/n); None renders
    an indeterminate bar."""
    j = JOBS.get(job_id)
    if j is not None:
        j.update(stage=stage, pct=pct, detail=detail)


def load_plan(job_id):
    return read_plan(os.path.join(DATA, job_id, "plan.json"))


def read_plan(path):
    """A plan the guide page can render, or None."""
    try:
        with open(path, encoding="utf-8") as fh:
            plan = json.load(fh)
    except (OSError, ValueError):
        return None
    if not isinstance(plan, dict) or not isinstance(plan.get("device"), str):
        return None
    steps = plan.get("steps")
    if not isinstance(steps, list) or not steps or not all(map(_renderable, steps)):
        return None
    return plan


def _renderable(step):
    """Title, finite time, and an image path. The path is "" when no frame
    could be taken, which costs that step its picture and nothing else."""
    return (isinstance(step, dict)
            and isinstance(step.get("title"), str)
            and isinstance(step.get("t"), (int, float))
            and not isinstance(step["t"], bool)
            and math.isfinite(step["t"])
            and isinstance(step.get("image"), str))


def _write_status(job_id, **fields):
    path = os.path.join(DATA, job_id, "status.json")
    current = {}
    if os.path.isfile(path):
        try:
            with open(path, encoding="utf-8") as fh:
                current = json.load(fh)
        except (OSError, json.JSONDecodeError):
            current = {}
    current.update(fields)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(current, fh)
    os.replace(tmp, path)
