"""Multi-turn policy for simulated WhatsApp conversations."""

from dataclasses import dataclass, field
import re
import unicodedata

from bot import Context, digest_item, language, taboo_text


OPTOUT = re.compile(
    r"^(?:stop|unsubscribe|remove me)[.! ]*$|\b(?:stop (?:messaging|texting|sending|contacting)|"
    r"remove me from|don'?t (?:message|contact|text) me|opt me out|no more messages|"
    r"message mat (?:karo|bhejo)|msg mat karo|band karo)\b|मैसेज मत|बंद करो"
)
DECLINE = re.compile(r"^(?:no|nope|nah|cancel|nahi)[.! ]*$|\b(?:not interested|no thanks|not now thanks|no thank you|interest nahi|rehne do)\b|नहीं चाहिए")
BOT_MARKER = re.compile(r"\b(?:auto[ -]?(?:reply|response|mated)|virtual assistant|out of office|unable to respond right now|"
                        r"will (?:get back|respond|be in touch)|working (?:hours|days)|business hours are|team tak pahuncha)\b")
BOT_GREETING = re.compile(r"\b(?:thank(?:s| you) for (?:contacting|reaching out|messaging)|"
                          r"welcome to|contact karne ke liye|sampark karne ke liye)\b")
ACTION_ASK = re.compile(r"\b(?:send|share|show|draft|prepare|write|pull|check|help|book|confirm|proceed|go ahead|set up|start|update|add)\b")
JOIN = re.compile(r"\b(?:(?:want to|would like to|how (?:do i|to)|let me|please|can i)\s+(?:join|sign up|onboard|register)|"
                  r"(?:join|sign up) (?:magicpin|mera|karna|karo|karna hai|karwa)|"
                  r"(?:magicpin|mujhe).{0,25}(?:jud[dn]?r?na|jodna|judna|judhna|join|onboard))\b|जुड़ना|ज्वाइन")
POSITIVE = re.compile(r"^(?:yes|yep|yup|sure|ok(?:ay)?|haan|han|hmm yes|theek hai|bilkul|हाँ|हां|ठीक है)(?:\b|[.! ]|$)|"
                      r"\b(?:let'?s do (?:it|this)|go ahead|kar do|bhej (?:do|dijiye)|sounds good|i'?m in|what'?s next)\b|कर दो|भेज दो")
LATER = re.compile(r"\b(?:later|busy|tomorrow|after lunch|not now|kal|baad mein|baad me)\b|बाद में|कल")
OUTSIDE = re.compile(r"\b(?:gst (?:filing|returns?)|file (?:my |our )?(?:gst|taxes|tax returns?)|income tax|"
                     r"itr filing|prescribe|diagnose|politics|code my|homework|loan application)\b")
HOSTILE = re.compile(r"\b(?:spam|fuck off|shut up|idiot|bothering me|useless bot)\b")
I_CAN_HELP = ("I can help with listing updates, campaigns and appointment enquiries here. "
              "Send the detail you’d like me to work on.")


def normalize(text):
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", text).casefold().replace("’", "'")).strip()


@dataclass
class ConversationState:
    category: dict = field(default_factory=dict)
    merchant: dict = field(default_factory=dict)
    trigger: dict = field(default_factory=dict)
    customer: dict | None = None
    slots: tuple = ()
    bodies: list = field(default_factory=list)
    inbound: list = field(default_factory=list)
    phase: str = "offered"
    artifact: dict | None = None
    declined: bool = False
    canned: bool = False
    opted_out: bool = False
    received_human_reply: bool = False


def send(body, rationale, cta="none"):
    return {"action": "send", "body": body, "cta": cta, "rationale": rationale}


def end(rationale):
    return {"action": "end", "rationale": rationale}


def wait(seconds, rationale):
    return {"action": "wait", "wait_seconds": seconds, "rationale": rationale}


