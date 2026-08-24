# Codex Usage Analyzer — Project Bootstrap

## What this project is

Build a Python tool that parses OpenAI Codex CLI session logs, buckets token usage
**by reasoning effort** (not just by model), and produces a rich multi-sheet Excel
report highlighting usage patterns and **spend-optimization opportunities**.

This file is the handoff. Read it fully before writing code. The key design
decisions and data-shape gotchas below were learned by inspecting real logs — do
not re-derive them from scratch, and do not skip the verification step.

---

## Background & motivation

The user (`kc`) is a developer doing ~5 hrs/day greenfield Python/JS work through
the Codex VSCode extension, running inside **WSL Ubuntu**. Logs live under the
Linux home at `~/.codex/sessions/`, NOT the Windows mount.

They switch reasoning effort between `high` (planning / architecture review) and
`medium` (implementation / test). They want to measure that split precisely so they
can run an experiment: **switching `gpt-5.6-sol` from high → medium on implementation
work** and measuring the cost/output impact.

A colleague (`jc`) is a second data set for comparison.

### Why ccusage alone is insufficient

`ccusage codex daily --json` (already captured — see input files) buckets by
**model** but carries **no reasoning-effort field**. Model ID is useless as a tier
proxy here: the user drives the *same* model (`gpt-5.6-sol`) at both high and medium.
Effort only exists in the raw session JSONL. So the tool must parse the raw logs
directly; ccusage JSON is kept only as a **reconciliation cross-check**.

---

## Input files (expected in the working directory)

| File | What it is | Role |
|---|---|---|
| `codex-slim.zip` | Slimmed Codex session logs: only `turn_context` + `token_count` events, preserving directory structure under `2026/`. Source code and prompts stripped out. | **Primary data source** |
| `kc-codex-usage.json` | ccusage `codex daily --breakdown --json` for kc | Reconciliation cross-check |
| `jc-codex-usage.json` | Same, for jc | Reconciliation cross-check |

If the user sends a full (non-slim) `sessions/2026` zip instead, the same parser
works — it just ignores event types other than the two it needs.

### ccusage JSON shape (already verified)

Top level: `{ "daily": [...], "totals": {...} }`. Each daily entry:

```json
{
  "date": "2026-06-18",
  "inputTokens": 1289631,
  "outputTokens": 103311,
  "reasoningOutputTokens": 12360,
  "cacheCreationTokens": 0,
  "cacheReadTokens": 22453376,
  "totalTokens": 23846318,
  "costUSD": 20.77,
  "models": {
    "gpt-5.6-sol": { "inputTokens": ..., "outputTokens": ...,
                     "reasoningOutputTokens": ..., "cacheReadTokens": ...,
                     "totalTokens": ..., "isFallback": false }
  }
}
```

Observed model IDs across both users: `gpt-5.5`, `gpt-5.6-sol`, `gpt-5.6-terra`,
`gpt-5.6-luna`. Reference totals to reconcile against:
- kc: 34 days, 2026-06-18 → 2026-08-24, ~$1,124.26, ~1.598B total tokens
- jc: 37 days, 2026-07-01 → 2026-08-21, ~$1,828.23, ~2.511B total tokens

---

## Raw log event shapes (VERIFIED from real samples)

Two event types matter. Each JSONL line is one event with a top-level `timestamp`
(ISO 8601, UTC) and `type`.

### `turn_context` — carries the reasoning effort and model for the turn

Relevant fields:
- `payload.effort` → e.g. `"high"` (this is the tier — the source of truth)
- `payload.payload.model` / `payload.collaboration_mode.settings.model` → e.g. `"gpt-5.6-sol"`
- `payload.collaboration_mode.settings.reasoning_effort` → mirrors `effort`
- `payload.turn_id`, `payload.cwd`, `payload.timezone` (e.g. `America/Denver`)

> Note: `effort`, `collaboration_mode.settings.reasoning_effort`, and the top-level
> tier can all be present. Treat `payload.effort` as canonical; fall back to
> `collaboration_mode.settings.reasoning_effort` if absent.

### `token_count` — carries the token usage

- `payload.info.total_token_usage` → **cumulative** for the session so far
- `payload.info.last_token_usage` → **delta** for the most recent turn
- Each has: `input_tokens`, `cached_input_tokens`, `cache_write_input_tokens`,
  `output_tokens`, `reasoning_output_tokens`, `total_tokens`
- `payload.info.model_context_window`, and a `rate_limits` block (plan_type, etc.)

---

## CRITICAL correctness rules (do not violate)

1. **Sum `last_token_usage`, never `total_token_usage`.** `total` is cumulative;
   summing it double-counts. This is the same trap ccusage's own docs flag. On the
   first turn of a session `last` == `total` (both equal) — that's expected, not a
   bug.

2. **Pair each `token_count` to the `turn_context` that precedes it in the same
   file.** Walk each JSONL in timestamp/line order, carry "current effort + model"
   forward, and attribute each `token_count` delta to the most recent
   `turn_context`. Effort AND model can change turn-to-turn *within a single
   session file* — a naive per-file aggregate smears high and medium together and is
   wrong.

3. **A `token_count` before any `turn_context`** (rare, e.g. truncated file) →
   bucket as `effort=unknown`, `model=unknown`; count and report these, don't drop
   silently.

4. **Cost:** the raw logs don't contain dollar costs. Derive cost per bucket by
   applying per-model/per-token-type rates. Pull rates from the ccusage JSON where
   possible (cost ÷ tokens per model), or make rates a config dict at the top of the
   script so they're easy to update. Always show which rates were used.

---

## MANDATORY first step before building the parser

The event ordering and delta behavior were confirmed on **single sample events**,
not a full multi-turn session. Before trusting the pairing logic, verify against one
real multi-turn file:

