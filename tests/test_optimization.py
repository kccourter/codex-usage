from __future__ import annotations

import math
from datetime import UTC, date, datetime

from codex_usage.cost import RateInfo
from codex_usage.models import BucketKey, ParsedUsage, TokenUsage, TurnRecord
from codex_usage.optimization import (
    build_optimization_report,
    cache_hit_ratio_dips,
    cost_per_active_day_outliers,
    cost_share_by_effort,
    high_effort_low_output_turns,
    model_mix_cost_share,
    weekend_offhours_spend,
)

_RATES = {"model-a": RateInfo(model="model-a", rate_per_token=0.01, source="test")}


def _turn(day: date, effort: str, output_tokens: int, model: str = "model-a") -> TurnRecord:
    usage = TokenUsage(input_tokens=100, output_tokens=output_tokens, total_tokens=100 + output_tokens)
    return TurnRecord(
        timestamp=datetime(day.year, day.month, day.day, tzinfo=UTC),
        date=day,
        effort=effort,
        model=model,
        usage=usage,
    )


def _parsed_from_turns(turns: list[TurnRecord]) -> ParsedUsage:
    parsed = ParsedUsage()
    for t in turns:
        parsed.turns.append(t)
        key = BucketKey(t.date, t.effort, t.model)
        parsed.buckets.setdefault(key, TokenUsage())
        parsed.buckets[key] += t.usage
    return parsed


def test_high_effort_low_output_turns_flags_bottom_percentile() -> None:
    day = date(2026, 8, 1)
    turns = [_turn(day, "high", out) for out in (1, 2, 3, 100, 200)]
    parsed = _parsed_from_turns(turns)

    finding = high_effort_low_output_turns(parsed, percentile=25.0)

    assert finding.rows
    flagged_outputs = [row["output_tokens"] for row in finding.rows]
    assert 1 in flagged_outputs
    assert 200 not in flagged_outputs


def test_high_effort_low_output_turns_ignores_non_high_effort() -> None:
    day = date(2026, 8, 1)
    turns = [_turn(day, "medium", 1), _turn(day, "low", 1)]
    parsed = _parsed_from_turns(turns)

    finding = high_effort_low_output_turns(parsed)

    assert finding.rows == []


def test_cost_share_by_effort_sums_to_roughly_100_pct() -> None:
    day = date(2026, 8, 1)
    turns = [_turn(day, "high", 10), _turn(day, "medium", 10)]
    parsed = _parsed_from_turns(turns)

    finding = cost_share_by_effort(parsed, _RATES, fallback_rate=0.0)

    total_share = sum(row["share_pct"] for row in finding.rows)
    assert math.isclose(total_share, 100.0)


def test_cache_hit_ratio_dips_flags_days_below_threshold() -> None:
    parsed = ParsedUsage()
    # Five days at a 90% cache-hit ratio, one day cratering to 20%.
    for i in range(5):
        day = date(2026, 8, 1 + i)
        key = BucketKey(day, "high", "model-a")
        usage = TokenUsage(input_tokens=100, cached_input_tokens=90, total_tokens=100)
        parsed.buckets[key] = usage
    bad_day = date(2026, 8, 10)
    parsed.buckets[BucketKey(bad_day, "high", "model-a")] = TokenUsage(
        input_tokens=100, cached_input_tokens=20, total_tokens=100
    )

    finding = cache_hit_ratio_dips(parsed, drop_threshold_pct=15.0)

    flagged_dates = {row["date"] for row in finding.rows}
    assert bad_day in flagged_dates
    assert date(2026, 8, 1) not in flagged_dates


def test_cost_per_active_day_outliers_flags_above_multiplier() -> None:
    parsed = ParsedUsage()
    for i in range(5):
        day = date(2026, 8, 1 + i)
        parsed.buckets[BucketKey(day, "high", "model-a")] = TokenUsage(total_tokens=100)
    spike_day = date(2026, 8, 20)
    parsed.buckets[BucketKey(spike_day, "high", "model-a")] = TokenUsage(total_tokens=1000)

    finding = cost_per_active_day_outliers(parsed, _RATES, fallback_rate=0.0, multiplier=1.5)

    flagged_dates = {row["date"] for row in finding.rows}
    assert spike_day in flagged_dates
    assert date(2026, 8, 1) not in flagged_dates


def test_weekend_offhours_spend_only_includes_active_weekend_days() -> None:
    saturday = date(2026, 8, 22)  # weekend
    monday = date(2026, 8, 24)  # weekday
    parsed = ParsedUsage()
    parsed.buckets[BucketKey(saturday, "high", "model-a")] = TokenUsage(total_tokens=100)
    parsed.buckets[BucketKey(monday, "high", "model-a")] = TokenUsage(total_tokens=100)

    finding = weekend_offhours_spend(parsed, _RATES, fallback_rate=0.0)

    flagged_dates = {row["date"] for row in finding.rows}
    assert flagged_dates == {saturday}


def test_model_mix_cost_share_sums_to_roughly_100_pct() -> None:
    day = date(2026, 8, 1)
    parsed = ParsedUsage()
    parsed.buckets[BucketKey(day, "high", "model-a")] = TokenUsage(total_tokens=100)
    parsed.buckets[BucketKey(day, "high", "model-b")] = TokenUsage(total_tokens=200)
    rates = {
        "model-a": RateInfo(model="model-a", rate_per_token=0.01, source="test"),
        "model-b": RateInfo(model="model-b", rate_per_token=0.02, source="test"),
    }

    finding = model_mix_cost_share(parsed, rates, fallback_rate=0.0)

    total_share = sum(row["share_pct"] for row in finding.rows)
    assert math.isclose(total_share, 100.0)


def test_build_optimization_report_returns_six_findings() -> None:
    day = date(2026, 8, 1)
    parsed = _parsed_from_turns([_turn(day, "high", 5)])

    report = build_optimization_report(parsed, _RATES, fallback_rate=0.0)

    assert len(report) == 6
    assert all(f.explanation for f in report)


def test_empty_parsed_usage_produces_no_rows_without_crashing() -> None:
    parsed = ParsedUsage()
    report = build_optimization_report(parsed, {}, fallback_rate=0.0)
    assert len(report) == 6
    assert all(f.rows == [] for f in report)
