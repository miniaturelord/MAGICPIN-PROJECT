"""Deterministic four-context composer. The challenge entry point is compose()."""

from dataclasses import dataclass, field
from datetime import date, datetime, timezone
import re


def instant(value):
    try:
        parsed = datetime.fromisoformat(value)
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=timezone.utc)
        return parsed
    except (TypeError, ValueError):
        return None


def label(value):
    return str(value or "").replace("_", " ").strip()


def number(value):
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return f"{value:,}" if isinstance(value, int) else f"{value:,.2f}".rstrip("0").rstrip(".")
    return str(value) if value is not None else ""


def pct(value):
    return f"{abs(value):.1%}".replace(".0%", "%")


def day(value):
    try:
        dt = date.fromisoformat(value[:10])
        return f"{dt.day} {dt:%b %Y}"
    except (ValueError, TypeError):
        return ""


def clock(value):
    dt = instant(value)
    if dt is None:
        return ""
    return f"{dt.strftime('%I:%M %p').lstrip('0').lower()}"


def sentence(value):
    return str(value or "").strip().rstrip(".") + "."


def language(identity, last_message=""):
    if re.search(r"[\u0900-\u097f]", last_message):
        return "hi"
    if re.search(r"\b(aap|mujhe|haan|hai|karo|karna|chahiye|nahi|chalega|bhejo|theek|bilkul)\b", last_message, re.I):
        return "mix"
    if len(last_message.split()) >= 3 and re.search(
        r"\b(please|thank|what|could|can|like|want|send|how|with| the |this|it)\b", last_message, re.I
    ):
        return "en"
    preferred = (identity.get("language_pref") or identity.get("preferred_language") or "").lower().replace("_", "-")
    if preferred:
        if "mix" in preferred or ("hi" in preferred and "en" in preferred):
            return "mix"
        return "hi" if preferred in {"hi", "hindi"} else "en"
    languages = identity.get("languages", [])
    if "hi" in languages:
        return "mix" if "en" in languages or len(languages) > 1 else "hi"
    return "en"


ALIASES = {
    "research_digest_release": "research_digest",
    "category_research_digest_release": "research_digest",
    "compliance_alert": "regulation_change",
    "subscription_renewal_due": "renewal_due",
    "customer_recall_due": "recall_due",
    "appointment_reminder": "appointment_tomorrow",
    "customer_winback": "customer_lapsed_soft",
    "curious_ask": "curious_ask_due",
    "scheduled_recurring": "curious_ask_due",
    "restock_alert": "supply_alert",
}

# Tailor the decision or draft to the work the business actually does.
VERTICALS = {
    "dentists": ("a short clinic-profile post", "Which treatment are patients asking about most this week?", "a clinic-profile check"),
    "salons": ("a Google post with the service and price", "Which service are clients asking about most this week?", "a check of services, photos and booking details"),
    "restaurants": ("a menu-led Google post", "Which dish are people asking for most this week?", "a check of menu visibility and order links"),
    "gyms": ("a class or trial post", "Which class are members asking for most this week?", "a check of trial visibility and the class timetable"),
    "pharmacies": ("a pharmacy listing update", "Which OTC item are people asking for most this week?", "a check of hours, call and delivery details"),
}
DEFAULT_VERTICAL = ("a listing update", "What are customers asking for most this week?", "a check of your listing")

CUSTOMER_PERMISSIONS = {
    "recall_due": {"recall_reminders"},
    "appointment_tomorrow": {"appointment_reminders"},
    "chronic_refill_due": {"refill_reminders"},
    "wedding_package_followup": {"followups", "appointment_reminders", "promotional_offers"},
    "trial_followup": {"trial_followups", "followups", "winback_offers", "promotional_offers"},
    "customer_lapsed_soft": {"winback_offers", "promotional_offers"},
    "customer_lapsed_hard": {"winback_offers", "promotional_offers"},
    "unplanned_slot_open": {"appointment_reminders", "winback_offers", "promotional_offers"},
    "recall_alert": {"recall_alerts"},
}


def participants(trigger):
    payload = trigger.get("payload", {})
    return (trigger.get("merchant_id") or payload.get("merchant_id"),
            trigger.get("customer_id") or payload.get("customer_id"))


def customer_mode(trigger, customer):
    return bool(customer or trigger.get("scope") == "customer" or participants(trigger)[1])


def consent_block(trigger, merchant, customer):
    if not customer_mode(trigger, customer):
        return None
    merchant_id, customer_id = participants(trigger)
    if not customer:
        return "Customer context is missing."
    if (customer.get("merchant_id") != merchant.get("merchant_id")
            or (merchant_id and merchant_id != merchant.get("merchant_id"))
            or (customer_id and customer_id != customer.get("customer_id"))):
        return "Customer and merchant records do not match this trigger."
    kind = ALIASES.get(trigger.get("kind"), trigger.get("kind"))
    consent = customer.get("consent", {})
    required = CUSTOMER_PERMISSIONS.get(kind, {trigger.get("payload", {}).get("consent_scope", "")} - {""})
    if (not instant(consent.get("opted_in_at")) or consent.get("revoked_at") or consent.get("opted_in") is False
            or not required.intersection(consent.get("scope", []))):
        return "Customer consent does not cover this type of outreach."
    if customer.get("preferences", {}).get("reminder_opt_in") is False:
        return "Customer opted out of reminders."
    if customer.get("preferences", {}).get("channel") not in (None, "", "whatsapp", "whatsapp_via_son"):
        return "Customer has selected a different channel."
    return None


