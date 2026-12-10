"""Tests for strip_invisible in app/agent/brief_auditor/textnorm.py.

strip_invisible removes characters that print nothing but sit inside the text layer of a
PDF (zero-width space, joiner, soft hyphen, word joiner, byte-order mark and friends).

Why these tests matter: a crafted or copy-pasted brief can hide a citation from the agent,
because "Du<U+200D>n. Rep." is not "Dun. Rep." to a regex. At the same time the helper must
never touch characters a reader can see or that other code handles on purpose (non-breaking
space, tab, line break, curly quotes, the section sign), or quotes would stop matching.
"""
import pytest

from brief_auditor.textnorm import strip_invisible


@pytest.mark.parametrize("ch", ["​", "‌", "‍", "‎", "‏", "⁠",
                                "­", "﻿", "�", "‪", "‮", "⁦", "⁩"])
def test_strip_invisible_removes_each_class(ch):
    """Each invisible character is removed from the middle of a word."""
    assert strip_invisible(f"Du{ch}n. Rep.") == "Dun. Rep."


def test_strip_invisible_removes_several_at_once():
    """Many invisible characters in one text are all removed in one pass."""
    assert strip_invisible("﻿29​0 Du‍n.­ Rep. 3d 15⁠") == "290 Dun. Rep. 3d 15"


def test_strip_invisible_leaves_visible_characters_alone():
    """Non-breaking space, tab, line break, curly quotes and the section sign stay."""
    s = "a b\tc\nd “quote” ‘x’ § 12-401 — e"
    assert strip_invisible(s) == s


def test_strip_invisible_empty_and_plain():
    """An empty string stays empty and plain text comes back unchanged."""
    assert strip_invisible("") == ""
    assert strip_invisible("290 Dun. Rep. 3d 15") == "290 Dun. Rep. 3d 15"
