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

const KIND_ICON = {
  write: '<svg viewBox="0 0 16 16" width="13" height="13" aria-hidden="true"><path d="M3 13l1-3 7-7 2 2-7 7-3 1z" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round"/></svg>',
  build: '<svg viewBox="0 0 16 16" width="13" height="13" aria-hidden="true"><path d="M5.5 4L2 8l3.5 4M10.5 4L14 8l-3.5 4" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/></svg>',
  research: '<svg viewBox="0 0 16 16" width="13" height="13" aria-hidden="true"><circle cx="7" cy="7" r="4.2" fill="none" stroke="currentColor" stroke-width="1.5"/><path d="M10.2 10.2L14 14" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/></svg>',
};
const KIND_LABEL = { write: "Write: documents, decks, emails", build: "Build: apps and code", research: "Research: reading and briefs" };
function kindIcon(kind) {
  const k = el("span", "kind-ic " + (kind || "none"));
  k.innerHTML = KIND_ICON[kind] || "";
  k.title = KIND_LABEL[kind] || "Kind not set yet";
  k.setAttribute("role", "img"); k.setAttribute("aria-label", k.title);
  return k;
}
const rel = (iso) => {
  const s = Math.max(0, (Date.now() - Date.parse(iso)) / 1000);
  return isNaN(s) ? "" : s < 60 ? "now" : s < 3600 ? `${Math.floor(s / 60)}m` : s < 86400 ? `${Math.floor(s / 3600)}h` : `${Math.floor(s / 86400)}d`;
};
const byNewest = (a, b) => (b.created || "").localeCompare(a.created || "");

function sessionRow(s) {
  const b = el("button", "session-row");
  b.type = "button";
  b.title = displayTitle(s) + " (" + tildify(s.dir) + ")";
  if (state.current && state.current.id === s.id) b.setAttribute("aria-current", "true");
  const st = sessionStatus(s);
  const dot = el("span", "dot " + st);
  dot.setAttribute("role", "img");
  dot.setAttribute("aria-label", STATUS_LABEL[st]);
  dot.title = STATUS_LABEL[st];
  b.append(dot, el("span", "t", displayTitle(s)), kindIcon(s.kind), el("span", "when", rel(s.created)));
  b.addEventListener("click", () => { openSession(s.id); $("sidebar").classList.remove("open"); });
  return b;
}

function renderSidebar() {
  const list = $("session-list");
  list.replaceChildren();
  const q = ($("search").value || "").trim().toLowerCase();
  const match = (s) => !q || (displayTitle(s) + " " + s.dir).toLowerCase().includes(q);
  const groups = new Map(), ended = [], earlier = [];
  const weekAgo = Date.now() - 7 * 86400e3;
  for (const s of [...state.sessions].sort(byNewest)) {
    if (!match(s)) continue;
    if (s.status === "ended") { ended.push(s); continue; }
    if (sessionStatus(s) !== "running" && Date.parse(s.created) < weekAgo) { earlier.push(s); continue; }
    if (!groups.has(s.dir)) groups.set(s.dir, []);
    groups.get(s.dir).push(s);
  }
  if (!groups.size && !earlier.length && !ended.length) {
    list.append(el("p", "side-empty", q ? `Nothing matches "${q}".` : "No sessions yet. Start one from the home screen, it only takes a sentence."));
    return;
  }
  for (const [dir, items] of groups) {
    const g = el("div", "group");
    const name = el("div", "group-name", basename(dir));
    name.title = tildify(dir);
    g.append(name, ...items.map(sessionRow));
    list.append(g);
  }
  const fold = (label, items, key) => {
    if (!items.length) return;
    const g = el("details", "group ended-group");
    g.open = !!q || list.dataset[key] === "1";
    g.addEventListener("toggle", () => { if (!q) list.dataset[key] = g.open ? "1" : "0"; });
    g.append(el("summary", "", `${label} (${items.length})`), ...items.map(sessionRow));
    list.append(g);
  };
  fold("Earlier", earlier, "earlierOpen");
  fold("Ended", ended, "endedOpen");
}

