#!/usr/bin/env python3
"""
fetch_channel.py - download the messages of a PUBLIC Telegram channel from its web preview (t.me/s/<channel>)
or read a Telegram Desktop export (result.json), and write one JSON line per message.

  python3 fetch_channel.py <channel or https://t.me/channel> --since 2026-10-01 --out messages.jsonl
  python3 fetch_channel.py --export result.json --out messages.jsonl

Output fields: id, time (UTC ISO), text, reply_to (message id or null), media (photo/video/document/null),
edited (true/false), views (text as shown). A gap report lists message ids that are missing between the
first and the last message: deleted messages, service messages or the extra ids of a media album.

No login and no API keys: only the public preview is read. Private channels need a Telegram Desktop
export (Settings > Advanced > Export Telegram data, format JSON). Standard library only.
"""
from __future__ import annotations

import argparse
import html
import json
import re
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"


def channel_name(s):
    s = s.strip().rstrip("/")
    m = re.search(r"(?:t\.me|telegram\.me)/(?:s/)?([A-Za-z0-9_]{4,})", s)
    return (m.group(1) if m else s.lstrip("@")).strip()


def _inner_div(chunk, start):
    """Return the inner HTML of the <div> whose opening tag ends at `start`, counting nested divs."""
    depth, i = 1, start
    for m in re.finditer(r"<(/?)div\b[^>]*>", chunk[start:]):
        depth += -1 if m.group(1) else 1
        if depth == 0:
            return chunk[start:start + m.start()]
    return chunk[start:]


def html_text(fragment):
    t = re.sub(r"<br\s*/?>", "\n", fragment)
    t = re.sub(r"<img[^>]*alt=\"([^\"]*)\"[^>]*>", r"\1", t)     # emoji as images
    t = re.sub(r"<[^>]+>", "", t)
    return html.unescape(t).replace("\u00a0", " ").strip()


def parse_page(page, channel):
    """Messages of one t.me/s page (oldest first)."""
    out = []
    parts = re.split(r'(?=<div class="tgme_widget_message_wrap)', page)
    for chunk in parts:
        m = re.search(r'data-post="([^"/]+)/(\d+)"', chunk)
        if not m:
            continue
        mid = int(m.group(2))
        reply = None
        rm = re.search(r'<a class="tgme_widget_message_reply[^"]*"[^>]*?href="[^"]*?/(\d+)(?:\?[^"]*)?"', chunk)
        if rm:
            reply = int(rm.group(1))
        text = ""
        tm = re.search(r'<div class="tgme_widget_message_text js-message_text[^"]*"[^>]*>', chunk)
        if tm:
            text = html_text(_inner_div(chunk, tm.end()))
        dt = re.search(r'<time[^>]*datetime="([^"]+)"', chunk)
        tstamp = None
        if dt:
            tstamp = datetime.fromisoformat(dt.group(1)).astimezone(timezone.utc).isoformat()
        media = None
        for kind, pat in (("photo", "tgme_widget_message_photo"), ("video", "tgme_widget_message_video"),
                          ("document", "tgme_widget_message_document")):
            if pat in chunk:
                media = kind
                break
        views = re.search(r'<span class="tgme_widget_message_views">([^<]*)</span>', chunk)
        edited = bool(re.search(r'tgme_widget_message_meta">\s*edited', chunk))
        out.append({"id": mid, "time": tstamp, "text": text, "reply_to": reply, "media": media, "edited": edited,
                    "views": views.group(1) if views else None})
    return out


