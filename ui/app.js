"use strict";
// LumaCode web UI. Plain JS, no build step. Talks to lumad on the same origin.

const CONTEXT_MAX = 131072;
const $ = (id) => document.getElementById(id);

// ---- token ------------------------------------------------------------------
let TOKEN = null;
(function readToken() {
  const m = location.hash.match(/token=([^&]+)/);
  if (m) {
    sessionStorage.setItem("luma-token", decodeURIComponent(m[1]));
    history.replaceState(null, "", location.pathname + location.search);
  }
  TOKEN = sessionStorage.getItem("luma-token");
})();

async function api(method, path, body) {
  const opts = { method, headers: { "X-Luma-Token": TOKEN } };
  if (body !== undefined) {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  const r = await fetch(path, opts);
  if (r.status === 401) { showNoToken(); throw new Error("unauthorized"); }
  const data = r.headers.get("content-type")?.includes("json") ? await r.json() : await r.text();
  if (!r.ok) throw new Error((data && data.error) || data || r.statusText);
  return data;
}

function showNoToken() {
  sessionStorage.removeItem("luma-token");
  $("app").hidden = true;
  $("notoken").hidden = false;
}

// ---- helpers ----------------------------------------------------------------
function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined) e.textContent = text;
  return e;
}
const basename = (p) => (p || "").replace(/\/+$/, "").split("/").pop() || p;
const fmtNum = (n) => (n || 0).toLocaleString("en-US");
const short = (s, n = 140) => { s = String(s ?? "").replace(/\s+/g, " ").trim(); return s.length > n ? s.slice(0, n - 1) + "…" : s; };
function tildify(p) {
  const h = state.home;
  if (!p || !h) return p || "";
  return p === h ? "~" : p.startsWith(h + "/") ? "~" + p.slice(h.length) : p;
}
function midTrunc(s, n = 48) {
  s = String(s || "");
  if (s.length <= n) return s;
  const k = Math.floor((n - 1) / 2);
  return s.slice(0, k) + "…" + s.slice(s.length - (n - 1 - k));
}
function relPath(p) {
  const d = state.current?.dir;
  p = String(p || "");
  if (d && p.startsWith(d.replace(/\/+$/, "") + "/")) p = p.slice(d.replace(/\/+$/, "").length + 1);
  return midTrunc(tildify(p));
}
function displayTitle(s) {
  if (!s) return "";
  if (s.title) return s.title;
  const words = String(s.goal || "").replace(/\s+/g, " ").trim().split(" ").slice(0, 8).join(" ");
  return words ? short(words, 60) + (String(s.goal).trim().split(/\s+/).length > 8 ? "…" : "") : "Untitled session";
}
const ago = (iso) => {
  const s = Math.max(0, (Date.now() - Date.parse(iso)) / 1000);
  return isNaN(s) ? "" : s < 60 ? "just now" : s < 3600 ? `${Math.floor(s / 60)} min ago` : s < 86400 ? `${Math.floor(s / 3600)} h ago` : `${Math.floor(s / 86400)} d ago`;
};
function pretty(v) {
  if (v === undefined || v === null) return "";
  if (typeof v === "string") return v;
  try { return JSON.stringify(v, null, 2); } catch { return String(v); }
}

// ---- state ------------------------------------------------------------------
const state = {
  sessions: [],
  pending: new Map(),   // approval id -> approval
  current: null,        // session summary
  ws: null,
  next: 0,              // events consumed for the current session
  running: false,
  view: null,           // per-session render state
  home: "",
  panel: null,          // "inbox" | "settings" | null
  retry: 0,             // reconnect attempts
};

// ---- sidebar ----------------------------------------------------------------
function sessionStatus(s) {
  for (const a of state.pending.values()) if (a.session === s.id) return "approval";
  if (s.status === "busy") return "running";
  if (s.status === "error") return "error";
  if (s.status === "ended") return "ended";
  return "idle";
}
const STATUS_LABEL = { running: "Running", approval: "Needs approval", idle: "Idle", error: "Error", ended: "Ended" };