// ---- toasts -----------------------------------------------------------------
function toast(text, kind = "") {
  const t = el("div", "toast " + kind, text);
  $("toasts").append(t);
  setTimeout(() => { t.classList.add("out"); setTimeout(() => t.remove(), 200); }, 3000);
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
const home = { kind: "" };
const TILES = [
  ["Deck", "write", '<rect x="3" y="4" width="18" height="12" rx="1.5"/><path d="M12 16v4M8 20h8"/>',
    "Make a 10-slide deck on [topic] for [audience]. Keep one idea per slide, short headlines, and speaker notes."],
  ["Word doc", "write", '<path d="M6 3h8l4 4v14H6z"/><path d="M14 3v4h4M9 12h6M9 16h6"/>',
    "Write a Word document on [topic]: a short summary up top, clear headings, and a one-page length."],
  ["Email reply", "write", '<rect x="3" y="5" width="18" height="14" rx="1.5"/><path d="M3 7l9 6 9-6"/>',
    "Draft a reply to the email in [file]: thank them, answer [point], and keep it short and warm."],
  ["Study page", "write", '<path d="M3 6c3-1.5 6-1.5 9 0v13c-3-1.5-6-1.5-9 0zM12 6c3-1.5 6-1.5 9 0v13c-3-1.5-6-1.5-9 0z"/>',
    "Make a one-page study page on [topic] for an 11-year-old, with simple examples and a five-question quiz at the end."],
  ["Web app", "build", '<rect x="3" y="4" width="18" height="16" rx="1.5"/><path d="M3 8h18M9 13l-2 2 2 2M15 13l2 2-2 2"/>',
    "Build a small single-file web app that [does what]. Save data in the browser and keep the design calm."],
  ["Mac app", "build", '<rect x="3" y="4" width="18" height="12" rx="1.5"/><path d="M9 20h6M12 16v4"/><circle cx="12" cy="10" r="2"/>',
    "Build a small native Mac app in SwiftUI that [does what]. Include a README with how to build and run it."],
  ["Research brief", "research", '<circle cx="11" cy="11" r="6"/><path d="M20 20l-4.5-4.5"/>',
    "Research [question] and write a two-page brief: what we know, what is uncertain, and sources for each claim."],
];
function greeting() {
  const h = new Date().getHours();
  return h < 5 ? "Working late" : h < 12 ? "Good morning" : h < 17 ? "Good afternoon" : "Good evening";
}
function setHomeKind(k) {
  home.kind = k;
  document.querySelectorAll("#h-kinds [data-kind]").forEach((b) => {
    const on = b.dataset.kind === k;
    b.setAttribute("aria-checked", String(on)); b.tabIndex = on ? 0 : -1;
  });
}
function syncHome() {
  const on = !state.current && !state.panel;
  $("home").hidden = !on;
  document.querySelector(".main").classList.toggle("at-home", on);
  if (on) renderHome();
}
function renderHome() {
  $("greeting").textContent = greeting();
  const n = state.pending.size;
  $("home-approvals").hidden = !n;
  $("home-approvals").textContent = `${n} approval${n === 1 ? "" : "s"} waiting for you. Review`;
  const recent = [...state.sessions].sort(byNewest);
  const dirs = [...new Set(recent.map((s) => s.dir))].slice(0, 12);
  $("h-dirs").replaceChildren(...dirs.map((d) => { const o = el("option"); o.value = d; o.label = tildify(d); return o; }));
  if (!$("h-dir").value && dirs[0]) $("h-dir").value = dirs[0];
  syncDirLabel();
  const box = $("recent"); box.replaceChildren();
  $("continue-h").hidden = !recent.length;
  for (const s of recent.slice(0, 6)) {
    const c = el("button", "recent-card"); c.type = "button";
    const st = sessionStatus(s);
    const top = el("div", "rc-top"); const dot = el("span", "dot " + st);
    dot.setAttribute("aria-hidden", "true");
    top.append(dot, el("span", "rc-st", STATUS_LABEL[st]), el("span", "rc-when", rel(s.created) + (rel(s.created) === "now" ? "" : " ago")));
    c.append(top, el("div", "rc-title", displayTitle(s)), el("div", "rc-dir", midTrunc(tildify(s.dir), 40)));
    c.setAttribute("aria-label", `${displayTitle(s)}, ${STATUS_LABEL[st]}, ${tildify(s.dir)}`);
    c.addEventListener("click", () => openSession(s.id));
    box.append(c);
  }
}
function renderHomeChips() {
  const box = $("h-chips"); box.replaceChildren(); box.hidden = !att.pending.length;
  for (const f of att.pending) {
    const c = el("span", "chip");
    c.append(el("span", "chip-ic", fileIcon(f.name)), el("span", "chip-name", midTrunc(f.name || "pasted.png", 28)), el("span", "chip-meta muted", fmtSize(f.size)));
    const x = el("button", "chip-x", "×"); x.type = "button"; x.setAttribute("aria-label", "Remove " + f.name);
    x.addEventListener("click", () => { att.pending = att.pending.filter((y) => y !== f); renderHomeChips(); });
    c.append(x); box.append(c);
  }
}
function bootHome() {
  const tiles = $("tiles");
  for (const [name, kind, path, prompt] of TILES) {
    const b = el("button", "tile"); b.type = "button";
    b.innerHTML = `<svg viewBox="0 0 24 24" width="20" height="20" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">${path}</svg>`;
    b.append(el("span", "", name));
    b.setAttribute("aria-label", `Start from template: ${name}`);
    b.addEventListener("click", () => {
      const t = $("h-input"); t.value = prompt; setHomeKind(kind); t.focus();
      const at = prompt.indexOf("["); if (at >= 0) t.setSelectionRange(at, prompt.indexOf("]", at) + 1);
    });
    tiles.append(b);
  }
  const kinds = [...document.querySelectorAll("#h-kinds [data-kind]")];
  kinds.forEach((b, i) => {
    b.addEventListener("click", () => setHomeKind(b.dataset.kind));
    b.addEventListener("keydown", (e) => {
      const d = e.key === "ArrowRight" || e.key === "ArrowDown" ? 1 : e.key === "ArrowLeft" || e.key === "ArrowUp" ? -1 : 0;
      if (!d) return; e.preventDefault();
      const n = kinds[(i + d + kinds.length) % kinds.length]; setHomeKind(n.dataset.kind); n.focus();
    });
  });
  setHomeKind("");
  $("h-attach").addEventListener("click", () => $("file-input").click());
  $("h-input").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) { e.preventDefault(); startFromHome(); }
  });
  $("h-input").addEventListener("paste", (e) => { const f = [...(e.clipboardData?.files || [])]; if (f.length) { e.preventDefault(); addFiles(f); } });
  $("home-form").addEventListener("submit", (e) => { e.preventDefault(); startFromHome(); });
  $("home-approvals").addEventListener("click", () => showPanel("inbox"));
  bootFolder();
}
async function startFromHome() {
  const text = $("h-input").value.trim();
  let dir = $("h-dir").value.trim();
  const err = $("h-error"); err.hidden = true;
  if (!dir) { err.textContent = "Pick a folder to work in."; err.hidden = false; ($("h-dir").hidden ? $("h-dir-btn") : $("h-dir")).focus(); return; }
  if (!text && !att.pending.length) { err.textContent = "Say what you would like to make."; err.hidden = false; $("h-input").focus(); return; }
  if (dir.startsWith("~") && state.home) dir = state.home.replace(/\/+$/, "") + dir.slice(1);
  if (loopOn("h")) {
    if (!text) { err.textContent = "Say what the loop should improve."; err.hidden = false; $("h-input").focus(); return; }
    $("h-start").disabled = true;
    try { await startLoop(dir, text, "h"); $("h-input").value = ""; setLoop("h", false); }
    catch (e) { err.textContent = `Could not start the loop: ${e.message || e}`; err.hidden = false; }
    finally { $("h-start").disabled = false; }
    return;
  }
  const words = text.replace(/\s+/g, " ").split(" ");
  const title = words.slice(0, 7).join(" ").replace(/[.,:;]$/, "") + (words.length > 7 ? "…" : "");
  $("h-start").disabled = true;
  try {
    const kind = home.kind;
    const s = await api("POST", "/sessions", { dir, kind: kind || undefined, title: title || "Untitled", request: kind ? undefined : text });
    $("h-input").value = "";
    await refresh();
    await openSession(s.id);
    const queued = att.pending.splice(0); renderHomeChips();
    if (queued.length) await addFiles(queued);
    $("input").value = text; await send();
  } catch (e) {
    err.textContent = `Could not start: ${e.message || e}`; err.hidden = false; toast("Could not start the session", "error");
  } finally { $("h-start").disabled = false; }
}
function goHome() {
  if (state.ws) { state.ws.onclose = null; state.ws.close(); state.ws = null; }
  state.current = null; state.running = false;
  pvReset(); setPreviewOpen(false, false); setPlan(null); setGauge(0);
  $("reconnect").hidden = true;
  showPanel(null); renderHeader(); renderSidebar();
  $("sidebar").classList.remove("open");
  $("h-input").focus();
}
window.lumaNewSession = goHome;

