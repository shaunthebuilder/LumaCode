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
      if (cur) { state.current = { ...cur, preview_base: state.current.preview_base }; renderHeader(); }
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
  for (const c of u.content || []) {
    if (c.type !== "diff" || typeof c.newText !== "string" || t.diffDone) continue;
    t.diffDone = true;
    t.node.append(diffView(c.oldText || "", c.newText));
  }
}

// ---- diff view --------------------------------------------------------------
function lineDiff(a, b) {
  const A = a ? a.split("\n") : [], B = b ? b.split("\n") : [];
  if (A.length && A[A.length - 1] === "") A.pop();
  if (B.length && B[B.length - 1] === "") B.pop();
  const n = A.length, m = B.length;
  if (n * m > 4e6) return [...A.map((x) => ["-", x]), ...B.map((x) => ["+", x])];
  const L = Array.from({ length: n + 1 }, () => new Uint32Array(m + 1));
  for (let i = n - 1; i >= 0; i--) for (let j = m - 1; j >= 0; j--)
    L[i][j] = A[i] === B[j] ? L[i + 1][j + 1] + 1 : Math.max(L[i + 1][j], L[i][j + 1]);
  const ops = []; let i = 0, j = 0;
  while (i < n && j < m) {
    if (A[i] === B[j]) { ops.push([" ", A[i]]); i++; j++; }
    else if (L[i + 1][j] >= L[i][j + 1]) ops.push(["-", A[i++]]);
    else ops.push(["+", B[j++]]);
  }
  while (i < n) ops.push(["-", A[i++]]);
  while (j < m) ops.push(["+", B[j++]]);
  return ops;
}

function unifiedLines(ops, ctx = 3) {
  const keep = ops.map(() => false);
  ops.forEach((o, k) => { if (o[0] !== " ") for (let d = -ctx; d <= ctx; d++) if (ops[k + d]) keep[k + d] = true; });
  const out = []; let gap = false;
  ops.forEach((o, k) => {
    if (keep[k]) { out.push(o); gap = false; }
    else if (!gap) { out.push(["@", "…"]); gap = true; }
  });
  return out;
}

function diffView(oldText, newText) {
  const ops = lineDiff(oldText, newText);
  const add = ops.filter((o) => o[0] === "+").length, del = ops.filter((o) => o[0] === "-").length;
  const d = el("details", "diff");
  d.append(el("summary", "", `Show changes (+${add} -${del})`));
  const pre = el("pre", "mono diff-body");
  const lines = unifiedLines(ops), CAP = 400;
  for (const [k, x] of lines.slice(0, CAP))
    pre.append(el("div", k === "+" ? "dl add" : k === "-" ? "dl del" : k === "@" ? "dl gap" : "dl", (k === "@" ? "" : k + " ") + x));
  if (lines.length > CAP) pre.append(el("div", "dl gap", `${lines.length - CAP} more lines`));
  d.append(pre);
  return d;
}