def action_artifact(ctx, request):
    """Create a local draft or checklist from the available source fields."""
    kind = ctx.kind
    p = ctx.payload
    if JOIN.search(request):
        identity = ctx.identity
        business = identity.get("name")
        place = ", ".join(dict.fromkeys(x for x in (identity.get("locality"), identity.get("city")) if x))
        if business:
            return ("Onboarding draft", f"{business}{f' · {place}' if place else ''}. "
                    "Next step: verify the listing handle and add the business contact for the onboarding form.")
        return ("Onboarding checklist", "Start with the registered business name and listing link. "
                "Keep the business contact and trading hours handy for the onboarding form.")
    if kind in {"research_digest", "regulation_change", "cde_opportunity", "supply_alert", "category_trend_movement"}:
        item = digest_item(ctx)
        if item:
            title, source = item["title"], item["source"]
            summary = item.get("summary") or title
            if kind == "research_digest" and re.search(r"patient|whatsapp|customer", request):
                if ctx.slug == "dentists":
                    if "fluoride" in title.lower() and "recall" in title.lower():
                        patient = ("“Wondering when to come back for a check-up? We can review your "
                                   "cavity history and suggest a follow-up interval for you.”")
                    else:
                        patient = ("“Have questions about your dental follow-up? Ask our team what "
                                   "this means for your next visit.”")
                    return ("Source note + patient draft", f"{source}: {summary.rstrip('.')}.\n\n{patient}")
            if kind == "regulation_change":
                work = item.get("actionable") or "Review the circular and assign someone to verify the affected procedures."
                return ("Review checklist", f"{source}: {summary.rstrip('.')}.\n\n{work.rstrip('.')}.")
            if kind == "supply_alert" and p.get("affected_batches"):
                batches = ", ".join(p["affected_batches"])
                return ("Batch-check note", f"Check shelf and incoming stock for {batches}. Record any matches and keep the alert from {source} with the log.")
            if kind == "cde_opportunity":
                work = item.get("actionable") or "Check registration with the event organizer."
                return ("Session details", f"{title} ({source}). {summary.rstrip('.')}. {work.rstrip('.')}.")
            return ("Source brief", f"{source}: {summary.rstrip('.')}.")
    if kind == "active_planning_intent" and "thali" in p.get("intent_topic", ""):
        offer = ctx.active_offer(("thali",), priced=True)
        return ("Office quote draft", "“Office lunch thalis with a fixed menu and one bulk drop-off. "
                f"Share your headcount and delivery date for a quote.”{f' Menu reference: {offer}.' if offer else ''}")
    if (kind == "active_planning_intent" and "yoga" in p.get("intent_topic", "")) or "kids yoga" in str(p.get("likely_driver", "")).replace("_", " "):
        return ("Listing draft", "“Summer kids’ yoga at " + ctx.business +
                ". An introductory session with gentle movement, balance games and a parent handout. Message us for dates and age groups.”")
    if kind == "ipl_match_today" and p.get("match"):
        return ("Match-night draft", f"“Watching {p['match']}? Message {ctx.business} for match-night menu and availability.”")
    if kind == "review_theme_emerged":
        if p.get("theme") == "delivery_late":
            return ("Review reply", "“Thanks for flagging the wait. Please share your order number privately so we can check the kitchen handoff and delivery timeline.”")
        return ("Review reply", "“Thank you for flagging this. Please share the visit or order details privately so the team can look into it.”")
    if kind == "gbp_unverified" or ("profile" in request and ctx.identity.get("verified") is False):
        return ("Verification checklist", "Open your Google Business Profile, check the name, address and phone, then use the verification method shown in the account.")
    if kind in {"perf_dip", "perf_spike", "seasonal_perf_dip", "dormant_with_vera", "competitor_opened"}:
        vertical_checks = {
            "dentists": "check the appointment link, confirm practice hours and review the treatment list",
            "salons": "check the booking link, compare service photos and confirm the price list",
            "restaurants": "open the menu link on mobile, check opening hours and test the order link",
            "gyms": "open the class timetable on mobile and test the trial enquiry link",
            "pharmacies": "check the tap-to-call button and confirm opening hours and delivery details",
        }
        tasks = vertical_checks.get(ctx.slug, "check the listing links and make sure the hours are current")
        snapshot = ctx.stats("calls") or ctx.stats()
        anchor = f"Starting point: {snapshot}. " if snapshot else ""
        return ("Profile review checklist", f"{anchor}First, {tasks}.")
    if kind in {"renewal_due", "winback_eligible"}:
        plan = ctx.merchant.get("subscription", {}).get("plan") or p.get("plan") or "current"
        price = p.get("renewal_amount")
        return ("Renewal note", f"Plan: {plan}. " + (f"Quote on record: ₹{price:,}. " if isinstance(price, int) else "")
                + "Review the current terms in the merchant account before confirming renewal.")
    offer = ctx.active_offer(priced=True)
    if offer:
        return ("Listing draft", f"“{offer} at {ctx.business}. Message us for availability.”")
    return ("Next steps", "Check the business hours, choose one service customers ask about, "
            "and add the correct booking or enquiries link to the listing.")