// ---- home folder field ------------------------------------------------------
function syncDirLabel() {
  const v = $("h-dir").value.trim(), lab = $("h-dir-label"), b = $("h-dir-btn");
  lab.textContent = v ? midTrunc(tildify(v), 48) : "Choose a folder";
  b.title = v || "Choose a folder";
  b.setAttribute("aria-label", v ? `Folder: ${tildify(v)}. Change folder` : "Choose a folder");
}
function folderMenu(open) {
  const m = $("h-dir-menu"), b = $("h-dir-btn");
  if (!open) { m.hidden = true; b.setAttribute("aria-expanded", "false"); return; }
  const dirs = [...new Set([...state.sessions].sort(byNewest).map((s) => s.dir))].slice(0, 8);
  const item = (label, title, fn, cls = "") => {
    const x = el("button", "h-dir-item " + cls, label); x.type = "button"; x.setAttribute("role", "menuitem"); x.tabIndex = -1;
    if (title) x.title = title;
    x.addEventListener("click", () => { folderMenu(false); fn(); });
    return x;
  };
  m.replaceChildren(...dirs.map((d) => item(tildify(d), d, () => { $("h-dir").value = d; syncDirLabel(); b.focus(); })),
    item("Type a path...", "", editFolder, "type"));
  m.hidden = false; b.setAttribute("aria-expanded", "true");
  m.querySelector(".h-dir-item").focus();
}
function editFolder() {
  const i = $("h-dir"); $("h-dir-btn").hidden = true; i.hidden = false;
  if (i.value) i.value = tildify(i.value);
  i.focus(); i.select();
}
function doneFolder(keep) {
  const i = $("h-dir");
  if (!keep) i.value = i.dataset.prev || "";
  if (!i.value.trim()) return;  // stay editable until there is a path
  i.hidden = true; $("h-dir-btn").hidden = false; syncDirLabel();
}
function bootFolder() {
  const b = $("h-dir-btn"), m = $("h-dir-menu"), i = $("h-dir");
  b.addEventListener("click", () => folderMenu(m.hidden));
  b.addEventListener("keydown", (e) => { if (e.key === "ArrowDown") { e.preventDefault(); folderMenu(true); } });
  m.addEventListener("keydown", (e) => {
    const items = [...m.querySelectorAll(".h-dir-item")], at = items.indexOf(document.activeElement);
    if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); items[(at + (e.key === "ArrowDown" ? 1 : -1) + items.length) % items.length].focus(); }
    else if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); folderMenu(false); b.focus(); }
    else if (e.key === "Tab") folderMenu(false);
  });
  document.addEventListener("click", (e) => { if (!m.hidden && !e.target.closest(".h-folder")) folderMenu(false); });
  i.addEventListener("focus", () => { i.dataset.prev = i.value; });
  i.addEventListener("keydown", (e) => {
    if (e.key === "Enter") { e.preventDefault(); doneFolder(true); $("h-dir-btn").focus(); }
    else if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); doneFolder(false); }
  });
  i.addEventListener("blur", () => doneFolder(true));
}

