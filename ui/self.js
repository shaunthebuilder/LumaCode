"use strict";
// The LumaCode Self-Improvement page and its row in the sidebar. Loaded before app.js and uses its helpers.

const si = {
  pulse: null,         // the last `self` part of the pulse
  ui: null,            // the interface version this page was loaded with
  data: null, error: "", asked: 0,
  fields: {},          // what's typed, by field, so a redraw can't lose it
  open: new Set(),     // what's unfolded: lists, pictures, lessons
  lessons: {}, sizes: {}, urls: [], drawn: 0,
  plan: null,          // the shape of the plan on the strip now on screen, [[left, width], ...] in percent
  held: null,          // the focused control while its request runs (a disabled button drops the focus)
};
const SELF_ICON = '<svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true"><path d="M13 8a5 5 0 1 1-1.6-3.7M13 2.5v3h-3" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/></svg>';
const SELF_SOURCE = { signals: "from real use", web: "from the web", you: "your idea", review: "from the December review", model: "its own idea" };

// ---- sidebar, pulse, reload -------------------------------------------------
const selfCount = () => { const q = si.pulse?.questions; return Array.isArray(q) ? q.length : q || 0; };
const selfChatOpen = () => !!state.current && (state.current.self || state.sessions.some((s) => s.self && s.id === state.current.id));

function selfSide() {
  if (!si.pulse) return [];
  const b = setBtn("", "side-link self-link", () => { showPanel("self"); $("sidebar").classList.remove("open"); });
  const n = selfCount(), working = si.pulse.state === "working";
  b.innerHTML = SELF_ICON; b.dataset.dir = "self";
  b.append(el("span", "", "Self-Improvement"));
  const any = si.pulse.mode === "anytime";
  if (any && !working) b.append(el("span", "self-mode", "Any time"));  // the dot says it when it works, and both don't fit
  if (working) { const d = el("span", "dot self-dot"); d.title = "Working"; b.append(d); }
  if (n) b.append(el("span", "badge", String(n)));
  b.setAttribute("aria-label", "Self-Improvement" + (any ? ", any time" : "") + (working ? ", working" : "") + (n ? `, ${n} question${n === 1 ? "" : "s"} for you` : ""));
  if (state.panel === "self") b.setAttribute("aria-current", "page");
  const chats = state.sessions.filter((s) => s.self).sort(byNewest);
  if (!chats.length || (state.panel !== "self" && !selfChatOpen())) return [b];
  const g = el("section", "project"), all = si.open.has("chats");
  g.setAttribute("aria-label", "Self-Improvement chats");
  g.append(...(all ? chats : chats.slice(0, 3)).map(sessionRow));
  if (chats.length > 3) {
    const more = setBtn(all ? "Show less" : `Show ${chats.length - 3} more`, "more-link", () => { selfFlip("chats"); renderSidebar(); });
    more.dataset.dir = "self-more"; g.append(more);
  }
  return [b, g];
}

function selfPulse(p) {
  if (p.self) {
    const changed = JSON.stringify(p.self) !== JSON.stringify(si.pulse);
    si.pulse = p.self;
    si.ui ??= p.self.ui;
    if (changed && state.panel === "self") selfLoad();
    const back = sessionStorage.getItem("luma-back");
    sessionStorage.removeItem("luma-back");
    if (back?.startsWith("#")) showPanel(back.slice(1));
    else if (back) openSession(back).catch(() => {});
  }
  if (si.pulse && si.pulse.ui !== si.ui && selfSafe()) {
    sessionStorage.setItem("luma-back", state.panel ? "#" + state.panel : state.current?.id || "");
    location.reload();  // the token is in sessionStorage, which outlives a reload
  }
}
function selfSafe() {
  const a = document.activeElement, typed = [$("input"), $("h-input"), ...$("panel").querySelectorAll("textarea, input:not([type=checkbox], [type=radio])")];
  if (a?.matches("input, textarea")) typed.push(a);  // an email draft in a chat
  return !typed.some((f) => f.value.trim()) && !Object.values(si.fields).some((v) => v.trim()) && !att.pending.length
    && !document.querySelector("dialog[open]") && !state.running && !runLive() && !(state.current && sessionStatus(state.current) === "running");
}

