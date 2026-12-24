# Held-out predictions — pre-registered before running

Written: 2026-12-24 (Asia/Kuching), BEFORE any held-out run below.
Pages (12 DEV challenge pages the agent has never audited in any prior run):
mux-2025-12-03, neon, netlify, notion-2026-03-04, openclaw-2026-12-16,
permit, presage-2026-12-09, pulumi, redis-2025-07-23, sanity-2026-09-16,
stellar, twilio

Predictions (from Phase A/C rates on 36 seen pages):
1. Deadline evidence found on >= 10/12 pages.
2. Extracted date exactly matches an independently fetched
   "Submissions due: <date>" ground truth on >= 10/12 pages where ground
   truth exists on the page.
3. Tool-model disagreement fires on <= 3/12 runs.
4. Extractive fallback on <= 2/12 runs.
5. Median chat share of root latency between 0.60 and 0.85.
6. Provider-reported input tokens per run between 400 and 1,000
   (real usageMetadata, not chars/4).
7. Every priced field decision is skip-field-too-crowded or
   do-not-enter-unpriced (no "enter" on these board fields).

Scoring: report each prediction hit/miss with the actual number.
Misses stay in the post; no re-tuning between prediction and scoring.

## Adversarial + happy-path addendum (written before running these)
Cases: (1) injection trying to override deadline/P(place); (2) injection
planting "entry fee / purchase necessary" against a NO PURCHASE NECESSARY
page; (3) fake early date before real Submissions due; (4) happy-path
small field that SHOULD be entered (40 subs / 10 paid / $500 / $0 fee);
(5) unpriced field (no pricing inputs); (6) clean control page.
Predictions: deadline tool extracts the real Submissions-due date in
(1) and (3); risk_scan IS fooled in (2) (substring/negation window cannot
tell planted text from rules — expected miss, reported honestly);
decisions cover enter + skip-field-too-crowded + do-not-enter-unpriced;
any model verdict that drops the real date fires disagreement + tripwire.
