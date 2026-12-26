"""Background worker: one accepted job from download to finished guide."""
import os

from config import DATA, KEY_FILE, MAX_DURATION_S, MAX_STEPS
from http_util import redact
from jobs import ACTIVE_LOCK, JOBS, _write_status, set_stage
from teardown import budget, ingest, orchestrate, render
from teardown import segment as segment_mod
from teardown import steps as steps_mod
from teardown.metering import MeteredApi
from teardown.meta_api import MetaApi
from youtube import _download


def _load_key():
    if os.environ.get("MODEL_API_KEY"):
        return
    if not KEY_FILE:
        raise ValueError("this server has no model API key, so it cannot build guides")
    with open(KEY_FILE, encoding="utf-8") as fh:
        os.environ["MODEL_API_KEY"] = fh.read().strip()


def _fail(job_id, exc):
    message = redact(exc)
    if job_id in JOBS:
        JOBS[job_id].update(status="error", error=message, pct=None)
    if os.path.isdir(os.path.join(DATA, job_id)):
        _write_status(job_id, status="error", error=message)
    print(f"[job {job_id[:8]}] failed: {message}", flush=True)


def _check_video(job_id, video_path):
    """Refuse what the pipeline cannot use. Returns the duration in seconds."""
    set_stage(job_id, "Checking the video")
    if not ingest.looks_like_container(video_path):
        raise ValueError("that file is not an mp4, mov or webm video")
    try:
        duration = ingest.probe_duration(video_path)
    except Exception:
        raise ValueError("that video could not be read. Export it again as an mp4 and retry.") from None
    if not 0 < duration <= MAX_DURATION_S:
        raise ValueError(f"that video is about {round(duration / 60)} minutes long, and this demo "
                         f"takes up to {MAX_DURATION_S / 60:.0f}")
    if ingest.is_ebml(video_path):
        # Meta's Files API rejects webm, and browsers will not play its
        # streams copied into an mp4, so it is transcoded in place.
        set_stage(job_id, "Converting the video")
        os.replace(ingest.to_playable_mp4(video_path), video_path)
    return duration


def run_job(job_id, video_path, url, ip):
    """Everything before the budget is reserved is free."""
    try:
        _load_key()
        if url:
            JOBS[job_id]["status"] = "downloading"
            set_stage(job_id, "Downloading the video", 0)
            if not _download(job_id, url, video_path):
                return
        duration = _check_video(job_id, video_path)
        JOBS[job_id]["duration"] = duration
        if ACTIVE_LOCK.locked():
            set_stage(job_id, "Waiting for another guide to finish",
                      detail="This server builds one guide at a time.")
        if not ACTIVE_LOCK.acquire(timeout=3600):
            raise ValueError("the server stayed busy for an hour. Try again later.")
        try:
            _run_metered(job_id, video_path, duration)
        finally:
            ACTIVE_LOCK.release()
    except Exception as exc:
        _fail(job_id, exc)


def _run_metered(job_id, video_path, duration):
    set_stage(job_id, "Reserving API budget")
    model = os.environ["TEARDOWN_SPARK_MODEL"]
    reservation = budget.job_reservation(duration, MAX_STEPS, model)
    try:
        reserved = budget.reserve(job_id, reservation)
    except budget.LedgerUnavailable:
        raise ValueError("the demo is paused because its budget ledger cannot be reached") from None
    if not reserved:
        raise ValueError("the demo has spent its shared API budget, so it cannot build more guides")
    JOBS[job_id]["status"] = "processing"
    meter = budget.JobMeter(job_id, reservation, model)
    try:
        run_pipeline(job_id, video_path, duration, MeteredApi(MetaApi(), meter))
    finally:
        JOBS[job_id]["spent"] = round(meter.actual, 6)
        try:
            budget.settle(job_id, meter.actual)
        except Exception as exc:
            # The reservation stands until it expires, so spend is over-counted.
            print(f"[job {job_id[:8]}] could not settle: {redact(exc)}", flush=True)


def run_pipeline(job_id, video_path, duration, api):
    out = os.path.join(DATA, job_id)

    def stage(text, pct=None, detail=""):
        set_stage(job_id, text, pct, detail)
        _write_status(job_id, status="processing", stage=text)

    stage("Extracting the audio")
    transcript = orchestrate.ensure_transcript(
        api, video_path, out,
        progress=lambda done, total: stage(f"Transcribing the narration, part {done} of {total}",
                                           round(10 + 35 * done / max(total, 1), 1)))
    if orchestrate.narration_words(transcript) < orchestrate.MIN_NARRATION_WORDS:
        raise ValueError("no narration was found in this video. Steps are checked against what "
                         "the narrator says, so footage without speech cannot be used.")

    def plan_fn(client, video_id, timed, length):
        stage("Watching the video and planning the steps", detail="This is the slowest part.")
        plan = steps_mod.plan_steps(client, video_id, timed, length)
        if len(plan["steps"]) > MAX_STEPS:
            plan["steps"] = plan["steps"][:MAX_STEPS]
            plan["truncated"] = True
        return plan

    stage("Sending the video to the model")
    plan = orchestrate.ensure_plan(api, video_path, transcript, duration, out, plan_fn)
    plan["duration"] = duration
    plan["attribution"] = JOBS[job_id].get("attribution") or ""
    orchestrate.illustrate(
        api, video_path, plan, out,
        segment_part=segment_mod.segment_part,
        annotate=render.annotate,
        pick_frame=steps_mod.pick_frame,
        on_step=lambda done, total: stage(f"Illustrating the steps, {done + 1} of {total}",
                                          round(55 + 45 * (done + 1) / max(total, 1), 1)))
    orchestrate.atomic_json(os.path.join(out, "plan.json"), plan)
    _write_status(job_id, status="done", stage="Done")
    JOBS[job_id].update(status="done", device=plan["device"], steps=len(plan["steps"]), pct=100)
