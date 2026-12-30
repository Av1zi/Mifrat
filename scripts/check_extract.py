#!/usr/bin/env python
"""
check_extract.py - offline checks for scraper/extract (no API key, no network).

The verifier is the whole safety argument for AI extraction, so its accept /
reject cases are pinned here: invented quotes, misread numbers, paraphrases and
identity fields must all be dropped. The client is driven with a fake API
response to pin the refusal / cut-off / cache handling.
"""

from __future__ import annotations

import json
import sys
import tempfile
from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scraper.extract import client as client_module  # noqa: E402
from scraper.extract.verify import product_text, verified  # noqa: E402
from scraper.specs.merge import TIER_EXTRACTED, TIER_NAMES, TIER_TITLE, TIER_VENDOR  # noqa: E402

failures = 0


def check(label: str, got, want) -> None:
    global failures
    if got != want:
        failures += 1
        print(f"FAIL {label}: got {got!r}, want {want!r}")


# Days a missed Nano sweep may lag before the stamped entries warn.
SWEEP_GRACE_DAYS = 3


def check_store_reach() -> None:
    """Audit 2026-11-10 K: a fact extracted under a retired pid still reaches
    its product through `pid_aliases` (hard). Entries no live product reaches
    are reported, never a failure (the Nano's sweep drops them)."""
    catalog_path = ROOT / "data" / "catalog.json"
    if not catalog_path.exists():
        print("[check-extract] no catalog, store reach skipped")
        return
    from collections import defaultdict

    from scraper.extract import runner, store
    from scraper.extract.verify import normalize

    runner.TRUST = runner.OUT_DIR / "trust.json"  # the trust fixtures swap it
    catalog = json.loads(catalog_path.read_text(encoding="utf-8"))
    entries = store._entries()
    sources = defaultdict(list)
    for old_pid, target in (catalog.get("pid_aliases") or {}).items():
        sources[target].append(old_pid)
    by_pid = defaultdict(list)
    for listing in catalog.get("listings") or []:
        if listing.get("product_id"):
            by_pid[listing["product_id"]].append(listing)
    trusted = store._trusted()
    reached: set[str] = set()
    for product in catalog.get("products") or []:
        pid, category = product["product_id"], product.get("category")
        listings = by_pid[pid]
        candidates = store._candidate_ids(pid, category, listings)
        reached.update(candidates)
        text = None
        for old_pid in sources.get(pid, ()):
            entry = entries.get(old_pid)
            check(f"alias {old_pid} -> {pid} is a candidate", old_pid in candidates, True)
            if not entry or entry.get("category") != category:
                continue
            for field, value in (entry.get("specs") or {}).items():
                if (entry.get("model"), category, field) not in trusted:
                    continue
                text = text if text is not None else normalize(product_text(listings))
                quote = normalize((entry.get("quotes") or {}).get(field) or "")
                if quote and quote in text:
                    got = store.facts_for(pid, category, listings).get(field) or []
                    check(f"trusted alias fact {old_pid}.{field} reaches {pid}",
                          bool(got), True)
    check("store.reach agrees with the per-product candidates", store.reach(catalog), reached)
    # An unreached entry is inert (no product asks for it) and a delisting
    # makes one any night, so the count never blocks a deploy (2026-11-13: 28
    # > 25 held back two vendors' fresh prices). The Nano's sweep stamps and
    # drops them; one stamped longer ago than the window means it stopped.
    unreached = sorted(key for key in entries if key not in reached)
    today = datetime.now(timezone.utc).date()
    overdue = [key for key in unreached if entries[key].get("unreached_since") and
               (today - date.fromisoformat(entries[key]["unreached_since"])).days
               > store.UNREACHED_MAX_DAYS + SWEEP_GRACE_DAYS]
    print(f"[check-extract] {len(unreached)} store entries no product reaches "
          f"(inert; the Nano sweep drops them after {store.UNREACHED_MAX_DAYS} days)")
    if overdue:
        print(f"::warning::{len(overdue)} extract entries unreached for more than "
              f"{store.UNREACHED_MAX_DAYS + SWEEP_GRACE_DAYS} days: is the Nano's "
              f"`python -m scraper.extract --sweep` running? {overdue[:5]}")


