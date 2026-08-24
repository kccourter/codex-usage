# codex-usage runbook 

```bash
uv run codex-usage \
    --sessions data/kc-codex-slim \
    --ccusage kc=data/kc-codex-usage.json \
    --label kc \
    --fto kc=2026-08-08:2026-08-15 \
    --out /tmp/codex-usage-kc-report.xlsx
```

```bash
  uv run codex-usage \
    --sessions data/jc-codex-slim \
    --ccusage jc=data/jc-codex-usage.json \
    --label jc \
    --out /tmp/codex-usage-jc-report.xlsx
```

Swap --out to wherever you want the .xlsx written — just run either from the project root (./codex-usage).

