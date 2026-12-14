"use strict";
// Finished text as a card with a Copy button, and copying that keeps the formatting. Loaded before app.js, whose helpers it uses.

// ---- copying ----------------------------------------------------------------
// Inline styles only. The text says it's black: left out, WebKit writes in the page's own colour, and a Mac in dark
// mode then pastes white text into a white email.
const INK = "color:#000;";
const PASTE_CSS = {
  P: "margin:0 0 12px", UL: "margin:0 0 12px;padding-left:24px", OL: "margin:0 0 12px;padding-left:24px", LI: "margin:0 0 4px",
  H1: "font-size:18px;font-weight:bold;margin:16px 0 6px", H2: "font-size:16px;font-weight:bold;margin:16px 0 6px",
  H3: "font-size:14px;font-weight:bold;margin:16px 0 6px", H4: "font-size:14px;font-weight:bold;margin:16px 0 6px",
  TABLE: "border-collapse:collapse;margin:0 0 12px", TH: "border:1px solid #999;padding:6px 10px;text-align:left;vertical-align:top",
  TD: "border:1px solid #999;padding:6px 10px;text-align:left;vertical-align:top",
  BLOCKQUOTE: "margin:0 0 12px;padding-left:12px;border-left:3px solid #999",
  PRE: "margin:0 0 12px;white-space:pre-wrap;font-family:Menlo,Consolas,monospace", CODE: "font-family:Menlo,Consolas,monospace",
};
const MAIL_FONT = "font-family:Calibri,Arial,sans-serif;", MAIL_SIZE = "font-size:11pt;";
function pasteHtml(node, format = "") {
  const c = node.cloneNode(true), mail = format === "email" || format === "letter";
  c.querySelectorAll("button, .msg-acts").forEach((x) => x.remove());
  c.querySelectorAll("span").forEach((x) => x.replaceWith(...x.childNodes));  // file-path marks and code colours are ours
  for (const x of c.querySelectorAll("*")) {
    const keep = x.tagName === "A" ? ["href"] : x.tagName === "OL" ? ["start"] : /^T[HD]$/.test(x.tagName) ? ["colspan", "rowspan", "align"] : x.tagName === "IMG" ? ["src", "alt"] : [];
    for (const a of [...x.attributes]) if (!keep.includes(a.name)) x.removeAttribute(a.name);
    if (x.tagName === "A" && !/^(https?:|mailto:)/i.test(x.getAttribute("href") || "")) { x.replaceWith(...x.childNodes); continue; }
    let css = PASTE_CSS[x.tagName] || "";
    if (mail && /^(P|LI|TD|TH|H[1-4]|BLOCKQUOTE)$/.test(x.tagName)) css = MAIL_FONT + (x.tagName[0] === "H" ? "" : MAIL_SIZE) + css;
    if (x.parentNode === c || /^T[HD]$/.test(x.tagName)) css = INK + css;
    if (css) x.setAttribute("style", css);
  }
  c.normalize();
  return c.innerHTML.trim();
}
// The same text for places that take no formatting: no Markdown marks, lists and tables still readable.
function plainText(node) {
  const inline = (n) => {
    if (n.nodeType === 3) return n.closest?.("pre") || n.parentElement.closest("pre") ? n.nodeValue : n.nodeValue.replace(/\s+/g, " ");
    if (n.nodeType !== 1 || n.tagName === "BUTTON") return "";
    if (n.tagName === "BR") return "\n";
    const t = [...n.childNodes].map(inline).join(""), href = n.tagName === "A" ? n.getAttribute("href") || "" : "";
    return /^https?:/i.test(href) && href.replace(/\/$/, "") !== t.trim().replace(/\/$/, "") ? `${t} (${href})` : t;
  };
  const tidy = (s) => s.replace(/[ \t]*\n[ \t]*/g, "\n").trim();
  const list = (l, pad) => [...l.children].map((li, i) => {
    const own = tidy([...li.childNodes].filter((n) => !/^(UL|OL)$/.test(n.tagName || "")).map(inline).join(""));
    const sub = [...li.children].filter((n) => /^(UL|OL)$/.test(n.tagName)).map((n) => "\n" + list(n, pad + "   ")).join("");
    return pad + (l.tagName === "OL" ? `${(Number(l.getAttribute("start")) || 1) + i}. ` : "• ") + own + sub;
  }).join("\n");
  const blocks = (p) => {
    const out = []; let run = "";
    const flush = () => { if (tidy(run)) out.push(tidy(run)); run = ""; };
    for (const n of p.childNodes) {
      if (!/^(P|UL|OL|H[1-6]|TABLE|BLOCKQUOTE|PRE|HR|DIV|DETAILS)$/.test(n.tagName || "")) { run += inline(n); continue; }
      flush();
      if (/^(UL|OL)$/.test(n.tagName)) out.push(list(n, ""));
      else if (n.tagName === "TABLE") out.push([...n.rows].map((r) => [...r.cells].map((c) => tidy(inline(c)).replace(/\n/g, " ")).join("\t")).join("\n"));
      else if (n.tagName === "PRE") out.push(n.textContent.replace(/\n$/, ""));
      else if (/^(BLOCKQUOTE|DIV|DETAILS)$/.test(n.tagName)) out.push(...blocks(n));
      else if (n.tagName !== "HR" && tidy(inline(n))) out.push(tidy(inline(n)));
    }
    flush();
    return out;
  };
  return blocks(node).join("\n\n");
}
// The "copy" command first: it works inside the Mac app's web view and puts both kinds on the clipboard at once.
async function copyRich(html, text) {
  const sel = getSelection(), old = sel.rangeCount ? sel.getRangeAt(0) : null, focus = document.activeElement;
  const tmp = el("div", "copy-src", "x"); document.body.append(tmp);  // WebKit refuses to copy when nothing is selected
  const set = (e) => { e.preventDefault(); e.stopImmediatePropagation(); e.clipboardData.setData("text/plain", text); if (html) e.clipboardData.setData("text/html", html); };
  let ok = false;
  addEventListener("copy", set, true);
  try { sel.selectAllChildren(tmp); ok = document.execCommand("copy"); } catch { /* the clipboard API is next */ }
  removeEventListener("copy", set, true); tmp.remove();
  sel.removeAllRanges(); if (old) sel.addRange(old);
  focus?.focus?.({ preventScroll: true });
  if (ok) return true;
  try {
    if (html && window.ClipboardItem) await navigator.clipboard.write([new ClipboardItem({ "text/html": new Blob([html], { type: "text/html" }), "text/plain": new Blob([text], { type: "text/plain" }) })]);
    else await navigator.clipboard.writeText(text);
    return true;
  } catch { return false; }
}
const COPY_ICON = '<svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true"><rect x="5.5" y="5.5" width="8" height="8" rx="1.8" fill="none" stroke="currentColor" stroke-width="1.4"/><path d="M10.5 3.2A1.7 1.7 0 009 2.5H4.2A1.7 1.7 0 002.5 4.2V9a1.7 1.7 0 00.7 1.5" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round"/></svg>';
function copyBtn(label, name, cls, get) {
  const b = el("button", cls); b.type = "button"; b.setAttribute("aria-label", name); b.title = name;
  const show = (t) => { b.innerHTML = COPY_ICON; if (label) b.append(el("span", "", t)); };
  show(label);
  b.addEventListener("click", async () => {
    const [html, text] = get();
    if (!(await copyRich(html, text))) { toast("Could not copy", "error"); return; }
    b.classList.add("done"); b.setAttribute("aria-label", "Copied"); show("Copied");
    clearTimeout(b.t); b.t = setTimeout(() => { b.classList.remove("done"); b.setAttribute("aria-label", name); show(label); }, 1500);
  });
  return b;
}

