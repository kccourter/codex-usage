"""Compare parser-derived totals against ccusage totals as a sanity check.

The raw session logs are the source of truth for effort/model bucketing;
ccusage has no reasoning-effort field, so it's used only as an external total
to catch parsing bugs (missed files, wrong delta field, bad timezone
conversion) - per proj-start.md's ">2% drift" warning threshold.
"""

from __future__ import annotations

from dataclasses import dataclass

DRIFT_WARNING_THRESHOLD_PCT = 2.0


@dataclass(slots=True)
class DriftCheck:
    label: str
    metric: str
    parsed_value: float
    reference_value: float

    @property
    def drift_pct(self) -> float:
        if self.reference_value == 0:
            return 0.0 if self.parsed_value == 0 else float("inf")
        return abs(self.parsed_value - self.reference_value) / self.reference_value * 100

    @property
    def exceeds_threshold(self) -> bool:
        return self.drift_pct > DRIFT_WARNING_THRESHOLD_PCT


def reconcile_tokens(label: str, parsed_total_tokens: int, ccusage_total_tokens: int) -> DriftCheck:
    return DriftCheck(
        label=label,
        metric="tokens",
        parsed_value=float(parsed_total_tokens),
        reference_value=float(ccusage_total_tokens),
    )


def reconcile_cost(label: str, parsed_cost_usd: float, ccusage_cost_usd: float) -> DriftCheck:
    return DriftCheck(label=label, metric="cost_usd", parsed_value=parsed_cost_usd, reference_value=ccusage_cost_usd)


def format_drift_report(checks: list[DriftCheck]) -> str:
    """Render a human-readable table for CLI stdout and the Summary sheet."""
    header = f"{'label':<10} {'metric':<10} {'parsed':>18} {'reference':>18} {'drift%':>8}  status"
    lines = [header]
    for check in checks:
        status = "WARN" if check.exceeds_threshold else "ok"
        lines.append(
            f"{check.label:<10} {check.metric:<10} {check.parsed_value:>18,.2f} "
            f"{check.reference_value:>18,.2f} {check.drift_pct:>7.2f}%  {status}"
        )
    return "\n".join(lines)
