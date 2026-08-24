"""Parse Codex CLI session JSONL logs into per-day/effort/model token buckets.

Critical rules (see proj-start.md):
  1. Sum `last_token_usage` (a per-turn delta), never `total_token_usage`
     (cumulative for the session).
  2. Each file is walked in line order; the (effort, model, timezone) in effect
     is carried forward from the most recent `turn_context` event and reset at
     the start of every new file, since `turn_context` is scoped to one session.
  3. A `token_count` seen before any `turn_context` in its file is bucketed as
     effort=unknown, model=unknown, and counted rather than dropped.
  4. A `token_count` whose (turn_id, exact usage delta) has already been
     counted anywhere is a replay, not new usage: resuming/forking a session
     makes Codex re-log prior turn history into the new rollout file with
     identical delta values (confirmed on jc's real data - down to 7 of 21
     turn_ids replayed *within a single file*, from nested resume chains).
     Deduping on the full (turn_id, deltas) fingerprint - not turn_id alone -
     means a turn_id that legitimately recurs with different deltas is never
     dropped; only byte-identical repeats are.
"""

from __future__ import annotations

import json
from datetime import datetime, tzinfo
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from codex_usage.models import UNKNOWN, BucketKey, ParsedUsage, TokenUsage, TurnRecord

_UTC = ZoneInfo("UTC")


def parse_sessions(root: Path) -> ParsedUsage:
    """Walk every `*.jsonl` file under `root` and bucket `last_token_usage` deltas.

    `seen_fingerprints` is shared across all files (not reset per file) so a
    token_count replayed by a session resume/fork - anywhere later in the
    sorted file order, or later in the same file - is recognized and skipped
    rather than double-counted.
    """
    if not root.is_dir():
        raise ValueError(f"session logs path is not an existing directory: {root}")

    paths = sorted(root.glob("**/*.jsonl"))
    if not paths:
        raise ValueError(f"session logs directory contains no .jsonl files: {root}")

    result = ParsedUsage()
    seen_fingerprints: set[tuple[str, int, int, int, int, int, int]] = set()
    for path in paths:
        _parse_file(path, result, seen_fingerprints)
    return result


def _parse_file(
    path: Path, result: ParsedUsage, seen_fingerprints: set[tuple[str, int, int, int, int, int, int]]
) -> None:
    current_effort: str | None = None
    current_model: str | None = None
    current_tz: tzinfo = _UTC
    current_turn_id: str | None = None

    with path.open(encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                event: dict[str, Any] = json.loads(line)
            except json.JSONDecodeError:
                continue

            event_type = event.get("type")

            if event_type == "turn_context":
                payload = event.get("payload") or {}
                current_effort = _extract_effort(payload)
                current_model = _extract_model(payload)
                current_tz = _extract_timezone(payload) or current_tz
                turn_id = payload.get("turn_id")
                current_turn_id = turn_id if isinstance(turn_id, str) and turn_id else None
                continue

            if event_type != "event_msg":
                continue

            payload = event.get("payload") or {}
            if payload.get("type") != "token_count":
                continue

            info = payload.get("info") or {}
            usage_raw = info.get("last_token_usage")
            if not usage_raw:
                continue

            # Pre-context (no turn_id yet) leading bursts get replayed too - fingerprint
            # those on their raw deltas alone so they're deduped the same way.
            fingerprint = _fingerprint(current_turn_id or "", usage_raw)
            if fingerprint in seen_fingerprints:
                result.duplicate_turn_events_skipped += 1
                continue
            seen_fingerprints.add(fingerprint)

            timestamp = _parse_timestamp(event.get("timestamp"))

            bucket_tz: tzinfo
            if current_effort is None or current_model is None:
                result.unknown_context_count += 1
                effort, model = UNKNOWN, UNKNOWN
                bucket_tz = _UTC
            else:
                effort, model = current_effort, current_model
                bucket_tz = current_tz

            bucket_date = timestamp.astimezone(bucket_tz).date()
            key = BucketKey(date=bucket_date, effort=effort, model=model)
            turn_usage = TokenUsage()
            turn_usage.add_raw(usage_raw)
            result.buckets.setdefault(key, TokenUsage())
            result.buckets[key] += turn_usage
            result.turns.append(
                TurnRecord(timestamp=timestamp, date=bucket_date, effort=effort, model=model, usage=turn_usage)
            )

    result.files_processed += 1


def _fingerprint(turn_id: str, usage_raw: dict[str, Any]) -> tuple[str, int, int, int, int, int, int]:
    return (
        turn_id,
        int(usage_raw.get("input_tokens", 0)),
        int(usage_raw.get("cached_input_tokens", 0)),
        int(usage_raw.get("cache_write_input_tokens", 0)),
        int(usage_raw.get("output_tokens", 0)),
        int(usage_raw.get("reasoning_output_tokens", 0)),
        int(usage_raw.get("total_tokens", 0)),
    )


def _extract_effort(payload: dict[str, Any]) -> str:
    effort = payload.get("effort")
    if isinstance(effort, str) and effort:
        return effort
    settings = payload.get("collaboration_mode", {}).get("settings", {})
    fallback = settings.get("reasoning_effort")
    return fallback if isinstance(fallback, str) and fallback else UNKNOWN


def _extract_model(payload: dict[str, Any]) -> str:
    model = payload.get("model")
    if isinstance(model, str) and model:
        return model
    settings = payload.get("collaboration_mode", {}).get("settings", {})
    fallback = settings.get("model")
    return fallback if isinstance(fallback, str) and fallback else UNKNOWN


def _extract_timezone(payload: dict[str, Any]) -> tzinfo | None:
    tz_name = payload.get("timezone")
    if not isinstance(tz_name, str) or not tz_name:
        return None
    try:
        return ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, ValueError):
        return None


def _parse_timestamp(raw: Any) -> datetime:
    if not isinstance(raw, str):
        return datetime.now(tz=_UTC)
    return datetime.fromisoformat(raw)
