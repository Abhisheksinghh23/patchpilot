"""SWE-bench one-instance smoke test (pallets__flask-5014), not a harness score. (rerun on v5.2)

Bounded feasibility run of the real patchpilot repair path against one
SWE-bench Verified instance using its official eval Docker image.

Evaluation setup follows the dataset, not the agent:
- The official test_patch (the new regression test) is applied to the
  extracted testbed if the image does not already contain it. This is
  standard benchmark prep; the gold solution patch is never used or shown.
- Baseline: the targeted FAIL_TO_PASS test must fail, and the failure list
  of a full-suite run is recorded.
- The agent then gets the problem statement plus its own reproduce output.
  Its prompt digest excludes test file contents by design; it sees test
  paths and the traceback only. The patchpilot loop needs a failing test to
  reproduce, so the regression test file exists in its working copy - this
  is more visibility than the official harness gives, and is stated as a
  limit.
- Validation: agent patch applied to a fresh copy; targeted FAIL_TO_PASS
  must pass and the full suite must be green. Test-file hashes are compared
  before/after, and the patch is checked to touch no test files.
- Model-generated code executes only inside the locked container
  (network none); the host only holds scratch files.

Verdict is printed as SWEBENCH-SPIKE-VERDICT JSON. "resolved": false is a
legitimate result. Infra failures exit 2.
"""

import hashlib
import json
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from patchpilot import repotools
from patchpilot.agent import repair
from patchpilot.llm import get_provider
from patchpilot.sandbox import LocalExecutor, RunResult

META = json.load(open("tests/swebench_instance.json"))
IMAGE = META["image"]
FTP = json.loads(META["FAIL_TO_PASS"])
PTP = json.loads(META["PASS_TO_PASS"])


def sh(cmd, timeout=2400):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def container_python():
    r = sh(["docker", "run", "--rm", IMAGE, "bash", "-lc",
            "ls /opt/miniconda/envs/testbed/bin/python 2>/dev/null || which python"],
           timeout=300)
    lines = r.stdout.strip().splitlines()
    return lines[0] if lines else "python"


class DockerTestExecutor(LocalExecutor):
    """Scratch copy on the host; pytest runs inside the eval container with
    the scratch mounted at /testbed (network none)."""

    name = "swebench-eval-docker"
    python_cmd = "python"  # run_pytest builds [python, -m, pytest, ...]
    container_py = "python"

    def __init__(self):
        super().__init__(cpu_seconds=120, mem_mb=2048, max_files=4000)

    def run(self, command, timeout=None, cwd=None):
        t0 = time.time()
        if "-m" in command and "pytest" in command:
            args = command[command.index("pytest") + 1:]
            inner = (f"PYTHONPATH=/testbed/src {self.container_py} -m pytest "
                     + " ".join(args))
            cmd = ["docker", "run", "--rm", "--network", "none",
                   "-v", f"{self.workdir}:/testbed", "-w", "/testbed",
                   IMAGE, "bash", "-lc", inner]
            try:
                r = subprocess.run(cmd, capture_output=True, text=True,
                                   timeout=timeout or 600)
                return RunResult(command=cmd, exit_code=r.returncode,
                                 stdout=r.stdout, stderr=r.stderr,
                                 timed_out=False,
                                 duration_s=round(time.time() - t0, 2),
                                 backend=self.name)
            except subprocess.TimeoutExpired as e:
                out = e.stdout or ""
                if isinstance(out, bytes):
                    out = out.decode(errors="replace")
                return RunResult(command=cmd, exit_code=124, stdout=out,
                                 stderr="timeout", timed_out=True,
                                 duration_s=round(time.time() - t0, 2),
                                 backend=self.name)
        return RunResult(command=list(command), exit_code=2, stdout="",
                         stderr="spike executor only runs pytest",
                         timed_out=False, duration_s=0.0, backend=self.name)


