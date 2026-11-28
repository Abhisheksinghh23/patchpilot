# patchpilot benchmark report

- Suite: seeded-bug devmode suite (15 self-authored tasks: 12 single-module, 3 multi-module; fixed sample)
- Provider: pollinations (model label reported by provider: `openai-fast`)
- Mode: pipeline
- Result: **15/15 resolved** (100%)
- Generated: 2026-11-28T14:27:10Z

| Task | Resolved | Rounds | LLM calls | Wall (s) | Notes |
|---|---|---|---|---|---|
| stack-pop-empty | yes | 1 | 1 | 5.5 | all tests pass after patch |
| clamp-bounds-swapped | yes | 1 | 1 | 47.2 | all tests pass after patch |
| fib-off-by-one | yes | 1 | 1 | 49.2 | all tests pass after patch |
| csv-join-quoting | yes | 1 | 1 | 53.1 | all tests pass after patch |
| lru-evicts-wrong | yes | 1 | 1 | 48.1 | all tests pass after patch |
| format-currency-rounding | yes | 1 | 1 | 52.9 | all tests pass after patch |
| merge-intervals-overlap | yes | 1 | 1 | 49.0 | all tests pass after patch |
| slugify-underscores | yes | 1 | 1 | 53.5 | all tests pass after patch |
| queue-dequeue-order | yes | 1 | 1 | 48.2 | all tests pass after patch |
| average-empty-list | yes | 1 | 1 | 52.8 | all tests pass after patch |
| reverse-words-keeps-case-flip | yes | 1 | 1 | 48.0 | all tests pass after patch |
| binary-search-mid | yes | 1 | 1 | 53.4 | all tests pass after patch |
| cart-discount-ignored | yes | 1 | 2 | 101.2 | all tests pass after patch |
| search-scores-ascending | yes | 1 | 2 | 101.1 | all tests pass after patch |
| transfer-fee-added | yes | 3 | 6 | 61.7 | all tests pass after patch |

## Caveats

- Small fixed hand-written suite; not SWE-bench, no leaderboard meaning.
- Executed in local devmode (tempdir + rlimits), NOT a security boundary.
- Free best-effort model route (Pollinations anonymous, 1 reply/45s/IP); results vary run to run.
