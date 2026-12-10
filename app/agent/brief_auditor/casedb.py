"""STUB - replaced in its build step"""
from __future__ import annotations

import json
import threading
import urllib.request
from pathlib import Path

from . import config

_db = None
_lock = threading.Lock()


def norm_reporter(reporter: str) -> str:
    return reporter.lower().replace(" ", "")


def parse_cite(cite: str):
    return None


def load_records(path) -> list[dict]:
    records = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            records.append(json.loads(line))
    return records


class _Sentences:
    def covering(self, start: int, end: int):
        return (start, end)


class CaseDB:
    def __init__(self, records: list[dict]):
        self.records = records
        self.by_id = {r["case_id"]: r for r in records if "case_id" in r}

    def lookup(self, volume, reporter, page):
        return None

    def lookup_cite(self, cite: str):
        return None

    def is_primary_reporter(self, rec, reporter) -> bool:
        return False

    def page_of(self, rec, offset: int) -> int:
        return 0

    def page_range(self, rec):
        return (0, 0)

    def page_span(self, rec, page: int):
        return None

    def dissent_start(self, rec):
        return None

    def sentences(self, rec):
        return _Sentences()

    def normed(self, rec):
        text = rec.get("text") or ""
        return text.lower(), list(range(len(text)))

    def overrule_candidates(self, case_id, as_of):
        return []


def _default_cases_path() -> Path:
    return Path(__file__).resolve().parent.parent / "data" / "cases.jsonl"


def get_db() -> CaseDB:
    global _db
    with _lock:
        if _db is None:
            path = config.CASES_PATH or str(_default_cases_path())
            if Path(path).exists():
                _db = CaseDB(load_records(path))
            elif config.CASES_URL:
                with urllib.request.urlopen(config.CASES_URL, timeout=30) as resp:
                    body = resp.read().decode("utf-8")
                records = [json.loads(line) for line in body.splitlines() if line.strip()]
                _db = CaseDB(records)
            else:
                raise FileNotFoundError(
                    "no cases.jsonl found: set CASES_PATH or CASES_URL"
                )
    return _db


def set_db(db: CaseDB | None) -> None:
    global _db
    _db = db
