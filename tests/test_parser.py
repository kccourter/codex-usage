"""Tests for codex_usage.parser: the pairing/delta logic proj-start.md flags as
the highest-risk piece to get wrong."""

from __future__ import annotations

import json
import shutil
from collections import defaultdict
from datetime import date
from pathlib import Path
from typing import Any

from codex_usage.models import UNKNOWN, BucketKey, TokenUsage
from codex_usage.parser import parse_sessions

FIXTURES = Path(__file__).parent / "fixtures"


def _write_jsonl(path: Path, events: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        for event in events:
            f.write(json.dumps(event) + "\n")


def _turn_context(
    timestamp: str, effort: str, model: str, timezone: str = "UTC", turn_id: str = "t"
) -> dict[str, Any]:
    return {
        "timestamp": timestamp,
        "type": "turn_context",
        "payload": {
            "turn_id": turn_id,
            "timezone": timezone,
            "model": model,
            "effort": effort,
        },
    }


def _token_count(timestamp: str, last: dict[str, int], total: dict[str, int] | None = None) -> dict[str, Any]:
    return {
        "timestamp": timestamp,
        "type": "event_msg",
        "payload": {
            "type": "token_count",
            "info": {
                "total_token_usage": total or last,
                "last_token_usage": last,
            },
        },
    }


def test_normal_pairing_sums_last_not_total(tmp_path: Path) -> None:
    dest = tmp_path / "2026" / "08" / "24" / "rollout-sample.jsonl"
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(FIXTURES / "sample_session.jsonl", dest)

    result = parse_sessions(tmp_path)

    assert result.files_processed == 1
    assert result.unknown_context_count == 0

    high_sol = result.buckets[BucketKey(date(2026, 8, 24), "high", "gpt-5.6-sol")]
    assert high_sol.input_tokens == 1000
    assert high_sol.total_tokens == 1050

    medium_sol = result.buckets[BucketKey(date(2026, 8, 24), "medium", "gpt-5.6-sol")]
    assert medium_sol.input_tokens == 300
    assert medium_sol.total_tokens == 320

    high_luna = result.buckets[BucketKey(date(2026, 8, 24), "high", "gpt-5.6-luna")]
    assert high_luna.input_tokens == 500
    assert high_luna.total_tokens == 580

    # Sanity: never equal to the cumulative total_token_usage field.
    assert high_luna.total_tokens != 1950


def test_effort_and_model_change_mid_file_produce_separate_buckets(tmp_path: Path) -> None:
    dest = tmp_path / "2026" / "08" / "24" / "rollout-sample.jsonl"
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(FIXTURES / "sample_session.jsonl", dest)

    result = parse_sessions(tmp_path)

    keys = set(result.buckets.keys())
    assert BucketKey(date(2026, 8, 24), "high", "gpt-5.6-sol") in keys
    assert BucketKey(date(2026, 8, 24), "medium", "gpt-5.6-sol") in keys
    assert BucketKey(date(2026, 8, 24), "high", "gpt-5.6-luna") in keys
    assert len(keys) == 3


def test_token_count_before_turn_context_is_bucketed_unknown(tmp_path: Path) -> None:
    events = [
        _token_count(
            "2026-08-24T10:00:00.000Z",
            {
                "input_tokens": 42,
                "cached_input_tokens": 0,
                "cache_write_input_tokens": 0,
                "output_tokens": 5,
                "reasoning_output_tokens": 0,
                "total_tokens": 47,
            },
        ),
        _turn_context("2026-08-24T10:01:00.000Z", "high", "gpt-5.6-sol"),
        _token_count(
            "2026-08-24T10:01:05.000Z",
            {
                "input_tokens": 100,
                "cached_input_tokens": 0,
                "cache_write_input_tokens": 0,
                "output_tokens": 10,
                "reasoning_output_tokens": 0,
                "total_tokens": 110,
            },
        ),
    ]
    _write_jsonl(tmp_path / "2026" / "08" / "24" / "rollout-truncated.jsonl", events)

    result = parse_sessions(tmp_path)

    assert result.unknown_context_count == 1
    unknown_bucket = result.buckets[BucketKey(date(2026, 8, 24), UNKNOWN, UNKNOWN)]
    assert unknown_bucket.total_tokens == 47

    known_bucket = result.buckets[BucketKey(date(2026, 8, 24), "high", "gpt-5.6-sol")]
    assert known_bucket.total_tokens == 110


def test_state_resets_between_files(tmp_path: Path) -> None:
    """turn_context is per-session; a second file must not inherit the first
    file's effort/model, so a leading token_count in file 2 is unknown too."""
    file1 = [
        _turn_context("2026-08-24T10:00:00.000Z", "high", "gpt-5.6-sol"),
        _token_count(
            "2026-08-24T10:00:05.000Z",
            {
                "input_tokens": 10,
                "cached_input_tokens": 0,
                "cache_write_input_tokens": 0,
                "output_tokens": 1,
                "reasoning_output_tokens": 0,
                "total_tokens": 11,
            },
        ),
    ]
    file2 = [
        _token_count(
            "2026-08-24T11:00:00.000Z",
            {
                "input_tokens": 20,
                "cached_input_tokens": 0,
                "cache_write_input_tokens": 0,
                "output_tokens": 2,
                "reasoning_output_tokens": 0,
                "total_tokens": 22,
            },
        ),
    ]
    _write_jsonl(tmp_path / "2026" / "08" / "24" / "rollout-a.jsonl", file1)
    _write_jsonl(tmp_path / "2026" / "08" / "24" / "rollout-b.jsonl", file2)

    result = parse_sessions(tmp_path)

    assert result.files_processed == 2
    assert result.unknown_context_count == 1
    assert result.buckets[BucketKey(date(2026, 8, 24), UNKNOWN, UNKNOWN)].total_tokens == 22
    assert result.buckets[BucketKey(date(2026, 8, 24), "high", "gpt-5.6-sol")].total_tokens == 11


def test_turns_list_matches_bucket_totals(tmp_path: Path) -> None:
    dest = tmp_path / "2026" / "08" / "24" / "rollout-sample.jsonl"
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(FIXTURES / "sample_session.jsonl", dest)

    result = parse_sessions(tmp_path)

    assert len(result.turns) == 3
    turn = result.turns[0]
    assert turn.effort == "high"
    assert turn.model == "gpt-5.6-sol"
    assert turn.usage.total_tokens == 1050

    # Summing turns per bucket key must reproduce the aggregated bucket totals.
    resummed: dict[BucketKey, TokenUsage] = defaultdict(TokenUsage)
    for t in result.turns:
        resummed[BucketKey(t.date, t.effort, t.model)] += t.usage
    assert dict(resummed) == result.buckets


def test_token_count_with_null_info_is_skipped(tmp_path: Path) -> None:
    """Real logs contain rate-limit-only token_count pings with payload.info
    explicitly null (no usage data yet) - these must not crash the parser."""
    events: list[dict[str, Any]] = [
        _turn_context("2026-08-24T10:00:00.000Z", "high", "gpt-5.6-sol"),
        {
            "timestamp": "2026-08-24T10:00:01.000Z",
            "type": "event_msg",
            "payload": {"type": "token_count", "info": None, "rate_limits": {}},
        },
        _token_count(
            "2026-08-24T10:00:05.000Z",
            {
                "input_tokens": 10,
                "cached_input_tokens": 0,
                "cache_write_input_tokens": 0,
                "output_tokens": 1,
                "reasoning_output_tokens": 0,
                "total_tokens": 11,
            },
        ),
    ]
    _write_jsonl(tmp_path / "2026" / "08" / "24" / "rollout-null-info.jsonl", events)

    result = parse_sessions(tmp_path)

    assert result.unknown_context_count == 0
    bucket = result.buckets[BucketKey(date(2026, 8, 24), "high", "gpt-5.6-sol")]
    assert bucket.total_tokens == 11


def test_local_date_bucketing_uses_turn_context_timezone(tmp_path: Path) -> None:
    """23:30 Denver time on the 24th is 05:30 UTC on the 25th - the bucket must
    use the local date, not the UTC date, per proj-start.md."""
    events = [
        _turn_context("2026-08-25T05:00:00.000Z", "high", "gpt-5.6-sol", timezone="America/Denver"),
        _token_count(
            "2026-08-25T05:30:00.000Z",
            {
                "input_tokens": 10,
                "cached_input_tokens": 0,
                "cache_write_input_tokens": 0,
                "output_tokens": 1,
                "reasoning_output_tokens": 0,
                "total_tokens": 11,
            },
        ),
    ]
    _write_jsonl(tmp_path / "2026" / "08" / "24" / "rollout-tz.jsonl", events)

    result = parse_sessions(tmp_path)

    assert BucketKey(date(2026, 8, 24), "high", "gpt-5.6-sol") in result.buckets
    assert BucketKey(date(2026, 8, 25), "high", "gpt-5.6-sol") not in result.buckets


_REPLAYED_USAGE = {
    "input_tokens": 1000,
    "cached_input_tokens": 200,
    "cache_write_input_tokens": 0,
    "output_tokens": 50,
    "reasoning_output_tokens": 10,
    "total_tokens": 1050,
}


def test_replayed_turn_across_files_is_deduped(tmp_path: Path) -> None:
    """A resumed/forked session re-logs prior turn history (same turn_id, same
    exact deltas) into a new rollout file - it must not be double-counted."""
    original = [
        _turn_context("2026-08-24T10:00:00.000Z", "high", "gpt-5.6-sol", turn_id="dup-turn"),
        _token_count("2026-08-24T10:00:05.000Z", dict(_REPLAYED_USAGE)),
    ]
    resumed = [
        # Same turn_id, identical deltas, just re-emitted moments later - a replay.
        _turn_context("2026-08-24T10:05:00.000Z", "high", "gpt-5.6-sol", turn_id="dup-turn"),
        _token_count("2026-08-24T10:05:00.100Z", dict(_REPLAYED_USAGE)),
    ]
    _write_jsonl(tmp_path / "2026" / "08" / "24" / "rollout-a.jsonl", original)
    _write_jsonl(tmp_path / "2026" / "08" / "24" / "rollout-b-resumed.jsonl", resumed)

    result = parse_sessions(tmp_path)

    bucket = result.buckets[BucketKey(date(2026, 8, 24), "high", "gpt-5.6-sol")]
    assert bucket.total_tokens == 1050  # counted once, not twice
    assert result.duplicate_turn_events_skipped == 1


def test_replayed_turn_within_single_file_is_deduped(tmp_path: Path) -> None:
    """Nested resume chains can replay a turn twice within one file's burst."""
    events = [
        _turn_context("2026-08-24T10:00:00.000Z", "high", "gpt-5.6-sol", turn_id="dup-turn"),
        _token_count("2026-08-24T10:00:00.100Z", dict(_REPLAYED_USAGE)),
        _turn_context("2026-08-24T10:00:00.101Z", "high", "gpt-5.6-sol", turn_id="dup-turn"),
        _token_count("2026-08-24T10:00:00.102Z", dict(_REPLAYED_USAGE)),
    ]
    _write_jsonl(tmp_path / "2026" / "08" / "24" / "rollout-burst.jsonl", events)

    result = parse_sessions(tmp_path)

    bucket = result.buckets[BucketKey(date(2026, 8, 24), "high", "gpt-5.6-sol")]
    assert bucket.total_tokens == 1050
    assert result.duplicate_turn_events_skipped == 1


def test_same_turn_id_with_different_deltas_is_not_deduped(tmp_path: Path) -> None:
    """A turn_id recurring with genuinely different usage (a real second
    sub-event, not a replay) must never be dropped."""
    second_usage = {**_REPLAYED_USAGE, "output_tokens": 999, "total_tokens": 1999}
    events = [
        _turn_context("2026-08-24T10:00:00.000Z", "high", "gpt-5.6-sol", turn_id="same-turn"),
        _token_count("2026-08-24T10:00:00.100Z", dict(_REPLAYED_USAGE)),
        _turn_context("2026-08-24T10:00:01.000Z", "high", "gpt-5.6-sol", turn_id="same-turn"),
        _token_count("2026-08-24T10:00:01.100Z", second_usage),
    ]
    _write_jsonl(tmp_path / "2026" / "08" / "24" / "rollout-legit-repeat.jsonl", events)

    result = parse_sessions(tmp_path)

    bucket = result.buckets[BucketKey(date(2026, 8, 24), "high", "gpt-5.6-sol")]
    assert bucket.total_tokens == 1050 + 1999
    assert result.duplicate_turn_events_skipped == 0
