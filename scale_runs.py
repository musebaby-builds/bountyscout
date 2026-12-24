#!/usr/bin/env python3
"""Scale/reliability runs for BountyScout: real audits, real traces.

Phase A: audit N distinct real DEV challenge pages, pricing each run with a
real field from board_snapshot.json (rotating).
Phase B: reliability repeats on the Sentry challenge page (after-fixed),
measuring latency distribution, disagreement rate and fallback rate.
Each run is a subprocess of agent.py so spans/conversation ids are isolated.
Results -> scale_results.json (no secrets; DSN only via env passthrough).
"""
import json, os, statistics, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
PAGES = [
    "https://dev.to/challenges/sentry-2026-12-02",
    "https://dev.to/challenges/algolia-2026-01-07",
    "https://dev.to/challenges/aprilfools-2026",
    "https://dev.to/challenges/assemblyai-2025-07-16",
    "https://dev.to/challenges/auth0-2025-10-08",
    "https://dev.to/challenges/brightdata-2025-05-07",
    "https://dev.to/challenges/cloudflare",
    "https://dev.to/challenges/coze",
    "https://dev.to/challenges/frontend",
    "https://dev.to/challenges/agentai",
    "https://dev.to/challenges/alibaba",
    "https://dev.to/challenges/cs",
]

def one_run(url, field, legacy=False):
    env = dict(os.environ)
    env["FIELD_SUBMISSIONS"] = str(field.get("submissionCount") or 0)
    env["FIELD_PAID_PLACES"] = str(field.get("paidPlaces") or 0)
    env["FIELD_POT_USD"] = str(field.get("potUsd") or field.get("rewardAmount") or 0)
    env["FIELD_ENTRY_FEE_USD"] = str(field.get("entryFeeUsd") or 0)
    if legacy:
        env["BOUNTYSCOUT_LEGACY"] = "1"
    else:
        env.pop("BOUNTYSCOUT_LEGACY", None)
    t0 = time.time()
    r = subprocess.run([sys.executable, os.path.join(HERE, "agent.py"), url],
                       capture_output=True, text=True, timeout=300, env=env, cwd=HERE)
    wall = round((time.time() - t0) * 1000)
    if r.returncode != 0:
        return {"url": url, "error": (r.stderr or "")[-300:], "wall_ms": wall}
    d = json.loads(r.stdout)
    spans = {s["name"].split()[-1] if s["op"].endswith("execute_tool") else s["op"]: s for s in d["spans"]}
    chat = next((s for s in d["spans"] if s["op"] == "gen_ai.chat"), {})
    root = next((s for s in d["spans"] if s["op"] == "gen_ai.invoke_agent"), {})
    tools = [s for s in d["spans"] if s["op"] == "gen_ai.execute_tool"]
    return {
        "url": url, "variant": d["variant"], "wall_ms": wall,
        "root_ms": root.get("ms"), "chat_ms": chat.get("ms"),
        "chat_share": round(chat.get("ms", 0) / root["ms"], 3) if root.get("ms") else None,
        "mode": chat.get("mode"), "model_error": chat.get("model_error"),
        "fetch_ms": next((s["ms"] for s in tools if s.get("gen_ai.tool.name") == "fetch_rules"), None),
        "det_tools_ms": round(sum(s["ms"] for s in tools if s.get("gen_ai.tool.name") != "fetch_rules"), 2),
        "deadline_evidence": d["deadline_evidence"],
        "disagreement": d["tool_model_disagreement"],
        "pricing_decision": d["pricing"].get("decision"),
        "tripwires": d.get("tripwires"),
        "input_tokens": chat.get("gen_ai.usage.input_tokens"),
        "output_tokens": chat.get("gen_ai.usage.output_tokens"),
        "token_is_estimate": chat.get("token_count_is_estimate"),
        "field_slug": field.get("slug"),
        "sentry": d["sentry"],
    }

