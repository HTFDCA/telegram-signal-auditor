"""Offline tests (no network): python3 tests/test_auditor.py"""
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import audit as A  # noqa: E402
import fetch_channel as F  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def msg_html(mid, t, text, reply=None, edited=False, photo=False):
    rep = (f'<a class="tgme_widget_message_reply user-color-default" href="https://t.me/demo/{reply}"><div class="tgme_widget_message_'
           f'author accent_color"><span class="tgme_widget_message_author_name">Demo</span></div>'
           f'<div class="tgme_widget_message_text js-message_reply_text" dir="auto">quoted</div></a>') if reply else ""
    ph = '<a class="tgme_widget_message_photo_wrap" href="#"></a>' if photo else ""
    body = text.replace("\n", "<br/>")
    return (f'<div class="tgme_widget_message_wrap js-widget_message_wrap"><div class="tgme_widget_message '
            f'text_not_supported_wrap js-widget_message" data-post="demo/{mid}" data-view="x">'
            f'<div class="tgme_widget_message_bubble">{rep}{ph}'
            f'<div class="tgme_widget_message_text js-message_text" dir="auto">{body}</div>'
            f'<div class="tgme_widget_message_footer compact js-message_footer"><div class="tgme_widget_message_info '
            f'short js-message_info"><span class="tgme_widget_message_views">1.2K</span><span class="tgme_widget_'
            f'message_meta">{"edited " if edited else ""}<a class="tgme_widget_message_date" href="https://t.me/demo/'
            f'{mid}"><time datetime="{t}" class="time">10:00</time></a></span></div></div></div></div></div>')


def test_parse_page():
    page = "<html><body>" + msg_html(10, "2026-12-01T10:00:00+00:00", "#BTC/USDT\nBuy 100 &amp; more<b>!</b>") + \
           msg_html(11, "2026-12-01T12:00:00+02:00", "<i class=\"emoji\"><b>✅</b></i> TP1 hit", reply=10,
                    edited=True, photo=True) + "</body></html>"
    m = F.parse_page(page, "demo")
    assert [x["id"] for x in m] == [10, 11]
    assert m[0]["text"] == "#BTC/USDT\nBuy 100 & more!" and m[0]["reply_to"] is None
    assert m[1]["reply_to"] == 10 and m[1]["edited"] and m[1]["media"] == "photo"
    assert m[1]["time"] == "2026-12-01T10:00:00+00:00" and m[1]["text"] == "✅ TP1 hit"
    assert F.channel_name("https://t.me/s/freesignalsch") == "freesignalsch" and F.channel_name("@abc_d") == "abc_d"


def test_export_json():
    data = {"messages": [
        {"id": 5, "type": "message", "date": "2026-12-01T12:00:00", "date_unixtime": "1764590400",
         "text": ["#ETH/USDT ", {"type": "bold", "text": "Entry: 2000"}, "\nStop: 1900\nTP1: 2100"]},
        {"id": 6, "type": "service", "action": "pin_message"},
        {"id": 7, "type": "message", "date_unixtime": "1764594000", "text": "Stop Target Hit ⛔", "reply_to_message_id": 5}]}
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "result.json"
        p.write_text(json.dumps(data), encoding="utf-8")
        m = F.read_export(p)
    assert [x["id"] for x in m] == [5, 7] and m[0]["time"] == "2025-12-01T12:00:00+00:00"
    assert "Entry: 2000" in m[0]["text"] and m[1]["reply_to"] == 5


def test_events():
    ev, p, src = A.events_of("Bybit USDT\n#SOL/USDT Take-Profit target 2 ✅\nProfit: 24.5% 📈\nPeriod: 3 Hours")
    assert ev == [("tp", 2)] and p == 24.5 and src == "cornix"
    ev, p, _ = A.events_of("#SOL/USDT Stop Target Hit ⛔\nLoss: 39.2% 📉")
    assert ev == [("stop", None)] and p == -39.2
    assert A.events_of("#X/USDT All entry targets achieved")[0] == [("entries_all", None)]
    assert A.events_of("Closed at trailing stoploss after reaching take profit ⚠️")[0] == [("trailing_stop", None)]
    assert A.events_of("BTC target 3 hit 🔥🔥")[0] == [("tp", 3)]
    assert A.events_of("ETH stopped out, next one")[0] == [("stop", None)]