@dataclass
class Context:
    category: dict
    merchant: dict
    trigger: dict
    customer: dict | None = None
    now: datetime | None = None
    evidence: list = field(default_factory=list)

    @property
    def kind(self):
        raw = self.trigger.get("kind", "update")
        return ALIASES.get(raw, raw)

    @property
    def slug(self):
        return self.category.get("slug") or self.merchant.get("category_slug", "")

    @property
    def identity(self):
        return self.merchant.get("identity", {})

    @property
    def business(self):
        return self.identity.get("name") or "your business"

    @property
    def place(self):
        return self.identity.get("locality") or self.identity.get("city")

    @property
    def addressee(self):
        if self.customer is not None:
            return self.customer.get("identity", {}).get("name", "")
        owner = self.identity.get("owner_first_name")
        if owner and self.slug == "dentists" and self.business.startswith("Dr.") and not owner.startswith("Dr."):
            return f"Dr. {owner}"
        return owner or self.business

    @property
    def lang(self):
        if self.customer:
            return language(self.customer.get("identity", {}))
        history = self.merchant.get("conversation_history", [])
        explicit = self.identity.get("language_pref") or self.identity.get("preferred_language")
        latest = next((h.get("body", "") for h in reversed(history)
                       if h.get("from") == "merchant" and h.get("engagement") != "auto_reply"), "")
        turn_language = language({}, latest)
        if turn_language in {"hi", "mix"} and not explicit:
            return turn_language
        return language(self.identity)

    @property
    def payload(self):
        return self.trigger.get("payload", {})

    @property
    def metrics(self):
        return self.merchant.get("performance", {})

    @property
    def vertical(self):
        return VERTICALS.get(self.slug, DEFAULT_VERTICAL)

    def use(self, path, value):
        if value is not None and value != "" and value != []:
            item = {"path": path, "value": value}
            if item not in self.evidence:
                self.evidence.append(item)
        return value

    def active_offer(self, terms=(), priced=False):
        offers = [o for o in self.merchant.get("offers", [])
                  if o.get("status") == "active" and o.get("title")]
        if terms:
            offers = [o for o in offers if any(term in o["title"].lower() for term in terms)]
        if priced:
            offers = [o for o in offers if "₹" in o["title"] and "%" not in o["title"]]
        if not offers:
            return ""
        chosen = next((o for o in offers if "@" in o["title"] and "₹" in o["title"]), offers[0])
        return self.use("merchant.offers.active", chosen["title"])

    def stats(self, metric="views"):
        value = self.metrics.get(metric)
        if value is None:
            return ""
        self.use(f"merchant.performance.{metric}", value)
        window = self.use("merchant.performance.window_days", self.metrics.get("window_days"))
        amount = pct(value) if metric == "ctr" else number(value)
        noun = "click-through rate" if metric == "ctr" else label(metric)
        return f"{amount} {noun}" + (f" over {window} days" if window else "")


@dataclass(frozen=True)
class Copy:
    detail: str
    next_step: str = ""
    cta: str = "none"
    family: str = "insight"
    reason: str = ""
    slots: tuple = ()
    hold: str = ""


def binary(ctx, detail, task, family, reason):
    if ctx.lang in {"mix", "hi"}:
        end = f"I can {task}. Kar doon? Reply YES or STOP."
    else:
        end = f"Reply YES and I’ll {task}."
    return Copy(detail, end, "binary_yes_no", family, reason)


def digest_item(ctx):
    payload = ctx.payload
    supplied = payload.get("top_item") or payload.get("item")
    items = [x for x in ctx.category.get("digest", []) if x.get("title") and x.get("source")]
    reference = (payload.get("top_item_id") or payload.get("digest_item_id") or payload.get("alert_id")
                 or payload.get("item_id"))
    match = next((x for x in items if reference and x.get("id") == reference), None)
    if isinstance(supplied, dict):
        if match and supplied.get("id") in (None, reference):
            return {**match, **supplied}
        if supplied.get("title") and supplied.get("source"):
            return supplied
    if reference:
        return match
    kinds = {
        "regulation_change": {"compliance", "regulation"}, "cde_opportunity": {"cde", "training"},
        "category_trend_movement": {"trend"}, "category_seasonal": {"seasonal"},
        "supply_alert": {"alert", "supply"}, "research_digest": {"research"},
    }.get(ctx.kind, set())
    matching = [x for x in items if x.get("kind") in kinds]
    if not matching and ctx.kind == "research_digest":
        matching = [x for x in items if x.get("kind") not in {"compliance", "alert"}]
    return max(enumerate(matching), key=lambda pair: (
        str(pair[1].get("published_at") or pair[1].get("date") or ""), pair[0]
    ), default=(0, None))[1]


