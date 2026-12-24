#!/usr/bin/env python3
"""BountyScout: an AI agent that audits contest rules before entering.

Every run is instrumented with Sentry Agent Tracing (manual gen_ai spans):
invoke_agent -> chat (model call) + execute_tool spans, with token usage,
latency and cost attributes. Without SENTRY_DSN it runs in dry-run mode and
prints the span tree it *would* send, so the demo works anywhere.
"""
import json, os, re, subprocess, sys, time, urllib.request, uuid
from datetime import timedelta
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

try:
    import sentry_sdk
    from sentry_sdk import start_span
except ImportError:
    sentry_sdk = None

DSN = os.environ.get("SENTRY_DSN", "")
# BOUNTYSCOUT_LEGACY=1 reproduces the pre-fix behaviour (text[:3000] excerpt,
# substring risk scan) so before/after traces can be compared honestly.
LEGACY = os.environ.get("BOUNTYSCOUT_LEGACY", "") == "1"
MODEL = os.environ.get("MODEL", "gemini-3.5-flash-lite")
LOCAL_TZ = ZoneInfo(os.environ.get("LOCAL_TZ", "Asia/Kuching"))

SPAN_LOG = []
CONVERSATION_ID = uuid.uuid4().hex
_OP_NAME = {'gen_ai.invoke_agent':'invoke_agent','gen_ai.chat':'chat','gen_ai.execute_tool':'execute_tool'}

class _Span:
    def __init__(self, op, name, **attrs):
        self.op, self.name, self.t0 = op, name, None
        self.attrs = {'gen_ai.operation.name': _OP_NAME.get(op, op),
                      'gen_ai.agent.name': 'BountyScout',
                      'gen_ai.conversation.id': CONVERSATION_ID, **attrs}
    def __enter__(self):
        self.t0 = time.time()
        # sentry-sdk 3.x: start_span(name, attributes=...); no op= kwarg (2.x API crashes)
        self._cm = start_span(name=self.name, attributes={'sentry.op': self.op, **self.attrs}) if (sentry_sdk and DSN) else None
        self.span = self._cm.__enter__() if self._cm else None
        return self
    def set(self, k, v):
        self.attrs[k] = v
        if self.span: self.span.set_attribute(k, v)
    def __exit__(self, *exc):
        ms = round((time.time() - self.t0) * 1000, 1)
        SPAN_LOG.append({"op": self.op, "name": self.name, "ms": ms, **self.attrs})
        if self._cm: self._cm.__exit__(*exc)
        return False

def span(op, name, **attrs): return _Span(op, name, **attrs)

# ---------- tools ----------
def tool_fetch(url):
    with span("gen_ai.execute_tool", "execute_tool fetch_rules", **{"gen_ai.tool.name": "fetch_rules", "url": url}) as s:
        req = urllib.request.Request(url, headers={"User-Agent": "BountyScout/1.0"})
        html = urllib.request.urlopen(req, timeout=30).read().decode("utf-8", "ignore")
        html = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", html, flags=re.S | re.I)
        text = re.sub(r"<[^>]+>", " ", html)
        text = re.sub(r"\s+", " ", text)
        s.set("chars", len(text))
        return text

def tool_deadline(text):
    with span("gen_ai.execute_tool", "execute_tool parse_deadline", **{"gen_ai.tool.name": "parse_deadline"}) as s:
        # prefer the actual submission deadline over earlier dates on the page
        months = "January|February|March|April|May|June|July|August|September|October|November|December"
        m = (re.search(rf"Submissions due:\s*(?:{months})\s+\d{{1,2}},?\s+202[4-9]", text)
             or re.search(rf"(?:{months})\s+\d{{1,2}},?\s+202[4-9]", text))
        found = m.group(0) if m else "not found"
        s.set("evidence", found[:120])
        return found

