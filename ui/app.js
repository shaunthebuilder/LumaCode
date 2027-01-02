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
  if (!r.ok) throw Object.assign(new Error((data && data.error) || data || r.statusText), { data });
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
  if (state.current?.chat && p.replace(/\/+$/, "") === d) return "this chat";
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
  panel: null,          // "inbox" | "settings" | "self" | null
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

const rel = (iso) => {
  const s = Math.max(0, (Date.now() - Date.parse(iso)) / 1000);
  return isNaN(s) ? "" : s < 60 ? "now" : s < 3600 ? `${Math.floor(s / 60)}m` : s < 86400 ? `${Math.floor(s / 3600)}h` : `${Math.floor(s / 86400)}d`;
};
const touched = (s) => s.last || s.created || "";  // chats sort by their last message, not when they were made
const byNewest = (a, b) => touched(b).localeCompare(touched(a));

function sessionRow(s) {
  const b = el("button", "session-row");
  b.type = "button";
  b.title = s.chat ? displayTitle(s) : `${displayTitle(s)}\n${tildify(s.dir)}`;
  if (state.current && state.current.id === s.id) b.setAttribute("aria-current", "true");
  const st = sessionStatus(s);
  b.append(el("span", "t", displayTitle(s)));
  if (runLive(s.run) && s.run.minutes) b.append(el("span", "when", runLeft(s.run)));
  if (st === "running" || st === "approval" || st === "error") {
    const dot = el("span", "dot " + st);
    dot.setAttribute("role", "img"); dot.setAttribute("aria-label", STATUS_LABEL[st]); dot.title = STATUS_LABEL[st];
    b.append(dot);
  } else b.append(el("span", "when", rel(touched(s))));
  if (st === "ended") b.classList.add("ended");
  b.addEventListener("click", () => { openSession(s.id); $("sidebar").classList.remove("open"); });
  b.addEventListener("dblclick", () => renameSession(s, b.querySelector(".t")));
  // The delete button sits in the row's left indent, so showing it never shifts the title.
  const wrap = el("div", "session-item"); wrap.dataset.sid = s.id;
  const del = el("button", "row-del"); del.type = "button";
  del.setAttribute("aria-label", `Delete ${displayTitle(s)}`); del.title = "Delete";
  del.innerHTML = '<svg viewBox="0 0 16 16" width="13" height="13" aria-hidden="true"><path d="M3 4.5h10M6.5 4.5V3h3v1.5M4.5 4.5l.6 8.5h5.8l.6-8.5M7 7v4M9 7v4" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round"/></svg>';
  del.addEventListener("click", (e) => { e.stopPropagation(); deleteSession(s); });
  wrap.append(b, del);
  return wrap;
}

// Double-click a title to rename it. The daemon collapses spaces and keeps at most 120 characters.
function renameSession(s, span) {
  if (!span || span.querySelector("input")) return;
  const text = span.textContent;
  const input = el("input", "rename-in");
  input.value = s.title || "";
  input.placeholder = text;
  input.maxLength = 120;
  input.setAttribute("aria-label", `Rename ${text || "chat"}`);
  span.replaceChildren(input);
  let done = false;
  const finish = (save) => { if (done) return; done = true; save ? saveTitle(s, input.value) : (renderSidebar(), renderHeader()); };
  input.addEventListener("keydown", (e) => { e.stopPropagation(); if (e.key === "Enter") finish(true); else if (e.key === "Escape") finish(false); });
  input.addEventListener("blur", () => finish(true));
  input.focus(); input.select();
}
async function saveTitle(s, text) {
  try {
    const u = await api("POST", `/sessions/${encodeURIComponent(s.id)}/config`, { title: String(text || "").trim().slice(0, 120) });
    const i = state.sessions.findIndex((x) => x.id === s.id);
    if (i >= 0) state.sessions[i] = u;
    if (state.current?.id === s.id) state.current = u;
  } catch (e) { toast(`Could not rename: ${e.message || e}`, "error"); }
  renderSidebar(); renderHeader();
}

// Deleting waits a few seconds so Undo can cancel it; the daemon then erases the chat's own files for good.
const pendingDel = new Map();  // session id -> timer
function sendDelete(id) {
  pendingDel.delete(id);
  return api("DELETE", `/sessions/${encodeURIComponent(id)}`);
}
function deleteLater(id, ms) {
  pendingDel.set(id, setTimeout(() => sendDelete(id).catch((e) => { toast(`Could not delete: ${e.message || e}`, "error"); refresh(); }), ms));
}
function undoDelete(ids) {
  for (const id of ids) { clearTimeout(pendingDel.get(id)); pendingDel.delete(id); }
  refresh();
}
function deleteSession(s) {
  if (sessionStatus(s) === "running") { toast("Stop this task before deleting it", "error"); return; }
  deleteLater(s.id, 6000);
  state.sessions = state.sessions.filter((x) => x.id !== s.id);
  if (state.current?.id === s.id) goHome();
  else renderSidebar();
  toast(`Deleted “${short(displayTitle(s), 40)}”${s.chat ? " and every file it made" : ""}`, "", { label: "Undo", run: () => undoDelete([s.id]) }, 6000);
}
const projectSessions = (p) => state.sessions.filter((s) => !s.chat && !s.self && s.dir === p.dir);
function deleteProject(p, name) {
  const all = projectSessions(p), ids = all.map((s) => s.id);
  if (all.some((s) => s.status === "busy" || sessionStatus(s) === "approval" || runLive(s.run))) { toast(`Stop the task running in ${name} first`, "error"); return; }
  const n = all.filter((s) => !isOldStep(s)).length;  // the hidden old loop steps go too, but nobody saw them
  for (const id of ids) deleteLater(id, 8000);
  state.sessions = state.sessions.filter((s) => !ids.includes(s.id));
  if (ids.includes(state.current?.id)) goHome();
  else { renderSidebar(); $("new-btn").focus(); }
  toast(`Deleted "${name}" and its ${n === 1 ? "chat" : `${n} chats`}. The folder is still on your disk.`, "", { label: "Undo", run: () => undoDelete(ids) }, 8000);
}
window.addEventListener("pagehide", () => {
  for (const [id, timer] of pendingDel) {
    clearTimeout(timer);
    fetch(`/sessions/${encodeURIComponent(id)}`, { method: "DELETE", headers: { "X-Luma-Token": TOKEN }, keepalive: true });
  }
  pendingDel.clear();
});

// min: test runs are temp folders or the battery runner's "battery " sessions; they stay off the sidebar and search.
// Delete (hover a row) is the general fix for any other clutter.
function isTestDir(dir, sessions) {
  if (/^\/(private\/)?(tmp|var\/folders)\//.test(dir)) return true;
  const ss = sessions || state.sessions.filter((s) => s.dir === dir);
  return ss.length > 0 && ss.every((s) => (s.title || "").startsWith("battery ") || s.title === "loop");
}
const PROJECT_SHOW = 5;
const sideState = JSON.parse(localStorage.getItem("luma-side") || '{"closed":{},"more":{}}');
const saveSide = () => localStorage.setItem("luma-side", JSON.stringify(sideState));
// Up to 0.3 each step of a loop ran as its own session titled "loop". They stay out of the list.
const isOldStep = (s) => s.title === "loop";

function renderSidebar() {
  const list = $("session-list"), at = list.scrollTop, was = list.contains(document.activeElement) ? document.activeElement : null;
  const keep = was && { id: was.closest("[data-sid]")?.dataset.sid, dir: was.dataset.dir, cls: was.className, text: was.textContent };
  drawSidebar(list);
  pulse.drawn = performance.now();
  list.scrollTop = at;
  if (!keep) return;
  const same = [...list.querySelectorAll("button, summary")].filter((b) => b.className === keep.cls);
  (keep.id ? same.find((b) => b.closest("[data-sid]")?.dataset.sid === keep.id)
    : keep.dir ? same.find((b) => b.dataset.dir === keep.dir) : same.find((b) => b.textContent === keep.text))?.focus({ preventScroll: true });
}

function drawSidebar(list) {
  list.replaceChildren(...selfSide());
  const projects = new Map();
  const touch = (dir, t) => {
    if (!projects.has(dir)) projects.set(dir, { dir, last: "", sessions: [] });
    const p = projects.get(dir); if ((t || "") > p.last) p.last = t || "";
    return p;
  };
  for (const s of state.sessions) { if (!s.self && !s.chat && !isOldStep(s)) touch(s.dir, touched(s)).sessions.push(s); }
  const all = [...projects.values()].sort((a, b) => b.last.localeCompare(a.last));
  const names = projectNames(all.map((p) => p.dir));
  const monthAgo = new Date(Date.now() - 30 * 86400e3).toISOString();
  const isTest = (p) => isTestDir(p.dir, p.sessions);
  const recent = all.filter((p) => !isTest(p) && (p.last >= monthAgo || p.sessions.some((s) => sessionStatus(s) === "running")));
  const older = all.filter((p) => !isTest(p) && !recent.includes(p));
  const chats = { dir: "chats", chat: true, sessions: state.sessions.filter((s) => s.chat && !s.self && !isTestDir("", [s])) };
  const group = (p) => {
    const name = p.chat ? "Chats" : names.get(p.dir);
    const g = el("section", "project");
    const closed = !!sideState.closed[p.dir];
    const head = el("div", "project-head");
    const tog = el("button", "project-toggle"); tog.type = "button";
    tog.setAttribute("aria-expanded", String(!closed)); if (!p.chat) tog.title = tildify(p.dir);
    tog.innerHTML = '<svg class="chev" viewBox="0 0 12 12" width="10" height="10" aria-hidden="true"><path d="M4.5 3l3 3-3 3" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/></svg>';
    tog.append(el("span", "pn", name));
    tog.addEventListener("click", () => { sideState.closed[p.dir] = !closed || undefined; saveSide(); renderSidebar(); });
    const add = el("button", "project-add"); add.type = "button";
    add.title = p.chat ? "New chat" : `New task in ${name}`; add.setAttribute("aria-label", add.title);
    add.innerHTML = '<svg viewBox="0 0 16 16" width="13" height="13" aria-hidden="true"><path d="M8 3v10M3 8h10" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/></svg>';
    add.addEventListener("click", () => goHome(p.chat ? undefined : p.dir));
    head.append(tog, add); g.append(head);
    if (!p.chat) {
      const dots = el("button", "project-add project-more"); dots.type = "button";
      dots.title = `Actions for ${name}`; dots.setAttribute("aria-label", dots.title); dots.setAttribute("aria-haspopup", "menu");
      dots.innerHTML = '<svg viewBox="0 0 16 16" width="13" height="13" aria-hidden="true"><path d="M3.5 8h.01M8 8h.01M12.5 8h.01" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"/></svg>';
      tog.dataset.dir = add.dataset.dir = dots.dataset.dir = p.dir;  // fmClose finds the button again after a redraw
      const under = (b) => { const r = b.getBoundingClientRect(); projectMenu(p, name, b, r.left, r.bottom + 2); };
      dots.addEventListener("click", () => under(dots));
      head.addEventListener("contextmenu", (e) => { e.preventDefault(); projectMenu(p, name, e.target.closest("button") || tog, e.clientX, e.clientY); });
      head.addEventListener("keydown", (e) => {
        if (e.key === "ContextMenu" || (e.key === "F10" && e.shiftKey)) { e.preventDefault(); e.stopPropagation(); under(e.target.closest("button") || tog); }
      });
      head.append(dots);
    }
    if (closed) return g;
    const live = (x) => sessionStatus(x) === "running" ? 1 : 0;
    const rows = [...p.sessions].sort((a, b) => (p.chat ? 0 : live(b) - live(a)) || touched(b).localeCompare(touched(a)));
    const showAll = !!sideState.more[p.dir];
    const shown = showAll ? rows : rows.slice(0, PROJECT_SHOW);
    for (const r of shown) g.append(sessionRow(r));
    if (rows.length > PROJECT_SHOW) {
      const more = el("button", "more-link", showAll ? "Show less" : `Show ${rows.length - PROJECT_SHOW} more`); more.type = "button";
      more.addEventListener("click", () => { sideState.more[p.dir] = !showAll || undefined; saveSide(); renderSidebar(); });
      g.append(more);
    }
    return g;
  };
  list.append(group(chats));
  if (recent.length || older.length) list.append(el("div", "side-h", "Projects"));
  else if (!chats.sessions.length) list.append(el("p", "side-empty", "Nothing here yet. Describe a task on the home screen to start."));
  for (const p of recent) list.append(group(p));
  const fold = (label, items, key) => {
    if (!items.length) return;
    const d = el("details", "older"); d.open = list.dataset[key] === "1";
    d.addEventListener("toggle", () => { list.dataset[key] = d.open ? "1" : "0"; });
    d.append(el("summary", "", `${label} (${items.length})`), ...items.map(group));
    list.append(d);
  };
  fold("Older projects", older, "olderOpen");
}

// ---- toasts -----------------------------------------------------------------
function toast(text, kind = "", action = null, ms = 3000) {
  const t = el("div", "toast " + kind, text);
  if (action) {
    const b = el("button", "toast-act", action.label); b.type = "button";
    b.addEventListener("click", () => { action.run(); t.remove(); });
    t.classList.add("has-act"); t.append(b);
  }
  $("toasts").append(t);
  setTimeout(() => { t.classList.add("out"); setTimeout(() => t.remove(), 200); }, ms);
}

// ---- theme ------------------------------------------------------------------
function applyTheme(t = localStorage.getItem("luma-theme") || "system") {
  const root = document.documentElement;
  if (t === "system") delete root.dataset.theme; else root.dataset.theme = t;
  $("hl-light").media = t === "system" ? "(prefers-color-scheme: light)" : t === "light" ? "all" : "not all";
  $("hl-dark").media = t === "system" ? "(prefers-color-scheme: dark)" : t === "dark" ? "all" : "not all";
}
function setTheme(t) { localStorage.setItem("luma-theme", t); applyTheme(t); }
function isDark() {
  const t = document.documentElement.dataset.theme;
  return t ? t === "dark" : matchMedia("(prefers-color-scheme: dark)").matches;
}

// ---- home screen ------------------------------------------------------------
// True when the click started inside an element with this class. Uses the path at dispatch time, because a
// menu item can replace itself (New project turns into a name field) before the document sees the click.
const inside = (e, cls) => e.composedPath().some((n) => n.classList?.contains(cls));
// Keeps a home menu inside the window: upward when there is more room there, never taller than that room, nudged in from the right edge.
function popPlace(m, anchor) {
  if (m.closest("#composer")) return;  // the chat's menus always open upward (app.css)
  m.classList.remove("flip"); m.style.maxHeight = m.style.transform = "";
  const a = anchor.getBoundingClientRect(), below = innerHeight - a.bottom - 16, above = a.top - 16;
  const up = m.offsetHeight > below && above > below;
  m.classList.toggle("flip", up);
  m.style.maxHeight = Math.min(360, Math.max(120, up ? above : below)) + "px";
  const over = m.getBoundingClientRect().right - (innerWidth - 12);
  if (over > 0) m.style.transform = `translateX(${-over}px)`;
}
function popOpen(m, b) {
  m.hidden = false; b.setAttribute("aria-expanded", "true"); popPlace(m, b);
  (m.querySelector('[aria-checked="true"]') || m.querySelector(".pop-item"))?.focus();
}
function popKeys(m, b, close) {
  m.addEventListener("keydown", (e) => {
    const items = [...m.querySelectorAll(".pop-item")], at = items.indexOf(document.activeElement);
    if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); items[(at + (e.key === "ArrowDown" ? 1 : -1) + items.length) % items.length]?.focus(); }
    else if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); close(); b.focus(); }
    else if (e.key === "Tab") close();
  });
  b.addEventListener("keydown", (e) => { if (e.key === "ArrowDown") { e.preventDefault(); b.click(); } });
}
function syncHome() {
  const on = !state.current && !state.panel;
  $("home").hidden = !on;
  document.querySelector(".main").classList.toggle("at-home", on);
  if (on) renderHome();
}
function renderHome() {
  const n = state.pending.size;
  $("home-approvals").hidden = !n;
  $("home-approvals").textContent = `${n} approval${n === 1 ? "" : "s"} waiting for you. Review`;
  syncDirLabel();
}
function renderHomeChips() {
  const box = $("h-chips"); box.replaceChildren(); box.hidden = !att.pending.length;
  for (const f of att.pending) {
    const c = el("span", "chip");
    c.append(fileIcon(f.name), el("span", "chip-name", midTrunc(f.name || "pasted.png", 28)), el("span", "chip-meta muted", fmtSize(f.size)));
    const x = el("button", "chip-x", "×"); x.type = "button"; x.setAttribute("aria-label", "Remove " + f.name);
    x.addEventListener("click", () => { att.pending = att.pending.filter((y) => y !== f); renderHomeChips(); });
    c.append(x); box.append(c);
  }
}
function bootHome() {
  $("h-attach").addEventListener("click", () => $("file-input").click());
  $("h-input").addEventListener("keydown", (e) => {
    // Enter starts, as in the chat; keyCode 229 is an input method (Hindi, Japanese...) still composing a word
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing && e.keyCode !== 229) { e.preventDefault(); if (!$("h-start").disabled) startFromHome(); }
  });
  $("h-input").addEventListener("paste", (e) => { const f = [...(e.clipboardData?.files || [])]; if (f.length) { e.preventDefault(); addFiles(f); } });
  $("home-form").addEventListener("submit", (e) => { e.preventDefault(); startFromHome(); });
  $("home-approvals").addEventListener("click", () => showPanel("inbox"));
  skillMenu($("h-input"));
  bootFolder();
}
function titleFrom(text) {
  const words = text.replace(/(?:^|\s)[\/@][\w-]+/g, " ").replace(/\s+/g, " ").trim().split(" ");
  return (words.slice(0, 7).join(" ").replace(/[.,:;]$/, "") + (words.length > 7 ? "…" : "")) || "Untitled";
}
async function newProject(name) {
  const r = await api("POST", "/projects", { name });
  return r.dir;
}
let makeFolder = false;  // set by the "Create it" offer, so the next send asks for the folder to be made
async function startFromHome() {
  const text = $("h-input").value.trim();
  let dir = $("h-dir").value.trim();
  const err = $("h-error"); err.hidden = true;
  if (!loopTimeOk("h")) { $("h-mm").focus(); return; }
  const opts = runOpts("h"), ask = opts.goal || opts.loop || opts.ultra ? stripRun(text) : text;
  if (!ask && (text || !att.pending.length)) { err.textContent = "Say what you would like to make."; err.hidden = false; $("h-input").focus(); return; }
  $("h-start").disabled = true;
  try {
    if (dir.startsWith("~") && state.home) dir = state.home.replace(/\/+$/, "") + dir.slice(1);
    const pref = modelPref(), now = pickCur("h");  // what the button shows, when something was picked
    const s = await api("POST", "/sessions", { dir: dir || undefined, title: titleFrom(ask),
                                               make: makeFolder || undefined,
                                               model: (pref.model && now.model) || undefined, effort: (pref.effort && now.effort) || undefined });
    makeFolder = false;
    $("h-input").value = ""; clearRun("h");
    await refresh();
    await openSession(s.id);
    const queued = att.pending.splice(0); renderHomeChips();
    await firstMessage(s.id, ask, queued, opts);
  } catch (e) {
    makeFolder = false;
    if (e.data?.missing) {  // a folder that isn't there: say which, and offer to make it
      err.textContent = e.message || "No folder there."; err.hidden = false;
      toast(short(e.data.missing, 70), "error", { label: "Create it", run: () => { makeFolder = true; startFromHome(); } }, 8000);
      return;
    }
    err.textContent = `Could not start: ${e.message || e}`; err.hidden = false; toast("Could not start the task", "error");
  } finally { $("h-start").disabled = false; }
}
function goHome(dir) {
  keepBox(); state.opening = null;
  if (state.ws) { state.ws.onclose = null; state.ws.close(); state.ws = null; }
  state.current = null; state.running = false;
  pvReset(); setPreviewOpen(false, false); setPlan(null); setGauge(0);
  $("reconnect").hidden = true;
  $("h-dir").value = typeof dir === "string" ? dir : "";  // a new task has no folder until one is picked
  showPanel(null); renderHeader(); renderSidebar();
  $("sidebar").classList.remove("open");
  $("h-input").focus();
}
window.lumaNewSession = goHome;