// ---- attachments ------------------------------------------------------------
const att = { items: [], pending: [] };
function fmtSize(n) { return n < 1024 ? n + " B" : n < 1048576 ? (n / 1024).toFixed(0) + " KB" : (n / 1048576).toFixed(1) + " MB"; }
function fileIcon(name) {
  const e = (name.split(".").pop() || "").toLowerCase();
  if (["png", "jpg", "jpeg", "gif", "webp", "svg", "heic", "bmp"].includes(e)) return "\u{1F5BC}";
  if (e === "pdf") return "\u{1F4D5}";
  if (["xlsx", "xls", "csv"].includes(e)) return "\u{1F4CA}";
  if (["pptx", "key"].includes(e)) return "\u{1F4FD}";
  if (["docx", "doc", "md", "txt"].includes(e)) return "\u{1F4C4}";
  return "\u{1F4CE}";
}
function uploading() { return att.items.some((i) => i.state === "up"); }
function syncSend() { $("send").disabled = !state.current || (!state.running && uploading()); }
function renderChips() {
  const box = $("chips"); box.replaceChildren(); box.hidden = !att.items.length;
  for (const it of att.items) {
    const c = el("span", "chip " + it.state);
    c.title = it.error ? `${it.name}: ${it.error}` : it.name;
    c.append(el("span", "chip-ic", fileIcon(it.name)), el("span", "chip-name", midTrunc(it.name, 28)),
      el("span", "chip-meta muted", it.state === "up" ? Math.round(it.pct) + "%" : it.state === "err" ? it.error : fmtSize(it.size)));
    const x = el("button", "chip-x", "\u00D7"); x.type = "button"; x.setAttribute("aria-label", "Remove " + it.name);
    x.addEventListener("click", () => { it.xhr?.abort(); att.items = att.items.filter((y) => y !== it); renderChips(); });
    c.append(x); box.append(c);
  }
  syncSend();
}
function uploadFile(file) {
  const it = { name: file.name || "pasted.png", size: file.size, state: "up", pct: 0 };
  att.items.push(it); renderChips();
  const fd = new FormData(); fd.append("file", file, it.name);
  const x = new XMLHttpRequest(); it.xhr = x;
  x.open("POST", `/sessions/${state.current.id}/attachments`);
  x.setRequestHeader("X-Luma-Token", TOKEN);
  x.upload.onprogress = (e) => { if (e.lengthComputable) { it.pct = 100 * e.loaded / e.total; renderChips(); } };
  return new Promise((res) => {
    x.onload = () => {
      let d = null; try { d = JSON.parse(x.responseText); } catch { /* not json */ }
      if (x.status === 200 && Array.isArray(d) && d[0]) { Object.assign(it, d[0], { state: "ok" }); }
      else { it.state = "err"; it.error = (d && d.error) || x.statusText || "upload failed"; }
      renderChips(); res();
    };
    x.onerror = () => { it.state = "err"; it.error = "network error"; renderChips(); res(); };
    x.onabort = () => res();
    x.send(fd);
  });
}
function addFiles(files) {
  files = [...files]; if (!files.length) return;
  if (!state.current) { att.pending.push(...files); openNew($("input").value); notice(`${files.length} file(s) will attach once the session exists`); return; }
  return Promise.all(files.map(uploadFile));
}
function sentChip(rel) {
  const name = rel.split("/").pop();
  const b = el("button", "chip ok"); b.type = "button"; b.title = rel;
  b.append(el("span", "chip-ic", fileIcon(name)), el("span", "chip-name", midTrunc(name, 28)));
  b.addEventListener("click", () => {
    const abs = (state.current?.dir || "").replace(/\/+$/, "") + "/" + rel;
    const e = (name.split(".").pop() || "").toLowerCase();
    const inPv = [...$("pv-list").options].some((o) => o.value === abs);
    if (inPv && (e === "pdf" || fileIcon(name) === "\u{1F5BC}")) { setPreviewOpen(true); pvSelect(abs); } else openPath(rel);
  });
  return b;
}
function bootAttachments() {
  $("attach-btn").addEventListener("click", () => $("file-input").click());
  $("file-input").addEventListener("change", (e) => { addFiles(e.target.files); e.target.value = ""; });
  $("input").addEventListener("paste", (e) => {
    const fs = [...(e.clipboardData?.files || [])];
    if (fs.length) { e.preventDefault(); addFiles(fs); }
  });
  const main = $("drop-overlay").parentElement; let depth = 0;
  const hasFiles = (e) => [...(e.dataTransfer?.types || [])].includes("Files");
  main.addEventListener("dragenter", (e) => { if (!hasFiles(e)) return; e.preventDefault(); depth++; $("drop-overlay").hidden = false; });
  main.addEventListener("dragover", (e) => { if (hasFiles(e)) e.preventDefault(); });
  main.addEventListener("dragleave", () => { if (--depth <= 0) { depth = 0; $("drop-overlay").hidden = true; } });
  main.addEventListener("drop", (e) => { if (!hasFiles(e)) return; e.preventDefault(); depth = 0; $("drop-overlay").hidden = true; addFiles(e.dataTransfer.files); });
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
      { const m = el("div", "msg user", ev.text || "");
        if (ev.attachments?.length) { const row = el("div", "chips sent"); for (const a of ev.attachments) row.append(sentChip(a)); m.append(row); }
        append(m); }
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
    case "artifact": onArtifact(ev); break;
    case "email": emailCard(ev); break;
    case "acp_ended": if (ev.reason) notice(`Agent stopped: ${short(ev.reason)}`); break;
    default: break;
  }
}

// ---- preview pane -----------------------------------------------------------
const pv = { items: [], sel: null, pages: [], zoom: 0 };

