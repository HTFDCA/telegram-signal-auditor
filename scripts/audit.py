#!/usr/bin/env python3
"""
audit.py - turn the messages of a signal channel into backtest input and a list of what the channel CLAIMED.

  python3 audit.py messages.jsonl --out audit_out [--prices bybit|binance | --prices-file prices.csv] [--last-days 30]

Steps
  1. Signals: every message is parsed like the Cornix parser reads it (scripts/cornix_signal.py: Buy / Entry /
     Entry zone / TP / Target / Sell / Stop / SL / Leverage ..., up to 10 entries and 10 take-profits).
  2. Results: Cornix notifications in the channel (Entry N ✅, All entries achieved, Take-Profit target N ✅,
     All take-profit targets achieved, Stop Target Hit, Closed at stoploss / trailing stoploss, Cancelled,
     Closed due to opposite direction signal, Profit / Loss %) and common hand-written reports
     ("TP1 hit", "Target 2 done", "SL hit", "stopped out") are bound to their signal: by the reply,
     else by the symbol (the latest open signal of that symbol within --bind-days).
  3. Prices at the signal time (optional): --prices bybit | binance (public APIs, no key) or --prices-file
     (filled by hand or by an AI agent through any exchange connector; price_requests.csv lists what is needed).
     The symbol is mapped to a USDT perpetual (PEPE -> 1000PEPEUSDT) and prices written without decimals are
     fixed against the price at the signal time (4256 -> 0.4256).

Output (folder --out):
  signals.csv          input for dca-backtester (time, symbol, side, entries, stop, tps, e1_market, ...)
  claimed_results.csv  per signal: entries / take-profits / stop the channel reported, claimed profit %
  price_requests.csv   symbol + time of every signal (and the price, when a source was used): fill `price`
                       through any connector and run again with --prices-file
  unparsed.txt         messages that look like signals but could not be read: fix them by hand (or with an AI)
                       and add them to signals.csv
  audit_report.md      what was found, what the channel claims, what is missing (silent signals, gaps, edits)

Claimed Cornix profit % is the return on MARGIN (with leverage); claimed_profit_position_pct divides it by the
signal's leverage to compare with dca-backtester (% of the position). Not financial advice.
"""
from __future__ import annotations

import argparse
import csv
import json
import math
import re
import sys
import time
import urllib.request
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import cornix_signal as C  # noqa: E402

# ------------------------------------------------------------------ result events
CORNIX = [
    ("entries_all", re.compile(r"All entr(?:y|ies)(?: targets?)? achieved", re.I)),
    ("entry", re.compile(r"\bEntry\s*(?:target\s*)?(\d+)\s*✅", re.I)),
    ("tp_all", re.compile(r"All (?:take[- ]?profit )?targets achieved", re.I)),
    ("tp", re.compile(r"Take[- ]?Profit\s+target\s*(\d+)\s*✅", re.I)),
    ("trailing_stop", re.compile(r"Closed at trailing stop[- ]?loss", re.I)),
    ("stop", re.compile(r"Stop Target Hit|Closed at stop[- ]?loss|Stop[- ]?loss (?:hit|reached|triggered)", re.I)),
    ("cancelled", re.compile(r"\bCancell?ed\b", re.I)),
    ("closed_opposite", re.compile(r"Closed due to opposite direction signal", re.I)),
]
MANUAL = [
    ("tp_all", re.compile(r"\ball (?:take[- ]?profits?|targets?|tps?) (?:done|hit|reached|achieved|smashed)", re.I)),
    ("tp", re.compile(r"\b(?:TP|Target|Take[- ]?profit)\s*#?(\d{1,2})\s*(?:is\s*)?(?:hit|done|reached|achieved|"
                      r"✅|🎯|booked)", re.I)),
    ("stop", re.compile(r"\b(?:SL|stop[- ]?loss|stop)\s*(?:was\s*)?(?:hit|triggered|reached)|\bstopped out\b", re.I)),
    ("entry", re.compile(r"\bEntry\s*#?(\d{1,2})\s*(?:hit|filled|done|reached)", re.I)),
]
PROFIT_RE = re.compile(r"\b(Profit|Loss)\s*:?\s*([+-]?\d+(?:[.,]\d+)?)\s*%", re.I)
SYMBOL_RE = re.compile(r"#?\$?\b([A-Z0-9]{1,20})\s*/?\s*(USDT|USDC|BUSD|USD)(?:\.P)?\b")
LOOKS_LIKE_SIGNAL = re.compile(r"\b(entry|entries|buy|sell|tp\d*|target|take[- ]?profit|stop|sl|long|short)\b", re.I)


