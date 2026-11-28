"""The repair agent: reproduce -> locate -> patch -> validate, with two modes.

Modes (this is the measured comparison, not marketing):
- "single": one prompt gets the failing tests, traceback and candidate source
  files and must return a unified diff.
- "pipeline": a locate stage first identifies the faulty file/region from the
  traceback and a repo map, then a patch stage works only on that region.

Anti-cheat: any model patch that touches a test file is rejected outright.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from . import repotools
from .llm import CallLog
from .sandbox import LocalExecutor

MAX_SOURCE_CHARS = 6000  # per file, keeps prompts small for free-tier models

SYSTEM = (
    "You are a precise code-repair tool. You reply with exactly one unified "
    "diff and nothing else: no prose, no markdown fences, no explanation. "
    "Fix the reported bug with the smallest correct change. Never modify, "
    "delete or add test files. Keep the public API unchanged."
)

LOCATE_SYSTEM = (
    "You are a debugging tool. Given failing tests and a repository map, "
    "name the single source file most likely to contain the bug and quote "
    "the suspicious lines. Reply as plain text: first line `FILE: <path>`, "
    "then a short reason."
)


@dataclass
class RepairResult:
    resolved: bool
    mode: str
    rounds_used: int
    patch: str = ""
    failing_before: list = field(default_factory=list)
    reason: str = ""
    llm_log: CallLog = field(default_factory=CallLog)
    wall_time_s: float = 0.0
    executor: str = ""


def _repo_map(files: dict) -> str:
    lines = []
    for path in sorted(files):
        n = files[path].count("\n") + 1
        lines.append(f"{path} ({n} lines)")
    return "\n".join(lines)


def _source_digest(files: dict, only: list = None) -> str:
    parts = []
    for path in sorted(files):
        if repotools.TEST_FILE_RE.search(path):
            continue
        if only and path not in only:
            continue
        content = files[path]
        if len(content) > MAX_SOURCE_CHARS:
            content = content[:MAX_SOURCE_CHARS] + "\n# ... [truncated]"
        parts.append(f"### {path}\n```python\n{content}\n```")
    return "\n\n".join(parts)


def _extract_diff(text: str) -> str:
    """Strip markdown fences / prose the model added despite instructions."""
    t = text.strip()
    if "```" in t:
        chunks = t.split("```")
        for i in range(1, len(chunks), 2):
            body = chunks[i]
            if body.startswith(("diff", "patch")):
                body = body.split("\n", 1)[1]
            if "---" in body:
                return body.strip()
    if "---" in t:
        return t[t.index("---"):].strip()
    return t


def _ask_for_patch(provider, log, files, issue, test_run, history,
                   only=None, purpose="patch"):
    tb = repotools.extract_traceback(test_run.output)
    prompt = (
        f"Issue report:\n{issue}\n\n"
        f"Failing tests: {', '.join(test_run.failing) or 'see output'}\n\n"
        f"Test output excerpt:\n```\n{tb}\n```\n\n"
        f"Source files:\n{_source_digest(files, only)}\n\n"
        "Reply with a unified diff (--- a/path, +++ b/path, @@ hunks) that "
        "fixes the bug. Do not touch test files."
    )
    if history:
        prompt += ("\n\nPrevious attempts that FAILED validation (do not "
                   "repeat them):\n" + "\n".join(history[-2:]))
    resp = provider.complete(SYSTEM, prompt, purpose=purpose)
    log.add(purpose, resp)
    return _extract_diff(resp.content)


def repair(files: dict, issue: str, provider, mode: str = "pipeline",
           max_rounds: int = 3, executor=None, run_tests=repotools.run_pytest,
           on_event=None, resume: dict = None, on_round=None) -> RepairResult:
    """Attempt to repair `files` (a {relpath: content} snapshot).

    `issue` is the natural-language bug report. Returns a RepairResult with
    the winning patch and full call log. Never mutates `files`.

    `resume` may carry {"rounds_done": int, "history": [...], "log": [...]}
    from an interrupted attempt so long-running callers can checkpoint per
    round; `on_round(rounds_done, history, log_entries)` is called after
    each completed round to support that.
    """
    """Attempt to repair `files` (a {relpath: content} snapshot).

    `issue` is the natural-language bug report. Returns a RepairResult with
    the winning patch and full call log. Never mutates `files`.
    """
    t0 = time.time()
    log = CallLog()
    executor = executor or LocalExecutor()
    own_executor = executor is None
    result = RepairResult(False, mode, 0, executor=executor.name)

    def emit(msg):
        if on_event:
            on_event(msg)

    try:
        with executor:
            # Stage 0: reproduce - the suite must actually fail first.
            emit("stage=reproduce: running test suite on unpatched code")
            executor.materialize(files)
            before = run_tests(executor)
            result.failing_before = before.failing
            if before.passed:
                result.reason = "tests already pass; nothing to reproduce"
                return result
            if not before.failing:
                result.reason = ("suite fails but no failing tests identified; "
                                 "reproduce output tail: " + before.output[-400:])
                return result

            history = []
            rounds_done = 0
            if resume:
                history = list(resume.get("history", []))
                rounds_done = int(resume.get("rounds_done", 0))
                for e in resume.get("log", []):
                    log.entries.append(e)
            source_files = [p for p in files
                            if not repotools.TEST_FILE_RE.search(p)]
            for rnd in range(rounds_done + 1, max_rounds + 1):
                result.rounds_used = rnd
                only = None
                # Locate stage only earns its call when there is something
                # to locate: with a single source module the location is
                # trivial and the stage is skipped (recorded in the log).
                if mode == "pipeline" and len(source_files) > 1:
                    emit(f"round {rnd}: locate stage")
                    loc_prompt = (
                        f"Issue report:\n{issue}\n\n"
                        f"Repository map:\n{_repo_map(files)}\n\n"
                        f"Test output excerpt:\n```\n"
                        f"{repotools.extract_traceback(before.output, 1500)}\n```"
                    )
                    resp = provider.complete(LOCATE_SYSTEM, loc_prompt,
                                             purpose="locate")
                    log.add("locate", resp)
                    for line in resp.content.splitlines():
                        if line.startswith("FILE:"):
                            cand = line[5:].strip().strip("`")
                            if cand in files:
                                only = [cand]
                            break
                    if not only:
                        emit("round {0}: locate gave no usable file; falling back to all sources".format(rnd))

                emit(f"round {rnd}: patch stage (mode={mode})")
                diff_text = _ask_for_patch(provider, log, files, issue,
                                           before, history, only=only)

                # Anti-cheat: never let the model edit tests.
                try:
                    if repotools.touches_tests(diff_text):
                        history.append(f"[round {rnd}] patch touched test files; rejected")
                        emit(f"round {rnd}: rejected (patch touches tests)")
                        if on_round:
                            on_round(rnd, history, log.entries)
                        continue
                    patched = repotools.apply_patch(files, diff_text)
                except repotools.DiffError as e:
                    history.append(f"[round {rnd}] diff did not apply: {e}")
                    emit(f"round {rnd}: diff did not apply ({e})")
                    if on_round:
                        on_round(rnd, history, log.entries)
                    continue

                # Validate: full suite on the patched copy, inside the executor.
                executor.materialize(patched)
                after = run_tests(executor)
                if after.passed:
                    result.resolved = True
                    result.patch = diff_text
                    result.reason = "all tests pass after patch"
                    emit(f"round {rnd}: RESOLVED")
                    return result
                history.append(
                    f"[round {rnd}] patch applied but tests still fail: "
                    f"{repotools.extract_traceback(after.output, 800)}")
                emit(f"round {rnd}: patch applied, tests still failing")
                if on_round:
                    on_round(rnd, history, log.entries)

            result.reason = f"not resolved within {max_rounds} rounds"
            return result
    finally:
        result.llm_log = log
        result.wall_time_s = round(time.time() - t0, 1)
