"""STUB - replaced in its build step"""
from __future__ import annotations

from .datatypes import BriefDoc, CitationItem, CitationUse
from .casedb import CaseDB


def find_items(doc: BriefDoc, db: CaseDB) -> list[CitationItem]:
    return []


def primary_use(item: CitationItem, db: CaseDB) -> CitationUse | None:
    return item.uses[0] if item.uses else None
