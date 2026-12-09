"""HTTP-independent state and policy for the challenge judge."""

from collections import Counter
from dataclasses import dataclass, field
from datetime import timedelta
from threading import RLock
from uuid import uuid4

from bot import consent_block, customer_mode, inspect_message, instant, participants, render_template
from conversation_handlers import ConversationState, normalize, respond


SCOPES = ("category", "merchant", "customer", "trigger")
SESSION_WINDOW = timedelta(hours=24)
UNANSWERED_LIMIT = 3
TICK_LIMIT = 20


class APIError(Exception):
    def __init__(self, status, reason, **extra):
        self.status = status
        self.body = {"accepted": False, "reason": reason, **extra}


@dataclass
class Record:
    version: int
    payload: dict
    ack: dict


@dataclass
class Thread:
    merchant_id: str
    customer_id: str | None
    trigger_id: str
    state: ConversationState
    last_at: object
    turns: dict = field(default_factory=dict)


def recent_human_reply(merchant, now):
    for turn in reversed(merchant.get("conversation_history", [])):
        if turn.get("from") != "merchant" or turn.get("engagement") in {"auto_reply", "automated", "canned_reply"}:
            continue
        at = instant(turn.get("ts"))
        if at and at <= now and now - at < SESSION_WINDOW:
            return at
    return None


