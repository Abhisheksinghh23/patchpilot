"""patchpilot CLI.

  python -m patchpilot bench [--mode single|pipeline|both] [--limit N]
      Run the self-authored seeded-bug suite (devmode evidence only).

  python -m patchpilot fix --repo PATH --issue "..." [--executor local|docker]
      [--mode single|pipeline] [--rounds N]
      Repair a local repo. Docker executor is the only isolation boundary;
      `local` is devmode for trusted code only.

  python -m patchpilot fix-issue --repo PATH --github owner/repo#123
      Fetch the issue from GitHub, repair, print the patch. PRs are never
      opened without --open-pr AND --i-own-this-repo.
"""

from __future__ import annotations

import argparse
import json
import os
import sys

from . import benchmark, github_client, seedbugs
from .agent import repair
from .llm import get_provider, LLMError
from .sandbox import get_executor, SandboxError


def _load_repo(path: str) -> dict:
    files = {}
    for root, dirs, names in os.walk(path):
        dirs[:] = [d for d in dirs if d not in
                   (".git", "__pycache__", ".venv", "venv", "node_modules",
                    ".pytest_cache")]
        for n in names:
            if n.endswith((".pyc", ".pyo")):
                continue
            full = os.path.join(root, n)
            rel = os.path.relpath(full, path)
            try:
                with open(full, encoding="utf-8") as f:
                    files[rel] = f.read()
            except (UnicodeDecodeError, OSError):
                continue
    return files


def _apply_and_write(path: str, files: dict):
    for rel, content in files.items():
        dest = os.path.join(path, rel)
        os.makedirs(os.path.dirname(dest) or path, exist_ok=True)
        with open(dest, "w", encoding="utf-8") as f:
            f.write(content)


def cmd_bench(args):
    modes = ["single", "pipeline"] if args.mode == "both" else [args.mode]
    reports = []
    for mode in modes:
        print(f"=== mode: {mode} ===", file=sys.stderr)
        report = benchmark.run_suite(
            provider_name=args.provider, mode=mode, limit=args.limit,
            max_rounds=args.rounds,
            on_event=lambda m: print(m, file=sys.stderr))
        reports.append(report)
        out_json = f"benchmark-{mode}.json"
        out_md = f"benchmark-{mode}.md"
        benchmark.save(report, out_json, out_md)
        print(f"{mode}: {report['resolved']}/{report['total']} resolved "
              f"-> {out_json}, {out_md}", file=sys.stderr)
    return 0


def cmd_fix(args):
    files = _load_repo(args.repo)
    if not files:
        print("no files found in repo", file=sys.stderr)
        return 2
    issue = args.issue
    if args.github:
        owner_repo, num = args.github.split("#")
        owner, repo = owner_repo.split("/")
        gh_issue = github_client.fetch_issue(owner, repo, int(num))
        issue = f"{gh_issue['title']}\n\n{gh_issue['body']}"
        print(f"issue: {gh_issue['url']}", file=sys.stderr)
    provider = get_provider(args.provider)
    executor = get_executor(args.executor)
    if executor.name == "local" and not args.trusted:
        print("refusing: the local executor is NOT a security boundary. "
              "Pass --trusted only for code you authored/trust, or use "
              "--executor docker.", file=sys.stderr)
        return 2
    res = repair(files, issue, provider, mode=args.mode,
                 max_rounds=args.rounds, executor=executor,
                 on_event=lambda m: print(m, file=sys.stderr))
    print(json.dumps({
        "resolved": res.resolved, "reason": res.reason,
        "rounds_used": res.rounds_used, "llm": res.llm_log.totals(),
        "executor": res.executor,
    }, indent=2))
    if res.resolved:
        print("\n--- PATCH ---\n")
        print(res.patch)
        if args.apply:
            from . import repotools
            patched = repotools.apply_patch(files, res.patch)
            _apply_and_write(args.repo, patched)
            print("patch applied to working tree", file=sys.stderr)
    return 0 if res.resolved else 1


def main(argv=None):
    p = argparse.ArgumentParser(prog="patchpilot",
                                description="Measured repo bug-fixing agent")
    sub = p.add_subparsers(dest="cmd", required=True)

    b = sub.add_parser("bench", help="run the seeded-bug suite (devmode)")
    b.add_argument("--provider", default="pollinations")
    b.add_argument("--mode", default="pipeline",
                   choices=["single", "pipeline", "both"])
    b.add_argument("--limit", type=int, default=None)
    b.add_argument("--rounds", type=int, default=3)
    b.set_defaults(fn=cmd_bench)

    f = sub.add_parser("fix", help="repair a local repo")
    f.add_argument("--repo", required=True)
    f.add_argument("--issue", default="")
    f.add_argument("--github", default=None,
                   help="owner/repo#number - fetch the issue text")
    f.add_argument("--provider", default="pollinations")
    f.add_argument("--executor", default="local", choices=["local", "docker"])
    f.add_argument("--mode", default="pipeline", choices=["single", "pipeline"])
    f.add_argument("--rounds", type=int, default=3)
    f.add_argument("--trusted", action="store_true",
                   help="required with --executor local: I authored/trust this code")
    f.add_argument("--apply", action="store_true",
                   help="write the winning patch to the working tree")
    f.set_defaults(fn=cmd_fix)

    args = p.parse_args(argv)
    try:
        return args.fn(args)
    except (LLMError, SandboxError, github_client.GitHubError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
