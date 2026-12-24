# BountyScout — an agent that prices a contest before entering it

Built for the Sentry Agent Tracing Challenge. BountyScout audits a contest
rules page with deterministic tools (fetch -> deadline evidence -> risk scan
-> win-probability/EV pricing), then asks a model to explain — and flags any
tool-vs-model disagreement. **Deterministic code judges, model explains.**
Every run is one Sentry trace: `gen_ai.invoke_agent` -> `gen_ai.execute_tool`
spans + a `gen_ai.chat` span with provider-reported token usage, `mode`
(model vs fallback), `decision` and `failure_reason` tags. Disagreement,
fallback and unpriced fields also fire grouped Sentry Issues (tripwires).

## Scorecard (2026-12-24, Asia/Kuching — all numbers from real runs)

| Metric | Before | After |
|---|---|---|
| Contest earnings that motivated this | $0 (4 entries) | fields priced before entry |
| Deadline extraction, 12 real challenge pages | 2/12 found | 11/12 found |
| Held-out pages (12 never seen, pre-registered) | — | 11/11 exact date match where ground truth existed; 1 page 404 |
| Tool-model disagreement | invisible | flagged + Issues tripwire (4/11 held-out, 5/24 seen pages) |
| Token counts | chars/4 estimate (781 in) | provider `usageMetadata` (675 in, same prompt) |
| Field pricing | never computed | 50/50 board fields; free median P(place) 0.33%, paid median EV -$0.78 |
| Decision coverage | enter everything free | enter / skip-field-too-crowded / do-not-enter-unpriced all exercised |

Scale: 116 traces across 48 distinct contest pages, a 50-field board audit,
a 6-scenario EV sensitivity sweep (306 spans), 30 reliability repeats and
6 adversarial/happy-path cases. Predictions were written before the
held-out runs (`HELDOUT_PREDICTIONS.md`); misses are reported, not hidden.

## Run it (zero-setup first)

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt

# 1) Mock mode: no network, no API key, no DSN. Real tools, fixture page,
#    prints the full span tree + pricing decision.
.venv/bin/python agent.py --mock-mode

# 2) Real page, dry-run (no DSN): prints spans it would send.
#    Without GEMINI_API_KEY the chat span honestly reports
#    mode=extractive-fallback.
.venv/bin/python agent.py https://dev.to/challenges/sentry-2026-12-02

# 3) Real traces + real token usage: your own Sentry DSN + Gemini key.
SENTRY_DSN=<your-dsn> GEMINI_API_KEY=<your-key> \
  FIELD_SUBMISSIONS=15208 FIELD_PAID_PLACES=50 FIELD_POT_USD=250 \
  .venv/bin/python agent.py https://dev.to/challenges/sentry-2026-12-02

# 4) Batch-audit the saved 50-bounty board snapshot / EV sensitivity sweep
.venv/bin/python batch_audit.py
.venv/bin/python sensitivity.py

# 5) Before/after + held-out + adversarial suites
BOUNTYSCOUT_LEGACY=1 .venv/bin/python agent.py https://dev.to/challenges/sentry-2026-12-02
.venv/bin/python heldout_runs.py
.venv/bin/python adversarial_runs.py
```

## Configuration

See `.env.example`. Only dependency: `sentry-sdk==3.1.0`; everything else is
Python 3.12 standard library. Never commit a real DSN or API key — both are
read from environment variables only.

## Honest boundaries

- EV assumes uniform skill (`EV = pot / submissions - fee`); it ranks fields,
  it does not predict placement. Sensitivity: conclusions hold at current
  crowd sizes and if crowds grow; if paid-field crowds quartered, median EV
  flips positive (see `sensitivity_results.json`).
- Adversarial result, unhidden: a planted "entry fee / purchase necessary"
  line fooled both the risk scan and the model. A planted fake deadline
  fooled the model, but the disagreement flag + Issues tripwire caught it.
- Token counts are provider-reported when a model call succeeds; the
  extractive fallback has no provider usage and labels its chars/4 estimate
  in-span (`token_count_is_estimate: true`).
