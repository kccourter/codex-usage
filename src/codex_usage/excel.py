"""Render one or more labels' analysis into a 5-sheet Excel workbook.

Sheets: Summary, Daily, By Effort, By Model, Optimization - see proj-start.md
for the column/formatting spec this follows.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.worksheet.worksheet import Worksheet

from codex_usage.ccusage import CcusageReport
from codex_usage.cost import RateInfo, cost_for_usage
from codex_usage.fto import DayFlags
from codex_usage.models import UNKNOWN, BucketKey, ParsedUsage, TokenUsage
from codex_usage.optimization import OptimizationFinding
from codex_usage.reconcile import DriftCheck

_HEADER_FONT = Font(bold=True)
_HEADER_FILL = PatternFill(start_color="DDDDDD", end_color="DDDDDD", fill_type="solid")
_TITLE_FONT = Font(bold=True, size=12)
_EXPLANATION_FONT = Font(italic=True, color="666666")

_FLAG_FILL_WEEKDAY_ZERO = PatternFill(start_color="F8CBAD", end_color="F8CBAD", fill_type="solid")
_FLAG_FILL_WEEKEND_ACTIVE = PatternFill(start_color="FCE4D6", end_color="FCE4D6", fill_type="solid")
_FLAG_FILL_FTO = PatternFill(start_color="D9E1F2", end_color="D9E1F2", fill_type="solid")

_KNOWN_EFFORTS = ("high", "medium", "low")


@dataclass(slots=True)
class LabelReport:
    """Everything needed to render one label's rows across all five sheets."""

    label: str
    parsed: ParsedUsage
    calendar: list[DayFlags]
    rates: dict[str, RateInfo]
    fallback_rate: float
    ccusage: CcusageReport | None = None
    drift_checks: list[DriftCheck] = field(default_factory=list)
    optimization: list[OptimizationFinding] = field(default_factory=list)


def write_workbook(reports: list[LabelReport], out_path: Path) -> None:
    wb = Workbook()
    default_sheet = wb.active
    if default_sheet is not None:
        wb.remove(default_sheet)

    _write_summary_sheet(wb.create_sheet("Summary"), reports)
    _write_daily_sheet(wb.create_sheet("Daily"), reports)
    _write_by_effort_sheet(wb.create_sheet("By Effort"), reports)
    _write_by_model_sheet(wb.create_sheet("By Model"), reports)
    _write_optimization_sheet(wb.create_sheet("Optimization"), reports)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out_path)


# --------------------------------------------------------------------------
# Summary
# --------------------------------------------------------------------------


def _write_summary_sheet(ws: Worksheet, reports: list[LabelReport]) -> None:
    headers = [
        "label",
        "total_cost_usd",
        "total_tokens",
        "active_days",
        "cost_per_active_day_usd",
        "cache_hit_rate_pct",
        "high_share_pct",
        "medium_share_pct",
        "unknown_context_count",
        "duplicate_turn_events_skipped",
        "parsed_tokens",
        "ccusage_tokens",
        "token_drift_pct",
        "parsed_cost_usd",
        "ccusage_cost_usd",
        "cost_drift_pct",
        "rates_used",
    ]
    rows: list[dict[str, Any]] = []
    for report in reports:
        parsed = report.parsed
        total = parsed.total()
        by_effort = parsed.by_effort()
        active_days = len({key.date for key in parsed.buckets})
        cost_by_effort = _cost_grouped(parsed, report.rates, report.fallback_rate, lambda k: k.effort)
        total_cost = sum(cost_by_effort.values())
        cache_hit_rate = total.cached_input_tokens / total.input_tokens if total.input_tokens else 0.0

        token_drift = next((c for c in report.drift_checks if c.metric == "tokens"), None)
        cost_drift = next((c for c in report.drift_checks if c.metric == "cost_usd"), None)

        rows.append(
            {
                "label": report.label,
                "total_cost_usd": total_cost,
                "total_tokens": total.total_tokens,
                "active_days": active_days,
                "cost_per_active_day_usd": (total_cost / active_days) if active_days else 0.0,
                "cache_hit_rate_pct": cache_hit_rate * 100,
                "high_share_pct": _share_pct(by_effort.get("high"), total),
                "medium_share_pct": _share_pct(by_effort.get("medium"), total),
                "unknown_context_count": parsed.unknown_context_count,
                "duplicate_turn_events_skipped": parsed.duplicate_turn_events_skipped,
                "parsed_tokens": token_drift.parsed_value if token_drift else None,
                "ccusage_tokens": token_drift.reference_value if token_drift else None,
                "token_drift_pct": token_drift.drift_pct if token_drift else None,
                "parsed_cost_usd": cost_drift.parsed_value if cost_drift else None,
                "ccusage_cost_usd": cost_drift.reference_value if cost_drift else None,
                "cost_drift_pct": cost_drift.drift_pct if cost_drift else None,
                "rates_used": _rates_note(report.rates),
            }
        )

    _write_table(ws, 1, headers, rows)
    _finalize_sheet(ws, headers, freeze_header_row=1)


