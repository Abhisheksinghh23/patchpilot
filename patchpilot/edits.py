"""Search/replace edit blocks: the patch format the model is asked for.

Why not unified diffs: a free model cannot reliably reproduce exact context
lines and line numbers for code it has seen once (measured on the real Flask
instance: 3 of 3 diffs failed to apply). An edit block only needs the model
to copy a few lines it can see; matching is exact first, then tolerant of
indentation/whitespace drift, and a failed match returns the closest real
lines so the next round can copy them. The result is converted to an
ordinary unified diff for display, anti-cheat checks and reporting.
"""

from __future__ import annotations

import difflib
import re

from .repotools import DiffError

OPEN = re.compile(r"^<{5,9}\s*SEARCH\s*$")
MID = re.compile(r"^={5,9}\s*$")
CLOSE = re.compile(r"^>{5,9}\s*REPLACE\s*$")


def looks_like_edits(text: str) -> bool:
    return any(OPEN.match(l.strip()) for l in text.splitlines())


def safe_path(path: str) -> str:
    """Only plain repo-relative paths: no absolute paths, drive letters,
    backslashes, '..', empty or '.' segments (one leading './' is allowed).
    Anything else is rejected, never rewritten into something that passes."""
    p = path
    if p.startswith("./"):
        p = p[2:]
    if (not p or p.startswith("/") or "\\" in p or "\0" in p
            or re.match(r"^[A-Za-z]:", p)):
        raise DiffError(f"unsafe path in edit block: {path!r}")
    for seg in p.split("/"):
        if seg in ("", ".", "..") or seg.startswith("~"):
            raise DiffError(f"unsafe path in edit block: {path!r}")
    return p


def parse_edits(text: str) -> list:
    """Return [(path, search, replace)]. Path is the last plausible path
    line before each SEARCH marker (fences and decoration stripped)."""
    lines = text.splitlines()
    edits = []
    i, n = 0, len(lines)
    last_path = None
    while i < n:
        s = lines[i].strip()
        if OPEN.match(s):
            search, repl = [], []
            i += 1
            while i < n and not MID.match(lines[i].strip()):
                search.append(lines[i])
                i += 1
            i += 1
            while i < n and not CLOSE.match(lines[i].strip()):
                repl.append(lines[i])
                i += 1
            i += 1
            if last_path is None:
                raise DiffError("edit block has no file path line before SEARCH")
            edits.append((safe_path(last_path), "\n".join(search), "\n".join(repl)))
            continue
        m = re.search(r"([A-Za-z0-9_./\\-]+\.[A-Za-z0-9]+)[`*:\s]*$", s)
        if m and not s.startswith("```") and "SEARCH" not in s and "REPLACE" not in s:
            last_path = m.group(1)
        i += 1
    if not edits:
        raise DiffError("no SEARCH/REPLACE edit blocks found in model output")
    # free models often repeat a block verbatim: keep the first of each
    seen, uniq = set(), []
    for e in edits:
        if e not in seen:
            seen.add(e)
            uniq.append(e)
    return uniq


def _resolve_path(path: str, files: dict) -> str:
    if path in files:
        return path
    hits = [p for p in files if p.endswith("/" + path) or path.endswith("/" + p)]
    if len(hits) == 1:
        return hits[0]
    base = path.rsplit("/", 1)[-1]
    hits = [p for p in files if p.rsplit("/", 1)[-1] == base]
    if len(hits) == 1:
        return hits[0]
    raise DiffError(f"edit references unknown file {path!r}")


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip())


def _find_loose(old_lines: list, search_lines: list):
    """Match ignoring per-line leading/trailing whitespace. Returns
    (start_index, indent_delta) or None."""
    ss = [l.strip() for l in search_lines]
    if not any(ss):
        return None
    # drop blank edges so stray blank lines do not block a match
    a, b = 0, len(ss)
    while a < b and not ss[a]:
        a += 1
    while b > a and not ss[b - 1]:
        b -= 1
    ss = ss[a:b]
    k = len(ss)
    hits = []
    for idx in range(len(old_lines) - k + 1):
        if all(old_lines[idx + j].strip() == ss[j] for j in range(k)):
            hits.append(idx)
    if len(hits) != 1:
        return None
    idx = hits[0]
    first_search = search_lines[a]
    delta = _indent(old_lines[idx]) - _indent(first_search)
    return idx, k, delta