def run_demo(tmp):
    msgs = [
        dict(id=1, time="2026-12-01T10:00:00+00:00", text="🔥 #ADA/USDT LONG\nBuy 0.4256 0.418\nTP1: 0.44\nTP2: 0.455\n"
             "SL 4050\nLev 10x"),
        dict(id=2, time="2026-12-01T11:00:00+00:00", text="#ADA/USDT Take-Profit target 1 ✅\nProfit: 33.4%",
             reply_to=1),
        dict(id=3, time="2026-12-01T13:00:00+00:00", text="#ADA/USDT All take-profit targets achieved 😎\n"
             "Profit: 69.1%", reply_to=2),
        dict(id=5, time="2026-12-02T09:00:00+00:00", text="ETHUSDT SHORT\nEntry: 2000 - 2050\nTargets: 1950 1900\n"
             "Stop: 2120", edited=True),
        dict(id=6, time="2026-12-02T15:00:00+00:00", text="ETH stop loss hit"),
        dict(id=7, time="2026-12-03T09:00:00+00:00", text="SOL/USDT\nShort Isolated x5\nEnter below 100-98\n"
             "Target 1: 95\nStop: 103"),
        dict(id=8, time="2026-12-03T10:00:00+00:00", text="#DOGE/USDT long now!! entry around 0.1 to 0.098, "
             "targets 0.11 0.12, stop under 0.09 maybe"),
        dict(id=9, time="2026-12-04T09:00:00+00:00", text="#XRP/USDT\nEntry Targets:\n1) 0.52\n2) 0.51\n"
             "Take-Profit Targets:\n1) 0.54\nStop Targets:\n1) 0.49"),
    ]
    p = Path(tmp) / "messages.jsonl"
    p.write_text("\n".join(json.dumps(m) for m in msgs), encoding="utf-8")
    ms = A.load(p)
    sig, ev, unb, unp = A.audit(ms)
    A.write_outputs(Path(tmp) / "out", ms, sig, ev, unb, unp, "demo", 0.5)
    return sig, ev, unb, unp


def test_audit_end_to_end():
    with tempfile.TemporaryDirectory() as d:
        sig, ev, unb, unp = run_demo(d)
        assert set(sig) == {1, 5, 7, 9}, set(sig)
        assert sig[1]["s"]["stop"] == 0.405                     # 4050 rescaled to the signal's prices
        c1 = A.claim(sig[1])
        assert c1["status"] == "tp_all" and c1["tps_hit"] == 2 and c1["profit"] == 69.1
        assert abs(c1["profit_position"] - 6.91) < 1e-9
        c5 = A.claim(sig[5])
        assert c5["status"] == "stop" and sig[5]["events"][0]["bound_by"] == "symbol"
        assert A.claim(sig[9])["status"] == "no_report"
        assert [m["id"] for m, _ in unp] == [8]
        out = Path(d) / "out"
        rows = (out / "signals.csv").read_text().splitlines()
        assert rows[0].startswith("time,symbol,side,entries,stop,tps")
        assert any("ADAUSDT,long,0.4256;0.418,0.405,0.44;0.455" in r for r in rows), rows
        assert any("ETHUSDT,short,2000;2050,2120,1950;1900" in r for r in rows), rows
        assert not any("SOLUSDT" in r for r in rows)            # breakout: not a ladder, not backtested
        rep = (out / "audit_report.md").read_text()
        assert "NO report at all" in rep and "signals edited after posting | 1" in rep, rep
        assert "breakout" in (out / "unparsed.txt").read_text()
        # compare with a fake dca-backtester output
        trades = Path(d) / "trades.csv"
        trades.write_text("time_utc,symbol,side,reason,pnl_pct,tps_hit\n"
                          "2026-12-01 10:00,ADAUSDT,long,sl,-3.1,0\n"
                          "2026-12-02 09:00,ETHUSDT,short,sl,-3.0,0\n"
                          "2026-12-04 09:00,XRPUSDT,long,sl,-2.0,0\n")
        import compare_claims as CC
        sys.argv = ["x", str(out), str(trades), "--out", str(Path(d) / "cmp.md")]
        CC.main()
        cmp_ = (Path(d) / "cmp.md").read_text()
        assert "CLAIMED WIN, backtest: stop | 1" in cmp_, cmp_
        assert "silent: backtest LOSS | 1" in cmp_ and "claim confirmed: stop | 1" in cmp_



def test_prices_file():
    with tempfile.TemporaryDirectory() as d:
        sig, *_ = run_demo(d)
        req = Path(d) / "out" / "price_requests.csv"
        lines = req.read_text().splitlines()
        assert lines[0] == "msg_id,symbol,time_utc,price,exchange_symbol" and len(lines) == 5
        # an agent fills the price of the ADA signal (written without decimals elsewhere) through a connector
        filled = [lines[0]] + [l.replace(",,", ",0.4258,", 1) if "ADAUSDT" in l else l for l in lines[1:]]
        req.write_text("\n".join(filled))
        msgs = A.load(Path(d) / "messages.jsonl")
        s2, *_ = A.audit(msgs, A.FilePrices(req))
        assert s2[1]["ref"] == 0.4258 and s2[1]["bybit_symbol"] == "ADAUSDT"
        row, why = A.backtest_row(s2[1], 0.5)
        assert row["e1_market"] == "true", row               # price at E1: market entry
        assert s2[5]["excluded"]                               # no price for ETH in the file


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