def editorial(ctx):
    p = ctx.payload
    item = digest_item(ctx)
    if not item and p.get("title") and p.get("source"):
        item = p
    if not item:
        return None
    title = ctx.use("digest.title", item["title"])
    source = ctx.use("digest.source", item["source"])
    summary = ctx.use("digest.summary", item.get("summary"))
    title = title.rstrip(".")
    if ctx.kind == "regulation_change":
        deadline = day(ctx.use("trigger.payload.deadline_iso", p.get("deadline_iso") or item.get("effective_date")))
        target = "prepare an equipment and SOP checklist" if ctx.slug == "dentists" and re.search(r"radiograph|iopa", title, re.I) else "summarize the required checks for your team"
        addition = f" Review by {deadline}." if deadline and str(p.get("deadline_iso")) not in title else ""
        return binary(ctx, f"{title} ({source}). {sentence(summary) if summary else ''}{addition}".strip(),
                      target, "digest", "Cites the supplied circular and turns the update into a review checklist.")
    if ctx.kind == "cde_opportunity":
        when = ctx.use("digest.date", item.get("date"))
        credits = ctx.use("digest.credits", p.get("credits", item.get("credits")))
        pieces = [f"{title} ({source})"]
        attendance = day(when)
        if clock(when) and len(when) > 10:
            attendance += f", {clock(when)}"
        if attendance:
            pieces.append(f"on {attendance}")
        if credits:
            pieces.append(f"for {credits} CDE credits")
        topic = " ".join(pieces) + "."
        terms = item.get("actionable")
        if terms:
            topic += " " + sentence(ctx.use("digest.actionable", terms))
        return binary(ctx, topic, "pull the session details into one note", "digest",
                      "The published date, credits and fee make the education opportunity concrete.")
    if ctx.kind == "research_digest":
        trial = ctx.use("digest.trial_n", item.get("trial_n"))
        anchor = f"{title} ({source})."
        if summary and len(summary) <= 230:
            anchor = (f"From {source}: " + (f"a {number(trial)}-patient trial. " if trial else "")
                      + sentence(summary))
        signals = ctx.merchant.get("signals", [])
        if item.get("patient_segment") in {"high_risk_adults", "high-risk adults"} and "high_risk_adult_cohort" in signals:
            ctx.use("merchant.signals", "high_risk_adult_cohort")
            anchor += " This is relevant to the high-risk adult cohort flagged at your clinic."
        elif ctx.place:
            anchor += f" I picked this for your {ctx.place} team."
        task = "summarize the paper for your team" if item.get("kind") == "research" else "pull out the practical takeaway"
        cta = "Summary bhej doon?" if ctx.lang in {"mix", "hi"} else "Want the short takeaway for your team?"
        return Copy(anchor, cta, "open_ended", "digest",
                    f"Uses the supplied citation and topic. Offers to {task}.")
    if ctx.kind == "supply_alert":
        batches = ctx.use("trigger.payload.affected_batches", p.get("affected_batches"))
        if batches:
            product = ctx.use("trigger.payload.molecule", p.get("molecule")) or title
            maker = ctx.use("trigger.payload.manufacturer", p.get("manufacturer"))
            detail = f"{source} lists {product} batches {', '.join(batches)}"
            if maker:
                detail += f" ({maker})"
            detail = sentence(detail)
        else:
            detail = f"{title} ({source})."
        return binary(ctx, detail, "turn the alert into a batch-check note", "digest",
                      "Quotes the supplied alert and batches for an inventory review.")
    return Copy(f"{title} ({source}).", family="digest",
                reason="Shares the supplied category update and citation.")


def planning(ctx):
    topic = ctx.use("trigger.payload.intent_topic", ctx.payload.get("intent_topic"))
    words = label(topic)
    if not words:
        return None
    if "thali" in words:
        offer = ctx.active_offer(("thali",), priced=True)
        base = f"Use your {offer} as the menu reference. " if offer else ""
        detail = f"Here’s a draft for the office thali package. {base}Offer a fixed menu with one drop-off for the whole team."
        step = "Bas minimum order size bata dein. I’ll put it in the quote." if ctx.lang != "en" else "What minimum order size can the kitchen commit to?"
        reason = "Moves straight into a quote outline and asks for the one operating input it needs."
    elif "kids yoga" in words:
        detail = "Here’s a kids’ summer yoga camp outline: an intro class with balance games and gentle stretches, followed by a parent handout. Keep ages, dates and the fee open for approval."
        step = "Camp ki start date kya rakhein?" if ctx.lang != "en" else "Which start date should I put on the draft?"
        reason = "Turns the requested yoga idea into a workable program draft without assuming dates or fees."
    else:
        detail = f"Here’s a starting outline for {words}: a brief description, what customers get, and a booking or enquiry line."
        step = "Launch date kya rakhein?" if ctx.lang != "en" else "Which launch date should go on the draft?"
        reason = "Advances the merchant’s stated plan with a concrete outline."
    return Copy(detail, step, "open_ended", "plan", reason)


