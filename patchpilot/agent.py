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

from . import repotools, context, edits
from .llm import CallLog
from .sandbox import LocalExecutor

PROMPT_CHAR_CAP = 14500  # free anonymous tier rejects >16,000 chars (HTTP 413)
SOURCE_BUDGET = 9000     # focused source context per patch prompt

SYSTEM = (
    "You are a precise code-repair tool. Reply with edit blocks only, no "
    "prose, no explanation. Each block is exactly:\n"
    "path/to/file.py\n<<<<<<< SEARCH\n(exact existing lines, copied "
    "verbatim from the source shown, 2-8 lines, no line numbers)\n=======\n"
    "(the replacement lines)\n>>>>>>> REPLACE\n"
    "Fix the reported bug with the smallest correct change. SEARCH must "
    "match the file exactly, including indentation. Never modify test "
    "files. Keep the public API unchanged."
)

LOCATE_SYSTEM = (
    "You are a debugging tool. Given failing tests and a repository map, "
    "name the single source file most likely to contain the bug and quote "
    "the suspicious lines. Reply as plain text: first line `FILE: <path>`, "
    "then a short reason. Pick from the candidate files when they fit."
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


def _source_digest(files: dict, only: list = None, issue: str = "",
                   traceback: str = "", budget: int = SOURCE_BUDGET) -> str:
    return context.source_context(files, issue, traceback, only, budget)


def _extract_diff(text: str) -> str:
    """Strip markdown fences / prose around the model's patch text."""
    t = text.strip()
    if edits.looks_like_edits(t):
        return t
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


def _clip(text: str, n: int) -> str:
    return text if len(text) <= n else text[:n] + "\n...[clipped]"


def _ask_for_patch(provider, log, files, issue, test_run, history,
                   only=None, purpose="patch", tb_text=None):
    tb = tb_text or repotools.extract_traceback(test_run.output)
    issue_c = _clip(issue, 2500)
    tb = tb[-2200:]
    failing = ", ".join(test_run.failing[:6]) or "see output"
    tail = ""
    if history:
        tail = ("\n\nPrevious attempts that FAILED (do not repeat them):\n"
                + _clip("\n".join(history[-2:]), 2200))
    head = (f"Issue report:\n{issue_c}\n\n"
            f"Failing tests: {failing}\n\n"
            f"Test output excerpt:\n```\n{tb}\n```\n\n")
    foot = ("\n\nReply with edit blocks (path, <<<<<<< SEARCH, exact old "
            "lines, =======, new lines, >>>>>>> REPLACE) that fix the bug. "
            "Do not touch test files." + tail)
    budget = max(3000, min(SOURCE_BUDGET,
                           PROMPT_CHAR_CAP - len(head) - len(foot) - len(SYSTEM) - 200))
    src = _source_digest(files, only, issue, tb, budget)
    prompt = head + "Source files:\n" + src + foot
    resp = provider.complete(SYSTEM, prompt, purpose=purpose)
    log.add(purpose, resp)
    return _extract_diff(resp.content)


def _apply_model_patch(files: dict, text: str):
    """Edit blocks first; a unified diff is still accepted. Returns
    (patched_files, unified_diff_text)."""
    if edits.looks_like_edits(text):
        return edits.apply_edits(files, text)
    patched = repotools.apply_patch(files, text)
    return patched, text


def repair(files: dict, issue: str, provider, mode: str = "pipeline",
           max_rounds: int = 3, executor=None, run_tests=repotools.run_pytest,
           on_event=None, resume: dict = None, on_round=None,
           known_failing: list = None) -> RepairResult:
    """Attempt to repair `files` (a {relpath: content} snapshot).

    `issue` is the natural-language bug report. Returns a RepairResult with
    the winning patch and full call log. Never mutates `files`.

    `resume` may carry {"rounds_done": int, "history": [...], "log": [...]}
    from an interrupted attempt so long-running callers can checkpoint per
    round; `on_round(rounds_done, history, log_entries)` is called after
    each completed round to support that.

    `known_failing`: test ids already failing on the untouched tree for
    reasons unrelated to the issue (environment/version). They are never
    targets, and success is baseline-relative: every target test passes and
    no test that passed before now fails.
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

            known = set(known_failing or [])
            targets = [f for f in before.failing if f not in known]
            if not targets:
                result.reason = "only known-unrelated tests fail; nothing to repair"
                return result
            tb_text = None
            if known:
                # The full-suite output is dominated by unrelated failures;
                # re-run just the target tests for a clean traceback.
                tr = run_tests(executor, extra_args=targets)
                tb_text = repotools.extract_traceback(tr.output)

            history = []
            rounds_done = 0
            if resume:
                history = list(resume.get("history", []))
                rounds_done = int(resume.get("rounds_done", 0))
                for e in resume.get("log", []):
                    log.entries.append(e)
            source_files = [p for p in files
                            if not repotools.TEST_FILE_RE.search(p)]
            tb_for_rank = tb_text or repotools.extract_traceback(before.output, 1500)
            for rnd in range(rounds_done + 1, max_rounds + 1):
                result.rounds_used = rnd
                only = None
                if mode == "pipeline" and len(source_files) > 1:
                    emit(f"round {rnd}: locate stage")
                    cands = context.rank_files(files, issue, tb_for_rank, top=5)
                    cand_text = "\n".join(
                        f"- {p} ({files[p].count(chr(10)) + 1} lines)" for p in cands)
                    loc_prompt = (
                        f"Issue report:\n{_clip(issue, 2500)}\n\n"
                        f"Candidate files (ranked by match with the issue):\n{cand_text}\n\n"
                        f"Repository map:\n{context.repo_map(files, limit=60)}\n\n"
                        f"Test output excerpt:\n```\n{tb_for_rank[-1500:]}\n```"
                    )
                    resp = provider.complete(LOCATE_SYSTEM, loc_prompt[:PROMPT_CHAR_CAP],
                                             purpose="locate")
                    log.add("locate", resp)
                    for line in resp.content.splitlines():
                        if line.startswith("FILE:"):
                            cand = line[5:].strip().strip("`")
                            if cand in files:
                                only = [cand]
                            break
                    if not only and cands:
                        only = [cands[0]]
                        emit(f"round {rnd}: locate unusable; using top-ranked {cands[0]}")

                emit(f"round {rnd}: patch stage (mode={mode})")
                raw = _ask_for_patch(provider, log, files, issue, before, history,
                                     only=only, tb_text=tb_text)

                try:
                    patched, diff_text = _apply_model_patch(files, raw)
                    # Anti-cheat: never let the model edit tests.
                    if repotools.touches_tests(diff_text):
                        history.append(f"[round {rnd}] patch touched test files; rejected")
                        emit(f"round {rnd}: rejected (patch touches tests)")
                        if on_round:
                            on_round(rnd, history, log.entries)
                        continue
                except repotools.DiffError as e:
                    history.append(f"[round {rnd}] edit did not apply: {e}")
                    emit(f"round {rnd}: edit did not apply ({str(e)[:80]})")
                    if on_round:
                        on_round(rnd, history, log.entries)
                    continue

                # Validate: full suite on the patched copy, inside the executor.
                executor.materialize(patched)
                after = run_tests(executor)
                still = [t for t in targets if t in after.failing]
                regress = [t for t in after.failing
                           if t not in before.failing and t not in known]
                if not after.timed_out and not still and not regress and \
                        (after.passed or after.failing):
                    result.resolved = True
                    result.patch = diff_text
                    result.reason = ("all tests pass after patch" if after.passed else
                                     "target tests pass, no new failures vs baseline "
                                     f"({len(known)} known-unrelated failures unchanged)")
                    emit(f"round {rnd}: RESOLVED")
                    return result
                if after.passed:  # defensive; covered above
                    result.resolved, result.patch = True, diff_text
                    result.reason = "all tests pass after patch"
                    return result
                why = ("target tests still failing: " + ", ".join(still[:3])) if still \
                    else ("new failures: " + ", ".join(regress[:3]))
                history.append(
                    f"[round {rnd}] edit applied but {why}\n"
                    f"{repotools.extract_traceback(after.output, 900)}")
                emit(f"round {rnd}: edit applied, {why[:80]}")
                if on_round:
                    on_round(rnd, history, log.entries)

            result.reason = f"not resolved within {max_rounds} rounds"
            return result
    finally:
        result.llm_log = log
        result.wall_time_s = round(time.time() - t0, 1)
