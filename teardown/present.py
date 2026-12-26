"""Shared presentation helpers for the CLI guide and the web guide."""

from __future__ import annotations

import math

# Warn when more than this share of the proposed steps had to be left out.
DROP_WARN_RATIO = 0.15


def approx_clock(t: float) -> str:
    """Human timestamp. Step times are only known to the ASR window."""
    try:
        t = float(t)
    except (TypeError, ValueError):
        t = 0.0
    if not math.isfinite(t):
        t = 0.0
    t = max(0, int(t))
    return f"about {t // 60:02d}:{t % 60:02d} (±30s)"


def _mmss(t: float) -> str:
    return f"{int(t) // 60:02d}:{int(t) % 60:02d}"


def step_when(step: dict) -> str:
    """"between 00:30 and 01:00" for a verified step, else the rough clock."""
    try:
        start, end = float(step["window_start"]), float(step["window_end"])
    except (KeyError, TypeError, ValueError):
        return approx_clock(step.get("t") or 0)
    if not (math.isfinite(start) and math.isfinite(end) and 0 <= start < end):
        return approx_clock(step.get("t") or 0)
    return f"between {_mmss(start)} and {_mmss(end)}"


def seek_time(step: dict) -> float:
    """Where the player should open: the frame shown, else the window start."""
    for key in ("frame_t", "t"):
        value = step.get(key)
        if isinstance(value, (int, float)) and math.isfinite(value):
            return max(0.0, float(value))
    return 0.0


def coverage_note(plan: dict) -> str:
    """Plain-language gap warning, or "" when the plan covered the video."""
    if not plan.get("coverage_warning"):
        return ""
    dropped, total = plan.get("dropped") or 0, plan.get("total_candidates") or 0
    many_dropped = bool(total) and dropped / total > DROP_WARN_RATIO
    reasons = []
    if many_dropped:
        reasons.append(f"{dropped} of {total} proposed steps could not be verified and were left out")
    # Plans saved before ends_early existed: it is the only other cause.
    if plan.get("ends_early", not many_dropped):
        reasons.append("the steps stop well before the end of the video")
    if not reasons:
        return ""
    text = ", and ".join(reasons)
    return f"{text[0].upper()}{text[1:]}, so this guide may be missing actions."


def standard_precaution(part: str) -> str | None:
    """A standing safety note that is explicitly not from the video.

    Narrated cautions stay in the step. This card only fills the gap when the
    part is a battery, adhesive, or a circuit board and the narrator said nothing.
    """
    text = (part or "").lower()
    if "battery" in text or "cell" in text:
        return ("Standard precaution, not from this video: a lithium battery can "
                "catch fire if it is punctured or bent. Do not pry into the cell.")
    if "adhesive" in text:
        return ("Standard precaution, not from this video: heat softens adhesive, "
                "but too much heat can damage a display or a battery.")
    if "board" in text or "logic" in text:
        return ("Standard precaution, not from this video: ground yourself before "
                "touching a circuit board so a static discharge does not damage it.")
    return None


def step_lines(step: dict) -> list[dict]:
    """Color-coded bullets. Falls back to the instruction paragraph."""
    raw = step.get("lines")
    lines: list[dict] = []
    if isinstance(raw, list):
        for item in raw:
            if not isinstance(item, dict):
                continue
            text = str(item.get("text") or "").strip()
            if not text:
                continue
            kind = str(item.get("type") or "action")
            if kind not in ("action", "caution", "note"):
                kind = "action"
            lines.append({"type": kind, "text": text})
    if not lines:
        instruction = str(step.get("instruction") or "").strip()
        if instruction:
            lines.append({"type": "action", "text": instruction})
    caution = str(step.get("caution") or "").strip()
    if caution and not any(item["type"] == "caution" and item["text"] == caution for item in lines):
        lines.append({"type": "caution", "text": caution})
    return lines


def unique_parts(steps: list[dict]) -> list[str]:
    seen: list[str] = []
    for step in steps:
        part = str(step.get("part") or "").strip()
        if part and part not in seen:
            seen.append(part)
    return seen
