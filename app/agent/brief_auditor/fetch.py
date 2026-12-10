"""STUB - replaced in its build step"""
from __future__ import annotations

from . import config


def fetch_brief(url, timeout=config.FETCH_TIMEOUT, hint=None):
    return b"", hint or "pdf"