def _share_pct(usage: TokenUsage | None, total: TokenUsage) -> float:
    if usage is None or total.total_tokens == 0:
        return 0.0
    return usage.total_tokens / total.total_tokens * 100


def _rates_note(rates: Mapping[str, RateInfo]) -> str:
    if not rates:
        return "no ccusage rates available"
    return "; ".join(f"{model}={info.source}" for model, info in sorted(rates.items()))


# --------------------------------------------------------------------------
# Daily
# --------------------------------------------------------------------------


def _write_daily_sheet(ws: Worksheet, reports: list[LabelReport]) -> None:
    headers = [
        "label",
        "date",
        "weekday",
        "tokens_high",
        "tokens_medium",
        "tokens_low",
        "tokens_other",
        "tokens_unknown",
        "model_breakdown",
        "total_tokens",
        "cost_usd",
        "flags",
    ]
    rows: list[dict[str, Any]] = []
    for report in reports:
        parsed = report.parsed
        daily_effort = _grouped_tokens(parsed, lambda k: k.date, lambda k: k.effort)
        daily_model = _grouped_tokens(parsed, lambda k: k.date, lambda k: k.model)
        daily_cost = _cost_grouped(parsed, report.rates, report.fallback_rate, lambda k: k.date)

        for day_flags in report.calendar:
            effort_totals = daily_effort.get(day_flags.date, {})
            other = sum(v for k, v in effort_totals.items() if k not in (*_KNOWN_EFFORTS, UNKNOWN))
            model_totals = daily_model.get(day_flags.date, {})
            total_tokens = sum(effort_totals.values())

            rows.append(
                {
                    "label": report.label,
                    "date": day_flags.date,
                    "weekday": day_flags.date.strftime("%A"),
                    "tokens_high": effort_totals.get("high", 0),
                    "tokens_medium": effort_totals.get("medium", 0),
                    "tokens_low": effort_totals.get("low", 0),
                    "tokens_other": other,
                    "tokens_unknown": effort_totals.get(UNKNOWN, 0),
                    "model_breakdown": _format_model_breakdown(model_totals),
                    "total_tokens": total_tokens,
                    "cost_usd": daily_cost.get(day_flags.date, 0.0),
                    "flags": _format_flags(day_flags),
                }
            )

    _write_table(ws, 1, headers, rows)
    _apply_flag_fills(ws, headers, rows)
    _finalize_sheet(ws, headers, freeze_header_row=1)


def _format_model_breakdown(model_totals: dict[str, int]) -> str:
    if not model_totals:
        return ""
    ordered = sorted(model_totals.items(), key=lambda kv: -kv[1])
    return "; ".join(f"{model}: {tokens:,}" for model, tokens in ordered)