// ---- overnight loops --------------------------------------------------------
state.loops = []; state.loopId = null; state.loop = null; state.pvBases = {};
const LOOP_LIVE = new Set(["setup", "running", "paused"]);
const LOOP_LABEL = { setup: "Setting up", running: "Running", paused: "Paused", done: "Done", stopped: "Stopped", failed: "Failed" };
const LOOP_DOT = { setup: "running", running: "running", paused: "approval", done: "idle", stopped: "ended", failed: "error" };
const loopOn = (p) => $(p + "-loop")?.getAttribute("aria-pressed") === "true";
function setLoop(p, on) {
  $(p + "-loop").setAttribute("aria-pressed", String(on));
  $(p + "-loop").classList.toggle("on", on);
  $(p + "-loopf").hidden = !on;
  if (p === "h") $("h-start").innerHTML = (on ? "Start loop" : "Start") + " <kbd>&#8984;&#9166;</kbd>";
  else setRunning(state.running);
}
function fmtLeft(l) {
  if (!LOOP_LIVE.has(l.status)) return LOOP_LABEL[l.status] || l.status;
  const s = Math.max(0, (l.deadline || 0) - Date.now() / 1000);
  return s < 60 ? "under a minute left" : s < 3600 ? `${Math.round(s / 60)}m left` : `${Math.floor(s / 3600)}h ${Math.round((s % 3600) / 60)}m left`;
}
function loopCounts(l) { const c = l.counts || {}; return `${c.kept || 0} kept · ${c.reverted || 0} reverted`; }
function loopDot(status) {
  const d = el("span", "dot " + (LOOP_DOT[status] || "idle"));
  d.setAttribute("role", "img"); d.setAttribute("aria-label", LOOP_LABEL[status] || status); d.title = LOOP_LABEL[status] || status;
  return d;
}
async function refreshLoops() {
  try { state.loops = await api("GET", "/loops"); } catch { return; }
  renderLoops();
}
function renderLoops() {
  const nav = $("loop-list"); nav.hidden = !state.loops.length;
  const rows = [...state.loops].sort((a, b) => (b.started || 0) - (a.started || 0)).map((l) => {
    const b = el("button", "session-row loop-row"); b.type = "button";
    if (state.panel === "loop" && state.loopId === l.id) b.setAttribute("aria-current", "true");
    const txt = el("span", "lr-text");
    txt.append(el("span", "t", short(l.goal, 60)), el("span", "lr-meta", `${loopCounts(l)} · ${fmtLeft(l)}`));
    b.append(loopDot(l.status), txt);
    b.title = l.goal + " (" + tildify(l.dir) + ")";
    b.setAttribute("aria-label", `Loop: ${short(l.goal, 80)}, ${LOOP_LABEL[l.status] || l.status}, ${loopCounts(l)}, ${fmtLeft(l)}`);
    b.addEventListener("click", () => { openLoop(l.id); $("sidebar").classList.remove("open"); });
    return b;
  });
  nav.replaceChildren(el("div", "group-name", "Loops"), ...rows);
}
async function startLoop(dir, goal, p) {
  const hours = Number($(p + "-hours").value);
  if (!(hours >= 0.5 && hours <= 12)) { $(p + "-hours").focus(); throw new Error("hours must be between 0.5 and 12"); }
  const check = $(p + "-check").value.trim(), body = { dir, goal, hours };
  if (check) { if (!/\s/.test(check) && /\.\w+$/.test(check)) body.main = check; else body.check = check; }
  const r = await api("POST", "/loops", body);
  toast("Loop started");
  await refreshLoops();
  openLoop(r.id);
}
function openLoop(id) {
  if (state.ws) { state.ws.onclose = null; state.ws.close(); state.ws = null; }
  state.current = null; state.running = false;
  pvReset(); setPreviewOpen(false, false); setPlan(null); setGauge(0);
  $("reconnect").hidden = true;
  state.loopId = id; state.loop = null;
  showPanel("loop"); renderHeader(); renderSidebar();
}
const outcomeKey = (o) => String(o || "").startsWith("stopped") ? "stopped" : String(o || "");
function outcomeStrip(journal) {
  const NS = "http://www.w3.org/2000/svg", w = 10, gap = 3, h = 22;
  const svg = document.createElementNS(NS, "svg");
  svg.setAttribute("class", "ld-strip"); svg.setAttribute("height", h);
  svg.setAttribute("width", Math.max(w, journal.length * (w + gap)));
  svg.setAttribute("role", "img");
  svg.setAttribute("aria-label", "Iteration outcomes, oldest first: " + (journal.map((j) => outcomeKey(j.outcome)).join(", ") || "none yet"));
  journal.forEach((j, i) => {
    const r = document.createElementNS(NS, "rect"), k = outcomeKey(j.outcome);
    r.setAttribute("x", i * (w + gap)); r.setAttribute("y", k === "kept" ? 0 : 6); r.setAttribute("width", w);
    r.setAttribute("height", k === "kept" ? h : h - 6); r.setAttribute("rx", 2); r.setAttribute("class", "o-" + k);
    const t = document.createElementNS(NS, "title"); t.textContent = `#${j.n ?? i + 1} ${k}: ${short(j.item, 80)}`;
    r.append(t); svg.append(r);
  });
  return svg;
}
async function loopShot(d) {
  // min: loops have no session, so screenshots show only when a session of the same project exposes preview_base.
  if (!d.screenshot) return null;
  const s = [...state.sessions].sort(byNewest).find((x) => x.dir === d.dir);
  if (!s) return null;
  if (!(s.id in state.pvBases)) { try { state.pvBases[s.id] = (await api("GET", `/sessions/${s.id}`)).preview_base || ""; } catch { state.pvBases[s.id] = ""; } }
  const base = state.pvBases[s.id], root = d.dir.replace(/\/+$/, "") + "/";
  let rp = d.screenshot.startsWith(root) ? d.screenshot.slice(root.length) : d.screenshot;
  if (!base || rp.startsWith("/")) return null;
  const img = el("img", "ld-shot"); img.alt = "Latest screenshot of the app"; img.loading = "lazy";
  img.src = base + rp.split("/").map(encodeURIComponent).join("/") + "?v=" + (d.iteration || 0);
  return img;
}
async function renderLoop() {
  const id = state.loopId; if (!id) return;
  let d;
  try { d = await api("GET", `/loops/${id}`); }
  catch (e) { $("panel").replaceChildren(el("p", "error-text", `Could not load the loop: ${e.message || e}`)); return; }
  if (state.panel !== "loop" || state.loopId !== id) return;
  state.loop = d;
  const live = LOOP_LIVE.has(d.status), c = d.counts || {}, journal = d.journal || [];
  const wrap = el("div", "loop-dash");
  const head = el("div", "ld-head");
  head.append(el("h2", "ld-title", d.goal || "Loop"), el("span", "st-chip st-" + d.status, LOOP_LABEL[d.status] || d.status));
  const acts = el("div", "ld-acts");
  if (live) {
    const stopB = el("button", "btn danger", "Stop loop"); stopB.type = "button";
    stopB.addEventListener("click", async () => {
      if (!confirm("Stop this loop? Kept changes stay; the current attempt is discarded.")) return;
      stopB.disabled = true;
      try { await api("POST", `/loops/${id}/stop`); toast("Stopping the loop"); } catch (e) { toast(`Could not stop: ${e.message || e}`, "error"); }
      renderLoop(); refreshLoops();
    });
    acts.append(stopB);
  } else {
    const s = [...state.sessions].sort(byNewest).find((x) => x.dir === d.dir);
    if (s) {
      const ob = el("button", "btn", "Open folder"); ob.type = "button";
      ob.addEventListener("click", () => api("POST", `/sessions/${s.id}/open`, { path: d.dir, reveal: false }).catch((e) => toast(`Could not open: ${e.message || e}`, "error")));
      acts.append(ob);
    }
  }
  head.append(acts);
  const started = (d.started || 0) * 1000;
  const sub = el("div", "ld-sub muted", `${tildify(d.dir)} · started ${started ? new Date(started).toLocaleString([], { weekday: "short", hour: "2-digit", minute: "2-digit" }) : "?"}`);
  const total = Math.max(1, (d.deadline || 0) - (d.started || 0));
  const used = Math.min(1, Math.max(0, (Date.now() / 1000 - (d.started || 0)) / total));
  const prog = el("div", "ld-prog"); prog.setAttribute("role", "progressbar");
  prog.setAttribute("aria-label", "Time used"); prog.setAttribute("aria-valuemin", "0"); prog.setAttribute("aria-valuemax", "100");
  prog.setAttribute("aria-valuenow", String(Math.round(used * 100)));
  const fill = el("div", "ld-fill"); fill.style.width = (used * 100).toFixed(1) + "%"; prog.append(fill);
  const ptext = el("div", "ld-ptext muted", `${Math.round(used * 100)}% of ${d.hours}h · ${fmtLeft(d)}`);
  const ctr = el("div", "ld-counters");
  for (const [k, v] of [["Iterations", d.iteration || 0], ["Kept", c.kept || 0], ["Reverted", c.reverted || 0], ["Failed", c.failed || 0], ["Parked", c.parked || 0]]) {
    const x = el("div", "ld-ctr c-" + k.toLowerCase()); x.append(el("strong", "", String(v)), el("span", "", k)); ctr.append(x);
  }
  wrap.append(head, sub, prog, ptext, ctr);
  if (journal.length) { const sw = el("div", "ld-stripwrap"); sw.append(outcomeStrip(journal)); wrap.append(sw); }
  if (live) {
    const bl = d.backlog || [], cur = bl.find((b) => b.status === "active" || b.status === "working") || bl.find((b) => b.status === "open");
    const cp = el("p", "ld-current");
    cp.append(el("span", "muted", d.status === "setup" ? "Setting up: " : "Working on: "), document.createTextNode(cur ? cur.text : "planning the next step"));
    wrap.append(cp);
  }
  const shot = await loopShot(d);
  if (shot) wrap.append(shot);
  if (d.report) { wrap.append(el("h3", "", "Morning report")); const r = el("div", "ld-report msg assistant"); renderMarkdown(r, d.report); wrap.append(r); }
  wrap.append(el("h3", "", "Journal"));
  if (!journal.length) wrap.append(el("p", "muted", live ? "No iterations yet. The first one is under way." : "No iterations were recorded."));
  else {
    const ul = el("ol", "ld-journal"); ul.reversed = true;
    for (const j of [...journal].reverse()) {
      const k = outcomeKey(j.outcome), li = el("li", "ld-j");
      const top = el("div", "ld-jtop");
      top.append(el("span", "ld-n muted", "#" + (j.n ?? "")), el("span", "ld-item", j.item || ""), el("span", "st-chip o-" + k, k || "?"));
      const meta = el("div", "ld-jmeta muted", [j.seconds != null ? `${Math.round(j.seconds)}s` : "", j.calls != null ? `${j.calls} call${j.calls === 1 ? "" : "s"}` : ""].filter(Boolean).join(" · "));
      li.append(top); if (j.reason) li.append(el("div", "ld-reason", short(j.reason, 400))); li.append(meta);
      ul.append(li);
    }
    wrap.append(ul);
  }
  if (state.panel !== "loop" || state.loopId !== id) return;
  const p = $("panel"), y = p.scrollTop; p.replaceChildren(wrap); p.scrollTop = y;
  $("s-title").textContent = "Loop"; $("s-dir").textContent = tildify(d.dir);
}
function bootLoops() {
  for (const p of ["h", "c"]) {
    $(p + "-loop").addEventListener("click", () => setLoop(p, !loopOn(p)));
    $(p + "-loopf").querySelectorAll("[data-hours]").forEach((b) => b.addEventListener("click", () => { $(p + "-hours").value = b.dataset.hours; }));
  }
  setInterval(() => {
    if (state.panel === "loop" && !document.hidden && (!state.loop || LOOP_LIVE.has(state.loop.status))) renderLoop();
  }, 10000);
}

