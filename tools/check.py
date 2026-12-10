"""ONE command to run everything and see every result: python -m tools.check

What it prints, in order:
  PART 1  every unit test (pytest), one line each: PASS / FAIL / SKIP, and under a
          failed test the reason (the assertion lines and where it happened).
  PART 2  every rubric scenario (the 200+ hand-labelled citation cases), one line each:
          PASS / FAIL. Under a failed scenario: the input, what was expected, what the
          code reported, and every wrong fact. A known bug says "KNOWN BUG: <symptom>".
  PART 3  the summary: totals, the stage table (true / false positives), the bugs by
          severity, and one final RESULT line.

Options:
  --failed     hide the passing lines (show only failures and skips)
  --no-color   plain text (colors are used automatically in a terminal)

Exit code 0 only when every unit test and every rubric scenario passes.
A known bug still fails: it stays red until it is fixed.

Why it exists: plain pytest hides the passing tests and prints the failure details in a
block at the end. Here every case is listed with its result right under it.
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import sys
import textwrap
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class UI:
    """Tiny helper for colored, width-aware output (color only when it is useful)."""

    def __init__(self, color: bool):
        self.color = color
        self.width = max(80, shutil.get_terminal_size((110, 20)).columns)

    def paint(self, code: str, text: str) -> str:
        """Wrap text in an ANSI color code when color is on."""
        return f"\033[{code}m{text}\033[0m" if self.color else text

    def green(self, t): return self.paint("32", t)
    def red(self, t): return self.paint("31", t)
    def yellow(self, t): return self.paint("33", t)
    def dim(self, t): return self.paint("2", t)
    def bold(self, t): return self.paint("1", t)

    def clip(self, text: str, n: int) -> str:
        """Cut text to n characters, with an ellipsis."""
        return text if len(text) <= n else text[: max(0, n - 3)] + "..."

    def wrap(self, indent: int, label: str, text: str) -> str:
        """Wrap a labelled line so continuation lines line up under the text."""
        pad = " " * indent
        return textwrap.fill(label + text, width=self.width - 1, initial_indent=pad,
                             subsequent_indent=pad + " " * len(label), break_long_words=True)

    def banner(self, title: str) -> None:
        """Print a section banner."""
        print("\n" + self.bold("=" * min(self.width - 1, 100)))
        print(self.bold(title))
        print(self.bold("=" * min(self.width - 1, 100)))

    def tag(self, status: str) -> str:
        """The colored 5-character status word at the start of a result line."""
        word = {"PASS": self.green, "FAIL": self.red, "ERROR": self.red, "SKIP": self.yellow}[status]
        return word(f"{status:<5}")


# ------------------------------------------------------------------ part 1: unit tests
class UnitReporter:
    """A pytest plugin that prints one line per test, with the failure reason underneath.

    It also drops the rubric's per-scenario tests (tests/test_rubric.py::test_scenario[...]):
    PART 2 shows those scenarios in more detail.
    """

    def __init__(self, ui: UI, show_passes: bool):
        self.ui, self.show_passes = ui, show_passes
        self.counts: Counter = Counter()
        self.failed: list[str] = []
        self._file = None

    def pytest_collection_modifyitems(self, items):
        """Remove the rubric scenario tests: they are listed in PART 2."""
        items[:] = [i for i in items if not i.name.startswith("test_scenario[")]

    def pytest_collectreport(self, report):
        """Report a whole test file that was skipped or could not be imported.

        A file that needs an optional package (for example strands) skips itself while
        pytest is collecting, before any test runs, so it needs its own line here.
        """
        if report.passed:
            return
        status = "SKIP" if report.skipped else "ERROR"
        self.counts[status] += 1
        if status == "ERROR":
            self.failed.append(report.nodeid)
        print("\n" + self.ui.bold(report.nodeid))
        if status == "SKIP":
            reason = report.longrepr[2] if isinstance(report.longrepr, tuple) else str(report.longrepr)
            print(f"  {self.ui.tag(status)} (whole file)")
            print(self.ui.wrap(8, "why: ", reason.replace("Skipped: ", "")))
        else:
            print(f"  {self.ui.tag(status)} (could not import the file)")
            for line in str(getattr(report, "longreprtext", report.longrepr)).splitlines()[-6:]:
                print(self.ui.wrap(8, "", self.ui.red(line.strip())))

    def pytest_runtest_logreport(self, report):
        """Print the result of one test as soon as it finishes."""
        if report.when == "setup" and report.skipped:
            status = "SKIP"
        elif report.when == "setup" and report.failed:
            status = "ERROR"
        elif report.when == "call":
            status = {"passed": "PASS", "failed": "FAIL", "skipped": "SKIP"}[report.outcome]
        else:
            return
        self.counts[status] += 1
        name = report.nodeid.split("::", 1)
        if status in ("FAIL", "ERROR"):
            self.failed.append(report.nodeid)
        if status == "PASS" and not self.show_passes:
            return
        if name[0] != self._file:
            self._file = name[0]
            print("\n" + self.ui.bold(self._file))
        print(f"  {self.ui.tag(status)} {name[1] if len(name) > 1 else name[0]}")
        for line in self._details(report, status):
            print(line)

    def _details(self, report, status: str) -> list[str]:
        """The reason lines printed under a failed or skipped test."""
        ui = self.ui
        if status == "SKIP":
            reason = report.longrepr[2] if isinstance(report.longrepr, tuple) else str(report.longrepr)
            return [ui.wrap(8, "why: ", reason.replace("Skipped: ", ""))]
        text = getattr(report, "longreprtext", "") or ""
        lines = [re.sub(r"^E\s+", "", l) for l in text.splitlines() if re.match(r"E\s", l)]
        if not lines:
            lines = [l.strip() for l in text.splitlines() if l.strip()][-4:]
        crash = getattr(getattr(report, "longrepr", None), "reprcrash", None)
        out = []
        if crash:
            out.append(ui.red(f"        at {Path(crash.path).name}:{crash.lineno}"))
        out += [ui.wrap(8, "", ui.red(l)) for l in lines[:8]]
        if len(lines) > 8:
            out.append(ui.dim(f"        ... {len(lines) - 8} more lines (python -m pytest {report.nodeid})"))
        return out


def run_unit(ui: UI, show_passes: bool):
    """Run every pytest test in tests/ (except the rubric scenarios) and print each result."""
    import pytest
    ui.banner("PART 1  UNIT TESTS (pytest)")
    rep = UnitReporter(ui, show_passes)
    t0 = time.monotonic()
    rc = pytest.main(["-p", "no:terminal", "-p", "no:cacheprovider", str(ROOT / "tests")], plugins=[rep])
    elapsed = time.monotonic() - t0
    if rc in (2, 3, 4):  # interrupted, internal error or usage error: nothing reliable to count
        print(ui.red(f"\n  pytest did not finish normally (exit code {rc}); check for an import or collection error"))
    return rep, rc, elapsed


# ------------------------------------------------------------------ part 2: rubric
def expected_text(sc) -> str:
    """One line describing what the scenario expects."""
    if not sc.items:
        return "no items at all"
    parts = []
    for i in sc.items:
        bits = [f"{i.key} -> {i.record or 'no ruling (fabricated)'}"]
        if i.codes_include:
            bits.append("must have " + ", ".join(i.codes_include))
        if i.codes_exclude:
            bits.append("must NOT have " + ", ".join(i.codes_exclude))
        parts.append("; ".join(bits))
    return " | ".join(parts)


def run_rubric(ui: UI, show_passes: bool):
    """Run every rubric scenario and print each result, with the details under failures."""
    from tools.eval.rubric.__main__ import load_scenarios
    from tools.eval.rubric.engine import run_scenario
    from tools.eval.rubric.report import CATEGORY_NAMES, summarize

    ui.banner("PART 2  RUBRIC SCENARIOS (citation extraction, lookup, comparison)")
    t0 = time.monotonic()
    results = [run_scenario(s) for s in load_scenarios()]
    elapsed = time.monotonic() - t0
    room = ui.width - 8 - 46
    for cat in sorted({r.scenario.category for r in results}):
        rows = [r for r in results if r.scenario.category == cat]
        bad = sum(1 for r in rows if r.status not in ("pass", "gap_fixed"))
        head = f"{cat}  {CATEGORY_NAMES.get(cat, '')}  ({len(rows)} scenarios, {bad} failing)"
        print("\n" + ui.bold(head))
        for r in rows:
            sc = r.scenario
            ok = r.status in ("pass", "gap_fixed")
            if ok and not show_passes:
                continue
            note = ""
            if r.status == "gap_fixed":
                note = ui.yellow("  (bug is now fixed: remove its known_gap tag)")
            print(f"  {ui.tag('PASS' if ok else 'FAIL')} {sc.id:<44}{ui.clip(sc.description, max(20, room))}{note}")
            if ok:
                continue
            label = ui.red("KNOWN BUG: ") + (sc.known_gap or "") if sc.known_gap else ui.red("NEW FAILURE (not a known bug)")
            print(f"        {label}")
            print(ui.wrap(8, "input    : ", ui.clip(repr(sc.brief), 400)))
            print(ui.wrap(8, "expected : ", expected_text(sc)))
            print(ui.wrap(8, "reported : ", ", ".join(r.found_keys) or "(no items)"))
            for c in r.failures:
                print(ui.wrap(8, "wrong    : ", f"[{c.severity}] {c.detail}"))
            if r.error and not r.failures:
                print(ui.wrap(8, "error    : ", r.error))
    return results, summarize(results), elapsed


# ------------------------------------------------------------------ part 3: summary
def print_summary(ui: UI, unit, rubric, unit_s: float, rubric_s: float) -> int:
    """Print the totals and the final RESULT line. Returns the process exit code."""
    from tools.eval.rubric.report import render_text

    rep, rc, _ = unit
    results, sm, _ = rubric
    ui.banner("PART 3  SUMMARY")
    print(render_text(sm))

    u = rep.counts
    st = sm["status"]
    new = st.get("fail", 0) + st.get("error", 0)
    known = st.get("known_gap", 0)
    r_fail = new + known
    r_pass = st.get("pass", 0) + st.get("gap_fixed", 0)
    unit_bad = u["FAIL"] + u["ERROR"]
    print("\n" + ui.bold("-" * min(ui.width - 1, 100)))
    print(f"unit tests : {ui.green(str(u['PASS']) + ' passed')}, "
          f"{(ui.red if unit_bad else ui.green)(str(unit_bad) + ' failed')}, {u['SKIP']} skipped   ({unit_s:.1f}s)")
    print(f"rubric     : {ui.green(str(r_pass) + ' passed')}, "
          f"{(ui.red if r_fail else ui.green)(str(r_fail) + ' failed')}"
          f"  (new failures {new}, known bugs {known})   ({rubric_s:.1f}s)")
    if rep.failed:
        print(ui.red("failed unit tests: ") + ", ".join(rep.failed))
    ok = not unit_bad and not r_fail and rc in (0, 5)
    why = [f"{unit_bad} unit test(s) failing" if unit_bad else "",
           f"{new} new rubric failure(s)" if new else "",
           f"{known} known bug(s) still open (fix them and remove their known_gap tag)" if known else ""]
    print(ui.green("RESULT: ALL PASS") if ok else ui.red("RESULT: FAIL - " + "; ".join(w for w in why if w)))
    return 0 if ok else 1


def main(argv=None) -> int:
    """Run the unit tests, then the rubric, then print the summary."""
    ap = argparse.ArgumentParser(prog="python -m tools.check", description="Run all tests and the rubric.")
    ap.add_argument("--failed", action="store_true", help="show only failures and skips")
    ap.add_argument("--no-color", action="store_true")
    a = ap.parse_args(argv)
    os.chdir(ROOT)
    os.environ.setdefault("ALLOW_FILE_URLS", "1")  # local file:// briefs in tests and rubric
    for p in (str(ROOT), str(ROOT / "app" / "agent")):
        if p not in sys.path:
            sys.path.insert(0, p)
    ui = UI(color=sys.stdout.isatty() and not a.no_color and "NO_COLOR" not in os.environ)
    unit = run_unit(ui, show_passes=not a.failed)
    rubric = run_rubric(ui, show_passes=not a.failed)
    return print_summary(ui, unit, rubric, unit[2], rubric[2])


if __name__ == "__main__":
    sys.exit(main())
