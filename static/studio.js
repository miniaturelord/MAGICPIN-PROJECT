"use strict";

const byId = (id) => document.getElementById(id);
const select = byId("case-select");
const chat = byId("chat-body");
const input = byId("reply-input");
const submit = byId("send");
const state = { cases: [], selected: "", variant: "base", replies: [], result: null, tab: "evidence" };
let requestId = 0;
let pending = false;

function node(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text != null) element.textContent = text;
  return element;
}

function activeCase() {
  return state.cases.find((item) => item.id === state.selected);
}

function addBubble(role, body, isUser = false) {
  const bubble = node("div", "bubble" + (isUser ? " outbound-user" : ""));
  bubble.append(node("div", "bubble-role", role), node("div", "bubble-text", body));
  chat.append(bubble);
}

function transcript(data) {
  const item = activeCase();
  chat.replaceChildren(node("div", "chat-date", "Simulation · 26 Apr 2026"));
  addBubble(data.queued ? (data.message.send_as === "vera" ? "Vera" : item.merchant) : "Draft preview", data.message.body);
  for (const turn of data.turns) {
    addBubble(item.recipient === "customer" ? "Customer" : "Merchant", turn.input, true);
    if (turn.result.action === "send") {
      addBubble(data.message.send_as === "vera" ? "Vera" : item.merchant, turn.result.body);
    } else {
      const title = turn.result.action === "end" ? "Conversation ended" : "Waiting";
      chat.append(node("div", "chat-event", title + " · " + turn.result.rationale));
    }
  }
  if (!data.queued) chat.append(node("div", "chat-event", data.hold || "No outbound action this tick."));
  if (data.turns.length) chat.scrollTop = chat.scrollHeight;
}

function suggestions() {
  const item = activeCase();
  const data = state.result;
  const quick = byId("quick-replies");
  quick.replaceChildren();
  const ended = !data || !data.queued || data.turns.at(-1)?.result.action === "end" || state.replies.length >= 8;
  input.disabled = ended;
  submit.disabled = ended || pending;
  input.placeholder = ended ? "Choose another case or reset" : "Type a simulated reply…";
  if (ended || state.replies.length) return;
  let entries = [
    ["Accept", "Yes, please go ahead."],
    ["Canned reply", "Thank you for contacting us! Our team will respond shortly."],
    ["Opt out", "Stop messaging me."]
  ];
  if (item.recipient === "customer" && data.message.cta === "multi_choice_slot") {
    entries = [["Request slot 1", "1"], ["Request slot 2", "2"], ["Opt out", "Stop messaging me."]];
  }
  if (item.id === "RESEARCH") entries.unshift(["Ask for source + draft", "Yes, please send the source and draft a patient WhatsApp." ]);
  for (const [label, message] of entries) {
    const button = node("button", "chip", label);
    button.type = "button";
    button.addEventListener("click", () => addReply(message));
    quick.append(button);
  }
}

function renderDetails() {
  const data = state.result;
  const details = byId("details");
  details.replaceChildren();
  if (!data) return;
  if (state.tab === "output") {
    const payload = { ...data.message, decision: data.queued ? "send" : "hold", template_name: data.template_name };
    if (data.artifact) payload.replay_artifact = data.artifact;
    const output = JSON.stringify(payload, null, 2);
    const toolbar = node("div", "copy-line");
    const copy = node("button", "quiet-button", "Copy JSON");
    copy.type = "button";
    copy.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(output);
        copy.textContent = "Copied";
      } catch {
        byId("status").textContent = "Clipboard is unavailable in this browser.";
      }
    });
    toolbar.append(copy);
    details.append(toolbar, node("pre", "json", output));
    return;
  }
  for (const item of data.evidence) {
    const row = node("div", "evidence-item");
    const value = Array.isArray(item.value) ? item.value.join(", ") : String(item.value);
    row.append(node("div", "evidence-key", item.path), node("div", "evidence-value", value));
    details.append(row);
  }
}

