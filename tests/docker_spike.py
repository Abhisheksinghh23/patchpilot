"""DockerExecutor spike: run one fixture's tests inside the container.

Intended for the GitHub Actions docker-spike workflow (or any machine with
docker). Exits non-zero on failure. This is the planned proof that the
Docker backend works end to end; it does not run in the build sandbox.
"""

import sys

from patchpilot import seedbugs
from patchpilot.sandbox import DockerExecutor


def main():
    task = seedbugs.TASKS[0]
    with DockerExecutor() as ex:
        ex.materialize(seedbugs.correct_repo(task))
        ok = ex.run(["python", "-m", "pytest", "-q", "--no-header",
                     "-p", "no:cacheprovider"], timeout=180)
        print("correct-repo exit:", ok.exit_code)
        print(ok.stdout[-2000:])
        if ok.exit_code != 0:
            return 1

        ex.materialize(seedbugs.buggy_repo(task))
        bad = ex.run(["python", "-m", "pytest", "-q", "--no-header",
                      "-p", "no:cacheprovider"], timeout=180)
        print("buggy-repo exit:", bad.exit_code)
        if bad.exit_code == 0:
            print("ERROR: buggy fixture passed inside container")
            return 1

        # Isolation spot-checks
        net = ex.run(["python", "-c",
                      "import socket;socket.create_connection(('1.1.1.1',80),3)"],
                     timeout=15)
        if net.exit_code == 0:
            print("ERROR: network reachable inside container")
            return 1
        print("network blocked inside container: OK")

        who = ex.run(["id", "-u"], timeout=15)
        print("container uid:", who.stdout.strip())
        if who.stdout.strip() == "0":
            print("ERROR: running as root")
            return 1

    # Stage 2: the full agent loop with DockerExecutor + the free model
    # route. This is the genuine model+Docker end-to-end proof. A flaky
    # free-tier response fails this stage loudly, which is intended.
    from patchpilot.agent import repair
    from patchpilot.llm import get_provider
    provider = get_provider("pollinations")
    with DockerExecutor() as ex:
        res = repair(seedbugs.buggy_repo(task), task["issue"], provider,
                     mode="single", max_rounds=3, executor=ex,
                     on_event=lambda m: print("agent:", m, flush=True))
    print("stage2 resolved:", res.resolved, "| rounds:", res.rounds_used,
          "| reason:", res.reason, "| llm:", res.llm_log.totals())
    if not res.resolved:
        return 1
    print("docker spike: PASS (isolation + full agent repair in Docker)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