def performance(ctx):
    p = ctx.payload
    metric = p.get("metric")
    deltas = ctx.metrics.get("delta_7d", {})
    upward = ctx.kind == "perf_spike"
    desired = (lambda v: v > 0) if upward else (lambda v: v < 0)
    if not metric:
        candidates = [key[:-4] for key, val in deltas.items()
                      if key.endswith("_pct") and isinstance(val, (int, float)) and desired(val)]
        metric = max(candidates, key=lambda name: abs(deltas[name + "_pct"]), default="calls")
    delta = p.get("delta_pct")
    window = p.get("window")
    if not isinstance(delta, (int, float)):
        delta = deltas.get(metric + "_pct")
        window = "7d"
    if p.get("placeholder") and not isinstance(delta, (int, float)):
        metric = "views"
    stats = ctx.stats(metric) or ctx.stats("views")
    metric_name = "click-through rate" if metric == "ctr" else label(metric)
    if isinstance(delta, (int, float)) and (not p.get("placeholder") or desired(delta)):
        ctx.use("trigger.payload.delta_pct" if p.get("delta_pct") is not None else f"merchant.performance.delta_7d.{metric}_pct", delta)
        direction = "up" if delta > 0 else "down" if delta < 0 else "flat"
        span = {"7d": "this week", "30d": "over 30 days", "1d": "today"}.get(window, f"over {window}" if window else "")
        detail = f"Your {metric_name} are {direction} {pct(delta)} {span}".strip() if metric != "ctr" else f"Your {metric_name} is {direction} {pct(delta)} {span}".strip()
        detail += f". The profile shows {stats}." if stats else "."
    else:
        if stats:
            detail = f"Your profile shows {stats}. This week’s snapshot is a starting point for the profile check."
        else:
            detail = "A short profile check can establish the current baseline."
    driver = p.get("likely_driver")
    if driver:
        detail += f" The {label(ctx.use('trigger.payload.likely_driver', driver))} is one possible driver."
    benchmark = ctx.category.get("peer_stats", {}).get("avg_ctr")
    ctr = ctx.metrics.get("ctr")
    if ctx.kind == "seasonal_perf_dip" and p.get("is_expected_seasonal"):
        detail += " The reporting notes flag this as a seasonal dip."
        if isinstance(benchmark, (int, float)) and isinstance(ctr, (int, float)) and ctr > benchmark:
            ctx.use("category.peer_stats.avg_ctr", benchmark)
            ctx.use("merchant.performance.ctr", ctr)
            detail += f" Your click-through rate is still {pct(ctr)} versus the category average of {pct(benchmark)}."
    verified = ctx.identity.get("verified")
    if not upward and verified is False and not p.get("is_expected_seasonal"):
        ctx.use("merchant.identity.verified", False)
        detail += " The profile is also unverified."
    task = "draft a follow-up for the same audience" if driver else (
        f"prepare {ctx.vertical[0]}" if upward or p.get("is_expected_seasonal") else f"run through {ctx.vertical[2]}"
    )
    return binary(ctx, detail, task, "profile",
                  "Uses the event delta when supplied and the current account snapshot for the follow-up.")


def curiosity(ctx):
    offer = ctx.active_offer(priced=True)
    stats = ctx.stats("calls") or ctx.stats()
    focus = {"dentists": "patient enquiries", "salons": "service enquiries",
             "restaurants": "what people order", "gyms": "class demand", "pharmacies": "OTC enquiries"}.get(ctx.slug, "customer enquiries")
    detail = f"Google shows {stats}" if stats else f"I’m putting together this week’s notes on {focus}"
    if ctx.place:
        detail += f" in {ctx.place}"
    detail = sentence(detail)
    if offer:
        detail += f" Your listing features {offer}."
    question = ctx.vertical[1]
    if ctx.lang != "en":
        subject = {"dentists": "Kaunsa treatment", "restaurants": "Kaunsi dish",
                   "gyms": "Kaunsi class", "pharmacies": "Kaunsa OTC item"}.get(ctx.slug, "Kaunsi service")
        question = f"Is week {subject[0].lower() + subject[1:]} sabse zyada pooch rahe hain?"
    return Copy(detail, question, "open_ended", "question",
                "Pairs a concrete listing snapshot with one question about demand the merchant sees firsthand.")


def event(ctx):
    p = ctx.payload
    if ctx.kind == "ipl_match_today" and p.get("match"):
        when = ctx.use("trigger.payload.match_time_iso", p.get("match_time_iso"))
        match = ctx.use("trigger.payload.match", p["match"])
        venue = ctx.use("trigger.payload.venue", p.get("venue"))
        time_note = f" at {clock(when)} on {day(when)}" if when and clock(when) else ""
        place = f" at {venue}" if venue else ""
        detail = f"{match}{time_note}{place}."
        draft = next((o["title"] for o in ctx.category.get("offer_catalog", [])
                      if "match-night" in o.get("title", "").lower()), "")
        if draft:
            ctx.use("category.offer_catalog.proposal", draft)
            detail += f" A draft for {ctx.business}: {draft}, for your approval."
        return binary(ctx, detail, "write the match-night listing copy", "event",
                      "Uses the fixture and venue, with a service-and-price proposal from the category catalog.")
    if ctx.kind == "festival_upcoming":
        name = ctx.use("trigger.payload.festival", p.get("festival") or p.get("event_name"))
        date_label = day(ctx.use("trigger.payload.date", p.get("date") or p.get("date_iso")))
        if not name:
            season = next((beat for beat in ctx.category.get("seasonal_beats", []) if re.search(r"festival|diwali|holi|eid|christmas|onam", beat.get("note", ""), re.I)), {})
            context = ctx.use("category.seasonal_beats.note", season.get("note"))
            if not context:
                return curiosity(ctx)
            name = "For your festival planning"
            detail = f"{name}, one seasonal note: {context.rstrip('.')}."
        else:
            detail = f"{name}{f' is on {date_label}' if date_label else ' is coming up'}."
        offer = ctx.active_offer(priced=True)
        if offer:
            detail += f" Your current {offer} is ready to feature once you pick the dates."
        elif ctx.place:
            detail += f" A short post for your {ctx.place} listing can lead with confirmed services and hours."
        return binary(ctx, detail, "draft one festival post from your listing", "event",
                      "Offers a specific seasonal draft while leaving dates and any offer changes to the merchant.")
    if ctx.kind == "category_seasonal" and p.get("trends"):
        parts = []
        for entry in p["trends"]:
            match = re.fullmatch(r"(.+?)_demand_([+-]\d+)", str(entry))
            if match:
                product, delta = match.groups()
                ctx.use("trigger.payload.trends", entry)
                parts.append(f"{label(product)} {delta}%")
        if parts:
            detail = "Summer demand in the category snapshot: " + ", ".join(parts) + "."
            if ctx.place:
                detail += f" Worth comparing with your {ctx.place} shelf mix."
            return binary(ctx, detail, "make a shelf-check list for your team", "event",
                          "Cuts the measured seasonal shifts into a practical inventory action.")
    name = p.get("headline") or p.get("event_name") or p.get("title")
    if ctx.kind == "weather_heatwave" and p.get("temperature_c", p.get("temp_c")) is not None:
        city = p.get("city") or ctx.identity.get("city")
        temp = ctx.use("trigger.payload.temperature_c", p.get("temperature_c", p.get("temp_c")))
        name = f"Heatwave alert{f' for {city}' if city else ''}: {number(temp)}°C"
    if name:
        ctx.use("trigger.payload.event", name)
        source = ctx.use("trigger.payload.source", p.get("source"))
        detail = sentence(name if not source else f"{name} ({source})")
        return binary(ctx, detail, f"draft {ctx.vertical[0]} for the update", "event",
                      "Uses the supplied local event and offers a scoped listing update.")
    return editorial(ctx)


