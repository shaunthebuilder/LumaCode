"use strict";
// The LumaCode Self-Improvement page and its row in the sidebar. Loaded before app.js and uses its helpers.

const si = {
  pulse: null,         // the last `self` part of the pulse
  ui: null,            // the interface version this page was loaded with
  data: null, error: "", asked: 0,
  fields: {},          // what's typed, by field, so a redraw can't lose it
  open: new Set(),     // what's unfolded: lists, pictures, lessons
  lessons: {}, sizes: {}, urls: [], drawn: 0,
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
  if (working) { const d = el("span", "dot self-dot"); d.title = "Working"; b.append(d); }
  if (n) b.append(el("span", "badge", String(n)));
  b.setAttribute("aria-label", "Self-Improvement" + (working ? ", working" : "") + (n ? `, ${n} question${n === 1 ? "" : "s"} for you` : ""));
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
  const d = si.data;
  for (const k of Object.keys(si.fields)) if (d && k !== "idea" && !d.questions.some((q) => "note:" + q.id === k)) delete si.fields[k];
  p.replaceChildren(selfHead(d), ...(si.error ? [selfFailed()] : d ? [] : [el("p", "muted", "Loading…")]),
    ...(d ? [selfNow(d), selfFirst(d), selfQuestions(d), selfChanges(d), selfIdeas(d), selfAreas(d), selfNights(d), selfDropped(d)].filter(Boolean) : []));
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
const selfDate = (t) => {
  const d = new Date(typeof t === "number" && t < 1e12 ? t * 1000 : t);
  return t && !isNaN(d) ? d.toLocaleDateString("en-GB", { day: "numeric", month: "short" }) : "";
};
const selfHour = (t) => {
  const [h, m] = String(t || "23:00").split(":").map(Number);
  return `${h % 12 || 12}${m ? ":" + String(m).padStart(2, "0") : ""} ${h < 12 ? "am" : "pm"}`;
};
const selfArea = (id) => si.data.areas.find((a) => a.id === id)?.name || id;
const selfChat = (id) => setBtn("Open chat", "btn quiet", () => openSession(id).catch((e) => toast(`Could not open the chat: ${e.message}`, "error")));
function selfSection(title, ...kids) {
  const s = el("section", "self-section");
  s.append(el("h3", "", title), ...kids);
  return s;
}
function selfTitle(it, ...more) {
  const r = el("div", "self-row"), t = el("span", "name", it.title);
  t.id = "self-t-" + it.id;
  r.append(t);
  if (it.area) r.append(el("span", "tag", selfArea(it.area)));
  r.append(...more);
  return r;
}
// Many rows have the same buttons, so each button is described by its row's title.
function selfCard(cls, it, ...kids) {
  const c = el("div", cls); c.dataset.id = it.id;
  c.append(...kids.filter(Boolean), el("span", "error-text"));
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
function selfList(...kids) { const l = el("div", "self-list"); l.append(...kids); return l; }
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
function selfHead(d) {
  const box = el("div", "self-head"), h = el("h2", "", "LumaCode Self-Improvement"), on = !!(d || si.pulse)?.on;
  h.tabIndex = -1;
  const sw = setBtn("", "switch", () => selfDo(box, "/self", { on: !on }));
  sw.setAttribute("role", "switch"); sw.setAttribute("aria-checked", String(on)); sw.setAttribute("aria-label", "Self-Improvement");
  sw.disabled = !d;
  box.append(h, el("span", "muted", on ? "On" : "Off"), sw, el("span", "error-text"));
  return box;
}
function selfFailed() {
  const p = el("p", "error-text", `Could not load this page: ${si.error} `);
  p.append(setBtn("Try again", "btn", selfLoad));
  return p;
}
function selfNow(d) {
  const box = el("div", "self-now"), n = d.now;
  box.append(el("p", "", d.line));
  if (d.state !== "working" || !n?.title) return box;
  const bar = el("div", "self-steps"), row = el("div", "self-row");
  bar.setAttribute("aria-hidden", "true");
  for (let i = 1; i <= n.steps; i++) bar.append(el("span", i < n.step ? "done" : i === n.step ? "at" : ""));
  row.append(el("span", "name", n.title));
  if (n.chat) row.append(selfChat(n.chat));
  box.append(el("p", "muted self-stage", `${n.stage}, step ${n.step} of ${n.steps}`), bar, row);
  return box;
}
function selfFirst(d) {
  if (d.nights.length) return null;
  const at = selfHour(d.window?.from);
  return el("p", "muted", `${d.on ? "It starts" : "Turn it on and it starts"} at ${at}, if the Mac is plugged in with the lid open. Until then, tell it what bothers you most.`);
}
function selfQuestions(d) {
  if (!d.questions.length) return null;
  return selfSection("Questions for you", ...d.questions.map((q) => {
    const key = "note:" + q.id, [field, note] = setField("Add a note (optional)"), btns = el("div", "buttons");
    selfField(note, key);
    const answer = (a) => selfDo(card, `/self/questions/${encodeURIComponent(q.id)}`, { answer: a, note: note.value.trim() }, () => {
      delete si.fields[key];
      si.data.questions = si.data.questions.filter((x) => x.id !== q.id);
      selfDraw();
      toast(`Answered ${a}: ${short(q.title, 60)}`);
    });
    btns.append(setBtn("Yes", "btn primary", () => answer("yes")), setBtn("No", "btn", () => answer("no")));
    if (q.chat) btns.append(selfChat(q.chat));
    const then = el("div", "self-then");
    for (const [k, v] of [["Yes", q.yes], ["No", q.no]]) if (v) { const l = el("p"); l.append(el("b", "", k + ": "), v); then.append(l); }
    const n = q.files?.length || 0;
    const card = selfCard("approval self-q", q, selfTitle(q), el("p", "", q.text), q.why && el("p", "why", "Why: " + q.why),
      q.shots?.length && selfShots(q.shots),
      q.made && el("p", "muted self-small", [n && `${n} file${n === 1 ? "" : "s"}: ${q.files.join(", ")}`, `${q.lines} line${q.lines === 1 ? "" : "s"}`].filter(Boolean).join(" · ")),
      then, field, btns);
    return card;
  }));
}
function selfChanges(d) {
  if (!d.changes.length) return d.nights.length ? selfSection("What changed", el("p", "muted", "Nothing has been kept yet.")) : null;
  return selfSection("What changed", selfList(...selfMore("changes", [...d.changes].sort((a, b) => b.landed - a.landed), 6, (c) => {
    const key = "shots:" + c.id, open = si.open.has(key), acts = el("div", "self-row self-acts");
    const nums = c.measures?.length && el("div", "self-measures");
    for (const m of c.measures || []) nums.append(el("span", "", `${m.name} ${m.before} → ${m.after}`));
    if (c.state !== "live") acts.append(el("span", "self-small", c.state === "undone" ? "Undone" : "Taken back: it didn't start"));
    if (c.shots?.length) {
      const b = setBtn("See before and after", "btn quiet", () => { selfFlip(key); selfDraw(); });
      b.setAttribute("aria-expanded", String(open)); acts.append(b);
    }
    if (c.chat) acts.append(selfChat(c.chat));
    if (c.state === "live") acts.append(sureBtn("Undo", "Really undo?", () => selfDo(card, `/self/changes/${encodeURIComponent(c.id)}/undo`, undefined, () => toast(`Undone: ${short(c.title, 60)}`))));
    const card = selfCard("self-item" + (c.state === "live" ? "" : " off"), c, selfTitle(c, el("span", "self-date", selfDate(c.landed))),
      c.proof && el("p", "", c.proof), nums, open && c.shots?.length && selfShots(c.shots), acts);
    return card;
  })));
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
    const from = el("span", "self-small", SELF_SOURCE[i.source] || ""), acts = el("div", "self-row self-acts");
    for (const u of i.source === "web" ? i.links || [] : []) {
      if (!/^https?:\/\/[^/]/i.test(u)) continue;
      const a = el("a", "", u.split("/")[2].replace(/^www\./, "")); a.href = u; a.target = "_blank"; a.rel = "noopener noreferrer";
      from.append(" ", a);
    }
    const go = (what) => selfDo(card, `/self/ideas/${encodeURIComponent(i.id)}`, { do: what }, () => toast(`${what === "next" ? "Up next" : "Dropped"}: ${short(i.title, 60)}`));
    acts.append(from);
    if (!i.next) acts.append(setBtn("Do next", "btn quiet", () => go("next")));
    acts.append(setBtn("Drop", "btn quiet", () => go("drop")));
    const why = i.why && el("p", "muted self-one", i.why);
    if (why) why.title = i.why;
    const card = selfCard("self-item", i, selfTitle(i, ...(i.next ? [el("span", "tag self-next", "Next")] : [])), why, acts);
    return card;
  });
  return selfSection("Next up", form, rows.length ? selfList(...rows) : el("p", "muted", "No ideas are waiting."));
}
function selfAreas(d) {
  if (!d.areas.length) return null;
  const t = el("table", "self-areas"), head = el("thead", "sr-only"), hr = el("tr"), body = el("tbody");
  for (const h of ["Area", "Changes", "What it learned"]) { const c = el("th", "", h); c.scope = "col"; hr.append(c); }
  head.append(hr); t.append(head, body);
  for (const a of d.areas) {
    const key = "lessons:" + a.id, open = si.open.has(key), r = el("tr"), name = el("td"), last = el("td"), nm = el("div", "name", a.name);
    r.dataset.id = "area-" + a.id; nm.id = "self-a-" + a.id;
    name.append(nm, el("div", "muted self-small", a.goal));
    if (a.lessons) {
      const b = setBtn("What it learned", "btn quiet", async () => {
        if (!open) {
          try { si.lessons[a.id] = (await api("GET", `/self/lessons/${encodeURIComponent(a.id)}`)).text; }
          catch (e) { toast(`Could not open it: ${e.message}`, "error"); return; }
          si.open.add(key);
        } else si.open.delete(key);
        selfDraw();
      });
      b.setAttribute("aria-expanded", String(open)); b.setAttribute("aria-describedby", nm.id); last.append(b);
    }
    r.append(name, el("td", "self-live", `${a.live} live of ${a.tried} tried`), last); body.append(r);
    if (a.lessons && open) {
      const lr = el("tr", "self-lesson"), c = el("td"), text = el("div", "pv-md");
      c.colSpan = 3; renderMarkdown(text, si.lessons[a.id] || ""); c.append(text); lr.append(c); body.append(lr);
    }
  }
  return selfSection("Areas", t);
}
function selfNights(d) {
  if (!d.nights.length) return null;
  return selfSection("Nights", selfList(...[...d.nights].sort((a, b) => b.started - a.started).slice(0, 7).map((n) => {
    const r = el("div", "self-item self-night");
    r.append(el("span", "self-date", selfDate(n.started)), el("span", "", n.line));
    return r;
  })));
}
function selfDropped(d) {
  if (!d.dropped.length) return null;
  const b = el("details", "older self-dropped"), s = el("summary", "", `Tried and dropped (${d.dropped.length})`);
  s.dataset.k = "dropped"; b.open = si.open.has("dropped");
  b.addEventListener("toggle", () => { if (b.open) si.open.add("dropped"); else if (b.isConnected) si.open.delete("dropped"); });
  b.append(s, selfList(...d.dropped.map((x) => { const r = el("div", "self-item"); r.append(selfTitle(x), el("p", "muted", x.why)); return r; })));
  return b;
}