def closest_region(old_lines: list, search_lines: list, context: int = 2) -> str:
    """Real file lines that best resemble the failed SEARCH text."""
    k = max(1, len(search_lines))
    target = [l.strip() for l in search_lines]
    best, best_i = 0.0, 0
    for i in range(0, max(1, len(old_lines) - k + 1)):
        window = [l.strip() for l in old_lines[i:i + k]]
        r = difflib.SequenceMatcher(None, "\n".join(target), "\n".join(window)).quick_ratio()
        if r > best:
            best, best_i = r, i
    lo = max(0, best_i - context)
    hi = min(len(old_lines), best_i + k + context)
    shown = old_lines[lo:hi][:40]
    return "\n".join(shown)


def _already_applied(content: str, repl: str) -> bool:
    norm = [l.strip() for l in content.split("\n")]
    want = [l.strip() for l in repl.split("\n")]
    while want and not want[0]:
        want.pop(0)
    while want and not want[-1]:
        want.pop()
    if not want:
        return False
    k = len(want)
    return any(norm[i:i + k] == want for i in range(len(norm) - k + 1))


def _redundant_before(content: str, h: int, search: str, repl: str) -> bool:
    """True when the lines this block would add already sit immediately
    above the match (a repeated insertion by the model). Narrow on purpose:
    only an exact adjacent repeat is skipped."""
    sset = {l.strip() for l in search.split("\n")}
    added = [l.strip() for l in repl.split("\n") if l.strip() and l.strip() not in sset]
    if not added or len(added) < 2 and len(added[0]) < 12:
        return False
    above = [l.strip() for l in content[:h].split("\n") if l.strip()]
    return len(above) >= len(added) and above[-len(added):] == added


def apply_edits(files: dict, text: str):
    """Apply edit blocks. Returns (new_files, unified_diff_text).
    Never mutates `files`. Raises DiffError with a copy-able hint."""
    edits = parse_edits(text)
    new = dict(files)
    for path, search, repl in edits:
        if search.strip() == "":
            # empty SEARCH: create a file (or append when it exists)
            if path in new:
                new[path] = new[path].rstrip("\n") + "\n" + repl + "\n"
            else:
                new[path] = repl + ("\n" if not repl.endswith("\n") else "")
            continue
        real = _resolve_path(path, new)
        content = new[real]
        hits = [m.start() for m in re.finditer(re.escape(search), content)
                if m.start() == 0 or content[m.start() - 1] == "\n"]
        if len(hits) == 1:
            h = hits[0]
            if _redundant_before(content, h, search, repl):
                continue
            new[real] = content[:h] + repl + content[h + len(search):]
            continue
        if len(hits) > 1:
            raise DiffError(
                f"SEARCH text in {real} matches {len(hits)} places; "
                "include more surrounding lines so it matches exactly once")
        old_lines = content.split("\n")
        found = _find_loose(old_lines, search.split("\n"))
        if found is None and repl.strip() and _already_applied(content, repl):
            continue  # an earlier block already made this change
        if found is None:
            hint = closest_region(old_lines, search.split("\n"))
            raise DiffError(
                f"SEARCH text not found in {real}. The closest real lines are:\n"
                f"{hint}\nCopy SEARCH lines exactly from the file.")
        idx, k, delta = found
        repl_lines = repl.split("\n")
        if delta:
            repl_lines = [(" " * delta + l if delta > 0 and l.strip() else
                           (l[-delta:] if delta < 0 and l[:-delta].strip() == "" else l))
                          for l in repl_lines]
        new[real] = "\n".join(old_lines[:idx] + repl_lines + old_lines[idx + k:])
    return new, make_diff(files, new)


def make_diff(old: dict, new: dict) -> str:
    out = []
    for path in sorted(set(old) | set(new)):
        a, b = old.get(path), new.get(path)
        if a == b:
            continue
        al = (a or "").splitlines(keepends=True)
        bl = (b or "").splitlines(keepends=True)
        out.extend(difflib.unified_diff(
            al, bl, "a/" + path if a is not None else "/dev/null",
            "b/" + path if b is not None else "/dev/null"))
        if out and not out[-1].endswith("\n"):
            out[-1] += "\n"
    return "".join(out)