def fetch(channel, since=None, max_pages=400, sleep=1.0, before=None):
    msgs, seen = {}, set()
    for page_no in range(max_pages):
        url = f"https://t.me/s/{channel}" + (f"?before={before}" if before else "")
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "en"})
        with urllib.request.urlopen(req, timeout=30) as r:
            page = r.read().decode("utf-8", "replace")
        got = parse_page(page, channel)
        if not got:
            if page_no == 0 and "tgme_channel_info" not in page:
                raise SystemExit(f"t.me/s/{channel}: no public preview (private channel? wrong name?). "
                                 f"Use a Telegram Desktop export (--export result.json).")
            break
        new = [m for m in got if m["id"] not in seen]
        for m in new:
            seen.add(m["id"])
            msgs[m["id"]] = m
        oldest = min(m["id"] for m in got)
        t_old = min((m["time"] for m in got if m["time"]), default=None)
        print(f"[FETCH] page {page_no + 1}: {len(new)} new | oldest id {oldest} | {t_old}", file=sys.stderr)
        if not new or oldest <= 1 or (since and t_old and t_old < since):
            break
        before = oldest
        time.sleep(sleep)
    return [msgs[k] for k in sorted(msgs) if not since or (msgs[k]["time"] or "") >= since]


def export_text(t):
    if isinstance(t, str):
        return t
    return "".join(x if isinstance(x, str) else x.get("text", "") for x in t or [])


def read_export(path):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    out = []
    for m in data.get("messages", []):
        if m.get("type") != "message":
            continue
        if m.get("date_unixtime"):
            t = datetime.fromtimestamp(int(m["date_unixtime"]), timezone.utc).isoformat()
        else:                                            # old exports: local time of the exporting computer
            t = m.get("date")
        media = "photo" if m.get("photo") else ("video" if m.get("media_type") in ("video_file", "animation")
                                                else ("document" if m.get("file") else None))
        out.append({"id": int(m["id"]), "time": t, "text": export_text(m.get("text")).strip(),
                    "reply_to": m.get("reply_to_message_id"), "media": media,
                    "edited": bool(m.get("edited") or m.get("edited_unixtime")), "views": None})
    if out and not any(m.get("date_unixtime") for m in data.get("messages", [])):
        print("[WARN] this export has no date_unixtime: times are the LOCAL time of the exporting computer, "
              "convert them to UTC", file=sys.stderr)
    return sorted(out, key=lambda m: m["id"])


def gaps(msgs):
    ids = [m["id"] for m in msgs]
    miss = []
    for a, b in zip(ids, ids[1:]):
        if b - a > 1:
            miss.append((a + 1, b - 1))
    return miss


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("channel", nargs="?", help="channel name, @name or https://t.me/name")
    ap.add_argument("--export", help="Telegram Desktop export result.json instead of the web preview")
    ap.add_argument("--since", help="UTC date, e.g. 2026-10-01 (web preview: stop paging before it)")
    ap.add_argument("--max-pages", type=int, default=400, help="web preview pages (about 20 messages each)")
    ap.add_argument("--sleep", type=float, default=1.0, help="seconds between pages")
    ap.add_argument("--out", default="messages.jsonl")
    a = ap.parse_args()
    since = (a.since + "T00:00:00+00:00") if a.since and len(a.since) == 10 else a.since
    if a.export:
        msgs = [m for m in read_export(a.export) if not since or (m["time"] or "") >= since]
        source = f"export {a.export}"
    elif a.channel:
        ch = channel_name(a.channel)
        msgs = fetch(ch, since, a.max_pages, a.sleep)
        source = f"https://t.me/s/{ch}"
    else:
        raise SystemExit("give a channel or --export result.json")
    with open(a.out, "w", encoding="utf-8") as f:
        for m in msgs:
            f.write(json.dumps(m, ensure_ascii=False) + "\n")
    g = gaps(msgs)
    missing = sum(b - a_ + 1 for a_, b in g)
    print(f"[OUT] {a.out}: {len(msgs)} messages from {source}"
          + (f" | {msgs[0]['time'][:10]} .. {msgs[-1]['time'][:10]}" if msgs and msgs[0]["time"] else ""))
    if g:
        print(f"[GAPS] {missing} message ids missing in {len(g)} gaps (deleted, service messages or album parts); "
              f"largest: " + ", ".join(f"{x}-{y}" for x, y in sorted(g, key=lambda r: r[0] - r[1])[:5]))


if __name__ == "__main__":
    main()