def handle_customer(state, message, lang):
    choice = re.fullmatch(r"(?:(?:option|slot|number)\s+)?([1-2])[.! ]*", message)
    if not choice:
        choice = re.search(r"\b(?:pick|take|book|prefer|want)\s+(?:option |slot )?([1-2])\b", message)
    selected = int(choice[1]) - 1 if choice else (0 if len(state.slots) == 1 and POSITIVE.search(message) else None)
    if selected is not None:
        if selected >= len(state.slots):
            return send("That time isn’t on the list. Send a day and time that works for you.",
                        "The requested option was not offered.", "open_ended")
        iso, slot = state.slots[selected]
        state.artifact = {"type": "slot_request", "starts_at": iso}
        state.phase = "pending"
        body = (f"{slot} ke liye aapki request note kar li. Team se confirmation pending hai." if lang != "en"
                else f"Your request for {slot} is noted. The team still needs to confirm availability.")
        return send(body, "Records the selected slot request in the simulation and states that confirmation is pending.")
    if POSITIVE.search(message) or ACTION_ASK.search(message):
        ctx = Context(state.category, state.merchant, state.trigger, state.customer)
        if ctx.kind == "appointment_tomorrow":
            state.artifact = {"type": "appointment_confirmation"}
            state.phase = "pending"
            return send("Confirmation note kar li. Shukriya." if lang != "en" else "Your confirmation is noted. Thank you.",
                        "Records the customer's existing appointment confirmation.")
        if ctx.kind in {"chronic_refill_due", "recall_alert"}:
            state.artifact = {"type": "pharmacy_review"}
            state.phase = "pending"
            return send("Pharmacy team ke review ke liye request note kar li." if lang != "en" else
                        "Your request is noted for a private review by the pharmacy team.",
                        "Records the request without disclosing medicine details or taking payment.")
        if state.slots:
            choices = " · ".join(f"{i + 1}) {slot[1]}" for i, slot in enumerate(state.slots))
            return send(f"Times offered: {choices}. Reply with the time you’d like to request.",
                        "The reply was positive but did not identify an offered slot.", "multi_choice_slot")
        state.phase = "collecting"
        return send("Kaunsa din aur time aapke liye theek rahega?" if lang != "en" else
                    "Which day and time usually works for you?",
                    "Collects a preference without suggesting unverified availability.", "open_ended")
    if state.phase == "collecting":
        state.artifact = {"type": "booking_preference", "preference": message}
        state.phase = "pending"
        return send("Aapki preference note kar li. Availability team check karegi." if lang != "en" else
                    "Your preference is noted. The team will need to check availability.",
                    "Records the customer’s stated preference for merchant review.")
    return send("Our team can check that with you privately. Send the day or time you’re asking about.",
                "Moves the booking enquiry toward one detail the merchant can verify.", "open_ended")


