# patchpilot

A small, measured repo bug-fixing agent for Python projects. Give it a
repository and an issue; it reproduces the failing tests, locates the fault,
proposes a unified-diff patch, and validates it by re-running the whole test
suite. It reports failures as readily as successes.

Built to answer one question honestly: **can a ₹0 model route plus a ₹0
isolated-execution route fix real bugs end to end?**

## What it is not

- Not a SWE-bench entry. The shipped evaluation is a small fixed suite of
  15 hand-written seeded bugs. Numbers from it are devmode evidence that the
  loop works, not a leaderboard claim.
- Not autonomous PR spam. It never opens PRs against third-party repos.
  PR creation targets only your own repos and needs an explicit
  `--open-pr`-style opt-in in code (`allow=True`).
- Not a security product. The Docker executor is risk reduction, not a
  complete boundary against deliberately hostile code.

## Repair loop

```
reproduce (run suite, capture failing tests)
  -> locate   (pipeline mode only, and only when >1 source module)
  -> patch    (model returns a unified diff; diffs touching test files are rejected)
  -> validate (apply to a scratch copy, re-run the FULL suite)
  -> repeat up to N rounds with the failure fed back
```

Two modes, for measured comparison:

- `single` — one prompt: failing tests + traceback + all sources, returns a diff.
- `pipeline` — a locate stage first names the suspect file; the patch stage
  works on that file only.

## Free model routes

| Provider | Key needed | Status |
|---|---|---|
| `pollinations` (default) | none | Verified working 2026-11-28. Anonymous tier: 1 reply per 45 s per IP, one model (`openai-fast`; provider-described label "GPT-6 Luna (Azure)", unverified), free best-effort. |
| `github-models` | `GITHUB_TOKEN` PAT | Code shipped, untested; needs a PAT whose Models permission you have confirmed. |
| `gemini` | `GEMINI_API_KEY` | Code shipped, untested. |

Data routing note: with the default provider, code snippets you repair leave
your machine and go to Pollinations and its community model providers, whose
own data practices apply (see pollinations.ai/terms). Repair only code you
are comfortable sending there, or plug in a different provider.

## Execution backends

- `docker` — the only isolation boundary. Container runs as a non-root user
  with `--network none`, read-only rootfs, `--cap-drop ALL`,
  `no-new-privileges`, and memory/CPU/PID caps; only a scratch copy of the
  target files is mounted; no host env or secrets. Requires a Docker CLI.
  Free runtimes that work: GitHub Actions `ubuntu-latest` on a public repo
  (free and unlimited; Docker 28 preinstalled) or Docker Desktop (free for
  personal use) on your own machine.
- `local` — DEVELOPMENT MODE ONLY, NOT A SECURITY BOUNDARY. Temp-dir copy,
  scrubbed environment (allowlist only), POSIX rlimits, process-group kill
  on timeout. For self-authored/trusted code only; the CLI refuses to use it
  without `--trusted`.

## Usage

```bash
pip install pytest   # only dependency, used for target test suites

# run the seeded-bug suite (devmode evidence)
python -m patchpilot bench --mode both

# fix a repo you trust (devmode)
python -m patchpilot fix --repo /path/to/repo --issue "pop() on empty Stack returns None" --trusted

# fix with genuine isolation (needs docker + the runner image)
docker build -t patchpilot-runner images/runner
python -m patchpilot fix --repo /path/to/repo --issue "..." --executor docker

# fetch the issue text from GitHub
python -m patchpilot fix --repo . --github you/yourrepo#42 --trusted
```

## Repository layout

- `patchpilot/agent.py` — the repair loop (single/pipeline, rounds, anti-cheat)
- `patchpilot/llm.py` — free providers with throttling and retry-after handling
- `patchpilot/sandbox.py` — `DockerExecutor` (isolation) and `LocalExecutor` (devmode)
- `patchpilot/repotools.py` — stdlib unified-diff parser/applier, pytest runner
- `patchpilot/seedbugs.py` — 15 self-authored fixtures (12 single-module, 3 multi-module)
- `patchpilot/benchmark.py`, `bench_runner.py` — measured evaluation + resumable driver
- `patchpilot/github_client.py` — issue fetch; PR creation gated behind `allow=True`
- `.github/workflows/docker-spike.yml` — Docker-isolation verification spike
- `images/runner/` — the non-root runner image

## Measured results

See `results/benchmark-*.md` (generated). Each report states the suite, the
provider's model label, per-task outcomes, token usage and caveats.

## Known limits

- SWE-bench Verified Mini (50 tasks, ~5 GB) has a documented evaluation path
  via free GitHub Actions runners (16 GB RAM, 14 GB SSD, Docker), one
  instance per job with pruning; not yet run — no SWE-bench numbers exist
  for this project.
- The anonymous model route is best-effort and slow (1 reply / 45 s / IP);
  the benchmark is deliberately sequential.
- Windows: the `local` executor degrades to timeout + temp dir (POSIX
  rlimits unavailable). Docker Desktop on Windows requires WSL 2; WSL 2
  gets 50% of RAM by default (adjustable via `.wslconfig`).
