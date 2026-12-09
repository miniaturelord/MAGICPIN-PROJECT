"""Isolated replay endpoints for the synthetic challenge dataset."""

from copy import deepcopy
from datetime import datetime, timezone
from functools import lru_cache
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field

from bot import inspect_message, render_template
from conversation_handlers import ConversationState, respond
from dataset_tools import contexts, fixtures, pairs
from package_project import archive_bytes
from service import JudgeService


router = APIRouter(prefix="/demo")
AS_OF = datetime(2026, 4, 26, 9, 0, tzinfo=timezone.utc)
FEATURED = {
    "RESEARCH": ("Practice research digest", "trg_001_research_digest_dentists"),
    "T01": ("Office thali plan", None),
    "T24": ("Weekly calls dip", None),
    "T28": ("Dental recall", None),
    "T03": ("Consent mismatch", None),
}


@lru_cache(maxsize=1)
def dataset():
    return fixtures()


@lru_cache(maxsize=1)
def cases():
    result = {entry["test_id"]: entry for entry in pairs()}
    for name, (_, trigger_id) in FEATURED.items():
        if trigger_id:
            trigger = dataset()["trigger"][trigger_id]
            result[name] = {"test_id": name, "trigger_id": trigger_id, "merchant_id": trigger["merchant_id"]}
    return result


def get_case(case_id, variant):
    case = cases().get(case_id)
    if case is None:
        raise HTTPException(404, "Unknown case")
    category, merchant, trigger, customer = deepcopy(contexts(dataset(), case))
    changes = []
    if variant == "update" and case_id == "T24":
        merchant["performance"]["calls"] = 7
        merchant["performance"]["delta_7d"]["calls_pct"] = -0.25
        trigger["payload"]["delta_pct"] = -0.25
        changes = ["merchant v2 · calls 4 → 7 over 30 days", "trigger v2 · weekly change −50% → −25%"]
    if variant == "update" and case_id == "T03":
        customer["consent"]["scope"].append("appointment_reminders")
        trigger["payload"] = {"appointment_at": "2026-04-27T17:30:00+05:30"}
        changes = ["customer v2 · opted into appointment reminders", "trigger v2 · confirmed booking on 27 Apr at 5:30 pm"]
    if variant == "update" and case_id == "RESEARCH":
        item = {
            "id": "demo_injected_clinic_checklist",
            "kind": "research",
            "title": "Audit of missing recall dates in 180 adult charts",
            "source": "Replay fixture · synthetic clinic audit",
            "summary": "The audit found that 27 of 180 adult charts were missing a next recall date.",
        }
        category["digest"].append(item)
        trigger["payload"] = {"top_item_id": item["id"]}
        changes = ["category v2 · new source enters the digest", "trigger v2 · points to the newly supplied source"]
    return case, (category, merchant, trigger, customer), changes


def isolated_tick(case, records, changed):
    judge = JudgeService()
    category, merchant, trigger, customer = records
    base = contexts(dataset(), case)
    ids = (category["slug"], case["merchant_id"], case["trigger_id"], case.get("customer_id"))
    for scope, cid, original, latest in zip(("category", "merchant", "trigger", "customer"), ids, base, records):
        if latest:
            judge.ingest(scope, cid, 1, original, AS_OF.isoformat())
            if changed and latest != original:
                judge.ingest(scope, cid, 2, latest, AS_OF.isoformat())
    outbound = judge.tick(AS_OF, [trigger["id"]])
    return outbound[0] if outbound else None


@router.get("/cases")
def all_cases():
    data = dataset()
    result = []
    for case_id in list(FEATURED) + [code for code in cases() if code not in FEATURED]:
        case = cases()[case_id]
        category, merchant, trigger, customer = contexts(data, case)
        title = FEATURED[case_id][0] if case_id in FEATURED else trigger["kind"].replace("_", " ").capitalize()
        result.append({
            "id": case_id, "title": title, "merchant": merchant["identity"]["name"],
            "category": category["display_name"], "slug": category["slug"],
            "recipient": "customer" if customer else "merchant", "featured": case_id in FEATURED,
            "has_update": case_id in {"RESEARCH", "T24", "T03"},
        })
    return {"cases": result, "counts": {key: len(items) for key, items in data.items()},
            "canonical": len(pairs())}


class Replay(BaseModel):
    variant: Literal["base", "update"] = "base"
    replies: Annotated[list[Annotated[str, Field(min_length=1, max_length=1000)]], Field(max_length=8)] = []


@router.post("/cases/{case_id}")
def replay(case_id: str, request: Replay):
    case, records, changes = get_case(case_id, request.variant)
    category, merchant, trigger, customer = records
    action = isolated_tick(case, records, changes)
    draft = inspect_message(*records, now=AS_OF)
    message = dict(draft["message"])
    message["body"] = action["body"] if action else render_template(draft["template_name"], draft["template_params"])
    state = ConversationState(category, merchant, trigger, customer, draft["slots"], [message["body"]])
    turns = []
    if action:
        for inbound in request.replies:
            result = respond(state, inbound)
            turns.append({"input": inbound, "result": result})
            if result["action"] == "end":
                break
    baseline = inspect_message(*contexts(dataset(), case), now=AS_OF)["message"] if changes else None
    return {
        "message": message, "evidence": draft["evidence"], "hold": draft["hold"], "queued": action is not None,
        "template_name": action["template_name"] if action else draft["template_name"],
        "language": draft["language"], "kind": trigger["kind"],
        "location": ", ".join(v for v in (merchant["identity"].get("locality"), merchant["identity"].get("city")) if v),
        "recipient_name": customer["identity"]["name"] if customer else merchant["identity"]["name"],
        "turns": turns, "artifact": state.artifact, "changes": changes, "baseline": baseline,
        "simulated_at": AS_OF.isoformat(),
    }


@router.get("/download", include_in_schema=False)
def archive():
    return Response(archive_bytes(), media_type="application/zip",
                    headers={"Content-Disposition": 'attachment; filename="vera-magicpin-challenge.zip"'})
