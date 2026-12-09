"""Exercise the running judge API and canonical submission without an LLM key."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
import os
from pathlib import Path
import time
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from bot import compose, render_template, taboo_text
from dataset_tools import contexts, fixtures, pairs


ROOT = Path(__file__).resolve().parent
URL = os.getenv("VERA_TEST_URL", "http://127.0.0.1:3000").rstrip("/")
NOW = "2026-04-26T09:00:00Z"
DATA = fixtures()
KEYS = {"body", "cta", "send_as", "suppression_key", "rationale"}
MEERA = "m_001_drmeera_dentist_delhi"
PRIYA = "c_001_priya_for_m001"
RESEARCH = "trg_001_research_digest_dentists"
RECALL = "trg_003_recall_due_priya"


def call(path, payload=None):
    data = json.dumps(payload, ensure_ascii=False).encode() if payload is not None else None
    req = Request(URL + path, data=data, headers={"Content-Type": "application/json"})
    started = time.perf_counter()
    try:
        response = urlopen(req, timeout=5)
    except HTTPError as exc:
        response = exc
    with response:
        result = json.loads(response.read())
    return response.status, result, (time.perf_counter() - started) * 1000


def push(scope, cid, version=1, payload=None):
    if payload is None:
        payload = DATA[scope][cid]
    return call("/v1/context", {"scope": scope, "context_id": cid, "version": version,
                               "payload": payload, "delivered_at": NOW})


def tick(*ids, now=NOW):
    return call("/v1/tick", {"now": now, "available_triggers": list(ids)})[1]["actions"]


def reply(action, text, turn=2, role="merchant", at="2026-04-26T09:05:00Z"):
    return call("/v1/reply", {"conversation_id": action["conversation_id"], "merchant_id": action["merchant_id"],
                             "customer_id": action.get("customer_id"), "from_role": role, "message": text,
                             "received_at": at, "turn_number": turn})


def custom(tid, merchant=MEERA, **fields):
    context = {"id": tid, "kind": "curious_ask_due", "scope": "merchant", "merchant_id": merchant,
               "payload": {}, "urgency": 1, "expires_at": "2026-07-01T00:00:00Z", "suppression_key": tid}
    return {**context, **fields}


class ComposerTests(unittest.TestCase):
    def test_canonical_lines_match_reproducible_composer(self):
        actual = [json.loads(line) for line in (ROOT / "submission.jsonl").read_text().splitlines()]
        self.assertEqual(len(actual), 30)
        for row, case in zip(actual, pairs()):
            self.assertEqual(row, {"test_id": case["test_id"], **compose(*contexts(DATA, case))})
            self.assertEqual(set(row), KEYS | {"test_id"})

    def test_all_supplied_triggers_produce_deterministic_grounded_drafts(self):
        longest = 0
        start = time.perf_counter()
        for tid, trigger in DATA["trigger"].items():
            args = contexts(DATA, {"trigger_id": tid, **trigger})
            result = compose(*args)
            self.assertEqual(result, compose(*args))
            self.assertEqual(set(result), KEYS)
            self.assertTrue(result["body"].strip())
            self.assertFalse(taboo_text(args[0], result["body"]))
            longest = max(longest, len(result["body"]))
        print(f"\n100 triggers composed twice in {(time.perf_counter() - start) * 1000:.1f} ms. Longest draft {longest} characters.")

    def test_sparse_records_keep_facts_grounded(self):
        canonical = {case["test_id"]: compose(*contexts(DATA, case)) for case in pairs()}
        self.assertIn("Draft only", canonical["T03"]["rationale"])
        self.assertIn("lacks a confirmed appointment date", canonical["T03"]["rationale"])
        self.assertNotIn("₹", canonical["T02"]["body"])
        self.assertIn("2026", canonical["T18"]["body"])
        self.assertIn("₹399", canonical["T21"]["body"])
        self.assertNotIn("atorvastatin", canonical["T07"]["body"].lower())
        self.assertNotIn("complimentary", canonical["T28"]["body"])


class APITests(unittest.TestCase):
    def setUp(self):
        call("/v1/teardown", {})

    def tearDown(self):
        call("/v1/teardown", {})

    def meera(self, customer=False):
        self.assertEqual(push("category", "dentists")[0], 200)
        self.assertEqual(push("merchant", MEERA)[0], 200)
        if customer:
            self.assertEqual(push("customer", PRIYA)[0], 200)

    def test_warmup_and_versioned_replacement(self):
        with ThreadPoolExecutor(max_workers=6) as workers:
            futures = [workers.submit(push, scope, cid) for scope in ("category", "merchant", "customer")
                       for cid in DATA[scope]]
            results = [future.result() for future in futures]
        self.assertTrue(all(status == 200 for status, _, _ in results))
        print(f"\nWarmed 255 contexts over HTTP. Slowest context push {max(ms for _, _, ms in results):.1f} ms.")
        self.assertEqual(call("/v1/healthz")[1]["contexts_loaded"],
                         {"category": 5, "merchant": 50, "customer": 200, "trigger": 0})
        self.assertEqual(call("/v1/metadata")[0], 200)
        invalid = push("unknown", "unknown", payload={})
        self.assertEqual((invalid[0], invalid[1]["reason"]), (400, "invalid_scope"))
        first = push("merchant", MEERA, 2)
        second = push("merchant", MEERA, 2)
        self.assertEqual(first[1], second[1])
        old = push("merchant", MEERA)
        self.assertEqual((old[0], old[1]["current_version"]), (409, 2))

    def test_expiry_missing_consent_and_recipient_dedup(self):
        self.meera(customer=True)
        push("trigger", RECALL)
        push("trigger", "expired", payload=custom("expired", expires_at=NOW))
        push("trigger", "future", payload=custom("future", not_before="2026-04-26T10:00:00Z"))
        consent = deepcopy(DATA["customer"][PRIYA])
        consent["consent"]["scope"] = ["promotional_offers"]
        push("customer", PRIYA, 2, consent)
        self.assertEqual(tick(RECALL, "expired", "future"), [])
        push("customer", PRIYA, 3)
        action, = tick(RECALL)
        self.assertEqual(action["send_as"], "merchant_on_behalf")
        self.assertEqual(action["cta"], "multi_choice_slot")
        self.assertEqual(render_template(action["template_name"], action["template_params"]), action["body"])
        self.assertEqual(tick(RECALL), [])
        rejected = reply(action, "1")
        self.assertEqual(rejected[0], 409)
        good = reply(action, "1", role="customer")
        self.assertEqual(good[1]["action"], "send")
        self.assertIn("5 Nov", good[1]["body"])

    def test_new_source_and_latest_perf_are_read_by_next_send(self):
        self.meera()
        category = deepcopy(DATA["category"]["dentists"])
        category["digest"].append({"id":"new_ref", "kind":"research", "title":"Care recall follow-up audit",
                                   "source":"Synthetic injection audit, Dec 2026", "summary":"200 records reviewed."})
        push("category", "dentists", 2, category)
        trigger = custom("injected_research", kind="research_digest", payload={"top_item_id":"new_ref"})
        push("trigger", trigger["id"], payload=trigger)
        merchant = deepcopy(DATA["merchant"][MEERA])
        merchant["performance"]["calls"] = 27
        merchant["performance"]["delta_7d"]["calls_pct"] = 0.62
        push("merchant", MEERA, 2, merchant)
        event = custom("injected_performance", kind="perf_spike")
        push("trigger", event["id"], payload=event)
        actions = {action["trigger_id"]: action["body"] for action in tick(trigger["id"], event["id"])}
        self.assertIn("200 records", actions[trigger["id"]])
        self.assertIn("Synthetic injection audit", actions[trigger["id"]])
        self.assertIn("27 calls", actions[event["id"]])
        self.assertIn("62%", actions[event["id"]])

    def test_canned_reply_closes_in_one_turn(self):
        self.meera()
        push("trigger", RESEARCH)
        action, = tick(RESEARCH)
        first = reply(action, "Thank you for contacting us! Our team will respond shortly.")
        self.assertEqual(first[1]["action"], "end")
        repeated = reply(action, "Thank you for contacting us! Our team will respond shortly.")
        self.assertEqual(first[1], repeated[1])

    def test_acceptance_session_expiration_and_stop(self):
        self.meera()
        push("trigger", RESEARCH)
        action, = tick(RESEARCH)
        self.assertIsNotNone(action["template_name"])
        yes = reply(action, "Yes, send the source and draft a patient WhatsApp.")[1]
        self.assertEqual(yes["action"], "send")
        self.assertIn("JIDA", yes["body"])
        self.assertIn("patient draft", yes["body"].lower())
        push("trigger", "open", payload=custom("open"))
        freeform, = tick("open", now="2026-04-26T09:15:00Z")
        self.assertIsNone(freeform["template_name"])
        push("trigger", "closed", payload=custom("closed", kind="perf_dip"))
        retemplated, = tick("closed", now="2026-04-27T09:05:01Z")
        self.assertIsNotNone(retemplated["template_name"])
        stopped = reply(retemplated, "Stop messaging me.", at="2026-04-27T09:15:00Z")[1]
        self.assertEqual(stopped["action"], "end")
        push("trigger", "after_stop", payload=custom("after_stop", kind="milestone_reached"))
        self.assertEqual(tick("after_stop", now="2026-04-27T10:00:00Z"), [])

    def test_tick_limit_and_restraint(self):
        push("category", "dentists")
        for i in range(24):
            mid = f"synthetic_{i:02d}"
            merchant = deepcopy(DATA["merchant"][MEERA])
            merchant["merchant_id"] = mid
            push("merchant", mid, payload=merchant)
            tid = f"trigger_{i:02d}"
            push("trigger", tid, payload=custom(tid, merchant=mid, urgency=i % 5, suppression_key="shared"))
        ids = tuple(f"trigger_{i:02d}" for i in range(24))
        self.assertEqual(len(tick(*ids)), 20)
        self.assertEqual(len(tick(*ids)), 4)
        self.assertEqual(tick(*ids), [])

    def test_off_topic_and_hinglish_join(self):
        self.meera()
        push("trigger", RESEARCH)
        action, = tick(RESEARCH)
        self.assertIn("accountant", reply(action, "Can you file my GST return?")[1]["body"])
        join = reply(action, "mujhe magicpin judrna hai", turn=3)[1]
        self.assertIn("onboarding", join["body"].lower())


if __name__ == "__main__":
    unittest.main(verbosity=2)