function render() {
  const item = activeCase();
  const data = state.result;
  if (!data) return;
  byId("active-title").textContent = data.recipient_name;
  byId("active-subtitle").textContent = [item.category, data.location].filter(Boolean).join(" · ");
  byId("chat-icon").textContent = item.category.slice(0, 1);
  byId("trigger-label").textContent = data.kind.replaceAll("_", " ") + " · " + (data.language === "mix" ? "Hinglish" : data.language === "hi" ? "Hindi" : "English");
  const card = byId("decision");
  card.classList.toggle("held", !data.queued);
  card.replaceChildren(
    node("h3", "", data.queued ? (data.template_name ? "Send with template" : "Send in open session") : "Held for review"),
    node("p", "", data.queued ? data.message.rationale : data.hold || "The scheduler returned no outbound action.")
  );
  byId("update").hidden = !item.has_update;
  for (const toggle of document.querySelectorAll("[data-variant]")) {
    toggle.setAttribute("aria-pressed", String(toggle.dataset.variant === state.variant));
  }
  const changes = byId("changes");
  changes.replaceChildren(...data.changes.map((line) => node("p", "", line)));
  transcript(data);
  suggestions();
  renderDetails();
}

async function run() {
  const id = ++requestId;
  pending = true;
  submit.disabled = true;
  byId("status").textContent = "";
  try {
    const response = await fetch("/demo/cases/" + encodeURIComponent(state.selected), {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ variant: state.variant, replies: state.replies })
    });
    if (!response.ok) throw Error("Replay request failed.");
    const data = await response.json();
    if (id !== requestId) return;
    state.result = data;
    pending = false;
    render();
  } catch {
    if (id !== requestId) return;
    pending = false;
    suggestions();
    byId("status").textContent = "The replay could not load. Use Reset to retry.";
  }
}

function choose(id, variant = "base") {
  state.selected = id;
  state.variant = variant;
  state.replies = [];
  state.result = null;
  input.value = "";
  select.value = id;
  for (const button of byId("featured-cases").children) {
    button.setAttribute("aria-pressed", String(button.dataset.id === id));
  }
  byId("active-title").textContent = "Loading replay";
  byId("active-subtitle").textContent = "";
  byId("details").replaceChildren();
  byId("decision").replaceChildren();
  byId("update").hidden = true;
  chat.replaceChildren();
  suggestions();
  run();
}

function addReply(text) {
  if (pending || submit.disabled || state.replies.length >= 8 || !text.trim()) return;
  state.replies.push(text.trim());
  input.value = "";
  run();
}

byId("reply-form").addEventListener("submit", (event) => {
  event.preventDefault();
  addReply(input.value);
});
byId("reset").addEventListener("click", () => choose(state.selected, state.variant));
select.addEventListener("change", () => choose(select.value));
byId("variant-buttons").addEventListener("click", (event) => {
  const variant = event.target.dataset.variant;
  if (variant && variant !== state.variant) choose(state.selected, variant);
});
const tabs = [...document.querySelectorAll("[data-tab]")];
function activateTab(tab) {
  state.tab = tab.dataset.tab;
  for (const button of tabs) {
    button.setAttribute("aria-selected", String(button === tab));
    button.tabIndex = button === tab ? 0 : -1;
  }
  byId("details").setAttribute("aria-labelledby", tab.id);
  renderDetails();
}
for (const tab of tabs) {
  tab.addEventListener("click", () => activateTab(tab));
  tab.addEventListener("keydown", (event) => {
    if (event.key !== "ArrowLeft" && event.key !== "ArrowRight") return;
    event.preventDefault();
    const other = tabs.find((button) => button !== tab);
    activateTab(other);
    other.focus();
  });
}
activateTab(tabs[0]);

async function load() {
  try {
    const response = await fetch("/demo/cases");
    if (!response.ok) throw Error("Case index request failed.");
    const data = await response.json();
    state.cases = data.cases;
    byId("count-merchant").textContent = data.counts.merchant;
    byId("count-trigger").textContent = data.counts.trigger;
    byId("count-canonical").textContent = data.canonical;
    select.replaceChildren();
    for (const item of data.cases) {
      const option = node("option", "", item.id === "RESEARCH" ? item.title : item.id + " · " + item.title);
      option.value = item.id;
      select.append(option);
      if (!item.featured) continue;
      const button = node("button", "case");
      button.type = "button";
      button.dataset.id = item.id;
      const kicker = node("div", "case-kicker");
      kicker.append(node("span", "case-token", item.category[0]), node("span", "", item.category));
      button.append(kicker, node("span", "case-name", item.title));
      button.addEventListener("click", () => choose(item.id));
      byId("featured-cases").append(button);
    }
    choose("RESEARCH");
  } catch {
    byId("status").textContent = "The dataset could not load. Reload the page to retry.";
  }
}

load();