function pvRel(path) {
  const root = (state.current?.dir || "").replace(/\/+$/, "");
  return root && path.startsWith(root + "/") ? path.slice(root.length + 1) : path;
}
function pvUrl(path, ts) {
  const rel = pvRel(path);
  if (!state.current?.preview_base || rel.startsWith("/")) return "";
  return state.current.preview_base + rel.split("/").map(encodeURIComponent).join("/") + "?v=" + encodeURIComponent(ts || "");
}
function setPreviewOpen(on, remember = true) {
  $("preview").hidden = !on;
  $("app").classList.toggle("pv-on", on);
  $("preview-toggle").setAttribute("aria-expanded", String(on));
  if (remember) localStorage.setItem("luma-preview", on ? "open" : "closed");
}
function pvReset() {
  pv.items = []; pv.sel = null;
  $("preview-toggle").hidden = true;
  setPreviewOpen(false, false);
  $("pv-list").replaceChildren();
  $("pv-body").replaceChildren(el("p", "muted", "No artifacts yet."));
  $("pv-name").textContent = "";
}
function onArtifact(ev) {
  if (!ev.path) return;
  const first = pv.items.length === 0;
  pv.items = [ev, ...pv.items.filter((a) => a.path !== ev.path)];
  $("preview-toggle").hidden = false;
  const tool = (ev.source && state.view.tools.get(ev.source)) || [...state.view.tools.values()].pop();
  if (tool && !tool.node.querySelector(`.pv-link[data-path="${CSS.escape(ev.path)}"]`)) {
    const b = el("button", "pv-link", "Preview"); b.type = "button"; b.dataset.path = ev.path;
    b.setAttribute("aria-label", "Preview " + pvRel(ev.path));
    b.addEventListener("click", (e) => { e.preventDefault(); setPreviewOpen(true); pvSelect(ev.path); });
    tool.node.querySelector("summary").append(b);
  }
  if (first && state.live) setPreviewOpen(true);  // first artifact of the session arrived live
  else if (first && localStorage.getItem("luma-preview") === "open") setPreviewOpen(true, false);
  pvSelect(ev.path);
}
function pvSelect(path) {
  const a = pv.items.find((x) => x.path === path);
  if (!a) return;
  pv.sel = path;
  $("pv-list").replaceChildren(...pv.items.map((x) => {
    const o = el("option", "", `${pvRel(x.path)} (${x.kind})`); o.value = x.path; o.selected = x.path === path; return o;
  }));
  $("pv-name").textContent = pvRel(a.path);
  $("pv-name").title = a.path;
  $("pv-reload").hidden = a.kind !== "html";
  const body = $("pv-body");
  const pngs = (a.pngs || []).map((p) => pvUrl(p, a.ts)).filter(Boolean);
  pv.pages = pngs;
  if (a.kind === "html") {
    const f = document.createElement("iframe");
    f.setAttribute("sandbox", "allow-scripts allow-forms allow-modals");
    f.title = "Preview of " + pvRel(a.path);
    f.src = pvUrl(a.path, a.ts);
    body.replaceChildren(f);
  } else if (a.kind === "png") {
    const i = document.createElement("img"); i.src = pvUrl(a.path, a.ts); i.alt = pvRel(a.path);
    body.replaceChildren(i);
  } else if (!pngs.length) {
    body.replaceChildren(el("p", "muted", "No pages rendered yet."));
  } else {
    body.replaceChildren(...pngs.map((src, n) => {
      const label = (a.kind === "pptx" ? "Slide " : "Page ") + (n + 1);
      const i = document.createElement("img"); i.src = src; i.alt = label; i.loading = "lazy";
      if (a.kind !== "pptx") return i;
      const b = el("button", "thumb"); b.type = "button"; b.setAttribute("aria-label", "Enlarge " + label);
      b.append(i); b.addEventListener("click", () => pvZoom(n));
      return b;
    }));
  }
}
function pvZoom(n) {
  if (!pv.pages.length) return;
  pv.zoom = (n + pv.pages.length) % pv.pages.length;
  $("pv-zoom-img").src = pv.pages[pv.zoom];
  $("pv-zoom-img").alt = "Slide " + (pv.zoom + 1);
  $("pv-zoom-n").textContent = `${pv.zoom + 1} / ${pv.pages.length}`;
  if (!$("pv-zoom").open) $("pv-zoom").showModal();
}
async function openPath(path, reveal = false) {
  if (!state.current || !path) return;
  try { await api("POST", `/sessions/${state.current.id}/open`, { path, reveal }); }
  catch (e) { notice(`Could not open ${pvRel(path)}: ${e.message}`, "error"); }
}

