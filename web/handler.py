"""HTTP routes: landing page, uploads, guide pages and their media."""
import json
import os
import re
import shutil
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler
from urllib.parse import parse_qs, unquote, urlparse

from config import DATA, EXAMPLE, MAX_UPLOAD_BYTES, RATE_LIMIT_PER_HOUR, ROOT
from http_util import (
    _valid_cookie_ids,
    client_ip,
    cookie_header,
    csrf_ok,
    csrf_token,
    is_loopback,
    new_session_cookie,
    origin_ok,
    parse_byte_range,
    redact,
    safe_job_path,
    session_id,
    youtube_url_ok,
)
from jobs import ADMIT, JOBS, RATE, _ACTIVE_STATUSES, load_plan, read_plan
from pdf import build_pdf, is_complete_pdf
from teardown import budget
from templating import STATIC
from upload import _boundary_token, _carve, _clean_credit, _file_part, _stream, _text_field
from views import busy_page, error_page, guide_page, landing_page, message_page, missing_page, pdf_enabled
from worker import run_job

CONTENT_TYPES = {
    ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8",
    ".woff2": "font/woff2",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".mp4": "video/mp4",
    ".pdf": "application/pdf",
}

# Every script, style and font is served from /static, so nothing inline and
# nothing third-party is allowed to run.
CSP = ("default-src 'self'; img-src 'self' data:; object-src 'none'; base-uri 'none'; "
       "form-action 'self'; frame-ancestors 'none'")


# A refused submission this small gets its hourly allowance back.
REFUNDABLE_BYTES = 64 * 1024


class Refused(Exception):
    """A submission turned away with one of the views.ERRORS codes."""


