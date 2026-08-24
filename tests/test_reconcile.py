from __future__ import annotations

import math

from codex_usage.reconcile import (
    DRIFT_WARNING_THRESHOLD_PCT,
    format_drift_report,
    reconcile_cost,
    reconcile_tokens,
)


def test_drift_pct_computed_against_reference() -> None:
    check = reconcile_tokens("kc", parsed_total_tokens=98, ccusage_total_tokens=100)
    assert math.isclose(check.drift_pct, 2.0)


def test_drift_within_threshold_does_not_warn() -> None:
    check = reconcile_tokens("kc", parsed_total_tokens=99, ccusage_total_tokens=100)
    assert check.drift_pct < DRIFT_WARNING_THRESHOLD_PCT
    assert not check.exceeds_threshold


def test_drift_over_threshold_warns() -> None:
    check = reconcile_tokens("kc", parsed_total_tokens=90, ccusage_total_tokens=100)
    assert check.exceeds_threshold


def test_zero_reference_with_zero_parsed_has_no_drift() -> None:
    check = reconcile_tokens("kc", parsed_total_tokens=0, ccusage_total_tokens=0)
    assert check.drift_pct == 0.0
    assert not check.exceeds_threshold


def test_zero_reference_with_nonzero_parsed_is_infinite_drift() -> None:
    check = reconcile_tokens("kc", parsed_total_tokens=5, ccusage_total_tokens=0)
    assert math.isinf(check.drift_pct)
    assert check.exceeds_threshold


def test_reconcile_cost_uses_cost_metric_label() -> None:
    check = reconcile_cost("jc", parsed_cost_usd=100.0, ccusage_cost_usd=100.0)
    assert check.metric == "cost_usd"
    assert check.drift_pct == 0.0


def test_format_drift_report_includes_warn_status_for_bad_check() -> None:
    checks = [
        reconcile_tokens("kc", 100, 100),
        reconcile_tokens("jc", 50, 100),
    ]
    report = format_drift_report(checks)
    assert "kc" in report and "jc" in report
    assert "ok" in report
    assert "WARN" in report
