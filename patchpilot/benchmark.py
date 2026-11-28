"""Benchmark runner for the seeded-bug suite.

Produces a JSON + Markdown report. Labels are deliberately precise:
this is a small fixed hand-written suite, run in devmode (local executor,
NOT a security boundary), with a free best-effort model. It must never be
described as a SWE-bench result or a leaderboard number.
"""

from __future__ import annotations

import json
import time

from . import seedbugs
from .agent import repair
from .llm import get_provider

SUITE_LABEL = ("seeded-bug devmode suite (15 self-authored tasks: 12 "
               "single-module, 3 multi-module; fixed sample)")


def run_suite(provider_name="pollinations", mode="pipeline", limit=None,
              max_rounds=3, on_event=None, tasks=None):
    provider = get_provider(provider_name)
    tasks = tasks if tasks is not None else seedbugs.TASKS[:limit]
    outcomes = []
    for t in tasks:
        def emit(msg, _t=t):
            if on_event:
                on_event(f"[{_t['name']}] {msg}")
        files = seedbugs.buggy_repo(t)
        res = repair(files, t["issue"], provider, mode=mode,
                     max_rounds=max_rounds, on_event=emit)
        outcomes.append({
            "task": t["name"],
            "mode": mode,
            "resolved": res.resolved,
            "rounds_used": res.rounds_used,
            "reason": res.reason,
            "wall_time_s": res.wall_time_s,
            "llm": res.llm_log.totals(),
            "patch": res.patch if res.resolved else "",
        })
    resolved = sum(1 for o in outcomes if o["resolved"])
    return {
        "suite": SUITE_LABEL,
        "provider": provider_name,
        "model_reported_by_provider": getattr(provider, "model", "unknown"),
        "mode": mode,
        "total": len(outcomes),
        "resolved": resolved,
        "resolve_rate": round(resolved / len(outcomes), 3) if outcomes else 0,
        "outcomes": outcomes,
        "caveats": [
            "Small fixed hand-written suite; not SWE-bench, no leaderboard meaning.",
            "Executed in local devmode (tempdir + rlimits), NOT a security boundary.",
            "Free best-effort model route; results vary run to run.",
        ],
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }


def to_markdown(report: dict) -> str:
    lines = [
        f"# patchpilot benchmark report",
        "",
        f"- Suite: {report['suite']}",
        f"- Provider: {report['provider']} "
        f"(model label reported by provider: `{report['model_reported_by_provider']}`)",
        f"- Mode: {report['mode']}",
        f"- Result: **{report['resolved']}/{report['total']} resolved** "
        f"({report['resolve_rate'] * 100:.0f}%)",
        f"- Generated: {report['generated_at']}",
        "",
        "| Task | Resolved | Rounds | LLM calls | Wall (s) | Notes |",
        "|---|---|---|---|---|---|",
    ]
    for o in report["outcomes"]:
        lines.append(
            f"| {o['task']} | {'yes' if o['resolved'] else 'no'} | "
            f"{o['rounds_used']} | {o['llm']['calls']} | {o['wall_time_s']} | "
            f"{o['reason'][:60]} |")
    lines += ["", "## Caveats", ""]
    lines += [f"- {c}" for c in report["caveats"]]
    return "\n".join(lines) + "\n"


def save(report: dict, json_path: str, md_path: str):
    with open(json_path, "w") as f:
        json.dump(report, f, indent=2)
    with open(md_path, "w") as f:
        f.write(to_markdown(report))