def merchant_copy(ctx):
    p = ctx.payload
    kind = ctx.kind
    if kind in {"research_digest", "regulation_change", "cde_opportunity", "supply_alert", "category_seasonal"}:
        result = event(ctx) if kind == "category_seasonal" else editorial(ctx)
        if result:
            return result
    if kind in {"perf_dip", "perf_spike", "seasonal_perf_dip"}:
        return performance(ctx)
    if kind in {"ipl_match_today", "festival_upcoming", "weather_heatwave", "local_news_event", "local_event"}:
        result = event(ctx)
        if result:
            return result
    if kind == "active_planning_intent":
        result = planning(ctx)
        if result:
            return result
    if kind == "category_trend_movement":
        query = p.get("query") or p.get("keyword")
        delta = p.get("delta_yoy", p.get("delta_pct"))
        if query and isinstance(delta, (int, float)):
            ctx.use("trigger.payload.query", query)
            ctx.use("trigger.payload.delta", delta)
            change = "up" if delta > 0 else "down" if delta < 0 else "flat at"
            period = " year over year" if "delta_yoy" in p else ""
            return binary(ctx, f"Searches for “{query}” are {change} {pct(delta)}{period}.",
                          f"draft {ctx.vertical[0]} for that demand", "digest",
                          "Uses the supplied search trend and its measured movement.")
        result = editorial(ctx)
        if result:
            return result
    if kind == "competitor_opened":
        competitor = ctx.use("trigger.payload.competitor_name", p.get("competitor_name"))
        if competitor:
            distance = ctx.use("trigger.payload.distance_km", p.get("distance_km"))
            other = ctx.use("trigger.payload.their_offer", p.get("their_offer"))
            detail = f"{competitor} opened{f' {number(distance)} km away' if distance is not None else ' nearby'}."
            if other:
                detail += f" Their listing shows {other}."
            offer = ctx.active_offer(priced=True)
            if offer:
                detail += f" You already have {offer} on your listing."
        else:
            views = ctx.stats()
            detail = f"Your listing logged {views}. " if views else ""
            if ctx.place:
                detail += f"For the competition check in {ctx.place}, start with what customers see on your own listing."
            else:
                detail += "For the competition check, start with what customers see on your own listing."
        return binary(ctx, detail, f"prepare {ctx.vertical[2]}", "profile",
                      "Grounds the competitive check in supplied listing facts and focuses on changes the merchant controls.")
    if kind == "milestone_reached":
        current = ctx.use("trigger.payload.value_now", p.get("value_now"))
        target = ctx.use("trigger.payload.milestone_value", p.get("milestone_value"))
        if isinstance(current, (int, float)) and isinstance(target, (int, float)):
            what = "reviews" if p.get("metric") in {"review_count", "reviews"} else label(p.get("metric") or "profile interactions")
            detail = (f"You’re at {number(current)} {what}, just {number(target-current)} short of {number(target)}."
                      if current < target else f"You’ve reached {number(current)} {what}.")
            return binary(ctx, detail, "write a thank-you for your regulars", "profile",
                          "Uses the actual count and gives the milestone a concrete next step.")
        return binary(ctx, f"Your listing logged {ctx.stats() or 'recent activity'}.",
                      "prepare a short profile progress recap", "profile",
                      "Uses current views without assuming a milestone threshold.")
    if kind == "review_theme_emerged":
        theme = ctx.use("trigger.payload.theme", p.get("theme"))
        count = ctx.use("trigger.payload.occurrences_30d", p.get("occurrences_30d"))
        quote = ctx.use("trigger.payload.common_quote", p.get("common_quote"))
        if theme:
            topic = {"delivery_late": "late deliveries", "wait_time": "wait times"}.get(theme, label(theme))
            detail = (f"{number(count)} reviews in 30 days mention {topic}." if count is not None
                      else f"A review pattern has come up around {topic}.")
            if quote:
                detail += f" One customer wrote, “{quote}”."
            task = "draft a reply that sets a clear delivery expectation" if theme == "delivery_late" else "draft a clear reply for these reviews"
            return binary(ctx, detail, task, "profile",
                          "Links the recurring feedback to an actionable owner response.")
        themes = ctx.merchant.get("review_themes", [])
        if themes and isinstance(themes[0], dict) and themes[0].get("theme"):
            topic = ctx.use("merchant.review_themes", themes[0]["theme"])
            return binary(ctx, f"Your review notes flag {label(topic)}.", "draft a reply to that feedback",
                          "profile", "Uses the available merchant review theme.")
        return Copy(f"I’m doing a review check for {ctx.business}.",
                    "Which comment would you like help replying to?", "open_ended", "question",
                    "Asks for one review because the event lacks a theme or quote.")
    if kind in {"renewal_due", "winback_eligible"}:
        sub = ctx.merchant.get("subscription", {})
        days = ctx.use("subscription.days_remaining", p.get("days_remaining", sub.get("days_remaining")))
        plan = ctx.use("subscription.plan", p.get("plan", sub.get("plan"))) or "plan"
        expiry = ctx.use("subscription.days_since_expiry", p.get("days_since_expiry", sub.get("days_since_expiry")))
        amount = ctx.use("trigger.payload.renewal_amount", p.get("renewal_amount"))
        if sub.get("status") == "expired" or kind == "winback_eligible":
            detail = f"Your {plan} subscription expired" + (f" {expiry} days ago." if expiry else ".")
        elif days is not None:
            detail = f"Your {plan} subscription has {days} days left."
        else:
            detail = f"Here’s a {plan} subscription check for {ctx.business}."
        if amount is not None:
            detail += f" The renewal amount shown is ₹{number(amount)}."
        lapsed = ctx.use("trigger.payload.lapsed_customers_added_since_expiry", p.get("lapsed_customers_added_since_expiry"))
        stats = ctx.stats("calls")
        if lapsed is not None:
            detail += f" {number(lapsed)} customers entered the lapsed group since expiry."
        elif stats:
            detail += f" Your profile shows {stats}."
        return binary(ctx, detail, "put the account activity and renewal details in one note",
                      "account", "Combines subscription status with current account evidence.")
    if kind == "gbp_unverified":
        checks = ctx.use("trigger.payload.verification_path", p.get("verification_path"))
        method = f" The checklist lists {label(checks)}." if checks else ""
        activity = ctx.stats()
        detail = f"{ctx.business}’s Google listing is still unverified.{method}"
        if activity:
            detail += f" It already logged {activity}."
        return binary(ctx, detail, "prepare the verification steps", "profile",
                      "Uses the unverified status and account activity without promising visibility gains.")
    if kind == "dormant_with_vera":
        gap = ctx.use("trigger.payload.days_since_last_merchant_message", p.get("days_since_last_merchant_message"))
        detail = f"It’s been {gap} days since we last spoke." if gap else "A quick profile catch-up for your team."
        activity = ctx.stats("calls") or ctx.stats()
        if activity:
            detail += f" Your listing logged {activity}."
        return binary(ctx, detail, f"bring {ctx.vertical[2]} up to date", "profile",
                      "Reopens with fresh account activity and a small task the merchant can approve.")
    if kind == "curious_ask_due" or p.get("placeholder"):
        return curiosity(ctx)
    if p.get("summary") or p.get("headline") or p.get("title"):
        return event(ctx) or curiosity(ctx)
    return curiosity(ctx)