// ---- the page: loading, redrawing -------------------------------------------
function selfPanel(name) {
  $("panel").setAttribute("aria-live", name === "self" ? "off" : "polite");  // or each redraw would be read out whole
  selfFree();
  if (name !== "self") return;
  $("panel").replaceChildren();
  selfDraw(); $("panel").scrollTop = 0;
  selfLoad();
}
function selfFree() { si.drawn++; si.urls.splice(0).forEach((u) => URL.revokeObjectURL(u)); }
async function selfLoad() {
  const mine = ++si.asked;
  let data = si.data, error = "";
  try { data = await api("GET", "/self"); } catch (e) { error = String(e.message || e); }
  if (mine !== si.asked) return;
  si.data = data; si.error = error;
  selfDraw();
}
const selfFlip = (k) => { if (!si.open.delete(k)) si.open.add(k); };
const selfKey = (e) => `${e.closest("[data-id]")?.dataset.id || ""}|${e.dataset.k || e.getAttribute("aria-label") || e.textContent}`;

function selfDraw() {
  if (state.panel !== "self") return;
  const p = $("panel"), at = p.scrollTop, a = document.activeElement, had = p.contains(a);
  const key = had ? selfKey(a) : a === document.body ? si.held : null, sel = had && a.matches("input") ? [a.selectionStart, a.selectionEnd] : null;
  selfFree();
  const strip = p.querySelector(".self-strip")?.getBoundingClientRect();
  si.plan = strip ? [...p.querySelectorAll(".self-plan")].map((e) => { const r = e.getBoundingClientRect(); return [(r.left - strip.left) / strip.width * 100, r.width / strip.width * 100]; }) : null;
  const d = si.data;
  for (const k of Object.keys(si.fields)) if (d && k !== "idea" && !d.questions.some((q) => "note:" + q.id === k)) delete si.fields[k];
  p.replaceChildren(selfHead(d), ...(si.error ? [selfFailed()] : d ? [] : [el("p", "muted", "Loading…")]),
    ...(d ? [selfGates(d), selfNow(d), selfReport(d), selfQuestions(d), selfChanges(d), selfIdeas(d), selfAreas(d), selfNights(d), selfDropped(d)].filter(Boolean) : []));
  if (key) {
    const f = [...p.querySelectorAll("button, input, summary, a")].find((e) => selfKey(e) === key) || p.querySelector("h2");
    f.focus({ preventScroll: true });
    if (sel && f.matches("input")) f.setSelectionRange(...sel);
  }
  p.scrollTop = at;
}
// Sends one change, then draws what the server says now. What went wrong shows in the card.
async function selfDo(card, path, body, done) {
  const b = document.activeElement;
  si.held = card.contains(b) ? selfKey(b) : null;
  await saving(card, async () => { await api("POST", path, body); done?.(); await selfLoad(); });
  if (b?.isConnected && document.activeElement === document.body) b.focus({ preventScroll: true });
  si.held = null;
}

