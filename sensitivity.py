#!/usr/bin/env python3
"""EV sensitivity sweep: price all 50 real board fields under submission-count
multipliers (crowd grows/shrinks) — one trace per multiplier, 50 tool spans
each. Answers: does 'free fields ~0.33%, paid EV negative' survive perturbation?"""
import json, os, statistics
from agent import span, SPAN_LOG, DSN
try:
    import sentry_sdk
except ImportError:
    sentry_sdk = None
HERE = os.path.dirname(os.path.abspath(__file__))
MULTS = [0.25, 0.5, 1, 2, 4, 8]

def price(b, mult):
    subs = max(round((b.get("submissionCount") or 1) * mult), 1)
    paid = b.get("paidPlaces") or 0
    fee = float(b.get("entryFeeUsd") or 0)
    pot = float(b.get("potUsd") or b.get("rewardAmount") or 0)
    with span("gen_ai.execute_tool", "execute_tool win_probability",
              **{"gen_ai.tool.name": "win_probability", "slug": b["slug"],
                 "scenario_submissions_multiplier": mult}) as s:
        p = paid / subs if subs else 0
        ev = p * (pot / paid if paid else 0) - fee
        decision = "enter" if ev > 0 and p >= 0.01 else "skip-field-too-crowded"
        s.set("submissions", subs); s.set("paid_places", paid)
        s.set("p_place", round(p, 6)); s.set("ev_usd", round(ev, 4)); s.set("decision", decision)
        return {"slug": b["slug"], "fee": fee, "subs": subs, "p_place": p, "ev": ev, "decision": decision}

def main():
    if sentry_sdk and DSN:
        sentry_sdk.init(dsn=DSN, traces_sample_rate=1.0)
    board = json.load(open(os.path.join(HERE, "board_snapshot.json")))
    table = []
    for mult in MULTS:
        with span("gen_ai.invoke_agent", "invoke_agent BountyScoutSensitivity",
                  **{"gen_ai.agent.name": "BountyScout", "scenario_multiplier": mult}) as root:
            rows = [price(b, mult) for b in board]
            root.set("decision", "sensitivity-sweep")
            root.set("failure_reason", "none")
            if sentry_sdk and DSN:
                sentry_sdk.set_tag("decision", "sensitivity-sweep")
        free = [r for r in rows if r["fee"] == 0]; paid = [r for r in rows if r["fee"] > 0]
        row = {"multiplier": mult,
               "free_median_p": round(statistics.median([r["p_place"] for r in free]), 6),
               "free_median_ev": round(statistics.median([r["ev"] for r in free]), 4),
               "paid_median_p": round(statistics.median([r["p_place"] for r in paid]), 4),
               "paid_median_ev": round(statistics.median([r["ev"] for r in paid]), 4),
               "paid_positive_ev": sum(1 for r in paid if r["ev"] > 0),
               "enter_decisions": sum(1 for r in rows if r["decision"] == "enter")}
        table.append(row); print(row)
    # threshold sweep on real (x1) fields, analysis only
    base = [price(b, 1) for b in board] if False else None
    out = {"multipliers": table, "spans_emitted": len(SPAN_LOG)}
    if sentry_sdk and DSN:
        sentry_sdk.flush(timeout=5)
    json.dump(out, open(os.path.join(HERE, "sensitivity_results.json"), "w"), indent=2)
    print("spans", len(SPAN_LOG))

if __name__ == "__main__":
    main()
