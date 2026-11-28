"""SWE-bench one-instance feasibility spike (pallets__flask-5014).

Runs the real patchpilot repair path against the official SWE-bench eval
Docker image: reproduce the failing test inside the container, let the free
model patch a scratch copy, and validate by re-running the whole flask suite
inside the container. Honest verdict only; unresolved is a result, not a
failure of the spike. Infra failures exit 2.
"""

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


def sh(cmd, timeout=2400):
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    return r


def container_python():
    r = sh(["docker", "run", "--rm", IMAGE, "bash", "-lc",
            "ls /opt/miniconda/envs/testbed/bin/python 2>/dev/null || which python"],
           timeout=300)
    lines = r.stdout.strip().splitlines()
    return lines[0] if lines else "python"


class DockerTestExecutor(LocalExecutor):
    """Scratch copy lives on the host; pytest runs inside the eval container
    with the scratch mounted at /testbed. Model code executes only in the
    container (network none)."""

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
                return RunResult(command=cmd, exit_code=124,
                                 stdout=(e.stdout or b"").decode()
                                 if isinstance(e.stdout, bytes) else (e.stdout or ""),
                                 stderr="timeout", timed_out=True,
                                 duration_s=round(time.time() - t0, 2),
                                 backend=self.name)
        return RunResult(command=list(command), exit_code=2, stdout="",
                         stderr="spike executor only runs pytest",
                         timed_out=False, duration_s=0.0, backend=self.name)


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

    files = {}
    for root, dirs, names in os.walk("./testbed_src"):
        dirs[:] = [d for d in dirs if d != ".git"]
        for n in names:
            if n.endswith(".py"):
                p = os.path.join(root, n)
                rel = os.path.relpath(p, "./testbed_src")
                with open(p, encoding="utf-8", errors="replace") as fh:
                    files[rel] = fh.read()
    nlines = sum(v.count("\n") for v in files.values())
    print(f"testbed: {len(files)} py files, {nlines} lines", flush=True)

    provider = get_provider("pollinations")
    executor = DockerTestExecutor()
    res = repair(files, META["problem_statement"], provider, mode="single",
                 max_rounds=3, executor=executor,
                 run_tests=lambda ex: repotools.run_pytest(ex, timeout=600),
                 on_event=lambda m: print("agent:", m, flush=True))
    verdict = {
        "instance": META["instance_id"],
        "resolved": res.resolved,
        "rounds": res.rounds_used,
        "reason": res.reason,
        "failing_before": res.failing_before,
        "llm": res.llm_log.totals(),
        "wall_s": round(res.wall_time_s, 1),
        "executor": res.executor,
        "patch_chars": len(res.patch),
    }
    print("SWEBENCH-SPIKE-VERDICT " + json.dumps(verdict), flush=True)
    if res.patch:
        print("---PATCH---")
        print(res.patch[:4000])
    return 0


if __name__ == "__main__":
    sys.exit(main())