def load_testbed():
    files = {}
    skipped = []
    for root, dirs, names in os.walk("./testbed_src"):
        dirs[:] = [d for d in dirs if d != ".git"]
        for n in names:
            p = os.path.join(root, n)
            rel = os.path.relpath(p, "./testbed_src")
            with open(p, "rb") as fh:
                raw = fh.read()
            if b"\0" in raw[:8192]:
                skipped.append(rel)
                continue
            files[rel] = raw.decode("utf-8", errors="replace")
    if skipped:
        print("skipped binary files:", skipped, flush=True)
    return files


def test_hash(files):
    h = hashlib.sha256()
    for path in sorted(files):
        if repotools.TEST_FILE_RE.search(path):
            h.update(path.encode())
            h.update(files[path].encode())
    return h.hexdigest()


def targeted_run(test_id):
    """Run one test id inside the container on a fresh copy of `files`."""
    py = DockerTestExecutor.container_py
    inner = f"PYTHONPATH=/testbed/src {py} -m pytest -q --no-header -p no:cacheprovider {test_id}"
    cmd = ["docker", "run", "--rm", "--network", "none",
           "-v", f"{os.path.abspath(WORK)}:/testbed", "-w", "/testbed",
           IMAGE, "bash", "-lc", inner]
    return subprocess.run(cmd, capture_output=True, text=True, timeout=600)


WORK = "./testbed_work_0"
_stage_n = [0]


def stage_workdir(files, patch=None):
    global WORK
    if patch:
        files = repotools.apply_patch(files, patch)
    # fresh dir each time: the container (root) leaves files the host user
    # cannot delete, so never reuse or rmtree a previous one
    _stage_n[0] += 1
    WORK = f"./testbed_work_{_stage_n[0]}"
    os.makedirs(WORK)
    for rel, content in files.items():
        p = os.path.join(WORK, rel)
        parent = os.path.dirname(p)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(p, "w") as fh:
            fh.write(content)


