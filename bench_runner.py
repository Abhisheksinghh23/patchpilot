"""Resumable benchmark driver.

Processes (mode, task) entries from a state file until the time budget is
spent, saving after every entry, so it can be driven in short chunks.

  python bench_runner.py --init            # create fresh state
  python bench_runner.py --budget 110      # work for ~110s, then save+exit
  python bench_runner.py --finalize        # write reports from state
"""

import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from patchpilot import seedbugs
from patchpilot.agent import repair
from patchpilot.benchmark import SUITE_LABEL, save
from patchpilot.llm import get_provider

STATE = "results/state.json"
MODES = ["pipeline", "single"]


def load_state():
    if os.path.exists(STATE):
        with open(STATE) as f:
            return json.load(f)
    return None


def save_state(st):
    tmp = STATE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(st, f, indent=2)
    os.replace(tmp, STATE)


def init():
    queue = [{"mode": m, "task": t["name"]} for m in MODES
             for t in seedbugs.TASKS]
    st = {"queue": queue, "done": {m: [] for m in MODES},
          "created": time.time()}
    save_state(st)
    print(f"initialized: {len(queue)} entries")


def work(budget):
    st = load_state()
    if not st:
        print("no state; run --init first")
        return 1
    provider = get_provider("pollinations")
    tasks = {t["name"]: t for t in seedbugs.TASKS}
    deadline = time.time() + budget
    while st["queue"]:
        entry = st["queue"][0]
        # Round-level checkpointing means a hard kill wastes nothing, so
        # only stop starting new entries when the budget is nearly spent.
        if time.time() + 5 > deadline:
            break
        t = tasks[entry["task"]]
        mode = entry["mode"]
        resume = st.get("inflight")
        print(f"running {mode}/{t['name']}"
              f"{' (resuming at round ' + str(resume['rounds_done'] + 1) + ')' if resume else ''} ...",
              flush=True)

        def checkpoint(rounds_done, history, log_entries):
            st["inflight"] = {"rounds_done": rounds_done,
                              "history": list(history),
                              "log": [dict(e) for e in log_entries]}
            save_state(st)

        res = repair(seedbugs.buggy_repo(t), t["issue"], provider,
                     mode=mode, max_rounds=3, resume=resume,
                     on_round=checkpoint,
                     on_event=lambda m: print("  " + m, flush=True))
        st["done"][mode].append({
            "task": t["name"], "mode": mode, "resolved": res.resolved,
            "rounds_used": res.rounds_used, "reason": res.reason,
            "wall_time_s": res.wall_time_s, "llm": res.llm_log.totals(),
            "patch": res.patch if res.resolved else "",
        })
        st["queue"].pop(0)
        st.pop("inflight", None)
        save_state(st)
        print(f"  -> resolved={res.resolved} rounds={res.rounds_used} "
              f"({len(st['queue'])} left)", flush=True)
    print(f"done chunk; queue={len(st['queue'])}")
    return 0


def finalize():
    st = load_state()
    for mode in MODES:
        outcomes = st["done"][mode]
        if not outcomes:
            continue
        resolved = sum(1 for o in outcomes if o["resolved"])
        report = {
            "suite": SUITE_LABEL,
            "provider": "pollinations",
            "model_reported_by_provider": "openai-fast",
            "mode": mode,
            "total": len(outcomes),
            "resolved": resolved,
            "resolve_rate": round(resolved / len(outcomes), 3),
            "outcomes": outcomes,
            "caveats": [
                "Small fixed hand-written suite; not SWE-bench, no leaderboard meaning.",
                "Executed in local devmode (tempdir + rlimits), NOT a security boundary.",
                "Free best-effort model route (Pollinations anonymous, 1 reply/45s/IP); results vary run to run.",
            ],
            "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        }
        save(report, f"results/benchmark-{mode}.json", f"results/benchmark-{mode}.md")
        print(f"{mode}: {resolved}/{len(outcomes)} resolved")
    return 0


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--init", action="store_true")
    p.add_argument("--finalize", action="store_true")
    p.add_argument("--budget", type=int, default=110)
    a = p.parse_args()
    if a.init:
        sys.exit(init())
    if a.finalize:
        sys.exit(finalize())
    sys.exit(work(a.budget))