// ---- home folder picker -----------------------------------------------------
const FOLDER_ICON = '<svg viewBox="0 0 24 24" width="15" height="15" aria-hidden="true"><path d="M3 6.5A1.5 1.5 0 014.5 5H9l2 2.5h8.5A1.5 1.5 0 0121 9v8.5a1.5 1.5 0 01-1.5 1.5h-15A1.5 1.5 0 013 17.5z" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round"/></svg>';
// Folder names, with the parent added where two projects share a name.
function projectNames(dirs) {
  const parts = new Map(dirs.map((d) => [d, d.replace(/\/+$/, "").split("/").filter(Boolean)]));
  const out = new Map();
  for (const d of dirs) {
    let n = 1, name = "";
    for (; n <= 4; n++) {  // add parent folders until the name is unique among the projects
      name = parts.get(d).slice(-n).join("/");
      if (!dirs.some((o) => o !== d && parts.get(o).slice(-n).join("/") === name)) break;
    }
    out.set(d, name);
  }
  return out;
}
function syncDirLabel() {
  const v = $("h-dir").value.trim(), lab = $("h-dir-label"), b = $("h-dir-btn");
  lab.textContent = v ? basename(v) : "No folder";
  const n = v ? basename(v) : "";  // a long name would have to be cut here; the button below shows it whole
  $("greeting").textContent = n && n.length <= 30 ? `What should we make in ${n}?` : "What should we make?";
  b.title = v ? tildify(v) : "This chat has no folder. Pick one to work on files";
  b.setAttribute("aria-label", v ? `Project folder: ${tildify(v)}. Change` : "Project folder: none. Change");
}
function setDir(d) { $("h-dir").value = d; syncDirLabel(); }
function pickNative() {
  const h = window.webkit?.messageHandlers?.luma;
  if (!h) return false;
  window.lumaFolderPicked = (p) => { if (p) setDir(p); $("h-input").focus(); };
  h.postMessage({ type: "pickFolder" });
  return true;
}
function folderMenu(open) {
  const m = $("h-dir-menu"), b = $("h-dir-btn");
  if (!open) { m.hidden = true; b.setAttribute("aria-expanded", "false"); return; }
  const dirs = [...new Set(state.sessions.filter((s) => !s.chat && !s.self).sort(byNewest).map((s) => s.dir))].filter((d) => !isTestDir(d)).slice(0, 5);
  const names = projectNames(dirs);
  const item = (icon, label, sub, fn, cls = "") => {
    const x = el("button", "pop-item " + cls); x.type = "button"; x.setAttribute("role", "menuitem"); x.tabIndex = -1;
    const ic = el("span", "pi-ic"); ic.innerHTML = icon;
    const txt = el("span", "pi-text"); txt.append(el("span", "pi-label", label)); if (sub) txt.append(el("span", "pi-sub", sub));
    x.append(ic, txt);
    x.addEventListener("click", () => { folderMenu(false); fn(); });
    return x;
  };
  const cur = $("h-dir").value.trim();
  const none = item('<svg viewBox="0 0 16 16" width="15" height="15" aria-hidden="true"><path d="M3 3.5h10v7H7.5L5 13v-2.5H3z" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linejoin="round"/></svg>',
    "No folder", "Just a chat: answers and drafts appear here, nothing is saved as a file", () => { setDir(""); b.focus(); }, "wrap");
  if (!cur) none.setAttribute("aria-current", "true");
  const kids = [
    none,
    item('<svg viewBox="0 0 16 16" width="15" height="15" aria-hidden="true"><path d="M8 3v10M3 8h10" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/></svg>',
      "New project…", "Name it; LumaCode makes the folder in ~/LumaCode", newProjectForm),
    item(FOLDER_ICON, "Choose a folder…", "Any folder on this Mac, or make one", () => { if (!pickNative()) editFolder(); }),
  ];
  if (!window.webkit?.messageHandlers?.luma) kids.pop(), kids.push(item(FOLDER_ICON, "Type a folder path…", "", editFolder));
  if (dirs.length) kids.push(el("div", "pop-sep"), el("div", "pop-h", "Recent"));
  for (const d of dirs) {
    const it = item(FOLDER_ICON, names.get(d), midTrunc(tildify(d.replace(/\/+[^/]+\/*$/, "")), 40), () => { setDir(d); b.focus(); });
    it.title = tildify(d);
    if (d === cur) it.setAttribute("aria-current", "true");
    kids.push(it);
  }
  m.replaceChildren(...kids);
  popOpen(m, b);
}
function newProjectForm() {
  const m = $("h-dir-menu"), b = $("h-dir-btn");
  const f = el("form", "pop-form");
  const lab = el("label", "pi-label", "Project name");
  const i = el("input"); i.id = "np-name"; i.placeholder = "e.g. Science fair deck"; i.autocomplete = "off"; lab.htmlFor = "np-name";
  const go = el("button", "btn primary", "Create"); go.type = "submit";
  const msg = el("p", "error-text"); msg.hidden = true;
  f.append(lab, i, go, msg);
  f.addEventListener("submit", async (e) => {
    e.preventDefault(); e.stopPropagation();  // this form sits inside the home form; don't start a task
    if (!i.value.trim()) { i.focus(); return; }
    go.disabled = true;
    try { setDir(await newProject(i.value.trim())); folderMenu(false); $("h-input").focus(); toast("Project folder created"); }
    catch (err) { msg.textContent = String(err.message || err); msg.hidden = false; go.disabled = false; }
  });
  f.addEventListener("keydown", (e) => { if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); folderMenu(false); b.focus(); } });
  m.replaceChildren(f); m.hidden = false; b.setAttribute("aria-expanded", "true"); popPlace(m, b); i.focus();
}
function editFolder() {
  const i = $("h-dir"); $("h-dir-btn").hidden = true; i.hidden = false;
  if (i.value) i.value = tildify(i.value);
  i.focus(); i.select();
}
function doneFolder(keep) {
  const i = $("h-dir");
  if (!keep) i.value = i.dataset.prev || "";
  i.hidden = true; $("h-dir-btn").hidden = false;
  syncDirLabel();
}
function bootFolder() {
  const b = $("h-dir-btn"), m = $("h-dir-menu"), i = $("h-dir");
  b.addEventListener("click", () => folderMenu(m.hidden));
  popKeys(m, b, () => folderMenu(false));
  document.addEventListener("click", (e) => { if (!m.hidden && !inside(e, "h-folder")) folderMenu(false); });
  i.addEventListener("focus", () => { i.dataset.prev = i.value; });
  i.addEventListener("keydown", (e) => {
    if (e.key === "Enter") { e.preventDefault(); doneFolder(true); $("h-dir-btn").focus(); }
    else if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); doneFolder(false); }
  });
  i.addEventListener("blur", () => doneFolder(true));
}

// ---- skill picker: type / or @ in a prompt box -------------------------------
state.skills = null;
async function loadSkills() {
  try { state.skills = (await api("GET", "/skills")).filter((s) => s.installed); } catch { state.skills = state.skills || []; }
}
const COMMANDS = [{ name: "goal", description: "Keep working until everything you asked for is there" },
  { name: "loop", description: "Keep working for as long as you say" }];
function skillMenu(ta) {
  const wrap = ta.parentElement;
  const m = el("div", "pop skill-menu"); m.setAttribute("role", "listbox"); m.hidden = true;
  m.setAttribute("aria-label", "Skills");
  wrap.classList.add("pop-anchor"); wrap.append(m);
  const st = { items: [], sel: 0, at: -1 };
  const close = () => { m.hidden = true; st.at = -1; ta.removeAttribute("aria-activedescendant"); };
  const pick = (sk) => {
    const end = ta.selectionStart, before = ta.value.slice(0, st.at), after = ta.value.slice(end);
    ta.value = `${before}/${sk.name} ${after.replace(/^\s+/, "")}`;
    const pos = before.length + sk.name.length + 2;
    ta.setSelectionRange(pos, pos); close(); ta.focus();
    ta.dispatchEvent(new Event("input"));
  };
  const draw = () => {
    m.replaceChildren(...st.items.map((sk, i) => {
      const x = el("div", "pop-item skill-item"); x.id = `${ta.id}-sk-${i}`; x.setAttribute("role", "option");
      x.setAttribute("aria-selected", String(i === st.sel));
      const txt = el("span", "pi-text");
      txt.append(el("span", "pi-label", "/" + sk.name), el("span", "pi-sub", short(sk.description || "", 90)));
      x.append(txt);
      if (sk.enabled === false) x.append(el("span", "pi-tag", "off"));
      x.addEventListener("mousedown", (e) => { e.preventDefault(); pick(sk); });
      return x;
    }));
    if (!st.items.length) m.append(el("div", "pop-empty", state.skills ? "No skill matches" : "Loading skills…"));
    popPlace(m, wrap);
    ta.setAttribute("aria-activedescendant", `${ta.id}-sk-${st.sel}`);
    m.querySelector('[aria-selected="true"]')?.scrollIntoView({ block: "nearest" });
  };
  const update = () => {
    const pre = ta.value.slice(0, ta.selectionStart);
    const hit = pre.match(/(?:^|\s)([\/@])([\w-]*)$/);
    if (!hit) { close(); return; }
    st.at = pre.length - hit[2].length - 1;
    if (!state.skills) loadSkills().then(() => { if (!m.hidden) update(); });  // goal and loop show at once
    const q = hit[2].toLowerCase();
    const cmds = COMMANDS.filter((c) => c.name.startsWith(q));
    st.items = [...cmds, ...(state.skills || []).filter((s) => !q || s.name.toLowerCase().includes(q) || (s.description || "").toLowerCase().includes(q))
      .sort((a, b) => (b.name.toLowerCase().startsWith(q) - a.name.toLowerCase().startsWith(q)) || a.name.localeCompare(b.name))].slice(0, 8);
    st.sel = Math.min(st.sel, Math.max(0, st.items.length - 1));
    m.hidden = false; draw();
  };
  ta.addEventListener("input", () => { st.sel = 0; update(); });
  ta.addEventListener("click", update);
  ta.addEventListener("blur", () => setTimeout(close, 120));
  // capture on the wrapper so these keys win over the box's own Enter-to-send handlers
  wrap.addEventListener("keydown", (e) => {
    if (e.target !== ta || m.hidden) return;
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault(); e.stopPropagation();
      if (st.items.length) { st.sel = (st.sel + (e.key === "ArrowDown" ? 1 : -1) + st.items.length) % st.items.length; draw(); }
    } else if ((e.key === "Enter" || e.key === "Tab") && st.items.length && !e.metaKey && !e.ctrlKey) {
      e.preventDefault(); e.stopPropagation(); pick(st.items[st.sel]);
    } else if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); close(); }
  }, true);
}

// ---- goal and loop ----------------------------------------------------------
const svgIcon = (d, size = 14) => {
  const s = document.createElementNS("http://www.w3.org/2000/svg", "svg"), q = document.createElementNS("http://www.w3.org/2000/svg", "path");
  for (const [k, v] of [["viewBox", "0 0 16 16"], ["width", size], ["height", size], ["aria-hidden", "true"]]) s.setAttribute(k, v);
  for (const [k, v] of [["d", d], ["fill", "none"], ["stroke", "currentColor"], ["stroke-width", "1.6"], ["stroke-linecap", "round"], ["stroke-linejoin", "round"]]) q.setAttribute(k, v);
  s.append(q); return s;
};
const ICON = { ok: "M3.5 8.5l3 3 6-7" };

// Goal and loop in the composers. Either button switches one on; so do the words of the message (runWords), until the
// user clicks it off. A loop always needs a time: it starts at 30 minutes, every time.
const LOOP_MIN = 5, LOOP_MAX = 1440, LOOP_START = 30, LOOP_PRESETS = [15, 30, 60, 120, 240];
const fmtMin = (m) => { m = Math.round(m); return m < 60 ? `${m} min` : m % 60 ? `${Math.floor(m / 60)} h ${m % 60} min` : `${m / 60} h`; };
// runWords:start (tests/test_composer.py runs this part on its own)
const RUN_TIME = String.raw`(?:(\d+(?:\.\d+)?)\s*(?:hours?|hrs?|h)(?:\s*(?:and\s*)?(\d+)\s*(?:minutes?|mins?|m)?)?|(\d+)\s*(?:minutes?|mins?|m)|(half an hour)|(an hour))\b`;
function runWords(text) {
  const goal = /(?:^|\s)[/@]goal\b/i.test(text);
  // "in a loop", "keep looping", "loop until ..." ask for one; "the game loop" and "a for loop" are about code
  const loop = /(?:^|\s)[/@]loop\b/i.test(text) || /\bin (?:a |the )?loops?\b(?! (?:body|variable|counter))/i.test(text) || /\b(?:keep|keeps|and|just) looping\b/i.test(text)
    || /(?<!\b(?:for|while|game|main|render|event|the|a|this) )\bloop (?:un?till?|for|through it until)\b/i.test(text);
  const t = loop && text.match(new RegExp(String.raw`(?:[/@]loop|\bfor|\bnext|\bspend|\bwithin)\s+(?:for\s+|about\s+|the next\s+)?` + RUN_TIME, "i"));
  const minutes = t ? Math.round(t[1] ? Number(t[1]) * 60 + Number(t[2] || 0) : t[3] ? Number(t[3]) : t[4] ? 30 : 60) : null;
  return { goal, loop, minutes, ultra: /(?:^|\s)[/@]ultra(?:code)?\b/i.test(text) };
}
// The commands at the front have done their job once the buttons are on.
const stripRun = (text) => text.replace(new RegExp(String.raw`^\s*(?:[/@](?:goal|loop|ultra(?:code)?)\b(?:\s+(?:for\s+)?` + RUN_TIME + String.raw`)?[\s:,]*)+`, "i"), "").trim();
// runWords:end
const runBy = { h: {}, c: {} };  // who switched goal and loop on: "text", "click", or "off" when the user clicked it away
const runOn = (p, k) => $(`${p}-${k}`)?.getAttribute("aria-pressed") === "true";
const loopOn = (p) => runOn(p, "loop");
// UltraCode: which model the helpers use and how many work at once, kept from one time to the next.
const ultraPref = () => { try { return JSON.parse(localStorage.getItem("luma-ultra") || "{}"); } catch { return {}; } };
function ultraFields(p) {
  const box = $(p + "-ultraf"), row = el("div", "lf-row"), models = localModels(), pref = ultraPref();
  const agents = models.includes(pref.agents) ? pref.agents : models[0] || "", side = pref.side || 3, main = pickCur(p).model || models[0] || "";
  const keep = (patch) => { localStorage.setItem("luma-ultra", JSON.stringify({ ...ultraPref(), ...patch })); ultraFields(p); };
  const choice = (label, items, on, pick) => {
    const g = el("span", "lf-presets"); g.setAttribute("role", "group"); g.setAttribute("aria-label", label);
    for (const [v, t] of items) { const b = el("button", "lf-pre", t); b.type = "button"; b.setAttribute("aria-pressed", String(v === on)); b.addEventListener("click", () => pick(v)); g.append(b); }
    return g;
  };
  row.append(el("span", "lf-label", "Helpers"), choice("The helpers' model", models.map((id) => [id, modelName(id)]), agents, (v) => keep({ agents: v })),
    choice("How many work at once", [2, 3, 4].map((n) => [n, `${n} at once`]), side, (v) => keep({ side: v })));
  box.replaceChildren(row, el("p", "lf-note", main === agents ? `${modelName(main)} would plan and build. Pick a stronger model for the chat to get the most out of this.`
    : `${modelName(main)} plans, designs and finishes. ${modelName(agents)} builds and tests the parts. You can read the plan before they start.`));
}
function loopFields(p) {
  const box = $(p + "-loopf"), row = el("div", "lf-row");
  const num = (id, label, max) => {
    const i = el("input"); i.id = `${p}-${id}`; i.type = "text"; i.inputMode = "numeric"; i.maxLength = 2; i.autocomplete = "off";
    i.setAttribute("aria-label", label);
    i.addEventListener("focus", () => i.select());
    i.addEventListener("input", () => { i.value = i.value.replace(/\D/g, ""); syncLoopTime(p); });
    i.addEventListener("keydown", (e) => {
      const d = e.key === "ArrowUp" ? 1 : e.key === "ArrowDown" ? -1 : 0; if (!d) return;
      e.preventDefault(); setLoopMin(p, loopMin(p) + d * (id === "hh" ? 60 : 5));
    });
    i.addEventListener("blur", (e) => { if (e.relatedTarget?.closest?.(".lf-time") !== i.parentElement) setLoopMin(p, loopMin(p) || LOOP_START); });
    i.dataset.max = max; return i;
  };
  const time = el("span", "lf-time"); time.setAttribute("role", "group"); time.setAttribute("aria-label", "How long to work");
  time.append(num("hh", "Hours", 24), el("span", "", "h"), num("mm", "Minutes", 59), el("span", "", "min"));
  const pre = el("span", "lf-presets"); pre.setAttribute("role", "group"); pre.setAttribute("aria-label", "Common times");
  for (const m of LOOP_PRESETS) {
    const b = el("button", "lf-pre", m < 60 ? `${m}m` : `${m / 60}h`); b.type = "button"; b.dataset.min = m;
    b.setAttribute("aria-label", fmtMin(m)); b.addEventListener("click", () => setLoopMin(p, m)); pre.append(b);
  }
  const add = el("button", "lf-link", "Add a check"); add.type = "button"; add.title = "A command that must pass";
  const check = el("input", "lf-check"); check.id = p + "-check"; check.type = "text"; check.hidden = true; check.autocomplete = "off"; check.spellcheck = false;
  check.placeholder = "A command that must pass, e.g. npm test"; check.setAttribute("aria-label", "Check that must pass");
  add.addEventListener("click", () => { check.hidden = false; add.hidden = true; check.focus(); });
  row.append(el("span", "lf-label", "Work for"), time, pre, el("span", "spacer"), add);
  box.replaceChildren(row, check, el("p", "lf-note"));
  setLoopMin(p, LOOP_START);
}
const loopMin = (p) => (Number($(p + "-hh").value) || 0) * 60 + (Number($(p + "-mm").value) || 0);
const loopTimeOk = (p) => !loopOn(p) || (loopMin(p) >= LOOP_MIN && loopMin(p) <= LOOP_MAX);
function setLoopMin(p, m) {
  m = Math.max(LOOP_MIN, Math.min(LOOP_MAX, Math.round(m)));
  $(p + "-hh").value = String(Math.floor(m / 60)); $(p + "-mm").value = String(m % 60).padStart(2, "0");
  syncLoopTime(p);
}
function syncLoopTime(p) {
  const m = loopMin(p), ok = loopTimeOk(p);
  $(p + "-loopf").querySelectorAll(".lf-pre").forEach((b) => b.setAttribute("aria-pressed", String(Number(b.dataset.min) === m)));
  $(p + "-loopf").querySelector(".lf-note").textContent = !ok ? "Give it between 5 minutes and 24 hours."
    : runOn(p, "goal") ? "Stops when everything you asked for is there, or when the time is up."
    : "First does everything you asked for, then keeps improving it until the time is up.";
  if (p === "h") $("h-start").disabled = !ok; else syncSend();
}
function setRun(p, k, on, by = "click") {
  const was = runOn(p, k);
  $(`${p}-${k}`).setAttribute("aria-pressed", String(on));
  runBy[p][k] = on ? by : by === "click" ? "off" : "";
  if (on) for (const x of k === "ultra" ? ["goal", "loop"] : ["ultra"]) if (runOn(p, x)) setRun(p, x, false, "");  // UltraCode has an end of its own
  if (k === "ultra") { $(p + "-ultraf").hidden = !on; if (on) ultraFields(p); }
  if (k === "loop") {
    $(p + "-loopf").hidden = !on;
    if (on && !was) setLoopMin(p, LOOP_START);
  }
  if (p === "h") $("h-goal-note").hidden = !runOn(p, "goal") || loopOn(p);  // a loop's own note covers both
  syncLoopTime(p);
}
const setLoop = (p, on) => setRun(p, "loop", on);
function syncWords(p) {
  const w = runWords($(p === "h" ? "h-input" : "input").value), by = runBy[p];
  for (const k of ["goal", "loop", "ultra"]) {
    if (w[k] && !runOn(p, k) && by[k] !== "off") setRun(p, k, true, "text");
    else if (!w[k] && by[k] === "text") setRun(p, k, false, "text");
    else if (!w[k] && by[k] === "off") by[k] = "";
  }
  if (w.minutes && w.minutes !== by.minutes && loopOn(p)) setLoopMin(p, w.minutes);
  by.minutes = w.minutes;
}
function runOpts(p) {  // what the buttons add to a prompt
  if (runOn(p, "ultra")) { const { agents, side } = ultraPref(); return { ultra: { ...(localModels().includes(agents) && { agents }), ...(side && { side }) } }; }
  const goal = runOn(p, "goal"), loop = loopOn(p), check = loop ? $(p + "-check").value.trim() : "";
  return { ...(goal && { goal }), ...(loop && { loop, minutes: loopMin(p) }), ...(check && { check }) };
}
function clearRun(p) {
  for (const k of ["goal", "loop", "ultra"]) setRun(p, k, false, "");
  runBy[p] = {}; $(p + "-check").value = "";
}
function putRun(p, run) {  // the buttons as they were left
  clearRun(p);
  if (!run) return;
  if (run.ultra) setRun(p, "ultra", true);
  if (run.goal) setRun(p, "goal", true);
  if (run.loop) { setRun(p, "loop", true); setLoopMin(p, run.minutes); }
  if (run.check) { $(p + "-check").value = run.check; $(p + "-check").hidden = false; }
  if (run.by) runBy[p] = { ...run.by };
}

// The bar above the composer while a goal or loop works, and when one was cut off.
const RUN_PHASE = { planning: "Writing the checklist", checking: "Checking the result", choosing: "Choosing what to improve" };
const runName = (r) => r.ultra ? "UltraCode" : r.goal && r.minutes ? "Goal and loop" : r.goal ? "Goal" : "Loop";
const runLive = (r = state.view?.run) => r?.status === "running";
function runLeft(r) {
  if (r.extra) return "time is up, making it work first";
  if (!r.minutes) return "";
  const s = r.deadline - Date.now() / 1000;
  return s <= 60 ? "wrapping up" : fmtMin(s / 60) + " left";
}
function ultraLine(r) {
  const u = r.ultra, left = u.until ? Math.max(0, Math.round(u.until - Date.now() / 1000)) : 0;
  const what = u.step !== "ready" ? `${u.line || "Working"} \u00b7 ${fmtMin(Math.max(1, (Date.now() / 1000 - r.started) / 60))}` : u.until ? `Plan ready, starts in ${left} s` : "Plan ready. Say what to change, or start";
  return `UltraCode \u00b7 ${what}`;
}
function runLine(r) {
  if (r.ultra) return ultraLine(r);
  return [runName(r), `pass ${r.pass}`, RUN_PHASE[r.phase], runLeft(r)].filter(Boolean).join(" \u00b7 ");
}
const TASK_STATE = { waiting: "Waiting", building: "Building", built: "Built", testing: "Testing", done: "Tested", failed: "For the main model" };
function ultraTask(t) {  // a part, its state, and the chat of the helper on it
  const li = el("li", t.state === "done" ? "met" : ""), m = el("span", "rb-mark"), chat = t.tester || t.chat;
  if (t.state === "done") m.append(svgIcon(ICON.ok, 11));
  li.append(m, chat ? Object.assign(el("button", "lf-link rb-part", t.title), { type: "button", title: "Open this helper's chat", onclick: () => openSession(chat) }) : el("span", "", t.title), el("span", "rb-state", TASK_STATE[t.state] || t.state));
  return li;
}
const runAct = (body) => api("POST", `/sessions/${state.current.id}/run`, body);
function renderRun() {
  const bar = $("run-bar"), v = state.view, r = state.current && v?.run, live = runLive(r);
  if (state.current?.parent && !state.panel) {  // a helper's chat is only for reading
    bar.hidden = false; if (bar.dataset.sig === "helper") return;
    const row = el("div", "rb-row"); row.append(el("span", "rb-text", "One of UltraCode's helpers"), el("span", "spacer"), loopBtn("Back to the main chat", "", () => openSession(state.current.parent)));
    bar.classList.remove("over"); bar.replaceChildren(row); bar.dataset.sig = "helper"; return;
  }
  const over = r && !live && r.status !== "done" && !v.sinceRun;  // cut off, stopped or stuck, and nothing said since
  bar.hidden = !r || !(live || over) || !!state.panel; bar.classList.toggle("over", !!over);
  if (bar.hidden) { bar.replaceChildren(); bar.dataset.sig = ""; return; }
  const u = r.ultra, sig = JSON.stringify([r.id, r.status, r.checks, u && [u.step, u.until, u.tasks]]);
  if (bar.dataset.sig !== sig) {
    const open = !bar.querySelector(".rb-checks")?.hidden && !!bar.dataset.sig;
    const row = el("div", "rb-row"), text = el("span", "rb-text"), ic = el("span", "dot " + (live ? "running" : "approval"));
    ic.setAttribute("aria-hidden", "true"); row.append(ic, text, el("span", "spacer"));
    const list = el("ul", "rb-checks"); list.id = "run-checks"; list.hidden = !open;
    if (u) list.append(...u.tasks.map(ultraTask));
    for (const c of u?.step === "build" || u?.step === "ready" ? [] : r.checks) {
      const li = el("li", c.met ? "met" : ""), m = el("span", "rb-mark"); if (c.met) m.append(svgIcon(ICON.ok, 11));
      li.append(m, el("span", "sr-only", c.met ? "Met: " : "Not yet: "), document.createTextNode(c.text)); list.append(li);
    }
    if (r.checks.length) {
      const t = el("button", "btn quiet rb-count", u && ["ready", "build"].includes(u.step) ? `${u.tasks.filter((x) => x.state === "done").length} of ${u.tasks.length} parts done` : r.checks.some((c) => c.met != null) ? `${r.checks.filter((c) => c.met).length} of ${r.checks.length} checks met` : "Checklist");
      t.type = "button"; t.title = "Show or hide the checklist"; t.setAttribute("aria-expanded", String(open)); t.setAttribute("aria-controls", "run-checks");
      t.addEventListener("click", () => { list.hidden = !list.hidden; t.setAttribute("aria-expanded", String(!list.hidden)); });
      row.append(t);
    }
    if (live) {
      if (u?.step === "ready") row.append(loopBtn("Review plan", "", async () => { if (u.until) await runAct({ action: "review" }); await pvOpenFile("ultraplan/PLAN.md"); }), loopBtn("Start now", "primary", () => runAct({ action: "start" })));
      if (r.minutes) row.append(loopBtn("+15 min", "", () => runAct({ action: "extend", minutes: 15 })));
      row.append(loopBtn("Stop", "danger", () => stop()));
    } else {
      if (r.can_restore) row.append(loopBtn("Last working version", "", () => runAct({ action: "restore" })));
      row.append(loopBtn(r.status === "interrupted" ? "Resume" : "Keep going", "primary", () => runAct({ action: "resume" })));
    }
    bar.replaceChildren(row, list); bar.dataset.sig = sig;
  }
  bar.querySelector(".rb-text").textContent = live ? runLine(r)
    : `${runName(r)} ${{ interrupted: "was cut off", stopped: "stopped", stuck: "got stuck", failed: "ran into a problem" }[r.status] || "ended"}` + (r.minutes && r.left > 60 ? ` with ${fmtMin(r.left / 60)} left` : "");
}
function passLine(ev) {
  const d = el("details", "msg pass-line" + (ev.ok === false ? " bad" : "")), s = el("summary", "", ev.n ? `Pass ${ev.n}. ${ev.text}` : ev.text);
  d.append(s);
  if (ev.items?.length) { const ul = el("ul"); ul.append(...ev.items.map((t) => el("li", "", t))); d.append(ul); }
  else d.classList.add("flat");
  return d;
}
function runEndCard(ev) {
  const c = el("div", "msg run-end" + (ev.status === "done" && !ev.open?.length ? " done" : "")), word = { done: ev.open?.length ? "Ended" : "Finished", stuck: "Stopped", stopped: "Stopped", failed: "Stopped", interrupted: "Paused" }[ev.status] || "Finished";
  c.append(el("div", "re-head", `${word} after ${fmtMin(ev.minutes)}` + (ev.ultra ? "" : ` and ${ev.passes} ${ev.passes === 1 ? "pass" : "passes"}`)), el("div", "", ev.why));
  const list = (label, items) => { if (!items?.length) return; c.append(el("div", "re-label", label)); const ul = el("ul"); ul.append(...items.map((t) => el("li", "", t))); c.append(ul); };
  list("Improved along the way", ev.improved); list("Still open", ev.open);
  return c;
}
// Messages typed while it works wait here until the model picks them up.
function renderQueued() {
  const q = state.view?.queued || [], box = $("queued");
  box.hidden = !q.length;
  box.replaceChildren(...q.map((t) => el("div", "q-item", `Goes in next: ${short(t, 140)}`)));
}

function loopBtn(label, cls, fn) {
  const b = el("button", "btn " + cls, label); b.type = "button";
  b.addEventListener("click", async () => {
    b.disabled = true;
    try { await fn(b); } catch (e) { toast(e.message || String(e), "error"); } finally { b.disabled = false; }
  });
  return b;
}
// The Mac app's menu opens the chat a loop belongs to.
window.lumaOpenLoop = (id) => openSession(id.replace(/^run-/, ""));
function bootLoops() {
  for (const p of ["h", "c"]) {
    loopFields(p);
    for (const k of ["goal", "loop", "ultra"]) $(`${p}-${k}`).addEventListener("click", () => setRun(p, k, !runOn(p, k)));
    $(p === "h" ? "h-input" : "input").addEventListener("input", () => { syncWords(p); wakeModel(); });
  }
  setInterval(renderRun, 5000);
  setInterval(() => { if (state.view?.run?.ultra?.until) renderRun(); }, 1000);  // the countdown
}

// ---- command palette --------------------------------------------------------
const pal = { items: [], sel: 0, hits: [], asked: "" };  // hits: what the service found inside chats, for the words in asked
function fuzzy(q, text) {
  if (!q) return 1;
  text = text.toLowerCase(); let score = 0, at = -1, run = 0;
  for (const ch of q) {
    const i = text.indexOf(ch, at + 1);
    if (i < 0) return 0;
    run = i === at + 1 ? run + 1 : 0; score += 1 + run * 2 + (i === 0 || text[i - 1] === " " ? 3 : 0); at = i;
  }
  return score - text.length / 100;
}
function palActions() {
  return [
    { label: "New task", hint: "\u2318N", run: goHome },
    { label: "Start a loop", hint: "Work for a set time", run: () => { goHome(); setLoop("h", true); $("h-input").focus(); } },
    { label: "Open approvals", hint: state.pending.size ? `${state.pending.size} waiting` : "", run: () => showPanel("inbox") },
    { label: "Open settings", hint: "", run: () => showPanel("settings") },
    ...selfPalette(),
    { label: "Show or hide the preview", hint: "", run: () => setPreviewOpen($("preview").hidden) },
    { label: isDark() ? "Switch to the light theme" : "Switch to the dark theme", hint: "", run: () => setTheme(isDark() ? "light" : "dark") },
  ];
}
function renderPalette() {
  const q = $("pal-input").value.trim().toLowerCase();
  const all = [...palActions(), ...state.sessions.filter((s) => !s.self && !(s.chat ? isTestDir("", [s]) : isTestDir(s.dir))).sort(byNewest).map((s) => ({
    label: displayTitle(s), hint: (s.chat ? "Chat" : basename(s.dir)) + " · " + rel(touched(s)), session: true, run: () => openSession(s.id) }))];
  // A title with the very words in it comes first, then what was said inside chats, then titles that only nearly match.
  const words = q.split(/\s+/), plain = (it) => words.every((w) => it.label.toLowerCase().includes(w));
  const near = all.map((it) => [fuzzy(q, it.label + " " + it.hint), it]).filter(([sc]) => sc > 0).sort((a, b) => (q ? b[0] - a[0] : 0)).map(([, it]) => it);
  const named = q ? near.filter(plain) : near;
  const inside = q !== pal.asked ? [] : pal.hits.map((h) => [h, state.sessions.find((s) => s.id === h.id)]).filter(([, s]) => s && !s.self)
    .map(([h, s]) => ({ label: displayTitle(s), hint: `${s.chat ? "Chat" : basename(s.dir)} · ${rel(touched(s))}`, line: h, session: true,
      run: async () => { await openSession(s.id); openFind(h.find, true); } }));
  pal.items = [...named, ...inside, ...(q && !named.length && !inside.length ? near : [])].slice(0, 40);
  pal.sel = Math.min(pal.sel, Math.max(0, pal.items.length - 1));
  const ul = $("pal-list"); ul.replaceChildren();
  if (!pal.items.length) { ul.append(el("li", "pal-none", "Nothing matches.")); return; }
  pal.items.forEach((it, i) => {
    const li = el("li", "pal-item"); li.id = "pal-" + i; li.setAttribute("role", "option");
    li.setAttribute("aria-selected", String(i === pal.sel));
    li.append(el("span", "pal-act", it.session ? "" : "›"), palText(it), el("span", "pal-hint", it.hint));
    li.addEventListener("mousedown", (e) => { e.preventDefault(); pal.sel = i; runPalette(); });
    ul.append(li);
  });
  $("pal-input").setAttribute("aria-activedescendant", "pal-" + pal.sel);
  $("pal-" + pal.sel)?.scrollIntoView({ block: "nearest" });
}
function palText(it) {
  const t = el("span", "pal-label", it.label);
  if (!it.line) return t;
  const l = el("span", "pal-line", `${it.line.who}: `), i = it.line.line.toLowerCase().indexOf(it.line.find);
  if (i < 0) l.append(it.line.line);
  else l.append(it.line.line.slice(0, i), el("mark", "", it.line.line.slice(i, i + it.line.find.length)), it.line.line.slice(i + it.line.find.length));
  t.append(l);
  return t;
}
async function palSearch() {
  const q = $("pal-input").value.trim().toLowerCase();
  if (q.length < 2 && q) return;
  try {
    const hits = await api("GET", `/search?q=${encodeURIComponent(q)}`);  // with no words it only gets ready
    if (q && q === $("pal-input").value.trim().toLowerCase()) { pal.hits = hits; pal.asked = q; renderPalette(); }
  } catch {}
}
function openPalette() {
  const d = $("palette"); if (d.open) { d.close(); return; }
  $("pal-input").value = ""; pal.sel = 0; renderPalette(); d.showModal(); $("pal-input").focus(); palSearch();
}
function runPalette() { const it = pal.items[pal.sel]; $("palette").close(); if (it) it.run(); }
function bootPalette() {
  let soon;
  $("pal-input").addEventListener("input", () => { pal.sel = 0; renderPalette(); clearTimeout(soon); soon = setTimeout(palSearch, 120); });
  $("pal-input").addEventListener("keydown", (e) => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); const n = pal.items.length || 1; pal.sel = (pal.sel + (e.key === "ArrowDown" ? 1 : -1) + n) % n; renderPalette(); }
    else if (e.key === "Enter") { e.preventDefault(); runPalette(); }
  });
  $("palette").addEventListener("click", (e) => { if (e.target === $("palette")) $("palette").close(); });
}

// ---- find in this chat --------------------------------------------------------
// Marks matches without touching the page (CSS highlights), also where a match runs across bold or a link.
const find = { hits: [], at: -1 };
function findRanges(q) {
  const out = [], blocks = new Map();
  const w = document.createTreeWalker(transcript(), NodeFilter.SHOW_TEXT, (n) => n.parentElement.closest(".tool, .thinking, .sr-only, [hidden], button, textarea") ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT);
  for (let n; (n = w.nextNode());) {
    const b = n.parentElement.closest("p, li, pre, td, th, h1, h2, h3, h4, blockquote, summary, div") || transcript();
    (blocks.get(b) || blocks.set(b, []).get(b)).push(n);
  }
  for (const nodes of blocks.values()) {
    const text = nodes.map((n) => n.data).join("").toLowerCase().replace(/\s/g, " ");
    for (let i = text.indexOf(q); i >= 0; i = text.indexOf(q, i + q.length)) {
      const r = new Range();
      const set = (how, pos, end) => { for (const n of nodes) { if (pos < n.length || (end && pos === n.length)) { r[how](n, pos); return; } pos -= n.length; } };
      set("setStart", i, false); set("setEnd", i + q.length, true);
      out.push(r);
    }
  }
  return out;
}
function runFind(last) {
  const q = $("find-input").value.toLowerCase().replace(/\s+/g, " ").trim();
  find.hits = q ? findRanges(q) : []; find.at = -1;
  window.CSS?.highlights?.set("found", new Highlight(...find.hits));
  if (find.hits.length) stepFind(last ? -1 : 1); else { CSS.highlights?.delete("found-now"); $("find-count").textContent = q ? "Not found" : ""; }
}
function stepFind(by) {
  const n = find.hits.length;
  if (!n) return;
  find.at = find.at < 0 ? (by > 0 ? 0 : n - 1) : (find.at + by + n) % n;
  const r = find.hits[find.at], box = r.startContainer.parentElement;
  if (!box?.isConnected) return runFind();  // the chat moved on
  for (let d = box.closest("details:not([open])"); d; d = d.parentElement?.closest("details:not([open])")) d.open = true;
  window.CSS?.highlights?.set("found-now", new Highlight(r));
  box.scrollIntoView({ block: "center" });
  $("find-count").textContent = `${find.at + 1} of ${n}`;
}
function openFind(q, last) {
  if (!state.current || state.panel) return;
  $("find").hidden = false;
  if (q) $("find-input").value = q;
  $("find-input").focus(); $("find-input").select();
  runFind(last);
}
function closeFind() {
  if ($("find").hidden) return;
  $("find").hidden = true; find.hits = [];
  window.CSS?.highlights?.delete("found"); window.CSS?.highlights?.delete("found-now");
  $("input").focus();
}
function bootFind() {
  $("find-input").addEventListener("input", () => runFind());
  $("find").addEventListener("keydown", (e) => {
    if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); closeFind(); }
    else if (e.key === "Enter" && e.target === $("find-input")) { e.preventDefault(); stepFind(e.shiftKey ? -1 : 1); }
  });
  $("find-next").addEventListener("click", () => stepFind(1)); $("find-prev").addEventListener("click", () => stepFind(-1));
  $("find-close").addEventListener("click", closeFind);
  document.addEventListener("keydown", (e) => {
    if ((e.metaKey || e.ctrlKey) && !e.shiftKey && !e.altKey && e.key.toLowerCase() === "f" && state.current && !state.panel) { e.preventDefault(); openFind(); }
  });
}

// ---- composer placeholder and meta ------------------------------------------
function syncComposer() {
  const s = state.current;
  if (!s) return;
  const has = (re) => pv.items.some((x) => re.test(x.path || x));
  $("input").placeholder = state.running ? "Add something while it works, or press Esc to stop"
    : has(/\.pptx$/i) ? "Ask for changes to the deck" : has(/\.docx$/i) ? "Ask for changes to the document"
    : has(/\.xlsx$/i) ? "Ask for changes to the workbook" : "Reply to LumaCode";
  syncModelLabel("c");
  $("composer").hidden = !!s.parent;
}

// ---- model and effort picker ------------------------------------------------
// "c" is the open session (saved on the daemon), "h" the home card (saved here, sent when a task starts).
const EFFORT_INFO = { low: ["Low", "Fastest. Fine for short, clear tasks"], medium: ["Medium", "Runs as High on this server"],
  high: ["High", "Thinks before acting. The default"], xhigh: ["Extra high", "Most careful, and slowest"] };
const modelPref = () => { try { return JSON.parse(localStorage.getItem("luma-model") || "{}"); } catch { return {}; } };
function modelName(id) {
  if (!id) return "Model";
  const given = state.status?.model?.names?.[id];
  if (given) return given;
  const [a, ...r] = id.split("-");
  return a.charAt(0).toUpperCase() + a.slice(1) + (r.length ? " " + r.join("-").toUpperCase() : "");
}
// Splash lists each model twice, as an alias and as its repo path; show the alias only.
const cloudOf = (id) => state.status?.model?.cloud?.[id] || "";  // the service's name, or "" for a model on this Mac
function localModels() {
  const ids = (state.status?.model?.models || []).filter((id) => !cloudOf(id));
  const short = ids.filter((id) => !id.includes("/"));
  return short.length ? short : ids;
}
function servedModels() {
  return [...localModels(), ...(state.status?.model?.models || []).filter(cloudOf)];
}
function effortsFor(id) {
  const r = state.status?.model?.efforts?.[id] || {};
  if (cloudOf(id)) return { list: r.efforts || [], def: r.default || r.efforts?.[0] || "" };
  return { list: r.efforts?.length ? r.efforts : ["low", "high", "xhigh"], def: r.default || "high" };
}
function pickCur(p) {
  const src = p === "c" ? { model: state.current?.model, effort: state.current?.effort } : modelPref();
  const served = servedModels();
  // the stand-in for a model that's gone is always a local one, so a chat never moves to the cloud by itself
  const model = (served.includes(src.model) ? src.model : localModels()[0] || src.model) || "";
  const e = effortsFor(model);
  const effort = src.effort === "medium" && !cloudOf(model) ? "high" : e.list.includes(src.effort) ? src.effort : e.def;  // Splash runs medium as high
  return { model, effort };
}
function syncModelLabel(p) {
  const { model, effort } = pickCur(p), eff = EFFORT_INFO[effort]?.[0] || effort;
  $(p + "-model-label").replaceChildren(modelName(model), ...(eff ? [" ", el("span", "effort", eff)] : []));
  $(p + "-model-btn").setAttribute("aria-label", `Model ${modelName(model)}${eff ? `, effort ${eff}` : ""}. Change`);
  if (runOn(p, "ultra")) ultraFields(p);
}
async function setModelPref(p, patch) {
  if (p === "h") { localStorage.setItem("luma-model", JSON.stringify({ ...modelPref(), ...patch })); syncModelLabel(p); return; }
  if (!state.current) return;
  try {
    const s = await api("POST", `/sessions/${encodeURIComponent(state.current.id)}/config`, patch);
    state.current = { ...state.current, model: s.model, effort: s.effort };
    syncModelLabel(p);
    if (state.running) toast("Applies from the next step");
  } catch (e) { toast(`Could not change it: ${e.message || e}`, "error"); }
}
function modelMenu(p, open) {
  const m = $(p + "-model-menu"), b = $(p + "-model-btn");
  if (!open) { m.hidden = true; b.setAttribute("aria-expanded", "false"); return; }
  const cur = pickCur(p);
  const item = (label, sub, checked, run) => {
    const x = el("button", "pop-item"); x.type = "button"; x.setAttribute("role", "menuitemradio");
    x.setAttribute("aria-checked", String(checked)); x.tabIndex = -1;
    const txt = el("span", "pi-text"); txt.append(el("span", "pi-label", label));
    if (sub) txt.append(el("span", "pi-sub", sub));
    x.append(txt, el("span", "pi-check", checked ? "✓" : ""));
    x.addEventListener("click", () => { run(); modelMenu(p, false); b.focus(); });
    return x;
  };
  const served = servedModels(), models = served.length ? localModels() : [cur.model].filter(Boolean);
  const kids = [el("div", "pop-h", "Model")], loaded = state.status?.model?.loaded || models;
  const note = (id) => models.length < 2 ? "" : loaded.includes(id) ? "Loaded" : "Loads when you send. Takes a few seconds";
  const pick = (id, sub) => { const x = item(modelName(id), sub, id === cur.model, () => setModelPref(p, { model: id })); x.title = id; return x; };
  if (models.length) kids.push(...models.map((id) => pick(id, note(id))));
  else kids.push(el("div", "pop-empty", "The model server isn't answering."));
  const groups = new Map();
  for (const id of served.filter(cloudOf)) groups.set(cloudOf(id), [...(groups.get(cloudOf(id)) || []), id]);
  for (const [name, ids] of groups) kids.push(el("div", "pop-sep"), el("div", "pop-h", name), el("div", "pop-note", `Sends this chat to ${name}`), ...ids.map((id) => pick(id, "")));
  const efforts = effortsFor(cur.model).list, cloudy = !!cloudOf(cur.model);
  const about = (k) => cloudy && k === "medium" ? "A balance of speed and care" : cloudy && k === "high" ? "Thinks before acting" : EFFORT_INFO[k]?.[1] || "";
  if (efforts.length) kids.push(el("div", "pop-sep"), el("div", "pop-h", "Effort"),
    ...efforts.map((k) => item(EFFORT_INFO[k]?.[0] || k, about(k), k === cur.effort, () => setModelPref(p, { effort: k }))));
  m.replaceChildren(...kids);
  popOpen(m, b);
}
function bootModelPicker(p) {
  const m = $(p + "-model-menu"), b = $(p + "-model-btn");
  b.addEventListener("click", () => modelMenu(p, m.hidden));
  popKeys(m, b, () => modelMenu(p, false));
  document.addEventListener("click", (e) => { if (!m.hidden && !inside(e, p + "-model")) modelMenu(p, false); });
  syncModelLabel(p);
}

// The model leaves memory after a few quiet minutes. Typing brings it back, so it's ready when you press Enter.
let woke = -1e9;
function wakeModel() {
  if (performance.now() - woke < 60000) return;
  woke = performance.now();
  api("POST", "/wake", { session: state.current?.id }).catch(() => {});
}

// The server answers when something changes, so nothing here asks on a timer. rows holds every chat by id.
const pulse = { v: 0, boot: "", rows: new Map(), drawn: 0 };

async function refresh() {
  try { show(await api("GET", "/pulse?since=0")); } catch (e) { setModelDot(null); }
}

async function listen() {
  for (let wait = 1; ;) {
    try {
      const p = await api("GET", `/pulse?since=${pulse.v}&boot=${pulse.boot}`);
      pulse.v = p.v; pulse.boot = p.boot; wait = 1;
      show(p);
    } catch (e) {
      setModelDot(null);
      pulse.v = 0;
      await new Promise((r) => setTimeout(r, wait * 1000));
      wait = Math.min(10, wait * 2);
    }
  }
}

function show(p) {
  if (p.all) pulse.rows = new Map();
  for (const s of p.sessions) pulse.rows.set(s.id, s);
  for (const id of p.gone) pulse.rows.delete(id);
  const sessions = [...pulse.rows.values()];
  state.sessions = sessions.filter((s) => !pendingDel.has(s.id));
  if (p.approvals) state.pending = new Map(p.approvals.map((a) => [a.id, a]));
  const status = p.status;
  if (status) {
    state.home = status.home || "";
    state.status = status;
    if (status.damaged && !state.toldDamaged) {
      state.toldDamaged = true;
      toast(`${status.damaged === 1 ? "One chat" : status.damaged + " chats"} couldn't be read and ${status.damaged === 1 ? "was" : "were"} set aside, not deleted. Look in ${status.damaged_dir}`, "error", null, 15000);
    }
    setModelDot(status.model);
    syncModelLabel("h"); if (state.current) syncModelLabel("c");
  }
  const rows = p.all || p.sessions.length > 0 || p.gone.length > 0;
  if (p.approvals) {
    const n = state.pending.size;
    $("inbox-count").textContent = String(n);
    $("inbox-count").hidden = !n;
    $("inbox-btn").hidden = !n && state.panel !== "inbox";
    $("inbox-btn").setAttribute("aria-label", `Approvals, ${n} pending`);
    if (state.panel === "inbox") renderInbox();
  }
  if (status && state.panel === "settings") renderModel();
  if (rows && state.current) {
    const cur = sessions.find((s) => s.id === state.current.id);
    if (cur) { state.current = { ...cur, preview_base: state.current.preview_base }; renderHeader(); }
  }
  selfPulse(p);
  // Once a minute it's redrawn anyway, for "3m" and the time a loop has left.
  if (rows || p.approvals || p.self || performance.now() - pulse.drawn > 60000) {
    renderSidebar();
    if (!state.current && !state.panel) renderHome();
  }
}

function modelState(m) {
  if (!m) return ["error", "LumaCode isn't answering"];
  if (m.waiting) return ["approval", "Waiting for the model"];
  if (m.reachable === false) return ["error", "The model isn't answering"];
  if (m.reachable) return ["idle", "The model is ready"];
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
  $("s-title").textContent = s ? displayTitle(s) : "";
  $("s-title").title = s ? "Double-click to rename" : "";
  $("s-title").ondblclick = () => s && renameSession(s, $("s-title"));
  $("s-dir").textContent = !s ? "" : s.chat ? "No folder" : tildify(s.dir);
  $("end-btn").hidden = !s || s.status === "ended";
  $("s-dir").title = s && !s.chat ? s.dir : "";
}

function setGauge(tokens) {
  $("gauge").hidden = !tokens;
  if (!tokens) return;
  const pct = Math.min(100, (tokens / CONTEXT_MAX) * 100);
  const f = $("gauge-fill");
  f.style.width = pct + "%";
  f.className = "gauge-fill" + (pct > 85 ? " full" : pct > 60 ? " warn" : "");
  $("gauge-text").textContent = `${pct.toFixed(0)}% of chat memory used`;
  $("gauge").title = `${fmtNum(tokens)} of ${fmtNum(CONTEXT_MAX)} tokens`;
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
    li.append(el("span", "sr-only", st === "completed" ? "Done: " : st === "in_progress" ? "Now: " : "To do: "), el("span", "", e.content || ""));
    ul.append(li);
  }
  $("plan-count").textContent = `${done} of ${entries.length} done`;
  const all = done === entries.length;
  if (all !== state.view.planDone) $("plan").open = !all;  // finished: one line. Opening it yourself sticks until it changes.
  state.view.planDone = all;
}

// ---- transcript -------------------------------------------------------------
function newView() {
  return { msg: null, msgText: "", thinking: null, thinkText: "", tools: new Map(), dirty: new Set(), raf: 0,
           turnTokensIn: 0, turnTokensOut: 0, turnCached: 0, lastPrompt: 0, approvals: new Map(), notes: new Map(), run: null, sinceRun: false, queued: [] };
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
  const cands = new Map();
  target.querySelectorAll("a").forEach((a) => {
    const href = a.getAttribute("href") || "";
    if (/^(https?:|mailto:)/i.test(href)) { a.target = "_blank"; a.rel = "noopener noreferrer"; return; }
    if (!href || href.startsWith("#")) return;
    let p = href; try { p = decodeURIComponent(href); } catch {}
    (cands.get(p) || cands.set(p, []).get(p)).push(a);
  });
  target.querySelectorAll("code, strong, em").forEach((c) => {
    if (c.closest("pre, a") || c.querySelector("a, code")) return;
    const t = c.textContent.trim();
    if (/^[~\w.\/ -]+\.[A-Za-z0-9]{1,5}$/.test(t)) (cands.get(t) || cands.set(t, []).get(t)).push(c);
  });
  // Plain-text paths (models often write them unformatted): wrap each in a span, then check it like the rest.
  // A path under this chat's own folder may have spaces in it ("Application Support"); a bare name needs a known ending.
  // min: any other path with spaces is only caught when it is in code, bold or a link.
  const root = (state.current?.dir || "").replace(/\/+$/, ""), esc = (x) => x.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const roots = root ? [...new Set([root, tildify(root)])].map((r) => esc(r) + "\\/[^\\n<>\"`*]*?\\.[A-Za-z][A-Za-z0-9]{0,4}\\b") : [];
  const PATH_RX = new RegExp([...roots, "(?:~|\\/)[^\\s<>\"'`*()]+\\.[A-Za-z0-9]{1,5}\\b", "\\b[\\w.-]+(?:\\/[\\w.-]+)+\\.[A-Za-z0-9]{1,5}\\b",
    "(?<![\\w./-])[\\w][\\w.-]*\\.(?:html?|pdf|docx|pptx|xlsx|csv|md|txt|png|jpe?g|svg|zip|json|py|js|css|swift)\\b(?![\\w/-])"].join("|"), "g");
  const walk = document.createTreeWalker(target, NodeFilter.SHOW_TEXT, {
    acceptNode: (n) => (n.parentElement.closest("a, code, pre, strong, em") ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT) });
  const texts = []; while (walk.nextNode()) texts.push(walk.currentNode);
  for (const tn of texts) {
    const s = tn.nodeValue; PATH_RX.lastIndex = 0;
    if (!PATH_RX.test(s)) continue;
    PATH_RX.lastIndex = 0;
    const frag = document.createDocumentFragment(); let at = 0, m;
    while ((m = PATH_RX.exec(s))) {
      if (m.index > at) frag.append(s.slice(at, m.index));
      const sp = el("span", "path-cand", m[0]); frag.append(sp);
      (cands.get(m[0]) || cands.set(m[0], []).get(m[0])).push(sp);
      at = m.index + m[0].length;
    }
    if (at < s.length) frag.append(s.slice(at));
    tn.replaceWith(frag);
  }
  if (!cands.size || !state.current) return;
  api("POST", `/sessions/${state.current.id}/exists`, { paths: [...cands.keys()].slice(0, 200) }).then((r) => {
    const found = r?.found || {};
    for (const [p, nodes] of cands) for (const n of nodes) {
      const abs = found[p];
      if (abs) {
        // In a chat without a folder the path is LumaCode's own and says nothing: the name is enough.
        if (state.current?.chat && n.tagName !== "A" && n.textContent.trim() === abs) n.textContent = pvRel(abs);
        markFileLink(n, abs);
      }
      else if (n.tagName === "A") { n.removeAttribute("href"); n.removeAttribute("target"); n.title = "not found in this project"; }
    }
  }).catch(() => {});
}
function markFileLink(n, abs) {
  n.classList.add("file-link"); n.dataset.path = abs;
  n.setAttribute("role", "link"); n.tabIndex = 0; n.removeAttribute("target");
  n.title = "Preview " + pvRel(abs);
  n.addEventListener("click", (e) => { e.preventDefault(); pvOpenFile(abs); });
  n.addEventListener("keydown", (e) => { if (e.key === "Enter" && n.tagName !== "A") { e.preventDefault(); pvOpenFile(abs); } });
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
  if (v.msg) { renderMarkdown(v.msg, v.msgText); v.msg.raw = v.msgText; dropRepeat(v.msg); if (v.msg.isConnected) v.lastMsg = v.msg; }
  v.msg = null; v.msgText = "";
  v.thinking = null; v.thinkText = "";
}

// A second reader goes over the answer you're already reading. If it finds a mistake, the corrected answer takes this one's
// place and this one folds away; if it doesn't, the line goes and nothing else moves.
function secondLook(ev) {
  const v = state.view;
  if (ev.state === "reading") {
    closeBlocks();
    v.first = v.lastMsg; v.checking = el("div", "msg notice muted checking", "Checking the answer");
    v.checking.setAttribute("role", "status");
    return append(v.checking);
  }
  if (ev.state === "fixing") { if (v.checking) v.checking.textContent = "The check found something. Going over it"; return; }
  closeBlocks(); v.checking?.remove(); v.checking = null;
  if (ev.state === "same") v.lastMsg = v.first || v.lastMsg;
  else if (v.first?.isConnected) {
    const d = el("details", "msg draft-old");
    v.first.replaceWith(d); d.append(el("summary", "", "First answer, corrected below"), v.first);
    v.lastMsg = null;
  }
  v.first = null;
}

// A check's answer from the model: the reply you're reading stays where it is, and only the words that were wrong change in it.
function mendAnswer(ev) {
  const v = state.view;
  if (ev.state === "start") { closeBlocks(); v.answer = v.lastMsg; return; }
  closeBlocks(); v.checking?.remove(); v.checking = null; v.first = null;
  const a = v.answer; v.answer = null;
  if (a?.isConnected) {
    v.lastMsg = a;
    if (ev.text) {
      let raw = a.raw || "";
      const fits = (ev.edits || []).every(([old, now]) => {
        if (!old) raw = raw.trimEnd() + "\n\n" + now;
        else { const i = raw.indexOf(old); if (i < 0) return false; raw = raw.slice(0, i) + now + raw.slice(i + old.length); }
        return true;
      });
      a.raw = fits ? raw : ev.text;
      renderMarkdown(a, a.raw);
    }
  }
  const cut = (t) => t.length > 160 ? t.slice(0, 157) + "..." : t;
  const list = (title, cls, items) => {
    const d = el("details", "msg notice proof " + cls), ul = el("ul");
    d.append(el("summary", "", title), ul); for (const x of items) ul.append(el("li", "", x));
    append(d);
  };
  const n = ev.edits?.length, k = ev.left?.length;
  if (n) list(`Corrected ${n === 1 ? "one thing" : `${n} things`} in the answer`, "ok",
    ev.edits.map(([old, now]) => !old ? `Added: ${cut(now)}` : !now.trim() ? `Taken out: ${cut(old)}` : `${cut(old)} → ${cut(now)}`));
  if (k) list(`The check questioned ${k === 1 ? "one thing" : `${k} things`} that ${k === 1 ? "wasn't" : "weren't"} settled`, "bad", ev.left);
}

// LumaCode's own check of what a turn made: a line while it looks, then under the reply what it did and what's still wrong.
function proofLine(ev) {
  const v = state.view;
  if (ev.state === "looking") {
    v.proving?.remove();
    v.proving = el("div", "msg notice muted checking", `Checking ${(ev.files || []).slice(0, 3).join(", ") || "the work"}`);
    v.proving.setAttribute("role", "status");
    closeBlocks(); return append(v.proving);
  }
  v.proving?.remove(); v.proving = null;
  for (const p of ev.pages || []) {
    if (p.note) { append(el("div", "msg notice proof bad", p.note)); continue; }
    const bad = p.problems || [], how = p.checked ? ` (${p.checked})` : "";
    if (!bad.length) { append(el("div", "msg notice proof ok", `Checked ${p.name}${how}: nothing wrong found.`)); continue; }
    const d = el("details", "msg notice proof bad"), list = el("ul");
    d.append(el("summary", "", `${p.name} still has ${bad.length === 1 ? "a problem" : `${bad.length} problems`}${how}`), list);
    for (const x of bad) list.append(el("li", "", x));
    append(d);
  }
}
function appButton(label, what) {
  const b = el("button", "btn quiet", label); b.type = "button";
  b.addEventListener("click", async () => {
    b.disabled = true;
    try { await api("POST", `/sessions/${state.current.id}/app`, { do: what }); }
    catch (e) { notice(`The app didn't ${what === "stop" ? "stop" : "start"}: ${e.message}`, "error"); }
    b.disabled = false;
  });
  return b;
}
// The app a chat has built and runs: the user opens it in their own browser, or stops it.
function appCard(ev) {
  const v = state.view;
  v.app = { ...v.app, ...ev };
  const c = v.appCard ||= el("div", "msg files-card app-card"), on = v.app.state === "running";
  c.setAttribute("role", "group"); c.setAttribute("aria-label", "Your app");
  const row = el("div", "fc-row"), open = appButton(on ? "Open" : "Start and open", "open"), stop = appButton("Stop", "stop");
  row.append(el("span", "fc-name", on ? "Your app is running" : "Your app is stopped"), el("span", "muted mono", (v.app.url || "").replace(/^https?:\/\/|\/$/g, "") || v.app.command || ""), el("span", "spacer"), open);
  if (on) row.append(stop);
  c.replaceChildren(row);
}

function notice(text, cls = "") { append(el("div", "msg notice " + cls, text)); }

// ---- steps: a run of thinking and tool calls folds into one row ---------------
// The row shows a one-line summary ("Ran 7 commands, read 1 file"); while the turn runs it also shows the current step.
// Short narration between steps ("All stories read. Now writing.") folds in with the work it describes;
// the turn's last message, approvals, artifacts and errors stay in the transcript.
const CHEV = '<svg viewBox="0 0 12 12" width="10" height="10" aria-hidden="true"><path d="M4.5 3l3 3-3 3" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/></svg>';
const NARRATION_MAX = 600;  // chars; a longer message before more steps is an explanation and stays visible
function stepsGroup() {
  const v = state.view, t = transcript();
  let last = t.lastElementChild;
  // A short message followed by more steps was narration: it folds in with the work.
  const narration = last !== v.answer && last?.classList.contains("assistant") && last.textContent.length <= NARRATION_MAX ? last : null;
  if (narration && v.msg === narration) { renderMarkdown(v.msg, v.msgText); v.msg = null; v.msgText = ""; }
  if (narration && v.group && narration.previousElementSibling === v.group.node) { v.group.body.append(narration); last = t.lastElementChild; }
  if (!v.group || last !== v.group.node) {
    // Something (an auto-approval line, an approval card) landed after the old group: it is done, stop its spinner.
    if (v.group) { v.group.node.classList.remove("live"); updateSteps(v.group, ""); }
    const d = el("details", "msg steps live"), s = el("summary");
    const ic = el("span", "steps-ic"); ic.innerHTML = CHEV;
    v.group = { node: d, body: el("div", "steps-body"), sum: el("span", "steps-sum", "Working"),
                now: el("span", "steps-now"), fail: el("span", "steps-fail"), secs: el("span", "steps-t"),
                usual: el("span", "steps-usual"), tools: [], thought: false };
    s.append(ic, v.group.sum, v.group.fail, v.group.now, v.group.secs, v.group.usual); d.append(s, v.group.body);
    v.group.usual.textContent = usualWord();
    if (narration && narration.parentNode === t) { t.insertBefore(d, narration); v.group.body.append(narration); }
    else append(d);
  }
  return v.group;
}
function addStep(node) {
  const g = stepsGroup();
  g.body.append(node);
  return g;
}
// How a turn ended, in words. The numbers behind it are one click away.
function turnLine(ev, v) {
  const n = Math.round(Number(ev.seconds)), time = ev.seconds == null ? "" : n < 1 ? "under a second" : n < 60 ? `${n} s` : `${Math.floor(n / 60)} min ${n % 60} s`;
  const how = { end_turn: "Done", cancelled: "Stopped", max_tokens: "Ran out of room", refusal: "Declined" }[ev.stopReason || "end_turn"] || "Ended early";
  const d = el("details", "msg turn-line"), s = el("summary", "", time ? `${how} ${how === "Done" ? "in" : "after"} ${time}` : how);
  s.title = "Show the numbers";
  const cached = v.turnTokensIn && v.turnCached ? `, ${Math.floor(100 * v.turnCached / v.turnTokensIn)}% of it remembered from before` : "";
  d.append(s, el("div", "", `The model read ${fmtNum(v.turnTokensIn)} tokens${cached}, and wrote ${fmtNum(v.turnTokensOut)}.`));
  return d;
}
// A quiet button under your last message: its words go back in the box, and sending starts the next
// turn again from before it, so the turn it started never reaches the model.
function editLast() {
  for (const n of document.querySelectorAll(".re-edit")) n.remove();
  const m = [...document.querySelectorAll(".msg.user")].at(-1);
  if (!m?.dataset.text || state.running || state.current?.parent) return;
  const b = el("button", "btn quiet re-edit", "Edit and resend"); b.type = "button";
  b.addEventListener("click", () => {
    const box = att.box(state.current.id);
    Object.assign(box, { text: m.dataset.text, rewind: true, note: "Sending starts the next turn again, from before this message." });
    $("input").value = box.text; autosize(); renderChips(); $("input").focus();
  });
  m.append(b);
}
function stepsSummary(g) {
  const c = {}, files = new Set();
  for (const t of g.tools) {
    // A file edited nine times is one edited file.
    if (/^(Read|Wrote|Edited) ./.test(t.name.textContent)) {
      if (files.has(t.name.textContent)) continue;
      files.add(t.name.textContent);
    }
    const k = (t.name.textContent.match(/^(Ran|Read|Wrote|Edited|Searched|Fetched|Updated plan|Used skill)/) || [, "Used"])[1];
    c[k] = (c[k] || 0) + 1;
  }
  const n = (k, one, many) => `${c[k]} ${c[k] === 1 ? one : many}`;
  const parts = [c.Ran && `ran ${n("Ran", "command", "commands")}`, c.Read && `read ${n("Read", "file", "files")}`,
    c.Wrote && `wrote ${n("Wrote", "file", "files")}`, c.Edited && `edited ${n("Edited", "file", "files")}`,
    c.Searched && `searched ${n("Searched", "time", "times")}`, c.Fetched && `fetched ${n("Fetched", "page", "pages")}`,
    c["Used skill"] && `used ${n("Used skill", "skill", "skills")}`, c.Used && `used ${n("Used", "tool", "tools")}`].filter(Boolean);
  if (!parts.length) return g.thought ? "Thought it through" : c["Updated plan"] ? "Updated the plan" : "Working";
  const txt = parts.length > 1 ? parts.slice(0, -1).join(", ") + " and " + parts.at(-1) : parts[0];
  return txt.charAt(0).toUpperCase() + txt.slice(1);
}
function updateSteps(g, nowText) {
  g.sum.textContent = stepsSummary(g);
  const failed = g.tools.filter((t) => t.data.status === "failed").length;
  g.fail.textContent = failed ? `${failed} failed` : "";
  if (nowText !== undefined) g.now.textContent = nowText;
}
function settleSteps() {
  const v = state.view;
  if (!v.group) return;
  v.group.node.classList.remove("live");
  updateSteps(v.group, "");
  for (const t of v.group.tools) { t.at = 0; showTime(t); }  // nothing ticks once the turn is over
  v.group = null;
}

// ---- a call that runs a while counts up, so a slow one doesn't look stuck ----
// Pure UI: no event, no model call. The number goes on the row and on the folded steps line.
let ticking = 0;
const elapsed = (from) => { const s = Math.round((Date.now() - from) / 1000); return s < 2 ? "" : s < 60 ? `${s} s` : `${Math.floor(s / 60)} min ${s % 60} s`; };
// How long a turn of its kind usually takes, from the turns saved. Empty until there are enough to say.
const dur = (s) => s < 60 ? `${Math.round(s)} s` : `${Math.round(s / 60)} min`;
const usualWord = () => { const u = Number(state.current?.usual); return u > 0 ? `usually about ${dur(u)}` : ""; };
function toolStatus(t) {
  const st = t.data.status || "pending", wait = t.at ? elapsed(t.at) : "";
  t.st.textContent = (st === "pending" ? "running" : st.replace("_", " ")) + (wait ? ` ${wait}` : "");
  t.st.className = "st " + st;
}
function showTime(t) {
  toolStatus(t);
  if (t.group) t.group.secs.textContent = t.at && t.group.node.classList.contains("live") ? elapsed(t.at) : "";
}
function tickLive() {
  let n = 0;
  for (const t of state.view.tools.values()) if (t.at) { n++; showTime(t); }
  if (!n) { if (state.view.group) state.view.group.secs.textContent = ""; clearInterval(ticking); ticking = 0; }
}
function startTick() { if (!ticking) ticking = setInterval(tickLive, 1000); }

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
  if (ri.command || /shell|bash|exec/.test(name) || kind === "execute") return `Ran ${short(ri.command || "a command", 80)}`;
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
    t.group = addStep(d);
    t.group.tools.push(t);
  }
  const data = Object.assign(t.data, Object.fromEntries(Object.entries(u).filter(([, x]) => x !== undefined && x !== null)));
  t.name.textContent = toolLabel(data);
  t.name.title = data.title || "";
  if (t.ran) data.status = t.ran;  // LumaCode did it, so Qwen Code's "cancelled" isn't how it went
  const st = data.status || "pending";
  if (st === "completed" || st === "failed") t.at = 0;
  else if (!t.at) { t.at = Date.now(); startTick(); }
  showTime(t);
  if (data.rawInput && Object.keys(data.rawInput).length) t.input.textContent = (data.title ? data.title + "\n" : "") + pretty(data.rawInput);
  const out = toolOutput(u);
  if (out) t.output.textContent = out;
  for (const c of u.content || []) {
    if (c.type !== "diff" || typeof c.newText !== "string" || t.diffDone) continue;
    t.diffDone = true;
    t.node.append(diffView(c.oldText || "", c.newText));
  }
  updateSteps(t.group, t.group.node.classList.contains("live") && st !== "completed" && st !== "failed" ? t.name.textContent : undefined);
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
// What's typed and attached but not sent belongs to its chat: it stays there when another one opens.
const att = {
  pending: [], boxes: new Map(),  // pending: files picked on the home page, before there is a chat
  box(id) { if (!this.boxes.has(id)) this.boxes.set(id, { text: "", items: [], run: null, held: null, note: "" }); return this.boxes.get(id); },
  get here() { return state.current ? this.box(state.current.id) : null; },
  get items() { return this.here?.items || []; },
};
const isOpen = (id) => state.current?.id === id;
function keepBox() {
  const b = att.here; if (!b) return;
  b.text = $("input").value; b.run = { ...runOpts("c"), by: { ...runBy.c } };
}
function showBox() {
  const b = att.here; if (!b) return;
  $("input").value = b.text; putRun("c", b.run); autosize(); renderChips();
}
function fmtSize(n) { return n < 1024 ? n + " B" : n < 1048576 ? (n / 1024).toFixed(0) + " KB" : (n / 1048576).toFixed(1) + " MB"; }
const FILE_TYPES = [["image", /^(png|jpe?g|gif|webp|svg|heic|bmp)$/], ["pdf", /^pdf$/], ["sheet", /^(xls[xm]?|csv)$/], ["deck", /^(pptx?|key)$/]];
function fileIcon(name) {
  const ext = (name.split(".").pop() || "").toLowerCase(), s = el("span", "chip-ic " + (FILE_TYPES.find(([, re]) => re.test(ext))?.[0] || ""));
  s.append(svgIcon("M4 2h5l3 3v9H4zM9 2v3h3")); return s;
}
function renderChips() {
  const box = $("chips"), b = att.here; box.replaceChildren(); box.hidden = !att.items.length;
  for (const it of att.items) {
    const c = el("span", "chip " + it.state);
    c.title = it.error ? `${it.name}: ${it.error}` : it.name;
    c.append(fileIcon(it.name), el("span", "chip-name", midTrunc(it.name, 28)),
      el("span", "chip-meta muted", it.state === "up" ? Math.round(it.pct) + "%" : it.state === "err" ? it.error : fmtSize(it.size)));
    if (it.state === "err") {
      const r = el("button", "chip-x retry", "Try again"), id = state.current.id; r.type = "button"; r.setAttribute("aria-label", "Try again: " + it.name);
      r.addEventListener("click", () => { b.note = ""; uploadFile(it, id); });
      c.append(r);
    }
    const x = el("button", "chip-x", "\u00D7"); x.type = "button"; x.setAttribute("aria-label", "Remove " + it.name);
    const id = state.current.id;
    x.addEventListener("click", () => {
      b.items = b.items.filter((y) => y !== it); it.xhr?.abort();
      if (!b.items.some((y) => y.state === "err")) b.note = "";
      renderChips(); uploaded(id);
    });
    c.append(x); box.append(c);
  }
  const n = $("c-note"), said = b?.held ? "Sends as soon as the files have uploaded." : b?.note || "";
  if (n.firstChild?.textContent !== said) {
    n.replaceChildren(el("span", "", said));
    if (b?.held) n.append(setBtn("Don't send yet", "lf-link", () => { b.held = null; renderChips(); $("input").focus(); }));
  }
  n.hidden = !said;
  syncSend();
}
function uploadFile(it, id) {
  Object.assign(it, { state: "up", pct: 0, error: "" });
  const b = att.box(id), draw = () => { if (isOpen(id)) renderChips(); };
  if (!b.items.includes(it)) b.items.push(it);
  draw();
  const fd = new FormData(); fd.append("file", it.file, it.name);
  const x = new XMLHttpRequest(); it.xhr = x;
  x.open("POST", `/sessions/${id}/attachments`);
  x.setRequestHeader("X-Luma-Token", TOKEN);
  x.upload.onprogress = (e) => { if (e.lengthComputable) { it.pct = 100 * e.loaded / e.total; draw(); } };
  return new Promise((res) => {
    const end = () => { it.xhr = null; draw(); uploaded(id); res(); };
    x.onload = () => {
      let d = null; try { d = JSON.parse(x.responseText); } catch { /* not json */ }
      if (x.status === 200 && Array.isArray(d) && d[0]) { Object.assign(it, d[0], { state: "ok" }); }
      else { it.state = "err"; it.error = (d && d.error) || x.statusText || "upload failed"; }
      end();
    };
    x.onerror = () => { it.state = "err"; it.error = "didn't upload"; end(); };
    x.onabort = () => res();
    x.send(fd);
  });
}
// A message sent while its files were still uploading goes out once they're in.
function uploaded(id) {
  const b = att.box(id);
  if (b.held && !b.items.some((i) => i.state === "up")) { const { opts } = b.held; b.held = null; sendFrom(id, opts); }
}
function addFiles(files, id = state.current?.id) {
  files = [...files]; if (!files.length) return;
  if (!id) { att.pending.push(...files); renderHomeChips(); toast(`${files.length} file${files.length === 1 ? "" : "s"} will attach when you start`); return; }
  return Promise.all(files.map((file) => uploadFile({ file, name: file.name || "pasted.png", size: file.size }, id)));
}
function sentChip(rel) {
  const name = rel.split("/").pop();
  const b = el("button", "chip ok"); b.type = "button"; b.title = rel;
  b.append(fileIcon(name), el("span", "chip-name", midTrunc(name, 28)));
  b.classList.add("sent-chip"); b.dataset.path = rel;
  b.addEventListener("click", () => pvOpenFile(rel));
  return b;
}
function bootAttachments() {
  $("attach-btn").addEventListener("click", () => $("file-input").click());
  const back = () => $(state.current ? "input" : "h-input").focus();  // keep typing after the picker closes
  $("file-input").addEventListener("change", (e) => { addFiles(e.target.files); e.target.value = ""; back(); });
  $("file-input").addEventListener("cancel", back);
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

// Everything a yes covers, one line each (the CleanUp skill): never shortened, so nothing is approved unseen.
function itemList(items) {
  const ul = el("ul", "act-items");
  for (const i of items) {
    const li = el("li");
    li.append(el("span", "ai-label", i.label + (i.note ? ` (${i.note})` : "")), el("span", "ai-size", i.size));
    ul.append(li);
  }
  return ul;
}

function approvalCard(ev) {
  closeBlocks();
  const id = ev.approval;
  const card = el("div", "msg approval");
  card.append(el("div", "head", "Approval needed"), el("div", "act", ev.items ? ev.title : short(ev.action, 400)));
  if (ev.items) card.append(itemList(ev.items));
  card.append(el("div", "why", ev.reason || ""));
  if (ev.reviewer && ev.reviewer.reason) card.append(el("div", "why", "Reviewer: " + ev.reviewer.reason));
  const pic = pageShot(ev);
  if (pic) card.append(pic);
  const buttons = el("div", "buttons");
  const ok = el("button", "btn primary", "Approve"), no = el("button", "btn danger", "Deny");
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

// A fact the model noted for later chats. What's about the user, or a decision, is only saved on their yes.
const NOTED = { accepted: "Remembered", rejected: "Not remembered" };
function memoryCard(ev) {
  if (ev.status !== "needs-approval") {
    if (ev.where === "folder") addStep(el("div", "msg notice", `Noted for later chats in this folder: ${ev.line}`));
    return;
  }
  closeBlocks();
  const id = state.current.id, card = el("div", "msg memory-card"), row = el("div", "buttons"), st = el("span", "error-text");
  card.setAttribute("role", "group"); card.setAttribute("aria-label", "Remember this?"); st.setAttribute("role", "alert");
  card.append(el("div", "head", "Remember this?"), el("div", "mem-line", ev.line),
    el("div", "why", ev.where === "everywhere" ? "Every new chat will know it. You can change this in Settings, under Memory." : "New chats in this folder will know it."), row);
  const settle = (s) => { if (NOTED[s]) row.replaceChildren(el("span", "muted", NOTED[s])); };
  const answer = (accept) => async () => {
    st.textContent = ""; yes.disabled = no.disabled = true;
    try { await api("POST", "/memory", { id: ev.id, accept, dir: ev.where === "everywhere" ? null : state.current.dir }); settle(accept ? "accepted" : "rejected"); }
    catch (e) {
      const now = await api("GET", `/sessions/${id}/memory`).catch(() => ({}));  // perhaps answered in Settings
      if (NOTED[now[ev.id]]) settle(now[ev.id]); else { st.textContent = String(e.message || e); yes.disabled = no.disabled = false; }
    }
  };
  const yes = setBtn("Remember", "btn primary", answer(true)), no = setBtn("Don't", "btn", answer(false));
  row.append(yes, no, st);
  state.view.notes.set(ev.id, settle);
  append(card);
}
async function settleNotes() {
  const v = state.view; if (!v.notes.size) return;
  const now = await api("GET", `/sessions/${state.current.id}/memory`).catch(() => ({}));
  for (const [id, settle] of v.notes) settle(now[id]);
}

function onEvent(ev) {
  const v = state.view;
  switch (ev.type) {
    case "user":
      closeBlocks(); settleSteps();
      { const m = el("div", "msg user", ev.text || ""); m.dataset.text = ev.text || "";
        if (ev.attachments?.length) { const row = el("div", "chips sent"); for (const a of ev.attachments) row.append(sentChip(a)); m.append(row); }
        if (ev.run) { const row = el("div", "run-tags"); if (ev.run.ultra) row.append(el("span", "", "UltraCode")); else if (ev.run.goal) row.append(el("span", "", "Goal")); if (ev.run.minutes) row.append(el("span", "loop", `Loop, ${fmtMin(ev.run.minutes)}`)); m.append(row); }
        append(m); }
      { const i = v.queued.indexOf(ev.text); if (i >= 0) { v.queued.splice(i, 1); renderQueued(); } }
      v.sinceRun = true; v.drafts = []; v.lastMsg = null; v.working = true;
      setRunning(true);
      v.turnTokensIn = 0; v.turnTokensOut = 0; v.turnCached = 0;
      break;
    case "update": {
      const u = ev.update || {};
      const kind = u.sessionUpdate;
      const text = u.content?.text ?? "";
      if (kind === "agent_message_chunk") {
        if (!text) break;
        v.thinking = null; v.thinkText = "";
        if (!v.msg) { v.msg = el("div", "msg assistant"); append(v.msg); }
        v.msgText += text;
        schedule(v.msg);
      } else if (kind === "agent_thought_chunk") {
        if (!text) break;
        if (!v.thinking) {
          if (v.msg) { renderMarkdown(v.msg, v.msgText); v.msg.raw = v.msgText; v.lastMsg = v.msg; v.msg = null; v.msgText = ""; }
          v.thinking = el("details", "msg thinking");
          v.thinking.append(el("summary", "", "Thinking"), el("div", "body"));
          const g = addStep(v.thinking);
          g.thought = true; updateSteps(g, "Thinking…");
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
    case "memory": memoryCard(ev); break;
    case "second": secondLook(ev); break;
    case "mend": mendAnswer(ev); break;
    case "proof": proofLine(ev); break;
    case "app": appCard(ev); v.appNew = ev.state === "running" || v.appNew; break;
    case "auto_approved": notice(`Auto-approved: ${ev.reason || short(ev.action)}`, "muted"); break;
    case "sent_back": notice(`Refused, and the model was told why: ${ev.reason || short(ev.action)}`, "muted"); break;
    case "permission":
      if (ev.final && ev.final !== "allow" && ev.by !== "reviewer") notice(`Blocked: ${short(ev.action)} (${ev.reason || ev.final})`);
      break;
    case "model_call":
      v.turnTokensIn += ev.prompt_tokens || 0;
      v.turnCached += ev.cached_tokens || 0;
      v.turnTokensOut += ev.completion_tokens || 0;
      if (ev.prompt_tokens) { v.lastPrompt = ev.prompt_tokens; setGauge(ev.prompt_tokens); }
      break;
    case "model_wait": addStep(el("div", "msg notice", `Waiting for the model${ev.seconds ? ` (${ev.seconds}s)` : ""}`)); break;
    case "stream_guard": addStep(el("div", "msg notice", `Stream guard: ${short(ev.reason || ev.detail || ev.action || "intervened")}`)); break;
    case "notice": if (ev.text) addStep(el("div", "msg notice", ev.text)); break;
    case "mcp_timeout": addStep(el("div", "msg notice", "Tool server was slow to start")); break;
    case "error": closeBlocks(); settleSteps(); v.working = false; notice(`Error: ${short(ev.error || ev.message || ev.text || "unknown", 300)}`, "error"); setRunning(false); break;
    case "run": v.run = ev.run; if (runLive()) v.sinceRun = false; setRunning(runLive()); renderRun(); break;
    case "pass": append(passLine(ev)); break;
    case "next": append(passLine({ text: `Improving next: ${(ev.areas || []).join(", ") || "what's weakest"}`, items: ev.items })); break;
    case "run_end": v.working = false; append(runEndCard(ev)); v.sinceRun = false; break;
    case "turn_end": {
      closeBlocks(); settleSteps(); v.working = false;
      v.proving?.remove(); v.proving = null;
      replyActions(v.lastMsg); v.lastMsg = null;
      if (v.appNew) { append(v.appCard); v.appNew = false; }
      if (runLive() && ev.stopReason === "end_turn") break;  // the check comes next, and its line says how it went
      append(turnLine(ev, v));
      setRunning(false);
      editLast();
      break;
    }
    case "artifact": onArtifact(ev); break;
    case "files": closeBlocks(); settleSteps(); append(filesCard(ev)); break;
    case "changes": append(changesRow(ev)); break;
    case "undo": showUndone(ev); break;
    case "browser": browserStep(ev); break;
    case "draft": draftCard(ev); break;
    case "email": draftCard(draftFromEmail(ev)); break;  // chats from before drafts
    case "ran_for_you": {
      const t = v.tools.get(ev.call);
      if (t) { t.ran = ev.ok ? "completed" : "failed"; onToolCall({ toolCallId: ev.call }); t.output.textContent = ev.said || ""; }
      const a = String(ev.action || "");
      notice(ev.ok ? `Done, as you ${ev.by ? "asked" : "approved"}: ${short(a)}` : `You ${ev.by ? "asked for" : "approved"} this, but it didn't work: ${short(a)}. ${short(ev.said || "", 300)}`, ev.ok ? "muted" : "error");
      break;
    }
    case "acp_ended":  // routine, unless it cut a task short
      if (v.working) { notice("LumaCode was restarted before this was finished. Send a message to carry on."); v.working = false; }
      break;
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
  const t = transcript(), stick = t.scrollHeight - t.scrollTop - t.clientHeight < 80;  // the pane makes the text longer
  $("preview").hidden = !on;
  $("app").classList.toggle("pv-on", on);
  $("preview-toggle").setAttribute("aria-expanded", String(on));
  if (remember) localStorage.setItem("luma-preview", on ? "open" : "closed");
  if (stick) t.scrollTop = t.scrollHeight;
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
// What the turn made, as links: a click previews, a right-click has the rest.
const FILE_WORD = { html: "Web page", htm: "Web page", pdf: "PDF", pptx: "PowerPoint", docx: "Word", xlsx: "Excel", csv: "Table", md: "Notes", txt: "Text", app: "Mac app", zip: "Zip file", dmg: "Disk image", png: "Picture", jpg: "Picture", jpeg: "Picture", gif: "Picture", webp: "Picture", svg: "Picture" };
// What a task changed, with a way back: "Changed 3 files, made 1 · Review · Undo".
function changesRow(ev) {
  const n = (how) => (ev.files || []).filter((f) => f.how === how).length, total = ev.count || (ev.files || []).length;
  const c = { changed: n("changed"), made: n("made"), deleted: n("deleted") };
  const words = Object.entries(c).filter(([, k]) => k).map(([w, k], i) => `${w} ${k}${i ? "" : k === 1 ? " file" : " files"}`).join(", ");
  const d = el("div", "msg changes"), row = el("div", "ch-row"), text = el("span", "ch-text", total > 100 ? `Changed ${total} files` : words.charAt(0).toUpperCase() + words.slice(1));
  const look = el("button", "btn quiet", "Review"), undo = el("button", "btn quiet", "Undo"), list = el("div", "ch-list");
  look.type = undo.type = "button"; look.setAttribute("aria-expanded", "false"); list.hidden = true;
  const path = `/sessions/${state.current?.id}/changes/${ev.turn}`;
  const fill = async () => {
    try { const r = await api("GET", path); list.replaceChildren(...r.files.map(changedFile)); }
    catch (e) { list.replaceChildren(el("div", "muted", e.message)); }
  };
  look.addEventListener("click", async () => {
    if (list.hidden) await fill();
    list.hidden = !list.hidden; look.textContent = list.hidden ? "Review" : "Hide"; look.setAttribute("aria-expanded", String(!list.hidden));
  });
  undo.addEventListener("click", async () => {
    undo.disabled = true;
    try {
      const r = await api("POST", path + "/undo", {});
      if (!r.done) toast("Nothing was changed back: the files have changed since", "error");
      else if (r.left.length) toast(`Left alone, because ${r.left.length === 1 ? "it has" : "they have"} changed since: ${r.left.slice(0, 3).join(", ")}${r.left.length > 3 ? ` and ${r.left.length - 3} more` : ""}`, "", null, 9000);
    } catch (e) { toast(e.message, "error", null, 6000); }
    undo.disabled = false;
  });
  row.append(text, look, undo); d.append(row);
  if (ev.shared) d.append(el("div", "muted ch-note", "Another task was working in this folder too, so some of these may be its changes."));
  d.append(list);
  state.view.changes = state.view.changes || new Map();
  state.view.changes.set(ev.turn, { text, undo, words: text.textContent, fill: () => list.hidden || fill() });
  return d;
}
function changedFile(f) {
  const b = el("div", "ch-file"), name = el("span", "fc-name", f.path), head = el("div");
  head.append(name, el("span", "muted", f.how + (f.since && !f.kept ? "" : f.since ? ", and again since" : "")));
  b.append(head);
  if (!f.kept) b.append(el("div", "muted", "Too big to keep the earlier version, so Undo leaves it."));
  else if (f.old === undefined) b.append(el("div", "muted", "Not a text file, so there's nothing to show here. Undo still brings it back."));
  else if (f.old === f.new) b.append(el("div", "muted", "The words are the same; its look or layout changed."));
  else { const v = diffView(f.old, f.new); v.open = true; b.append(v); }
  return b;
}
function showUndone(ev) {
  const c = state.view.changes?.get(ev.turn);
  if (!c) return;
  c.text.textContent = ev.undone ? `Undone: ${c.words.charAt(0).toLowerCase()}${c.words.slice(1)}` : c.words;
  c.undo.textContent = ev.undone ? "Redo" : "Undo";
  c.fill();
}
function filesCard(ev) {
  const c = el("div", "msg files-card"); c.setAttribute("role", "group"); c.setAttribute("aria-label", "Files");
  for (const path of ev.files || []) {
    const row = el("div", "fc-row"), a = el("span", "fc-name", pvRel(path)), ext = (path.split(".").pop() || "").toLowerCase();
    markFileLink(a, path);
    const open = el("button", "btn quiet", "Open"), show = el("button", "btn quiet", "Show in Finder");
    for (const [b, reveal] of [[open, false], [show, true]]) { b.type = "button"; b.setAttribute("aria-label", `${b.textContent}: ${pvRel(path)}`); b.addEventListener("click", () => openPath(path, reveal)); }
    row.append(a, el("span", "muted", FILE_WORD[ext] || ext.toUpperCase()), el("span", "spacer"), open, show);
    c.append(row);
  }
  // The preview holds the check's screenshots while it works; once done it should hold the thing itself.
  const first = (ev.files || [])[0], kind = first && pvKind(first);
  if (pv.sel?.includes("/.luma/") && ["html", "pdf", "png", "md"].includes(kind)) {
    pv.items = [{ path: first, kind, ts: ev.ts }, ...pv.items.filter((x) => x.path !== first)];
    pvSelect(first);
  }
  return c;
}
// The picture of the page that a browser step or an approval carries; a click opens it full size.
function pageShot(ev) {
  const src = ev.shot ? pvUrl(ev.shot, ev.ts) : "";
  if (!src) return null;
  const b = el("button", "shot"); b.type = "button"; b.setAttribute("aria-label", `Open the picture of ${ev.title || ev.url || "the page"}`);
  const i = el("img"); i.src = src; i.alt = ""; i.loading = "lazy"; i.addEventListener("error", () => b.remove());
  b.append(i);
  b.addEventListener("click", () => {
    pv.items = [{ path: ev.shot, kind: "png", ts: ev.ts }, ...pv.items.filter((a) => a.path !== ev.shot)];
    $("preview-toggle").hidden = false; setPreviewOpen(true); pvSelect(ev.shot);
  });
  return b;
}
// A step in the browser: what it did, where, and the picture it left in the chat folder.
function browserStep(ev) {
  const box = el("div", "msg browser-step");
  const head = el("div", "muted", [short(ev.action || "Opened a page", 120), short(ev.title || ev.url || "", 90)].filter(Boolean).join(": "));
  head.title = ev.url || "";
  if (ev.signed_in) head.append(" ", el("span", "tag", "Signed in"));
  box.append(head);
  const pic = pageShot(ev);
  if (pic) box.append(pic);
  addStep(box);
}
function pvSelect(path) {
  const a = pv.items.find((x) => x.path === path);
  if (!a) return;
  pv.sel = path;
  $("pv-list").replaceChildren(...pv.items.map((x) => {
    const o = el("option", "", pvRel(x.path)); o.value = x.path; o.selected = x.path === path; return o;
  }));
  $("pv-name").textContent = state.current?.chat ? pvRel(a.path) : tildify(a.path);
  $("pv-name").title = state.current?.chat ? pvRel(a.path) : a.path;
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
    if (state.view?.app) {  // its pages ask that server for their data, and this pane can't reach it
      const bar = el("div", "pv-app"); bar.append(el("span", "", "This pane can't reach your app's server, so the page may be incomplete here."), appButton("Open the app", "open"));
      body.prepend(bar);
    }
  } else if (a.kind === "png") {
    const i = document.createElement("img"); i.src = pvUrl(a.path, a.ts); i.alt = pvRel(a.path);
    body.replaceChildren(i);
  } else if (a.kind === "pdf") {
    const f = document.createElement("iframe");
    f.title = "Preview of " + pvRel(a.path); f.src = pvUrl(a.path, a.ts);
    body.replaceChildren(f);
  } else if (a.kind === "md" || a.kind === "text") {
    body.replaceChildren(el("p", "muted", "Loading…"));
    // Same-origin: the UI's CSP blocks fetches to the preview gateway (7789).
    api("GET", `/sessions/${state.current.id}/text?path=${encodeURIComponent(a.path)}`).then((r) => {
      if (pv.sel !== path) return;
      const t = r.text || "", cut = !!r.truncated;
      if (a.kind === "md") { const d = el("div", "pv-md"); renderMarkdown(d, t); body.replaceChildren(d); }
      else { const pre = el("pre", "pv-text mono", t); body.replaceChildren(pre); }
      if (cut) body.append(el("p", "muted", "Showing the first 200 KB only."));
    }).catch((e) => { if (pv.sel === path) body.replaceChildren(el("p", "muted", "Could not load: " + e.message)); });
  } else if (a.kind === "other" || a.error) {
    const acts = el("div", "pv-acts");
    const o = el("button", "btn", "Open"); o.type = "button"; o.addEventListener("click", () => openPath(a.path));
    acts.append(o);
    if (!a.error) { const r = el("button", "btn", "Reveal in Finder"); r.type = "button"; r.addEventListener("click", () => openPath(a.path, true)); acts.append(r); }
    body.replaceChildren(el("p", "muted", a.error ? "Could not render: " + a.error : "No preview for this file type"), acts);
  } else if (a.pending) {
    body.replaceChildren(el("p", "muted", "Rendering pages…"));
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
async function pvResolve(path) {
  if (!state.current || !path) return null;
  try { const r = await api("POST", `/sessions/${state.current.id}/exists`, { paths: [path] }); return r?.found?.[path] || null; }
  catch { return null; }
}
function pvKind(path) {
  const e = (path.split(".").pop() || "").toLowerCase();
  if (["html", "htm"].includes(e)) return "html";
  if (["png", "jpg", "jpeg", "gif", "webp", "svg"].includes(e)) return "png";
  if (e === "pdf") return "pdf";
  if (["md", "markdown"].includes(e)) return "md";
  if (["txt", "csv", "tsv", "json", "py", "js", "ts", "css", "sh", "log", "toml", "yaml", "yml", "xml"].includes(e)) return "text";
  if (["pptx", "docx", "ppt", "doc", "odp", "odt", "rtf", "xlsx", "xlsm", "xls", "ods"].includes(e)) return "render";
  return "other";
}
async function pvOpenFile(path) {
  const abs = await pvResolve(path);
  if (!abs) { toast("That file isn't there any more", "error"); return; }
  const kind = pvKind(abs);
  const item = { path: abs, kind: kind === "render" ? (/\.(pptx?|odp)$/i.test(abs) ? "pptx" : /\.(xls[xm]?|ods)$/i.test(abs) ? "xlsx" : "docx") : kind, ts: String(Date.now()) };
  if (kind === "render") item.pending = true;
  pv.items = [item, ...pv.items.filter((x) => x.path !== abs)];
  $("preview-toggle").hidden = false;
  setPreviewOpen(true);
  pvSelect(abs);
  if (kind !== "render") return;
  try {
    const r = await api("POST", `/sessions/${state.current.id}/render`, { path: abs });
    if (r?.ok) { item.kind = r.kind || item.kind; item.pngs = r.pngs || []; } else item.error = r?.error || "render failed";
  } catch (e) { item.error = e.message; }
  item.pending = false;
  if (pv.sel === abs) pvSelect(abs);
}

// ---- file context menu --------------------------------------------------------
const FM_SEL = ".file-link, .pv-link, .sent-chip, #pv-name";
let fmState = null;
function fmClose(refocus = true) {
  if (!fmState) return;
  const { menu, opener } = fmState; fmState = null;
  menu.remove();
  if (!refocus) return;
  if (opener?.isConnected) opener.focus();
  else if (opener?.dataset.dir) [...document.querySelectorAll(".project-head button")].find((b) => b.dataset.dir === opener.dataset.dir && b.className === opener.className)?.focus();
}
function fmPlace(menu, x, y) {
  const r = menu.getBoundingClientRect();
  menu.style.left = Math.max(4, Math.min(x, innerWidth - r.width - 4)) + scrollX + "px";
  menu.style.top = Math.max(4, Math.min(y, innerHeight - r.height - 4)) + scrollY + "px";
}
function fmItems(menu) { return [...menu.querySelectorAll("[role=menuitem]:not([disabled])")]; }
async function fmOpen(opener, x, y) {
  fmClose(false);
  const raw = opener.id === "pv-name" ? pv.sel : opener.dataset.path;
  if (!raw || !state.current) return;
  const menu = el("div", "file-menu"); menu.setAttribute("role", "menu");
  menu.setAttribute("aria-label", "File actions");
  fmState = { menu, opener };
  let abs = raw.startsWith("/") ? raw : null;
  const need = async () => abs || (abs = await pvResolve(raw)) || (toast("That file isn't there any more", "error"), null);
  const item = (label, fn, cls = "") => {
    const b = el("button", "fm-item " + cls, label); b.type = "button"; b.setAttribute("role", "menuitem"); b.tabIndex = -1;
    b.addEventListener("click", async () => { fmClose(); const p = await need(); if (p) fn(p); });
    return b;
  };
  const openDef = item("Open", (p) => openPath(p));
  const group = el("div", "fm-group"); group.setAttribute("role", "group"); group.setAttribute("aria-label", "Open with");
  const finding = el("div", "fm-note muted", "Finding apps…");
  group.append(el("div", "fm-head", "Open with"), finding);
  menu.append(
    item("Preview", (p) => pvOpenFile(p)), openDef, group,
    item("Reveal in Finder", (p) => openPath(p, true)),
    item("Copy path", (p) => navigator.clipboard.writeText(p).then(() => toast("Path copied"), () => toast("Could not copy", "error"))),
  );
  document.body.append(menu);
  fmPlace(menu, x, y);
  fmItems(menu)[0]?.focus();
  const p = await need();
  if (!p || fmState?.menu !== menu) return;
  try {
    const r = await api("GET", `/sessions/${state.current.id}/apps?path=${encodeURIComponent(p)}`);
    if (fmState?.menu !== menu) return;
    if (r?.default?.name) openDef.textContent = "Open in " + r.default.name;
    const apps = (r?.apps || []).slice(0, 10);
    finding.replaceWith(...(apps.length ? apps.map((a) => item(a.name, (q) => api("POST", `/sessions/${state.current.id}/open`, { path: q, app: a.path })
      .catch((e) => notice(`Could not open ${pvRel(q)}: ${e.message}`, "error")), "fm-app")) : [el("div", "fm-note muted", "No apps found")]));
  } catch { if (fmState?.menu === menu) finding.textContent = "Could not list apps"; }
  if (fmState?.menu === menu) fmPlace(menu, x, y);
}
function projectMenu(p, name, opener, x, y) {
  fmClose(false);
  const menu = el("div", "file-menu"); menu.setAttribute("role", "menu"); menu.setAttribute("aria-label", `Actions for ${name}`);
  fmState = { menu, opener };
  const item = (label, fn, cls = "") => {
    const b = el("button", "fm-item " + cls, label); b.type = "button"; b.setAttribute("role", "menuitem"); b.tabIndex = -1;
    b.addEventListener("click", () => { fmClose(); fn(); });
    return b;
  };
  const sep = el("div", "fm-sep"); sep.setAttribute("role", "separator");
  menu.append(
    item("New task here", () => goHome(p.dir)),
    item("Show in Finder", () => api("POST", `/sessions/${encodeURIComponent((projectSessions(p)[0] || p.sessions[0]).id)}/open`, { path: p.dir, reveal: true })
      .catch((e) => toast(`Could not show the folder: ${e.message || e}`, "error"))),
    sep, item("Delete project", () => deleteProject(p, name), "danger"),
  );
  document.body.append(menu);
  fmPlace(menu, x, y);
  fmItems(menu)[0].focus();
}
function bootFileMenu() {
  document.addEventListener("contextmenu", (e) => {
    const t = e.target.closest?.(FM_SEL);
    if (!t) return;
    e.preventDefault(); fmOpen(t, e.clientX, e.clientY);
  });
  document.addEventListener("keydown", (e) => {
    if (fmState) {
      const items = fmItems(fmState.menu), i = items.indexOf(document.activeElement);
      if (e.key === "Escape") { e.preventDefault(); e.stopImmediatePropagation(); fmClose(); }
      else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        const n = items.length; if (!n) return;
        items[(i + (e.key === "ArrowDown" ? 1 : -1) + n) % n].focus();
      } else if (e.key === "Tab") { e.preventDefault(); }
      return;
    }
    const t = document.activeElement?.closest?.(FM_SEL);
    if (t && (e.key === "ContextMenu" || (e.key === "F10" && e.shiftKey))) {
      e.preventDefault();
      const r = t.getBoundingClientRect(); fmOpen(t, r.left, r.bottom + 2);
    }
  });
  document.addEventListener("mousedown", (e) => { if (fmState && !fmState.menu.contains(e.target)) fmClose(false); }, true);
  addEventListener("scroll", (e) => { if (fmState && !fmState.menu.contains(e.target)) fmClose(false); }, true);
  addEventListener("resize", () => fmClose(false));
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
async function openSession(id, again = false) {  // again: the connection dropped, so the same chat is read afresh
  const mine = state.opening = {}, late = () => state.opening !== mine;  // another chat was picked while this one loaded
  if (!again) showPanel(null);
  const s = await api("GET", `/sessions/${id}`);
  if (late()) return;
  if (state.ws) { state.ws.onclose = null; state.ws.close(); state.ws = null; }
  state.retry = 0; $("reconnect").hidden = true;
  if (!again) closeFind();
  keepBox();
  state.current = s;
  syncHome();
  state.view = newView();
  state.live = false;
  state.next = 0;
  setRunning(state.current.status === "busy");
  transcript().replaceChildren($("empty"));
  pvReset();
  $("empty").hidden = true;
  setPlan(null); setGauge(0); renderHeader(); renderSidebar();
  $("input").disabled = false; showBox();
  const hist = await api("GET", `/sessions/${id}/events?since=0`);
  if (late()) return;
  for (const ev of hist.events) onEvent(ev);
  state.next = hist.next;
  if (state.view.run && state.current.run) state.view.run = state.current.run;
  state.view.queued = [...(state.current.queued || [])]; renderQueued(); renderRun();
  if (state.current.status === "error" && state.current.error) notice(`This session stopped: ${state.current.error}.`, "error");
  state.live = true;
  setRunning(state.current.status === "busy");
  transcript().scrollTop = transcript().scrollHeight;
  connect(id);
  syncComposer();
  settleNotes();
  if (!again) $("input").focus();
}

// Text is saved in larger pieces than it's shown in, so there's no telling which of it got here before the connection
// dropped. Reading the chat again is quick and can't double or lose any.
async function rejoin(id) {
  const t = transcript(), at = t.scrollTop, end = t.scrollHeight - at - t.clientHeight < 80;
  await openSession(id, true);
  if (!end) t.scrollTop = at;
}

function connect(id) {
  const url = `ws://${location.host}/sessions/${encodeURIComponent(id)}/stream?since=${state.next}`;
  const ws = new WebSocket(url, ["luma", "luma-token." + TOKEN]);
  state.ws = ws;
  ws.onopen = () => { state.retry = 0; $("reconnect").hidden = true; };
  ws.onmessage = (m) => {
    if (state.ws !== ws || !isOpen(id)) return;
    state.next++;
    try { onEvent(JSON.parse(m.data)); } catch (e) { console.error(e); }
    if (/"type": ?"(parked|permission|turn_end)"/.test(m.data)) refresh();
  };
  ws.onclose = () => {
    if (state.ws !== ws) return;
    const wait = Math.min(10, 2 ** state.retry) * 1000;  // 1, 2, 4, 8, 10 s
    state.retry++;
    $("reconnect").hidden = false;
    setTimeout(() => { if (state.ws === ws && state.current?.id === id) rejoin(id).catch(() => ws.onclose()); }, wait);
  };
}

// ---- composer ---------------------------------------------------------------
function setRunning(on) {
  state.running = on;
  syncComposer();
  syncSend();
}
// While it works the button is Stop, until there's something to send.
const typed = () => !!$("input").value.trim() || att.items.length > 0;
function syncSend() {
  const b = $("send"), stopping = state.running && !typed();
  $("send-word").textContent = stopping ? "Stop" : "Send";  // the button shows an icon; this is what it's called
  b.title = stopping ? "Stop (Esc)" : "Send (Enter)";
  b.setAttribute("aria-label", stopping ? "Stop the current work (Esc)" : state.running ? "Send, it's picked up at the next step" : "Send message");
  b.classList.toggle("stop", stopping);
  b.disabled = !state.current || (!stopping && !loopTimeOk("c"));
}

function autosize() {
  const t = $("input");
  t.style.height = "auto";
  t.style.height = Math.min(t.scrollHeight, Math.round(window.innerHeight * 0.4)) + "px";
}

async function send() {
  if (!state.current) return;
  if (state.running && !typed()) { await stop(); return; }
  if (!loopTimeOk("c")) { $("c-mm").focus(); return; }
  await sendFrom(state.current.id);
}
// Sends what one chat's box holds, whichever chat is open by then.
async function sendFrom(id, opts = null) {
  const b = att.box(id);
  if (isOpen(id)) keepBox();
  b.note = ""; b.held = null;
  const bad = b.items.filter((i) => i.state === "err"), draw = () => { if (isOpen(id)) renderChips(); };
  if (bad.length) {
    b.note = `Not sent: ${bad.length > 1 ? bad.length + " files" : bad[0].name} didn't upload. Try again or remove ${bad.length > 1 ? "them" : "it"}, then send.`;
    if (!isOpen(id)) toast("A message wasn't sent, because a file didn't upload", "error");
    draw(); return;
  }
  if (b.items.some((i) => i.state === "up")) { b.held = { opts }; draw(); return; }
  const { by, ...run } = opts || b.run || {}, said = b.text, items = b.items, attachments = items.map((i) => i.path);
  let text = said.trim();
  if (!text && !attachments.length) { draw(); return; }
  if (run.goal || run.loop || run.ultra) text = stripRun(text) || "Keep going";  // "/loop 30m" on its own: more of the same
  const v = state.view, midway = isOpen(id) && state.running;
  if (midway && text) { v.queued.push(text); renderQueued(); }
  const rw = b.rewind;
  Object.assign(b, { text: "", items: [], run: null, rewind: false });
  if (isOpen(id)) { showBox(); setRunning(true); }
  try {
    await api("POST", `/sessions/${id}/prompt`, { text, ...(attachments.length && { attachments }), ...(rw && { rewind: true }), ...run });
    if (rw && isOpen(id)) rejoin(id).catch(() => {});  // the dropped turn is gone from the log, so read the chat again
  }
  catch (e) {
    if (isOpen(id)) keepBox();
    b.text = [said, b.text].filter(Boolean).join("\n"); b.items = [...items, ...b.items]; b.run = { ...run, by }; b.rewind = rw;
    toast("Could not send", "error");
    if (midway && text) v.queued.splice(v.queued.lastIndexOf(text), 1);
    if (isOpen(id)) { renderQueued(); notice(`Could not send: ${e.message}`, "error"); setRunning(midway); showBox(); }
    else b.note = `Not sent: ${e.message}`;
  }
}
// The first message of a new chat, with the files picked before it existed.
async function firstMessage(id, text, files, opts = {}) {
  Object.assign(att.box(id), { text, run: { ...opts } });
  if (isOpen(id)) showBox();
  files.forEach((f) => addFiles([f], id));
  await sendFrom(id, opts);
}

async function stop() {
  if (!state.current) return;
  try { await api("POST", `/sessions/${state.current.id}/cancel`); }
  catch (e) { notice(`Could not stop: ${e.message}`, "error"); }
}

// ---- new session dialog -----------------------------------------------------
function openNew(prompt = "") {
  $("n-error").hidden = true;
  $("n-dir").value = state.current && !state.current.chat ? state.current.dir : "";
  $("n-prompt").value = prompt;
  $("new-dialog").showModal();
  $("n-dir").focus();
}

async function createSession(e) {
  e.preventDefault();
  const dir = $("n-dir").value.trim(), title = $("n-title").value.trim(), prompt = $("n-prompt").value.trim();
  $("n-create").disabled = true;
  try {
    const s = await api("POST", "/sessions", { dir: dir || undefined, title });
    $("new-dialog").close();
    $("n-title").value = ""; $("n-prompt").value = "";
    await refresh();
    await openSession(s.id);
    const queued = att.pending.splice(0);
    if (prompt || queued.length) await firstMessage(s.id, prompt, queued);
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
  syncHome();
  if (name === "inbox") renderInbox();
  if (name === "settings") renderSettings();
  selfPanel(name);
  renderRun();
  renderSidebar();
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
    card.append(head, el("div", "act", short(a.action, 200)));
    if (a.reason) card.append(el("div", "muted", a.reason));
    const row = el("div", "row");
    const ok = el("button", "btn primary", a.shot ? "See the page" : "Approve"), no = el("button", "btn danger", "Deny"), st = el("span", "error-text");
    ok.type = no.type = "button";
    // What a browser click would send or pay shows only in the picture, and that's in the chat.
    ok.addEventListener("click", (e) => { e.stopPropagation(); if (a.shot && s) openSession(s.id); else decideApproval(a.id, "approve", st, [ok, no]); });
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
  if (localModels().length) box.append(el("div", "muted", `Available: ${m.models.filter((id) => !cloudOf(id)).map(modelName).join(", ")}`));
  if (m?.loaded?.length) box.append(el("div", "muted", `Loaded: ${m.loaded.map(modelName).join(", ")}`));
  if (state.status) box.append(el("div", "muted", `Sandbox: ${state.status.sandbox ? "on" : "off"}`));
}

const SKILL_KINDS = ["write", "build", "research"];
async function renderSettings() {
  const p = $("panel");
  p.replaceChildren(el("h2", "", "Settings"), el("h3", "", "Appearance"));
  const th = el("div", "seg"); th.setAttribute("role", "radiogroup"); th.setAttribute("aria-label", "Theme");
  const cur = localStorage.getItem("luma-theme") || "system";
  for (const t of ["light", "dark", "system"]) {
    const b = el("button", "", t.charAt(0).toUpperCase() + t.slice(1)); b.type = "button";
    b.setAttribute("role", "radio"); b.setAttribute("aria-checked", String(t === cur));
    b.addEventListener("click", () => { setTheme(t); th.querySelectorAll("button").forEach((x) => x.setAttribute("aria-checked", String(x === b))); toast("Saved"); });
    th.append(b);
  }
  p.append(th, el("h3", "", "Model"));
  const mb = el("div", "item"); mb.id = "model-box"; p.append(mb); renderModel();
  p.append(aloneSettings(), cloudSettings(), searchSettings(), browserSettings(), memorySettings(), upkeepSettings());
  p.append(el("h3", "", "Skills"), el("p", "muted", "Skills that are on are used automatically when a task fits them. Type / in a prompt to pick one yourself. Changes apply to new tasks."));
  const holder = el("div"); p.append(holder);
  let list;
  try { list = await api("GET", "/skills"); }
  catch (e) { holder.append(el("p", "error-text", `Could not load skills: ${e.message}`)); return; }
  if (state.panel !== "settings") return;
  const bySrc = new Map(), hidden = list.filter((sk) => sk.hidden);
  for (const sk of list.filter((s) => !s.hidden)) { const k = sk.source || "other"; if (!bySrc.has(k)) bySrc.set(k, []); bySrc.get(k).push(sk); }
  const SRC = { builtin: "Built into LumaCode", user: "From Claude Code", plugin: "From Claude Code plugins", project: "From this project" };
  for (const src of ["builtin", "user", "plugin", "project", ...[...bySrc.keys()].filter((k) => !(k in SRC))]) {
    const items = bySrc.get(src);
    if (!items) continue;
    holder.append(el("h4", "skill-src", SRC[src] || `From ${src}`));
    for (const sk of items) holder.append(skillCard(sk));
  }
  if (!list.length) holder.append(el("p", "muted", "No skills found."));
  if (hidden.length) {
    const box = el("details", "hidden-skills");
    box.append(el("summary", "muted", `Hidden (${hidden.length})`));
    for (const sk of hidden) box.append(skillCard(sk));
    holder.append(box);
  }
}

// ---- settings: cloud models, web search, browser ----------------------------
const setBtn = (label, cls, run) => { const b = el("button", cls || "btn", label); b.type = "button"; if (run) b.addEventListener("click", () => run(b)); return b; };
// Runs one change: the card's buttons wait, and what went wrong shows in the card.
async function saving(card, fn) {
  const msg = card.querySelector(".error-text"), bs = [...card.querySelectorAll("button")].filter((b) => !b.disabled);
  msg.textContent = ""; bs.forEach((b) => { b.disabled = true; });
  try { await fn(); } catch (e) { msg.textContent = String(e.message || e); }
  finally { bs.forEach((b) => { b.disabled = false; }); }
}
// The first click asks, the second does it.
function sureBtn(label, sure, run) {
  let t = 0;
  const b = setBtn(label, "btn quiet", () => {
    if (t) { clearTimeout(t); t = 0; run(); return; }
    b.textContent = sure; b.classList.add("danger");
    t = setTimeout(() => { t = 0; b.textContent = label; b.classList.remove("danger"); }, 5000);
  });
  return b;
}
function setField(label, type = "text", hint = "") {
  const w = el("label", "set-field"), i = el("input");
  i.type = type; i.autocomplete = "off"; i.spellcheck = false; i.placeholder = hint;
  w.append(el("span", "", label), i);
  return [w, i];
}
function setSelect(label, options) {
  const w = el("label", "set-field"), s = el("select");
  for (const [v, t] of options) { const o = el("option", "", t); o.value = v; s.append(o); }
  w.append(el("span", "", label), s);
  return [w, s];
}
// A key field and its button. The field is emptied as soon as the key is saved.
function keyForm(card, label, button, save, cancel) {
  const f = el("form", "set-form"), [w, key] = setField(label, "password"), row = el("div", "row"), ok = el("button", "btn primary", button);
  ok.type = "submit"; row.append(ok);
  if (cancel) row.append(setBtn("Cancel", "btn quiet", cancel));
  f.append(w, row);
  f.addEventListener("submit", (e) => { e.preventDefault(); saving(card, async () => { const done = await save(key.value); key.value = ""; done?.(); }); });
  return f;
}
function setSection(title, about, path, draw) {
  const box = el("section", "set-section"), body = el("div", "set-body");
  box.append(el("h3", "", title), el("p", "muted", about), body);
  const show = (d, ...more) => { body.replaceChildren(...draw(d, show, ...more)); };
  api("GET", path).then(show, (e) => body.replaceChildren(el("p", "error-text", `Could not load this: ${e.message || e}`)));
  return box;
}

function cloudSettings() {
  return setSection("Cloud models", "Use a model from a service you have a key for. A chat goes to the service only when you pick one of its models. Keys stay in your Mac's Keychain.",
    "/cloud", (d, show, openId) => [...d.services.map((s) => serviceCard(s, show, s.id === openId)), addServiceCard(d, show)]);
}
function serviceCard(s, show, picking) {
  const c = el("div", "item"), base = `/cloud/services/${encodeURIComponent(s.id)}`, msg = el("div", "error-text"), body = el("div", "set-inner");
  msg.setAttribute("role", "alert");
  const head = el("div", "row");
  head.append(el("span", "name", s.name), el("span", "muted", s.hint ? `Key ${s.hint}` : "No key saved"));
  c.append(head, body, msg);
  const main = () => {
    msg.textContent = "";
    const kids = s.models.map((m) => {
      const r = el("div", "row set-model"), said = el("span", "muted");
      said.setAttribute("role", "status");
      const t = setBtn("Test", "btn quiet", () => { said.textContent = "Testing…"; saving(c, async () => {
        try { await api("POST", base + "/test", { model: m.id }); said.textContent = "Works"; } catch (e) { said.textContent = ""; throw e; } }); });
      t.setAttribute("aria-label", `Test ${m.name || m.id}`);
      r.append(el("span", "", m.name || m.id), el("span", "spacer"), said, t);
      return r;
    });
    if (!kids.length) kids.push(el("div", "muted", "No models picked yet."));
    const row = el("div", "row");
    row.append(setBtn("Choose models", s.models.length ? "btn" : "btn primary", choose), setBtn("Change key", "btn", change),
      sureBtn("Remove", "Remove it and its key", () => saving(c, async () => { show(await api("DELETE", base)); toast(`${s.name} removed`); refresh(); })));
    body.replaceChildren(...kids, row);
  };
  const change = () => {
    body.replaceChildren(keyForm(c, `New key for ${s.name}`, "Check and save", async (key) => {
      const d = await api("POST", base + "/key", { key });
      return () => { show(d); toast("Key saved"); };
    }, main));
    body.querySelector("input").focus();
  };
  const choose = () => {
    body.replaceChildren(el("div", "muted", "Loading the list…"));
    saving(c, async () => {
      let models;
      try { models = (await api("GET", base + "/available")).models; } catch (e) { main(); throw e; }
      const ids = new Set(models.map((m) => m.id)), on = new Set(s.models.map((m) => m.id));
      models = [...s.models, ...models.filter((m) => !on.has(m.id))];  // picked ones first
      const [w, q] = setField("Search models", "search"), list = el("div", "set-list"), none = el("div", "pop-empty", "No model matches.");
      list.setAttribute("role", "group"); list.setAttribute("aria-label", `Models from ${s.name}`);
      const save = setBtn("", "btn primary", () => saving(c, async () => {
        show(await api("POST", base + "/models", { models: [...on] })); toast("Saved"); refresh(); }));
      const count = () => { save.textContent = on.size ? `Save ${on.size} ${on.size === 1 ? "model" : "models"}` : "Save with none"; };
      const rows = models.map((m) => {
        const b = setBtn("", "pop-item"), txt = el("span", "pi-text"), tick = el("span", "pi-check");
        txt.append(el("span", "pi-label", m.name || m.id));
        const sub = [m.name && m.name !== m.id ? m.id : "", ids.has(m.id) ? "" : "No longer offered"].filter(Boolean).join(", ");
        if (sub) txt.append(el("span", "pi-sub", sub));
        b.append(txt, tick); b.setAttribute("role", "checkbox");
        const mark = () => { b.setAttribute("aria-checked", String(on.has(m.id))); tick.textContent = on.has(m.id) ? "✓" : ""; };
        b.addEventListener("click", () => { on.has(m.id) ? on.delete(m.id) : on.add(m.id); mark(); count(); });
        mark();
        return [b, `${m.name || ""} ${m.id}`.toLowerCase()];
      });
      list.append(...rows.map((r) => r[0]), none);
      const filter = () => {
        const words = q.value.toLowerCase().split(/\s+/).filter(Boolean);
        let n = 0;
        for (const [b, t] of rows) { b.hidden = !words.every((x) => t.includes(x)); if (!b.hidden) n++; }
        none.hidden = n > 0;
      };
      q.addEventListener("input", filter); filter(); count();
      const row = el("div", "row"); row.append(save, setBtn("Cancel", "btn quiet", main));
      body.replaceChildren(w, list, row); q.focus();
    });
  };
  main();
  if (picking) choose();
  return c;
}
function addServiceCard(d, show) {
  const c = el("div", "item"), have = new Set(d.services.map((s) => s.id)), msg = el("div", "error-text"), own = el("div", "set-form");
  msg.setAttribute("role", "alert");
  const [w, pick] = setSelect("Service", [...d.presets.filter((p) => !have.has(p.id)).map((p) => [p.id, p.name]), ["", "Another service"]]);
  const [nw, name] = setField("Name"), [uw, url] = setField("Address", "text", "https://example.com/v1");
  const [fw, format] = setSelect("Works like", [["openai", "OpenAI (most services)"], ["claude", "Anthropic"]]);
  own.append(nw, uw, fw);
  const sync = () => { own.hidden = !!pick.value; };
  pick.addEventListener("change", sync); sync();
  const f = keyForm(c, "Key", "Check and add", async (key) => {
    const r = await api("POST", "/cloud/services", pick.value ? { preset: pick.value, key } : { name: name.value, url: url.value, format: format.value, key });
    return () => { show(r, r.added); toast("Added. Now pick its models"); refresh(); };
  });
  f.prepend(w, own);
  c.append(el("div", "name", "Add a service"), f, msg);
  return c;
}

function searchSettings() {
  return setSection("Web search", "LumaCode searches with Tavily when it has a key, and with free search engines when it doesn't.", "/search-key", (d, show) => {
    const c = el("div", "item"), msg = el("div", "error-text"), body = el("div", "set-inner");
    msg.setAttribute("role", "alert");
    const from = { settings: `Tavily key ${d.hint || ""}, saved here`, env: "Tavily key from the TAVILY_API_KEY setting on this Mac", keychain: "Tavily key already in your Mac's Keychain" };
    c.append(el("div", "name", d.source ? from[d.source] || "Tavily key found" : "No Tavily key"));
    if (d.source) {
      const u = d.usage;
      c.append(el("div", "muted", u?.used == null ? "Tavily didn't say how many searches are used." : u.limit == null ? `${fmtNum(u.used)} searches used` : `${fmtNum(u.used)} of ${fmtNum(u.limit)} searches used`));
    }
    const main = () => {
      msg.textContent = "";
      const row = el("div", "row");
      row.append(setBtn(d.source === "settings" ? "Change key" : "Use another key", "btn", () => { body.replaceChildren(form(main)); body.querySelector("input").focus(); }));
      if (d.source === "settings") row.append(sureBtn("Remove", "Remove this key", () => saving(c, async () => { show(await api("DELETE", "/search-key")); toast("Key removed"); })));
      body.replaceChildren(row);
    };
    const form = (cancel) => keyForm(c, "Tavily key", "Check and save", async (key) => {
      const r = await api("POST", "/search-key", { key });
      return () => { show(r); toast("Key saved"); };
    }, cancel);
    if (d.source) main(); else body.append(form());
    c.append(body, msg);
    return [c];
  });
}

function browserSettings() {
  return setSection("Browser", "LumaCode can open websites in Chrome. Sending, paying and publishing always wait for your approval.", "/browser", (d, show) => {
    const c = el("div", "item"), msg = el("div", "error-text"), head = el("div", "row"), row = el("div", "row"), wait = el("div", "muted");
    msg.setAttribute("role", "alert"); wait.setAttribute("role", "status"); wait.hidden = true;
    const sw = setBtn("", "switch", () => saving(c, async () => { show(await api("POST", "/browser/enabled", { on: !d.enabled })); toast(d.enabled ? "Signed-in browser is off" : "Signed-in browser is on"); }));
    sw.setAttribute("role", "switch"); sw.setAttribute("aria-checked", String(!!d.enabled)); sw.setAttribute("aria-label", "Use my sign-ins");
    head.append(el("span", "name", "Use my sign-ins"), el("span", "spacer"), sw);
    const post = (path, said) => saving(c, async () => { try { show(await api("POST", path)); if (said) toast(said); } finally { wait.hidden = true; } });
    const done = setBtn("Done", "btn", () => { wait.textContent = "Saving your sign-ins. This takes about half a minute."; wait.hidden = false; post("/browser/done", "Sign-ins saved"); });
    row.append(setBtn("Sign in to websites", "btn", () => post("/browser/signin")), done,
      sureBtn("Clear sign-ins", "Sign out of everything", () => post("/browser/clear", "Sign-ins cleared")));
    c.append(head, el("div", "muted", "When this is on, LumaCode can use the websites you signed in to here. When it's off, it browses as a visitor."),
      row, el("div", "muted", "Sign in opens a separate Chrome window. Press Done when you have finished signing in."), wait, msg);
    return [c];
  });
}

function memorySettings() {
  return setSection("Memory", "What new chats already know. Nothing about you is saved until you say yes.", "/memory", (d, show) => {
    const out = [];
    const group = (title, note) => { const c = el("div", "item"), m = el("div", "error-text"); m.setAttribute("role", "alert"); c.append(el("div", "name", title)); if (note) c.append(el("div", "muted", note)); out.push(c); return [c, m]; };
    const change = (c, body, said) => saving(c, async () => { await api("POST", "/memory", body); show(await api("GET", "/memory")); toast(said); });
    const line = (c, x, dir) => {
      const r = el("div", "mem-row"), b = sureBtn("Forget", "Forget this", () => change(c, { forget: x.line, section: x.section, dir }, "Forgotten"));
      b.setAttribute("aria-label", "Forget: " + x.line); r.append(el("span", "mem-line", x.line), b); return r;
    };
    if (d.waiting.length) {
      const [c, m] = group("Waiting for your yes");
      for (const x of d.waiting) {
        const r = el("div", "mem-row"), dir = x.dir, t = el("span", "mem-line", x.line);
        if (dir && !x.chat) t.append(el("span", "muted", ` (for ${basename(dir)})`));
        r.append(t, setBtn("Remember", "btn", () => change(c, { id: x.id, accept: true, dir }, "Remembered")), setBtn("Don't", "btn quiet", () => change(c, { id: x.id, accept: false, dir }, "Not remembered")));
        c.append(r);
      }
      c.append(m);
    }
    const [me, msg] = group("About you", d.about.length ? "Every new chat knows this." : "Nothing yet. Add something, or tell LumaCode to remember it in a chat.");
    for (const x of d.about) me.append(line(me, x, null));
    const f = el("form", "mem-row"), add = el("input"), ok = el("button", "btn", "Add"); ok.type = "submit";
    add.type = "text"; add.maxLength = 299; add.placeholder = "For example: I prefer short answers"; add.setAttribute("aria-label", "Something every new chat should know");
    f.addEventListener("submit", (e) => { e.preventDefault(); if (add.value.trim()) change(me, { add: add.value }, "Remembered"); });
    f.append(add, ok); me.append(f, msg);
    for (const x of d.folders) {
      const [c, m] = group(basename(x.dir), "New chats in this folder know this.");
      c.title = x.dir;
      for (const y of x.lines) c.append(line(c, y, x.dir));
      c.append(m);
    }
    return out;
  });
}

function aloneSettings() {
  return setSection("Working by itself", "What LumaCode settles without stopping to ask you.", "/settings", (d, show) => {
    const row = (name, about, key, on, value) => {
      const c = el("div", "item"), h = el("div", "row"), msg = el("div", "error-text"); msg.setAttribute("role", "alert");
      const sw = setBtn("", "switch", async () => {
        msg.textContent = "";
        try { show(await api("POST", "/settings", { [key]: value(!on) })); } catch (e) { msg.textContent = String(e.message || e); }
      });
      sw.setAttribute("role", "switch"); sw.setAttribute("aria-checked", String(on)); sw.setAttribute("aria-label", name);
      h.append(el("span", "name", name), el("span", "spacer"), sw); c.append(h, el("div", "muted", about), msg);
      return c;
    };
    return [
      row("Decide permissions for me", "Safe steps the task needs go ahead. Risky steps, and ones you didn't ask for, are refused, and the model is told why so it finds another way. Sending, paying and publishing in the browser still wait for you. Off: unclear steps wait for your answer.",
        "approvals", d.approvals !== "ask", (on) => on ? "auto" : "ask"),
      row("Check answers before you rely on them", "A second reader goes over each longer answer, counts the limits you gave and looks up claims made from memory. You see the answer at once; if something in it is wrong, only those words change, and a line under it says which.",
        "second_look", d.second_look !== false, (on) => on),
    ];
  });
}

function upkeepSettings() {
  return setSection("Upkeep", "Once a day LumaCode clears leftovers of its own that nothing uses again. Anything that would change what it knows or can do is listed here for you to decide, never changed by itself.", "/upkeep", (d, show) => {
    const out = [], c = el("div", "item"), msg = el("div", "error-text");
    msg.setAttribute("role", "alert");
    if (!d.ran) c.append(el("div", "muted", "It hasn't run yet. It runs 10 minutes after LumaCode starts, once nothing is busy."));
    else {
      const w = d.swept || {};
      c.append(el("div", "muted", `Last ran ${new Date(d.ran * 1000).toLocaleString()}.`));
      c.append(el("div", "", w.refused ? `Stopped before deleting anything: ${w.refused}.` : w.removed ? `Cleared ${w.removed} ${w.removed === 1 ? "leftover" : "leftovers"} (${fmtSize(w.bytes)}).` : "Nothing to clear."));
      if (!d.flags.length) c.append(el("div", "", "Nothing needs you."));
      for (const f of d.flags) { const r = el("div", "mem-row"); r.append(el("span", "mem-line", f.text + " "), el("span", "muted", `(${f.where})`)); c.append(r); }
      const z = d.sizes || {};
      c.append(el("div", "muted small", `Space used: chats ${fmtSize(z.chats || 0)}, skills ${fmtSize(z.skills || 0)} (copies share most of their bytes with the source), self-improvement ${fmtSize(z.self_improvement || 0)}, logs ${fmtSize(z.logs || 0)}.`));
    }
    const row = el("div", "row");
    row.append(setBtn("Check now", "btn", async (b) => {
      b.disabled = true; msg.textContent = "";
      try { show(await api("POST", "/upkeep")); }
      catch (e) { msg.textContent = String(e.message || e); b.disabled = false; }
    }));
    c.append(row, msg); out.push(c);
    return out;
  });
}

function skillCard(sk) {
  const c = el("div", "item skill-card");
  const head = el("div", "row");
  const name = el("span", "name", sk.name);
  head.append(name);
  if (sk.installed && sk.verdict && sk.verdict !== "ready") head.append(el("span", "tag " + sk.verdict, sk.verdict === "incompatible" ? "Needs adapting" : sk.verdict));
  head.append(el("span", "spacer"));
  const msg = el("div", "error-text");
  if (sk.installed) {
    const allowed = sk.allowed_kinds || SKILL_KINDS.filter((k) => !sk.refused?.[k]);
    const on = sk.enabled ?? (sk.kinds || []).length > 0;
    const sw = el("button", "switch"); sw.type = "button"; sw.setAttribute("role", "switch");
    sw.setAttribute("aria-checked", String(on)); sw.setAttribute("aria-label", `${sk.name} ${on ? "on" : "off"}`);
    sw.disabled = !allowed.length;
    if (!allowed.length) sw.title = "LumaCode has no tools this skill needs yet";
    sw.addEventListener("click", async () => {
      sw.disabled = true; msg.textContent = "";
      try {
        const r = await api("POST", `/skills/${encodeURIComponent(sk.name)}/kinds`, { kinds: on ? [] : allowed });
        sk.kinds = r.kinds; sk.enabled = (r.kinds || []).length > 0; c.replaceWith(skillCard(sk)); state.skills = null;
        toast(sk.enabled ? `${sk.name} is on` : `${sk.name} is off`);
      } catch (e) { msg.textContent = String(e.message || e); sw.disabled = false; }
    });
    head.append(sw);
  }
  c.append(head);
  if (sk.description) c.append(el("div", "skill-desc", short(sk.description, 220)));
  if (sk.missing?.length) c.append(el("div", "muted small", `Needs tools LumaCode doesn't have yet: ${sk.missing.join(", ")}`));
  const row = el("div", "row");
  const act = (label, action, cls = "btn") => {
    const b = el("button", cls, label); b.type = "button";
    b.addEventListener("click", async () => {
      b.disabled = true; msg.textContent = "";
      try { await api("POST", `/skills/${encodeURIComponent(sk.name)}/${action}`); state.skills = null; renderSettings(); }
      catch (e) { msg.textContent = String(e.message || e); b.disabled = false; }
    });
    row.append(b);
  };
  if (!sk.installed) {
    act("Install", "install", "btn primary");
    act(sk.hidden ? "Show in list" : "Hide", sk.hidden ? "show" : "hide", "btn quiet");
  } else {
    if (sk.update_available) act("Update", "update", "btn primary");
    if (sk.source !== "builtin") act("Remove", "remove", "btn quiet");
  }
  if (row.children.length) c.append(row);
  c.append(msg);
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
  applyTheme();
  $("app").hidden = false;
  bootHome(); bootPalette(); bootFind(); syncHome();
  bootModelPicker("h"); bootModelPicker("c");
  $("search-btn").addEventListener("click", openPalette);
  skillMenu($("input")); loadSkills();
  $("composer").addEventListener("submit", (e) => { e.preventDefault(); send(); });
  bootAttachments();
  bootFileMenu();
  $("input").addEventListener("input", () => { autosize(); syncSend(); });
  $("input").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); send(); }
  });
  document.addEventListener("keydown", (e) => {
    if ((e.metaKey || e.ctrlKey) && !e.shiftKey && e.key.toLowerCase() === "k") { e.preventDefault(); openPalette(); return; }
    // Escape stops the run only when nothing else used it: a menu, dialog or popup that closes on Escape
    // marks the event handled (stress run 5 was cancelled by an Escape meant for the file menu).
    if (e.key === "Escape" && state.running && !e.defaultPrevented && !document.querySelector("dialog[open]")) { e.preventDefault(); stop(); }
  });
  bootPreview();
  $("new-btn").addEventListener("click", () => goHome());
  $("inbox-btn").addEventListener("click", () => { showPanel(state.panel === "inbox" ? null : "inbox"); $("sidebar").classList.remove("open"); });
  $("settings-btn").addEventListener("click", () => { showPanel(state.panel === "settings" ? null : "settings"); $("sidebar").classList.remove("open"); });
  $("end-btn").addEventListener("click", endSession);
  $("n-cancel").addEventListener("click", () => $("new-dialog").close());
  $("new-form").addEventListener("submit", createSession);
  $("toggle-sidebar").addEventListener("click", () => {
    const open = $("sidebar").classList.toggle("open");
    $("toggle-sidebar").setAttribute("aria-expanded", String(open));
  });
  bootLoops();
  listen();
  setInterval(() => { if (performance.now() - pulse.drawn > 60000) renderSidebar(); }, 20000);
}

boot();