def finish() -> None:
    if failures:
        print(f"[check-extract] {failures} failure(s)")
        sys.exit(1)
    print("[check-extract] " + ("store reach holds" if DATA_ONLY else "verifier and client behave"))
    sys.exit(0)


# --data: the catalog half only (nightly data, warns in run_checks.py).
# --self-test: the fixtures only (code, blocks). No flag: both, as before.
DATA_ONLY = "--data" in sys.argv[1:]
SELF_TEST_ONLY = "--self-test" in sys.argv[1:]
if DATA_ONLY:
    check_store_reach()
    finish()

LISTINGS = [{
    "title_raw": "Lian Li Galahad II Trinity 360 ARGB White",
    "vendor_meta": {
        "description": "Pump speed up to 3100 RPM. ‏מאווררים: 3 x 120mm. "
                       "The radiator is 27mm thick and the kit has no LCD screen.",
        "detail_specs": {"Warranty": "6 years", "Fan noise": "8.5 - 32.6 dBA",
                         "Socket": ["AM5", "LGA1700"]},
    },
}]
TEXT = product_text(LISTINGS)

# Accepted: the quote is in the text and carries the value.
check("fan rpm", verified("aio", "fan_rpm_max", "3100", "up to 3100 RPM", TEXT), 3100)
check("fan count via Hebrew row",
      verified("aio", "fan_count", "3", "מאווררים: 3 x 120mm", TEXT), 3)
check("quote case/space-insensitive",
      verified("aio", "fan_rpm_max", "3100", "pump  SPEED up to 3100 rpm", TEXT), 3100)
check("radiator thickness", verified("aio", "radiator_thickness_mm", "27",
                                     "radiator is 27mm thick", TEXT), 27)

# Rejected.
check("invented quote", verified("aio", "fan_rpm_max", "2800", "pump at 2800 RPM", TEXT), None)
check("quote does not carry the number",
      verified("aio", "fan_rpm_max", "2800", "up to 3100 RPM", TEXT), None)
check("identity field never extracted",
      verified("aio", "model", "Galahad II Trinity", "Galahad II Trinity", TEXT), None)
check("one-character quote", verified("aio", "fan_count", "3", "3", TEXT), None)
check("value outside the field's range",
      verified("aio", "fan_rpm_max", "310000", "up to 3100 RPM", TEXT), None)
check("unknown field", verified("aio", "no_such_field", "1", "up to 3100 RPM", TEXT), None)
check("bool from a quote that says nothing yes/no",
      verified("case_fan", "pwm", "Yes", "Lian Li Galahad", TEXT), None)
check("bool from a quote that says it",
      verified("case_fan", "pwm", "Yes", "PWM: Yes", "Lian Li fan\nPWM: Yes"), True)
check("list items must all be quoted",
      verified("aio", "sockets", "AM5, LGA1700, AM4", "Socket: AM5, LGA1700", TEXT), None)

# Tier placement: below a vendor table, above the title parser.
check("tier order", TIER_VENDOR < TIER_EXTRACTED < TIER_TITLE, True)
check("tier name", TIER_NAMES[TIER_EXTRACTED], "extracted")


class FakeAPI:
    def __init__(self, stop: str, body: str):
        self.calls = 0
        self.stop, self.body = stop, body

    def create(self, category, fields, text):
        self.calls += 1
        response = SimpleNamespace(stop_reason=self.stop,
                                   content=[SimpleNamespace(type="text", text=self.body)],
                                   usage=SimpleNamespace(input_tokens=10, output_tokens=5))
        return response, None


