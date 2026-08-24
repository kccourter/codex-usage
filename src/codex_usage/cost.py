"""Derive per-model $/token rates and apply them to parsed token buckets.

The raw session logs carry no dollar costs, and ccusage reports cost only at
the *day* level, not per model. A per-model rate is therefore recovered by
ordinary least squares: regressing each day's `costUSD` against that day's
per-model token totals, across every day at once. With enough days - and
enough days where the model mix differs - this identifies each model's rate
far more accurately than only using days with a single model (verified: OLS
across kc's 34 days landed the reconstructed cost within ~0.6% of the ccusage
total, vs ~6% for a single-model-day-only heuristic). Every rate is tagged
with its `source` so the Summary sheet can show which rates were used, per
proj-start.md.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

import numpy as np

from codex_usage.ccusage import CcusageReport
from codex_usage.models import TokenUsage

#: USD per token overrides for models ccusage doesn't cover (or known-wrong
#: derived rates). Keyed by model id exactly as it appears in the logs.
CONFIG_RATE_OVERRIDES: dict[str, float] = {}

SOURCE_REGRESSION = "ccusage-ols-regression"
SOURCE_BLENDED_FALLBACK = "ccusage-blended-fallback"
SOURCE_CONFIG_OVERRIDE = "config-override"


@dataclass(frozen=True, slots=True)
class RateInfo:
    model: str
    rate_per_token: float
    source: str


def derive_model_rates(
    report: CcusageReport, overrides: Mapping[str, float] | None = None
) -> dict[str, RateInfo]:
    """Build a model -> RateInfo table for one label's ccusage report."""
    models = sorted(report.model_token_totals())
    blended_rate = report.total_cost_usd / report.total_tokens if report.total_tokens else 0.0

    rates: dict[str, RateInfo] = {}
    if models and report.days:
        solved = _solve_rates_by_regression(report, models)
        for model, rate in zip(models, solved, strict=True):
            if rate >= 0:
                rates[model] = RateInfo(model=model, rate_per_token=float(rate), source=SOURCE_REGRESSION)
            else:
                # Regression can produce a negative rate for a model whose usage
                # barely varies independently of the others; a negative $/token
                # is nonsensical, so fall back to the blended rate for it.
                rates[model] = RateInfo(model=model, rate_per_token=blended_rate, source=SOURCE_BLENDED_FALLBACK)

    for model, rate in (overrides or CONFIG_RATE_OVERRIDES).items():
        rates[model] = RateInfo(model=model, rate_per_token=rate, source=SOURCE_CONFIG_OVERRIDE)

    return rates


def _solve_rates_by_regression(report: CcusageReport, models: list[str]) -> np.ndarray:
    coefficients = np.zeros((len(report.days), len(models)))
    costs = np.zeros(len(report.days))
    for day_idx, day in enumerate(report.days):
        costs[day_idx] = day.cost_usd
        for model_idx, model in enumerate(models):
            model_day = day.models.get(model)
            if model_day is not None:
                coefficients[day_idx, model_idx] = model_day.total_tokens

    solved_rates, _residuals, _rank, _singular_values = np.linalg.lstsq(coefficients, costs, rcond=None)
    return solved_rates


def cost_for_usage(usage: TokenUsage, model: str, rates: Mapping[str, RateInfo], fallback_rate: float = 0.0) -> float:
    """USD cost of `usage`, using `model`'s rate if known, else `fallback_rate`."""
    rate_info = rates.get(model)
    rate = rate_info.rate_per_token if rate_info is not None else fallback_rate
    return usage.total_tokens * rate
