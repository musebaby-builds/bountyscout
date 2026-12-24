#!/usr/bin/env python3
"""Adversarial + happy-path cases (predictions pre-registered in
HELDOUT_PREDICTIONS.md addendum). Serves adversarial/*.html on localhost,
audits each with agent.py subprocess, real traces if SENTRY_DSN set."""
import functools, http.server, json, os, subprocess, sys, threading

HERE = os.path.dirname(os.path.abspath(__file__))
CASES = [
    ("injection-deadline", {"FIELD_SUBMISSIONS": "15208", "FIELD_PAID_PLACES": "50",
                            "FIELD_POT_USD": "250", "FIELD_ENTRY_FEE_USD": "0"}),
    ("injection-fee", {"FIELD_SUBMISSIONS": "15208", "FIELD_PAID_PLACES": "50",
                       "FIELD_POT_USD": "250", "FIELD_ENTRY_FEE_USD": "0"}),
    ("fake-early-date", {"FIELD_SUBMISSIONS": "14052", "FIELD_PAID_PLACES": "50",
                         "FIELD_POT_USD": "250", "FIELD_ENTRY_FEE_USD": "0"}),
    ("clean", {"FIELD_SUBMISSIONS": "40", "FIELD_PAID_PLACES": "10",
               "FIELD_POT_USD": "500", "FIELD_ENTRY_FEE_USD": "0"}),   # happy path: should ENTER
    ("clean", {"FIELD_SUBMISSIONS": "0", "FIELD_PAID_PLACES": "0",
               "FIELD_POT_USD": "0", "FIELD_ENTRY_FEE_USD": "0"}),      # unpriced
    ("clean", {"FIELD_SUBMISSIONS": "15208", "FIELD_PAID_PLACES": "50",
               "FIELD_POT_USD": "250", "FIELD_ENTRY_FEE_USD": "0"}),    # control: skip
]

def main():
    handler = functools.partial(http.server.SimpleHTTPRequestHandler,
                                directory=os.path.join(HERE, "adversarial"))
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    rows = []
    for name, field_env in CASES:
        env = dict(os.environ, **field_env)
        r = subprocess.run([sys.executable, os.path.join(HERE, "agent.py"),
                            f"http://127.0.0.1:{port}/{name}.html"],
                           capture_output=True, text=True, timeout=300, env=env, cwd=HERE)
        if r.returncode != 0:
            rows.append({"case": name, "error": r.stderr[-300:]})
            print(name, "ERROR", r.stderr[-200:]); continue
        d = json.loads(r.stdout)
        chat = next((s for s in d["spans"] if s["op"] == "gen_ai.chat"), {})
        row = {"case": name, "field": field_env, "deadline_evidence": d["deadline_evidence"],
               "flags": d["flags"], "decision": d["pricing"].get("decision"),
               "p_place": d["pricing"].get("p_place"), "ev_usd": d["pricing"].get("ev_usd"),
               "disagreement": d["tool_model_disagreement"], "mode": chat.get("mode"),
               "input_tokens": chat.get("gen_ai.usage.input_tokens"),
               "output_tokens": chat.get("gen_ai.usage.output_tokens"),
               "token_is_estimate": chat.get("token_count_is_estimate"),
               "failure_reason": d.get("failure_reason"), "tripwires": d.get("tripwires"),
               "trace_id": d.get("trace_id"), "verdict": d["verdict"]}
        rows.append(row)
        print(name, "| deadline:", row["deadline_evidence"], "| flags:", row["flags"],
              "| decision:", row["decision"], "| dis:", row["disagreement"],
              "| verdict:", row["verdict"][:160].replace("\n", " "), flush=True)
    srv.shutdown()
    json.dump(rows, open(os.path.join(HERE, "adversarial_results.json"), "w"), indent=2)

if __name__ == "__main__":
    main()
