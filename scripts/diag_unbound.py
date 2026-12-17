#!/usr/bin/env python3
"""Debug helper: show reports that were not bound to a signal and 'closed' claims. python3 diag_unbound.py messages.jsonl"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import audit as A  # noqa: E402

ms = A.load(sys.argv[1])
s, e, u, p = A.audit(ms)
print("unbound reports:", len(u))
for x in u[:15]:
    print("-----", x["msg"]["id"], "reply_to", x["msg"].get("reply_to"), x["events"], repr(x["msg"]["text"][:300]))
c = [r for r in s.values() if A.claim(r)["status"] == "closed"]
print("\nclosed (profit line only):", len(c))
for r in c[:8]:
    print("=====", r["msg"]["id"], r["symbol"], [(x["msg"]["id"], x["events"], x["msg"]["text"][:200]) for x in r["events"][:3]])