def slot_options(ctx):
    raw = ctx.payload.get("available_slots") or ctx.payload.get("next_session_options") or ctx.payload.get("slots") or []
    preferred = (ctx.customer or {}).get("preferences", {}).get("preferred_slots", "")
    options = []
    for slot in raw:
        iso = slot.get("iso") or slot.get("start_at") if isinstance(slot, dict) else slot
        at = instant(iso)
        if at is None or (ctx.now is not None and at < ctx.now):
            continue
        evening = 17 <= at.hour < 22
        morning = at.hour < 12
        rank = ((preferred == "weekday_evening" and at.weekday() < 5 and evening)
                or ("morning" in preferred and morning))
        options.append((rank, at, iso))
    chosen = sorted(set(options), key=lambda row: (not row[0], row[1]))[:2]
    for _, _, iso in chosen:
        ctx.use("trigger.payload.available_slots", iso)
    return tuple((iso, f"{day(iso)} at {clock(iso)}") for _, _, iso in chosen)


CUSTOMER_NOUNS = {
    "dentists": ("clinic visit", "clinic visit"),
    "salons": ("salon visit", "salon visit"),
    "restaurants": ("table booking", "table booking"),
    "gyms": ("session", "session"),
    "pharmacies": ("visit", "visit"),
}


def customer_copy(ctx):
    customer = ctx.customer or {}
    p = ctx.payload
    kind = ctx.kind
    prefs = customer.get("preferences", {})
    relation = customer.get("relationship", {})
    proxy = prefs.get("channel") == "whatsapp_via_son"
    lang = ctx.lang
    slots = ()
    hold = ""
    last = p.get("last_service_date") or relation.get("last_visit")
    last_day = day(last)
    visit = CUSTOMER_NOUNS.get(ctx.slug, ("visit", "visit"))[0]

    if kind == "recall_due":
        due = day(ctx.use("trigger.payload.due_date", p.get("due_date") or p.get("recall_due_date")))
        service = ctx.use("trigger.payload.service_due", p.get("service_due") or p.get("service"))
        if service == "6_month_cleaning":
            service = "six-month cleaning follow-up"
        else:
            service = label(service) or f"{visit} follow-up"
        if last_day:
            ctx.use("customer.relationship.last_visit" if "last_service_date" not in p else "trigger.payload.last_service_date", last)
        if lang == "hi":
            detail = f"Yeh aapke {service} ka reminder hai" + (f", {due} ke liye." if due else ".")
            if last_day:
                detail += f" Aapki pichhli visit {last_day} ko thi."
        else:
            detail = f"A reminder for your {service}" + (f", due {due}." if due else ".")
            if last_day:
                detail += f" Your last visit was on {last_day}."
        if not proxy and "cleaning" in service.lower():
            offer = ctx.active_offer(("cleaning",), priced=True)
            if offer and "deep" not in offer.lower():
                detail += f" The clinic lists {offer}."
        slots = slot_options(ctx)
        if not (due or p.get("service_due") or p.get("service") or slots):
            hold = "The recall trigger has no service, date or availability."
    elif kind == "appointment_tomorrow":
        info = p.get("appointment") if isinstance(p.get("appointment"), dict) else {}
        appointment = ctx.use("trigger.payload.appointment_at", p.get("appointment_at") or p.get("appointment_time_iso")
                              or p.get("booking_time_iso") or p.get("starts_at") or p.get("appointment_date")
                              or p.get("date") or info.get("starts_at") or info.get("iso"))
        when = day(appointment)
        if when:
            when += f" at {clock(appointment)}" if "T" in appointment else ""
            detail = (f"Aapka {visit} {when} ke liye booked hai." if lang == "hi" else
                      f"A reminder that your {visit} is booked for {when}.")
        else:
            detail = f"For {visit} details, our team can check the booking with you here."
            hold = "The trigger lacks a confirmed appointment date."
    elif kind == "chronic_refill_due":
        due = day(ctx.use("trigger.payload.stock_runs_out_iso", p.get("stock_runs_out_iso") or p.get("due_date")))
        detail = "Aapke regular refill ka reminder." if lang == "hi" else "A reminder to check your regular refill."
        if due and not proxy:
            detail += f" Your refill record estimates it’s due around {due}."
        if ctx.slug == "pharmacies" and prefs.get("preferred_slots") == "morning_delivery":
            ctx.use("customer.preferences.preferred_slots", "morning_delivery")
            detail += " We can check morning delivery availability with the pharmacist."
        if ctx.slug != "pharmacies":
            detail = "Our team can check the details of your last visit here."
            hold = "The refill trigger does not match this type of business."
        elif not (due or p.get("last_refill") or p.get("molecule_list")):
            hold = "The refill trigger lacks timing or a refill record."
    elif kind == "wedding_package_followup":
        trial = day(ctx.use("trigger.payload.trial_completed", p.get("trial_completed")))
        detail = f"Following up on your bridal trial{f' on {trial}' if trial else ''}."
        if p.get("next_step_window_open"):
            phase = label(ctx.use("trigger.payload.next_step_window_open", p["next_step_window_open"]))
            if "skin prep" in phase:
                detail += " We can talk through the skin-prep plan for your wedding."
        slots = slot_options(ctx)
    elif kind == "trial_followup":
        trial = day(ctx.use("trigger.payload.trial_date", p.get("trial_date")))
        detail = f"Thanks for coming in for your trial{f' on {trial}' if trial else ''}."
        slots = slot_options(ctx)
        if not (trial or slots):
            hold = "The trial follow-up lacks a trial date or any available slot."
    elif kind in {"customer_lapsed_soft", "customer_lapsed_hard", "unplanned_slot_open"}:
        if last_day and not proxy:
            ctx.use("customer.relationship.last_visit", last)
            detail = f"We last saw you on {last_day}." if lang != "hi" else f"Aapki pichhli visit {last_day} ko thi."
        else:
            detail = "Checking in after your last visit." if lang != "hi" else "Aapki pichhli visit ke baad ek chhota check-in."
        slots = slot_options(ctx)
        if kind == "unplanned_slot_open" and not slots:
            hold = "There are no available slots."
    elif kind == "recall_alert":
        detail = "We have an important pharmacy notice for you. Our pharmacist can check the details with you privately."
    else:
        detail = "Our team can help with your latest enquiry here."
        hold = "There is no customer-facing template for this trigger."

    reason = "Merchant-attributed " + label(kind) + " using supplied visit and timing details."
    if proxy:
        reason += " The shared channel gets a discreet reminder without medication names or order details."
    if slots:
        choices = " · ".join(f"{i + 1}) {slot[1]}" for i, slot in enumerate(slots))
        detail += f" Available: {choices}."
        if len(slots) > 1:
            step = "1 ya 2 reply karein aur hum slot check karenge." if lang != "en" else "Reply 1 or 2 to request that time."
            return Copy(detail, step, "multi_choice_slot", "booking", reason, slots, hold)
        step = "Yeh time chahiye toh YES reply karein." if lang != "en" else "Reply YES to request that time."
        return Copy(detail, step, "binary_yes_no", "booking", reason, slots, hold)
    steps = {
        "appointment_tomorrow": ("Reply YES to confirm.", "Confirm karne ke liye YES reply karein."),
        "chronic_refill_due": ("Reply YES if you’d like the pharmacy team to check your refill.",
                               "Pharmacy team se refill check karwana ho, toh YES reply karein."),
        "recall_alert": ("Reply YES for a private follow-up.", "Private follow-up ke liye YES reply karein."),
    }
    if hold:
        return Copy(detail, family="booking", reason=reason, hold=hold)
    en, hi = steps.get(kind, ("Reply YES if you’d like us to check a time for you.",
                             "Time check karwana ho, toh YES reply karein."))
    return Copy(detail, hi if lang != "en" else en, "binary_yes_no", "booking", reason, hold=hold)