def next_reply(state, message):
    msg = normalize(message)
    if OPTOUT.search(msg):
        state.opted_out = True
        state.phase = "closed"
        return end("The recipient asked to stop outreach. Future proactive messages for this recipient are suppressed.")
    if state.phase == "closed":
        return end("This conversation is closed.")
    identity = (state.customer or state.merchant).get("identity", {})
    lang = language(identity, msg)
    count = state.inbound.count(msg) + 1
    state.inbound.append(msg)

    if BOT_MARKER.search(msg) and (BOT_GREETING.search(msg) or "automated assistant" in msg or "auto-reply" in msg or "team tak pahuncha" in msg):
        state.canned = True
        state.phase = "closed"
        return end("Detected a canned WhatsApp Business response. Closing without replying to the auto-responder.")
    if count >= 3:
        state.phase = "closed"
        return end("The same inbound wording appeared three times. Closing to avoid a reply loop.")
    if DECLINE.search(msg) or HOSTILE.search(msg):
        state.declined = True
        state.phase = "closed"
        return end("Recipient declined or expressed frustration. Closing this conversation.")
    if not msg:
        return wait(1800, "No usable reply yet. Waiting for a message from the recipient.")
    if BOT_GREETING.search(msg):
        return wait(14400, "Possible canned greeting. Waiting for a human response.")
    state.received_human_reply = True
    if LATER.search(msg) and not (ACTION_ASK.search(msg) and ("?" in msg or POSITIVE.search(msg))):
        hours = re.search(r"\bin (\d{1,2}) (?:hours?|hrs?)\b", msg)
        seconds = int(hours[1]) * 3600 if hours else (86400 if re.search(r"tomorrow|kal|कल", msg) else 1800)
        return wait(max(60, seconds), "Recipient requested time. Keeping the conversation available without another nudge.")
    if OUTSIDE.search(msg):
        body = ("For GST filing, please check with your accountant. I can help with the listing or campaign we were discussing."
                if "gst" in msg else "That question needs a specialist. I can help with the listing, campaign or booking in this chat.")
        return send(body, "Acknowledges the unrelated request and keeps the conversation within the supported task.")
    if state.phase == "pending":
        state.phase = "closed"
        return end("The previous request is already noted for review.")
    if state.customer:
        return handle_customer(state, msg, lang)
    if state.phase == "drafted" and not JOIN.search(msg):
        if re.search(r"\b(?:publish|send it|post it|activate|confirm)\b", msg):
            state.phase = "pending"
            return send("Your approval is noted in this conversation. You can use the draft in your listing or merchant account.",
                        "Records approval locally and provides the next action the merchant controls.")
        if POSITIVE.search(msg) or re.search(r"\b(thanks|thank you|shukriya)\b", msg):
            state.phase = "closed"
            return end("Merchant acknowledged the draft. No additional nudge is needed.")
    requested = JOIN.search(msg) or POSITIVE.search(msg) or (
        ACTION_ASK.search(msg) and re.search(r"^(?:please|send|share|show|draft|prepare|help|check|update|add|can you|could you|i want)\b", msg)
    )
    if requested:
        if re.search(r"\b(?:what price|how much|price|pricing|fee|cost)\b", msg) and not JOIN.search(msg):
            ctx = Context(state.category, state.merchant, state.trigger)
            offer = ctx.active_offer(priced=True)
            if offer:
                return send(f"Your active listing shows {offer}.",
                            "Answers the question with the current merchant offer.")
            return send("I don’t have a confirmed price in the current listing. What price should go in the draft?",
                        "Asks for the missing price before writing a customer-facing claim.", "open_ended")
        title, draft = action_artifact(Context(state.category, state.merchant, state.trigger), msg)
        state.artifact = {"type": "draft", "title": title, "body": draft}
        state.phase = "drafted"
        prefix = "Yeh raha" if lang != "en" else "Here’s your"
        return send(f"{prefix} {title.lower()}\n\n{draft}",
                    "Moves directly from commitment to a concrete draft or checklist using the supplied context.")
    if state.trigger.get("kind") in {"curious_ask_due", "scheduled_recurring", "curious_ask"}:
        state.artifact = {"type": "merchant_observation", "body": str(message).strip()}
        state.phase = "pending"
        body = ("Aapka feedback note kar liya. Agle listing draft ke liye yeh kaam aayega." if lang != "en"
                else "I’ve saved your answer in this conversation for the next listing draft.")
        return send(body, "Captures the merchant’s demand signal as a qualitative observation.")
    if state.phase == "clarifying":
        return wait(1800, "One clarification has already been requested. Giving the merchant time.")
    state.phase = "clarifying"
    return send(I_CAN_HELP, "Asks for the one missing detail needed to move forward.", "open_ended")


def respond(state: ConversationState, merchant_message: str) -> dict:
    result = next_reply(state, merchant_message)
    if result["action"] == "send":
        body = result["body"]
        if taboo_text(state.category, body):
            state.artifact = None
            state.phase = "closed"
            return end("Source wording requires a category voice review.")
        if any(normalize(body) == normalize(prior) for prior in state.bodies):
            state.phase = "closed"
            return end("The requested information is already in this thread.")
        state.bodies.append(body)
    return result