// ---- command palette --------------------------------------------------------
const pal = { items: [], sel: 0 };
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
    { label: "New session", hint: "Home", run: goHome },
    { label: "Start a loop", hint: "Overnight", run: () => { goHome(); setLoop("h", true); $("h-input").focus(); } },
    { label: "Open approvals", hint: "Inbox", run: () => showPanel("inbox") },
    { label: "Open settings", hint: "Settings", run: () => showPanel("settings") },
    { label: "Toggle preview", hint: "Pane", run: () => setPreviewOpen($("preview").hidden) },
    { label: "Toggle theme", hint: isDark() ? "To light" : "To dark", run: () => setTheme(isDark() ? "light" : "dark") },
  ];
}
function renderPalette() {
  const q = $("pal-input").value.trim().toLowerCase();
  const loops = [...state.loops].sort((a, b) => (b.started || 0) - (a.started || 0)).map((l) => ({
    label: "Loop: " + short(l.goal, 70), hint: (LOOP_LABEL[l.status] || l.status) + " · " + loopCounts(l), run: () => openLoop(l.id) }));
  const all = [...palActions(), ...loops, ...[...state.sessions].sort(byNewest).map((s) => ({
    label: displayTitle(s), hint: basename(s.dir) + " · " + rel(s.created), kind: s.kind, session: true, run: () => openSession(s.id) }))];
  pal.items = all.map((it) => [fuzzy(q, it.label + " " + it.hint), it]).filter(([sc]) => sc > 0)
    .sort((a, b) => (q ? b[0] - a[0] : 0)).map(([, it]) => it).slice(0, 40);
  pal.sel = Math.min(pal.sel, Math.max(0, pal.items.length - 1));
  const ul = $("pal-list"); ul.replaceChildren();
  if (!pal.items.length) { ul.append(el("li", "pal-none", "Nothing matches.")); return; }
  pal.items.forEach((it, i) => {
    const li = el("li", "pal-item"); li.id = "pal-" + i; li.setAttribute("role", "option");
    li.setAttribute("aria-selected", String(i === pal.sel));
    li.append(it.session ? kindIcon(it.kind) : el("span", "pal-act", "›"), el("span", "pal-label", it.label), el("span", "pal-hint", it.hint));
    li.addEventListener("mousedown", (e) => { e.preventDefault(); pal.sel = i; runPalette(); });
    ul.append(li);
  });
  $("pal-input").setAttribute("aria-activedescendant", "pal-" + pal.sel);
  $("pal-" + pal.sel)?.scrollIntoView({ block: "nearest" });
}
function openPalette() {
  const d = $("palette"); if (d.open) { d.close(); return; }
  $("pal-input").value = ""; pal.sel = 0; renderPalette(); d.showModal(); $("pal-input").focus();
}
function runPalette() { const it = pal.items[pal.sel]; $("palette").close(); if (it) it.run(); }
function bootPalette() {
  $("pal-input").addEventListener("input", () => { pal.sel = 0; renderPalette(); });
  $("pal-input").addEventListener("keydown", (e) => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); const n = pal.items.length || 1; pal.sel = (pal.sel + (e.key === "ArrowDown" ? 1 : -1) + n) % n; renderPalette(); }
    else if (e.key === "Enter") { e.preventDefault(); runPalette(); }
  });
  $("palette").addEventListener("click", (e) => { if (e.target === $("palette")) $("palette").close(); });
}

