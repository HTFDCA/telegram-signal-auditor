# Telegram Signal Auditor — a Claude skill for crypto signal channels

Give it a link to a public Telegram signal channel. It reads every message, finds every signal, collects every
result the channel **claimed**, and prepares all signals for an honest backtest — so you can see what the channel
does not show: silent signals, stops that were never reported, deleted messages.

- Downloads a **public channel** from its web preview `t.me/s/<channel>` (no login, no API keys) or reads a
  **Telegram Desktop export** (private channels)
- Parses signals like the **Cornix** parser: `#BTC/USDT` / `BTCUSDT`, Buy / Entry / Entry zone, up to **10 entries**
  and **10 take-profits** (TP / Target / Take Profit / Sell), Stop / SL, Leverage / Lev / `Long Cross x20`, emoji
- Fixes prices written **without decimals** (`4256` → `0.4256`, `30K` → `0.0003`) against the price at the signal
  time and maps symbols to perpetuals (`PEPE` → `1000PEPEUSDT`) — from the public **Bybit** or **Binance** API, or from
  a prices file that an AI agent fills through **any exchange connector** (no network needed for the scripts)
- Reads the **results** the channel posted: Cornix notifications (Entry N ✅, Take-Profit target N ✅, All targets
  achieved, Stop Target Hit, Closed at trailing stoploss, Cancelled, Profit / Loss %) and hand-written reports
  ("TP2 hit", "stopped out"), bound to their signal by the reply or by the symbol
- Writes `signals.csv` for [dca-backtester](https://github.com/HTFDCA/dca-backtester) and compares the claims with
  the candles signal by signal

## Install

**Claude Code / Claude apps with skills:** copy this folder into your skills directory as
`telegram-signal-auditor/` (e.g. `~/.claude/skills/telegram-signal-auditor/`) and ask:
*"Audit the signal channel https://t.me/... for the last 3 months"*. Also works as an Agent Skill in other agents
that read `SKILL.md` (Codex, Gemini CLI, Copilot).

**Plain Python** (standard library only):

```bash
python3 scripts/fetch_channel.py https://t.me/freesignalsch --since 2026-10-01 --out messages.jsonl
python3 scripts/audit.py messages.jsonl --out audit_out --prices bybit --source freesignalsch   # or --prices binance
# backtest ALL signals with dca-backtester, then compare with what the channel claimed
python3 ../dca-backtester/scripts/dca_backtest.py audit_out/signals.csv --out bt --tp-ratios even \
    --stop-mode "none;breakeven:target:1;moving_target"
python3 scripts/compare_claims.py audit_out bt/trades.csv
```

## Output

| file | what |
|---|---|
| `audit_report.md` | signals found, backtestable, results claimed (by status and month), red flags |
| `signals.csv` | every backtestable signal: `time,symbol,side,entries,stop,tps,e1_market,...` |
| `claimed_results.csv` | per signal: entries / TPs / stop the channel reported, claimed profit (margin and position %) |
| `unparsed.txt` | messages that look like signals but could not be read, and signals that cannot be backtested |
| `claims_vs_backtest.md` | claimed win rate vs backtest on the same signals and on ALL signals; rows to check |

Red flags it looks for: many signals with **no result at all**, few reported stops against many reported
take-profits, many **missing message ids**, signals **edited** after posting, take-profits claimed where the candles
show the stop first.

## Example: our own channel, last 30 days

We ran it on our channel [@freesignalsch](https://t.me/freesignalsch) (`--last-days 30`, December 2026):

| | |
|---|---|
| signals found / backtestable | 115 / 115 |
| Cornix reports bound to their signal (by reply) | 477 / 477 |
| claimed win rate (Cornix Profit / Loss, closed) | 92.9 % of 113 |
| backtest win rate, the same signals / ALL signals | 93.6 % / 93.6 % of 110 |
| claim confirmed by the candles: wins / stops | 102 / 6 |
| to check by hand | 1 claimed win where the candles show the stop |
| signals with no report | 1 |
| missing ids: Cornix reposts / other | 112 / 11 |

Over a longer period (October, before the current filters) the claimed win rate was 77.0 % and the backtest 73.3 %:
the auditor shows that too. Run it yourself — on any channel, including ours.

## Honest limitations

- Only what is still in the channel can be checked: deleted messages are invisible (missing ids are counted, but
  albums and service messages also leave gaps).
- The web preview shows the final text of an edited message.
- Hand-written reports are matched with simple patterns; the AI reads `unparsed.txt` for the rest.
- Breakout signals and signals without a stop are not backtested as a ladder (listed in `unparsed.txt`).
- A difference between a claim and the backtest is not proof of fraud: fill timing, ratios and fees differ.

## Who made this

Built by **HTF Adaptive DCA Signals** — a DCA trading system on higher-timeframe levels. Every closed trade in our
channel is posted with the real Bybit account result, losses included — run this auditor on it:
https://t.me/freesignalsch

Also see our [DCA backtester](https://github.com/HTFDCA/dca-backtester),
[Cornix signal builder](https://github.com/HTFDCA/cornix-signal-builder),
[trade results video](https://github.com/HTFDCA/trade-results-video) and
[AI Cornix autotrader](https://github.com/HTFDCA/ai-cornix-autotrader) skills.

- Auto-trade the signals with Cornix: https://dashboard.cornix.io/register/E2B9CD75
- Copy our account on Bybit: https://bybit.onelink.me/EhY6/w3ffhm7b?action=inviteToCopy

The Cornix and Bybit links are referral links; using them costs you nothing extra.

## Support this project

Free and open source. If it saves you time, you can support further development with USDT:

| Network | Address |
|---|---|
| BNB Smart Chain (BEP20) | `0x3824A8920199CB059a22297bfCFeDd555df093cb` |
| Ethereum (ERC20) | `0x3824A8920199CB059a22297bfCFeDd555df093cb` |
| Tron (TRC20) | `TYzVA6S7F8kUnPsQj8kebYcSc1nRobqQwB` |

Send **USDT only**, and only on the network shown next to the address. Coins sent on another network may be lost.

## Disclaimer

For research and education. Not financial advice. Not affiliated with Telegram, Cornix or Bybit.

## License

MIT