// ---- pieces -----------------------------------------------------------------
const selfDate = (t) => new Date(t * 1000).toLocaleDateString("en-GB", { day: "numeric", month: "short" });
const selfClock = (t) => {
  const d = new Date(t * 1000), h = d.getHours();
  return `${h % 12 || 12}:${String(d.getMinutes()).padStart(2, "0")} ${h < 12 ? "am" : "pm"}`;
};
const selfDaysAgo = (d, from = new Date()) => Math.round((new Date(from).setHours(0, 0, 0, 0) - new Date(d).setHours(0, 0, 0, 0)) / 864e5);
const selfDay = (t) => {
  const d = new Date(t * 1000);
  return ["Today", "Yesterday"][selfDaysAgo(d)] || d.toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "long" }).replace(",", "");
};
// When a run was, as one would say it. One that started between 6 pm and 5 am belongs to that night.
function selfWhen(t) {
  const d = new Date(t * 1000), now = new Date(), h = d.getHours(), night = h >= 18 || h < 5;
  if (night && h < 5) d.setDate(d.getDate() - 1);
  if (night && now.getHours() < 5) now.setDate(now.getDate() - 1);
  const ago = selfDaysAgo(d, now);
  if (ago <= 0) return night ? "tonight" : h < 12 ? "this morning" : "this afternoon";
  if (ago === 1) return night ? "last night" : "yesterday";
  return "on " + (ago < 7 ? d.toLocaleDateString("en-GB", { weekday: "long" }) + (night ? " night" : "") : d.toLocaleDateString("en-GB", { day: "numeric", month: "long" }));
}
const selfMany = (n, one, many = one + "s") => `${n} ${n === 1 ? one : many}`;
const selfMinutes = (m) => { m = Math.round(m); const h = Math.floor(m / 60); return [h && `${h} h`, (m % 60 || !h) && `${m % 60} min`].filter(Boolean).join(" "); };
const selfMode = (x) => x?.mode || (x?.on ? "nights" : "off");  // a server from before the modes only says on or off
const selfArea = (id) => si.data.areas.find((a) => a.id === id)?.name || id;
const selfChat = (id) => setBtn("Open chat", "btn quiet", () => openSession(id).catch((e) => toast(`Could not open the chat: ${e.message}`, "error")));
function selfUnfold(label, key) {
  const b = setBtn(label, "btn quiet self-unfold", () => { selfFlip(key); selfDraw(); });
  b.setAttribute("aria-expanded", String(si.open.has(key)));
  return b;
}
function selfBox(cls, ...kids) { const b = el("div", cls); b.append(...kids.filter(Boolean)); return b; }
function selfSection(title, ...kids) {
  const s = el("section", "self-section");
  s.append(el("h3", "", title), ...kids);
  return s;
}
function selfTitle(it) { const t = el("span", "name", it.title); t.id = "self-t-" + it.id; return t; }
// One choice out of a few: Tab goes to the chosen one, the arrow keys move and choose.
function selfSeg(label, k, items, cur, run) {
  const g = el("div", "seg self-seg"), at = items.findIndex(([v]) => v === cur);
  g.setAttribute("role", "radiogroup"); g.setAttribute("aria-label", label);
  const pick = (i) => { g.children[i].focus(); if (i !== at) run(items[i][0]); };
  items.forEach(([v, text], i) => {
    const b = setBtn(text, "", () => pick(i));
    b.setAttribute("role", "radio"); b.setAttribute("aria-checked", String(i === at));
    b.tabIndex = i === Math.max(at, 0) ? 0 : -1; b.dataset.k = `${k}:${v}`; b.disabled = !si.data;
    b.addEventListener("keydown", (e) => {
      const step = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
      if (step) { e.preventDefault(); pick((i + step + items.length) % items.length); }
    });
    g.append(b);
  });
  return g;
}
// Many rows have the same buttons, so each button is described by its row's title.
function selfCard(cls, it, ...kids) {
  const c = selfBox(cls, ...kids, el("span", "error-text")); c.dataset.id = it.id;
  c.querySelectorAll("button").forEach((b) => b.setAttribute("aria-describedby", "self-t-" + it.id));
  return c;
}
function selfMore(key, items, n, draw) {
  const all = si.open.has(key), out = (all ? items : items.slice(0, n)).map(draw);
  if (items.length > n) {
    const b = setBtn(all ? "Show less" : `Show ${items.length - n} more`, "more-link", () => { selfFlip(key); selfDraw(); });
    b.dataset.k = "more:" + key; out.push(b);
  }
  return out;
}
function selfField(input, key) {
  input.dataset.k = key; input.value = si.fields[key] || "";
  input.addEventListener("input", () => { si.fields[key] = input.value; });
}