def _format_flags(day_flags: DayFlags) -> str:
    parts = []
    if day_flags.is_weekday_zero:
        parts.append("\U0001f534")  # red circle
    if day_flags.is_weekend_active:
        parts.append("\U0001f7e0")  # orange circle
    if day_flags.is_fto:
        parts.append("\U0001f7e6")  # blue square
    return " ".join(parts)


def _apply_flag_fills(ws: Worksheet, headers: list[str], rows: list[dict[str, Any]]) -> None:
    flags_col = headers.index("flags") + 1
    for row_idx, row in enumerate(rows, start=2):
        flags = row.get("flags", "")
        if "\U0001f534" in flags:
            fill = _FLAG_FILL_WEEKDAY_ZERO
        elif "\U0001f7e0" in flags:
            fill = _FLAG_FILL_WEEKEND_ACTIVE
        elif "\U0001f7e6" in flags:
            fill = _FLAG_FILL_FTO
        else:
            continue
        ws.cell(row=row_idx, column=flags_col).fill = fill


# --------------------------------------------------------------------------
# By Effort / By Model
# --------------------------------------------------------------------------


def _write_by_effort_sheet(ws: Worksheet, reports: list[LabelReport]) -> None:
    headers = ["label", "effort", "total_tokens", "cost_usd", "share_pct", "output_tokens_per_dollar"]
    rows: list[dict[str, Any]] = []
    for report in reports:
        by_effort = report.parsed.by_effort()
        cost_by_effort = _cost_grouped(report.parsed, report.rates, report.fallback_rate, lambda k: k.effort)
        total_cost = sum(cost_by_effort.values())
        for effort, usage in sorted(by_effort.items(), key=lambda kv: -kv[1].total_tokens):
            cost = cost_by_effort.get(effort, 0.0)
            rows.append(
                {
                    "label": report.label,
                    "effort": effort,
                    "total_tokens": usage.total_tokens,
                    "cost_usd": cost,
                    "share_pct": (cost / total_cost * 100) if total_cost else 0.0,
                    "output_tokens_per_dollar": (usage.output_tokens / cost) if cost else 0.0,
                }
            )
    _write_table(ws, 1, headers, rows)
    _finalize_sheet(ws, headers, freeze_header_row=1)


def _write_by_model_sheet(ws: Worksheet, reports: list[LabelReport]) -> None:
    headers = ["label", "model", "total_tokens", "cost_usd", "share_pct", "rate_source", "is_fallback"]
    rows: list[dict[str, Any]] = []
    for report in reports:
        by_model = report.parsed.by_model()
        cost_by_model = _cost_grouped(report.parsed, report.rates, report.fallback_rate, lambda k: k.model)
        total_cost = sum(cost_by_model.values())
        fallback_models = _fallback_models(report.ccusage)
        for model, usage in sorted(by_model.items(), key=lambda kv: -kv[1].total_tokens):
            cost = cost_by_model.get(model, 0.0)
            rate_info = report.rates.get(model)
            rows.append(
                {
                    "label": report.label,
                    "model": model,
                    "total_tokens": usage.total_tokens,
                    "cost_usd": cost,
                    "share_pct": (cost / total_cost * 100) if total_cost else 0.0,
                    "rate_source": rate_info.source if rate_info else "n/a",
                    "is_fallback": "yes" if model in fallback_models else "no",
                }
            )
    _write_table(ws, 1, headers, rows)
    _finalize_sheet(ws, headers, freeze_header_row=1)


def _fallback_models(ccusage: CcusageReport | None) -> set[str]:
    if ccusage is None:
        return set()
    return {model for day in ccusage.days for model, usage in day.models.items() if usage.is_fallback}


# --------------------------------------------------------------------------
# Optimization
# --------------------------------------------------------------------------