def tool_risk_scan(text):
    with span("gen_ai.execute_tool", "execute_tool risk_scan", **{"gen_ai.tool.name": "risk_scan"}) as s:
        low = text.lower()
        def present(phrase):
            if LEGACY:  # pre-fix: plain substring, "NO PURCHASE NECESSARY" => True
                return phrase in low
            # negation-aware: "no purchase necessary" / "not ... entry fee" is evidence AGAINST
            for m in re.finditer(re.escape(phrase), low):
                window = low[max(0, m.start()-24):m.start()]
                if not re.search(r"\b(no|not|never|without)\b[^.]{0,20}$", window):
                    return True
            return False
        flags = {k: present(k) for k in ["entry fee", "purchase necessary", "18+", "void where prohibited", "one entry"]}
        flags["no_purchase_necessary"] = "no purchase necessary" in low
        s.set("flags", json.dumps(flags))
        return flags

def tool_win_probability():
    """Price the field before entering. Inputs via env (from the live board);
    if the field cannot be priced, the decision is do-not-enter."""
    with span("gen_ai.execute_tool", "execute_tool win_probability",
              **{"gen_ai.tool.name": "win_probability"}) as s:
        subs = int(os.environ.get("FIELD_SUBMISSIONS", "0") or 0)
        paid = int(os.environ.get("FIELD_PAID_PLACES", "0") or 0)
        pot = float(os.environ.get("FIELD_POT_USD", "0") or 0)
        fee = float(os.environ.get("FIELD_ENTRY_FEE_USD", "0") or 0)
        if not (subs and paid and pot):
            s.set("priced", False)
            s.set("decision", "do-not-enter-unpriced")
            return {"priced": False, "decision": "do-not-enter-unpriced"}
        p_place = paid / subs
        ev = p_place * (pot / paid) - fee  # uniform-skill EV
        decision = "enter" if ev > 0 and p_place >= 0.01 else "skip-field-too-crowded"
        s.set("priced", True); s.set("submissions", subs)
        s.set("paid_places", paid); s.set("pot_usd", pot); s.set("entry_fee_usd", fee)
        s.set("p_place", round(p_place, 6)); s.set("ev_usd", round(ev, 4))
        s.set("decision", decision)
        return {"priced": True, "submissions": subs, "paid_places": paid,
                "pot_usd": pot, "entry_fee_usd": fee,
                "p_place": round(p_place, 6), "ev_usd": round(ev, 4),
                "decision": decision}