class JudgeService:
    def __init__(self):
        self.lock = RLock()
        self.reset()

    def reset(self):
        with self.lock:
            self.contexts = {scope: {} for scope in SCOPES}
            self.threads = {}
            self.sent = set()
            self.sent_bodies = set()
            self.unanswered = Counter()
            self.blocked = set()
            self.paused_until = {}
            self.last_human = {}

    def counts(self):
        with self.lock:
            return {scope: len(items) for scope, items in self.contexts.items()}

    def ingest(self, scope, context_id, version, payload, stored_at):
        if scope not in self.contexts:
            raise APIError(400, "invalid_scope", details="Use category, merchant, customer or trigger.")
        required = {
            "category": ("slug",), "merchant": ("merchant_id", "category_slug", "identity"),
            "customer": ("customer_id", "merchant_id", "identity"),
            "trigger": ("kind", "scope", "payload"),
        }[scope]
        missing = [key for key in required if not isinstance(payload.get(key), dict if key in {"identity", "payload"} else str)]
        if missing:
            raise APIError(400, "invalid_payload", details="Missing or invalid fields: " + ", ".join(missing))
        if scope == "trigger":
            if (payload["scope"] not in {"merchant", "customer"} or not all(
                not payload.get(key) or instant(payload[key]) for key in ("expires_at", "starts_at", "not_before")
            ) or ("urgency" in payload and type(payload["urgency"]) is not int)):
                raise APIError(400, "invalid_payload", details="Trigger scope, urgency or timestamps are invalid.")
            if any(value is not None and not isinstance(value, str) for value in participants(payload)):
                raise APIError(400, "invalid_payload", details="Trigger merchant and customer IDs must be strings.")
        with self.lock:
            records = self.contexts[scope]
            current = records.get(context_id)
            if current:
                if current.version == version:
                    return current.ack
                if current.version > version:
                    raise APIError(409, "stale_version", current_version=current.version)
            ack = {"accepted": True, "ack_id": f"ack_{uuid4().hex[:12]}", "stored_at": stored_at}
            records[context_id] = Record(version, payload, ack)
            return ack

    def get(self, scope, context_id):
        record = self.contexts[scope].get(context_id)
        return record.payload if record else None

    def tick(self, now, available):
        with self.lock:
            ids = self.contexts["trigger"] if available is None else dict.fromkeys(available)
            candidates = [(tid, self.get("trigger", tid)) for tid in ids]
            candidates = [(tid, treg) for tid, treg in candidates if treg is not None]
            candidates.sort(key=lambda row: (
                -row[1].get("urgency", 0),
                instant(row[1].get("expires_at")) or now + timedelta(days=365),
                row[0],
            ))
            actions = []
            for tid, trigger in candidates:
                if len(actions) >= TICK_LIMIT:
                    break
                action = self.offer(tid, trigger, now)
                if action:
                    actions.append(action)
            return actions

    def offer(self, tid, trigger, now):
        expire = instant(trigger.get("expires_at"))
        starts = instant(trigger.get("not_before") or trigger.get("starts_at"))
        if (expire and expire <= now) or (starts and starts > now):
            return None
        merchant_id, customer_id = participants(trigger)
        merchant = self.get("merchant", merchant_id)
        if not merchant:
            return None
        category = self.get("category", merchant["category_slug"])
        if not category:
            return None
        customer = self.get("customer", customer_id)
        if customer_mode(trigger, customer) and consent_block(trigger, merchant, customer):
            return None
        if customer and instant(customer["consent"]["opted_in_at"]) > now:
            return None
        recipient = (merchant_id, customer_id)
        if (recipient in self.blocked or self.unanswered[recipient] >= UNANSWERED_LIMIT
                or self.paused_until.get(recipient, now) > now):
            return None
        suppression = trigger.get("suppression_key") or tid
        if (recipient, suppression) in self.sent or (recipient, tid) in self.sent:
            return None
        recent = self.last_human.get(recipient) or (recent_human_reply(merchant, now) if not customer_id else None)
        freeform = bool(recent and timedelta(0) <= now - recent < SESSION_WINDOW)
        draft = inspect_message(category, merchant, trigger, customer, now=now, freeform=freeform)
        if draft["hold"]:
            return None
        outgoing = dict(draft["message"])
        if not freeform:
            outgoing["body"] = render_template(draft["template_name"], draft["template_params"])
        norm = normalize(outgoing["body"])
        topic = normalize(draft["template_params"][-1])
        seen = self.sent_bodies
        if (recipient, topic) in seen or (not customer_id and any(
            turn.get("from") == "vera" and normalize(turn.get("body", "")) == norm
            for turn in merchant.get("conversation_history", [])
        )):
            return None
        conv_id = f"conv_{uuid4().hex}"
        state = ConversationState(category=category, merchant=merchant, trigger=trigger, customer=customer,
                                  slots=draft["slots"], bodies=[outgoing["body"]])
        self.threads[conv_id] = Thread(merchant_id, customer_id, tid, state, now)
        self.sent.update(((recipient, suppression), (recipient, tid)))
        self.sent_bodies.add((recipient, topic))
        self.unanswered[recipient] += 1
        return {**outgoing, "conversation_id": conv_id, "merchant_id": merchant_id, "customer_id": customer_id,
                "trigger_id": tid, "template_name": None if freeform else draft["template_name"],
                "template_params": [] if freeform else draft["template_params"]}

    def inbound(self, conv_id, merchant_id, customer_id, role, message, received, turn):
        with self.lock:
            thread = self.threads.get(conv_id)
            if thread is None:
                if role == "customer" or customer_id is not None or not merchant_id:
                    raise APIError(404, "unknown_conversation")
                # The supplied simulator starts its standalone merchant replays with /reply.
                merchant = self.get("merchant", merchant_id) or {}
                category = self.get("category", merchant.get("category_slug")) or {}
                thread = Thread(merchant_id, None, "", ConversationState(category=category, merchant=merchant), received)
                self.threads[conv_id] = thread
            if ((merchant_id and merchant_id != thread.merchant_id)
                    or (customer_id and customer_id != thread.customer_id)
                    or (role == "customer") != bool(thread.customer_id)):
                raise APIError(409, "conversation_recipient_mismatch")
            prior = thread.turns.get(turn)
            if prior is not None:
                if prior[0] != message:
                    raise APIError(409, "turn_conflict")
                return prior[1]
            if received < thread.last_at or (thread.turns and turn < max(thread.turns)):
                raise APIError(409, "stale_turn")
            recipient = (thread.merchant_id, thread.customer_id)
            state = thread.state
            state.merchant = self.get("merchant", thread.merchant_id) or state.merchant
            state.category = self.get("category", state.merchant.get("category_slug")) or state.category
            state.trigger = self.get("trigger", thread.trigger_id) or state.trigger
            if thread.customer_id:
                state.customer = self.get("customer", thread.customer_id)
            newly_blocked = thread.customer_id and consent_block(state.trigger, state.merchant, state.customer)
            if recipient in self.blocked or newly_blocked:
                state.phase = "closed"
            state.received_human_reply = False
            state.canned = False
            result = respond(state, message)
            if state.received_human_reply:
                self.unanswered[recipient] = 0
                self.last_human[recipient] = received
                self.paused_until.pop(recipient, None)
            if result["action"] == "wait":
                self.paused_until[recipient] = received + timedelta(seconds=result["wait_seconds"])
            if state.canned:
                self.paused_until[recipient] = received + timedelta(hours=4)
            if state.opted_out:
                self.blocked.add(recipient)
            thread.last_at = received
            thread.turns[turn] = (message, result)
            return result