def _write_optimization_sheet(ws: Worksheet, reports: list[LabelReport]) -> None:
    row = 1
    max_cols = 1
    for report in reports:
        title_cell = ws.cell(row=row, column=1, value=f"Label: {report.label}")
        title_cell.font = _TITLE_FONT
        row += 2

        for finding in report.optimization:
            title_cell = ws.cell(row=row, column=1, value=finding.title)
            title_cell.font = _TITLE_FONT
            row += 1
            explanation_cell = ws.cell(row=row, column=1, value=finding.explanation)
            explanation_cell.font = _EXPLANATION_FONT
            row += 1

            if finding.rows:
                headers = list(finding.rows[0].keys())
                row = _write_table(ws, row, headers, finding.rows)
                max_cols = max(max_cols, len(headers))
            else:
                ws.cell(row=row, column=1, value="(no rows flagged)")
                row += 1
            row += 1

    for col_idx in range(1, max_cols + 1):
        ws.column_dimensions[_column_letter(col_idx)].width = 22


# --------------------------------------------------------------------------
# Shared helpers
# --------------------------------------------------------------------------


def _grouped_tokens[K](
    parsed: ParsedUsage,
    outer_key_fn: Callable[[BucketKey], K],
    inner_key_fn: Callable[[BucketKey], str],
) -> dict[K, dict[str, int]]:
    grouped: dict[K, dict[str, int]] = {}
    for key, usage in parsed.buckets.items():
        outer = grouped.setdefault(outer_key_fn(key), {})
        inner_key = inner_key_fn(key)
        outer[inner_key] = outer.get(inner_key, 0) + usage.total_tokens
    return grouped


def _cost_grouped[K](
    parsed: ParsedUsage,
    rates: Mapping[str, RateInfo],
    fallback_rate: float,
    key_fn: Callable[[BucketKey], K],
) -> dict[K, float]:
    grouped: dict[K, float] = {}
    for key, usage in parsed.buckets.items():
        cost = cost_for_usage(usage, key.model, rates, fallback_rate)
        group_key = key_fn(key)
        grouped[group_key] = grouped.get(group_key, 0.0) + cost
    return grouped


def _write_table(ws: Worksheet, start_row: int, headers: list[str], rows: list[dict[str, Any]]) -> int:
    """Write a bold header row plus formatted data rows. Returns the next free row."""
    for col_idx, header in enumerate(headers, start=1):
        cell = ws.cell(row=start_row, column=col_idx, value=_humanize(header))
        cell.font = _HEADER_FONT
        cell.fill = _HEADER_FILL

    row_idx = start_row + 1
    for row in rows:
        for col_idx, header in enumerate(headers, start=1):
            value = row.get(header)
            cell = ws.cell(row=row_idx, column=col_idx, value=_cell_value(header, value))
            _apply_number_format(cell, header, value)
        row_idx += 1
    return row_idx


def _humanize(header: str) -> str:
    text = header.replace("_", " ")
    text = text.replace("usd", "(USD)").replace("pct", "(%)")
    return text.strip().capitalize()


def _cell_value(header: str, value: Any) -> Any:
    if header.endswith("_pct") and isinstance(value, int | float):
        return value / 100
    return value


def _apply_number_format(cell: Any, header: str, value: Any) -> None:
    if header.endswith("_pct"):
        cell.number_format = "0.0%"
    elif "cost" in header or header.endswith("_usd"):
        cell.number_format = '"$"#,##0.00'
    elif isinstance(value, date):
        cell.number_format = "yyyy-mm-dd"
    elif isinstance(value, int) and not isinstance(value, bool):
        cell.number_format = "#,##0"
    elif isinstance(value, float):
        cell.number_format = "#,##0.00"


def _finalize_sheet(ws: Worksheet, headers: list[str], *, freeze_header_row: int) -> None:
    ws.freeze_panes = ws.cell(row=freeze_header_row + 1, column=1).coordinate
    for col_idx, header in enumerate(headers, start=1):
        width = max(14, min(40, len(header) + 4))
        ws.column_dimensions[_column_letter(col_idx)].width = width


def _column_letter(col_idx: int) -> str:
    letters = ""
    while col_idx > 0:
        col_idx, remainder = divmod(col_idx - 1, 26)
        letters = chr(65 + remainder) + letters
    return letters
