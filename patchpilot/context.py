"""Focused source context that fits a small free-model prompt.

The anonymous free tier rejects prompts over ~16,000 characters. Cutting
each file at its first N characters (the earlier design) hid the code that
mattered on real repos. Instead: rank files by how well their definitions
match identifiers in the issue/traceback, then show whole files if they fit,
otherwise an outline plus windows around the matching definitions and the
traceback lines.
"""

from __future__ import annotations

import re

from . import repotools

STOP = set("""that this with from when should would could there their about which
after before into have been will what then than they them these those only also
does not none true false self return error raise value values test tests issue
using used make like each more some such other where while without within
needs need want expected actual currently instead because name names class
function method object python code file files line lines same case cases""".split())

DEF_RE = re.compile(r"^(\s*)(?:async\s+)?(def|class)\s+([A-Za-z_]\w*)")


def identifiers(*texts: str) -> dict:
    """{identifier: weight}. Code-looking tokens (CamelCase, snake_case,
    dotted tails) weigh more than plain words."""
    w = {}
    for t in texts:
        for tok in re.findall(r"[A-Za-z_][A-Za-z0-9_]{2,}", t or ""):
            low = tok.lower()
            if low in STOP:
                continue
            codey = ("_" in tok) or (tok != tok.lower() and tok != tok.capitalize()) \
                or (tok[0].isupper() and len(tok) > 3)
            w[tok] = w.get(tok, 0) + (3 if codey else 1)
    return w


def definitions(content: str) -> list:
    out = []
    for i, line in enumerate(content.split("\n")):
        m = DEF_RE.match(line)
        if m:
            out.append((i, len(m.group(1)), m.group(2), m.group(3)))
    return out


def rank_files(files: dict, issue: str, traceback: str = "", top: int = 5) -> list:
    ident = identifiers(issue, traceback)
    scored = []
    for path, content in files.items():
        if not path.endswith(".py") or repotools.TEST_FILE_RE.search(path):
            continue
        if re.search(r"(^|/)(docs?|examples?|scripts|build)/", path):
            continue
        s = 0.0
        for _, _, kind, name in definitions(content):
            if name in ident:
                s += 8 * ident[name]
        for tok, wt in ident.items():
            c = content.count(tok)
            if c:
                s += wt * min(c, 4)
        if re.match(r"(src|lib)/", path) or "/" not in path:
            s *= 1.15
        if s > 0:
            scored.append((s, path))
    scored.sort(reverse=True)
    return [p for _, p in scored[:top]]


def repo_map(files: dict, paths: list = None, limit: int = 80) -> str:
    rows = []
    for p in sorted(paths if paths is not None else files):
        if repotools.TEST_FILE_RE.search(p) or not p.endswith(".py"):
            continue
        if re.search(r"(^|/)(docs?|examples?|scripts|build)/", p):
            continue
        rows.append(f"{p} ({files[p].count(chr(10)) + 1} lines)")
    if len(rows) > limit:
        rows = rows[:limit] + [f"... {len(rows) - limit} more files"]
    return "\n".join(rows)


def _block_end(lines: list, start: int, indent: int, cap: int) -> int:
    end = start + 1
    while end < len(lines) and end - start < cap:
        l = lines[end]
        if l.strip() and _ind(l) <= indent and not l.lstrip().startswith((")", "]", "}", "@", "#")):
            break
        end += 1
    return end


def _ind(l):
    return len(l) - len(l.lstrip())


def _focus(path: str, content: str, ident: dict, tb_lines: list, budget: int) -> str:
    lines = content.split("\n")
    wins = []
    for i, ind, kind, name in definitions(content):
        if name in ident:
            cap = 70 if kind == "def" else 110
            wins.append((i, _block_end(lines, i, ind, cap)))
    for ln in tb_lines:
        wins.append((max(0, ln - 25), min(len(lines), ln + 25)))
    wins.sort()
    merged = []
    for a, b in wins:
        if merged and a <= merged[-1][1] + 3:
            merged[-1] = (merged[-1][0], max(b, merged[-1][1]))
        else:
            merged.append((a, b))
    head = "\n".join(lines[:25])
    outline = "\n".join(f"{i + 1}: {'  ' * (ind // 4)}{kind} {name}"
                        for i, ind, kind, name in definitions(content)[:150])
    parts = [f"### {path} ({len(lines)} lines; showing the parts that match the issue)",
             "# first lines:\n" + head,
             "# outline (line: definition):\n" + outline]
    used = sum(len(p) for p in parts)
    for a, b in merged:
        seg = "\n".join(lines[a:b])
        if used + len(seg) > budget:
            seg = seg[:max(0, budget - used)]
            if not seg:
                break
        parts.append(f"# --- lines {a + 1}-{b} ---\n{seg}")
        used += len(seg) + 30
    return "\n".join(parts)


def source_context(files: dict, issue: str, traceback: str = "",
                   only: list = None, budget: int = 9000) -> str:
    """Source text for the patch prompt, at most ~`budget` characters."""
    cands = [p for p in sorted(files)
             if not repotools.TEST_FILE_RE.search(p)
             and (not only or p in only)]
    total = sum(len(files[p]) for p in cands)
    if total + 40 * len(cands) <= budget:
        return "\n\n".join(f"### {p}\n```python\n{files[p]}\n```" for p in cands)
    if not only:
        cands = rank_files(files, issue, traceback, top=3)
    ident = identifiers(issue, traceback)
    tb_lines = {}
    for m in re.finditer(r"([\w./-]+\.py):(\d+)", traceback or ""):
        tb_lines.setdefault(m.group(1), []).append(int(m.group(2)))
    per = max(2500, budget // max(1, len(cands)))
    out = []
    for p in cands:
        tl = [ln for k, v in tb_lines.items() if p.endswith(k) for ln in v]
        if len(files[p]) + 60 <= per:
            out.append(f"### {p}\n```python\n{files[p]}\n```")
        else:
            out.append(_focus(p, files[p], ident, tl, per))
    return "\n\n".join(out)
