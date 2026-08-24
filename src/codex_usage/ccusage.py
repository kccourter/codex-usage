"""Load and normalize `ccusage codex daily --breakdown --json` output.

Used only as a reconciliation cross-check and as a cost-rate source (see
cost.py) - the raw session logs remain the source of truth for the
effort/model split, since ccusage carries no reasoning-effort field.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any


@dataclass(slots=True)
class CcusageModelDay:
    input_tokens: int
    output_tokens: int
    reasoning_output_tokens: int
    cache_read_tokens: int
    cache_creation_tokens: int
    total_tokens: int
    is_fallback: bool


@dataclass(slots=True)
class CcusageDay:
    date: date
    cost_usd: float
    input_tokens: int
    output_tokens: int
    reasoning_output_tokens: int
    cache_read_tokens: int
    cache_creation_tokens: int
    total_tokens: int
    models: dict[str, CcusageModelDay]


@dataclass(slots=True)
class CcusageReport:
    """One user's ccusage export, keyed by the `--ccusage label=path` label."""

    label: str
    days: list[CcusageDay] = field(default_factory=list)
    total_cost_usd: float = 0.0
    total_tokens: int = 0

    def by_date(self) -> dict[date, CcusageDay]:
        return {day.date: day for day in self.days}

    def model_token_totals(self) -> dict[str, int]:
        """Sum of total_tokens per model across all days.

        ccusage only reports cost at the day level, not per model, so this is
        the regressor cost.py uses to estimate a per-model $/token rate.
        """
        totals: dict[str, int] = {}
        for day in self.days:
            for model, usage in day.models.items():
                totals[model] = totals.get(model, 0) + usage.total_tokens
        return totals


def load_ccusage(label: str, path: Path) -> CcusageReport:
    """Load one ccusage JSON export for `label`.

    Trusts the top-level `totals` block (matches the reference figures in
    proj-start.md) over resumming `daily`, though in well-formed exports they
    agree.
    """
    raw: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    days = [_parse_day(entry) for entry in raw.get("daily", [])]
    totals = raw.get("totals", {})
    total_cost_usd = float(totals.get("costUSD", sum(d.cost_usd for d in days)))
    total_tokens = int(totals.get("totalTokens", sum(d.total_tokens for d in days)))
    return CcusageReport(label=label, days=days, total_cost_usd=total_cost_usd, total_tokens=total_tokens)


def _parse_day(entry: dict[str, Any]) -> CcusageDay:
    models = {
        model_id: _parse_model_day(model_entry) for model_id, model_entry in entry.get("models", {}).items()
    }
    return CcusageDay(
        date=date.fromisoformat(entry["date"]),
        cost_usd=float(entry.get("costUSD", 0.0)),
        input_tokens=int(entry.get("inputTokens", 0)),
        output_tokens=int(entry.get("outputTokens", 0)),
        reasoning_output_tokens=int(entry.get("reasoningOutputTokens", 0)),
        cache_read_tokens=int(entry.get("cacheReadTokens", 0)),
        cache_creation_tokens=int(entry.get("cacheCreationTokens", 0)),
        total_tokens=int(entry.get("totalTokens", 0)),
        models=models,
    )


def _parse_model_day(entry: dict[str, Any]) -> CcusageModelDay:
    return CcusageModelDay(
        input_tokens=int(entry.get("inputTokens", 0)),
        output_tokens=int(entry.get("outputTokens", 0)),
        reasoning_output_tokens=int(entry.get("reasoningOutputTokens", 0)),
        cache_read_tokens=int(entry.get("cacheReadTokens", 0)),
        cache_creation_tokens=int(entry.get("cacheCreationTokens", 0)),
        total_tokens=int(entry.get("totalTokens", 0)),
        is_fallback=bool(entry.get("isFallback", False)),
    )
