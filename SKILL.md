---
name: telegram-signal-auditor
description: Audit a public Telegram crypto signal channel - download its messages from t.me/s (or a Telegram Desktop export), parse every signal like the Cornix parser (up to 10 entries / 10 take-profits, stop, leverage), collect the results the channel claimed (Cornix notifications and hand-written reports), and write a signals.csv for dca-backtester plus a report of silent signals, missing messages and edits. Use when the user gives a Telegram signal channel link and wants to know whether its results are real or wants to backtest its signals.
---

# Telegram signal channel auditor

Scripts (Python 3.8+, standard library only): `scripts/fetch_channel.py`, `scripts/audit.py`,
`scripts/compare_claims.py`, `scripts/cornix_signal.py` (the Cornix parser, from cornix-signal-builder).

## 1. Download the channel

```bash
python3 scripts/fetch_channel.py https://t.me/<channel> --since 2026-10-01 --out messages.jsonl
```

Only PUBLIC channels have a web preview (t.me/s/<channel>). For a private channel ask the user for a Telegram Desktop
export (Settings > Advanced > Export Telegram data, JSON) and run `--export result.json`. Never ask for Telegram
logins, API keys or session files. The script prints missing message ids (deleted, service messages or album parts).
If the network blocks t.me, tell the user to run the scripts on their own computer.

## 2. Audit

```bash
python3 scripts/audit.py messages.jsonl --out audit_out --bybit --source <channel>
```

`--bybit` (public API, no key) maps symbols to Bybit USDT perpetuals (PEPE -> 1000PEPEUSDT), fixes prices written
without decimals against the price at the signal time (4256 -> 0.4256) and marks E1 as a market entry when the price
was at E1. Without network leave it out: prices are then fixed only inside the signal (one price off by 10^n).

Outputs: `signals.csv` (dca-backtester input with `tps`), `claimed_results.csv`, `unparsed.txt`, `audit_report.md`.

## 3. Handle what the parser could not read

Open `unparsed.txt`. For messages that ARE signals (free text, odd layouts), read them yourself and add rows to
`audit_out/signals.csv` (time UTC, symbol, side, entries `;`-separated E1 nearest, stop, tps). Show the user the rows you
added and ask to confirm. Skip messages that are not signals (news, ads, chart comments). Breakout signals and signals
without a stop cannot be backtested as a ladder: say how many there were.

## 4. Backtest every signal and compare with the claims

With the dca-backtester skill (github.com/HTFDCA/dca-backtester):

```bash
python3 dca_backtest.py audit_out/signals.csv --out bt --tp-ratios "<channel TP ratios>" --stop-mode "<stop after TPs>"
python3 scripts/compare_claims.py audit_out bt/trades.csv --out claims_vs_backtest.md
```

Ask the user for the Cornix settings they would follow with (TP ratios, entry ratios, stop after TPs, leverage); if
unknown, run `--tp-ratios even` and compare `--stop-mode "none;breakeven:target:1;moving_target"`.

## How to answer

- Lead with the numbers: signals found, how many have a reported result, claimed win rate vs backtest win rate on the
  same signals and on ALL signals (silent ones included), stops claimed vs stops in the candles.
- Explain the red flags from `audit_report.md` (many silent signals, few reported stops, missing ids, edited signals).
- Differences are not proof of fraud: entries can be filled later, ratios and fees differ. Say what is
  suspicious and show the rows from `claims_vs_backtest.md` the user can check on the chart.
- Cornix "Profit %" is on margin (with leverage); dca-backtester pnl is % of the position.
- Only what is still in the channel can be checked; deleted messages are invisible. Not financial advice.