// ---- composer placeholder and meta ------------------------------------------
function syncComposer() {
  const s = state.current;
  if (!s) return;
  const deck = pv.items.some((x) => /\.pptx$/i.test(x.path || x));
  const doc = pv.items.some((x) => /\.docx$/i.test(x.path || x));
  $("input").placeholder = s.kind === "write" && deck ? "Ask for changes to the deck..." : s.kind === "write" && doc ? "Ask for changes to the document..."
    : s.kind === "build" ? "Ask for a change or a fix..." : s.kind === "research" ? "Ask a follow-up question..." : "Reply to LumaCode...";
  $("c-kind").textContent = s.kind ? s.kind.charAt(0).toUpperCase() + s.kind.slice(1) : "Kind not set";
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
    refreshLoops();
    if (!state.current && !state.panel) renderHome();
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
  if (!tokens) { $("c-gauge").textContent = ""; return; }
  const pct = Math.min(100, (tokens / CONTEXT_MAX) * 100);
  const f = $("gauge-fill");
  f.style.width = pct + "%";
  f.className = "gauge-fill" + (pct > 85 ? " full" : pct > 60 ? " warn" : "");
  $("gauge-text").textContent = `${fmtNum(tokens)} / ${fmtNum(CONTEXT_MAX)}`;
  $("c-gauge").textContent = `${pct.toFixed(0)}% of context used`;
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
  if (!state.current) { att.pending.push(...files); renderHomeChips(); toast(`${files.length} file${files.length === 1 ? "" : "s"} will attach when you start`); return; }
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
    copy.textContent = "Copied"; toast("Copied");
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
  syncHome();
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
  if (state.current.status === "error" && state.current.error) notice(`This session stopped: ${state.current.error}.`, "error");
  state.live = true;
  setRunning(state.current.status === "busy");
  transcript().scrollTop = transcript().scrollHeight;
  connect(id);
  syncComposer();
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
  b.textContent = on ? "Stop" : loopOn("c") ? "Start loop" : "Send";
  b.setAttribute("aria-label", on ? "Stop the current turn (Esc)" : "Send message");
  b.classList.toggle("danger", on);
  b.classList.toggle("primary", !on);
}

