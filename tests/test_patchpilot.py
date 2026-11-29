"""Unit tests for patchpilot core (no LLM calls)."""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from patchpilot import repotools, seedbugs
from patchpilot.sandbox import LocalExecutor


# ---- diff parsing / applying -------------------------------------------

SAMPLE_DIFF = """--- a/calc.py
+++ b/calc.py
@@ -1,5 +1,5 @@
 def add(a, b):
-    return a - b
+    return a + b
 
 def divide(a, b):
     return a / b
"""


def test_parse_diff():
    patches = repotools.parse_unified_diff(SAMPLE_DIFF)
    assert len(patches) == 1
    assert patches[0].old_path == "calc.py"
    assert patches[0].new_path == "calc.py"
    assert len(patches[0].hunks) == 1


def test_apply_diff():
    files = {"calc.py": "def add(a, b):\n    return a - b\n\ndef divide(a, b):\n    return a / b\n"}
    out = repotools.apply_patch(files, SAMPLE_DIFF)
    assert "return a + b" in out["calc.py"]
    assert "return a / b" in out["calc.py"]


def test_apply_diff_off_position():
    """Hunk still lands when line numbers drifted but context matches."""
    files = {"calc.py": "# comment\n# more\n\ndef add(a, b):\n    return a - b\n\ndef divide(a, b):\n    return a / b\n"}
    out = repotools.apply_patch(files, SAMPLE_DIFF)
    assert "return a + b" in out["calc.py"]


def test_new_file_diff():
    diff = "--- /dev/null\n+++ b/new.py\n@@ -0,0 +1,2 @@\n+x = 1\n+y = 2\n"
    out = repotools.apply_patch({}, diff)
    assert out["new.py"] == "x = 1\ny = 2\n"


def test_bad_diff_raises():
    with pytest.raises(repotools.DiffError):
        repotools.parse_unified_diff("no diff here")


def test_touches_tests():
    assert repotools.touches_tests(SAMPLE_DIFF) is False
    test_diff = SAMPLE_DIFF.replace("calc.py", "test_calc.py")
    assert repotools.touches_tests(test_diff) is True


# ---- fixtures are self-consistent ---------------------------------------

@pytest.mark.parametrize("task", seedbugs.TASKS,
                         ids=[t["name"] for t in seedbugs.TASKS])
def test_correct_repo_passes(task):
    with LocalExecutor() as ex:
        ex.materialize(seedbugs.correct_repo(task))
        run = repotools.run_pytest(ex, timeout=60)
        assert run.passed, f"correct repo fails: {run.output[-800:]}"


@pytest.mark.parametrize("task", seedbugs.TASKS,
                         ids=[t["name"] for t in seedbugs.TASKS])
def test_buggy_repo_fails(task):
    with LocalExecutor() as ex:
        ex.materialize(seedbugs.buggy_repo(task))
        run = repotools.run_pytest(ex, timeout=60)
        assert not run.passed, f"buggy repo unexpectedly passes: {task['name']}"
        assert run.failing, f"no failing tests parsed for {task['name']}"


# ---- sandbox properties (local devmode) ---------------------------------

def test_local_timeout():
    with LocalExecutor(default_timeout=2) as ex:
        ex.materialize({"loop.py": "while True: pass\n"})
        res = ex.run(["python", "loop.py"], timeout=2)
        assert res.timed_out


@pytest.mark.skipif(os.name != "posix", reason="rlimits are POSIX-only")
def test_local_memory_limit():
    with LocalExecutor(mem_mb=128) as ex:
        ex.materialize({"mem.py": "x = ' ' * (1024**3)\n"})
        res = ex.run(["python", "mem.py"], timeout=30)
        assert res.exit_code != 0


def test_local_env_scrubbed():
    import os as _os
    _os.environ["PATCHPILOT_TEST_SECRET"] = "should-not-leak"
    try:
        with LocalExecutor() as ex:
            ex.materialize({"env.py": "import os; print(os.environ.get('PATCHPILOT_TEST_SECRET', 'CLEAN'))\n"})
            res = ex.run(["python", "env.py"], timeout=30)
            assert "CLEAN" in res.stdout
            assert "should-not-leak" not in res.stdout
    finally:
        del _os.environ["PATCHPILOT_TEST_SECRET"]


def test_path_escape_rejected():
    with LocalExecutor() as ex:
        with pytest.raises(Exception):
            ex.materialize({"../escape.txt": "nope"})


# ---- edit blocks (search/replace) ---------------------------------------

from patchpilot import edits, context

SRC = {"pkg/mod.py": "class A:\n    def __init__(self, name):\n        if '.' in name:\n            raise ValueError('dot')\n        self.name = name\n",
       "tests/test_mod.py": "def test_x():\n    pass\n"}


def _edit(path, old, new):
    return f"{path}\n<<<<<<< SEARCH\n{old}\n=======\n{new}\n>>>>>>> REPLACE\n"


def test_edit_exact_and_diff_roundtrip():
    text = _edit("pkg/mod.py", "        self.name = name",
                 "        if not name:\n            raise ValueError('empty')\n        self.name = name")
    new, diff = edits.apply_edits(SRC, text)
    assert "raise ValueError('empty')" in new["pkg/mod.py"]
    # the generated diff is a normal unified diff that re-applies
    assert repotools.apply_patch(SRC, diff)["pkg/mod.py"] == new["pkg/mod.py"]
    assert not repotools.touches_tests(diff)