function renderSidebar() {
  const list = $("session-list");
  list.replaceChildren();
  const groups = new Map(), ended = [];
  for (const s of [...state.sessions].sort((a, b) => (b.created || "").localeCompare(a.created || ""))) {
    if (s.status === "ended") { ended.push(s); continue; }
    if (!groups.has(s.dir)) groups.set(s.dir, []);
    groups.get(s.dir).push(s);
  }
  const wasOpen = list.dataset.endedOpen === "1";
  const all = [...groups];
  if (ended.length) all.push(["", ended]);
  for (const [dir, items] of all) {
    let g;
    if (dir) {
      g = el("div", "group");
      const name = el("div", "group-name", basename(dir));
      name.title = dir;
      g.append(name);
    } else {
      g = el("details", "group ended-group");
      g.open = wasOpen;
      g.addEventListener("toggle", () => { list.dataset.endedOpen = g.open ? "1" : "0"; });
      g.append(el("summary", "", `Ended (${items.length})`));
    }
    for (const s of items) {
      const b = el("button", "session-row");
      b.type = "button";
      b.title = displayTitle(s) + " (" + tildify(s.dir) + ")";
      if (state.current && state.current.id === s.id) b.setAttribute("aria-current", "true");
      const st = sessionStatus(s);
      const dot = el("span", "dot " + st);
      dot.setAttribute("role", "img");
      dot.setAttribute("aria-label", STATUS_LABEL[st]);
      dot.title = STATUS_LABEL[st];
      const kind = el("span", "kind-letter", (s.kind || "?").charAt(0).toUpperCase());
      kind.title = s.kind || "unknown kind";
      b.append(dot, el("span", "t", displayTitle(s)), kind);
      b.addEventListener("click", () => { openSession(s.id); $("sidebar").classList.remove("open"); });
      g.append(b);
    }
    list.append(g);
  }
}

async function refresh() {
  try {
    const [sessions, approvals, status] = await Promise.all([api("GET", "/sessions"), api("GET", "/approvals?status=pending"), api("GET", "/status")]);
    state.sessions = sessions;
    state.pending = new Map(approvals.map((a) => [a.id, a]));
    state.home = status.home || "";
    state.status = status;
    const n = state.pending.size;
    $("inbox-count").textContent = String(n);
    $("inbox-count").hidden = !n;
    $("inbox-btn").setAttribute("aria-label", `Approvals, ${n} pending`);
    if (state.panel === "inbox") renderInbox();
    else if (state.panel === "settings") renderModel();
    if (state.current) {
      const cur = sessions.find((s) => s.id === state.current.id);
      if (cur) { state.current = cur; renderHeader(); }
    }
    renderSidebar();
    setModelDot(status.model);
  } catch (e) {
    setModelDot(null);
  }
}

function modelState(m) {
  if (!m) return ["error", "Daemon unreachable"];
  if (m.waiting) return ["approval", "Waiting for the model"];
  if (m.reachable === false) return ["error", "Model unreachable"];
  if (m.reachable) return ["idle", "Model reachable"];
  return ["ended", "Model status unknown"];
}

function setModelDot(m) {
  const d = $("model-dot");
  const [cls, label] = modelState(m);
  d.className = "dot " + cls;
  d.title = label;
  d.setAttribute("aria-label", label);
}

// ---- header, gauge, plan ----------------------------------------------------
function renderHeader() {
  const s = state.current;
  $("s-title").textContent = s ? displayTitle(s) : "No session selected";
  $("s-dir").textContent = s ? tildify(s.dir) : "";
  $("end-btn").hidden = !s || s.status === "ended";
  $("s-dir").title = s ? s.dir : "";
  $("s-kind").hidden = !s || !s.kind;
  $("s-kind").textContent = s?.kind || "";
}

function setGauge(tokens) {
  $("gauge").hidden = !tokens;
  if (!tokens) return;
  const pct = Math.min(100, (tokens / CONTEXT_MAX) * 100);
  const f = $("gauge-fill");
  f.style.width = pct + "%";
  f.className = "gauge-fill" + (pct > 85 ? " full" : pct > 60 ? " warn" : "");
  $("gauge-text").textContent = `${fmtNum(tokens)} / ${fmtNum(CONTEXT_MAX)}`;
  $("gauge").title = `Context used: ${pct.toFixed(0)}%`;
}

function setPlan(entries) {
  const has = entries && entries.length;
  $("plan").hidden = !has;
  if (!has) return;
  const ul = $("plan-list");
  ul.replaceChildren();
  let done = 0;
  for (const e of entries) {
    const st = e.status || "pending";
    if (st === "completed") done++;
    const li = el("li", st);
    const mark = st === "completed" ? "☑" : st === "in_progress" ? "▶" : "☐";
    li.textContent = `${mark} ${e.content || ""}`;
    ul.append(li);
  }
  $("plan-count").textContent = `${done}/${entries.length}`;
}