function autosize() {
  const t = $("input");
  t.style.height = "auto";
  t.style.height = Math.min(t.scrollHeight, Math.round(window.innerHeight * 0.4)) + "px";
}

async function send() {
  if (!state.current) return;
  if (state.running) { await stop(); return; }
  if (uploading()) return;
  const text = $("input").value.trim();
  if (loopOn("c")) {
    if (!text) { toast("Say what the loop should improve", "error"); $("input").focus(); return; }
    try { await startLoop(state.current.dir, text, "c"); $("input").value = ""; autosize(); setLoop("c", false); }
    catch (e) { toast(`Could not start the loop: ${e.message || e}`, "error"); }
    return;
  }
  const attachments = att.items.filter((i) => i.state === "ok").map((i) => i.path);
  if (!text && !attachments.length) return;
  $("input").value = "";
  att.items = []; renderChips();
  autosize();
  setRunning(true);
  try { await api("POST", `/sessions/${state.current.id}/prompt`, attachments.length ? { text, attachments } : { text }); }
  catch (e) { notice(`Could not send: ${e.message}`, "error"); toast("Could not send", "error"); setRunning(false); }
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
  syncHome();
  if (name === "inbox") renderInbox();
  if (name === "settings") renderSettings();
  if (name === "loop") renderLoop(); else state.loopId = name ? null : state.loopId;
  renderLoops();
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
      try { const r = await api("POST", `/skills/${encodeURIComponent(sk.name)}/kinds`, { kinds: want }); sk.kinds = r.kinds; toast("Saved"); }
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
  applyTheme();
  $("app").hidden = false;
  bootHome(); bootPalette(); syncHome();
  $("search").addEventListener("input", renderSidebar);
  $("search").addEventListener("keydown", (e) => { if (e.key === "Escape") { e.stopPropagation(); $("search").value = ""; renderSidebar(); } });
  $("composer").addEventListener("submit", (e) => { e.preventDefault(); send(); });
  bootAttachments();
  $("input").addEventListener("input", autosize);
  $("input").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); send(); }
  });
  document.addEventListener("keydown", (e) => {
    if ((e.metaKey || e.ctrlKey) && !e.shiftKey && e.key.toLowerCase() === "k") { e.preventDefault(); openPalette(); return; }
    if (e.key === "Escape" && state.running && !$("new-dialog").open && !$("palette").open) { e.preventDefault(); stop(); }
  });
  bootPreview();
  $("new-btn").addEventListener("click", goHome);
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
  refresh();
  setInterval(refresh, 4000);
}

boot();
