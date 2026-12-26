"""Resume-aware pipeline: transcript, plan, then per-step frames.

Each stage is written to disk before the next one starts. A second run of
the same output directory skips work that already succeeded, including a
step whose marker file is present. API calls stay in the caller-supplied
client so the web app can meter them and the CLI can pass a plain client.
"""

from __future__ import annotations

import hashlib
import json
import os
from concurrent.futures import ThreadPoolExecutor, as_completed

import numpy as np

from . import ingest


class NarrationMissing(ValueError):
    """The clip has no speech, so step times cannot be checked."""


def atomic_json(path: str, payload) -> None:
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(payload, fh)
    os.replace(tmp, path)


def read_json(path: str):
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


MIN_NARRATION_WORDS = 10


def narration_words(transcript) -> int:
    """Total words across timed windows; a near-empty transcript cannot ground steps."""
    return sum(len((chunk.get("text") or "").split()) for chunk in transcript)


def _video_fingerprint(video_path: str) -> dict:
    """Identity of the source file, so resume caches are never reused for a
    different video dropped into the same output directory."""
    try:
        stat = os.stat(video_path)
    except OSError:
        return {}
    return {"path": os.path.abspath(video_path), "size": stat.st_size,
            "mtime_ns": stat.st_mtime_ns}


def _read_source(out_dir: str, name: str):
    """Fingerprint recorded alongside the `name` artifact, or None."""
    sidecar = os.path.join(out_dir, name + ".video.json")
    if not os.path.isfile(sidecar):
        return None
    try:
        saved = read_json(sidecar)
    except (OSError, ValueError):
        return None
    return saved if isinstance(saved, dict) else None


def _source_matches(out_dir: str, video_path: str, name: str) -> bool:
    """True when the `name` artifact was cached from this exact video file.

    Each stage (transcript, plan, steps) keeps its own sidecar: sharing one
    record lets an earlier stage's rebuild validate a later stage's stale
    cache from the previous video.
    """
    current = _video_fingerprint(video_path)
    return bool(current) and _read_source(out_dir, name) == current


def _record_source(out_dir: str, video_path: str, name: str) -> None:
    atomic_json(os.path.join(out_dir, name + ".video.json"),
                _video_fingerprint(video_path))


def ensure_transcript(api, video_path: str, out_dir: str, progress=None) -> list[dict]:
    """Return timed windows, reusing transcript.json when it is already complete."""
    final = os.path.join(out_dir, "transcript.json")
    if os.path.isfile(final) and _source_matches(out_dir, video_path, "transcript"):
        data = read_json(final)
        if isinstance(data, list):
            return data
    wav_path = os.path.join(out_dir, "audio.wav")
    wav = ingest.extract_audio(video_path, wav_path)
    if not wav or not ingest.has_speech(wav):
        atomic_json(final, [])
        _record_source(out_dir, video_path, "transcript")
        return []
    offset = ingest.probe_audio_start(video_path)
    windows = api.transcribe_timed(
        wav,
        checkpoint_path=os.path.join(out_dir, "transcript.partial.json"),
        progress=progress,
        offset=offset,
    )
    atomic_json(final, windows)
    _record_source(out_dir, video_path, "transcript")
    return windows


def _digest(payload) -> str:
    text = json.dumps(payload, sort_keys=True, default=str)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:32]


