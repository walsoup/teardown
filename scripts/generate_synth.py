"""Draw a short phone teardown clip, and the sample guide the website shows.

    python scripts/generate_synth.py --video clip.mp4      # just the clip
    python scripts/generate_synth.py --example             # rebuild web/example

The clip is drawn from shapes whose outlines are known, so the sample guide
uses exact masks and makes no API calls. Everything else in it goes through
the same renderer as a real guide. Needs opencv and ffmpeg.
"""

import argparse
import json
import os
import subprocess
import sys

import cv2
import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from teardown import render  # noqa: E402

W, H, FPS, SCENE_S = 1280, 720, 10, 6
SS = 2  # draw at twice the size, then shrink, for smooth edges

# BGR
MAT, MAT_LINE = (158, 95, 28), (174, 111, 45)
FRAME, WELL, SHADOW = (58, 49, 38), (95, 84, 70), (70, 42, 14)
COVER, LENS_PLATE, GLASS = (236, 230, 223), (207, 197, 185), (42, 33, 23)
BOARD, CHIP, SHIELD = (99, 138, 44), (29, 35, 20), (190, 184, 176)
BATTERY, INK, GOLD, STEEL = (245, 244, 242), (40, 36, 32), (90, 193, 230), (205, 200, 196)

# Each part is one or more rounded boxes: (x1, y1, x2, y2, radius).
PARTS = {
    "cover": [(200, 120, 1080, 560, 64)],
    "battery": [(410, 340, 850, 530, 14)],
    "battery connector": [(585, 288, 675, 350, 8)],
    "camera module": [(250, 160, 390, 300, 16)],
    "loudspeaker": [(870, 340, 1030, 530, 14)],
    "logic board": [(410, 155, 1030, 325, 12)],
    "screws": [(1043, 268, 1067, 292, 12), (1043, 388, 1067, 412, 12)],
}

STEPS = [
    {"part": "screws", "tool": "Pentalobe P2 screwdriver", "fasteners": "Two screws on the bottom edge",
     "title": "Remove the two bottom screws", "source": "Take out the two screws on the bottom edge",
     "lines": [("action", "Remove the two screws from the bottom edge of the phone."),
               ("note", "Keep them together. They go back in the same holes.")]},
    {"part": "cover", "name": "back cover", "tool": "Plastic opening pick",
     "title": "Lift off the back cover", "source": "Work the pick around the edge and lift the cover away",
     "lines": [("action", "Slide the pick around the edge until the cover comes loose."),
               ("action", "Lift the cover away from the frame.")]},
    {"part": "battery connector", "tool": "Plastic spudger", "connectors": "Press-fit battery connector",
     "title": "Disconnect the battery", "source": "Pop the battery connector straight up before anything else",
     "lines": [("action", "Pry the battery connector straight up off the logic board."),
               ("caution", "Do this before touching any other part.")]},
    {"part": "battery", "tool": "Fingers",
     "title": "Lift out the battery", "source": "The battery lifts straight out",
     "lines": [("action", "Lift the battery straight out of the frame.")]},
    {"part": "camera module", "tool": "Tweezers",
     "title": "Remove the camera module", "source": "Pull the camera module out with tweezers",
     "lines": [("action", "Grip the camera module by its edge and lift it out."),
               ("note", "Do not touch the lenses.")]},
    {"part": "loudspeaker", "tool": "Fingers",
     "title": "Remove the loudspeaker", "source": "Next the loudspeaker comes out",
     "lines": [("action", "Lift the loudspeaker out of the bottom of the frame.")]},
    {"part": "logic board", "tool": "Fingers",
     "title": "Lift out the logic board", "source": "Last, lift out the logic board by its edges",
     "lines": [("action", "Hold the logic board by its edges and lift it out.")]},
]


