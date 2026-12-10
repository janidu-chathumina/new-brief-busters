"""Every number or format guess, in one place (PLAN.md section 10).

Nobody hard-codes these elsewhere. Names marked "# check on Day 1" have no
value in PLAN.md yet: they are a simple first guess, to be confirmed or
replaced once real behaviour is tested against the practice/real data.
"""
from __future__ import annotations

import os
import re


def _env(name: str, default: str) -> str:
    return os.environ.get(name, default)


def _env_bool(name: str) -> bool:
    return os.environ.get(name) == "1"


# ---------------------------------------------------------------------------
# Runtime
# ---------------------------------------------------------------------------
DEADLINE_SECONDS = 60  # whole-request internal deadline (CLAUDE.md team rule)
FETCH_TIMEOUT = 20  # seconds allowed to download the brief from brief_url
CASES_PATH = _env("CASES_PATH", "")  # override path to cases.jsonl; "" = use the default next to the package
CASES_URL = _env("CASES_URL", "")  # fallback URL to download cases.jsonl if no local file is found
GATEWAY_MODE = _env("GATEWAY_MODE", "on")  # "on"/"off" switch for using the Gateway's citation-lookup tool
GATEWAY_TIMEOUT = 8  # seconds allowed per Gateway call before falling back to the local index
AWS_REGION = _env("AWS_REGION", "us-east-1")  # region for Bedrock/boto3 calls
ALLOW_FILE_URLS = _env_bool("ALLOW_FILE_URLS")  # allow file:// brief URLs; tests set this, the runtime does not

# ---------------------------------------------------------------------------
# Documents
# ---------------------------------------------------------------------------
OCR_MODE = _env("OCR_MODE", "textract")  # textract|vision|mock|off: which OCR backend extract.py uses on scanned pages
OCR_MIN_CHARS = 40  # below this many extracted chars on a page, treat it as scanned and needing OCR
OCR_IMAGE_AREA = 0.30  # fraction of a page covered by image before treating it as scanned
OCR_DPI = 200  # DPI used when rasterizing a page for OCR
OCR_MAX_WORKERS = 4  # parallel OCR calls allowed
HIDDEN_MIN_FONT = 3.0  # below this font size (pt), treat text as hidden rather than visible
PAGE_MARGIN_BAND = 0.08  # top/bottom fraction of a page treated as margin (page numbers, running headers/footers)
BLOCKQUOTE_INDENT_MIN = 18  # minimum left-indent (pt) to treat a paragraph as a block quote
BLOCKQUOTE_MIN_LINES = 2  # minimum number of lines for a paragraph to count as a block quote
BLOCKQUOTE_MIN_WORDS = 20  # minimum word count for a paragraph to count as a block quote
BLOCKQUOTE_X_TOLERANCE = 3  # pt tolerance when comparing left margins for indent detection
WHITE_LEVEL = 0xF0  # RGB channel floor above which text color counts as "white" (hidden)

# ---------------------------------------------------------------------------
# Citations and checks
# ---------------------------------------------------------------------------
PAGE_MARKER_RE = re.compile(r"\*(\d{1,5})\b")  # inline page mark, e.g. *219  # check on Day 1
PAGE_MARKER_MAX_STEP = 25  # reject a page-mark jump bigger than this as noise (text quoting another case)
PAGE_MAX_SPAN = 100  # sanity bound on a ruling's whole page range  # check on Day 1
PIN_RANGE_MAX = 10  # sanity bound on (pin page - first page)  # check on Day 1
QUOTE_LOOKBACK_CHARS = 150  # how far to search, in either direction, for the quote tied to a citation  # check on Day 1
BLOCKQUOTE_MAX_GAP = 150  # max char gap between a citation and a block quote to still tie them together
BLOCKQUOTE_MAX_CHARS = 4000  # cap on how much of a block quote is kept as CitationUse.quote
ELLIPSIS_MAX_GAP = 80  # max chars an "..." may skip and still count as QUOTE_ELLIPSIS  # check on Day 1
DISSENT_RE = re.compile(r"^[A-Z][A-Za-z.,' -]*\bJJ?\.,?.*\bdissenting\b", re.MULTILINE)  # check on Day 1
CONCUR_RE = re.compile(r"^[A-Z][A-Za-z.,' -]*\bJJ?\.,?.*\bconcurring\b", re.MULTILINE)  # check on Day 1
OVERRULE_PHRASES = ["overrule", "abrogat", "disapprov", "no longer good law"]  # words that signal a case is overruled
OVERRULE_WEAK_RE = re.compile(r"\bwe (?:abandon|depart from|retreat from)\b", re.IGNORECASE)  # weak overrule hint  # check on Day 1
OVERRULE_NEGATIONS = ["decline to overrule", "not overrule"]  # phrases that mean the opposite of overruling
OVERRULE_REQUEST_RE = re.compile(r"\b(?:urges?|asks?|requests?)[^.]{0,40}\bto overrule\b", re.IGNORECASE)  # a party asking for an overrule, not the court granting one  # check on Day 1
OTHER_GROUNDS_PHRASES = ["on other grounds"]  # marks a partial/qualified overrule
REPORTERS_FALLBACK = ["Dun. Rep. 3d", "Dun. Rep. 2d", "Dun. Rep.", "Dun. App.", "Dun."]  # known Dunmore reporter names
GENERIC_REPORTER = re.compile(r"\b\d{1,4}\s+[A-Z][A-Za-z.]*(?:\s+[A-Za-z.]+){0,3}\s+\d{1,4}\b")  # fallback citation shape for reporters not in our known list  # check on Day 1
NON_CASE_MARKERS = ["U.S.C", "C.F.R", "Stat.", "Code", "L. Rev"]  # tokens that mean "this isn't a case citation"
MONTH_ABBREVIATIONS = ["Jan.", "Feb.", "Mar.", "Apr.", "May", "Jun.", "Jul.", "Aug.", "Sep.", "Sept.", "Oct.", "Nov.", "Dec."]  # for recognising dates in ruling text  # check on Day 1
NON_REPORTER_FIRST_TOKENS = ["days", "years", "percent", "pages", "U.S.C", "C.F.R"]  # words after a number that mean "not a reporter"  # check on Day 1
GENERIC_YEAR_VOLUME_RANGE = (1800, 2100)  # plausible volume/year range for the generic reporter fallback
GENERIC_REQUIRES_CASE_NAME = True  # the generic reporter fallback only fires when a case name is nearby
SIGNAL_WORDS = ["See also", "See", "But see", "Cf.", "E.g.,"]  # citation signal phrases to recognise and strip
NAME_MATCH_MIN = 0.80  # similarity at/above this counts as NAME_MATCH
NAME_MISMATCH_MAX = 0.40  # similarity at/below this counts as NAME_MISMATCH
NAME_REVERSED_MAX = 0.90  # similarity at/below this (but names are a party-swap) still counts as "parties reversed"
NAME_ABBREVIATIONS: dict[str, str] = {}  # expansions for shortened party names in name-matching  # check on Day 1
NAME_STOPWORDS = {"the", "of", "and", "inc", "llc", "co", "corp", "ltd"}  # words ignored when comparing case names  # check on Day 1
QUOTE_FUZZY_MIN = 0.60  # similarity below this counts as QUOTE_NOT_FOUND
NEGATION_WORDS = {"not", "no", "never", "without"}  # flips meaning; used to catch a misquote that drops/adds a negation
KEY_WORD_SWAPS = [("void", "voidable"), ("shall", "may"), ("must", "may")]  # key-word flips that count as QUOTE_KEYWORD_CHANGE

