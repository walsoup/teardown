"""HTML templates from web/templates, filled in one pass.

A slot is written {{name}}. Values are inserted as given, so callers escape
text with `esc`. Inserted text is never scanned again: a device name that
happens to contain "{{steps}}" is printed, not expanded.
"""
import hashlib
import html
import os
import re
from functools import lru_cache

from config import ROOT

TEMPLATES = os.path.join(ROOT, "templates")
STATIC = os.path.join(ROOT, "static")

_SLOT = re.compile(r"\{\{(\w+)\}\}")

# 24px line icons, inlined so no icon font has to load.
_ICONS = {
    "left": '<path d="M19 12H5m6-6-6 6 6 6"/>',
    "right": '<path d="M5 12h14m-6-6 6 6-6 6"/>',
    "check": '<path d="m5 12.5 4.5 4.5L19 7.5"/>',
    "bookmark": '<path d="M6.5 4h11v16L12 15.5 6.5 20z"/>',
    "download": '<path d="M12 4v11m-5-4.5 5 5 5-5M5 20h14"/>',
    "upload": '<path d="M12 16V5m-5 4.5 5-5 5 5M5 20h14"/>',
    "zoom": '<path d="M10.5 17a6.5 6.5 0 1 0 0-13 6.5 6.5 0 0 0 0 13zm4.7-1.8L20 20M10.5 8v5M8 10.5h5"/>',
    "close": '<path d="m6 6 12 12M18 6 6 18"/>',
}


def esc(value) -> str:
    return html.escape(str(value if value is not None else ""))


def icon(name: str) -> str:
    return ('<svg class="icon" viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" '
            'stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">'
            f'{_ICONS[name]}</svg>')


@lru_cache(maxsize=None)
def _source(name: str) -> str:
    with open(os.path.join(TEMPLATES, name), encoding="utf-8") as fh:
        return fh.read()


@lru_cache(maxsize=None)
def asset_version() -> str:
    """Changes whenever a static file does, so assets can be cached for good."""
    digest = hashlib.sha256()
    for name in sorted(os.listdir(STATIC)):
        with open(os.path.join(STATIC, name), "rb") as fh:
            digest.update(fh.read())
    return digest.hexdigest()[:12]


def fill(template: str, slots: dict) -> str:
    return _SLOT.sub(lambda match: slots[match.group(1)], template)


def render(name: str, title: str, script: str = "", **slots) -> str:
    """Fill templates/<name>.html and wrap it in the shared layout."""
    slots.update({f"icon_{key}": icon(key) for key in _ICONS})
    version = asset_version()
    script_tag = f'<script type="module" src="/static/{script}?v={version}"></script>' if script else ""
    return fill(_source("layout.html"), {
        "title": esc(title),
        "version": version,
        "page": name,
        "content": fill(_source(name + ".html"), slots),
        "script": script_tag,
    })