// ---- transcript -------------------------------------------------------------
function newView() {
  return { msg: null, msgText: "", thinking: null, thinkText: "", tools: new Map(), dirty: new Set(), raf: 0,
           turnTokensIn: 0, turnTokensOut: 0, lastPrompt: 0, approvals: new Map() };
}

const transcript = () => $("transcript");
function append(node) {
  const t = transcript();
  const stick = t.scrollHeight - t.scrollTop - t.clientHeight < 80;
  $("empty").hidden = true;
  t.append(node);
  if (stick) t.scrollTop = t.scrollHeight;
}

function renderMarkdown(target, text) {
  const html = DOMPurify.sanitize(marked.parse(text, { gfm: true, breaks: false }));
  target.innerHTML = html;
  target.querySelectorAll("pre code").forEach((c) => { try { hljs.highlightElement(c); } catch {} });
  target.querySelectorAll("a").forEach((a) => { a.target = "_blank"; a.rel = "noopener noreferrer"; });
}

function schedule(node) {
  const v = state.view;
  v.dirty.add(node);
  if (v.raf) return;
  v.raf = requestAnimationFrame(() => {
    v.raf = 0;
    const t = transcript();
    const stick = t.scrollHeight - t.scrollTop - t.clientHeight < 80;
    for (const n of v.dirty) {
      if (n === v.msg) renderMarkdown(n, v.msgText);
      else if (n === v.thinking) n.querySelector(".body").textContent = v.thinkText;
    }
    v.dirty.clear();
    if (stick) t.scrollTop = t.scrollHeight;
  });
}

function closeBlocks() {
  const v = state.view;
  if (v.msg) renderMarkdown(v.msg, v.msgText);
  v.msg = null; v.msgText = "";
  v.thinking = null; v.thinkText = "";
}

function notice(text, cls = "") { append(el("div", "msg notice " + cls, text)); }

