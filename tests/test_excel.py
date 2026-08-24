from __future__ import annotations

from datetime import date
from pathlib import Path

import openpyxl

from codex_usage.cost import RateInfo
from codex_usage.excel import LabelReport, write_workbook
from codex_usage.fto import build_calendar
from codex_usage.models import BucketKey, ParsedUsage, TokenUsage
from codex_usage.optimization import build_optimization_report
from codex_usage.reconcile import reconcile_tokens

_RATES = {"model-a": RateInfo(model="model-a", rate_per_token=0.01, source="test-source")}


def _build_report(label: str = "kc") -> LabelReport:
    parsed = ParsedUsage()
    monday = date(2026, 8, 24)
    saturday = date(2026, 8, 22)
    parsed.buckets[BucketKey(monday, "high", "model-a")] = TokenUsage(
        input_tokens=1000, output_tokens=10, total_tokens=1010
    )
    parsed.buckets[BucketKey(saturday, "medium", "model-a")] = TokenUsage(
        input_tokens=500, output_tokens=20, total_tokens=520
    )
    calendar = build_calendar(
        active_dates={monday, saturday}, fto_ranges=[], start=date(2026, 8, 22), end=date(2026, 8, 25)
    )
    findings = build_optimization_report(parsed, _RATES, fallback_rate=0.01)
    drift_checks = [reconcile_tokens(label, parsed.total().total_tokens, parsed.total().total_tokens)]

    return LabelReport(
        label=label,
        parsed=parsed,
        calendar=calendar,
        rates=_RATES,
        fallback_rate=0.01,
        drift_checks=drift_checks,
        optimization=findings,
    )


def test_write_workbook_creates_five_sheets(tmp_path: Path) -> None:
    out = tmp_path / "report.xlsx"
    write_workbook([_build_report()], out)

    wb = openpyxl.load_workbook(out)
    assert wb.sheetnames == ["Summary", "Daily", "By Effort", "By Model", "Optimization"]


def test_summary_sheet_has_one_row_per_label(tmp_path: Path) -> None:
    out = tmp_path / "report.xlsx"
    write_workbook([_build_report("kc"), _build_report("jc")], out)

    wb = openpyxl.load_workbook(out)
    ws = wb["Summary"]
    rows = list(ws.iter_rows(values_only=True))
    assert rows[0][0] == "Label"
    labels = [row[0] for row in rows[1:]]
    assert labels == ["kc", "jc"]


def test_daily_sheet_flags_weekend_active_and_weekday_zero(tmp_path: Path) -> None:
    out = tmp_path / "report.xlsx"
    write_workbook([_build_report()], out)

    wb = openpyxl.load_workbook(out)
    ws = wb["Daily"]
    rows = list(ws.iter_rows(values_only=True))
    headers = rows[0]
    date_idx = headers.index("Date")
    flags_idx = headers.index("Flags")

    by_date = {row[date_idx].date(): row[flags_idx] for row in rows[1:]}
    assert by_date[date(2026, 8, 22)] == "\U0001f7e0"  # Saturday, active -> weekend-active
    assert by_date[date(2026, 8, 23)] is None  # Sunday, idle -> weekend but no usage, no flag
    assert by_date[date(2026, 8, 24)] is None  # Monday, active -> ordinary workday, no flag
    assert by_date[date(2026, 8, 25)] == "\U0001f534"  # Tuesday, idle -> weekday-zero


def test_by_effort_and_by_model_sheets_include_expected_rows(tmp_path: Path) -> None:
    out = tmp_path / "report.xlsx"
    write_workbook([_build_report()], out)

    wb = openpyxl.load_workbook(out)
    effort_rows = list(wb["By Effort"].iter_rows(values_only=True))
    efforts = {row[1] for row in effort_rows[1:]}
    assert efforts == {"high", "medium"}

    model_rows = list(wb["By Model"].iter_rows(values_only=True))
    models = {row[1] for row in model_rows[1:]}
    assert models == {"model-a"}


def test_optimization_sheet_includes_label_and_finding_titles(tmp_path: Path) -> None:
    out = tmp_path / "report.xlsx"
    write_workbook([_build_report()], out)

    wb = openpyxl.load_workbook(out)
    ws = wb["Optimization"]
    first_col_values = [row[0] for row in ws.iter_rows(values_only=True) if row[0]]
    assert "Label: kc" in first_col_values
    assert "High-effort, low-output turns" in first_col_values
