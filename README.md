# teardown

Turn a narrated video of someone taking a device apart into a step-by-step repair guide: one picture per step, the part outlined, and instructions taken from what the narrator says.

**Live demo:** <https://teardown-0k03.onrender.com/>. Upload an mp4, mov or webm, or paste a public YouTube link. The demo uses Meta's contributor model, which may train on what you submit, so only send footage you have the right to share. Guides are deleted after 3 hours.

![Step 4 of the sample guide, with the battery outlined](web/example/step-4.jpg)

Built for the Meta Global AI Developer Hackathon (Oct 27 - Nov 4, 2026, Indie track).

## How it works

1. **Ingest.** ffmpeg pulls out the audio and probes the clip.
2. **Transcribe.** Muse Voice Transcribe returns no timestamps, so the audio is sent in 30-second windows whose position is known.
3. **Plan.** Muse Spark watches the clip, reads the timed transcript, and writes the steps. Each step must quote the narration word for word.
4. **Verify.** A quote that is not in the transcript drops its step. The rest snap to the window that contains the quote. If more than 15% of the steps are dropped, or the plan ends well before the video does, the guide says so.
5. **Pick a frame.** Five frames are sampled across the step's window and Spark picks the clearest. Steps that share a window split it between them, in order.
6. **Outline the part.** SAM 3.1 segments the named part. If it finds nothing convincing, the frame is marked "not highlighted".
7. **Draw.** OpenCV dims the background, traces the part and adds a zoomed inset for small ones.

Step times are only as precise as the narration window they came from, so guides show a range such as "between 00:30 and 01:00".

## Run the website

You need Python 3.12 or newer and ffmpeg on your PATH.

```bash
pip install -r requirements.txt
python web/app.py            # http://127.0.0.1:8377
```

The sample guide at `/example` works without any keys. Building a guide needs `MODEL_API_KEY` from the Meta Model API dashboard and `LEDGER_GITHUB_TOKEN` for the budget ledger, which reserves the worst-case cost of every job before it starts. Every setting is listed in [.env.example](.env.example).

A server that listens on anything but loopback refuses to start without `TD_COOKIE_SECRET`. PDF export needs Chrome, Chromium or Edge; set `CHROME_BIN` if yours is not found, or `TEARDOWN_NO_PDF=1` to turn it off.

### Docker

```bash
docker build -t teardown .
docker run --rm -p 8377:8377 \
  -e TD_COOKIE_SECRET="$(python -c 'import secrets; print(secrets.token_hex(32))')" \
  -e MODEL_API_KEY="$MODEL_API_KEY" \
  -e LEDGER_GITHUB_TOKEN="$LEDGER_GITHUB_TOKEN" \
  teardown
```

## Run the command line tool

```bash
export MODEL_API_KEY=...
python -m teardown clip.mp4 --i-accept-api-cost --attribution "Creator, license, source URL"
```

This writes a single-file guide to `output/guide.html`. Running it again on the same video picks up where it stopped. Without `LEDGER_GITHUB_TOKEN` the run is not counted against the shared budget.

- `--mock` runs ingest, drawing and the guide page with made-up steps and no API calls.
- `--allow-long` allows clips over `TEARDOWN_MAX_DURATION` (20 minutes by default).
- `TEARDOWN_SPARK_MODEL` picks the planning model. The default is `muse-spark-1.3`. `muse-spark-1.3-contributor` is cheaper, but Meta may train on what you send.

## Code layout

| Path | What is there |
| --- | --- |
| `teardown/` | The pipeline and CLI: `ingest`, `meta_api`, `steps`, `segment`, `render`, `orchestrate`, `guide` |
| `teardown/budget.py`, `metering.py` | The spend ledger, and the API client that charges to it |
| `web/handler.py`, `views.py` | Routes, and the pages they return |
| `web/templates/`, `web/static/` | HTML, CSS and JavaScript. No build step and no third-party assets |
| `web/worker.py` | Runs one accepted job in the background |
| `web/example/` | The sample guide. Rebuild it with `python scripts/generate_synth.py --example` |
| `docs/hackathon-plan.md` | The original build plan, kept for history |

Run the offline tests with `pip install -r requirements-dev.txt` and `pytest`.

## Known limits

- Footage without narration is refused, because there is nothing to check the steps against.
- Small parts and low-resolution video are the weak spot. In a 90-second test clip, 5 of 7 parts were outlined; a dust filter and a battery connector were missed.
- SAM found nothing in drawn, flat-coloured animation, so the sample guide uses the exact outlines the script drew.
- YouTube often blocks hosted servers. When that happens the job page says so, and uploading the file is the way around it.

These come from a handful of development runs in November 2026, not a benchmark.

## Footage and accuracy

Only use footage you own or have permission to use, and credit it with `--attribution` or the credit field. Guides are generated and not checked by a technician. Follow the manufacturer's service manual for an actual repair.

## License

MIT. See [LICENSE](LICENSE). The bundled Archivo font is under the [SIL Open Font License 1.1](https://openfontlicense.org).