def test_edit_tolerates_indent_drift_and_fences():
    text = "```\n" + _edit("pkg/mod.py", "    self.name = name",
                           "    if not name:\n        raise ValueError('empty')\n    self.name = name") + "```"
    new, _ = edits.apply_edits(SRC, text)
    assert "        if not name:\n            raise ValueError('empty')\n        self.name = name" in new["pkg/mod.py"]


def test_edit_failure_shows_real_lines():
    text = _edit("pkg/mod.py", "        self.nmae = nmae", "x = 1")
    with pytest.raises(repotools.DiffError) as e:
        edits.apply_edits(SRC, text)
    assert "closest real lines" in str(e.value) and "self.name = name" in str(e.value)


def test_edit_touching_tests_is_flagged():
    text = _edit("tests/test_mod.py", "    pass", "    assert True")
    _, diff = edits.apply_edits(SRC, text)
    assert repotools.touches_tests(diff)


def test_edit_path_basename_resolution():
    text = _edit("mod.py", "        self.name = name", "        self.name = name.strip()")
    new, _ = edits.apply_edits(SRC, text)
    assert "name.strip()" in new["pkg/mod.py"]


def test_context_focuses_large_file_within_budget():
    big = "\n".join(f"def filler_{i}():\n    return {i}\n" for i in range(800))
    big += "\nclass Widget:\n    def __init__(self, label):\n        self.label = label\n"
    files = {"src/big.py": big, "src/other.py": "x = 1\n"}
    out = context.source_context(files, "Widget accepts an empty label", "", None, 6000)
    assert len(out) <= 7500
    assert "class Widget" in out and "self.label = label" in out


def test_edit_duplicate_and_already_applied_blocks_tolerated():
    blk = _edit("pkg/mod.py", "        self.name = name", "        self.name = name.strip()")
    new, _ = edits.apply_edits(SRC, blk + "junk\n" + blk)
    assert new["pkg/mod.py"].count("name.strip()") == 1
    # a different-looking block whose change already exists is skipped, not an error
    first = _edit("pkg/mod.py", "        self.name = name", "        self.name = name.upper()")
    second = _edit("pkg/mod.py", "        self.name = name  # x", "        self.name = name.upper()")
    new, _ = edits.apply_edits(SRC, first + second)
    assert new["pkg/mod.py"].count("name.upper()") == 1


def test_edit_path_line_with_junk_prefix():
    text = "\u0561\u0563\u0578\u0580\u056Cpkg/mod.py\n<<<<<<< SEARCH\n        self.name = name\n=======\n        self.name = name.strip()\n>>>>>>> REPLACE\n"
    new, _ = edits.apply_edits(SRC, text)
    assert "name.strip()" in new["pkg/mod.py"]


@pytest.mark.parametrize("bad", [
    "../evil.py", "a/../../evil.py", "/etc/evil.py", "C:/evil.py",
    "pkg\\evil.py", "pkg//evil.py", "./../evil.py", "pkg/./mod.py",
    "~/evil.py",
])
def test_edit_rejects_unsafe_paths(bad):
    text = f"{bad}\n<<<<<<< SEARCH\n\n=======\nx = 1\n>>>>>>> REPLACE\n"
    with pytest.raises(repotools.DiffError):
        edits.apply_edits(SRC, text)


def test_edit_new_file_stays_in_tree_and_tests_still_flagged():
    text = "./pkg/new.py\n<<<<<<< SEARCH\n=======\nx = 1\n>>>>>>> REPLACE\n"
    new, diff = edits.apply_edits(SRC, text)
    assert "pkg/new.py" in new and not repotools.touches_tests(diff)
    for p in ("tests/test_new.py", "./tests/test_mod.py", "pkg/conftest.py", "pkg/test_x.py"):
        t = f"{p}\n<<<<<<< SEARCH\n=======\nassert True\n>>>>>>> REPLACE\n"
        _, d = edits.apply_edits(SRC, t)
        assert repotools.touches_tests(d), p


def test_edit_does_not_resolve_ambiguous_basename():
    files = dict(SRC)
    files["other/mod.py"] = "x = 1\n"
    text = "mod.py\n<<<<<<< SEARCH\n        self.name = name\n=======\n        self.name = 1\n>>>>>>> REPLACE\n"
    with pytest.raises(repotools.DiffError):
        edits.apply_edits(files, text)


def test_edit_adjacent_repeated_insertion_skipped():
    src = {"pkg/m.py": "def f(name):\n    if '.' in name:\n        raise ValueError('dot')\n    return name\n"}
    ins = "    if not name:\n        raise ValueError('empty')\n    if '.' in name:"
    a = _edit("pkg/m.py", "    if '.' in name:", ins)
    b = _edit("pkg/m.py", "    if '.' in name:", ins)
    new, _ = edits.apply_edits(src, a + "noise\n" + b.replace("pkg/m.py", "pkg/m.py", 1))
    assert new["pkg/m.py"].count("raise ValueError('empty')") == 1
    # a legitimately repeated short line elsewhere is not suppressed
    src2 = {"pkg/m.py": "def f():\n    pass\n\ndef g():\n    x = 1\n"}
    t = _edit("pkg/m.py", "    x = 1", "    pass\n    x = 1")
    new2, _ = edits.apply_edits(src2, t)
    assert "    pass\n    x = 1" in new2["pkg/m.py"]