with tempfile.TemporaryDirectory() as tmp:
    client_module.CACHE_DIR = Path(tmp)
    body = json.dumps({"facts": [{"field": "pump_rpm", "value": "3100", "quote": "up to 3100 RPM"}]})
    for stop, want, cached in (("end_turn", [{"field": "pump_rpm", "value": "3100",
                                              "quote": "up to 3100 RPM"}], True),
                               ("refusal", None, True), ("max_tokens", None, False)):
        extractor = client_module.Extractor()
        fake = FakeAPI(stop, body)
        extractor._create = fake.create
        text = f"{TEXT}\n{stop}"            # a distinct cache key per case
        check(f"{stop}: facts", extractor.facts("aio", ["pump_rpm"], text), want)
        again = client_module.Extractor()
        again._create = fake.create
        again.facts("aio", ["pump_rpm"], text)
        check(f"{stop}: second run served from cache", fake.calls == 1, cached)

    schema = client_module.output_schema(["pump_rpm", "fan_count"])
    item = schema["properties"]["facts"]["items"]
    check("schema field enum is exactly the fields asked",
          item["properties"]["field"]["enum"], ["pump_rpm", "fan_count"])

# Gemini 429 bodies: a per-minute quota with a retry delay is waited out, a
# per-day quota stops the run at once.
minute_body = json.dumps({"error": {"code": 429, "details": [
    {"@type": "type.googleapis.com/google.rpc.QuotaFailure", "violations": [
        {"quotaId": "GenerateRequestsPerMinutePerProjectPerModel-FreeTier"}]},
    {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "34s"}]}})
day_body = json.dumps({"error": {"code": 429, "details": [
    {"@type": "type.googleapis.com/google.rpc.QuotaFailure", "violations": [
        {"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier"}]}]}})
check("429 per minute", client_module.quota_info(minute_body)[:2], (34.0, False))
check("429 per day", client_module.quota_info(day_body)[1], True)
check("429 per day names its quota", "PerDay" in client_module.quota_info(day_body)[2], True)
check("429 with a body we cannot read", client_module.quota_info("not json")[:2], (None, False))

# Answers wrapped in a code fence or prose still parse; garbage does not.
check("parse: plain", client_module.parse_facts('{"facts": [{"field": "a"}]}'), [{"field": "a"}])
check("parse: fenced", client_module.parse_facts('Here you go:\n```json\n{"facts": []}\n```'), [])
check("parse: prose around", client_module.parse_facts('Sure! {"facts": [{"field": "b"}]} Done.'), [{"field": "b"}])
check("parse: garbage", client_module.parse_facts("I cannot comply"), None)
check("parse: empty", client_module.parse_facts(""), None)

# Intern gets plain JSON mode with the shape spelled out; Groq gets json_schema.
import os as _os  # noqa: E402

import requests as _requests  # noqa: E402

sent = {}


class _Ok:
    status_code = 200
    headers: dict = {}
    text = "{}"

    @staticmethod
    def raise_for_status():
        return None

    @staticmethod
    def json():
        return {"choices": [{"message": {"content": '{"facts": []}'}, "finish_reason": "stop"}],
                "usage": {}}


def _capture(url, json=None, **kwargs):  # noqa: A002
    sent[url] = json
    return _Ok()


_real = _requests.post
_requests.post = _capture
_os.environ.update(GROQ_KEY="k", INTERN_KEY="k", INTERN_BASE_URL="https://intern.example/v1")
try:
    probe = client_module.Extractor()
    setattr(probe, "_pace", lambda *a: None)
    probe._openai("intern", "m", "aio", ["color"], "listing")
    probe._openai("groq", "m", "aio", ["color"], "listing")
finally:
    _requests.post = _real
check("intern: plain JSON mode", sent["https://intern.example/v1/chat/completions"]["response_format"]["type"],
      "json_object")
