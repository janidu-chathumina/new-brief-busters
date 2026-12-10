"""tools.stage runs each pipeline section alone on the real fixture brief (skipped without fixtures)."""
import os
import subprocess
import sys

import pytest

from conftest import ROOT

FIX = ROOT / "fixtures"


@pytest.mark.skipif(not (FIX / "cases.jsonl").is_file(), reason="fixtures not present")
def test_sections_run_alone_and_in_order():
    # A fresh process: conftest points CASES_PATH at the synthetic DB, the sections need the real one.
    env = {k: v for k, v in os.environ.items() if k != "CASES_PATH"}
    env.update(JUDGE_MODE="mock", OCR_MODE="off", LLM_PROVIDER="bedrock")
    outs = [subprocess.run([sys.executable, "-m", "tools.stage", s, "1", "--redo"], cwd=ROOT, env=env,
                           capture_output=True, text=True, check=True).stdout for s in ("read", "find", "judge")]
    # the committed golden set feeds find and judge directly
    outs += [subprocess.run([sys.executable, "-m", "tools.stage", s, "1", "--golden"], cwd=ROOT, env=env,
                            capture_output=True, text=True, check=True).stdout for s in ("find", "judge")]
    assert "pages 2" in outs[0] and "380 Dun. Rep. 3d 60" in outs[1] and "VERIFIED" in outs[2]
    assert "quotes differ from golden" in outs[3] and "VERIFIED" in outs[4]
