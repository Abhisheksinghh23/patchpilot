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