// ---- the card ---------------------------------------------------------------
const DRAFT_NAME = { email: "Email", message: "Message", post: "Post", letter: "Letter", text: "Draft" };
function draftCard(ev) {
  closeBlocks();
  const v = state.view, name = DRAFT_NAME[ev.format] || "Draft", head = ev.subject || ev.title || "";
  const c = el("div", "msg draft-card"); c.dataset.draft = ev.id; c.dataset.head = head; c.setAttribute("role", "group"); c.setAttribute("aria-label", head ? `${name}: ${head}` : name);
  const body = el("div", "dr-body");
  body.innerHTML = DOMPurify.sanitize(marked.parse(ev.text || "", { gfm: true, breaks: true }));
  body.querySelectorAll("a").forEach((a) => { a.target = "_blank"; a.rel = "noopener noreferrer"; });
  const top = el("div", "dr-top");
  top.append(el("span", "dr-kind", name));
  if (ev.title && ev.title !== ev.subject) top.append(el("span", "dr-title", ev.title));
  if (ev.v > 1) top.append(el("span", "muted", `Version ${ev.v}`));
  top.append(el("span", "spacer"), copyBtn("Copy", `Copy the ${name.toLowerCase()} with its formatting`, "btn primary dr-copy", () => [pasteHtml(body, ev.format), plainText(body)]));
  c.append(top);
  const row = (label, text, copy) => {
    if (!text) return;
    const r = el("div", "dr-row"); r.append(el("span", "muted", label), el("span", "dr-val", text));
    if (copy) r.append(copyBtn("", "Copy subject", "icon-btn", () => ["", text]));
    return r;
  };
  if (ev.format === "email") c.append(...[row("To", ev.to), row("Cc", ev.cc), row("Subject", ev.subject, true)].filter(Boolean));
  const foot = el("div", "dr-foot");
  const n = ev.format === "post" ? plainText(body).length : ev.words;
  if (n) foot.append(el("span", "muted", `${fmtNum(n)} ${ev.format === "post" ? "characters" : n === 1 ? "word" : "words"}`));
  for (const i of ev.notes || []) foot.append(el("span", "chip warn", String(i)));
  foot.append(el("span", "spacer"), copyBtn("Copy as plain text", "Copy as plain text", "btn quiet dr-plain", () => ["", plainText(body)]));
  c.append(body, foot);
  // One text, one card: a new version in the same turn takes the place of the last one, later it leaves that folded away.
  const old = transcript().querySelector(`.draft-card[data-draft="${CSS.escape(ev.id)}"]`);
  if (old && (v.drafts || []).some((d) => d.id === ev.id)) old.remove();
  else if (old) {
    const d = el("details", "msg draft-old");
    d.append(el("summary", "", `Earlier version${old.dataset.head ? `: ${old.dataset.head}` : ""}`));
    old.replaceWith(d); old.removeAttribute("data-draft"); d.append(old);
  }
  v.drafts = [...(v.drafts || []).filter((d) => d.id !== ev.id), { id: ev.id, text: plainText(body), head }];
  append(c);
}
const draftFromEmail = (ev) => ({ ...ev, format: "email", id: "e:" + (ev.path || ev.subject), text: ev.body_md || "", notes: ev.issues || [] });  // chats from before drafts

