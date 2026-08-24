"""Intermediate representation shared by the parser and downstream sheets."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Self

UNKNOWN = "unknown"


@dataclass(frozen=True, slots=True)
class BucketKey:
    """Aggregation key: one calendar day, at one reasoning effort, on one model."""

    date: date
    effort: str
    model: str


@dataclass(slots=True)
class TokenUsage:
    """Sum of `last_token_usage` deltas attributed to a bucket."""

    input_tokens: int = 0
    cached_input_tokens: int = 0
    cache_write_input_tokens: int = 0
    output_tokens: int = 0
    reasoning_output_tokens: int = 0
    total_tokens: int = 0

    def add_raw(self, raw: Mapping[str, int]) -> None:
        """Accumulate one `last_token_usage` payload dict from a token_count event."""
        self.input_tokens += raw.get("input_tokens", 0)
        self.cached_input_tokens += raw.get("cached_input_tokens", 0)
        self.cache_write_input_tokens += raw.get("cache_write_input_tokens", 0)
        self.output_tokens += raw.get("output_tokens", 0)
        self.reasoning_output_tokens += raw.get("reasoning_output_tokens", 0)
        self.total_tokens += raw.get("total_tokens", 0)

    def __iadd__(self, other: TokenUsage) -> Self:
        self.input_tokens += other.input_tokens
        self.cached_input_tokens += other.cached_input_tokens
        self.cache_write_input_tokens += other.cache_write_input_tokens
        self.output_tokens += other.output_tokens
        self.reasoning_output_tokens += other.reasoning_output_tokens
        self.total_tokens += other.total_tokens
        return self


@dataclass(frozen=True, slots=True)
class TurnRecord:
    """One `token_count` event's delta, kept at turn granularity.

    The aggregated `ParsedUsage.buckets` collapse everything to (date, effort,
    model) totals, which loses the per-turn shape needed for turn-level
    analyses like "high-effort turns with tiny output" (see optimization.py).
    """

    timestamp: datetime
    date: date
    effort: str
    model: str
    usage: TokenUsage


@dataclass(slots=True)
class ParsedUsage:
    """Result of walking one label's session directory.

    `duplicate_turn_events_skipped` counts token_count events skipped because
    their turn_id had already been counted elsewhere: resuming/forking a
    session makes Codex replay the entire prior turn history into the new
    rollout file, so summing every *.jsonl independently double-counts any
    turn that got replayed. See parser.py.
    """

    buckets: dict[BucketKey, TokenUsage] = field(default_factory=dict)
    turns: list[TurnRecord] = field(default_factory=list)
    unknown_context_count: int = 0
    files_processed: int = 0
    duplicate_turn_events_skipped: int = 0

    def by_date(self) -> dict[date, TokenUsage]:
        """Collapse effort/model, keeping one total per calendar day."""
        totals: dict[date, TokenUsage] = {}
        for key, usage in self.buckets.items():
            totals.setdefault(key.date, TokenUsage())
            totals[key.date] += usage
        return totals

    def by_effort(self) -> dict[str, TokenUsage]:
        """Collapse date/model, keeping one total per reasoning effort."""
        totals: dict[str, TokenUsage] = {}
        for key, usage in self.buckets.items():
            totals.setdefault(key.effort, TokenUsage())
            totals[key.effort] += usage
        return totals

    def by_model(self) -> dict[str, TokenUsage]:
        """Collapse date/effort, keeping one total per model."""
        totals: dict[str, TokenUsage] = {}
        for key, usage in self.buckets.items():
            totals.setdefault(key.model, TokenUsage())
            totals[key.model] += usage
        return totals

    def total(self) -> TokenUsage:
        grand_total = TokenUsage()
        for usage in self.buckets.values():
            grand_total += usage
        return grand_total
