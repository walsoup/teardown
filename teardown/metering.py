"""Budgeted API client shared by the CLI and the web worker."""

from __future__ import annotations

from . import budget, ingest


class MeteredApi:
    """Wrap a MetaApi so every billable call reserves its worst case first.

    A failed call is still charged at its estimate: overcounting is safe,
    undercounting is not.
    """

    def __init__(self, inner, meter):
        self._inner = inner
        self.meter = meter
        transcribe_chunk = inner._transcribe_chunk

        def metered_chunk(wav_path):
            try:
                duration = ingest.probe_duration(wav_path)
            except Exception:
                duration = 30.0
            estimate = meter.asr_before(duration)
            try:
                return transcribe_chunk(wav_path)
            finally:
                meter.asr_after(duration, estimate)

        inner._transcribe_chunk = metered_chunk

    def respond(self, model, content, **extra):
        max_out = extra.get("max_output_tokens") or 2000
        if max_out > 4000:
            est_in, est_out = budget.EST["planner_input_tokens"], int(max_out * 1.06)
        else:
            est_in, est_out = budget.EST["pick_input_tokens"], int(max_out * 1.25)
        estimate = self.meter.spark_before(est_in, est_out)
        try:
            return self._inner.respond(model, content, **extra)
        finally:
            self.meter.spark_after(estimate, self._inner.last_usage)

    def respond_stream(self, model, content, **extra):
        estimate = self.meter.sam_before()
        try:
            yield from self._inner.respond_stream(model, content, **extra)
        finally:
            self.meter.sam_after(estimate)

    def upload_file(self, path, purpose="user_data"):
        return self._inner.upload_file(path, purpose)  # the Files API is not billed

    def transcribe_timed(self, wav_path, window_s=30.0, progress=None, **extra):
        return self._inner.transcribe_timed(wav_path, window_s, progress=progress, **extra)