function emailCard(ev) {
  closeBlocks();
  const c = el("div", "msg email-card");
  c.setAttribute("role", "group"); c.setAttribute("aria-label", "Email draft");
  c.append(el("p", "em-subj", ev.subject || "(no subject)"), el("div", "muted", "To: " + (ev.to || "")));
  const body = el("div", "em-body");
  body.innerHTML = DOMPurify.sanitize(ev.html || marked.parse(ev.body_md || ""));
  const foot = el("div", "em-foot");
  if (ev.words != null) foot.append(el("span", "muted", `${ev.words} words`));
  for (const i of ev.issues || []) foot.append(el("span", "chip warn", typeof i === "string" ? i : (i.msg || i.message || JSON.stringify(i))));
  const copy = el("button", "btn", "Copy"); copy.type = "button";
  copy.addEventListener("click", async () => {
    const text = ev.body_md || body.textContent;
    const html = DOMPurify.sanitize(ev.html || marked.parse(text));
    try {
      if (window.ClipboardItem && navigator.clipboard.write) {
        await navigator.clipboard.write([new ClipboardItem({ "text/html": new Blob([html], { type: "text/html" }),
                                                             "text/plain": new Blob([text], { type: "text/plain" }) })]);
      } else await navigator.clipboard.writeText(text);
    } catch { await navigator.clipboard.writeText(text); }
    copy.textContent = "Copied";
    setTimeout(() => { copy.textContent = "Copy"; }, 1500);
  });
  foot.append(copy);
  if (ev.path) {
    const o = el("button", "btn", "Open draft file"); o.type = "button";
    o.addEventListener("click", () => openPath(ev.path));
    foot.append(o);
  }
  c.append(body, foot);
  append(c);
}

function bootPreview() {
  $("preview-toggle").addEventListener("click", () => setPreviewOpen($("preview").hidden));
  $("pv-close").addEventListener("click", () => { setPreviewOpen(false); $("preview-toggle").focus(); });
  $("pv-list").addEventListener("change", (e) => pvSelect(e.target.value));
  $("pv-open").addEventListener("click", () => openPath(pv.sel));
  $("pv-reveal").addEventListener("click", () => openPath(pv.sel, true));
  $("pv-reload").addEventListener("click", () => { const f = $("pv-body").querySelector("iframe"); if (f) f.src = f.src; });
  $("pv-prev").addEventListener("click", () => pvZoom(pv.zoom - 1));
  $("pv-next").addEventListener("click", () => pvZoom(pv.zoom + 1));
  $("pv-zoom-close").addEventListener("click", () => $("pv-zoom").close());
  $("pv-zoom").addEventListener("keydown", (e) => {
    if (e.key === "ArrowLeft") { e.preventDefault(); pvZoom(pv.zoom - 1); }
    if (e.key === "ArrowRight") { e.preventDefault(); pvZoom(pv.zoom + 1); }
  });
  $("pv-body").addEventListener("keydown", (e) => {
    const t = [...$("pv-body").querySelectorAll("button.thumb")];
    const i = t.indexOf(document.activeElement);
    if (!t.length || (e.key !== "ArrowDown" && e.key !== "ArrowUp" && e.key !== "ArrowRight" && e.key !== "ArrowLeft")) return;
    e.preventDefault();
    const n = i < 0 ? 0 : Math.max(0, Math.min(t.length - 1, i + (e.key === "ArrowDown" || e.key === "ArrowRight" ? 1 : -1)));
    t[n].focus(); t[n].scrollIntoView({ block: "nearest" });
  });
}

// ---- session open / stream --------------------------------------------------
async function openSession(id) {
  if (state.ws) { state.ws.onclose = null; state.ws.close(); state.ws = null; }
  showPanel(null);
  state.retry = 0; $("reconnect").hidden = true;
  state.current = await api("GET", `/sessions/${id}`);
  state.view = newView();
  state.live = false;
  state.next = 0;
  setRunning(state.current.status === "busy");
  transcript().replaceChildren($("empty"));
  pvReset();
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
  if (uploading()) return;
  const text = $("input").value.trim();
  const attachments = att.items.filter((i) => i.state === "ok").map((i) => i.path);
  if (!text && !attachments.length) return;
  $("input").value = "";
  att.items = []; renderChips();
  autosize();
  setRunning(true);
  try { await api("POST", `/sessions/${state.current.id}/prompt`, attachments.length ? { text, attachments } : { text }); }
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
    const queued = att.pending.splice(0);
    if (queued.length) await addFiles(queued);
    if (prompt || queued.length) { $("input").value = prompt; await send(); }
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
  try { state.current = { ...(await api("POST", `/sessions/${state.current.id}/end`)), preview_base: state.current.preview_base }; renderHeader(); await refresh(); }
  catch (e) { notice(`Could not end: ${e.message}`, "error"); }
}

// ---- boot -------------------------------------------------------------------
function boot() {
  if (!TOKEN) { showNoToken(); return; }
  $("app").hidden = false;
  $("composer").addEventListener("submit", (e) => { e.preventDefault(); send(); });
  bootAttachments();
  $("input").addEventListener("input", autosize);
  $("input").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); send(); }
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && state.running && !$("new-dialog").open) { e.preventDefault(); stop(); }
  });
  bootPreview();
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