APPROVED_TEMPLATES = {
    "vera_note_v1": "Hi {{1}}, a note from Vera.\n\n{{2}}",
    "vera_note_hi_v1": "Namaste {{1}}, Vera ki taraf se ek update.\n\n{{2}}",
    "merchant_update_v1": "Hi {{1}}, {{2}} here.\n\n{{3}}",
    "merchant_update_hi_v1": "Namaste {{1}}, {{2}} ki taraf se ek update.\n\n{{3}}",
}


def render_template(name, params):
    return re.sub(r"\{\{(\d+)\}\}", lambda m: params[int(m[1]) - 1], APPROVED_TEMPLATES[name])


def template_for(ctx, copy, outbound_as_customer):
    # Session messages and template messages share the same context-bearing text.
    content = "\n\n".join(part for part in (copy.detail, copy.next_step) if part)
    hindi = ctx.lang == "hi"
    if outbound_as_customer:
        proxy = (ctx.customer or {}).get("preferences", {}).get("channel") == "whatsapp_via_son"
        return ("merchant_update_hi_v1" if hindi else "merchant_update_v1",
                ["ji" if hindi and (proxy or not ctx.addressee) else ("there" if proxy else ctx.addressee or "there"), ctx.business, content])
    return ("vera_note_hi_v1" if hindi else "vera_note_v1", [ctx.addressee or "there", content])


