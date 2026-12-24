#!/usr/bin/env python3
"""Batch-audit real make.fun board data: deterministic EV tool vs naive entry.
Real data: scan-2026-12-24-morning.json (50 open bounties fetched that morning).
Question traces answer: why did the agent earn $0? It never computed
paid_places/submissions or expected value before entering.
"""
import json, os, statistics
from agent import span, SPAN_LOG, DSN
try:
    import sentry_sdk
except ImportError:
    sentry_sdk = None

SCAN = os.environ.get("BOARD_SNAPSHOT") or os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "board_snapshot.json")

def ev_tool(b):
    with span("gen_ai.execute_tool", "execute_tool win_probability",
              **{"gen_ai.tool.name": "win_probability", "slug": b["slug"]}) as s:
        subs = max(b.get("submissionCount") or 1, 1)
        paid = b.get("paidPlaces") or 0
        fee = float(b.get("entryFeeUsd") or 0)
        pot = float(b.get("potUsd") or b.get("rewardAmount") or 0)
        p_place = paid / subs
        # crude EV: uniform skill, average paid prize = pot/paid
        ev = p_place * (pot / paid if paid else 0) - fee
        s.set("submissions", subs); s.set("paid_places", paid)
        s.set("p_place", round(p_place, 4)); s.set("ev_usd", round(ev, 3))
        return {"slug": b["slug"], "subs": subs, "paid": paid, "fee": fee,
                "pot": pot, "p_place": round(p_place, 4), "ev": round(ev, 3)}

def main():
    if sentry_sdk and DSN:
        sentry_sdk.init(dsn=DSN, traces_sample_rate=1.0)
    board = json.load(open(SCAN))
    with span("gen_ai.invoke_agent", "invoke_agent BountyScoutBatch",
              **{"gen_ai.agent.name": "BountyScout"}):
        rows = [ev_tool(b) for b in board]
    free = [r for r in rows if r["fee"] == 0]
    paid = [r for r in rows if r["fee"] > 0]
    def agg(rs):
        return {"n": len(rs),
                "median_subs": statistics.median([r["subs"] for r in rs]) if rs else None,
                "median_p_place": round(statistics.median([r["p_place"] for r in rs]), 4) if rs else None,
                "median_ev": round(statistics.median([r["ev"] for r in rs]), 3) if rs else None}
    entered = [r for r in rows if any(k in r["slug"] for k in
               ("escape", "kart", "open-world", "desk-sharpe"))]
    out = {"board_size": len(rows), "free": agg(free), "paid_small": agg(paid),
           "free_rows": sorted(free, key=lambda r: -r["subs"]),
           "best_ev_paid": sorted(paid, key=lambda r: -r["ev"])[:5],
           "spans_emitted": len(SPAN_LOG)}
    if sentry_sdk and DSN:
        sentry_sdk.flush(timeout=5)
    print(json.dumps(out, indent=2))
    json.dump(out, open("batch_results.json", "w"), indent=2)

if __name__ == "__main__":
    main()
