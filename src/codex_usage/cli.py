"""CLI entry point (`codex-usage` console script / `python -m codex_usage`).

Wires parser -> reconcile -> fto -> cost -> optimization -> excel in sequence
for the label under analysis, using the matching ccusage export both for
reconciliation and as the cost-rate source (see proj-start.md).
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from codex_usage.ccusage import CcusageReport, load_ccusage
from codex_usage.cost import RateInfo, cost_for_usage, derive_model_rates
from codex_usage.excel import LabelReport, write_workbook
from codex_usage.fto import FtoRange, build_calendar, parse_fto_range
from codex_usage.models import ParsedUsage
from codex_usage.optimization import build_optimization_report
from codex_usage.parser import parse_sessions
from codex_usage.reconcile import DriftCheck, format_drift_report, reconcile_cost, reconcile_tokens

DRIFT_WARNING_THRESHOLD_PCT = 2.0


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="codex-usage",
        description="Parse Codex CLI session logs and report token usage by reasoning effort.",
    )
    parser.add_argument(
        "--sessions", required=True, type=Path, help="Unzipped session log directory (globs **/*.jsonl)"
    )
    parser.add_argument(
        "--label",
        required=True,
        help="Label for the user whose --sessions are being analyzed; must match a --ccusage label",
    )
    parser.add_argument(
        "--ccusage",
        action="append",
        default=[],
        metavar="label=path",
        help="ccusage `codex daily --breakdown --json` export, as label=path. Repeatable.",
    )
    parser.add_argument(
        "--fto",
        action="append",
        default=[],
        metavar="label=START:END",
        help="FTO/vacation date range (inclusive, ISO dates) excluded from weekday-zero counts. Repeatable.",
    )
    parser.add_argument("--out", required=True, type=Path, help="Output .xlsx path")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_arg_parser().parse_args(argv)
    try:
        return _run(args)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


def _run(args: argparse.Namespace) -> int:
    ccusage_by_label = _load_ccusage_reports(args.ccusage)
    if args.label not in ccusage_by_label:
        raise ValueError(f"--label {args.label!r} has no matching --ccusage label=path entry")
    ccusage_report = ccusage_by_label[args.label]

    fto_ranges = _fto_ranges_for_label(args.fto, args.label)

    print(f"Parsing session logs under {args.sessions} ...")
    parsed = parse_sessions(args.sessions)
    print(
        f"  {parsed.files_processed} files, {len(parsed.buckets)} (date, effort, model) buckets, "
        f"{parsed.unknown_context_count} pre-context token_count events, "
        f"{parsed.duplicate_turn_events_skipped} replayed events deduped"
    )

    rates = derive_model_rates(ccusage_report)
    fallback_rate = (
        ccusage_report.total_cost_usd / ccusage_report.total_tokens if ccusage_report.total_tokens else 0.0
    )

    drift_checks = _reconcile(args.label, parsed, ccusage_report, rates, fallback_rate)
    print(format_drift_report(drift_checks))
    for check in drift_checks:
        if check.exceeds_threshold:
            print(
                f"WARNING: {args.label} {check.metric} drift is {check.drift_pct:.2f}%, "
                f"above the {DRIFT_WARNING_THRESHOLD_PCT:.0f}% threshold",
                file=sys.stderr,
            )

    active_dates = {key.date for key in parsed.buckets}
    calendar = build_calendar(active_dates, fto_ranges)
    optimization = build_optimization_report(parsed, rates, fallback_rate)

    report = LabelReport(
        label=args.label,
        parsed=parsed,
        calendar=calendar,
        rates=rates,
        fallback_rate=fallback_rate,
        ccusage=ccusage_report,
        drift_checks=drift_checks,
        optimization=optimization,
    )

    write_workbook([report], args.out)
    print(f"Wrote {args.out}")
    return 0


def _load_ccusage_reports(specs: list[str]) -> dict[str, CcusageReport]:
    reports: dict[str, CcusageReport] = {}
    for spec in specs:
        label, path_str = _parse_label_value(spec, "--ccusage")
        reports[label] = load_ccusage(label, Path(path_str))
    return reports


def _fto_ranges_for_label(specs: list[str], target_label: str) -> list[FtoRange]:
    ranges: list[FtoRange] = []
    for spec in specs:
        label, range_str = _parse_label_value(spec, "--fto")
        if label == target_label:
            ranges.append(parse_fto_range(range_str))
    return ranges


def _reconcile(
    label: str,
    parsed: ParsedUsage,
    ccusage_report: CcusageReport,
    rates: dict[str, RateInfo],
    fallback_rate: float,
) -> list[DriftCheck]:
    parsed_total = parsed.total()
    parsed_cost = sum(
        cost_for_usage(usage, key.model, rates, fallback_rate) for key, usage in parsed.buckets.items()
    )
    return [
        reconcile_tokens(label, parsed_total.total_tokens, ccusage_report.total_tokens),
        reconcile_cost(label, parsed_cost, ccusage_report.total_cost_usd),
    ]


def _parse_label_value(spec: str, flag: str) -> tuple[str, str]:
    label, sep, value = spec.partition("=")
    if not sep or not label or not value:
        raise ValueError(f"invalid {flag} value {spec!r}, expected label=value")
    return label, value


if __name__ == "__main__":
    raise SystemExit(main())
