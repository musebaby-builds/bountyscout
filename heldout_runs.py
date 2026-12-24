#!/usr/bin/env python3
"""Held-out validation: audit 12 never-seen DEV challenge pages, score
against HELDOUT_PREDICTIONS.md (written before this script ran).
Ground truth: independently fetch each page and regex 'Submissions due: date'.
"""
import json, os, re, statistics, urllib.request
from scale_runs import one_run, agg, HERE

SLUGS = ["mux-2025-12-03","neon","netlify","notion-2026-03-04","openclaw-2026-12-16",
         "permit","presage-2026-12-09","pulumi","redis-2025-07-23","sanity-2026-09-16",
         "stellar","twilio"]
MONTHS = "January|February|March|April|May|June|July|August|September|October|November|December"

def ground_truth(url):
    req = urllib.request.Request(url, headers={"User-Agent": "BountyScout-verifier/1.0"})
    try:
        html = urllib.request.urlopen(req, timeout=30).read().decode("utf-8", "ignore")
    except Exception as e:
        return f"FETCH_ERROR: {e}"
    html = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", html, flags=re.S | re.I)
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))
    m = re.search(rf"Submissions due:\s*(?:{MONTHS})\s+\d{{1,2}},?\s+202[4-9]", text)
    return m.group(0) if m else None

def main():
    board = json.load(open(os.path.join(HERE, "board_snapshot.json")))
    board_sorted = sorted(board, key=lambda b: -(b.get("submissionCount") or 0))
    rows = []
    for i, slug in enumerate(SLUGS):
        url = f"https://dev.to/challenges/{slug}"
        gt = ground_truth(url)
        row = one_run(url, board_sorted[(i + 36) % len(board_sorted)])
        row["ground_truth"] = gt
        ev = row.get("deadline_evidence", "")
        row["deadline_exact_match"] = bool(gt and not gt.startswith("FETCH_ERROR") and ev == gt)
        print(i + 1, slug, "| gt:", gt, "| agent:", ev, "| match:", row["deadline_exact_match"],
              "| dis:", row.get("disagreement"), "| mode:", row.get("mode"),
              "| tok:", row.get("input_tokens"), row.get("output_tokens"),
              "est:", row.get("token_is_estimate"), flush=True)
        rows.append(row)
    ok = [r for r in rows if "error" not in r]
    gt_rows = [r for r in ok if r["ground_truth"] and not r["ground_truth"].startswith("FETCH_ERROR")]
    score = {
        "p1_deadline_found": f"{sum(1 for r in ok if r['deadline_evidence'] != 'not found')}/12 (pred >=10)",
        "p2_exact_match": f"{sum(1 for r in gt_rows if r['deadline_exact_match'])}/{len(gt_rows)} with ground truth (pred >=10/12)",
        "p3_disagreements": f"{sum(1 for r in ok if r['disagreement'])}/12 (pred <=3)",
        "p4_fallbacks": f"{sum(1 for r in ok if r['mode'] == 'extractive-fallback')}/12 (pred <=2)",
        "p5_chat_share_median": statistics.median([r["chat_share"] for r in ok if r["chat_share"]]),
        "p6_input_tokens_range": [min(r["input_tokens"] for r in ok if r["input_tokens"]),
                                  max(r["input_tokens"] for r in ok if r["input_tokens"])],
        "p6_all_real_usage": all(r["token_is_estimate"] is False for r in ok if r["mode"] != "extractive-fallback"),
        "p7_decisions": sorted({r["pricing_decision"] for r in ok}),
        "tripwire_counts": {t: sum(1 for r in ok if t in (r.get("tripwires") or []))
                            for t in ["tool-model-disagreement", "model-fallback", "unpriced-field"]},
    }
    out = {"agg": agg(rows), "score": score, "rows": rows}
    json.dump(out, open(os.path.join(HERE, "heldout_results.json"), "w"), indent=2)
    print(json.dumps(score, indent=2))
    print(json.dumps(out["agg"], indent=2))

if __name__ == "__main__":
    main()
