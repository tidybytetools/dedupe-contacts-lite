# Benchmarks for dedupe-contacts-lite

These numbers come from our benchmark run of 2026-12-21 17:01 UTC. Every number is taken from results/results.json. Charts and the full comparison: https://tidybytetools.com/benchmarks/

- On 292 contact rows (160 real people): dedupe-contacts-lite leaves 0 duplicates and wrongly merges 1 pair of different people. recordlinkage: 0 left, 1 wrong merge (a tie). pandas with lowercased emails: 4 left, 6 wrong merges.

![dedupe-left](benchmarks/dedupe-left.png)

## Where we lose

- Nothing in this run.

## How it was tested

- Every test file is made by a script, so the right answer is known. Each tool runs with its default settings.
- Cold start is the median of 3 fresh runs. Peak memory is the most memory the process used.
- The plain-AI (LLM) baseline was not run (no LLM API key in the environment).
- Setup: Python 3.12, pinned packages, rerun every Monday by GitHub Actions.