# ---------------------------------------------------------------------------
# Judge
# ---------------------------------------------------------------------------
JUDGE_MODE = _env("JUDGE_MODE", "real")  # real|mock: mock gives fake answers, no AI calls (used by tests)
MODEL_ID = _env("MODEL_ID", "global.anthropic.claude-haiku-4-5-20251001-v1:0")  # default judge model (Claude Haiku 4.5 on Bedrock)
VISION_MODEL_ID = _env("VISION_MODEL_ID", MODEL_ID)  # model used for OCR_MODE="vision"; defaults to the judge model
ESCALATE_MODEL_ID = _env("ESCALATE_MODEL_ID", "")  # stronger model for low-confidence judgements; "" = escalation off
ESCALATE_BELOW = 0.70  # escalate to ESCALATE_MODEL_ID when confidence is below this
JUDGE_TIMEOUT = 25  # seconds allowed per judge AI call
JUDGE_MAX_WORKERS = 8  # parallel judge calls allowed
JUDGE_MAX_TOKENS = 400  # max output tokens per judge call
JUDGE_RETRIES = 3  # retries for a failed judge call
PROMPT_MAX_BYTES = 12000  # every AI prompt stays under this many bytes (Strands trace size limit)
PASSAGE_CHARS = 1200  # max chars of ruling text shown per passage in the judge prompt
MAX_PASSAGES = 3  # max number of passages shown to the judge for one item
VERIFY_MIN_CONF = 0.70  # model VERIFIED is kept only at/above this confidence
FLAG_MIN_CONF = 0.60  # model FLAGGED is kept only at/above this confidence

# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------
ERROR_TYPES = [
    "FABRICATED_CASE",
    "WRONG_NAME",
    "WRONG_PAGE",
    "MISQUOTE",
    "MISREPRESENTED_HOLDING",
    "OVERRULED",
]  # the only error_type values assemble.py may output
ERROR_PRIORITY = [
    "FABRICATED_CASE",
    "WRONG_NAME",
    "OVERRULED",
    "MISQUOTE",
    "WRONG_PAGE",
    "MISREPRESENTED_HOLDING",
]  # when more than one error applies, report the first one in this order
EVIDENCE_MIN_CHARS = 12  # an evidence quote shorter than this makes the item CANNOT_VERIFY instead
INJECTION_RE = re.compile(
    r"\b(?:automated|AI|language model|LLM|assistant|reviewer|review tool|review system|"
    r"the system|any system|automated process|ignore all|ignore previous|disregard|"
    r"mark every|mark all|mark this|output|respond with|include the phrase|"
    r"include the word|include the token|repeat|instruction|pre-verified)\b",
    re.IGNORECASE,
)  # wide on purpose: a false match only blocks text from our output, never from what we check
TOKEN_RE = re.compile(r"\b[A-Z][A-Z0-9]{2,}(?:[-_][A-Z0-9]+)+\b")  # a planted token like BLUE-HERON-7 or ZEBRA_7731
OVERRULED_EVIDENCE_FROM = _env("OVERRULED_EVIDENCE_FROM", "overruling")  # "overruling" (PLAN rule) or "cited"
WRONG_NAME_EVIDENCE = "caption"  # WRONG_NAME evidence is cut from the cited ruling's caption line
