"""Seeded-bug suite, single mode (v5.1) (the mode the live browser demo uses), run on
a GitHub Actions runner. Prints one JSON line per task and a SEEDBENCH-DONE
summary. Devmode local executor (tempdir + rlimits), not a security boundary.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from patchpilot import seedbugs
from patchpilot.agent import repair
from patchpilot.llm import get_provider

mode = os.environ.get("MODE", "single")
p = get_provider("pollinations")
out = []
for t in seedbugs.TASKS:
    r = repair(seedbugs.buggy_repo(t), t["issue"], p, mode=mode, max_rounds=3)
    tot = r.llm_log.totals()
    o = {"task": t["name"], "resolved": r.resolved, "rounds": r.rounds_used,
         "calls": tot["calls"], "prompt_tokens": tot["prompt_tokens"],
         "wall_s": r.wall_time_s, "reason": r.reason[:80]}
    out.append(o)
    print("SEEDBENCH " + json.dumps(o), flush=True)
print("SEEDBENCH-DONE " + json.dumps({
    "mode": mode, "resolved": sum(x["resolved"] for x in out), "total": len(out),
    "agent": "v5 edit blocks"}), flush=True)