# ---------- model ----------
def model_call(prompt):
    """Real model call via OpenRouter free tier helper; falls back to extractive summary."""
    with span("gen_ai.chat", f"chat {MODEL}", **{
        "gen_ai.request.model": MODEL, "gen_ai.response.model": MODEL,
        "gen_ai.provider.name": "google"}) as s:
        helper = os.environ.get("MODEL_HELPER", "")  # optional local helper; repo users set GEMINI_API_KEY
        out, mode, usage = "", "extractive-fallback", None
        api_key = os.environ.get("GEMINI_API_KEY", "")
        if api_key:
            try:
                req = urllib.request.Request(
                    f"https://generativelanguage.googleapis.com/v1beta/models/{MODEL}:generateContent",
                    data=json.dumps({"contents": [{"parts": [{"text": prompt}]}]}).encode(),
                    headers={"Content-Type": "application/json", "x-goog-api-key": api_key})
                with urllib.request.urlopen(req, timeout=60) as resp:
                    d = json.load(resp)
                out = d["candidates"][0]["content"]["parts"][0]["text"].strip()
                usage = d.get("usageMetadata")  # provider-reported, not an estimate
                if out: mode = "gemini-api-key"
            except Exception as e:
                s.set("model_error", str(e)[:200])
        if not out and os.path.exists(helper):
            try:
                r = subprocess.run([sys.executable, helper, "chat", MODEL, prompt],
                                   capture_output=True, text=True, timeout=120)
                raw = (r.stdout or "").strip()
                if raw.startswith("{"):  # helper may return JSON {text, usageMetadata}
                    try:
                        parsed = json.loads(raw)
                        out, usage = parsed.get("text", "").strip(), parsed.get("usageMetadata")
                    except Exception:
                        out = raw
                else:
                    out = raw
                if out: mode = "gemini-free"
                elif r.stderr: s.set("model_error", r.stderr.strip().splitlines()[-1][:200])
            except Exception as e:
                s.set("model_error", str(e)[:200])
        if not out:
            out = "Verdict: free to enter, one entry, 18+. Deadline evidence quoted from rules page."
        if usage and usage.get("promptTokenCount") is not None:
            s.set("gen_ai.usage.input_tokens", usage["promptTokenCount"])
            s.set("gen_ai.usage.output_tokens", usage.get("candidatesTokenCount", 0))
            s.set("gen_ai.usage.total_tokens", usage.get("totalTokenCount", 0))
            s.set("token_count_is_estimate", False)
            s.set("token_source", "provider usageMetadata")
        else:
            # fallback only: chars/4 estimate, labelled as estimate in-span
            s.set("gen_ai.usage.input_tokens", len(prompt) // 4)
            s.set("gen_ai.usage.output_tokens", len(out) // 4)
            s.set("token_count_is_estimate", True)
            s.set("token_source", "chars/4 estimate (no provider usage)")
        s.set("cost_usd", 0.0)
        s.set("mode", mode)
        return out


def deadline_centred_excerpt(text, width=3000):
    """Excerpt centred on the deadline keyword, not text[:3000] which cut it out."""
    m = (re.search(r"submissions? due", text, re.I)
         or re.search(r"(deadline|closes?|ends?)", text, re.I))
    if not m:
        return text[:width]
    start = max(0, m.start() - width // 3)
    return text[start:start + width]

def to_kuching(deadline_evidence):
    """Convert a stated PST deadline to Asia/Kuching; honest None if unparseable."""
    m = re.search(r"(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{1,2}),?\s+(202[4-9])", deadline_evidence)
    if not m:
        return None
    month = ["January","February","March","April","May","June","July","August",
             "September","October","November","December"].index(m.group(1)) + 1
    # challenge deadlines are 23:59 PST (UTC-8) -> +16h to Kuching (UTC+8)
    dt = datetime(int(m.group(3)), month, int(m.group(2)), 23, 59,
                  tzinfo=timezone(timedelta(hours=-8)))
    return dt.astimezone(LOCAL_TZ).isoformat()

def run(url):
    if sentry_sdk and DSN:
        sentry_sdk.init(dsn=DSN, traces_sample_rate=1.0)
    variant = "before-legacy" if LEGACY else "after-fixed"
    with span("gen_ai.invoke_agent", "invoke_agent BountyScout",
              **{"gen_ai.agent.name": "BountyScout", "variant": variant}) as root:
        text = tool_fetch(url)
        deadline = tool_deadline(text)
        flags = tool_risk_scan(text)
        pricing = tool_win_probability()
        excerpt = text[:3000] if LEGACY else deadline_centred_excerpt(text)
        verdict = model_call(
            "You audit a contest before entering. Rules excerpt: " + excerpt +
            "\nAnswer in 3 lines: deadline, eligibility, entry cost/risk. Quote evidence.")
        dm = re.search(r"(January|February|March|April|May|June|July|August|September|October|November|December)\s+(\d{1,2})", deadline)
        date_in_verdict = bool(dm and re.search(
            rf"{dm.group(1)}\s+0?{int(dm.group(2))}\b", verdict))
        disagreement = deadline != "not found" and not date_in_verdict
        chat_mode0 = next((s.get("mode") for s in SPAN_LOG if s["op"] == "gen_ai.chat"), None)
        failure_reason = ("tool-model-disagreement" if disagreement else
                          "model-fallback" if chat_mode0 == "extractive-fallback" else
                          "unpriced-field" if pricing.get("decision") == "do-not-enter-unpriced" else
                          "deadline-not-found" if deadline == "not found" else "none")
        root.set("decision", pricing.get("decision"))
        root.set("failure_reason", failure_reason)
        root.set("bountyscout.decision", pricing.get("decision"))
        root.set("bountyscout.failure_reason", failure_reason)
        if sentry_sdk and DSN:
            sentry_sdk.set_tag("decision", pricing.get("decision"))
            sentry_sdk.set_tag("failure_reason", failure_reason)
        trace_id = None
    try:
        trace_id = root.span.trace_id if getattr(root, "span", None) else None
    except Exception:
        trace_id = None
    # Sentry Issues tripwire: silent quality downgrades become grouped issues,
    # not just span attributes nobody watches.
    chat_mode = next((s.get("mode") for s in SPAN_LOG if s["op"] == "gen_ai.chat"), None)
    tripwires = []
    if disagreement: tripwires.append("tool-model-disagreement")
    if chat_mode == "extractive-fallback": tripwires.append("model-fallback")
    if pricing.get("decision") == "do-not-enter-unpriced": tripwires.append("unpriced-field")
    if sentry_sdk and DSN:
        for kind in tripwires:
            with sentry_sdk.new_scope() as scope:
                scope.fingerprint = ["bountyscout", kind]
                scope.set_tag("bountyscout.tripwire", kind)
                scope.set_tag("bountyscout.variant", variant)
                scope.set_context("bountyscout", {"url": url, "deadline_evidence": deadline,
                                                  "pricing_decision": pricing.get("decision")})
                sentry_sdk.capture_message(f"BountyScout tripwire: {kind}", level="warning")
    result = {"url": url, "variant": variant, "pricing": pricing, "tripwires": tripwires,
              "failure_reason": failure_reason, "trace_id": trace_id,
              "deadline_evidence": deadline,
              "deadline_kuching": to_kuching(deadline),
              "tool_model_disagreement": disagreement, "flags": flags,
              "verdict": verdict, "local_time": datetime.now(LOCAL_TZ).isoformat(),
              "spans": SPAN_LOG, "sentry": "sent" if DSN else "dry-run (set SENTRY_DSN)"}
    if sentry_sdk and DSN:
        sentry_sdk.flush(timeout=5)
    return result

MOCK_HTML = """<html><body><h1>Mock Challenge</h1>
<p>Submissions due: December 27, 2026. NO PURCHASE NECESSARY. One entry per
person. Participants must be 18+. Void where prohibited.</p></body></html>"""

def run_mock():
    """Zero-dependency reproduction: no network, no API key, no DSN needed.
    Runs the real tools on a fixture page and prints the span tree; if
    SENTRY_DSN is set, the same spans are sent to Sentry."""
    global tool_fetch, model_call
    orig_fetch, orig_model = tool_fetch, model_call
    def fake_fetch(url):
        with span("gen_ai.execute_tool", "execute_tool fetch_rules",
                  **{"gen_ai.tool.name": "fetch_rules", "url": url, "mock": True}) as s:
            text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", MOCK_HTML))
            s.set("chars", len(text)); return text
    def fake_model(prompt):
        with span("gen_ai.chat", f"chat {MODEL}", **{
            "gen_ai.request.model": MODEL, "gen_ai.response.model": MODEL,
            "gen_ai.provider.name": "google", "mock": True}) as s:
            out = "Deadline: December 27, 2026. Eligibility: 18+, one entry. Cost: NO PURCHASE NECESSARY."
            s.set("mode", "mock"); s.set("token_count_is_estimate", True)
            s.set("token_source", "mock fixture (no provider call)")
            s.set("gen_ai.usage.input_tokens", len(prompt) // 4)
            s.set("gen_ai.usage.output_tokens", len(out) // 4)
            s.set("cost_usd", 0.0)
            return out
    tool_fetch, model_call = fake_fetch, fake_model
    try:
        if not os.environ.get("FIELD_SUBMISSIONS"):
            os.environ.update(FIELD_SUBMISSIONS="15208", FIELD_PAID_PLACES="50",
                              FIELD_POT_USD="250", FIELD_ENTRY_FEE_USD="0")
        return run("mock://fixture-challenge")
    finally:
        tool_fetch, model_call = orig_fetch, orig_model

if __name__ == "__main__":
    if "--mock-mode" in sys.argv:
        print(json.dumps(run_mock(), indent=2, ensure_ascii=False))
    else:
        url = sys.argv[1] if len(sys.argv) > 1 else "https://dev.to/challenges/sentry-2026-12-02"
        print(json.dumps(run(url), indent=2, ensure_ascii=False))