def box(img, x1, y1, x2, y2, r, color):
    """Filled rounded rectangle, in clip coordinates."""
    x1, y1, x2, y2, r = (int(round(v * SS)) for v in (x1, y1, x2, y2, r))
    cv2.rectangle(img, (x1 + r, y1), (x2 - r, y2), color, -1)
    cv2.rectangle(img, (x1, y1 + r), (x2, y2 - r), color, -1)
    for cx, cy in ((x1 + r, y1 + r), (x2 - r, y1 + r), (x1 + r, y2 - r), (x2 - r, y2 - r)):
        cv2.circle(img, (cx, cy), r, color, -1)


def text(img, words, x, y, size, color, weight=2):
    cv2.putText(img, words, (int(x * SS), int(y * SS)), cv2.FONT_HERSHEY_SIMPLEX,
                size * SS, color, weight * SS, cv2.LINE_AA)


def draw_part(img, name, dx, dy):
    """Draw one part moved by (dx, dy), with a shadow that grows as it lifts."""
    lift = 5 + min(18, (abs(dx) + abs(dy)) / 14)
    fill = {"cover": COVER, "battery": BATTERY, "battery connector": GOLD, "camera module": SHIELD,
            "loudspeaker": CHIP, "logic board": BOARD, "screws": STEEL}[name]
    for x1, y1, x2, y2, r in PARTS[name]:
        x1, x2, y1, y2 = x1 + dx, x2 + dx, y1 + dy, y2 + dy
        if name != "screws":
            box(img, x1 + lift, y1 + lift, x2 + lift, y2 + lift, r, SHADOW)
        box(img, x1, y1, x2, y2, r, fill)
        if name == "cover":
            box(img, x1 + 40, y1 + 34, x1 + 200, y1 + 190, 30, LENS_PLATE)
            for cx in (82, 158):
                box(img, x1 + cx - 30, y1 + 82, x1 + cx + 30, y1 + 142, 30, GLASS)
        elif name == "battery":
            box(img, x1, y1 + 26, x2, y1 + 32, 0, STEEL)
            box(img, x1, y2 - 32, x2, y2 - 26, 0, STEEL)
            text(img, "Li-ion 3.85 V", x1 + 105, y1 + 108, 1.0, INK)
        elif name == "battery connector":
            for i in range(5):
                box(img, x1 + 14 + i * 14, y1 + 12, x1 + 20 + i * 14, y1 + 28, 0, INK)
        elif name == "camera module":
            for cx in (40, 100):
                box(img, x1 + cx - 26, y1 + 44, x1 + cx + 26, y1 + 96, 26, GLASS)
        elif name == "loudspeaker":
            for i in range(6):
                box(img, x1 + 24 + i * 20, y1 + 60, x1 + 32 + i * 20, y2 - 60, 4, WELL)
        elif name == "logic board":
            for a, b, c, d in ((24, 24, 134, 134), (160, 24, 260, 84), (300, 30, 420, 130),
                               (450, 24, 520, 74), (450, 96, 590, 146)):
                box(img, x1 + a, y1 + b, x1 + c, y1 + d, 5, CHIP)
        elif name == "screws":
            cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
            box(img, cx - 7, cy - 2, cx + 7, cy + 2, 0, INK)
            box(img, cx - 2, cy - 7, cx + 2, cy + 7, 0, INK)


# Bottom layer first.
LAYERS = ["loudspeaker", "battery", "logic board", "camera module", "battery connector", "cover", "screws"]


def frame(scene, progress, captions=True):
    """One picture: parts from earlier scenes are gone, this scene's part moves."""
    img = np.full((H * SS, W * SS, 3), MAT, np.uint8)
    for x in range(0, W, 40):
        cv2.line(img, (x * SS, 0), (x * SS, H * SS), MAT_LINE, SS)
    for y in range(0, H, 40):
        cv2.line(img, (0, y * SS), (W * SS, y * SS), MAT_LINE, SS)
    box(img, 210, 130, 1090, 570, 64, SHADOW)
    box(img, 200, 120, 1080, 560, 64, FRAME)
    box(img, 226, 140, 1040, 540, 44, WELL)
    moving = STEPS[scene]["part"]
    gone = {step["part"] for step in STEPS[:scene]}
    # Rest for the first 40% of the scene, then ease away off the top.
    away = max(0.0, (progress - 0.4) / 0.6)
    travel = away * away * 760
    for name in LAYERS:
        if name not in gone and name != moving:
            draw_part(img, name, 0, 0)
    draw_part(img, moving, 0, -travel)
    if captions:
        box(img, 0, H - 76, W, H, 0, (255, 255, 255))
        text(img, STEPS[scene]["source"], 32, H - 28, 1.0, INK)
    return cv2.resize(img, (W, H), interpolation=cv2.INTER_AREA)


