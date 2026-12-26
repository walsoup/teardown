"""Checks for frame sampling, step labels and the guide page."""
import json

import pytest


def _steps(*windows):
    return [{"title": f"S{i}", "t": a, "window_start": a, "window_end": b, "image": f"s{i}.png"}
            for i, (a, b) in enumerate(windows)]


def test_steps_sharing_a_window_get_separate_frames():
    from teardown.orchestrate import sample_times

    steps = _steps((30, 60), (30, 60), (60, 90))
    first, second, alone = (sample_times(steps, i, 90) for i in range(3))
    assert 30 <= first[0] and first[-1] < second[0] and second[-1] <= 60
    assert len(alone) == 5 and alone[0] < 62 and alone[-1] > 87


def test_untimed_and_out_of_range_steps_stay_inside_the_clip():
    from teardown.orchestrate import sample_times

    assert sample_times([{"t": 0}], 0, 5) == [0.0, 4.0, 4.5]
    assert sample_times([{"t": 99}], 0, 10) == [9.5]


def test_step_labels_and_coverage_note():
    from teardown.present import coverage_note, seek_time, step_when

    assert step_when({"t": 30, "window_start": 30, "window_end": 60}) == "between 00:30 and 01:00"
    assert step_when({"t": 95}) == "about 01:35 (±30s)"
    assert seek_time({"t": 30, "frame_t": 41.5}) == 41.5
    assert seek_time({"t": 30, "frame_t": None}) == 30
    assert coverage_note({"coverage_warning": False, "dropped": 1, "total_candidates": 9}) == ""
    assert coverage_note({"coverage_warning": True, "dropped": 3, "total_candidates": 9}).startswith("3 of 9")


def test_dropped_steps_are_counted_and_flagged():
    from teardown.steps import parse_steps

    good = {"t": 0, "anchor_quote": "pull the battery", "part": "battery", "title": "Pull", "instruction": "Pull."}
    plan = parse_steps(json.dumps({"device": "d", "steps": [good, {**good, "anchor_quote": "never said this"}, 7]}),
                       30, [{"t": 0.0, "text": "now pull the battery out"}])
    assert plan["dropped"] == 2 and plan["total_candidates"] == 3 and plan["coverage_warning"]
    assert [d["reason"] for d in plan["dropped_details"]] == ["anchor_not_found", "not_a_dict"]


def test_one_missing_frame_keeps_the_guide(tmp_path):
    from jobs import read_plan
    from views import guide_page

    steps = _steps((0, 30), (0, 30))
    steps[0].update(image="", step_error="could not decode <frame>")
    path = tmp_path / "plan.json"
    path.write_text(json.dumps({"device": "phone <b>", "steps": steps}), encoding="utf-8")
    page = guide_page(read_plan(str(path)), "/jobs/x")
    assert "could not decode &lt;frame&gt;" in page
    assert "phone &lt;b&gt;" in page and "phone <b>" not in page
    assert "{{" not in page


@pytest.mark.parametrize("code,shown", [("rate", True), ("<script>", False), ("", False)])
def test_landing_shows_known_errors_only(code, shown):
    from views import landing_page

    page = landing_page([], "token", code)
    assert ('role="alert"' in page) is shown
    assert "{{" not in page


def test_coverage_note_names_each_cause():
    from teardown.present import coverage_note

    few = {"coverage_warning": True, "dropped": 1, "total_candidates": 20}
    many = {"coverage_warning": True, "dropped": 4, "total_candidates": 20}
    early = "stop well before the end"
    assert coverage_note({**few, "ends_early": True}).startswith("The steps stop well")
    assert "1 of 20" not in coverage_note({**few, "ends_early": True})
    assert early not in coverage_note({**many, "ends_early": False})
    both = coverage_note({**many, "ends_early": True})
    assert "4 of 20" in both and early in both
    # Saved before ends_early was recorded.
    assert early in coverage_note(few)
    assert coverage_note(many).startswith("4 of 20")


def test_early_ending_plan_with_one_drop_says_so():
    from teardown.present import coverage_note
    from teardown.steps import parse_steps

    good = {"t": 0, "anchor_quote": "pull the battery", "part": "battery", "title": "Pull", "instruction": "Pull."}
    plan = parse_steps(json.dumps({"device": "d", "steps": [good] * 19 + [{**good, "t": "soon"}]}),
                       600, [{"t": 0.0, "text": "now pull the battery out"}])
    assert plan["dropped"] == 1 and plan["ends_early"]
    assert coverage_note(plan).startswith("The steps stop well")


def test_speck_floor_scales_with_the_frame(tmp_path):
    import cv2
    import numpy as np

    from teardown.segment import _foreground_floor, _png_short_side, evaluate_mask

    assert [_foreground_floor(side) for side in (0, 240, 480, 720, 1080, 2160)] == [12, 12, 21, 32, 48, 96]
    path = tmp_path / "frame.png"
    cv2.imwrite(str(path), np.zeros((720, 1280, 3), np.uint8))
    assert _png_short_side(path.read_bytes()) == 720
    assert _png_short_side(b"not a png") == 0
    speck = np.zeros((800, 800), np.uint8)
    speck.flat[:20] = 255
    assert evaluate_mask(speck, (0, 0, 800, 800), 0.9, frame_short_side=240)
    assert not evaluate_mask(speck, (0, 0, 800, 800), 0.9, frame_short_side=1080)


@pytest.mark.parametrize("plan,status", [(None, 404), ({"steps": []}, 500)])
def test_pdf_status_when_not_ready_or_broken(monkeypatch, plan, status):
    import handler

    sent = []
    h = handler.H.__new__(handler.H)
    h._text = lambda message, code: sent.append(code)
    monkeypatch.setattr(handler, "pdf_enabled", lambda: True)
    monkeypatch.setattr(handler, "load_plan", lambda job: plan)
    monkeypatch.setattr(handler, "build_pdf", lambda job: None)
    h._job_pdf("a" * 32)
    assert sent == [status]
