from __future__ import annotations

from pathlib import Path

import pytest

from codex_usage.cli import main


def test_missing_matching_ccusage_label_returns_error(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    sessions_dir = tmp_path / "sessions"
    sessions_dir.mkdir()
    ccusage_path = tmp_path / "jc-ccusage.json"
    ccusage_path.write_text('{"daily": [], "totals": {"costUSD": 0, "totalTokens": 0}}')

    exit_code = main(
        [
            "--sessions",
            str(sessions_dir),
            "--label",
            "kc",
            "--ccusage",
            f"jc={ccusage_path}",
            "--out",
            str(tmp_path / "out.xlsx"),
        ]
    )

    assert exit_code == 2
    assert "kc" in capsys.readouterr().err


def test_malformed_ccusage_spec_returns_error(tmp_path: Path) -> None:
    sessions_dir = tmp_path / "sessions"
    sessions_dir.mkdir()

    exit_code = main(
        [
            "--sessions",
            str(sessions_dir),
            "--label",
            "kc",
            "--ccusage",
            "not-a-valid-spec",
            "--out",
            str(tmp_path / "out.xlsx"),
        ]
    )

    assert exit_code == 2


def test_missing_sessions_directory_returns_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ccusage_path = tmp_path / "kc-ccusage.json"
    ccusage_path.write_text('{"daily": [], "totals": {"costUSD": 0, "totalTokens": 0}}')
    out_path = tmp_path / "out.xlsx"

    exit_code = main(
        [
            "--sessions",
            str(tmp_path / "wrong-name"),
            "--label",
            "kc",
            "--ccusage",
            f"kc={ccusage_path}",
            "--out",
            str(out_path),
        ]
    )

    captured = capsys.readouterr()
    assert exit_code == 2
    assert "session logs path is not an existing directory" in captured.err
    assert "Wrote" not in captured.out
    assert not out_path.exists()


def test_end_to_end_writes_workbook(tmp_path: Path) -> None:
    sessions_dir = tmp_path / "sessions" / "2026" / "08" / "24"
    sessions_dir.mkdir(parents=True)
    (sessions_dir / "rollout-a.jsonl").write_text(
        '{"timestamp":"2026-08-24T16:00:00.000Z","type":"turn_context",'
        '"payload":{"timezone":"UTC","model":"model-a","effort":"high"}}\n'
        '{"timestamp":"2026-08-24T16:00:05.000Z","type":"event_msg",'
        '"payload":{"type":"token_count","info":{"total_token_usage":'
        '{"input_tokens":100,"cached_input_tokens":0,"cache_write_input_tokens":0,'
        '"output_tokens":10,"reasoning_output_tokens":0,"total_tokens":110},'
        '"last_token_usage":{"input_tokens":100,"cached_input_tokens":0,'
        '"cache_write_input_tokens":0,"output_tokens":10,"reasoning_output_tokens":0,'
        '"total_tokens":110}}}}\n'
    )
    ccusage_path = tmp_path / "kc-ccusage.json"
    ccusage_path.write_text(
        '{"daily": [{"date": "2026-08-24", "costUSD": 1.1, "inputTokens": 100, '
        '"outputTokens": 10, "reasoningOutputTokens": 0, "cacheReadTokens": 0, '
        '"cacheCreationTokens": 0, "totalTokens": 110, '
        '"models": {"model-a": {"inputTokens": 100, "outputTokens": 10, '
        '"reasoningOutputTokens": 0, "cacheReadTokens": 0, "cacheCreationTokens": 0, '
        '"totalTokens": 110, "isFallback": false}}}], '
        '"totals": {"costUSD": 1.1, "totalTokens": 110}}'
    )
    out_path = tmp_path / "report.xlsx"

    exit_code = main(
        [
            "--sessions",
            str(tmp_path / "sessions"),
            "--label",
            "kc",
            "--ccusage",
            f"kc={ccusage_path}",
            "--fto",
            "kc=2026-08-01:2026-08-02",
            "--out",
            str(out_path),
        ]
    )

    assert exit_code == 0
    assert out_path.exists()