check("intern: shape is spelled out in the prompt",
      '"facts"' in sent["https://intern.example/v1/chat/completions"]["messages"][1]["content"], True)
check("groq: json_schema", sent["https://api.groq.com/openai/v1/chat/completions"]["response_format"]["type"],
      "json_schema")

# A timeout / connection error twice in a row skips the provider; it does not crash.
import requests as _requests  # noqa: E402

_real_post = _requests.post


def _timeout_post(*args, **kwargs):
    raise _requests.exceptions.ReadTimeout("simulated")


_requests.post = _timeout_post
try:
    slow = client_module.Extractor()
    slow._last = {}
    try:
        slow._post("intern", "https://example.invalid/x", {}, {}, 0.0, lambda r: (None, False, ""))
        check("timeouts twice raise RateLimited", False, True)
    except client_module.RateLimited as error:
        check("timeouts twice -> provider skipped", "ReadTimeout" in str(error), True)
finally:
    _requests.post = _real_post

# OpenAI-style 429s (Groq / Intern): Retry-After header, "try again in" text, daily words.
class FakeReply:
    def __init__(self, text, headers=None):
        self.text, self.headers = text, headers or {}


check("openai 429 retry-after header",
      client_module.openai_quota_info(FakeReply("Rate limit reached", {"retry-after": "12"}))[:2], (12.0, False))
check("openai 429 'try again in'",
      client_module.openai_quota_info(FakeReply("Please try again in 1m30.5s. Limit (TPM)"))[:2], (90.5, False))
check("openai 429 per day",
      client_module.openai_quota_info(FakeReply("Rate limit reached ... requests per day (RPD): Limit 1000"))[1], True)

# Provider fallback: the first provider is daily-limited, the second answers.
with tempfile.TemporaryDirectory() as tmp:
    client_module.CACHE_DIR = Path(tmp)
    import os

    old_backend = os.environ.get("MIFRAT_EXTRACT_BACKEND")
    os.environ["MIFRAT_EXTRACT_BACKEND"] = "gemini,groq"
    os.environ["MIFRAT_EXTRACT_MODEL_GEMINI"] = "gem-x"
    os.environ["MIFRAT_EXTRACT_MODEL_GROQ"] = "groq-y"
    reply = SimpleNamespace(stop_reason="end_turn", usage=SimpleNamespace(input_tokens=1, output_tokens=1),
                            content=[SimpleNamespace(type="text", text=json.dumps({"facts": [
                                {"field": "pump_rpm", "value": "1", "quote": "x1"}]}))])
    calls = []

    def limited(model, category, fields, text):
        calls.append("gemini")
        raise client_module.RateLimited("gemini: HTTP 429 daily=True", daily=True)

    def answers(name, model, category, fields, text):
        calls.append(name)
        return SimpleNamespace(**reply.__dict__)

    extractor = client_module.Extractor()
    extractor._gemini, extractor._openai = limited, answers
    got = extractor.facts("aio", ["pump_rpm"], "listing text for fallback " * 5)
    check("fallback: the second provider answered", extractor.last_model, "groq-y")
    check("fallback: the facts came back", bool(got), True)
    got = extractor.facts("aio", ["pump_rpm"], "another listing for fallback " * 5)
    check("fallback: the limited provider is not asked again", calls, ["gemini", "groq", "groq"])
    check("fallback: cache is per model and found again",
          client_module.Extractor().facts("aio", ["pump_rpm"], "listing text for fallback " * 5) is not None, True)

    both = client_module.Extractor()
    both._gemini = limited
    setattr(both, "_openai", lambda *a: (_ for _ in ()).throw(
        client_module.RateLimited("groq: daily", daily=True)))
    try:
        both.facts("aio", ["pump_rpm"], "nothing is left to ask " * 5)
        check("all providers limited raises", False, True)
    except client_module.RateLimited as error:
        check("all providers daily-limited: daily=True", error.daily, True)
    for name in ("MIFRAT_EXTRACT_BACKEND", "MIFRAT_EXTRACT_MODEL_GEMINI", "MIFRAT_EXTRACT_MODEL_GROQ"):
        os.environ.pop(name, None)
    if old_backend:
        os.environ["MIFRAT_EXTRACT_BACKEND"] = old_backend

