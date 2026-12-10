"""Try chat mode (judged exam) locally: send one {"prompt": ...} message and print the answer.

How to run (in the Cloud IDE, needs Bedrock access; Memory only if MEMORY_ID is set):

    python -m tools.chat_local "Is 412 Dun. Rep. 3d 218 a real case?"
    python -m tools.chat_local --session s1-xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx "Remember: our deadline is 14 March."
    python -m tools.chat_local --session s2-xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx "When is our deadline?"

What it does: sets CASES_PATH (the --cases file, or $CASES) before the agent code is
imported, then runs brief_auditor.chat.stream exactly as the runtime would and prints the
streamed text. Without a Gateway URL in the environment the tools run in-process.

Why it exists: to check the chat agent's answers, tool choice and Memory recall in seconds,
before a deploy. The two-session Memory test on the deployed runtime is in
deploy/runtime-settings.md.
"""
from __future__ import annotations

import argparse
import asyncio
import os
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    """Command-line entry point: one chat turn, printed as it streams."""
    ap = argparse.ArgumentParser()
    ap.add_argument("prompt")
    ap.add_argument("--session", default="local-chat-session-000000000000000000")
    ap.add_argument("--cases", default=os.environ.get("CASES", ""))
    a = ap.parse_args()
    if a.cases:
        os.environ.setdefault("CASES_PATH", a.cases)
    sys.path.insert(0, str(ROOT / "app" / "agent"))
    from brief_auditor.chat import stream

    async def run():
        async for chunk in stream({"prompt": a.prompt}, types.SimpleNamespace(session_id=a.session)):
            print(chunk, end="", flush=True)
        print()
    asyncio.run(run())
    return 0


if __name__ == "__main__":
    sys.exit(main())