function toolLabel(u) {
  const ri = u.rawInput || {};
  let name = String(u._meta?.toolName || u.title || "").replace(/^mcp__[^_]+__/, "").split(/[\s(:]/)[0].toLowerCase();
  const path = ri.file_path || ri.absolute_path || ri.path || (u.locations || [])[0]?.path || "";
  const p = relPath(path);
  const kind = u.kind || "";
  if (name === "update_plan" || Array.isArray(ri.entries) || Array.isArray(ri.steps)) {
    const n = (ri.entries || ri.steps || []).length;
    return `Updated plan (${n} step${n === 1 ? "" : "s"})`;
  }
  if (/memory|remember/.test(name)) return "Proposed a memory";
  if (/skill/.test(name)) return `Used skill ${ri.skill || ri.name || ri.command || ""}`.trim();
  if (/write/.test(name)) return `Wrote ${p}`;
  if (/edit|replace/.test(name) || kind === "edit") return `Edited ${p}`;
  if (/read/.test(name) || kind === "read") return p ? `Read ${p}` : "Read files";
  if (ri.command || /shell|bash|exec/.test(name) || kind === "execute") return "Ran `" + short(ri.command || "", 80) + "`";
  if (/grep|glob|search|find|list|ls/.test(name) || kind === "search") return `Searched for ${short(ri.pattern || ri.query || p || "files", 60)}`;
  if (/fetch|web/.test(name) || kind === "fetch") return `Fetched ${short(ri.url || ri.query || "", 60)}`;
  return name ? `Used ${name.replace(/_/g, " ")}${p ? " on " + p : ""}` : "Tool";
}

function toolOutput(u) {
  const parts = [];
  for (const c of u.content || []) {
    if (c.type === "content" && c.content?.text) parts.push(c.content.text);
    else if (c.type === "diff") parts.push(`diff ${c.path || ""}\n${c.newText ?? ""}`);
    else if (c.text) parts.push(c.text);
  }
  if (u.rawOutput !== undefined) parts.push(pretty(u.rawOutput));
  return parts.join("\n");
}

function onToolCall(u) {
  const v = state.view;
  let t = v.tools.get(u.toolCallId);
  if (!t) {
    closeBlocks();
    const d = el("details", "msg tool");
    const s = el("summary");
    t = { node: d, name: el("span", "name"), sum: el("span", "sum mono"), st: el("span", "st"),
          input: el("pre", "mono"), output: el("pre", "mono"), data: {} };
    s.append(t.name, t.st);
    const inL = el("div", "muted", "Input"), outL = el("div", "muted", "Output");
    d.append(s, inL, t.input, outL, t.output);
    v.tools.set(u.toolCallId, t);
    append(d);
  }
  const data = Object.assign(t.data, Object.fromEntries(Object.entries(u).filter(([, x]) => x !== undefined && x !== null)));
  t.name.textContent = toolLabel(data);
  t.name.title = data.title || "";
  const st = data.status || "pending";
  t.st.textContent = st.replace("_", " ");
  t.st.className = "st " + st;
  if (data.rawInput && Object.keys(data.rawInput).length) t.input.textContent = (data.title ? data.title + "\n" : "") + pretty(data.rawInput);
  const out = toolOutput(u);
  if (out) t.output.textContent = out;
}

function approvalCard(ev) {
  closeBlocks();
  const id = ev.approval;
  const card = el("div", "msg approval");
  card.append(el("div", "head", "Approval needed"), el("div", "act", short(ev.action, 400)), el("div", "why", ev.reason || ""));
  const buttons = el("div", "buttons");
  const ok = el("button", "btn ok", "Approve"), no = el("button", "btn danger", "Deny");
  ok.type = no.type = "button";
  const status = el("span", "muted");
  const decide = async (decision) => {
    ok.disabled = no.disabled = true;
    try {
      const r = await api("POST", `/approvals/${encodeURIComponent(id)}`, { decision });
      settle(r.status);
    } catch (e) {
      status.textContent = String(e.message || e);
      ok.disabled = no.disabled = false;
    }
  };
  const settle = (s) => { buttons.replaceChildren(el("span", "muted", s === "approved" ? "Approved" : s === "denied" ? "Denied" : s)); };
  ok.addEventListener("click", () => decide("approve"));
  no.addEventListener("click", () => decide("deny"));
  buttons.append(ok, no, status);
  card.append(buttons);
  if (!state.pending.has(id) && !state.live) settle("Resolved");
  state.view.approvals.set(id, settle);
  append(card);
}

function onEvent(ev) {
  const v = state.view;
  switch (ev.type) {
    case "user":
      closeBlocks();
      append(el("div", "msg user", ev.text || ""));
      setRunning(true);
      v.turnTokensIn = 0; v.turnTokensOut = 0;
      break;
    case "update": {
      const u = ev.update || {};
      const kind = u.sessionUpdate;
      const text = u.content?.text ?? "";
      if (kind === "agent_message_chunk") {
        if (!text) break;
        if (!v.msg) { v.msg = el("div", "msg assistant"); append(v.msg); }
        v.msgText += text;
        schedule(v.msg);
      } else if (kind === "agent_thought_chunk") {
        if (!text) break;
        if (!v.thinking) {
          v.thinking = el("details", "msg thinking");
          v.thinking.append(el("summary", "", "Thinking"), el("div", "body"));
          append(v.thinking);
        }
        v.thinkText += text;
        schedule(v.thinking);
      } else if (kind === "tool_call" || kind === "tool_call_update") {
        onToolCall(u);
      } else if (kind === "plan") {
        setPlan(u.entries);
      }
      break;
    }
    case "plan": setPlan(ev.entries); break;
    case "parked": approvalCard(ev); break;
    case "permission":
      if (ev.final && ev.final !== "allow") notice(`Blocked: ${short(ev.action)} (${ev.reason || ev.final})`);
      break;
    case "model_call":
      v.turnTokensIn += ev.prompt_tokens || 0;
      v.turnTokensOut += ev.completion_tokens || 0;
      if (ev.prompt_tokens) { v.lastPrompt = ev.prompt_tokens; setGauge(ev.prompt_tokens); }
      break;
    case "model_wait": notice(`Waiting for the model${ev.seconds ? ` (${ev.seconds}s)` : ""}`); break;
    case "stream_guard": notice(`Stream guard: ${short(ev.reason || ev.detail || ev.action || "intervened")}`); break;
    case "mcp_timeout": notice("Tool server was slow to start"); break;
    case "error": closeBlocks(); notice(`Error: ${short(ev.error || ev.message || ev.text || "unknown", 300)}`, "error"); setRunning(false); break;
    case "turn_end": {
      closeBlocks();
      const secs = ev.seconds != null ? `${Number(ev.seconds).toFixed(1)} s` : "";
      const bits = [secs, `${fmtNum(v.turnTokensIn)} in`, `${fmtNum(v.turnTokensOut)} out`];
      if (ev.stopReason && ev.stopReason !== "end_turn") bits.push(ev.stopReason);
      append(el("div", "msg turn-line", bits.filter(Boolean).join(" · ")));
      setRunning(false);
      break;
    }
    case "acp_ended": if (ev.reason) notice(`Agent stopped: ${short(ev.reason)}`); break;
    default: break;
  }
}

// ---- session open / stream --------------------------------------------------
async function openSession(id) {
  if (state.ws) { state.ws.onclose = null; state.ws.close(); state.ws = null; }
  showPanel(null);
  state.retry = 0; $("reconnect").hidden = true;
  state.current = state.sessions.find((s) => s.id === id) || (await api("GET", `/sessions/${id}`));
  state.view = newView();
  state.live = false;
  state.next = 0;
  setRunning(state.current.status === "busy");
  transcript().replaceChildren($("empty"));
  $("empty").hidden = true;
  setPlan(null); setGauge(0); renderHeader(); renderSidebar();
  $("input").disabled = false; $("send").disabled = false;
  const hist = await api("GET", `/sessions/${id}/events?since=0`);
  for (const ev of hist.events) onEvent(ev);
  state.next = hist.next;
  state.live = true;
  setRunning(state.current.status === "busy");
  transcript().scrollTop = transcript().scrollHeight;
  connect(id);
  $("input").focus();
}

function connect(id) {
  const url = `ws://${location.host}/sessions/${encodeURIComponent(id)}/stream?since=${state.next}`;
  const ws = new WebSocket(url, ["luma", "luma-token." + TOKEN]);
  state.ws = ws;
  ws.onopen = () => { state.retry = 0; $("reconnect").hidden = true; };
  ws.onmessage = (m) => {
    if (!state.current || state.current.id !== id) return;
    state.next++;
    try { onEvent(JSON.parse(m.data)); } catch (e) { console.error(e); }
    if (/"type": ?"(parked|permission|turn_end)"/.test(m.data)) refresh();
  };
  ws.onclose = () => {
    if (state.ws !== ws) return;
    const wait = Math.min(10, 2 ** state.retry) * 1000;  // 1, 2, 4, 8, 10 s
    state.retry++;
    $("reconnect").hidden = false;
    setTimeout(() => { if (state.ws === ws && state.current?.id === id) connect(id); }, wait);
  };
}

// ---- composer ---------------------------------------------------------------
function setRunning(on) {
  state.running = on;
  const b = $("send");
  b.textContent = on ? "Stop" : "Send";
  b.classList.toggle("danger", on);
  b.classList.toggle("primary", !on);
}

function autosize() {
  const t = $("input");
  t.style.height = "auto";
  t.style.height = Math.min(t.scrollHeight, 240) + "px";
}

async function send() {
  if (!state.current) return;
  if (state.running) { await stop(); return; }
  const text = $("input").value.trim();
  if (!text) return;
  $("input").value = "";
  autosize();
  setRunning(true);
  try { await api("POST", `/sessions/${state.current.id}/prompt`, { text }); }
  catch (e) { notice(`Could not send: ${e.message}`, "error"); setRunning(false); }
}

async function stop() {
  if (!state.current) return;
  try { await api("POST", `/sessions/${state.current.id}/cancel`); }
  catch (e) { notice(`Could not stop: ${e.message}`, "error"); }
}

// ---- new session dialog -----------------------------------------------------
function openNew(prompt = "") {
  $("n-error").hidden = true;
  if (state.current && !$("n-dir").value) $("n-dir").value = state.current.dir;
  $("n-prompt").value = prompt;
  $("new-dialog").showModal();
  $("n-dir").focus();
}

async function createSession(e) {
  e.preventDefault();
  const dir = $("n-dir").value.trim(), kind = $("n-kind").value, title = $("n-title").value.trim(), prompt = $("n-prompt").value.trim();
  if (!dir) return;
  $("n-create").disabled = true;
  try {
    const s = await api("POST", "/sessions", { dir, kind: kind || undefined, title, request: kind ? undefined : (prompt || title) });
    $("new-dialog").close();
    $("n-title").value = ""; $("n-prompt").value = "";
    await refresh();
    await openSession(s.id);
    if (prompt) { $("input").value = prompt; await send(); }
  } catch (err) {
    $("n-error").textContent = String(err.message || err);
    $("n-error").hidden = false;
  } finally {
    $("n-create").disabled = false;
  }
}

// ---- panels: approvals inbox and settings -----------------------------------
function showPanel(name) {
  state.panel = name;
  $("panel").hidden = !name;
  document.querySelector(".main").classList.toggle("panel-open", !!name);
  $("inbox-btn").toggleAttribute("aria-current", name === "inbox");
  $("settings-btn").toggleAttribute("aria-current", name === "settings");
  $("empty").hidden = !!name || !!state.current;
  if (name === "inbox") renderInbox();
  if (name === "settings") renderSettings();
}

async function decideApproval(id, decision, status, btns) {
  btns.forEach((b) => { b.disabled = true; });
  try {
    await api("POST", `/approvals/${encodeURIComponent(id)}`, { decision });
    state.pending.delete(id);
    await refresh();
  } catch (e) {
    status.textContent = String(e.message || e);
    btns.forEach((b) => { b.disabled = false; });
  }
}

function renderInbox() {
  const p = $("panel");
  p.replaceChildren(el("h2", "", "Approvals"));
  const items = [...state.pending.values()].sort((a, b) => (a.created || "").localeCompare(b.created || ""));
  if (!items.length) { p.append(el("p", "muted", "Nothing is waiting for you.")); return; }
  for (const a of items) {
    const s = state.sessions.find((x) => x.id === a.session);
    const card = el("div", "item clickable");
    card.tabIndex = 0;
    const head = el("div", "row");
    head.append(el("span", "name", s ? displayTitle(s) : "Unknown session"), el("span", "muted", ago(a.created)));
    const tool = String(a.action || "").split(/[\s:(]/)[0];
    card.append(head, el("div", "mono", `${tool}: ${short(a.action, 200)}`));
    if (a.reason) card.append(el("div", "muted", a.reason));
    const row = el("div", "row");
    const ok = el("button", "btn ok", "Approve"), no = el("button", "btn danger", "Deny"), st = el("span", "error-text");
    ok.type = no.type = "button";
    ok.addEventListener("click", (e) => { e.stopPropagation(); decideApproval(a.id, "approve", st, [ok, no]); });
    no.addEventListener("click", (e) => { e.stopPropagation(); decideApproval(a.id, "deny", st, [ok, no]); });
    row.append(ok, no, st);
    card.append(row);
    const open = () => { if (s) openSession(s.id); };
    card.addEventListener("click", open);
    card.addEventListener("keydown", (e) => { if (e.key === "Enter" && e.target === card) open(); });
    p.append(card);
  }
}

function renderModel() {
  const box = $("model-box");
  if (!box) return;
  const m = state.status?.model;
  const [, label] = modelState(m);
  box.replaceChildren(el("div", "name", label));
  if (m?.upstream) box.append(el("div", "muted mono", `Server: ${m.upstream}`));
  if (m?.models?.length) box.append(el("div", "muted", `Serving: ${m.models.join(", ")}`));
  if (state.status) box.append(el("div", "muted", `Sandbox: ${state.status.sandbox ? "on" : "off"}`));
}

const SKILL_KINDS = ["write", "build", "research"];
async function renderSettings() {
  const p = $("panel");
  p.replaceChildren(el("h2", "", "Settings"), el("h3", "", "Model"));
  const mb = el("div", "item"); mb.id = "model-box"; p.append(mb); renderModel();
  p.append(el("h3", "", "Skills"), el("p", "muted", "Changes apply to new sessions."));
  const holder = el("div"); p.append(holder);
  let list;
  try { list = await api("GET", "/skills"); }
  catch (e) { holder.append(el("p", "error-text", `Could not load skills: ${e.message}`)); return; }
  if (state.panel !== "settings") return;
  const bySrc = new Map();
  for (const sk of list) { const k = sk.source || "other"; if (!bySrc.has(k)) bySrc.set(k, []); bySrc.get(k).push(sk); }
  for (const src of ["user", "plugin", "project", ...[...bySrc.keys()].filter((k) => !["user", "plugin", "project"].includes(k))]) {
    const items = bySrc.get(src);
    if (!items) continue;
    holder.append(el("h3", "", `From ${src}`));
    for (const sk of items) holder.append(skillCard(sk));
  }
  if (!list.length) holder.append(el("p", "muted", "No skills found."));
}

function skillCard(sk) {
  const c = el("div", "item");
  const head = el("div", "row");
  const badge = el("span", "tag " + (sk.verdict || "unknown"), sk.verdict || "unknown");
  head.append(el("span", "name", sk.name), badge);
  if (sk.missing?.length) head.append(el("span", "muted", `missing: ${sk.missing.join(", ")}`));
  const tok = [sk.desc_tokens != null ? `${fmtNum(sk.desc_tokens)} tokens always` : "", sk.body_tokens != null ? `${fmtNum(sk.body_tokens)} when used` : ""].filter(Boolean).join(", ");
  if (tok) head.append(el("span", "muted", tok));
  c.append(head);
  if (sk.description) c.append(el("div", "", short(sk.description, 300)));
  const msg = el("div", "error-text");
  const kinds = el("div", "kinds");
  for (const k of SKILL_KINDS) {
    const lab = el("label"), cb = el("input");
    cb.type = "checkbox";
    cb.checked = (sk.kinds || []).includes(k);
    cb.disabled = !sk.installed;
    if (sk.refused?.[k]) lab.title = sk.refused[k];
    cb.addEventListener("change", async () => {
      const want = SKILL_KINDS.filter((x) => x === k ? cb.checked : (sk.kinds || []).includes(x));
      msg.textContent = "";
      try { const r = await api("POST", `/skills/${encodeURIComponent(sk.name)}/kinds`, { kinds: want }); sk.kinds = r.kinds; }
      catch (e) { msg.textContent = String(e.message || e); }
      cb.checked = (sk.kinds || []).includes(k);
    });
    lab.append(cb, document.createTextNode(k.charAt(0).toUpperCase() + k.slice(1)));
    kinds.append(lab);
  }
  const row = el("div", "row");
  row.append(kinds);
  const act = (label, action, cls = "btn") => {
    const b = el("button", cls, label); b.type = "button";
    b.addEventListener("click", async () => {
      b.disabled = true; msg.textContent = "";
      try { await api("POST", `/skills/${encodeURIComponent(sk.name)}/${action}`); renderSettings(); }
      catch (e) { msg.textContent = String(e.message || e); b.disabled = false; }
    });
    row.append(b);
  };
  if (!sk.installed) act("Install", "install", "btn primary");
  else {
    if (sk.update_available) act("Update available", "update", "btn primary");
    act("Remove", "remove", "btn danger");
  }
  c.append(row, msg);
  return c;
}

async function endSession() {
  if (!state.current) return;
  try { state.current = await api("POST", `/sessions/${state.current.id}/end`); renderHeader(); await refresh(); }
  catch (e) { notice(`Could not end: ${e.message}`, "error"); }
}

// ---- boot -------------------------------------------------------------------
function boot() {
  if (!TOKEN) { showNoToken(); return; }
  $("app").hidden = false;
  $("composer").addEventListener("submit", (e) => { e.preventDefault(); send(); });
  $("input").addEventListener("input", autosize);
  $("input").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); send(); }
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && state.running && !$("new-dialog").open) { e.preventDefault(); stop(); }
  });
  $("new-btn").addEventListener("click", () => openNew());
  $("inbox-btn").addEventListener("click", () => { showPanel(state.panel === "inbox" ? null : "inbox"); $("sidebar").classList.remove("open"); });
  $("settings-btn").addEventListener("click", () => { showPanel(state.panel === "settings" ? null : "settings"); $("sidebar").classList.remove("open"); });
  $("end-btn").addEventListener("click", endSession);
  $("n-cancel").addEventListener("click", () => $("new-dialog").close());
  $("new-form").addEventListener("submit", createSession);
  document.querySelectorAll(".example").forEach((b) => b.addEventListener("click", () => openNew(b.textContent)));
  $("toggle-sidebar").addEventListener("click", () => {
    const open = $("sidebar").classList.toggle("open");
    $("toggle-sidebar").setAttribute("aria-expanded", String(open));
  });
  refresh();
  setInterval(refresh, 4000);
}

boot();