# Trust is per model: a field passed for model A is not used for model B, and the
# first file format (one model, "fields") still reads.
from scraper.extract import runner  # noqa: E402

with tempfile.TemporaryDirectory() as tmp:
    runner.TRUST = Path(tmp) / "trust.json"
    good = {"overlap": 20, "agree": 20, "examples": []}
    bad = {"overlap": 20, "agree": 15, "examples": []}
    runner.TRUST.write_text(json.dumps({"prompt_version": runner.PROMPT_VERSION, "models": {
        "A": {"fields": {"memory.color": good, "case.color": bad}},
        "B": {"fields": {"memory.color": bad}}}}), encoding="utf-8")
    check("trust: A passes memory.color", ("A", "memory", "color") in runner.trusted_fields(), True)
    check("trust: B does not pass memory.color", ("B", "memory", "color") in runner.trusted_fields(), False)
    check("trust: A fails case.color", ("A", "case", "color") in runner._distrusted(), True)
    runner.TRUST.write_text(json.dumps({"model": "L", "prompt_version": runner.PROMPT_VERSION,
                                        "fields": {"memory.color": good}}), encoding="utf-8")
    check("trust: legacy single-model file", runner.trusted_fields() == {("L", "memory", "color")}, True)

offline = client_module.Extractor(offline=True)
check("offline miss asks nothing", offline.facts("aio", ["pump_rpm"], "not cached " * 20), None)


def check_sweep() -> None:
    """The sweep's stamp / unstamp / drop rule (decisions.md 2026-11-13)."""
    from scraper.extract import store

    entries = {
        "live": {"specs": {}, "unreached_since": "2026-11-01"},
        "new-gone": {"specs": {}},
        "recent": {"specs": {}, "unreached_since": "2026-11-05"},
        "old": {"specs": {}, "unreached_since": "2026-10-20"},
    }
    kept, dropped = store.sweep(entries, {"live"}, "2026-11-13")
    check("sweep: a reached entry loses its stamp", "unreached_since" in kept["live"], False)
    check("sweep: a newly unreached entry is stamped today",
          kept["new-gone"].get("unreached_since"), "2026-11-13")
    check("sweep: a stamp is never moved forward", kept["recent"]["unreached_since"], "2026-11-05")
    check("sweep: older than the window is dropped", dropped, ["old"])
    check("sweep: the input is not mutated", "unreached_since" in entries["new-gone"], False)
    edge = {"edge": {"unreached_since": "2026-10-30"}}
    check("sweep: exactly the window is kept",
          store.sweep(edge, set(), "2026-11-13")[1], [])


def check_run_aliases() -> None:
    """Review 2 (2026-11-12): a pid retired IN this run still gets its facts.
    The store reads the run's own `pid_aliases` (set_run_aliases), chained
    through the previous build's, not only last build's meta.json."""
    from scraper.extract import store

    store.set_run_aliases({"model:gpu:retired-this-run": "model:gpu:live",
                           "model:gpu:older": "model:gpu:retired-this-run"})
    try:
        ids = store._candidate_ids("model:gpu:live", None, [])
        check("run alias is a candidate", "model:gpu:retired-this-run" in ids, True)
        check("chained run alias is a candidate", "model:gpu:older" in ids, True)
    finally:
        store.set_run_aliases({})
    check("cleared run aliases", "model:gpu:retired-this-run"
          in store._candidate_ids("model:gpu:live", None, []), False)


check_sweep()
check_run_aliases()
if not SELF_TEST_ONLY:
    check_store_reach()
finish()