```bash
# after unzipping codex-slim.zip
f=$(ls -t **/*.jsonl 2>/dev/null | head -1)
echo "file: $f"; echo "lines: $(wc -l < "$f")"
grep -nE '"type":"(turn_context|token_count)"' "$f" | head -20
```

Confirm: (a) `turn_context` precedes its `token_count`(s); (b) `last_token_usage`
behaves as a per-turn delta across turns (i.e. cumulative `total` grows, `last`
resets). If ordering differs from the assumption above, adjust the pairing before
proceeding. **Do not skip this.**

---

## Deliverable: the tool

A single Python script (call it `codex_usage.py`) — prefer stdlib + `openpyxl`
(and optionally `pandas`). CLI shape roughly:

```
python codex_usage.py \
  --sessions ./codex-slim \
  --ccusage kc=kc-codex-usage.json --ccusage jc=jc-codex-usage.json \
  --label kc \
  --fto kc=2026-08-08:2026-08-15 \
  --out codex-usage-report.xlsx
```

- `--sessions` : unzipped slim dir (glob `**/*.jsonl`)
- `--ccusage label=file` : one or more, for reconciliation
- `--fto label=START:END` : FTO/vacation ranges to exclude from "missed weekday"
  counts. Repeatable. **kc = 2026-08-08 to 2026-08-15. jc = none (confirm).**
- `--out` : xlsx path
- Timezone: bucket days using the `timezone` seen in `turn_context`
  (`America/Denver`) so day boundaries match the user's local days, not UTC.

### Required behaviors

- **Bucket by reasoning effort** (high / medium / other), derived from raw logs.
- **Count weekdays with zero usage** (excluding FTO ranges) — flag each.
- **Count weekend days with non-zero usage** — flag each.
- **Reconcile** parser totals against ccusage totals per user; show drift as a
  column and warn if drift exceeds a small threshold (say >2%).

---

## Excel workbook — sheets

1. **Summary** — per-user totals: cost, tokens, active days, cost/active-day,
   cache-hit rate (cacheRead ÷ input), high-vs-medium share. Parser-vs-ccusage
   reconciliation line.
2. **Daily** — one row per calendar day: weekday name, tokens split by effort,
   tokens split by model, cost, and flag columns: 🔴 weekday-zero (non-FTO),
   🟠 weekend-active, 🟦 FTO. Make flags real cell values + conditional formatting.
3. **By Effort** — high vs medium vs other: tokens, cost, share, output-per-dollar.
4. **By Model** — per model tokens/cost/share; note `isFallback` if present.
5. **Optimization** — the high-value sheet (see below).

Style: freeze header rows, bold headers, number formatting with thousands
separators, currency for cost, percentage for shares. Keep it genuinely readable —
this gets shared with people who won't run the script.

---

## Optimization sheet — the analysis that makes this worth it

Derive and flag, with a short plain-English "why this matters" per row:

- **High-effort, low-output turns.** High-effort turns that produced tiny output
  tokens = planning-grade spend on trivial work → prime candidates to downshift to
  medium. This is the direct measurement of the user's sol high→medium experiment.
- **Cost share by effort.** What fraction of total spend goes to high-effort turns.
- **Cache-hit ratio & its dips.** kc's totals show ~1.5B cache-read vs ~65M input —
  caching is doing enormous work. Flag days where the cache-read/input ratio drops
  sharply; those are disproportionately expensive and worth investigating (context
  churn, new large files, cache misses).
- **Cost-per-active-day outliers.** Days well above the user's median.
- **Weekend / off-hours spend.** Surface it; may be fine, may be a signal.
- **Model mix cost.** Share of spend on the most expensive model tier and whether
  cheaper models would plausibly have sufficed for that work.

Frame these as *observations to investigate*, not commands — the tool measures, the
human decides.

---

## Experiment support (near-term goal)

The user is about to switch `gpt-5.6-sol` high→medium on implementation. The tool
should make before/after trivial: run the report on a baseline week, switch, run on
the following week, compare cost/active-day and output-per-dollar from the same
sheets. Consider a `--compare weekA.xlsx weekB.xlsx` mode later, but v1 just needs
clean per-week numbers that are easy to diff by eye.

---

## Environment notes

- **WSL Ubuntu.** Generate outputs under the Linux home (`~/`), not `/mnt/c/...`,
  to avoid line-ending/permission quirks. User can open via `\\wsl$\` or `cp` out.
- Network in this project's sandbox may be restricted to specific domains; install
  `openpyxl`/`pandas` from PyPI (allowed) if needed.
- Data may contain workspace paths (e.g. `/home/kcourter/dev/opa-workspace`) even in
  slim logs — harmless, but don't print full paths into shared reports; use the last
  path segment as a project label if useful.

---

## Suggested build order

1. Unzip `codex-slim.zip`; run the mandatory verification grep on one file.
2. Write the JSONL parser: walk files in order, carry effort+model forward, sum
   `last_token_usage` deltas into (date, effort, model) buckets. Handle the
   pre-context edge case.
3. Reconcile parser totals vs ccusage JSON per user; print drift. Fix parsing until
   drift is small and explained.
4. Build the day calendar (local tz), apply FTO ranges, compute zero-weekday and
   nonzero-weekend flags.
5. Compute cost via the rates config; derive optimization metrics.
6. Emit the Excel workbook with the five sheets + formatting.
7. Sanity-check numbers against the reference totals in this doc before declaring
   done.

## Open items to confirm with the user

- jc FTO dates (assumed none).
- Whether the two ccusage JSON files were generated from the same sessions now in
  `codex-slim.zip` (needed for clean reconciliation).
- Preferred cost rates source (ccusage-derived vs a hardcoded rate table).