def _content_type(path):
    return CONTENT_TYPES.get(os.path.splitext(path)[1].lower(), "application/octet-stream")


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def setup(self):
        super().setup()
        try:
            self.request.settimeout(30)
        except OSError:
            pass

    def handle(self):
        try:
            super().handle()
        except ConnectionError:
            pass  # the browser went away mid-response, normal while seeking video

    # ------------------------------------------------------------ responses

    def _send(self, body, ctype="text/html; charset=utf-8", status=200, extra=None,
              cache="private, no-store"):
        if isinstance(body, str):
            body = body.encode()
        self.send_response(status)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", CSP)
        if not is_loopback():
            self.send_header("Strict-Transport-Security", "max-age=31536000")
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, payload, status=200):
        self._send(json.dumps(payload), "application/json", status)

    def _text(self, message, status):
        self._send(message, "text/plain; charset=utf-8", status)

    def _send_file(self, path, cache="private"):
        """Stream a file, honouring Range so the video player can seek."""
        size = os.path.getsize(path)
        kind, start, end = parse_byte_range(self.headers.get("Range"), size)
        if kind == "unsat":
            self._send("", "text/plain", 416, extra={"Content-Range": f"bytes */{size}"})
            return
        remaining = end - start + 1
        self.send_response(206 if kind == "partial" else 200)
        self.send_header("Content-Type", _content_type(path))
        self.send_header("Content-Length", str(remaining))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", cache)
        self.send_header("Accept-Ranges", "bytes")
        if kind == "partial":
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        if self.command == "HEAD":
            return
        with open(path, "rb") as fh:
            fh.seek(start)
            while remaining > 0:
                chunk = fh.read(min(1 << 20, remaining))
                if not chunk:
                    break
                self.wfile.write(chunk)
                remaining -= len(chunk)

    def _refuse(self, code):
        self.send_response(303)
        self.send_header("Location", "/?e=" + code)
        self.send_header("Content-Length", "0")
        self.end_headers()

    # ------------------------------------------------------------ GET

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        url = urlparse(self.path)
        path = url.path
        if path == "/":
            self._landing(url.query)
        elif path == "/budget":
            self._budget()
        elif path.startswith("/static/"):
            self._static(path[len("/static/"):])
        elif path == "/example" or path.startswith("/example/"):
            self._example(path[len("/example/"):])
        else:
            match = re.match(r"^/jobs/([\w-]+)(?:/(.*))?$", path)
            if match:
                self._job(match.group(1), match.group(2))
            else:
                self._send(message_page("Page not found", "There is nothing at this address."), status=404)

    def _landing(self, query):
        cookie = self.headers.get("Cookie")
        mine = [(job, JOBS[job]) for job in reversed(_valid_cookie_ids(cookie)) if job in JOBS]
        extra = None
        sid = session_id(cookie)
        if not sid:
            sid, set_cookie = new_session_cookie()
            extra = {"Set-Cookie": set_cookie}
        error = parse_qs(query).get("e", [""])[0]
        self._send(landing_page(mine, csrf_token(sid), error), extra=extra)

    def _budget(self):
        try:
            state = budget.status()
        except Exception:
            self._json({"error": "budget ledger unreachable"})
            return
        self._json({
            "basis": state["basis"],
            "budget_usd": state["cap_usd"],
            "spent_usd": round(state["spent_usd"], 4),
            "reserved_usd": round(state["reserved_usd"], 4),
            "remaining_usd": round(state["remaining_usd"], 4),
            "guides_built": state["jobs"],
        })

    def _static(self, name):
        path = os.path.join(STATIC, name)
        if not re.fullmatch(r"[a-z0-9-]+\.(?:css|js|woff2)", name) or not os.path.isfile(path):
            self._text("not found", 404)
            return
        # Pages link assets with a content hash, so a cached copy is never stale.
        self._send_file(path, cache="public, max-age=31536000, immutable")

    def _example(self, rel):
        """The bundled sample guide, open to everyone."""
        if not rel:
            plan = read_plan(os.path.join(EXAMPLE, "plan.json"))
            if plan:
                self._send(guide_page(plan, "/example", sample=True))
            else:
                self._send(missing_page(), status=404)
            return
        path = safe_job_path(os.path.basename(EXAMPLE), rel, data_root=ROOT)
        if path:
            self._send_file(path, cache="public, max-age=3600")
        else:
            self._text("not found", 404)

    def _owns(self, job):
        return job in _valid_cookie_ids(self.headers.get("Cookie"))

    def _job(self, job, rel):
        if not self._owns(job):
            if rel == "status.json":
                self._json({"error": "not found"}, 404)
            elif rel:
                self._text("not found", 404)
            else:
                self._send(missing_page(), status=404)
        elif not rel:
            self._job_page(job)
        elif rel == "status.json":
            self._job_status(job)
        elif rel == "guide.pdf":
            self._job_pdf(job)
        else:
            path = safe_job_path(job, rel)
            if path:
                self._send_file(path)
            else:
                self._text("not found", 404)

    def _job_page(self, job):
        plan = load_plan(job)
        state = JOBS.get(job) or {}
        if plan:
            self._send(guide_page(plan, f"/jobs/{job}"))
        elif state.get("status") in _ACTIVE_STATUSES:
            self._send(busy_page(job, state))
        elif state.get("status") == "error":
            self._send(error_page(state.get("error") or "Unknown error."))
        else:
            self._send(missing_page(), status=404)

    def _job_status(self, job):
        if load_plan(job):
            self._json({"status": "done"})
            return
        state = JOBS.get(job)
        if not state:
            self._json({"status": "missing"})
            return
        self._json({
            "status": state.get("status"),
            "stage": state.get("stage", ""),
            "pct": state.get("pct"),
            "detail": state.get("detail", ""),
            "elapsed_s": int(time.time() - state.get("created", time.time())),
            "error": state.get("error", ""),
        })

    def _job_pdf(self, job):
        if not pdf_enabled():
            self._text("PDF download is turned off on this server", 404)
            return
        path = safe_job_path(job, "guide.pdf")
        # A truncated file from an interrupted run is rebuilt, not served.
        if not path or not is_complete_pdf(path):
            if not load_plan(job):
                self._text("The guide is not ready yet", 404)
                return
            try:
                path = build_pdf(job)
            except Exception as exc:
                print(f"[pdf {job[:8]}] {redact(exc)}", flush=True)
                path = None
        if not path:
            self._text("The PDF could not be made. Use your browser's print command instead.", 500)
            return
        with open(path, "rb") as fh:
            body = fh.read()
        self._send(body, "application/pdf",
                   extra={"Content-Disposition": "attachment; filename=teardown-guide.pdf"})

    # ------------------------------------------------------------ POST

    def do_POST(self):
        if urlparse(self.path).path != "/jobs":
            self._text("not found", 404)
            return
        try:
            job = self._accept()
        except Refused as refusal:
            self._refuse(str(refusal))
            return
        except Exception as exc:
            print(f"[upload] {type(exc).__name__}: {redact(exc)}", flush=True)
            self._refuse("failed")
            return
        ids = [known for known in _valid_cookie_ids(self.headers.get("Cookie")) if known != job]
        self.send_response(303)
        self.send_header("Location", "/jobs/" + job)
        self.send_header("Set-Cookie", cookie_header([*ids, job][-12:]))
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _accept(self):
        """Check a submission, save it, and start its worker. Returns the job id."""
        if not origin_ok(self):
            print("[origin reject] origin=%r host=%r peer=%r xfh=%r xfp=%r ua=%r" % (
                self.headers.get("Origin"), self.headers.get("Host"),
                self.client_address[0], self.headers.get("X-Forwarded-Host"),
                self.headers.get("X-Forwarded-Proto"),
                (self.headers.get("User-Agent") or "")[:80]), flush=True)
            raise Refused("origin")
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0:
            raise Refused("empty")
        if length > MAX_UPLOAD_BYTES:
            raise Refused("size")
        raw = (self.headers.get("Content-Type") or "").startswith("application/octet-stream")
        if raw and not csrf_ok(self, self.headers.get("X-TD-CSRF")):
            raise Refused("csrf")  # known from the headers, before reading 150 MB
        if raw and (self.headers.get("X-TD-Rights") or "").strip().lower() != "yes":
            raise Refused("rights")

        ip = client_ip(self)
        job, admitted_at = self._admit(ip)
        directory = os.path.join(DATA, job)
        try:
            os.makedirs(directory, exist_ok=True)
            video = os.path.join(directory, "video.mp4")
            url, credit = (self._read_raw(length, video) if raw
                           else self._read_form(length, directory, video))
            JOBS[job]["attribution"] = credit
            threading.Thread(target=run_job, args=(job, video, url, ip), daemon=True).start()
        except BaseException:
            # A mistyped link must not use up the visitor's hourly allowance.
            # A large body does, whatever the reason it failed: otherwise anyone
            # could keep writing 150 MB to disk without reaching the limit.
            JOBS.pop(job, None)
            if length <= REFUNDABLE_BYTES:
                with ADMIT:
                    if admitted_at in RATE.get(ip, []):
                        RATE[ip].remove(admitted_at)
            shutil.rmtree(directory, ignore_errors=True)
            raise
        return job

    def _admit(self, ip):
        now = time.time()
        with ADMIT:
            hits = [t for t in RATE.get(ip, []) if now - t < 3600]
            RATE[ip] = hits
            if len(hits) >= RATE_LIMIT_PER_HOUR:
                raise Refused("rate")
            if sum(state.get("status") in _ACTIVE_STATUSES for state in list(JOBS.values())) >= 2:
                raise Refused("busy")
            hits.append(now)
            job = uuid.uuid4().hex
            JOBS[job] = {"status": "queued", "stage": "Queued", "pct": None,
                         "detail": "", "created": now, "attribution": ""}
        return job, now

    def _read_raw(self, length, video):
        """The script's upload: raw bytes, with the form fields in headers."""
        if not _stream(self.rfile, length, video):
            raise Refused("cut")
        return "", _clean_credit(unquote(self.headers.get("X-TD-Attribution") or ""))

    def _read_form(self, length, directory, video):
        """A plain form post: a YouTube link, or a file when scripts are off."""
        boundary = _boundary_token(self.headers.get("Content-Type") or "")
        body = os.path.join(directory, "upload.bin")
        if not boundary or not _stream(self.rfile, length, body):
            raise Refused("cut")
        with open(body, "rb") as fh:
            head = fh.read(262144)
            fh.seek(max(0, length - 65536))
            tail = fh.read()

        def field(name):
            return _text_field(tail, name) or _text_field(head, name)

        if not csrf_ok(self, None, _text_field(head, "csrf")):
            raise Refused("csrf")
        if field("rights").lower() != "yes":
            raise Refused("rights")
        url = field("url")
        if url:
            if not youtube_url_ok(url):
                raise Refused("link")
        else:
            filename, start = _file_part(head)
            if not filename or start is None:
                raise Refused("empty")
            _carve(body, start, video, boundary)
        os.remove(body)
        return url, _clean_credit(field("attribution"))