def ensure_plan(api, video_path: str, transcript, duration: float, out_dir: str, plan_fn) -> dict:
    """Return the plan, uploading the video only when no file id is saved yet.

    A cached plan is reused only for the same video, transcript and model, so
    step times from an earlier transcript are never silently carried over.
    """
    partial = os.path.join(out_dir, "plan.partial.json")
    key = _digest([transcript, float(duration),
                   os.environ.get("TEARDOWN_SPARK_MODEL", "muse-spark-1.3")])
    if os.path.isfile(partial) and _source_matches(out_dir, video_path, "plan"):
        try:
            plan = read_json(partial)
        except (OSError, ValueError):
            plan = None
        if isinstance(plan, dict) and plan.get("steps") and plan.get("_cache_key") == key:
            return plan
    upload_path = os.path.join(out_dir, "upload.json")
    if os.path.isfile(upload_path):
        try:
            saved_upload = read_json(upload_path)
        except (OSError, ValueError):
            saved_upload = None
        if (isinstance(saved_upload, dict)
                and saved_upload.get("video") == _video_fingerprint(video_path)
                and bool(_video_fingerprint(video_path))):
            video_id = saved_upload["file_id"]
        else:
            video_id = api.upload_file(video_path)
            atomic_json(upload_path, {"file_id": video_id,
                                      "video": _video_fingerprint(video_path)})
    else:
        video_id = api.upload_file(video_path)
        atomic_json(upload_path, {"file_id": video_id,
                                  "video": _video_fingerprint(video_path)})
    plan = plan_fn(api, video_id, transcript, duration)
    plan["_cache_key"] = key
    atomic_json(partial, plan)
    _record_source(out_dir, video_path, "plan")
    return plan


FRAMES_PER_STEP = 5


def _window(step: dict) -> tuple[float, float]:
    start = float(step.get("window_start", step.get("t") or 0.0))
    return start, float(step.get("window_end", start))


def sample_times(steps: list[dict], index: int, duration: float) -> list[float]:
    """Candidate frame times for one step.

    A verified step is only known to fall somewhere in its transcript window,
    so the candidates spread across that whole window. Steps that share a
    window split it in narration order, which keeps them from all choosing
    from the same frames. An untimed step looks a few seconds either side.
    """
    step = steps[index]
    start, end = _window(step)
    last = max(0.0, (duration if duration > 0 else end) - 0.5)
    if end - start > 2.0:
        peers = [i for i, other in enumerate(steps) if _window(other) == (start, end)]
        share = (end - start) / len(peers)
        low = start + share * peers.index(index)
        margin = min(0.5, share / 4)
        first, final = low + margin, low + share - margin
        gap = (final - first) / (FRAMES_PER_STEP - 1)
        times = [first + gap * j for j in range(FRAMES_PER_STEP)]
    else:
        times = [float(step.get("t") or 0.0) + delta for delta in (-8, -4, 0, 4, 8)]
    return sorted({round(min(max(0.0, t), last), 3) for t in times})


