#!/usr/bin/env python3
"""
compare_claims.py - what a signal channel CLAIMED vs what the candles say (dca-backtester), signal by signal.

  python3 compare_claims.py audit_out bt/trades.csv [--out claims_vs_backtest.md]

audit_out   folder of audit.py (signals.csv + claimed_results.csv)
trades.csv  dca-backtester output for audit_out/signals.csv (run it with the channel's TP ratios / stop mode)

Signals are matched by time (minute), symbol and side. Differences are not always dishonesty: the backtest
fills at candle prices with fees, the channel's bot may enter later, use other ratios or a trailing stop.
Look at the patterns: take-profits claimed where the candles show a stop first, or silent signals that lost.
"""
from __future__ import annotations

import argparse
import csv
from collections import Counter
from pathlib import Path


def read(path):
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("audit_dir")
    ap.add_argument("trades")
    ap.add_argument("--out", default="claims_vs_backtest.md")
    a = ap.parse_args()
    sig = read(Path(a.audit_dir) / "signals.csv")
    claims = {r["msg_id"]: r for r in read(Path(a.audit_dir) / "claimed_results.csv")}
    bt = {(r["time_utc"], r["symbol"].upper(), r["side"]): r for r in read(a.trades)}
    rows, cat = [], Counter()
    for s in sig:
        c = claims.get(s["msg_id"], {})
        b = bt.get((s["time"], s["symbol"].upper(), s["side"]))
        st = c.get("claimed_status", "no_report")
        ctp = int(c.get("tps_hit") or 0)
        cp = c.get("claimed_profit_pct")
        if cp not in (None, ""):
            claimed_win, claimed_loss = float(cp) > 0, float(cp) < 0
        else:
            claimed_win = st in ("tp_all", "stop_after_tp") or ctp > 0
            claimed_loss = st == "stop"
        if b is None:
            k = "claimed a result, backtest: never filled / not replayed" if st != "no_report" else \
                "silent, never filled in the backtest"
        else:
            r, pnl = b["reason"], float(b["pnl_pct"])
            btp = int(b.get("tps_hit") or 0) if b.get("tps_hit") not in (None, "") else None
            bt_loss = r == "sl"
            bt_win = pnl > 0 and r != "open"
            if st == "no_report":
                k = "silent: backtest LOSS" if bt_loss else ("silent: backtest win" if bt_win else "silent: other")
            elif claimed_win and bt_loss and not (btp or 0):
                k = "CLAIMED WIN, backtest: stop"
            elif claimed_loss and bt_win:
                k = "claimed stop, backtest: win"
            elif claimed_win and (bt_win or (btp or 0) > 0):
                k = "claim confirmed: win"
            elif claimed_loss and bt_loss:
                k = "claim confirmed: stop"
            else:
                k = "other / still open"
            if btp is not None and ctp and btp < ctp:
                cat["take-profits claimed above the backtest (claimed TP n > reached in candles)"] += 1
        cat[k] += 1
        rows.append((s, c, b, k))
    n = len(rows)
    rep = [r for r in rows if r[1].get("claimed_status", "no_report") != "no_report"]
    def wr(rs):
        g = [r for r in rs if r[2] is not None and r[2]["reason"] != "open"]
        return (100 * sum(float(r[2]["pnl_pct"]) > 0 for r in g) / len(g), len(g)) if g else (0.0, 0)
    w_all, n_all = wr(rows)
    w_rep, n_rep = wr(rep)
    cl_closed = [r for r in rep if r[1].get("claimed_status") in ("tp_all", "stop_after_tp", "stop", "closed")]
    def cwin(c):
        cp = c.get("claimed_profit_pct")
        if cp not in (None, ""):
            return float(cp) > 0
        return c.get("claimed_status") in ("tp_all", "stop_after_tp") or int(c.get("tps_hit") or 0) > 0
    cl_win = sum(cwin(r[1]) for r in cl_closed)
    L = ["# Claimed results vs backtest", "",
         f"Signals {n} | with a claimed result {len(rep)} | backtested and closed {n_all}", "",
         "| | win rate |", "|---|---|",
         f"| claimed by the channel (reported, closed) | {100 * cl_win / max(len(cl_closed), 1):.1f}% of "
         f"{len(cl_closed)} |",
         f"| backtest, the same reported signals | {w_rep:.1f}% of {n_rep} |",
         f"| backtest, ALL signals (incl. silent ones) | {w_all:.1f}% of {n_all} |", "",
         "## Signal by signal", "", "| category | signals |", "|---|---|"]
    for k, v in cat.most_common():
        L.append(f"| {k} | {v} |")
    bad = [r for r in rows if r[3].startswith("CLAIMED WIN") or r[3] == "silent: backtest LOSS"]
    if bad:
        L += ["", "## To check by hand (first 60)", "",
              "| msg | time UTC | symbol | side | claimed | TPs claimed | backtest | backtest pnl |",
              "|---|---|---|---|---|---|---|---|"]
        for s, c, b, k in bad[:60]:
            L.append(f"| {s['msg_id']} | {s['time']} | {s['symbol']} | {s['side']} | "
                     f"{c.get('claimed_status', 'no_report')} | {c.get('tps_hit', 0)} | {b['reason']} | "
                     f"{float(b['pnl_pct']):+.2f}% |")
    L += ["", "Differences are not proof of dishonesty: fills, fees, ratios and timing differ between a backtest and "
          "a real bot. Open the messages and the chart for the rows above. Not financial advice."]
    Path(a.out).write_text("\n".join(L) + "\n", encoding="utf-8")
    print("\n".join(L[:20]))
    print(f"\n[OUT] {a.out}")


if __name__ == "__main__":
    main()
