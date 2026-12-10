"""Download the brief (pipeline step 1: fetch).

What it does: gets the brief's bytes from `brief_url` and works out if it is a PDF or a
DOCX file, so extract.py knows how to read it.

Why it exists: the contract says `brief_url` is an HTTPS link fetched with a plain GET and
no credentials (presigned in the exam, expires after about an hour). Download errors are
not caught here on purpose: pipeline.py catches them and returns the abstain shape, which
is the safe answer when we have no brief to read.
"""
from __future__ import annotations

import urllib.request

from . import config


def detect_format(data: bytes, hint: str | None = None) -> str:
    """Guess the file type from its first bytes.

    Takes: the file bytes and the request's `brief_format` (may be None).
    Returns: "pdf" or "docx" (or the hint, lower case, when the bytes say nothing).

    Why: we trust the bytes more than the hint, because a wrong label would send the file
    to the wrong reader. When the bytes are unclear we fall back to the hint, and then to
    "pdf", because every brief at this event is a PDF.
    """
    # PDF files start with "%PDF-". Some have junk bytes before it, so also look in the
    # first 1 KB (PDF readers allow this too).
    if data[:5] == b"%PDF-" or b"%PDF-" in data[:1024]:
        return "pdf"
    # A DOCX file is a ZIP archive, and every ZIP starts with "PK".
    if data[:2] == b"PK":
        return "docx"
    return (hint or "pdf").lower()


def fetch_brief(url: str, timeout: float = config.FETCH_TIMEOUT, hint: str | None = None) -> tuple[bytes, str]:
    """Plain GET, no credentials. Returns (bytes, "pdf" | "docx").

    Takes: the brief URL, a timeout in seconds (default config.FETCH_TIMEOUT, 20 s) and
    the format hint from the request.
    Returns: (file bytes, "pdf" or "docx").
    Raises: on a network error, an HTTP error status, or an empty download. The caller
    (pipeline.py) turns any of these into an abstain answer.

    Why: no credentials are ever sent, because the contract says a plain GET works and
    the URL is not ours. The timeout keeps one slow download from eating our 60 s budget.
    """
    # Local test path: "file:///path/brief.pdf" reads a file from disk (offline tests and
    # tools/eval). url[7:] cuts off "file://", leaving the absolute path.
    if url.startswith("file://"):
        with open(url[7:], "rb") as f:
            data = f.read()
        return data, detect_format(data, hint)
    try:
        # httpx is preferred: it follows redirects (presigned links may redirect) and
        # raise_for_status() turns a 403/404 page into an error, so we never try to read
        # an error page as a brief.
        import httpx
        r = httpx.get(url, timeout=timeout, follow_redirects=True)
        r.raise_for_status()
        data = r.content
    except ImportError:
        # httpx not installed (e.g. a slim build): use the standard library instead, so a
        # missing package never stops us from reading the brief. urlopen also raises on
        # HTTP error codes.
        with urllib.request.urlopen(url, timeout=timeout) as resp:
            data = resp.read()
    # An empty body would give an empty brief and a wrong "no citations" answer. Failing
    # loudly leads to an honest abstain instead.
    if not data:
        raise ValueError("empty brief download")
    return data, detect_format(data, hint)