function selfShots(shots) {
  const box = el("div", "self-shots"), mine = si.drawn;
  for (const s of shots) {
    const f = el("figure"), b = setBtn("", "shot"), i = el("img");
    i.alt = s.label; b.setAttribute("aria-label", "Enlarge: " + s.label);
    i.style.aspectRatio = si.sizes[s.name] || "3 / 2";  // holds its place, so nothing jumps under the pointer
    i.addEventListener("load", () => { i.style.aspectRatio = si.sizes[s.name] = `${i.naturalWidth} / ${i.naturalHeight}`; });
    b.addEventListener("click", () => { if (i.src) selfZoom(i.src, s.label); });
    b.append(i); f.append(b, el("figcaption", "muted", s.label)); box.append(f);
    fetch("/self/shots/" + encodeURIComponent(s.name), { headers: { "X-Luma-Token": TOKEN } })
      .then((r) => { if (!r.ok) throw new Error(); return r.blob(); })
      .then((blob) => { if (mine === si.drawn) si.urls.push(i.src = URL.createObjectURL(blob)); })
      .catch(() => b.replaceWith(el("p", "muted", "This picture couldn't be loaded.")));
  }
  return box;
}
function selfZoom(src, label) {
  const d = el("dialog", "pv-zoom"), i = el("img"), row = el("div", "dialog-actions");
  i.src = src; i.alt = label; d.setAttribute("aria-label", label);
  row.append(el("span", "muted", label), setBtn("Close", "btn", () => d.close()));
  d.append(i, row); d.addEventListener("close", () => d.remove());
  document.body.append(d); d.showModal();
}