// ---- the reply around a draft -----------------------------------------------
// Models like to say the whole text again under the card. Drop what's already in it, and keep anything new.
const bare = (s) => s.toLowerCase().replace(/[^\p{L}\p{N}]+/gu, "");
function dropRepeat(msg) {
  const texts = (state.view.drafts || []).map((d) => bare(d.text + d.head)); if (!texts.length || !msg) return;
  const kids = [...msg.children];
  const gone = kids.map((k) => { const t = bare(k.textContent); return /^\W*(subject|to|cc)\W*:/i.test(k.textContent.trim()) || (t.length >= 12 && texts.some((x) => x.includes(t))); });
  if (!gone.some((g, i) => g && bare(kids[i].textContent).length >= 12)) return;
  const first = gone.indexOf(true), last = gone.lastIndexOf(true);
  // Short lines inside the repeat ("Thanks,") go with it, and so do the greeting above it and the sign-off below.
  kids.forEach((k, i) => {
    const t = bare(k.textContent), small = texts.some((x) => x.includes(t)) && i >= first - 1 && i <= last + 2;
    if (gone[i] || small || (k.tagName === "HR")) k.remove();
  });
  if (!msg.textContent.trim()) msg.remove();
}
// A quiet Copy under the last reply of a finished turn.
function replyActions(msg) {
  if (!msg?.isConnected || !msg.textContent.trim()) return;
  const a = el("div", "msg-acts");
  a.append(copyBtn("", "Copy reply", "icon-btn", () => [pasteHtml(msg), plainText(msg)]));
  msg.after(a);
}
