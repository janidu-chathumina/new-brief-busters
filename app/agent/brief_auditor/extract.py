"""STUB - replaced in its build step"""
from __future__ import annotations

from .datatypes import BriefDoc


def extract_brief(data: bytes, fmt: str) -> BriefDoc:
    return BriefDoc(text="", page_starts=[0], segments=[], removed=[], ocr_pages=[])