def events_of(text):
    """List of (kind, n) found in a message + claimed profit (signed float) or None."""
    ev, src = [], None
    for kind, rx in CORNIX:
        for m in rx.finditer(text):
            ev.append((kind, int(m.group(1)) if m.groups() else None))
            src = "cornix"
    if not ev:
        for kind, rx in MANUAL:
            for m in rx.finditer(text):
                ev.append((kind, int(m.group(1)) if m.groups() else None))
                src = "manual"
    pm = PROFIT_RE.search(text)
    profit = None
    if pm and (ev or re.search(r"(?i)cornix|period|closed", text)):
        v = float(pm.group(2).replace(",", "."))
        profit = -abs(v) if pm.group(1).lower() == "loss" else v
        if not ev:
            ev.append(("closed", None))
            src = src or "cornix"
    return ev, profit, src


def symbol_in(text):
    m = SYMBOL_RE.search(text.upper())
    return (m.group(1) + m.group(2)) if m else None


# ------------------------------------------------------------------ Bybit (optional)
class Bybit:
    """Public Bybit API (no key): USDT perpetual symbols and the 1m close at the signal time."""
    URL = "https://api.bybit.com/v5/market"
    name = "Bybit"

    def __init__(self, cache):
        self.cache = Path(cache)
        self.cache.mkdir(parents=True, exist_ok=True)
        self.symbols = None

    def get(self, path, **q):
        url = f"{self.URL}/{path}?" + "&".join(f"{k}={v}" for k, v in q.items())
        req = urllib.request.Request(url, headers={"User-Agent": "telegram-signal-auditor"})
        with urllib.request.urlopen(req, timeout=30) as r:
            d = json.loads(r.read().decode())
        if d.get("retCode") != 0:
            raise RuntimeError(d.get("retMsg"))
        time.sleep(0.1)
        return d["result"]

    def instruments(self):
        if self.symbols is None:
            f = self.cache / "linear_instruments.json"
            if f.exists() and time.time() - f.stat().st_mtime < 86400:
                self.symbols = set(json.loads(f.read_text()))
            else:
                syms, cursor = [], ""
                while True:
                    r = self.get("instruments-info", category="linear", limit=1000,
                                 **({"cursor": cursor} if cursor else {}))
                    syms += [x["symbol"] for x in r["list"]]
                    cursor = r.get("nextPageCursor")
                    if not cursor:
                        break
                f.write_text(json.dumps(syms))
                self.symbols = set(syms)
        return self.symbols

    def map_symbol(self, sym):
        if not sym:
            return None
        s = self.instruments()
        if sym in s:
            return sym
        base = re.sub(r"(USDT|USDC|BUSD|USD)$", "", sym)
        for pre in ("1000", "10000", "100000", "1000000", "10000000", "1000000000"):
            for cand in (f"{pre}{base}USDT", f"{base}{pre}USDT"):
                if cand in s:
                    return cand
        if sym.endswith("USD") and base + "USDT" in s:
            return base + "USDT"
        return None

    def price_at(self, sym, t):
        f = self.cache / f"px_{sym}_{t:%Y%m%d%H%M}.json"
        if f.exists():
            return json.loads(f.read_text())
        ms = int(t.timestamp() // 60 * 60000)
        r = self.get("kline", category="linear", symbol=sym, interval="1", start=ms - 60000, end=ms, limit=2)
        px = float(sorted(r["list"])[-1][4]) if r["list"] else None
        f.write_text(json.dumps(px))
        return px


class Binance(Bybit):
    """Public Binance USDT-M futures API (no key) - for agents that cannot reach Bybit."""
    URL = "https://fapi.binance.com/fapi/v1"
    name = "Binance"

    def get(self, path, **q):
        url = f"{self.URL}/{path}" + ("?" + "&".join(f"{k}={v}" for k, v in q.items()) if q else "")
        req = urllib.request.Request(url, headers={"User-Agent": "telegram-signal-auditor"})
        with urllib.request.urlopen(req, timeout=30) as r:
            d = json.loads(r.read().decode())
        if isinstance(d, dict) and d.get("code") not in (None, 200):
            raise RuntimeError(d.get("msg"))
        time.sleep(0.1)
        return d

    def instruments(self):
        if self.symbols is None:
            f = self.cache / "binance_usdm_symbols.json"
            if f.exists() and time.time() - f.stat().st_mtime < 86400:
                self.symbols = set(json.loads(f.read_text()))
            else:
                syms = [x["symbol"] for x in self.get("exchangeInfo")["symbols"]
                        if x.get("contractType") == "PERPETUAL"]
                f.write_text(json.dumps(syms))
                self.symbols = set(syms)
        return self.symbols

    def price_at(self, sym, t):
        f = self.cache / f"bn_px_{sym}_{t:%Y%m%d%H%M}.json"
        if f.exists():
            return json.loads(f.read_text())
        ms = int(t.timestamp() // 60 * 60000)
        try:
            r = self.get("klines", symbol=sym, interval="1m", startTime=ms - 60000, limit=1)
        except Exception:
            return None
        px = float(r[0][4]) if r else None
        f.write_text(json.dumps(px))
        return px


class FilePrices:
    """Prices supplied by hand or by an AI agent through any connector: a CSV with symbol, time_utc, price and
    optionally exchange_symbol (e.g. price_requests.csv written by this script, with the price column filled)."""
    name = "prices file"

    def __init__(self, path):
        self.px, self.sym = {}, {}
        with open(path, encoding="utf-8-sig", newline="") as f:
            for r in csv.DictReader(f):
                if not (r.get("price") or "").strip():
                    continue
                key = (r["symbol"].strip().upper(), r["time_utc"].strip()[:16])
                self.px[key] = float(r["price"])
                if (r.get("exchange_symbol") or "").strip():
                    self.sym[r["symbol"].strip().upper()] = r["exchange_symbol"].strip().upper()
        self._t = {}

    def map_symbol(self, sym):
        return self.sym.get(sym, sym) if any(k[0] == sym for k in self.px) else None

    def price_at(self, sym, t):
        rev = {v: k for k, v in self.sym.items()}
        return self.px.get((rev.get(sym, sym), f"{t:%Y-%m-%d %H:%M}"))


# ------------------------------------------------------------------ main logic
def load(path, since=None, until=None):
    out = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if line.strip():
            m = json.loads(line)
            m["t"] = datetime.fromisoformat(m["time"]).astimezone(timezone.utc) if m.get("time") else None
            if (not since or (m["t"] and m["t"] >= since)) and (not until or (m["t"] and m["t"] < until)):
                out.append(m)
    return sorted(out, key=lambda m: m["id"])


def audit(msgs, bybit=None, bind_days=14.0, market_tol=0.5):
    signals, events, unparsed = {}, [], []
    for m in msgs:
        text = m.get("text") or ""
        if not text.strip():
            continue
        ev, profit, src = events_of(text)
        is_ev = bool(ev)
        try:
            s, err, warn, notes = C.parse_signal(text)
        except Exception as e:                                       # pragma: no cover
            s, err, warn, notes = None, [f"parser: {e}"], [], []
        ok = bool(s and s["symbol"] and (s["entries"] or s["market_entry"]) and (s["stop"] is not None or s["tps"]))
        if is_ev and (m.get("reply_to") or not ok):              # a reply / a message without prices: a report
            events.append({"msg": m, "events": ev, "profit": profit, "src": src, "symbol": symbol_in(text)})
            continue
        if not ok:
            if (symbol_in(text) and len(re.findall(r"\d+(?:\.\d+)?", text)) >= 2
                    and len(LOOKS_LIKE_SIGNAL.findall(text)) >= 2):
                unparsed.append((m, "no entry + stop / take-profit prices found"))
            continue
        rec = {"msg": m, "s": s, "err": list(err), "warn": list(warn), "notes": list(notes), "symbol": s["symbol"],
               "bybit_symbol": None, "ref": None, "events": [], "excluded": None}
        if bybit and m.get("t"):
            try:
                bs = bybit.map_symbol(s["symbol"])
                if not bs and bybit.price_at(s["symbol"], m["t"]):      # delisted since: candles still exist
                    bs = s["symbol"]
                rec["bybit_symbol"] = bs
                if bs:
                    rec["ref"] = bybit.price_at(bs, m["t"])
                    if rec["ref"]:
                        s2, err2, warn2, notes2 = C.parse_signal(text, rec["ref"])
                        rec.update(s=s2, err=list(err2), warn=list(warn2), notes=list(notes2))
                else:
                    rec["excluded"] = f"no {bybit.name} USDT perpetual / price for this symbol"
            except Exception as e:
                rec["notes"].append(f"{bybit.name} lookup failed: {str(e)[:60]}")
        signals[m["id"]] = rec
    # bind events
    by_id = {m["id"]: m for m in msgs}
    ev_signal = {}
    unbound = []
    for e in events:
        m = e["msg"]
        sid = None
        r = m.get("reply_to")
        while r is not None and sid is None:
            if r in signals:
                sid = r
            elif r in ev_signal:
                sid = ev_signal[r]
            else:
                r = (by_id.get(r) or {}).get("reply_to")
        words = set(re.findall(r"[A-Z0-9]{2,20}", (m.get("text") or "").upper()))
        if sid is None and m.get("t"):
            match = (lambda x: x["symbol"] == e["symbol"]) if e["symbol"] else \
                (lambda x: re.sub(r"(USDT|USDC|BUSD|USD)$", "", x["symbol"]) in words)
            cands = [x for x in signals.values() if match(x) and x["msg"].get("t")
                     and x["msg"]["id"] < m["id"] and m["t"] - x["msg"]["t"] <= timedelta(days=bind_days)
                     and not closed(x)]
            if cands:
                sid = max(cands, key=lambda x: x["msg"]["id"])["msg"]["id"]
                e["bound_by"] = "symbol"
        if sid is None:
            unbound.append(e)
            continue
        e.setdefault("bound_by", "reply")
        ev_signal[m["id"]] = sid
        signals[sid]["events"].append(e)
    return signals, events, unbound, unparsed


def closed(rec):
    return any(k in ("tp_all", "stop", "trailing_stop", "cancelled", "closed_opposite", "closed")
               for e in rec["events"] for k, _ in e["events"])


def claim(rec):
    s = rec["s"]
    ent, tp, stop, status, profit, t_end, src = 0, 0, False, None, None, None, set()
    for e in rec["events"]:
        src.add(e["src"])
        for k, n in e["events"]:
            if k == "entry":
                ent = max(ent, n or 0)
            elif k == "entries_all":
                ent = max(ent, len(s["entries"]) or 1)
            elif k == "tp":
                tp = max(tp, n or 0)
            elif k == "tp_all":
                tp = max(tp, len(s["tps"]) or tp)
                status = status or "tp_all"
            elif k in ("stop", "trailing_stop"):
                stop = True
                status = status or ("stop_after_tp" if tp > 0 or k == "trailing_stop" else "stop")
            elif k in ("cancelled", "closed_opposite", "closed"):
                status = status or {"cancelled": "cancelled", "closed_opposite": "closed_opposite"}.get(k, "closed")
        if e["profit"] is not None:
            profit = e["profit"]
        if e["msg"].get("t"):
            t_end = e["msg"]["t"]
    if tp and ent == 0:
        ent = 1
    if status is None:
        status = ("open_tp" if tp else "open_entry" if ent else "no_report") if rec["events"] else "no_report"
    lev = s.get("leverage")
    win = (profit > 0) if profit is not None else (status in ("tp_all", "stop_after_tp") or tp > 0)
    return {"win": win, "entries_hit": ent, "tps_hit": tp, "stop_hit": stop, "status": status, "profit": profit,
            "profit_position": (profit / float(lev)) if profit is not None and lev else None,
            "last_report": t_end, "source": "+".join(sorted(src)) or "-"}


def backtest_row(rec, market_tol):
    """Signal -> dca-backtester row, or a reason why it cannot be backtested."""
    s = rec["s"]
    if rec["excluded"]:
        return None, rec["excluded"]
    if s["signal_type"] == "breakout":
        return None, "breakout signal (enters on a break, not a ladder against the trade): not supported"
    side = s["side"]
    entries = list(s["entries"])
    if not entries and s["market_entry"] and rec["ref"]:
        entries = [rec["ref"]]
    if not entries:
        return None, "market entry without a price (use --prices or --prices-file for the price at the signal time)"
    if side not in ("long", "short"):
        return None, "direction unknown"
    if s["stop"] is None:
        return None, "no stop-loss"
    sign = 1 if side == "long" else -1
    entries = sorted(set(entries), reverse=(sign > 0))         # Cornix: E1 nearest, ladder against the trade
    if any(sign * (e - s["stop"]) <= 0 for e in entries):
        return None, "stop is not beyond every entry"
    tps = sorted(set(x for x in s["tps"] if sign * (x - entries[0]) > 0), reverse=(sign < 0))
    e1_market = ""
    if rec["ref"]:
        e1_market = "true" if sign * (rec["ref"] - entries[0]) <= entries[0] * market_tol / 100 else "false"
    trig_pct = trail_pct = stop_mode = ""
    st, tg = s.get("stop_trailing"), s.get("trigger")
    if st and tg:
        if not tps and st == "percent_below_highest" and tg[0] == "percent" and s.get("stop_trailing_pct"):
            trig_pct, trail_pct = f"{tg[1]:g}", f"{float(s['stop_trailing_pct']):g}"   # = the trailing exit
        elif tps:
            stop_mode = st + (f":{float(s['stop_trailing_pct']):g}" if s.get("stop_trailing_pct") else "") + \
                f":{tg[0]}:{tg[1]:g}"
    t = rec["msg"]["t"]
    return {"trigger_pct": trig_pct, "trail_pct": trail_pct, "stop_mode": stop_mode,
            "time": f"{t:%Y-%m-%d %H:%M}", "symbol": rec["bybit_symbol"] or s["symbol"], "side": side,
            "entries": ";".join(f"{x:g}" for x in entries), "stop": f"{s['stop']:g}",
            "tps": ";".join(f"{x:g}" for x in tps), "e1_market": e1_market, "msg_id": rec["msg"]["id"],
            "leverage": s.get("leverage") or "", "channel_symbol": s["symbol"]}, None


def write_outputs(out, msgs, signals, events, unbound, unparsed, source, market_tol):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    rows, skipped = [], Counter()
    for rec in signals.values():
        row, why = backtest_row(rec, market_tol)
        rec["bt"] = row
        rec["bt_skip"] = why
        if row:
            rows.append(row)
        else:
            skipped[why] += 1
    cols = ["time", "symbol", "side", "entries", "stop", "tps", "e1_market", "trigger_pct", "trail_pct", "stop_mode",
            "msg_id", "leverage", "channel_symbol"]
    with (out / "signals.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows(rows)
    claims = {}
    with (out / "claimed_results.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["msg_id", "time", "symbol", "side", "entries", "tps", "stop", "leverage", "claimed_status",
                    "entries_hit", "tps_hit", "stop_hit", "claimed_profit_pct", "claimed_profit_position_pct",
                    "last_report_utc", "report_source", "edited", "cornix_errors", "notes"])
        for sid, rec in signals.items():
            c = claim(rec)
            claims[sid] = c
            s = rec["s"]
            w.writerow([sid, f"{rec['msg']['t']:%Y-%m-%d %H:%M}" if rec["msg"].get("t") else "", s["symbol"],
                        s["side"], ";".join(f"{x:g}" for x in s["entries"]), ";".join(f"{x:g}" for x in s["tps"]),
                        "" if s["stop"] is None else f"{s['stop']:g}", s.get("leverage") or "", c["status"],
                        c["entries_hit"], c["tps_hit"], c["stop_hit"],
                        "" if c["profit"] is None else c["profit"],
                        "" if c["profit_position"] is None else round(c["profit_position"], 3),
                        f"{c['last_report']:%Y-%m-%d %H:%M}" if c["last_report"] else "", c["source"],
                        rec["msg"].get("edited"), " | ".join(rec["err"]), " | ".join(rec["notes"])])
    with (out / "price_requests.csv").open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["msg_id", "symbol", "time_utc", "price", "exchange_symbol"])
        for sid, rec in signals.items():
            if rec["msg"].get("t"):
                w.writerow([sid, rec["s"]["symbol"], f"{rec['msg']['t']:%Y-%m-%d %H:%M}",
                            "" if rec["ref"] is None else rec["ref"], rec["bybit_symbol"] or ""])
    with (out / "unparsed.txt").open("w", encoding="utf-8") as f:
        for m, why in unparsed:
            f.write(f"===== msg {m['id']} | {m.get('time')} | {why}\n{m.get('text')}\n\n")
        for rec in signals.values():
            if rec["bt_skip"]:
                f.write(f"===== msg {rec['msg']['id']} | {rec['msg'].get('time')} | parsed, not backtestable: "
                        f"{rec['bt_skip']}\n{rec['msg'].get('text')}\n\n")
    # report
    ids = [m["id"] for m in msgs]
    gaps = [(a + 1, b - 1) for a, b in zip(ids, ids[1:]) if b - a > 1]
    # Cornix deletes a posted signal and reposts it with its buttons: one missing id right before the signal
    sig_ids = set(signals)
    cornix_gaps = [g for g in gaps if g[0] == g[1] and g[1] + 1 in sig_ids]
    other_gaps = [g for g in gaps if g not in cornix_gaps]
    missing = sum(b - a + 1 for a, b in other_gaps)
    st = Counter(c["status"] for c in claims.values())
    closed_ = [c for c in claims.values() if c["status"] in ("tp_all", "stop", "stop_after_tp", "closed")]
    wins = [c for c in closed_ if c["win"]]
    reported_tp = sum(c["tps_hit"] > 0 for c in claims.values())
    reported_stop = sum(c["status"] in ("stop", "stop_after_tp") and c["profit"] is not None and c["profit"] < 0
                        or c["status"] == "stop" and c["profit"] is None for c in claims.values())
    prof = [c["profit"] for c in claims.values() if c["profit"] is not None]
    edited = sum(bool(r["msg"].get("edited")) for r in signals.values())
    first = next((m for m in msgs if m.get("t")), None)
    last = next((m for m in reversed(msgs) if m.get("t")), None)
    by_month = defaultdict(lambda: Counter())
    for sid, c in claims.items():
        t = signals[sid]["msg"].get("t")
        if t:
            k = f"{t:%Y-%m}"
            by_month[k]["signals"] += 1
            by_month[k][c["status"]] += 1
    L = [f"# Signal channel audit: {source}", "",
         f"Messages {len(msgs)}" + (f" | {first['t']:%Y-%m-%d} .. {last['t']:%Y-%m-%d} UTC" if first else ""), "",
         "## What was found", "", "| | count |", "|---|---|",
         f"| signals parsed | {len(signals)} |",
         f"| backtestable (signals.csv) | {len(rows)} |",
         *[f"| not backtestable: {k} | {v} |" for k, v in skipped.most_common()],
         f"| look like signals, not parsed (unparsed.txt) | {len(unparsed)} |",
         f"| result reports (Cornix / hand-written) | {len(events)} "
         f"({sum(e['src'] == 'cornix' for e in events)} / {sum(e['src'] == 'manual' for e in events)}) |",
         f"| reports bound to a signal: by reply / by symbol | {sum(e.get('bound_by') == 'reply' for e in events)}"
         f" / {sum(e.get('bound_by') == 'symbol' for e in events)} |",
         f"| reports not bound to any signal | {len(unbound)} |",
         f"| signals with Cornix format errors | {sum(bool(r['err']) for r in signals.values())} |",
         f"| signals edited after posting | {edited} |",
         f"| prices rescaled (written without decimals) | "
         f"{sum(any('read as' in n for n in r['notes']) for r in signals.values())} |",
         f"| one missing id right before a signal (Cornix reposts a signal with its buttons) | {len(cornix_gaps)} |",
         f"| other missing message ids (deleted / service / album parts) | {missing} in {len(other_gaps)} gaps |", "",
         "## What the channel claims", "", "| status | signals |", "|---|---|"]
    names = {"tp_all": "all take-profits", "stop_after_tp": "take-profit(s), then stop / trailing stop",
             "stop": "stop-loss before any take-profit", "open_tp": "take-profit(s), no final report",
             "open_entry": "entry filled, no further report", "cancelled": "cancelled",
             "closed_opposite": "closed by an opposite signal", "closed": "closed (profit/loss line only)",
             "no_report": "NO report at all"}
    for k, v in st.most_common():
        L.append(f"| {names.get(k, k)} | {v} |")
    L += ["",
          f"Claimed win rate (closed signals): {100 * len(wins) / max(len(closed_), 1):.1f}% of {len(closed_)}"
          f" | signals with a reported take-profit: {reported_tp} | reported losses: {reported_stop}",
          (f"Claimed profit lines: {len(prof)}, mean {sum(prof) / len(prof):+.2f}% (Cornix profit is % of MARGIN, "
           f"with leverage)" if prof else "No profit / loss lines found."), ""]
    if by_month:
        L += ["## By month", "", "| month | signals | all TPs | TP then stop | stop | no report |",
              "|---|---|---|---|---|---|"]
        for k in sorted(by_month):
            c = by_month[k]
            L.append(f"| {k} | {c['signals']} | {c['tp_all']} | {c['stop_after_tp']} | {c['stop']} | "
                     f"{c['no_report']} |")
        L.append("")
    flags = []
    if st["no_report"] > 0.2 * max(len(signals), 1):
        flags.append(f"{st['no_report']} of {len(signals)} signals have no result report at all: the claimed win "
                     f"rate counts only the reported ones. Backtest ALL signals to see what the silent ones did.")
    if len(wins) >= 20 and reported_stop < 0.03 * len(wins):
        flags.append(f"{reported_stop} stop-loss reports against {len(wins)} claimed wins: losses may be "
                     f"reported less often than wins (or deleted).")
    if missing > 0.1 * max(len(msgs), 1):
        flags.append(f"{missing} message ids are missing ({100 * missing / max(len(msgs) + missing, 1):.0f}% of the "
                     f"id range). Albums and service messages explain some; deleted signals cannot be seen.")
    if edited:
        flags.append(f"{edited} signals were edited after posting: the preview shows only the final text, so a "
                     f"price changed after the fact would not be visible.")
    L += ["## Red flags", ""] + ([f"- {x}" for x in flags] if flags else ["- none of the automatic checks fired"]) + [
        "", "## Next step", "",
        "Backtest every signal (not only the reported ones) with dca-backtester, then compare with the claims:", "",
        "```bash",
        f"python3 dca_backtest.py {out / 'signals.csv'} --out bt --tp-ratios \"<the channel's TP ratios>\" "
        f"--stop-mode \"<its stop after TPs>\"",
        f"python3 compare_claims.py {out / 'claimed_results.csv'} bt/trades.csv",
        "```", "",
        "Limits: only what is still in the channel can be checked (deleted messages are invisible); the web "
        "preview shows the final text of edited messages; times are UTC; Cornix profit % includes leverage. "
        "Not financial advice."]
    (out / "audit_report.md").write_text("\n".join(L) + "\n", encoding="utf-8")
    return L


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("messages", help="messages.jsonl from fetch_channel.py")
    ap.add_argument("--out", default="audit_out")
    ap.add_argument("--since", help="UTC date, e.g. 2026-11-17 (the report shows the period)")
    ap.add_argument("--until", help="UTC date, exclusive")
    ap.add_argument("--last-days", type=float, help="only the last N days before --until (or now)")
    ap.add_argument("--prices", choices=("bybit", "binance", "none"), default="none",
                    help="price at the signal time from a public API (no key): maps symbols to USDT perpetuals, fixes "
                         "prices written without decimals, marks market entries. none: write price_requests.csv")
    ap.add_argument("--bybit", action="store_true", help="same as --prices bybit")
    ap.add_argument("--prices-file", help="prices from a CSV (symbol,time_utc,price[,exchange_symbol]) - e.g. "
                                          "price_requests.csv filled by an AI agent through any exchange connector")
    ap.add_argument("--cache", default=str(Path.home() / ".cache" / "signal_auditor"))
    ap.add_argument("--bind-days", type=float, default=14.0,
                    help="a report that is not a reply binds to the latest open signal of its symbol this recent")
    ap.add_argument("--market-tol", type=float, default=0.5,
                    help="E1 within this %% of the price at the signal time counts as a market entry")
    ap.add_argument("--source", default="", help="channel name for the report title")
    a = ap.parse_args()
    until = datetime.fromisoformat(a.until).replace(tzinfo=timezone.utc) if a.until else None
    since = datetime.fromisoformat(a.since).replace(tzinfo=timezone.utc) if a.since else None
    if a.last_days:
        since = (until or datetime.now(timezone.utc)) - timedelta(days=a.last_days)
    msgs = load(a.messages, since, until)
    if not msgs:
        raise SystemExit("no messages")
    src = a.prices if not a.bybit else "bybit"
    pricer = FilePrices(a.prices_file) if a.prices_file else \
        (Bybit(a.cache) if src == "bybit" else Binance(a.cache) if src == "binance" else None)
    signals, events, unbound, unparsed = audit(msgs, pricer, a.bind_days,
                                               a.market_tol)
    L = write_outputs(a.out, msgs, signals, events, unbound, unparsed, a.source or Path(a.messages).stem,
                      a.market_tol)
    print("\n".join(L[:40]))
    print(f"\n[OUT] {a.out}/audit_report.md | signals.csv | claimed_results.csv | unparsed.txt")


if __name__ == "__main__":
    main()