def illustrate(api, video_path: str, plan: dict, out_dir: str, *,
               segment_part, annotate, pick_frame, workers: int | None = None,
               on_step=None) -> dict:
    """Extract, pick, segment, and draw each step. Finished steps are skipped."""
    steps = plan.get("steps") or []
    steps_dir = os.path.join(out_dir, "steps")
    os.makedirs(steps_dir, exist_ok=True)
    if not _source_matches(out_dir, video_path, "steps"):
        # Markers from a different video: drop them rather than returning
        # the first video's frames for this video's steps.
        for name in os.listdir(steps_dir):
            if name.endswith((".json", ".png")):
                try:
                    os.remove(os.path.join(steps_dir, name))
                except OSError:
                    pass
        _record_source(out_dir, video_path, "steps")
    duration = float(plan.get("duration") or 0.0)
    count = len(steps)

    def one(index: int, step: dict) -> None:
        marker_path = os.path.join(steps_dir, f"step-{index + 1}.json")
        times = sample_times(steps, index, duration)
        # A re-planned video can put a different step at this index.
        step_key = _digest([step.get("title"), step.get("part"), times])
        if os.path.isfile(marker_path) and _source_matches(out_dir, video_path, "steps"):
            saved = read_json(marker_path)
            if (isinstance(saved, dict) and saved.pop("key", None) == step_key
                    and saved.get("image") and not saved.get("segment_retryable")):
                # The marker claims a finished image; only trust it while
                # the file is still on disk (cleanup/disk pressure may
                # have removed it after the marker was written).
                if os.path.isfile(os.path.join(out_dir, saved["image"])):
                    step.update(saved)
                    return
        paths = [os.path.join(steps_dir, f"cand-{index + 1}-{j}.png") for j in range(len(times))]
        for path in paths:
            # A leftover from an earlier plan must not pass for a new frame.
            if os.path.isfile(path):
                os.remove(path)
        try:
            ingest.extract_frames(video_path, times, paths)
        except Exception as exc:
            step["segmented"] = False
            step["image"] = ""
            step["step_error"] = str(exc)[:200]
            step["candidates"] = []
            atomic_json(marker_path, {**_marker(step), "key": step_key})
            return
        candidates = [(t, p) for t, p in zip(times, paths)
                      if os.path.isfile(p) and os.path.getsize(p) > 0]
        if not candidates:
            step["segmented"] = False
            step["image"] = ""
            step["step_error"] = "no usable candidate frames"
            step["candidates"] = []
            atomic_json(marker_path, {**_marker(step), "key": step_key})
            return
        try:
            pick = pick_frame(api, candidates, step.get("part") or "part", step.get("title") or "")
        except Exception as exc:
            if exc.__class__.__name__ == "BudgetExhausted":
                raise
            pick = len(candidates) // 2
        if not isinstance(pick, int) or not (0 <= pick < len(candidates)):
            pick = len(candidates) // 2
        # The moment actually shown, so the player can open on it.
        step["frame_t"], frame = candidates[pick]
        final = os.path.join(steps_dir, f"step-{index + 1}.png")
        try:
            hit = segment_part(api, frame, step.get("part") or "part")
            if hit:
                annotate(frame, tuple(hit["bounds"]), hit["mask"], index + 1, final,
                         part_name=step.get("part") or "", instances=hit.get("instances"),
                         highlighted=True)
                step["segmented"] = True
                step["confidence"] = hit.get("confidence")
                step["retried"] = bool(hit.get("retried"))
                step["prompt"] = hit.get("prompt") or step.get("part") or ""
                step["segment_retryable"] = False
            else:
                annotate(frame, (0, 0, 0, 0), np.zeros((1, 1), dtype=np.uint8), index + 1, final,
                         part_name=step.get("part") or "", highlighted=False)
                step["segmented"] = False
                step["segment_retryable"] = False
            step["image"] = os.path.relpath(final, out_dir).replace(os.sep, "/")
            step["step_error"] = ""
        except Exception as exc:
            if exc.__class__.__name__ == "BudgetExhausted":
                raise
            from .segment import SegmentTransient
            step["segmented"] = False
            step["image"] = os.path.relpath(frame, out_dir).replace(os.sep, "/")
            step["step_error"] = str(exc)[:200]
            # A transient SAM failure is retryable on a later run; a clean
            # zero-match is final. Only the former skips the resume
            # short-circuit above.
            step["segment_retryable"] = isinstance(exc, SegmentTransient)
        step["candidates"] = [os.path.relpath(path, out_dir).replace(os.sep, "/")
                              for _t, path in candidates]
        atomic_json(marker_path, {**_marker(step), "key": step_key})

    if workers is None:
        workers = int(os.environ.get("TEARDOWN_STEP_WORKERS", "4"))
    workers = max(1, min(workers, count or 1))
    if workers == 1 or count <= 1:
        for index, step in enumerate(steps):
            one(index, step)
            if on_step:
                on_step(index, count)
        return plan
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(one, index, step) for index, step in enumerate(steps)]
        finished = 0
        # Steps finish out of order; report how many are done, not which one.
        # The count is zero-based, to match the index in the serial path.
        for future in as_completed(futures):
            future.result()
            finished += 1
            if on_step:
                on_step(finished - 1, count)
    return plan


def _marker(step: dict) -> dict:
    return {
        "image": step.get("image") or "",
        "frame_t": step.get("frame_t"),
        "segmented": bool(step.get("segmented")),
        "segment_retryable": bool(step.get("segment_retryable")),
        "step_error": step.get("step_error") or "",
        "candidates": step.get("candidates") or [],
        "confidence": step.get("confidence"),
        "retried": bool(step.get("retried")),
        "prompt": step.get("prompt") or "",
    }
