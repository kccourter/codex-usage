from __future__ import annotations

import math
from datetime import date
from pathlib import Path

from codex_usage.ccusage import CcusageDay, CcusageModelDay, CcusageReport, load_ccusage
from codex_usage.cost import (
    SOURCE_BLENDED_FALLBACK,
    SOURCE_CONFIG_OVERRIDE,
    SOURCE_REGRESSION,
    cost_for_usage,
    derive_model_rates,
)
from codex_usage.models import TokenUsage


def _model_day(total_tokens: int) -> CcusageModelDay:
    return CcusageModelDay(
        input_tokens=total_tokens,
        output_tokens=0,
        reasoning_output_tokens=0,
        cache_read_tokens=0,
        cache_creation_tokens=0,
        total_tokens=total_tokens,
        is_fallback=False,
    )


def _day(day: date, cost_usd: float, models: dict[str, CcusageModelDay]) -> CcusageDay:
    total_tokens = sum(m.total_tokens for m in models.values())
    return CcusageDay(
        date=day,
        cost_usd=cost_usd,
        input_tokens=total_tokens,
        output_tokens=0,
        reasoning_output_tokens=0,
        cache_read_tokens=0,
        cache_creation_tokens=0,
        total_tokens=total_tokens,
        models=models,
    )


def test_single_model_day_gives_exact_rate() -> None:
    days = [_day(date(2026, 8, 1), cost_usd=10.0, models={"model-a": _model_day(1000)})]
    report = CcusageReport(label="kc", days=days, total_cost_usd=10.0, total_tokens=1000)

    rates = derive_model_rates(report)

    assert rates["model-a"].source == SOURCE_REGRESSION
    assert math.isclose(rates["model-a"].rate_per_token, 0.01)


def test_regression_recovers_distinct_rates_from_mixed_days() -> None:
    # model-a is 1c/token, model-b is 2c/token; every day mixes them in a
    # different ratio, so OLS across the days should recover both exactly.
    days = [
        _day(date(2026, 8, 1), cost_usd=1000 * 0.01 + 1000 * 0.02, models={"model-a": _model_day(1000), "model-b": _model_day(1000)}),
        _day(date(2026, 8, 2), cost_usd=2000 * 0.01 + 500 * 0.02, models={"model-a": _model_day(2000), "model-b": _model_day(500)}),
        _day(date(2026, 8, 3), cost_usd=500 * 0.01 + 2000 * 0.02, models={"model-a": _model_day(500), "model-b": _model_day(2000)}),
    ]
    total_cost = sum(d.cost_usd for d in days)
    total_tokens = sum(d.total_tokens for d in days)
    report = CcusageReport(label="kc", days=days, total_cost_usd=total_cost, total_tokens=total_tokens)

    rates = derive_model_rates(report)

    assert rates["model-a"].source == SOURCE_REGRESSION
    assert rates["model-b"].source == SOURCE_REGRESSION
    assert math.isclose(rates["model-a"].rate_per_token, 0.01, abs_tol=1e-6)
    assert math.isclose(rates["model-b"].rate_per_token, 0.02, abs_tol=1e-6)


def test_negative_regression_rate_falls_back_to_blended_rate() -> None:
    # Contrived so OLS assigns model-a a negative $/token (its usage rises
    # while cost falls) - a negative rate is nonsensical, so it must fall
    # back to the blended rate instead of being written into the workbook.
    days = [
        _day(date(2026, 8, 1), cost_usd=1.0, models={"model-a": _model_day(100), "model-b": _model_day(100)}),
        _day(date(2026, 8, 2), cost_usd=0.5, models={"model-a": _model_day(200), "model-b": _model_day(100)}),
        _day(date(2026, 8, 3), cost_usd=0.2, models={"model-a": _model_day(300), "model-b": _model_day(100)}),
    ]
    total_cost = sum(d.cost_usd for d in days)
    total_tokens = sum(d.total_tokens for d in days)
    report = CcusageReport(label="kc", days=days, total_cost_usd=total_cost, total_tokens=total_tokens)

    rates = derive_model_rates(report)

    assert rates["model-a"].source == SOURCE_BLENDED_FALLBACK
    assert rates["model-a"].rate_per_token == total_cost / total_tokens


def test_config_overrides_take_precedence() -> None:
    days = [_day(date(2026, 8, 1), cost_usd=10.0, models={"model-a": _model_day(1000)})]
    report = CcusageReport(label="kc", days=days, total_cost_usd=10.0, total_tokens=1000)

    rates = derive_model_rates(report, overrides={"model-a": 0.5})

    assert rates["model-a"].source == SOURCE_CONFIG_OVERRIDE
    assert rates["model-a"].rate_per_token == 0.5


def test_cost_for_usage_multiplies_by_model_rate() -> None:
    days = [_day(date(2026, 8, 1), cost_usd=10.0, models={"model-a": _model_day(1000)})]
    report = CcusageReport(label="kc", days=days, total_cost_usd=10.0, total_tokens=1000)
    rates = derive_model_rates(report)

    usage = TokenUsage(total_tokens=500)
    assert math.isclose(cost_for_usage(usage, "model-a", rates), 5.0)


def test_cost_for_usage_unknown_model_uses_fallback_rate() -> None:
    usage = TokenUsage(total_tokens=200)
    assert cost_for_usage(usage, "some-unseen-model", rates={}, fallback_rate=0.02) == 4.0


def test_no_tokens_produces_empty_rate_table() -> None:
    report = CcusageReport(label="kc", days=[], total_cost_usd=0.0, total_tokens=0)
    rates = derive_model_rates(report)
    assert rates == {}


def test_real_kc_data_reconciles_within_two_percent() -> None:
    """Regression-derived rates, applied back to ccusage's own per-model token
    totals, should reproduce the actual total cost closely - this is the same
    property the CLI's cost reconciliation check relies on."""
    data_path = Path(__file__).parent.parent / "data" / "kc-codex-usage.json"
    report = load_ccusage("kc", data_path)
    rates = derive_model_rates(report)

    reconstructed_cost = sum(
        cost_for_usage(TokenUsage(total_tokens=usage.total_tokens), model, rates)
        for model, usage in ((m, u) for day in report.days for m, u in day.models.items())
    )
    drift_pct = abs(reconstructed_cost - report.total_cost_usd) / report.total_cost_usd * 100
    assert drift_pct < 2.0
