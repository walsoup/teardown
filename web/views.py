"""Turn job state and guide plans into pages."""
import os
import time
from urllib.parse import quote

from config import JOB_TTL_S, MAX_DURATION_S, MAX_UPLOAD_BYTES
from teardown.present import (
    coverage_note,
    seek_time,
    standard_precaution,
    step_lines,
    step_when,
    unique_parts,
)
from templating import esc, icon, render

# Shown on the landing page after a refused submission. Only the code travels
# in the URL, so a crafted link cannot put its own words on this site.
ERRORS = {
    "origin": "That request did not come from this site. Reload the page and try again.",
    "csrf": "This page was open too long. Try again now that it has reloaded.",
    "size": f"That video is too large. Keep it under {MAX_UPLOAD_BYTES // 1024**2} MB.",
    "rate": "You have reached the hourly limit for this demo. Try again in an hour.",
    "busy": "Two guides are already being built. Try again in a few minutes.",
    "cut": "The upload was cut off. Check your connection and try again.",
    "empty": "Add a video file or a YouTube link first.",
    "rights": "Confirm that you have the right to share this footage.",
    "link": "Only public YouTube links work here. For anything else, upload the file.",
    "failed": "That request could not be accepted. Try again.",
}

ACTIVE = ("queued", "downloading", "processing")


def pdf_enabled() -> bool:
    return os.environ.get("TEARDOWN_NO_PDF") != "1"


def _items(values, empty: str) -> str:
    values = [str(value) for value in values or [] if str(value).strip()]
    if not values:
        return f"<p>{esc(empty)}</p>"
    return "<ul>" + "".join(f"<li>{esc(value)}</li>" for value in values) + "</ul>"


# ---------------------------------------------------------------- landing

def _job_row(job: str, state: dict) -> str:
    status = state.get("status")
    href = f"/jobs/{job}"
    if status == "done":
        count = state.get("steps", 0)
        return (f'<li><a href="{href}">{esc(state.get("device") or "Untitled guide")}</a>'
                f'<span>{esc(count)} steps</span></li>')
    if status == "error":
        return (f'<li><a href="{href}">Guide failed</a>'
                f'<span>{esc(state.get("error") or "Unknown error")}</span></li>')
    return (f'<li data-job="{job}"><a href="{href}">Building a guide</a>'
            f'<span data-stage>{esc(state.get("stage") or status)}</span></li>')


