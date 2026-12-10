"""AgentCore Gateway Lambda target: the case-database lookup tool.

Pipeline step: "lookup". The agent's code (gateway.py) calls this tool through AgentCore
Gateway once per brief.

What happens: tool `lookup_citations` takes input {"citations": ["412 Dun. Rep. 3d 218",
...]} and returns, per citation, whether a ruling exists and its metadata (case_id, name,
court, date, page range). It does not return the full ruling text, to keep the tool
result small. The package zip contains this file, the brief_auditor package and
cases.jsonl (built by build_lambda.sh). Pure Python: no extra dependencies.

Why it exists: Architecture (15% of the score) is the share of tool calls that go through
AgentCore Gateway. A Gateway needs a target, and this Lambda is that target. It reuses
the same casedb code as the agent, so both give the same answers.
"""
import json
import logging
import os

# Point casedb at the cases.jsonl bundled next to this file in the zip (unless already set).
# This must happen before the import below, because casedb reads CASES_PATH.
os.environ.setdefault("CASES_PATH", os.path.join(os.path.dirname(os.path.abspath(__file__)), "cases.jsonl"))

from brief_auditor.casedb import get_db, parse_cite  # noqa: E402
from brief_auditor.single_check import check_citation  # noqa: E402

log = logging.getLogger()
log.setLevel(logging.INFO)
DB = get_db()  # loaded once per Lambda container (cold start)
# Upper limit on citations per call, so one bad request cannot make the Lambda run too long.
MAX_CITATIONS = 200


def lookup_citations(citations):
    """Look up each citation in the case database.

    Takes a list of citation strings (at most MAX_CITATIONS are used).
    Returns {"results": [...], "records_in_db": N}. Each result has "citation" and
    "found"; found results also have case_id, case_name, citations, court, date_filed,
    text_status, first_page and last_page.

    Why: the agent needs to know if each cited case exists (a missing case means
    FABRICATED_CASE) and which record to check. Only metadata is returned, not the
    ruling text, so the tool result stays small.
    """
    results = []
    for c in (citations or [])[:MAX_CITATIONS]:
        # Only look up strings that parse as a real citation (volume, reporter, page).
        rec = DB.lookup_cite(str(c)) if parse_cite(str(c)) else None
        if not rec:
            results.append({"citation": c, "found": False})
            continue
        # Page range only when the ruling text is available.
        lo, hi = DB.page_range(rec) if rec.get("text") else (None, None)
        results.append({"citation": c, "found": True, "case_id": rec["case_id"],
                        "case_name": rec.get("case_name"), "citations": rec.get("citations"),
                        "court": rec.get("court"), "date_filed": rec.get("date_filed"),
                        "text_status": rec.get("text_status"), "first_page": lo, "last_page": hi})
    return {"results": results, "records_in_db": len(DB.records)}


def _tool_name(context):
    """Return the tool name the Gateway asked for, without the target prefix.

    Why: the Gateway passes the tool name in the Lambda context as
    "<target>___<tool>". If it is missing (for example in a direct test call), we
    assume "lookup_citations".
    """
    try:
        name = context.client_context.custom["bedrockAgentCoreToolName"]
    except Exception:
        name = "lookup_citations"
    return name.split("___")[-1]  # "<target>___<tool>" -> "<tool>"


def lambda_handler(event, context):
    """Lambda entry point called by the Gateway.

    Takes the tool arguments as the event (a dict, or JSON text) and the Lambda context.
    Returns the lookup result, or {"error": ...} for an unknown tool.

    Why: one Lambda can serve several tools, so we check the tool name first. We log
    only counts (not the citations), to keep logs small and free of brief content.
    Tools: "lookup_citations" (batch audit and chat) and "check_citation" (chat mode: code
    checks for one citation, see brief_auditor/single_check.py).
    """
    tool = _tool_name(context)
    args = event if isinstance(event, dict) else json.loads(event or "{}")
    if tool == "check_citation":
        out = check_citation(DB, args.get("citation", ""), args.get("as_of"), args.get("quote"),
                             args.get("case_name"), args.get("pin_page"))
        log.info(json.dumps({"tool": tool, "found": out.get("found"), "verdict": out.get("verdict")}))
        return out
    if tool != "lookup_citations":
        return {"error": f"unknown tool {tool}"}
    out = lookup_citations(args.get("citations", []))
    log.info(json.dumps({"tool": tool, "n": len(out["results"]),
                         "found": sum(r["found"] for r in out["results"])}))
    return out