def agg(rows):
    ok = [r for r in rows if "error" not in r]
    def pct(key, q):
        vals = sorted(r[key] for r in ok if r.get(key) is not None)
        return vals[min(len(vals) - 1, int(q * len(vals)))] if vals else None
    return {
        "runs_attempted": len(rows), "runs_ok": len(ok),
        "errors": [r["error"] for r in rows if "error" in r],
        "root_ms_median": statistics.median([r["root_ms"] for r in ok]) if ok else None,
        "root_ms_p90": pct("root_ms", 0.9),
        "chat_ms_median": statistics.median([r["chat_ms"] for r in ok]) if ok else None,
        "chat_share_median": statistics.median([r["chat_share"] for r in ok if r["chat_share"]]) if ok else None,
        "fetch_ms_median": statistics.median([r["fetch_ms"] for r in ok if r["fetch_ms"]]) if ok else None,
        "det_tools_ms_median": statistics.median([r["det_tools_ms"] for r in ok]) if ok else None,
        "disagreements": sum(1 for r in ok if r["disagreement"]),
        "fallbacks": sum(1 for r in ok if r["mode"] == "extractive-fallback"),
        "modes": {m: sum(1 for r in ok if r["mode"] == m) for m in sorted({r["mode"] for r in ok})},
        "decisions": {m: sum(1 for r in ok if r["pricing_decision"] == m)
                      for m in sorted({r["pricing_decision"] for r in ok})},
        "deadline_found": sum(1 for r in ok if r["deadline_evidence"] != "not found"),
    }

def main():
    board = json.load(open(os.path.join(HERE, "board_snapshot.json")))
    board_sorted = sorted(board, key=lambda b: -(b.get("submissionCount") or 0))
    phase = sys.argv[1] if len(sys.argv) > 1 else "a"
    rows = []
    if phase == "c":
        extra = ["algolia-2025-07-09","assemblyai-2024-11-13","aws-amazon-q-v2025-04-30",
                 "aws-amplify-v2024-05-15","brightdata-2024-12-11","brightdata-n8n-2025-08-13",
                 "devcycle","frontend-2025-10-15","github-2026-01-21","github-2026-05-21",
                 "google-ai-studio-2025-09-03","google-cloud-next-2026-04-22","google-gemma-2026-05-06",
                 "google-io-writing-2026-05-19","google-kaggle-ai-agents-2025-11-10","hacktoberfest-2025",
                 "hermes-agent-2026-05-15","heroku-2025-08-27","june-game-jam-2026-06-03",
                 "kaggle-2026-09-23","kendoreact-2025-09-10","midnight-2025-08-20",
                 "frontend-2026-07-29","hacktoberfest-weekend-2026-10-01"]
        for i, slug in enumerate(extra):
            url = f"https://dev.to/challenges/{slug}"
            row = one_run(url, board_sorted[(i + 12) % len(board_sorted)])
            print(i + 1, url, row.get("root_ms"), row.get("mode"), row.get("disagreement"),
                  row.get("deadline_evidence", "")[:50], flush=True)
            rows.append(row)
    elif phase == "a":
        for i, url in enumerate(PAGES):
            row = one_run(url, board_sorted[i % len(board_sorted)])
            print(i + 1, url, row.get("root_ms"), row.get("mode"), row.get("disagreement"), flush=True)
            rows.append(row)
    else:
        n = int(sys.argv[2]) if len(sys.argv) > 2 else 30
        legacy_every = 3  # every 3rd run legacy, to measure disagreement delta at scale
        for i in range(n):
            field = board_sorted[i % len(board_sorted)]
            row = one_run(PAGES[0], field, legacy=(i % legacy_every == 2))
            print(i + 1, row.get("variant"), row.get("root_ms"), row.get("mode"),
                  row.get("disagreement"), flush=True)
            rows.append(row)
    out = {"phase": phase, "agg": agg(rows), "rows": rows}
    path = os.path.join(HERE, f"scale_results_{phase}.json")
    json.dump(out, open(path, "w"), indent=2)
    print(json.dumps(out["agg"], indent=2))

if __name__ == "__main__":
    main()