def landing_page(jobs: list[tuple[str, dict]], csrf: str, error: str = "") -> str:
    message = ERRORS.get(error, "")
    if os.environ.get("TEARDOWN_SPARK_MODEL", "").endswith("-contributor"):
        training = "It uses Meta's contributor model, so Meta may train on the footage you submit."
    else:
        training = "Footage is sent to Meta for transcription, planning and segmentation."
    recent = ""
    if jobs:
        rows = "".join(_job_row(job, state) for job, state in jobs)
        recent = (f'<section class="band recent" id="recent"><h2>Your guides</h2>'
                  f'<ul class="rows">{rows}</ul></section>')
    return render(
        "index", "Teardown", script="landing.js",
        error=f'<p class="alert" role="alert">{esc(message)}</p>' if message else "",
        csrf=esc(csrf),
        training=esc(training),
        max_mb=str(MAX_UPLOAD_BYTES // 1024**2),
        max_minutes=str(int(MAX_DURATION_S // 60)),
        ttl_hours=str(JOB_TTL_S // 3600),
        recent=recent,
    )


# ---------------------------------------------------------------- job status

def busy_page(job: str, state: dict) -> str:
    return render(
        "busy", "Building your guide", script="busy.js",
        job=esc(job),
        stage=esc(state.get("stage") or "Queued"),
        detail=esc(state.get("detail") or ""),
        elapsed=str(int(time.time() - state.get("created", time.time()))),
    )


def message_page(title: str, message: str) -> str:
    return render("message", title, heading=esc(title), message=esc(message))


def error_page(message: str) -> str:
    return message_page("This guide could not be built", message)


def missing_page() -> str:
    return message_page(
        "Guide not found",
        f"Guides are deleted after {JOB_TTL_S // 3600} hours, and a server restart can remove them "
        "sooner. They only open in the browser that built them.")


# ---------------------------------------------------------------- guide

def _figure(step: dict, base: str) -> str:
    title = esc(step["title"])
    if not step.get("image"):
        reason = step.get("step_error") or "no usable frame was found in the video"
        return f'<p class="noframe">No picture for this step: {esc(reason)}.</p>'
    src = f"{base}/{quote(step['image'])}"
    others = [c for c in step.get("candidates") or [] if c and c != step["image"]]
    strip = ""
    if others:
        thumbs = "".join(
            f'<button type="button" data-src="{base}/{quote(path)}" aria-label="Show frame {n}">'
            f'<img loading="lazy" alt="" src="{base}/{quote(path)}"></button>'
            for n, path in enumerate([step["image"], *others], 1))
        strip = f'<div class="strip">{thumbs}</div>'
    note = "" if step.get("segmented") else (
        "<figcaption>The part could not be outlined in this frame.</figcaption>")
    return (f'<figure><button type="button" class="photo" aria-label="Enlarge picture">'
            f'<img loading="lazy" alt="{title}" src="{src}">{icon("zoom")}</button>'
            f'{note}</figure>{strip}')


def _step(index: int, step: dict, base: str, count: int) -> str:
    lines = "".join(f'<li class="{esc(line["type"])}">{esc(line["text"])}</li>' for line in step_lines(step))
    facts = "".join(
        f"<div><dt>{label}</dt><dd>{esc(value)}</dd></div>"
        for label, value in (
            ("Part", step.get("part")), ("Tool", step.get("tool")),
            ("Fasteners", step.get("fasteners")), ("Connectors", step.get("connectors")))
        if str(value or "").strip())
    source = str(step.get("source") or "").strip()
    quote_html = (f'<blockquote><p>&ldquo;{esc(source)}&rdquo;</p>'
                  f'<button type="button" data-play>Play this moment</button></blockquote>') if source else ""
    precaution = standard_precaution(step.get("part") or "")
    precaution_html = f'<p class="precaution">{esc(precaution)}</p>' if precaution else ""
    return (f'<article class="step" id="step-{index + 1}" data-step="{index}" data-seek="{seek_time(step):.3f}">'
            f'<header><b class="num" aria-hidden="true">{index + 1}</b><div>'
            f'<h2 tabindex="-1">{esc(step["title"])}</h2>'
            f'<p class="when">Step {index + 1} of {count}, {esc(step_when(step))}</p></div></header>'
            f'{_figure(step, base)}'
            f'<ul class="lines">{lines}</ul>'
            f'{precaution_html}'
            f'<dl class="facts">{facts}</dl>'
            f'{quote_html}</article>')


def _index_row(index: int, step: dict, base: str) -> str:
    thumb = (f'<img loading="lazy" alt="" src="{base}/{quote(step["image"])}">'
             if step.get("image") else '<span class="nothumb"></span>')
    words = " ".join(str(step.get(key) or "") for key in ("title", "part", "tool", "fasteners", "connectors"))
    return (f'<li data-step="{index}" data-words="{esc(words.lower())}">'
            f'<button type="button" data-go="{index}">{thumb}'
            f'<span class="label"><b>{index + 1}. {esc(step["title"])}</b>'
            f'<small>{esc(step_when(step))}</small></span>'
            f'<span class="marks"><i class="kept" title="Bookmarked">{icon("bookmark")}</i>'
            f'<i class="ticked" title="Done">{icon("check")}</i></span></button></li>')


def guide_page(plan: dict, base: str, sample: bool = False) -> str:
    """The guide at `base` ("/jobs/<id>" or "/example")."""
    steps = plan["steps"]
    device = plan["device"]
    notes = []
    if sample:
        notes.append("This is a sample. The phone, the clip and the steps were drawn by a script, "
                     "so you can see how a guide works before you upload anything.")
    if coverage_note(plan):
        notes.append(coverage_note(plan))
    if plan.get("truncated"):
        notes.append("This guide was cut at the step limit, so the end of the video may be missing.")
    credit = str(plan.get("attribution") or "").strip()
    pdf = ""
    if pdf_enabled() and not sample:
        pdf = (f'<a class="button quiet" href="{base}/guide.pdf" download="teardown-guide.pdf">'
               f'{icon("download")} Save as PDF</a>')
    poster = next((step["image"] for step in steps if step.get("image")), "")
    return render(
        "guide", device, script="guide.js",
        device=esc(device),
        count=str(len(steps)),
        base=esc(base),
        poster=f"{base}/{quote(poster)}" if poster else "",
        pdf=pdf,
        notes="".join(f'<p class="note">{esc(note)}</p>' for note in notes),
        tools=_items(plan.get("tools_summary"), "None named in the video."),
        parts=_items(unique_parts(steps), "None named in the video."),
        credit=f"<p>Source footage: {esc(credit)}</p>" if credit else "",
        rows="".join(_index_row(i, step, base) for i, step in enumerate(steps)),
        steps="".join(_step(i, step, base, len(steps)) for i, step in enumerate(steps)),
    )