// ---- sections, top to bottom ------------------------------------------------
const SELF_MODES = [["off", "Off"], ["nights", "Nights"], ["anytime", "Any time"]];
function selfHead(d) {
  const h = el("h2", "", "Self-Improvement"); h.tabIndex = -1;
  const box = selfBox("self-head", h, selfSeg("When it works", "mode", SELF_MODES, selfMode(d || si.pulse), (mode) => selfDo(box, "/self", { mode })),
    d && el("p", "self-line", d.state === "working" && d.now?.title ? "Working. It steps aside as soon as you touch the Mac." : d.line), el("span", "error-text"));
  return box;
}
function selfFailed() {
  const p = el("p", "error-text", `Could not load this page: ${si.error} `);
  p.append(setBtn("Try again", "btn", selfLoad));
  return p;
}
function selfGates(d) {
  const g = d.gates, list = el("ul", "self-gates"), usual = EFFORT_INFO[d.effort_default]?.[0] || d.effort_default;
  if (g && selfMode(d) !== "off") {
    for (const [met, text, cls] of [[g.power, g.power ? "Plugged in" : "Not plugged in", "wait"], [g.awake, g.awake ? "Mac kept awake while the lid is open" : "Mac can sleep", ""],
      ...(g.busy ? [[false, "Your own task is running", "wait"]] : [])]) {
      const li = el("li", met ? "met" : cls);
      li.innerHTML = `<svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">${met ? '<path d="M3 8.5l3.2 3.2L13 5"/>' : '<circle cx="8" cy="8" r="5"/>'}</svg>`;
      li.append(text); list.append(li);
    }
  }
  const seg = selfSeg("Effort", "effort", [["xhigh", "Extra high"], ["default", usual ? `Default (${usual})` : "Default"]], d.effort, (effort) => selfDo(box, "/self", { effort }));
  seg.title = "How hard the model thinks while it improves LumaCode. The before and after tests always run at your default.";
  const box = selfBox("self-set", list.children.length && list, selfBox("self-effort", el("span", "muted", "Effort"), seg), el("span", "error-text"));
  return box;
}
function selfNow(d) {
  const n = d.now;
  if (d.state !== "working" || !n?.title) return null;
  const steps = n.steps > 1, bar = el("div", "self-steps");
  bar.setAttribute("aria-hidden", "true");
  ["Read", "Build", "Test", "Compare", "Decide"].forEach((s, i) => bar.append(el("span", i + 1 < n.step ? "done" : i + 1 === n.step ? "at" : "", s)));
  return selfBox("self-now", el("p", "name", n.title), el("p", steps ? "sr-only" : "muted", steps ? `${n.stage}, step ${n.step} of ${n.steps}` : n.stage), steps && bar,
    selfBox("self-acts", n.since && el("span", "muted", `Started ${selfClock(n.since)}`), n.chat && selfChat(n.chat)));
}
function selfLead(d) {
  const r = d.run, last = r || [...d.nights].sort((a, b) => b.started - a.started)[0], out = [];
  if (!last) {
    out.push("It hasn't worked yet.", { off: "Choose Nights or Any time, and it starts by itself.", nights: "Tell it below what bothers you most, and look again in the morning." }[selfMode(d)]
      || "Tell it below what bothers you most, and it starts while you're away.");
  } else {
    const when = r ? `Since ${selfClock(r.started)}, ` : "", then = r ? "" : " " + selfWhen(last.started);
    out.push(last.landed ? `${when}${selfMany(last.landed, "change")} went live${then}.` : r ? `${when}nothing has gone live yet.` : `Nothing went live${then}.`);
    if (!last.landed && last.tried) out.push(last.tried === 1 ? "1 idea was tried." : `${last.tried} ideas were tried.`);
  }
  const n = d.questions.length;
  if (n) out.push(n === 1 ? "1 question is waiting for you." : `${n} questions are waiting for you.`);
  return el("p", "self-lead", out.join(" "));
}
// The next time a clock time like "05:00" comes round.
function selfNext(clock, now) {
  const d = new Date(now * 1000), [h, m] = clock.split(":").map(Number);
  d.setHours(h, m, 0, 0);
  if (d / 1000 <= now) d.setDate(d.getDate() + 1);
  return d / 1000;
}
// One line of time: the record left of now, the plan right of it. It reaches to the end of the next night in every mode, so the scale stays put.
function selfReport(d) {
  const H = 3600, now = Date.now() / 1000, old = now - 20 * H, log = (d.log || []).filter((x) => x.t >= old), worked = (d.worked || []).filter(([, e]) => !e || e > old);
  const from = Math.max(old, Math.min(now - 8 * H, ...[...log.map((x) => x.t), ...worked.map(([s]) => s)].map((t) => t - H)));
  const to = Math.min(now + 24 * H, Math.max(now + 4 * H, selfNext(d.window?.to || "05:00", now) + H / 2));
  const pct = (t) => Math.min(100, Math.max(0, (t - from) / (to - from) * 100)), plan = (d.plan || []).filter(([s, e]) => e > now && s < to), idle = d.gates?.power === false;
  const box = selfBox("self-report", selfLead(d));
  if (!log.length && !plan.length) return box;
  const count = (k) => log.filter((x) => x.kind === k).length, asked = count("asked");
  const key = [["live", count("live"), "went live"], ["asked", asked, asked === 1 ? "needs your answer" : "need your answer"], ["dropped", count("dropped"), "not kept"]].filter(([, n]) => n).map(([k, n, t]) => [k, `${n} ${t}`]);
  box.append(selfStrip({ now, from, to, pct, log, plan, worked, idle }, key.map(([, t]) => t)));
  if (plan.length) key.push(idle ? ["may idle", "May work once plugged in"] : ["may", "May work"]);
  const ul = el("ul", "self-key");
  for (const [k, text] of key) { const li = el("li"); li.append(el("i", k), text); ul.append(li); }
  box.append(ul);
  return box;
}
function selfStrip({ now, from, to, pct, log, plan, worked, idle }, counts) {
  const s = el("div", "self-strip"), put = (cls, left, width) => { const e = el("span", cls); e.style.left = left + "%"; if (width !== undefined) e.style.width = width + "%"; s.append(e); return e; };
  const want = plan.map(([a, b]) => [pct(Math.max(a, now)), pct(b) - pct(Math.max(a, now))]), had = si.plan || want;
  // The plan is drawn as it was, and takes its new shape on the next frame.
  const bands = Array.from({ length: Math.max(want.length, had.length) }, (_, i) => put("self-plan" + (idle ? " idle" : ""), ...(had[i] || [want[i][0], 0])));
  if (si.plan) requestAnimationFrame(() => bands.forEach((b, i) => {
    const [left, width] = want[i] || [had[i][0], 0];
    b.getBoundingClientRect(); b.style.left = left + "%"; b.style.width = width + "%";
    if (!want[i]) setTimeout(() => b.remove(), 360);
  }));
  for (const x of log) put("self-tick " + x.kind, pct(Math.min(x.t, now)));
  for (const [a, b] of worked) put("self-worked", pct(a), pct(Math.min(b || now, now)) - pct(a));
  put("self-nowline", pct(now)).append(el("span", "", "now"));
  const c = new Date(from * 1000); c.setHours(0, 0, 0, 0);
  for (; c / 1000 < to; c.setHours(c.getHours() + 6)) {
    const at = pct(c / 1000), h = c.getHours();
    if (at > 4 && at < 96) put("self-clock" + (h % 12 || at < 8 || at > 92 ? " extra" : ""), at).textContent = { 0: "midnight", 6: "6 am", 12: "noon", 18: "6 pm" }[h];
  }
  const span = ([a, b]) => `from ${a <= now && b > now ? "now" : selfClock(a)}${b >= to ? " on" : " to " + selfClock(b)}`;
  s.setAttribute("role", "img");
  s.setAttribute("aria-label", [`The last ${selfMany(Math.round((now - from) / 3600), "hour")} and the next ${Math.round((to - now) / 3600)}.`, worked.length && `It worked ${worked.map(([a, b]) => `from ${selfClock(a)} to ${b && b < now - 60 ? selfClock(b) : "now"}`).join(" and ")}.`,
    counts.length && counts.join(", ") + ".", plan.length && `It may work ${idle ? "once plugged in, " : ""}${plan.map(span).join(" and ")}.`].filter(Boolean).join(" "));
  return s;
}
function selfQuestions(d) {
  if (!d.questions.length) return null;
  return selfSection("Questions for you", ...d.questions.map((q) => {
    const key = "note:" + q.id, [field, note] = setField("Add a note (optional)"), acts = el("div", "self-acts"), n = q.files?.length || 0;
    selfField(note, key);
    field.hidden = !si.open.has(key) && !note.value;
    const answer = (a) => selfDo(card, `/self/questions/${encodeURIComponent(q.id)}`, { answer: a, note: note.value.trim() }, () => {
      delete si.fields[key];
      si.data.questions = si.data.questions.filter((x) => x.id !== q.id);
      selfDraw();
      toast(`Answered ${a}: ${short(q.title, 60)}`);
    });
    const ask = setBtn("Add a note", "btn quiet", () => {
      field.hidden = !field.hidden && !note.value;
      if (field.hidden) si.open.delete(key); else { si.open.add(key); note.focus(); }
      ask.setAttribute("aria-expanded", String(!field.hidden));
    });
    ask.setAttribute("aria-expanded", String(!field.hidden));
    const size = [n && selfMany(n, "file"), q.lines && selfMany(q.lines, "line")].filter(Boolean).join(", "), plan = "plan:" + q.id;
    acts.append(ask);
    if (q.why || size) acts.append(selfUnfold("The plan", plan));
    if (q.chat) acts.append(selfChat(q.chat));
    const v = q.advice, rec = (w, text) => { const p = el("p", "", text || ""); if (v?.answer === w) p.prepend(el("span", "self-rec", "Recommended")); return p; };
    const lead = v && el("p", "");
    v && lead.append(el("b", "", `Recommended: ${v.answer === "yes" ? "Yes" : "No"}${v.sure && v.sure !== "sure" ? ", " + v.sure : ""}.`), " " + v.why);
    const advice = v && selfBox("self-advice", lead,
      el("p", "muted", "If you say yes, the worst case: " + v.risk), v.facts?.length && el("p", "muted self-small", v.facts.join(" ")));
    const card = selfCard("approval self-q", q, selfTitle(q), el("p", "", q.text), q.shots?.length && selfShots(q.shots),
      advice || el("p", "muted self-noadvice", "LumaCode couldn't form a recommendation for this one. It tries again when LumaCode next starts."),
      selfBox("self-answers", setBtn("Yes", "btn primary", () => answer("yes")), rec("yes", q.yes), setBtn("No", "btn", () => answer("no")), rec("no", q.no)),
      acts, field, si.open.has(plan) && selfBox("self-more", q.why && el("p", "", q.why), size && el("p", "muted", size + (n ? ": " + q.files.join(", ") : ""))));
    return card;
  }));
}
function selfChanges(d) {
  if (!d.changes.length) return d.nights.length ? selfSection("What changed", el("p", "muted", "Nothing has been kept yet.")) : null;
  let day = "";
  return selfSection("What changed", ...selfMore("changes", [...d.changes].sort((a, b) => b.landed - a.landed), 6, (c) => {
    const key = "change:" + c.id, live = c.state === "live", acts = el("div", "self-acts");
    if (live) {
      const undo = sureBtn("Undo", "Really undo?", () => selfDo(card, `/self/changes/${encodeURIComponent(c.id)}/undo`, undefined, () => toast(`Undone: ${short(c.title, 60)}`)));
      undo.dataset.k = "undo"; acts.append(undo);
    } else acts.append(el("span", "muted", c.state === "undone" ? "Undone" : "Taken back: it didn't start"));
    acts.append(selfUnfold("Details", key));
    const more = si.open.has(key) && selfBox("self-more", c.proof && el("p", "", c.proof), ...(c.measures || []).map((m) => el("p", "", `${m.name}: ${m.before} to ${m.after}`)),
      c.shots?.length && selfShots(c.shots), selfBox("self-acts", el("span", "muted", selfArea(c.area)), c.chat && selfChat(c.chat)));
    const card = selfCard("self-item self-change" + (live ? "" : " off"), c, el("span", "self-time", selfClock(c.landed)), selfBox("self-body", selfTitle(c), c.about && el("p", "self-about", c.about)), acts, more);
    const head = selfDay(c.landed) !== day && el("h4", "self-day", day = selfDay(c.landed));
    return head ? [head, card] : [card];
  }).flat());
}
function selfIdeas(d) {
  const form = el("form", "self-add"), input = el("input"), add = setBtn("Add", "btn");
  add.type = "submit"; input.type = "text"; input.autocomplete = "off";
  input.placeholder = "What should it improve?"; input.setAttribute("aria-label", input.placeholder);
  selfField(input, "idea");
  form.append(input, add, el("span", "error-text"));
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    const text = input.value.trim();
    if (text) selfDo(form, "/self/ideas", { text }, () => {
      if ((si.fields.idea || "").trim() === text) si.fields.idea = input.value = "";
      toast("Idea added");
    });
  });
  const rows = selfMore("ideas", d.ideas, 5, (i) => {
    const from = el("p", "muted", [i.area && selfArea(i.area), SELF_SOURCE[i.source]].filter(Boolean).join(", ")), acts = el("div", "self-acts");
    (i.source === "web" ? i.links || [] : []).filter((u) => /^https?:\/\/[^/]/i.test(u)).forEach((u, n) => {
      const a = el("a", "", u.split("/")[2].replace(/^www\./, "")); a.href = u; a.target = "_blank"; a.rel = "noopener noreferrer";
      from.append(n ? ", " : ": ", a);
    });
    const go = (what) => selfDo(card, `/self/ideas/${encodeURIComponent(i.id)}`, { do: what }, () => toast(`${what === "next" ? "Up next" : "Dropped"}: ${short(i.title, 60)}`));
    if (!i.next) acts.append(setBtn("Do next", "btn quiet", () => go("next")));
    acts.append(setBtn("Drop", "btn quiet", () => go("drop")));
    const why = i.why && el("p", "self-one", i.why), name = selfTitle(i);
    if (why) why.title = i.why;
    if (i.next) name.append(" ", el("span", "self-next", "Next"));
    const card = selfCard("self-item", i, selfBox("self-body", name, why, from), acts);
    return card;
  });
  return selfSection("Next up", form, ...(rows.length ? rows : [el("p", "muted", "No ideas are waiting.")]));
}
function selfAreas(d) {
  if (!d.areas.length) return null;
  const t = el("table", "self-areas"), head = el("thead", "sr-only"), hr = el("tr"), body = el("tbody"), top = Math.max(0, ...d.areas.map((a) => a.minutes || 0));
  for (const h of top ? ["Area", "Time", "Changes", "What it learned"] : ["Area", "Goal"]) { const c = el("th", "", h); c.scope = "col"; hr.append(c); }
  head.append(hr); t.append(head, body);
  for (const a of [...d.areas].sort((x, y) => (y.minutes || 0) - (x.minutes || 0))) {
    const key = "lessons:" + a.id, open = si.open.has(key), r = el("tr"), name = el("td", "name", a.name);
    r.dataset.id = "area-" + a.id; name.id = "self-a-" + a.id; r.append(name); body.append(r);
    if (!top) { r.append(el("td", "muted", a.goal)); continue; }
    const time = el("td"), fill = el("i"), last = el("td");
    fill.style.width = (a.minutes || 0) / top * 100 + "%";
    time.append(selfBox("self-bar", selfBox("", fill), el("span", "", selfMinutes(a.minutes || 0))));
    if (a.lessons) {
      const b = setBtn(selfMany(a.lessons, "lesson"), "btn quiet self-unfold", async () => {
        if (!open) {
          try { si.lessons[a.id] = (await api("GET", `/self/lessons/${encodeURIComponent(a.id)}`)).text; }
          catch (e) { toast(`Could not open it: ${e.message}`, "error"); return; }
          si.open.add(key);
        } else si.open.delete(key);
        selfDraw();
      });
      b.dataset.k = "lessons"; b.setAttribute("aria-expanded", String(open)); b.setAttribute("aria-describedby", name.id); last.append(b);
    }
    r.append(time, el("td", "muted", a.tried ? `${a.live} of ${a.tried} kept` : ""), last);
    if (a.lessons && open) {
      const lr = el("tr", "self-lesson"), c = el("td"), text = el("div", "pv-md");
      c.colSpan = 4; renderMarkdown(text, (si.lessons[a.id] || "").replace(/^#[^]*?\n(?=- )/, ""));  // without its own heading, which the row already is
      c.append(el("p", "muted", a.goal), text); lr.append(c); body.append(lr);
    }
  }
  return selfSection("Where the time goes", t);
}
function selfFold(key, title, rows) {
  const b = el("details", "older self-fold"), s = el("summary", "", `${title} (${rows.length})`);
  s.dataset.k = key; b.open = si.open.has(key);
  b.addEventListener("toggle", () => { if (b.open) si.open.add(key); else if (b.isConnected) si.open.delete(key); });
  b.append(s, ...rows);
  return b;
}
function selfNights(d) {
  if (d.nights.length < 2) return null;
  const runs = [...d.nights].sort((a, b) => b.started - a.started).slice(d.run ? 0 : 1);  // the report above is about the newest
  return selfFold("nights", "Earlier runs", runs.map((n) => selfBox("self-item self-night", el("span", "self-time", selfDate(n.started)),
    el("span", "self-time", selfClock(n.started) + (n.ended ? ` to ${selfClock(n.ended)}` : "")), el("span", "", n.line))));
}
function selfDropped(d) {
  return d.dropped.length ? selfFold("dropped", "Tried and not kept", d.dropped.map((x) => selfBox("self-item", selfBox("self-body", el("span", "name", x.title), el("p", "muted", x.why))))) : null;
}

// ---- the command palette ----------------------------------------------------
function selfPalette() {
  if (!si.pulse) return [];
  const said = { anytime: "works any time", nights: "works at night", off: "is off" };
  const set = async (mode) => {
    try { await api("POST", "/self", { mode }); } catch (e) { toast(`Could not change it: ${e.message}`, "error"); return; }
    toast("Self-Improvement " + said[mode]);
    if (state.panel === "self") selfLoad();
  };
  return [{ label: "Open Self-Improvement", hint: "", run: () => showPanel("self") },
    ...[["anytime", "any time"], ["nights", "nights only"], ["off", "off"]].filter(([m]) => m !== selfMode(si.pulse)).map(([m, t]) => ({ label: "Set Self-Improvement to " + t, hint: "", run: () => set(m) }))];
}
