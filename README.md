# patchpilot

A small, measured repo bug-fixing agent for Python projects. Give it a
repository and an issue; it reproduces the failing tests, locates the fault,
proposes a search/replace edit patch, and validates it by re-running the whole test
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
  -> patch    (model returns SEARCH/REPLACE edit blocks; edits touching test files are rejected)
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
- `patchpilot/edits.py` — SEARCH/REPLACE edit-block parser/applier (strict repo-relative paths), converts to a unified diff
- `patchpilot/context.py` — ranks files by issue match and builds focused source windows that fit the free model's prompt cap
- `patchpilot/repotools.py` — stdlib unified-diff parser/applier, pytest runner
- `patchpilot/seedbugs.py` — 15 self-authored fixtures (12 single-module, 3 multi-module)
- `patchpilot/benchmark.py`, `bench_runner.py` — measured evaluation + resumable driver
- `patchpilot/github_client.py` — issue fetch; PR creation gated behind `allow=True`
- `.github/workflows/docker-spike.yml` — Docker-isolation verification spike
- `images/runner/` — the non-root runner image

## Measured results

Seeded suite (15 self-authored bugs, single mode, devmode local executor on
GitHub Actions, free anonymous model; not SWE-bench):

| Agent version | Resolved | Run |
|---|---|---|
| before v5 (unified-diff patches, first-N-chars context) | 15/15 | `results/benchmark-single.md` |
| v5 first run (edit blocks) | **10/15** | Actions run 46231668164 |
| v5.1 (parser fixes) | 15/15 | Actions run 46233917184 |
| v5.2 (strict paths) | 15/15 | Actions run 46234057180 |
| v5.3 (final, skips repeated adjacent insertions) | 15/15 | Actions run 46235912157 |

The 10/15 run was a real regression: the free model often repeats an edit
block verbatim or glues junk characters onto the file path line, and v5
rejected the whole otherwise-correct edit. v5.1 drops repeated blocks, skips
already-applied blocks and parses the path line robustly; paths are validated
strictly (no absolute paths, `..`, backslashes or ambiguous basenames) and
test-file edits are still rejected.

One real-repo smoke test, **pallets/flask `pallets__flask-5014`** (SWE-bench
Verified instance), run as a *custom one-instance check against the official
eval image plus the dataset's official test patch, not a SWE-bench harness
score*:

- before v5: not resolved (3 rounds, no patch ever applied; the 6,000-char
  source cut hid the target lines).
- v5 / v5.2 (runs 46231873657, 46235095293): resolved in round 1, but the
  patch added the same check twice (redundant).
- v5.3 (run 46235929087): resolved in round 1 with a single clean check.
  Target test passes, full suite shows the same 8 failures as the untouched
  baseline (0 regressions), test files unchanged, no test edits.

This is one instance, with the same free model run a few times; it shows the
loop can fix a real bug, not a success rate. The 8 baseline failures are
environment/version-specific and were not investigated.

## Known limits

- No SWE-bench harness score exists for this project. Only the single custom
  Flask check above has been run. The anonymous model caps prompts at about
  16,000 characters, so large files are shown as focused windows, not whole.
- The anonymous model route is best-effort and slow (1 reply / 45 s / IP);
  the benchmark is deliberately sequential.
- Windows: the `local` executor degrades to timeout + temp dir (POSIX
  rlimits unavailable). Docker Desktop on Windows requires WSL 2; WSL 2
  gets 50% of RAM by default (adjustable via `.wslconfig`).