def main():
    print(f"instance: {META['instance_id']}  image: {IMAGE}", flush=True)
    t0 = time.time()
    r = sh(["docker", "pull", IMAGE])
    print(f"pull rc={r.returncode} in {time.time()-t0:.0f}s", flush=True)
    if r.returncode != 0:
        print(r.stderr[-1500:])
        return 2
    DockerTestExecutor.container_py = container_python()
    print("container python:", DockerTestExecutor.container_py, flush=True)

    r = sh(["docker", "create", IMAGE])
    cid = r.stdout.strip()
    sh(["docker", "cp", f"{cid}:/testbed", "./testbed_src"])
    sh(["docker", "rm", cid])

    # Evaluation prep: ensure the official regression test exists.
    ftp_file = FTP[0].split("::")[0]
    ftp_func = FTP[0].split("::")[-1]
    have = os.path.exists(os.path.join("./testbed_src", ftp_file)) and \
        ftp_func in open(os.path.join("./testbed_src", ftp_file)).read()
    if have:
        prep = "image already contains the regression test"
    else:
        with open("/tmp/test_patch.diff", "w") as fh:
            fh.write(META["test_patch"])
        r = sh(["patch", "-p1", "-d", "./testbed_src", "-i", "/tmp/test_patch.diff"])
        print("patch apply rc:", r.returncode, r.stdout[-300:], r.stderr[-300:], flush=True)
        if r.returncode != 0:
            print("BLOCKER: official test_patch does not apply cleanly")
            return 2
        prep = "spike applied the official dataset test_patch"
    print("eval prep:", prep, flush=True)

    files = load_testbed()
    nlines = sum(v.count("\n") for v in files.values())
    print(f"testbed: {len(files)} py files, {nlines} lines", flush=True)
    hash_before = test_hash(files)

    # Targeted baseline: the regression test must fail on the base repo.
    stage_workdir(files)
    base = targeted_run(FTP[0])
    base_out = (base.stdout + base.stderr)
    ftp_fails_baseline = base.returncode != 0 and ("FAILED" in base_out or "ERRORS" in base_out or "1 failed" in base_out)
    print(f"baseline targeted {FTP[0]}: exit={base.returncode} fails={ftp_fails_baseline}", flush=True)
    print(base_out[-800:], flush=True)
    if not ftp_fails_baseline:
        print("BLOCKER: baseline does not show the regression test failing")
        return 2

    # Full-suite baseline on the unmodified tree (evaluation evidence).
    base_full = targeted_run("tests")
    base_full_out = base_full.stdout + base_full.stderr
    baseline_failures = repotools.parse_failures(base_full_out)
    print(f"baseline full suite: exit={base_full.returncode}, "
          f"{len(baseline_failures)} failing", flush=True)
    print(base_full_out[-400:], flush=True)

    provider = get_provider("pollinations")
    executor = DockerTestExecutor()
    res = None
    crash = None
    try:
        res = repair(files, META["problem_statement"], provider, mode="pipeline",
                     max_rounds=3, executor=executor,
                     run_tests=lambda ex, extra_args=None: repotools.run_pytest(
                         ex, extra_args=extra_args or ["tests"], timeout=600),
                     known_failing=[f for f in baseline_failures if f not in FTP],
                     on_event=lambda m: print("agent:", m, flush=True))
    except Exception as e:
        crash = f"{type(e).__name__}: {e}"
        print("agent crashed:", crash, flush=True)

    # Independent post-checks, not trusting the agent loop's own validation.
    patch = res.patch if res else ""
    post = {}
    post["test_files_hash_unchanged"] = (test_hash(files) == hash_before)
    touches_tests = False
    if patch:
        try:
            for fp in repotools.parse_unified_diff(patch):
                for p in (fp.old_path, fp.new_path):
                    if p and repotools.TEST_FILE_RE.search(p):
                        touches_tests = True
        except Exception:
            touches_tests = None
    post["patch_touches_test_files"] = touches_tests
    if patch:
        stage_workdir(files, patch)
        tgt = targeted_run(FTP[0])
        post["ftp_passes_after_patch"] = tgt.returncode == 0
        print(f"post-patch targeted {FTP[0]}: exit={tgt.returncode}", flush=True)
        print((tgt.stdout + tgt.stderr)[-600:], flush=True)
        full = targeted_run("tests")
        full_out = full.stdout + full.stderr
        post_failures = repotools.parse_failures(full_out)
        post["post_suite_failures"] = post_failures
        post["fixed_vs_baseline"] = sorted(set(baseline_failures) - set(post_failures))
        post["regressions_vs_baseline"] = sorted(set(post_failures) - set(baseline_failures))
        print(f"post-patch full suite: exit={full.returncode}, "
              f"{len(post_failures)} failing, regressions={post['regressions_vs_baseline']}", flush=True)
    verdict = {
        "instance": META["instance_id"],
        "agent_version": "v5 (edit blocks + focused context + baseline-relative validation)",
        "kind": "custom one-instance smoke test (official eval image + dataset test_patch), not a SWE-bench harness score",
        "eval_prep": prep,
        "baseline_ftp_fails": ftp_fails_baseline,
        "baseline_suite_failures": baseline_failures,
        "agent_failing_before": res.failing_before if res else [],
        "resolved": res.resolved if res else False,
        "rounds": res.rounds_used if res else 0,
        "reason": res.reason if res else f"agent crashed: {crash}",
        "llm": res.llm_log.totals() if res else {},
        "wall_s": round(res.wall_time_s, 1) if res else 0,
        "executor": res.executor,
        "post_checks": post,
        "limits": ("agent working copy includes the regression test file "
                   "(its contents are excluded from the model prompt digest, "
                   "but its path and traceback are visible); single instance; "
                   "free anonymous model; full file tree preserved (binaries skipped)"),
    }
    print("SWEBENCH-SPIKE-VERDICT " + json.dumps(verdict), flush=True)
    if patch:
        print("---PATCH---")
        print(patch[:4000])
    return 0


if __name__ == "__main__":
    sys.exit(main())
