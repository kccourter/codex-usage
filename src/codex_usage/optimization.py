"""The six 'observations to investigate' analyses for the Optimization sheet.

These measure; they don't prescribe - proj-start.md is explicit that the tool
should surface signal for a human to decide on, not issue directives.
"""

from __future__ import annotations

import statistics
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from codex_usage.cost import RateInfo, cost_for_usage
from codex_usage.models import ParsedUsage

#: Cap on rows emitted per finding so the sheet stays readable.
TOP_N_ROWS = 50


@dataclass(slots=True)
class OptimizationFinding:
    """One analysis' output: a short plain-English "why this matters" plus rows."""

    title: str
    explanation: str
    rows: list[dict[str, Any]] = field(default_factory=list)


def high_effort_low_output_turns(parsed: ParsedUsage, percentile: float = 25.0) -> OptimizationFinding:
    """High-effort turns whose output was tiny - the direct measurement of a
    high->medium downshift experiment on implementation work."""
    explanation = (
        "High-effort turns that produced very little output are planning-grade spend "
        "on what looks like trivial work - candidates to try at medium effort instead."
    )
    high_turns = [t for t in parsed.turns if t.effort == "high"]
    if not high_turns:
        return OptimizationFinding("High-effort, low-output turns", explanation, [])

    outputs = sorted(t.usage.output_tokens for t in high_turns)
    threshold = _percentile(outputs, percentile)
    flagged = sorted(
        (t for t in high_turns if t.usage.output_tokens <= threshold),
        key=lambda t: t.usage.output_tokens,
    )[:TOP_N_ROWS]

    rows: list[dict[str, Any]] = [
        {
            "date": t.date,
            "timestamp": t.timestamp.isoformat(),
            "model": t.model,
            "output_tokens": t.usage.output_tokens,
            "reasoning_output_tokens": t.usage.reasoning_output_tokens,
            "total_tokens": t.usage.total_tokens,
        }
        for t in flagged
    ]
    return OptimizationFinding("High-effort, low-output turns", explanation, rows)


def cost_share_by_effort(
    parsed: ParsedUsage, rates: Mapping[str, RateInfo], fallback_rate: float
) -> OptimizationFinding:
    explanation = "Share of total spend attributable to each reasoning effort tier."
    cost_by_effort: dict[str, float] = {}
    for key, usage in parsed.buckets.items():
        cost = cost_for_usage(usage, key.model, rates, fallback_rate)
        cost_by_effort[key.effort] = cost_by_effort.get(key.effort, 0.0) + cost
    total_cost = sum(cost_by_effort.values())

    rows: list[dict[str, Any]] = [
        {"effort": effort, "cost_usd": cost, "share_pct": (cost / total_cost * 100) if total_cost else 0.0}
        for effort, cost in sorted(cost_by_effort.items(), key=lambda kv: -kv[1])
    ]
    return OptimizationFinding("Cost share by effort", explanation, rows)


def cache_hit_ratio_dips(parsed: ParsedUsage, drop_threshold_pct: float = 15.0) -> OptimizationFinding:
    explanation = (
        "Days where the cache-read/input ratio drops sharply below the label's typical "
        "ratio are disproportionately expensive - often context churn, new large files, "
        "or cache misses worth investigating."
    )
    daily = parsed.by_date()
    ratios: dict[date, float] = {
        d: usage.cached_input_tokens / usage.input_tokens for d, usage in daily.items() if usage.input_tokens > 0
    }
    if not ratios:
        return OptimizationFinding("Cache-hit ratio dips", explanation, [])

    median_ratio = statistics.median(ratios.values())
    rows: list[dict[str, Any]] = [
        {
            "date": d,
            "cache_hit_ratio_pct": ratio * 100,
            "label_median_pct": median_ratio * 100,
            "delta_pct_points": (ratio - median_ratio) * 100,
        }
        for d, ratio in sorted(ratios.items())
        if (median_ratio - ratio) * 100 >= drop_threshold_pct
    ]
    return OptimizationFinding("Cache-hit ratio dips", explanation, rows)