def taboo_text(category, body):
    voice = category.get("voice", {})
    for phrase in voice.get("taboos", []) + voice.get("vocab_taboo", []):
        base = phrase.split(" (", 1)[0].strip()
        if base and re.search(r"(?<!\w)" + re.escape(base) + r"(?!\w)", body, re.I):
            return base
    return ""


def inspect_message(category, merchant, trigger, customer=None, *, now=None, freeform=False):
    """Compose and return the evidence and outbound gates used by the API and replay UI."""
    ctx = Context(category, merchant, trigger, customer, now)
    as_customer = customer_mode(trigger, customer)
    restriction = consent_block(trigger, merchant, customer)
    if as_customer and restriction and (not customer or "do not match" in restriction):
        ctx.customer = None
    ctx.use("category.voice.tone", category.get("voice", {}).get("tone"))
    ctx.use("merchant.identity.name", ctx.business)
    ctx.use("trigger.kind", ctx.kind)
    if as_customer:
        if ctx.customer and not restriction:
            ctx.use("customer.consent.scope", ctx.customer.get("consent", {}).get("scope"))
        copy = customer_copy(ctx)
    else:
        copy = merchant_copy(ctx)
    name, params = template_for(ctx, copy, as_customer)
    body = render_template(name, params)
    if freeform or (not as_customer and merchant.get("conversation_history")):
        if freeform:
            body = params[-1]
        elif as_customer is False:
            body = f"{ctx.addressee},\n\n{params[-1]}" if ctx.addressee else params[-1]
    guard = taboo_text(category, body)
    if guard:
        detail = ("Our team has an update about your visit and can share the details privately." if as_customer
                  else "There’s an update for your business. I can pull out the details for your review.")
        copy = Copy(detail, reason="Reserved the source wording for review.", hold="Source wording needs a category voice review.")
        name, params = template_for(ctx, copy, as_customer)
        body = params[-1] if freeform else render_template(name, params)
    restriction = " ".join(dict.fromkeys(reason for reason in (restriction, copy.hold) if reason))
    rationale = copy.reason or "Uses the available context for a focused update."
    if restriction:
        rationale += f" Draft only. {restriction}"
    message = {
        "body": body,
        "cta": copy.cta,
        "send_as": "merchant_on_behalf" if as_customer else "vera",
        "suppression_key": trigger.get("suppression_key") or f"{ctx.kind}:{trigger.get('id', 'update')}",
        "rationale": rationale,
    }
    return {
        "message": message, "evidence": ctx.evidence, "template_name": name, "template_params": params,
        "hold": restriction, "family": copy.family, "slots": copy.slots, "language": ctx.lang,
    }


def compose(category: dict, merchant: dict, trigger: dict, customer: dict | None = None) -> dict:
    """Return a deterministic draft in the five-field challenge format."""
    return inspect_message(category, merchant, trigger, customer)["message"]
