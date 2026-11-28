"""Repo utilities: unified-diff parsing/applying, pytest runs, failure info.

The diff applier is pure stdlib so the tool works on a fresh Windows or
Linux machine without git or patch(1).
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field


class DiffError(Exception):
    pass


@dataclass
class Hunk:
    old_start: int
    old_count: int
    new_start: int
    new_count: int
    lines: list  # list of (tag, text) with tag in {" ", "-", "+", "\\"}


@dataclass
class FilePatch:
    old_path: str  # None means new file
    new_path: str  # None means deleted file
    hunks: list = field(default_factory=list)


def _strip_prefix(p: str) -> str:
    p = p.strip()
    if p in ("/dev/null",):
        return p
    # drop a/ b/ prefixes and possible timestamps after a tab
    p = p.split("\t")[0]
    for pre in ("a/", "b/"):
        if p.startswith(pre):
            return p[len(pre):]
    return p


def parse_unified_diff(text: str) -> list:
    """Parse a unified diff into FilePatch objects. Tolerates leading prose
    before the first '---' header, but nothing else."""
    lines = text.splitlines()
    patches = []
    i = 0
    n = len(lines)
    while i < n:
        if lines[i].startswith("--- "):
            old_path = _strip_prefix(lines[i][4:])
            if i + 1 >= n or not lines[i + 1].startswith("+++ "):
                raise DiffError(f"expected +++ after --- at line {i + 1}")
            new_path = _strip_prefix(lines[i + 1][4:])
            fp = FilePatch(None if old_path == "/dev/null" else old_path,
                           None if new_path == "/dev/null" else new_path)
            i += 2
            while i < n and lines[i].startswith("@@"):
                m = re.match(r"@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", lines[i])
                if not m:
                    raise DiffError(f"bad hunk header: {lines[i]!r}")
                h = Hunk(int(m.group(1)), int(m.group(2) or 1),
                         int(m.group(3)), int(m.group(4) or 1), [])
                i += 1
                while i < n and lines[i] and lines[i][0] in (" ", "-", "+", "\\"):
                    h.lines.append((lines[i][0], lines[i][1:]))
                    i += 1
                fp.hunks.append(h)
            patches.append(fp)
        else:
            i += 1
    if not patches:
        raise DiffError("no unified diff found in model output")
    return patches


def _apply_hunk(old_lines: list, hunk: Hunk) -> list:
    """Apply one hunk, locating it by context near the stated position."""
    want = [t for tag, t in hunk.lines if tag in (" ", "-")]
    if not want:
        # pure addition hunk
        pos = max(0, min(hunk.old_start, len(old_lines)))
        add = [t for tag, t in hunk.lines if tag == "+"]
        return old_lines[:pos] + add + old_lines[pos:]

    def matches_at(idx):
        return old_lines[idx:idx + len(want)] == want

    candidates = []
    stated = hunk.old_start - 1
    for dist in range(0, len(old_lines) + 1):
        for idx in {stated - dist, stated + dist}:
            if 0 <= idx <= len(old_lines) - len(want) and matches_at(idx):
                candidates.append(idx)
        if candidates:
            break
    if not candidates:
        raise DiffError(
            f"hunk at old line {hunk.old_start} does not match file content")
    idx = candidates[0]
    out = old_lines[:idx]
    for tag, t in hunk.lines:
        if tag == " " or tag == "\\":
            if tag == " ":
                out.append(t)
        elif tag == "-":
            pass
        elif tag == "+":
            out.append(t)
    out.extend(old_lines[idx + len(want):])
    return out


def apply_patch(files: dict, diff_text: str) -> dict:
    """Apply a unified diff to {relpath: content}; return a new dict."""
    patches = parse_unified_diff(diff_text)
    files = dict(files)
    for fp in patches:
        if fp.old_path is None:
            # new file
            content_lines = []
            for h in fp.hunks:
                for tag, t in h.lines:
                    if tag == "+":
                        content_lines.append(t)
            files[fp.new_path] = "\n".join(content_lines) + "\n"
            continue
        if fp.old_path not in files:
            raise DiffError(f"patch references missing file {fp.old_path!r}")
        old = files[fp.old_path].splitlines()
        for h in fp.hunks:
            old = _apply_hunk(old, h)
        if fp.new_path is None:
            del files[fp.old_path]
        else:
            files[fp.new_path] = "\n".join(old) + "\n"
            if fp.new_path != fp.old_path:
                del files[fp.old_path]
    return files


def patched_paths(diff_text: str) -> list:
    return [p.new_path or p.old_path for p in parse_unified_diff(diff_text)]


TEST_FILE_RE = re.compile(r"(^|/)(test_[^/]*|[^/]*_test|conftest)\.py$|(^|/)tests?/")


def touches_tests(diff_text: str) -> bool:
    """Anti-cheat: a repair must not modify or add test files."""
    return any(TEST_FILE_RE.search(p.replace(os.sep, "/"))
               for p in patched_paths(diff_text))


@dataclass
class TestRun:
    exit_code: int
    output: str
    timed_out: bool
    failing: list  # failing test node ids, best-effort parse

    @property
    def passed(self):
        return self.exit_code == 0 and not self.timed_out


def parse_failures(output: str) -> list:
    failing = []
    for m in re.finditer(r"^FAILED (\S+)", output, re.M):
        failing.append(m.group(1))
    if not failing:
        for m in re.finditer(r"^(\S+\.py::\S+) .*FAIL", output, re.M):
            failing.append(m.group(1))
    return failing


def run_pytest(executor, extra_args=None, timeout=120, python_cmd=None) -> TestRun:
    # Default to the interpreter running patchpilot so the local executor
    # finds pytest regardless of PATH; the Docker runner image passes
    # python_cmd="python" (its own interpreter).
    import sys
    python_cmd = python_cmd or getattr(executor, "python_cmd", None)
    args = [python_cmd or sys.executable, "-m", "pytest", "-q",
            "--no-header", "-p", "no:cacheprovider"]
    args += extra_args or []
    res = executor.run(args, timeout=timeout)
    output = (res.stdout + "\n" + res.stderr).strip()
    return TestRun(res.exit_code, output[-6000:], res.timed_out,
                   parse_failures(output))


def extract_traceback(test_output: str, max_chars: int = 2500) -> str:
    """Pull the most useful slice of a failing pytest output for the model."""
    out = test_output
    m = re.search(r"=+ FAILURES =+(.*?)(=+ (?:short test summary|warnings|ERRORS)|\Z)",
                  out, re.S)
    if m:
        return m.group(1).strip()[-max_chars:]
    return out.strip()[-max_chars:]