def cost_per_active_day_outliers(
    parsed: ParsedUsage,
    rates: Mapping[str, RateInfo],
    fallback_rate: float,
    multiplier: float = 1.5,
) -> OptimizationFinding:
    explanation = "Active days well above the label's typical daily spend - worth a look at what drove them."
    daily_cost = _daily_cost(parsed, rates, fallback_rate)
    if not daily_cost:
        return OptimizationFinding("Cost-per-active-day outliers", explanation, [])

    median_cost = statistics.median(daily_cost.values())
    threshold = median_cost * multiplier
    rows: list[dict[str, Any]] = [
        {
            "date": d,
            "cost_usd": cost,
            "label_median_cost_usd": median_cost,
            "vs_median_pct": ((cost / median_cost - 1) * 100) if median_cost else 0.0,
        }
        for d, cost in sorted(daily_cost.items(), key=lambda kv: -kv[1])
        if cost > threshold
    ]
    return OptimizationFinding("Cost-per-active-day outliers", explanation, rows)


def weekend_offhours_spend(
    parsed: ParsedUsage, rates: Mapping[str, RateInfo], fallback_rate: float
) -> OptimizationFinding:
    explanation = "Weekend spend, surfaced without judgment - may be fine, may be a signal worth a look."
    daily_cost = _daily_cost(parsed, rates, fallback_rate)
    daily_tokens = {d: usage.total_tokens for d, usage in parsed.by_date().items()}

    rows: list[dict[str, Any]] = [
        {"date": d, "cost_usd": daily_cost[d], "total_tokens": daily_tokens[d]}
        for d in sorted(daily_cost)
        if d.weekday() >= 5 and daily_tokens.get(d, 0) > 0
    ]
    return OptimizationFinding("Weekend / off-hours spend", explanation, rows)


def model_mix_cost_share(
    parsed: ParsedUsage, rates: Mapping[str, RateInfo], fallback_rate: float
) -> OptimizationFinding:
    explanation = (
        "Share of spend by model. A large share on the most expensive model tier is worth "
        "checking against whether a cheaper model would plausibly have sufficed for that work."
    )
    cost_by_model: dict[str, float] = {}
    for key, usage in parsed.buckets.items():
        cost = cost_for_usage(usage, key.model, rates, fallback_rate)
        cost_by_model[key.model] = cost_by_model.get(key.model, 0.0) + cost
    total_cost = sum(cost_by_model.values())

    rows: list[dict[str, Any]] = [
        {"model": model, "cost_usd": cost, "share_pct": (cost / total_cost * 100) if total_cost else 0.0}
        for model, cost in sorted(cost_by_model.items(), key=lambda kv: -kv[1])
    ]
    return OptimizationFinding("Model mix cost", explanation, rows)


def build_optimization_report(
    parsed: ParsedUsage, rates: Mapping[str, RateInfo], fallback_rate: float
) -> list[OptimizationFinding]:
    return [
        high_effort_low_output_turns(parsed),
        cost_share_by_effort(parsed, rates, fallback_rate),
        cache_hit_ratio_dips(parsed),
        cost_per_active_day_outliers(parsed, rates, fallback_rate),
        weekend_offhours_spend(parsed, rates, fallback_rate),
        model_mix_cost_share(parsed, rates, fallback_rate),
    ]


def _daily_cost(parsed: ParsedUsage, rates: Mapping[str, RateInfo], fallback_rate: float) -> dict[date, float]:
    daily_cost: dict[date, float] = {}
    for key, usage in parsed.buckets.items():
        cost = cost_for_usage(usage, key.model, rates, fallback_rate)
        daily_cost[key.date] = daily_cost.get(key.date, 0.0) + cost
    return daily_cost


def _percentile(sorted_values: list[int], percentile: float) -> float:
    """Nearest-rank percentile of an already-sorted list of ints."""
    if not sorted_values:
        return 0.0
    index = max(0, min(len(sorted_values) - 1, round(percentile / 100 * (len(sorted_values) - 1))))
    return float(sorted_values[index])