def part_masks(name):
    """[{bounds, mask}] for a part at rest, in clip pixels."""
    found = []
    for shape in PARTS[name]:
        big = np.zeros((H * SS, W * SS), np.uint8)
        box(big, *shape, 255)
        full = (cv2.resize(big, (W, H), interpolation=cv2.INTER_AREA) > 127).astype(np.uint8)
        ys, xs = np.nonzero(full)
        x1, y1, x2, y2 = int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1
        found.append({"bounds": (x1, y1, x2, y2), "mask": full[y1:y2, x1:x2]})
    return found


def write_video(path, captions=True):
    encoder = subprocess.Popen(
        ["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}",
         "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-crf", "24", "-pix_fmt", "yuv420p",
         "-g", str(FPS), "-movflags", "+faststart", path],
        stdin=subprocess.PIPE)
    for scene in range(len(STEPS)):
        for i in range(SCENE_S * FPS):
            encoder.stdin.write(frame(scene, i / (SCENE_S * FPS), captions).tobytes())
    encoder.stdin.close()
    if encoder.wait():
        raise SystemExit("ffmpeg could not write the clip")
    print("video:", path)


def write_example(out):
    os.makedirs(out, exist_ok=True)
    write_video(os.path.join(out, "video.mp4"))
    steps = []
    for i, spec in enumerate(STEPS):
        name = spec.get("name", spec["part"])
        still = os.path.join(out, "frame.png")
        cv2.imwrite(still, frame(i, 0.2))
        masks = part_masks(spec["part"])
        image = f"step-{i + 1}.jpg"
        render.annotate(still, masks[0]["bounds"], masks[0]["mask"], i + 1,
                        os.path.join(out, image), part_name=name, instances=masks)
        os.remove(still)
        lines = [{"type": kind, "text": words} for kind, words in spec["lines"]]
        steps.append({
            "t": float(i * SCENE_S), "frame_t": i * SCENE_S + SCENE_S * 0.2,
            "window_start": float(i * SCENE_S), "window_end": float((i + 1) * SCENE_S),
            "part": name, "title": spec["title"], "tool": spec["tool"],
            "fasteners": spec.get("fasteners", ""), "connectors": spec.get("connectors", ""),
            "caution": "", "source": spec["source"], "lines": lines,
            "instruction": " ".join(line["text"] for line in lines),
            "segmented": True, "image": image, "candidates": [],
        })
    plan = {
        "device": "Sample phone",
        "tools_summary": list(dict.fromkeys(spec["tool"] for spec in STEPS)),
        "steps": steps, "duration": float(len(STEPS) * SCENE_S), "coverage_warning": False,
        "attribution": "Drawn by scripts/generate_synth.py",
    }
    with open(os.path.join(out, "plan.json"), "w", encoding="utf-8", newline="\n") as fh:
        json.dump(plan, fh, indent=1)
    print("sample guide:", out)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--video", help="write the clip to this mp4")
    parser.add_argument("--no-captions", action="store_true", help="leave the caption bar out of --video")
    parser.add_argument("--example", nargs="?", const=os.path.join(ROOT, "web", "example"),
                        help="write the website's sample guide (default: web/example)")
    args = parser.parse_args(argv)
    if not args.video and not args.example:
        parser.error("pass --video, --example, or both")
    if args.video:
        write_video(args.video, captions=not args.no_captions)
    if args.example:
        write_example(args.example)
    return 0


if __name__ == "__main__":
    sys.exit(main())
