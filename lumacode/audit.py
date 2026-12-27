"""What is wrong with a page a small model has just built, measured in the browser so the model can fix it: layout
faults on a desktop, a phone and in dark mode, and buttons that throw or do nothing. A false alarm costs more than
a miss (it starts a repair loop on a good page), so whatever can't be judged for sure is left out or only noted."""
from __future__ import annotations

import logging
import math
import time
from urllib.parse import urlsplit

from .browser import _LIB

log = logging.getLogger(__name__)
DESKTOP, PHONE = (1280, 800), (390, 844)
PRESSES = 40
WAIT_S = 0.35  # how long a press gets to show an effect
SHOWN = 5  # items named in one sentence

# What a person can see, and how to name it for whoever edits the code. Shared by the measuring and the pressing.
_SEE = _LIB + r"""
const up = e => e.assignedSlot || e.parentElement || e.getRootNode().host || null;
const chain = e => { const l = []; for (let a = e; a; a = up(a)) l.push(a); return l; };
const every = () => { const l = [], walk = r => { for (const e of r.querySelectorAll('*')) { l.push(e); if (e.shadowRoot) walk(e.shadowRoot); } };
  if (document.body) walk(document.body); return l; };
const styles = new Map(), st = e => styles.get(e) || (styles.set(e, getComputedStyle(e)), styles.get(e));
const classes = e => (e.getAttribute('class') || '').split(/\s+/).filter(Boolean);
const sel = e => { const c = classes(e), a = e.id || c.length ? null : chain(e).find(x => x.id);
  return e.id ? `${e.localName}#${e.id}` : (a ? `#${a.id} ` : '') + e.localName + c.slice(0, 2).map(x => '.' + x).join(''); };
const says = e => cut(e.localName === 'img' ? e.alt || (e.currentSrc || e.src).split(/[?#]/)[0].split('/').pop().slice(-40)
  : e.matches(SEL) ? label(e) : e.innerText ?? e.textContent, 40);
const name = e => { const t = says(e); return t ? `"${t}" (${sel(e)})` : sel(e); };
const off = e => !!e.closest(':disabled,[aria-disabled=true],[inert],.disabled') || !!(e.closest('label')?.control?.disabled);
const known = new Map();
const visible = e => { if (!known.has(e)) known.set(e, look(e)); return known.get(e); };
const look = e => {
  if (!e.checkVisibility({opacityProperty: true, visibilityProperty: true, contentVisibilityAuto: true})) return false;
  const box = x => { const r = x.getBoundingClientRect(); return [r.left, r.top, r.right, r.bottom]; };
  const none = b => b[2] - b[0] < 2 || b[3] - b[1] < 2;
  let b = box(e), loose = false;  // loose: absolutely placed, so ancestors that aren't positioned don't clip it
  if (none(b) || b[2] + scrollX <= 0 || b[3] + scrollY <= 0) return false;
  for (const a of chain(e)) {
    if (a === document.body || a === document.documentElement) break;
    const s = st(a), placed = s.position !== 'static' || s.transform !== 'none';
    if (/inset\((50|100)%|circle\(0/.test(s.clipPath) || /rect\((0|1)px,? (0|1)px,? (0|1)px,? (0|1)px/.test(s.clip)) return false;
    if (a !== e && (!loose || placed)) {
      const r = box(a), x = s.overflowX, y = s.overflowY;
      if (/auto|scroll/.test(x + y)) b = r;  // can be scrolled to, so what counts is whether the pane shows
      else {
        if (/hidden|clip/.test(x)) { b[0] = Math.max(b[0], r[0]); b[2] = Math.min(b[2], r[2]); }
        if (/hidden|clip/.test(y)) { b[1] = Math.max(b[1], r[1]); b[3] = Math.min(b[3], r[3]); }
      }
      if (none(b)) return false;
    }
    if (s.position === 'fixed') return b[2] > 1 && b[3] > 1 && b[0] < innerWidth - 1 && b[1] < innerHeight - 1;
    if (placed) loose = s.position === 'absolute';
  }
  return true;
};
const centre = e => e.scrollIntoView({block: 'center', inline: 'center', behavior: 'instant'});
const at = (x, y) => { let h = document.elementFromPoint(x, y); while (h && h.shadowRoot) { const i = h.shadowRoot.elementFromPoint(x, y);
  if (!i || i === h) break; h = i; } return h; };
"""

_MEASURE = "async () => {" + _SEE + r"""
const problems = {}, notes = {}, skipped = [];
const add = (to, key, el, more = '', id = '') => { const l = to[key] = to[key] || []; id = id || el;
  if (!l.some(i => i.id === id)) l.push({el, more, id}); };
const attempt = async (key, f) => { try { await f(); } catch (x) { skipped.push(`${key}: ${x}`); } };
const all = every(), wordy = t => /[\p{L}\p{N}]/u.test(t);
const texts = [];  // every element with text of its own that shows, with one box per line
for (const e of all) {
  if (/^(script|style|title|desc|noscript|option|optgroup|template|textarea|select)$/i.test(e.localName)) continue;
  const nodes = [...e.childNodes].filter(n => n.nodeType === 3 && n.textContent.trim());
  if (nodes.length && visible(e)) texts.push({e, nodes, t: cut(nodes.map(n => n.textContent.trim()).join(' '), 400)});
}
const lines = t => t.nodes.flatMap(n => { const g = document.createRange(); g.selectNodeContents(n);
  return [...g.getClientRects()].filter(r => r.width > 1 && r.height > 1); });
const read = texts.filter(t => !t.e.closest('[aria-hidden=true]'));
const moved = all.concat(document.scrollingElement || []).filter(e => e.scrollHeight > e.clientHeight || e.scrollWidth > e.clientWidth)
  .map(e => [e, e.scrollLeft, e.scrollTop]);
const pinned = e => chain(e).some(a => /fixed|sticky/.test(st(a).position));
const live = e => chain(e).some(a => a.getAnimations().some(x => x.playState === 'running'));

// ---- colours: [r, g, b, alpha]
const ctx = new OffscreenCanvas(1, 1).getContext('2d', {willReadFrequently: true}), colours = new Map();
const rgba = c => { if (!colours.has(c)) { const m = /^rgba?\(([\d.]+), ([\d.]+), ([\d.]+)(?:, ([\d.]+))?\)$/.exec(c);
    if (m) colours.set(c, [+m[1], +m[2], +m[3], m[4] === undefined ? 1 : +m[4]]);
    else { ctx.clearRect(0, 0, 1, 1); ctx.fillStyle = c; ctx.fillRect(0, 0, 1, 1);
      const d = ctx.getImageData(0, 0, 1, 1).data; colours.set(c, [d[0], d[1], d[2], d[3] / 255]); } }
  return colours.get(c); };
const over = (t, u) => { const a = t[3] + u[3] * (1 - t[3]);
  return a ? [0, 1, 2].map(i => (t[i] * t[3] + u[i] * u[3] * (1 - t[3])) / a).concat(a) : [0, 0, 0, 0]; };
const light = c => { const [r, g, b] = c.map(v => (v /= 255) <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4);
  return 0.2126 * r + 0.7152 * g + 0.0722 * b; };
const hex = c => '#' + c.slice(0, 3).map(v => Math.round(v).toString(16).padStart(2, '0')).join('');
const fade = e => chain(e).reduce((o, a) => o * +st(a).opacity, 1);
const filled = a => ['::before', '::after'].some(p => { const s = getComputedStyle(a, p);
  return s.content !== 'none' && /absolute|fixed/.test(s.position) && (s.backgroundImage !== 'none' || rgba(s.backgroundColor)[3] > 0); });
const scheme = st(document.documentElement).colorScheme;
const paper = /dark/.test(scheme) && (!/light/.test(scheme) || matchMedia('(prefers-color-scheme: dark)').matches) ? [18, 18, 18, 1] : [255, 255, 255, 1];
// The colour the text and the ground behind it end up with, going down through the layers; null when it can't be told.
const paint = (e, layers) => {
  let f = rgba(st(e).color), b = [0, 0, 0, 0];
  for (const a of layers) {
    const s = st(a), mine = a === e || chain(e).includes(a);
    if (b[3] <= 0.99) {
      if ((!mine && a.matches('img,canvas,video,iframe,object,embed,svg,svg *')) || s.backgroundImage !== 'none' || filled(a)) return null;
      let g = rgba(s.backgroundColor);
      if (!mine) g = [g[0], g[1], g[2], g[3] * fade(a)];
      f = over(f, g); b = over(b, g);
    }
    if (mine) { f = f.slice(); b = b.slice(); f[3] *= +s.opacity; b[3] *= +s.opacity; }
  }
  f = over(f, paper); b = over(b, paper);
  const [x, y] = [light(f), light(b)].sort((p, q) => q - p);
  return {f, b, ratio: (x + 0.05) / (y + 0.05)};
};
const solid = e => e.matches('img,canvas,video') || st(e).backgroundImage !== 'none' || rgba(st(e).backgroundColor)[3] * fade(e) > 0.85;

// ---- the checks
await attempt('blank', () => {
  const media = 'canvas,svg,img,video,audio,iframe,object,embed,input,select,textarea,button';
  // A drawing made of plain boxes is something to see too.
  const drawn = e => { const s = st(e), r = e.getBoundingClientRect();
    return r.width > 8 && r.height > 8 && (s.backgroundImage !== 'none' || rgba(s.backgroundColor)[3] > 0 || parseFloat(s.borderTopWidth) > 0); };
  if (!texts.length && !all.some(e => (e.matches(media) || drawn(e)) && visible(e))) add(problems, 'blank', '');
});
await attempt('leftovers', () => {
  const bad = [/(?<!["'“‘`])\bNaN\b(?!["'”’`])/, /\[object Object\]/, /\bInvalid Date\b/, /lorem ipsum/i, /\{\{[^{}]*\}\}/, /\$\{[^{}]*\}/,
    /[$€£¥₹%\d]\s*undefined\b|\bundefined\s*[%\d]|:\s*undefined\b(?! (is|was|means)\b)/];
  for (const {e, nodes} of read) if (!e.closest('code,pre,kbd,samp,textarea,script,style')) for (const n of nodes) {
    const t = cut(n.textContent, 5000), m = t === 'undefined' ? [t] : bad.map(r => r.exec(t)).find(Boolean);
    if (m) { add(problems, 'leftovers', name(e), t.length > 40 || says(e).indexOf(m[0]) < 0 ? `has "${cut(m[0], 40)}"` : ''); break; }
  }
});
await attempt('pictures', async () => {
  for (const e of all) if (e.localName === 'img' && e.getAttribute('src') && e.complete && !e.naturalWidth
    && e.checkVisibility({opacityProperty: true, visibilityProperty: true})) {
    if (await e.decode().then(() => true, () => false)) continue;  // an svg without a size of its own
    const web = /^https?:/.test(e.src) && new URL(e.src).origin !== location.origin;
    add(web ? notes : problems, web ? 'web pictures' : 'pictures', name(e), `src="${e.getAttribute('src').slice(0, 80)}"`);
  }
});
await attempt('sideways', () => {
  const d = document.scrollingElement, root = st(document.documentElement).overflowX, body = st(document.body).overflowX;
  if (!d || d.scrollWidth <= innerWidth + 2 || /hidden|clip/.test(root === 'visible' ? body : root)) return;
  const right = new Map(texts.map(t => [t.e, Math.max(0, ...lines(t).map(r => r.right))]));
  const out = all.filter(e => visible(e)).map(e => [e, Math.max(e.getBoundingClientRect().right, right.get(e) || 0) + scrollX - innerWidth])
    .filter(([e, by]) => by > 2 && !chain(e).some(a => a !== document.body && a !== document.documentElement
      && (st(a).position === 'fixed' || (a !== e && st(a).overflowX !== 'visible'))));
  const named = new Map();
  for (const [e, by] of out) if (!out.some(([o]) => o !== e && e.contains(o))) {
    const t = e.closest('table'), who = t && out.some(([o]) => o === t) ? t : e;  // the table is what needs fixing, not its last cell
    named.set(who, Math.max(by, named.get(who) || 0));
  }
  const top = [...named].sort((a, b) => b[1] - a[1]).slice(0, 3);
  for (const [e, by] of top) add(problems, 'sideways', name(e), `sticks out ${Math.round(by)} px`);
  if (!top.length) add(problems, 'sideways', 'something', `sticks out ${Math.round(d.scrollWidth - innerWidth)} px`);
});
await attempt('cut', () => {
  const found = [];
  for (const t of read) {
    const e = t.e, s = st(e), x = /hidden|clip/.test(s.overflowX), y = /hidden|clip/.test(s.overflowY);
    if ((!x && !y) || e === document.body || isField(e) || s.textOverflow === 'ellipsis' || !['none', ''].includes(s.webkitLineClamp || '')) continue;
    if (e.clientHeight <= 4 || e.clientWidth <= 4 || live(e) || s.maskImage !== 'none') continue;
    if (e.parentElement && /\b(more|expand)\b/i.test(e.parentElement.innerText || '')) continue;  // folded on purpose
    const b = e.getBoundingClientRect(), l = lines(t);
    // A line's box is taller than its letters, so up and down only the middle half counts.
    const by = Math.max(x && e.scrollWidth > e.clientWidth + 3 ? Math.max(...l.map(r => r.right)) - b.right : 0,
                        y && e.scrollHeight > e.clientHeight + 3 ? Math.max(...l.map(r => r.bottom - r.height / 4)) - b.bottom : 0);
    if (by > 3) found.push([e, by]);
  }
  for (const [e, by] of found.sort((a, b) => b[1] - a[1])) add(problems, 'cut', name(e), `loses ${Math.round(by)} px`);
});
await attempt('columns', () => {  // only tables: a row of cards may slide on purpose
  const hides = e => /hidden|clip/.test(st(e).overflowX), root = document.documentElement, body = document.body;
  for (const table of new Set(read.map(t => t.e.closest('td,th') && t.e.closest('table')).filter(Boolean))) {
    const box = chain(table).find(a => a !== table && a !== body && a !== root && st(a).overflowX !== 'visible');
    if (box ? !hides(box) : !hides(root) && !hides(body)) continue;
    const edge = Math.min(innerWidth, box ? box.getBoundingClientRect().right : innerWidth);
    if (table.getBoundingClientRect().left > edge - 20) continue;  // the next slide, or a drawer that's shut
    const lost = [...table.querySelectorAll('td,th')].filter(c => c.innerText.trim()).map(c => { const g = document.createRange(); g.selectNodeContents(c);
      const ends = Math.max(...[...g.getClientRects()].filter(r => r.width > 1).map(r => r.right));
      return [c, Math.min(ends, c.getBoundingClientRect().right) - edge]; }).filter(([, by]) => by > 3);
    if (lost.length) add(problems, 'columns', name(table), `${lost.length} cell${lost.length > 1 ? 's' : ''}, up to ${Math.round(Math.max(...lost.map(l => l[1])))} px past the edge`);
  }
});
await attempt('covered', () => {
  const controls = all.filter(e => e.matches(SEL) && visible(e) && !off(e) && st(e).pointerEvents !== 'none').slice(0, 60);
  for (const e of controls) {
    centre(e);
    const r = e.getClientRects()[0]; if (!r) continue;
    const x = r.left + r.width / 2, y = r.top + r.height / 2, h = at(x, y);
    if (!h || h === document.documentElement || chain(h).includes(e) || chain(e).includes(h) || [...(e.labels || [])].some(l => l.contains(h))) continue;
    if (h.closest('[role=dialog],[role=alertdialog],dialog[open],[aria-modal=true]') || pinned(h) || h.matches('input[type=file],input[type=range]')) continue;
    // A start screen or a cover laid over most of the window is meant to block what's under it.
    if (chain(h).some(a => { const q = a.getBoundingClientRect(); return !a.contains(e) && q.width * q.height > innerWidth * innerHeight / 2; })) continue;
    add(problems, 'covered', name(e), `is under ${name(h)}`, name(e));
  }
});
const sheet = new CSSStyleSheet(); sheet.replaceSync('*{pointer-events:auto!important}');  // so that hit tests see every layer
document.adoptedStyleSheets = [...document.adoptedStyleSheets, sheet];
await attempt('overlap', () => {
  const rows = read.filter(t => wordy(t.t)).slice(0, 3000).flatMap(t => lines(t).map(r => ({t, r}))).sort((a, b) => a.r.top - b.r.top);
  const mid = (a, b) => { const l = Math.max(a.left, b.left), r = Math.min(a.right, b.right);
    const t = Math.max(a.top + a.height / 4, b.top + b.height / 4), u = Math.min(a.bottom - a.height / 4, b.bottom - b.height / 4);
    return r - l > 4 && u - t > 1 ? [(l + r) / 2, (t + u) / 2] : null; };
  const pairs = [];
  for (let i = 0; i < rows.length; i++) for (let j = i + 1; j < rows.length && rows[j].r.top < rows[i].r.bottom; j++) {
    const a = rows[i].t, b = rows[j].t;
    if (a === b || a.e.contains(b.e) || b.e.contains(a.e) || !mid(rows[i].r, rows[j].r) || pairs.some(p => p[0] === a && p[1] === b)) continue;
    if (!pinned(a.e) && !pinned(b.e) && !live(a.e) && !live(b.e)) pairs.push([a, b]);
  }
  for (const [a, b] of pairs.slice(0, 12)) {
    centre(a.e);
    const p = lines(a).flatMap(q => lines(b).map(r => mid(q, r))).find(Boolean); if (!p) continue;
    const s = document.elementsFromPoint(...p), i = s.findIndex(x => a.e.contains(x)), j = s.findIndex(x => b.e.contains(x));
    if (i < 0 || j < 0 || s.slice(Math.min(i, j), Math.max(i, j)).some(solid)) continue;
    if ([a.e, b.e].some(e => fade(e) * rgba(st(e).color)[3] < 0.35)) continue;  // a pale mark behind the text
    add(problems, 'overlap', `${name(a.e)} and ${name(b.e)}`);
  }
});
await attempt('contrast', () => {
  const pairs = new Map(), found = [];
  for (const t of read) {
    const e = t.e, s = st(e);
    if (!wordy(t.t) || e.closest('svg') || off(e) || s.textShadow !== 'none' || parseFloat(s.webkitTextStrokeWidth) > 0 || rgba(s.color)[3] < 0.05) continue;
    if (chain(e).some(a => st(a).filter !== 'none' || st(a).mixBlendMode !== 'normal' || /text/.test(st(a).backgroundClip))) continue;
    const px = parseFloat(s.fontSize), large = px >= 24 || (px >= 18.66 && +s.fontWeight >= 700), p = paint(e, chain(e));
    if (!p || p.ratio >= (large ? 3 : 4.5) || live(e)) continue;
    if (px >= 40 && fade(e) * rgba(s.color)[3] < 0.35) continue;  // a big see-through numeral or word is decoration
    const key = `${hex(p.f)} on ${hex(p.b)}`;
    pairs.set(key, (pairs.get(key) || []).concat({t, large}));
  }
  for (const [key, l] of [...pairs].slice(0, 40)) for (const {t, large} of l.slice(0, 3)) {
    centre(t.e);  // now look at what really lies under it, which needn't be its ancestors
    const r = lines(t)[0]; if (!r) continue;
    const s = document.elementsFromPoint(r.left + r.width / 2, r.top + r.height / 2), i = s.indexOf(t.e);
    if (i < 0 || s.slice(0, i).some(solid)) continue;
    const under = s.slice(i); for (const a of [document.body, document.documentElement]) if (!under.includes(a)) under.push(a);
    const p = paint(t.e, under), q = paint(t.e, chain(t.e));
    if (!p) continue;
    const ratio = Math.max(p.ratio, q.ratio);
    if (ratio < (large ? 3 : 4.5)) { found.push([t.e, ratio, key]); break; }
  }
  for (const [e, ratio, key] of found.sort((a, b) => a[1] - b[1]))
    add(ratio < 3 ? problems : notes, 'contrast', name(e), `${(Math.floor(ratio * 10) / 10).toFixed(1)} to 1, ${key}`, key);
});
document.adoptedStyleSheets = document.adoptedStyleSheets.filter(s => s !== sheet);
await attempt('small', () => {
  const px = e => { const m = e.getScreenCTM ? e.getScreenCTM() : null; return parseFloat(st(e).fontSize) * (m ? Math.hypot(m.a, m.b) : 1); };
  for (const [e, s] of read.filter(t => wordy(t.t) && !t.e.closest('sup,sub')).map(t => [t.e, px(t.e)]).filter(r => r[1] < 10.95).sort((a, b) => a[1] - b[1]))
    add(notes, 'small', name(e), `${s.toFixed(1)} px`);
});
await attempt('nameless', () => {
  for (const e of all) if (e.matches(SEL) && e.matches('a,button,input,select,textarea,[role],[contenteditable]') && visible(e)
    && !e.closest('[aria-hidden=true]') && !label(e)) add(notes, 'nameless', sel(e));
});
await attempt('anchors', () => {
  const code = [...document.scripts].map(s => s.textContent).join('\n'), links = all.filter(e => e.matches('a[href^="#"]') && e.getAttribute('href').length > 1);
  if (/hashchange|popstate|location\.hash/.test(code) || links.some(e => e.getAttribute('href').startsWith('#/'))) return;
  for (const e of links) {
    const h = e.getAttribute('href').slice(1); let d = h; try { d = decodeURIComponent(h); } catch {}
    if (/^top$/i.test(h) || [h, d].some(i => document.getElementById(i) || document.getElementsByName(i).length)) continue;
    add(notes, 'anchors', name(e), `goes to #${h.slice(0, 40)}`);
  }
});
await attempt('tap', () => {
  if (innerWidth >= 500) return;
  const inline = e => { for (let a = e; a && st(a).display.startsWith('inline'); a = up(a))  // part of a sentence
    if (a.parentElement && [...a.parentElement.childNodes].some(n => n.nodeType === 3 && wordy(n.textContent))) return true; return false; };
  for (const e of all) if (e.matches('a[href],button,[role=button],input[type=button],input[type=submit],input[type=reset]') && visible(e) && !off(e) && !inline(e)) {
    const r = e.getBoundingClientRect();
    if (r.width < 23.5 || r.height < 23.5) add(notes, 'tap', name(e), `${Math.round(r.width)}x${Math.round(r.height)} px`);
  }
});
if (!document.querySelector('meta[name=viewport]')) add(notes, 'viewport', '');
for (const [e, x, y] of moved) if (e.scrollLeft !== x || e.scrollTop !== y) e.scrollTo({left: x, top: y, behavior: 'instant'});
return {problems, notes, skipped};
}"""

# ---- taste -------------------------------------------------------------------------------------------------------------
# What makes a page look as if nobody chose anything: measured, so the agent hears of it even when its own eye likes it.
_TASTE = "async sheet => {" + _SEE + r"""
const out = [], say = (k, t) => out.push([k, t]), all = every().filter(e => !/^(script|style|title|desc|noscript|option|template)$/i.test(e.localName));
const rgb = c => { const m = /rgba?\(([\d.]+),? ([\d.]+),? ([\d.]+)(?:,? \/? ?([\d.]+))?\)/.exec(c); return m ? [+m[1], +m[2], +m[3], m[4] === undefined ? 1 : +m[4]] : [0, 0, 0, 0]; };
const hsl = ([r, g, b]) => { r /= 255; g /= 255; b /= 255; const x = Math.max(r, g, b), n = Math.min(r, g, b), d = x - n, l = (x + n) / 2;
  return [d ? 60 * (x === r ? ((g - b) / d + 6) % 6 : x === g ? (b - r) / d + 2 : (r - g) / d + 4) : 0, d ? d / (1 - Math.abs(2 * l - 1)) : 0, l]; };
const hex = c => '#' + c.slice(0, 3).map(v => Math.round(v).toString(16).padStart(2, '0')).join(''), area = e => { const r = e.getBoundingClientRect(); return r.width * r.height; };
const own = e => [...e.childNodes].filter(n => n.nodeType === 3).map(n => n.textContent.trim()).filter(Boolean).join(' ');
const texts = all.filter(e => own(e) && visible(e) && !e.closest('svg,[aria-hidden=true]')).map(e => ({e, t: own(e), px: parseFloat(st(e).fontSize)})), count = t => t.split(/\s+/).length;
const words = texts.reduce((n, x) => n + count(x.t), 0), controls = all.filter(e => e.matches('input,select,textarea,button,[role=button]') && visible(e)).length, tool = controls >= 5 && words < 260;
if (!texts.length || sheet && words > 160) return out;  // a printed report has its own manners
const face = e => (st(e).fontFamily.split(',')[0] || '').replace(/["']/g, '').trim(), emoji = /\p{Extended_Pictographic}/u, some = l => [...new Set(l)].slice(0, 3).join(', ');
const by = new Map(); for (const x of texts) by.set(x.px, (by.get(x.px) || 0) + x.t.length);
const body = [...by].sort((a, b) => b[1] - a[1])[0][0], top = texts.filter(x => x.t.length > 1 && !emoji.test(x.t)).sort((a, b) => b.px - a.px)[0] || texts[0];
const steps = []; for (const p of [...by.keys()].sort((a, b) => a - b)) if (!steps.length || p > steps[steps.length - 1] * 1.07) steps.push(p);
const big = all.filter(e => visible(e) && st(e).backgroundImage.includes('gradient(') && area(e) > 5000);
const violet = big.filter(e => { const h = (st(e).backgroundImage.match(/rgba?\([^)]+\)/g) || []).map(rgb).filter(c => c[3] > 0.4).map(hsl).filter(c => c[1] > 0.35 && c[2] > 0.22 && c[2] < 0.86).map(c => c[0]); return h.length > 1 && h.some(x => x > 238 && x < 300) && h.every(x => x > 200 && x < 335); });
if (violet.length) say(1, `a blue-violet gradient (${some(violet.map(sel))}), the mark of a machine-made page. Take the colours from the subject`);
const clip = all.filter(e => visible(e) && /text/.test(st(e).webkitBackgroundClip || st(e).backgroundClip || '') && st(e).backgroundImage !== 'none');
if (clip.length) say(1, `letters filled with a gradient (${some(clip.map(sel))}). Use one solid colour`);
const kit = new Set('#3b82f6 #2563eb #1d4ed8 #60a5fa #6366f1 #4f46e5 #4338ca #818cf8 #8b5cf6 #7c3aed #6d28d9 #a78bfa #a855f7 #9333ea #667eea #764ba2 #007bff #0d6efd #0070f3 #1a73e8 #4285f4'.split(' ')), used = new Map();
for (const e of all) if (visible(e)) for (const [c, k] of [[st(e).backgroundColor, Math.min(area(e), 60000)], [st(e).color, own(e).length * 60]]) { const v = rgb(c); if (v[3] > 0.5 && hsl(v)[1] > 0.3 && hsl(v)[2] > 0.2 && hsl(v)[2] < 0.85) used.set(hex(v), (used.get(hex(v)) || 0) + k); }
const lead = [...used].sort((a, b) => b[1] - a[1])[0]; if (lead && kit.has(lead[0])) say(2, `the strong colour is ${lead[0]}, a framework's default. Choose one that belongs to the subject`);
const signs = texts.filter(x => emoji.test(x.t) && (x.e.matches('h1,h2,h3,h4,button,button *,h1 *,h2 *,h3 *') || x.t.replace(/[\p{Extended_Pictographic}\uFE0F\u200D\s]/gu, '') === ''));
if (signs.length > 1) say(2, `emoji used as icons in ${signs.length} places (${some(signs.map(x => cut(x.t, 22)))}). Draw them as inline SVG in the page's own line and colour, or leave them out`);
const boxed = e => { const s = st(e); return parseFloat(s.borderTopLeftRadius) >= 5 && (rgb(s.backgroundColor)[3] > 0.03 || parseFloat(s.borderTopWidth) > 0 || s.boxShadow !== 'none') && area(e) > 9000; };
const boxes = all.filter(e => visible(e) && !e.matches('img,button,input,canvas,video,svg') && boxed(e));
const trio = new Set(); for (const b of boxes) { const k = [...b.parentElement.children].filter(c => boxes.includes(c)); if (k.length < 3 || k[0] !== b) continue; const w = k.map(c => c.getBoundingClientRect().width);
  const mark = c => { const f = [...c.querySelectorAll('*')].find(x => visible(x) && (x.matches('svg,img') || own(x))); return f && (f.matches('svg') || f.matches('img') && f.getBoundingClientRect().width < 80 || own(f).length <= 3); };
  if (Math.max(...w) - Math.min(...w) < 6 && k.filter(c => mark(c) && c.querySelector('h2,h3,h4,h5,strong,b')).length >= 3) trio.add(b.parentElement); }
if (trio.size && !tool) say(2, `rows of equal cards, each with an icon, a heading and a line (${some([...trio].map(sel))}). Make one of them lead, or set them as plain text with space and a thin line between`);
const stripe = all.filter(e => { const s = st(e), l = parseFloat(s.borderLeftWidth), r = rgb(s.borderLeftColor); return visible(e) && l >= 3 && l <= 8 && parseFloat(s.borderRightWidth) <= 1 && parseFloat(s.borderTopWidth) <= 1 && r[3] > 0.3 && (parseFloat(s.borderTopLeftRadius) > 0 || rgb(s.backgroundColor)[3] > 0.03) && own(e).length + e.innerText?.length > 20; });
if (stripe.length > 1) say(3, `${stripe.length} boxes with a coloured stripe down the left side (${some(stripe.map(sel))}). Drop the stripes`);
const deep = boxes.filter(b => boxes.filter(a => a !== b && a.contains(b)).length >= 2); if (deep.length) say(3, `boxes inside boxes inside boxes (${some(deep.map(sel))}). Two levels at most, better one`);
const loose = boxes.filter(b => !boxes.some(a => a !== b && a.contains(b))); if (!tool && loose.length >= 9 && !trio.size) say(4, `${loose.length} rounded boxes. Group with space, a thin line or another ground colour, and keep boxes for what must stand out`);
const kick = all.filter(e => { const s = st(e), n = e.nextElementSibling; return visible(e) && own(e) && n && n.matches('h1,h2,h3') && parseFloat(s.fontSize) <= 15 && (s.textTransform === 'uppercase' || own(e) === own(e).toUpperCase() && /[A-Z]{3}/.test(own(e))); });
if (kick.length >= 3) say(4, `a small capital-letter label over ${kick.length} headings. Keep one at most: the heading should do that work`);
if ((words > 60 || sheet) && !tool && top.px < body * (sheet ? 2.6 : 2.3)) say(2, `the largest text is ${Math.round(top.px)} px beside ${Math.round(body)} px body text, so nothing leads. Make the title 4 to 6 times the text`);
if (steps.length > 7) say(4, `${steps.length} sizes of text (${steps.map(p => Math.round(p)).join(', ')} px). Keep four or five that differ clearly`);
const blocks = texts.filter(x => count(x.t) >= 5 && x.e.matches('p,li,h1,h2,h3,blockquote,figcaption')); const mid = blocks.filter(x => st(x.e).textAlign === 'center'); if (!tool && !sheet && blocks.length >= 6 && mid.length > blocks.length * 0.6) say(3, `${mid.length} of ${blocks.length} texts are centred. Give the page one strong left edge and centre only what stands alone`);
const plain = /^(system-ui|-apple-system|BlinkMacSystemFont|Inter|Roboto|Arial|Helvetica|Segoe UI|sans-serif|Open Sans|Poppins)$/i; if (!tool && (words > 60 || sheet) && plain.test(face(top.e))) say(3, `the title is set in ${face(top.e)}, the default. Choose a face with character that suits the subject`);
const ground = [document.body, document.documentElement].map(e => rgb(st(e).backgroundColor)).find(c => c[3] > 0) || [255, 255, 255, 1], bare = [document.body, document.documentElement].every(e => st(e).backgroundImage === 'none'), wide = all.some(e => visible(e) && area(e) > innerWidth * innerHeight * 0.5 && (rgb(st(e).backgroundColor)[3] > 0.5 && hex(rgb(st(e).backgroundColor)) !== '#ffffff' || st(e).backgroundImage !== 'none'));
if (bare && hex(ground) === '#ffffff' && !wide && words > 30) say(3, `the ground is plain white. Give it a tint that suits the subject`);
return out;
}"""


def taste(page, sheet: bool = False) -> list[str]:
    """Signs that no one chose the design, worst first. sheet: a poster or card, printed on one page. Not for things drawn
    on a canvas."""
    got = sorted(page.evaluate(_TASTE, sheet), key=lambda x: x[0])
    return [t[0].upper() + t[1:] + "." for _, t in got[:6]]


# How each kind is said, worst first.
_PROBLEMS = {
    "blank": "the page shows nothing at all",
    "sideways": "the page scrolls sideways",
    "covered": "something lies on top of these, so they can't be pressed",
    "overlap": "texts lie on each other",
    "cut": "text is cut off by its own box",
    "columns": "these tables lose their last columns and can't be scrolled to them (a box with overflow-x: auto around the table lets them)",
    "pictures": "these pictures don't load",
    "leftovers": "text that should have been filled in or replaced is showing",
    "contrast": "text is too faint against its background (it needs 4.5 to 1)",
}
_NOTES = {
    "contrast": "text is a little faint against its background (4.5 to 1 reads well)",
    "small": "text is very small",
    "nameless": "these have no name for a screen reader (add text or an aria-label)",
    "anchors": "these links go to a place that isn't on the page",
    "tap": "these are hard to hit with a finger (24x24 px is the least)",
    "web pictures": "these pictures come from the web, so they couldn't be checked here",
    "viewport": "there is no <meta name=viewport>, so a phone shows the page zoomed out",
}


def _list(items: list[str]) -> str:
    return "; ".join(items[:SHOWN]) + (f"; and {len(items) - SHOWN} more" if len(items) > SHOWN else "")


def measure(page) -> dict:
    """The faults of the page as it is now, at its present size: {"problems": {kind: [items]}, "notes": {...}}."""
    got = page.evaluate(_MEASURE)
    for s in got["skipped"]:
        log.info("audit: skipped %s", s)
    return {"problems": got["problems"], "notes": got["notes"]}


def words(found_by_size: dict) -> tuple[list[str], list[str]]:
    """One sentence per kind, naming the size when the fault is only there. found_by_size: {"desktop": measure(), ...}."""
    both = "desktop" in found_by_size and "phone" in found_by_size
    said = ([], [])
    for out, group, kinds in ((said[0], "problems", _PROBLEMS), (said[1], "notes", _NOTES)):
        for kind, text in kinds.items():
            seen: dict[str, tuple[dict, list[str]]] = {}
            for size, found in found_by_size.items():
                for item in found[group].get(kind, []):
                    seen.setdefault(item["id"], (item, []))[1].append(size)
            where: dict[str, list[str]] = {}
            for item, sizes in seen.values():
                start = "In dark mode, " if sizes == ["dark"] else "" if not both or {"desktop", "phone"} <= set(sizes) \
                    else "On a phone, " if "phone" in sizes else "On desktop, "
                where.setdefault(start, []).append(f"{item['el']} {item['more']}".strip())
            for start, items in where.items():
                s = start + text + (f": {_list(items)}" if any(items) else "") + "."
                out.append(s[0].upper() + s[1:])
    return said


# ---- pressing ----------------------------------------------------------------------------------------------------

# Runs before the page's own scripts: counts everything a press could set off, and keeps dialogs from blocking.
_RECORD = r"""(() => {
  try { localStorage.clear(); sessionStorage.clear(); } catch {}
  const R = {n: 0, btn: null, before: ''}, hit = () => { R.n++; };
  Object.defineProperty(window, '__lumaRec', {value: R});
  const inHead = n => { const e = n.nodeType === 1 ? n : n.parentElement; return !!(e && e.closest('head')); };
  const watch = new MutationObserver(l => { if (l.some(m => !inHead(m.target))) hit(); });
  const see = root => watch.observe(root, {subtree: true, childList: true, attributes: true, characterData: true});
  see(document);
  R.reset = () => { watch.takeRecords(); R.n = 0; };
  const own = t => R.btn && t instanceof Node && (R.btn === t || R.btn.contains(t) || t.contains(R.btn));
  const plain = () => R.btn && R.btn.getAttribute('href') === '#';  // href="#" jumps to the top by itself: no sign of code
  for (const k of ['input', 'change', 'invalid', 'reset', 'toggle', 'play']) addEventListener(k, hit, true);
  addEventListener('scroll', () => { if (!plain()) hit(); }, true);
  addEventListener('focusin', e => { if (!own(e.target)) hit(); }, true);
  addEventListener('hashchange', () => { if (!(plain() && !location.hash)) hit(); });
  addEventListener('popstate', () => { if (!(plain() && !location.hash)) hit(); });
  const wrap = (o, k, instead) => { const f = o && o[k]; if (typeof f !== 'function') return;
    try { o[k] = function (...a) { hit(); return instead ? instead(...a) : f.apply(this, a); }; } catch {} };
  const never = () => new Promise(() => {}), done = () => Promise.resolve();
  const dummy = new Proxy(function () {}, {get: (t, k) => k === 'then' ? undefined : k === Symbol.toPrimitive ? () => '' : dummy,
    set: () => true, apply: () => dummy});
  wrap(window, 'open', () => dummy); wrap(window, 'print', () => {});
  wrap(window, 'alert', () => {}); wrap(window, 'confirm', () => true); wrap(window, 'prompt', () => 'Test');
  for (const k of ['showOpenFilePicker', 'showSaveFilePicker', 'showDirectoryPicker']) wrap(window, k, never);
  for (const k of ['fetch']) wrap(window, k);
  wrap(XMLHttpRequest.prototype, 'send');
  const P = n => window[n] && window[n].prototype;
  for (const k of ['write', 'writeText']) wrap(P('Clipboard'), k, done);
  wrap(P('Clipboard'), 'readText', () => Promise.resolve('')); wrap(P('Navigator'), 'share', done);
  wrap(P('MediaDevices'), 'getUserMedia', never); wrap(P('MediaDevices'), 'getDisplayMedia', never);
  wrap(P('Geolocation'), 'getCurrentPosition', () => {}); wrap(window.Notification, 'requestPermission', () => Promise.resolve('denied'));
  wrap(Element.prototype, 'requestFullscreen', done); wrap(Element.prototype, 'animate'); wrap(Document.prototype, 'execCommand');
  for (const k of ['pushState', 'replaceState', 'back', 'forward', 'go']) wrap(History.prototype, k);
  for (const k of ['setItem', 'removeItem', 'clear']) wrap(Storage.prototype, k);
  for (const k of ['put', 'add', 'delete', 'clear']) wrap(P('IDBObjectStore'), k);
  wrap(HTMLMediaElement.prototype, 'play'); wrap(HTMLMediaElement.prototype, 'pause'); wrap(P('SpeechSynthesis'), 'speak');
  wrap(P('Worker'), 'postMessage'); wrap(P('CSSStyleSheet'), 'insertRule');
  for (const k of ['fillRect', 'strokeRect', 'clearRect', 'fill', 'stroke', 'drawImage', 'fillText', 'putImageData'])
    wrap(CanvasRenderingContext2D.prototype, k);
  for (const n of ['WebGLRenderingContext', 'WebGL2RenderingContext']) for (const k of ['drawArrays', 'drawElements', 'clear']) wrap(P(n), k);
  if (window.AudioContext) window.AudioContext = new Proxy(AudioContext, {construct(t, a) { hit(); return new t(...a); }});
  wrap(P('AudioContext'), 'resume'); wrap(P('OscillatorNode'), 'start'); wrap(P('AudioBufferSourceNode'), 'start');
  const shadow = Element.prototype.attachShadow;
  Element.prototype.attachShadow = function (o) { const r = shadow.call(this, o); see(r); return r; };
  // Setting a field from code (a calculator's display) changes no DOM and fires no event.
  for (const [n, k] of [['HTMLInputElement', 'value'], ['HTMLInputElement', 'checked'], ['HTMLTextAreaElement', 'value'],
                        ['HTMLSelectElement', 'value'], ['HTMLSelectElement', 'selectedIndex']]) {
    const d = Object.getOwnPropertyDescriptor(P(n), k);
    Object.defineProperty(P(n), k, {...d, set(v) { if (this[k] !== v) hit(); d.set.call(this, v); }});
  }
})()"""

_CANDIDATES = _SEE + r"""
const want = 'button,[role=button],input[type=button],input[type=submit],input[type=reset],a:not([href]),a[href="#"],a[href^="javascript:"],'
  + '[role=tab],[role=menuitem],[role=switch],[onclick]';
const home = e => e.matches('a[href="#"]') && (/logo|brand|home|top/i.test(e.className + ' ' + label(e)) || /^\W*$/.test(label(e)));  // the jump to the top is its job
const cands = () => every().filter(e => e.matches(want) && !e.matches('summary') && !isField(e) && !off(e) && visible(e)
  && st(e).pointerEvents !== 'none' && !home(e));
const state = /(^|[-_])(active|selected|current|checked|open|on)$/i;  // a tab that has just become the chosen one is still that tab
const same = e => label(e) + '|' + classes(e).filter(c => !state.test(c)).join(' ');
const key = e => `${same(e)}|${e.id || '#' + (chain(e).find(a => a.id) || {}).id}`;
"""
_FIND = "() => {" + _CANDIDATES + r"""
const on = e => ['aria-selected', 'aria-pressed', 'aria-current', 'aria-checked'].some(a => !['false', null].includes(e.getAttribute(a)))
  || [e, e.parentElement].some(x => x && classes(x).some(c => state.test(c)));
return cands().map(e => ({key: key(e), same: same(e), el: name(e), chosen: on(e)}));
}"""
_AIM = "want => {" + _CANDIDATES.replace("const want =", "const kinds =").replace("e.matches(want)", "e.matches(kinds)") + r"""
const R = window.__lumaRec, e = cands().find(e => key(e) === want);
if (!e) return null;
R.before = document.body.innerText;
centre(e);
const r = e.getClientRects()[0], x = r.left + r.width / 2, y = r.top + r.height / 2, h = at(x, y);
if (!h || !(chain(h).includes(e) || [...(e.labels || [])].some(l => l.contains(h)))) return null;
const f = e.form || e.closest('form');
R.btn = e; R.chain = [...chain(e), document, window];
R.native = !!f && (e.type === 'reset' || (e.type === 'submit' && !!(f.getAttribute('action') || e.getAttribute('formaction'))));
if (f && e.type === 'submit') R.chain.push(f);
return [x, y];
}"""
# Let what the press set moving come to rest, so that a dialog fading in counts as visible.
_REST = """() => Promise.race([new Promise(r => setTimeout(r, 600)), new Promise(r => setTimeout(r, 30)).then(() => Promise.all(
  document.getAnimations().filter(a => a.effect && isFinite(a.effect.getComputedTiming().endTime)).map(a => a.finished.catch(() => 0))))]).then(() => 0)"""
_HEARS = {"click", "mousedown", "mouseup", "pointerdown", "pointerup", "touchstart", "keydown"}


class _Error(str):
    """An error's words with the part of its stack that lies in the page, which is what appcheck._where reads."""
    stack = ""


def _hears(cdp) -> bool:
    """Whether any code listens for a press on the button, on anything around it, or on its form."""
    chain = cdp.send("Runtime.evaluate", {"expression": "__lumaRec.chain", "objectGroup": "luma"})["result"]["objectId"]
    for p in cdp.send("Runtime.getProperties", {"objectId": chain, "ownProperties": True})["result"]:
        if p["name"].isdigit():
            got = cdp.send("DOMDebugger.getEventListeners", {"objectId": p["value"]["objectId"]})["listeners"]
            if any(x["type"] in _HEARS or x["type"] == "submit" for x in got):
                return True
    return False


def _press_all(page, url: str, end: float) -> tuple[list[str], list[str], int]:
    from playwright.sync_api import TimeoutError as Timeout

    from .appcheck import _where
    site = "{0.scheme}://{0.netloc}/".format(urlsplit(url))
    errors, effects, unserved, spot = [], [], [], []

    def threw(e):
        w = _Error(str(e))
        lines = (getattr(e, "stack", "") or "").split("\n")
        kind = lines[0].split(":")[0]
        if kind.endswith("Error") and kind.isalpha() and not w.startswith(kind):
            w = _Error(f"{kind}: {w}")
        w.stack = "\n".join([""] + [x for x in lines if site in x][:1])
        errors.append(_where(w))

    def logged(m):
        if m.type == "error" and "Failed to load resource" not in m.text and "net::ERR" not in m.text:
            line = (m.location or {}).get("lineNumber")
            errors.append(m.text[:260] + (f" (line {line + 1})" if line else ""))

    handlers = {"pageerror": threw, "console": logged, "download": lambda d: effects.append(d), "filechooser": lambda c: effects.append(c),
                "domcontentloaded": lambda p: effects.append(p), "popup": lambda p: (effects.append(p), p.close()),
                "requestfailed": lambda r: r.resource_type in ("fetch", "xhr") and unserved.append(r.url),
                "response": lambda r: r.status >= 400 and r.request.resource_type in ("fetch", "xhr") and unserved.append(r.url)}

    def fresh():
        page.goto("about:blank")  # otherwise an address with a # in it wouldn't load again
        page.goto(url, wait_until="load", timeout=8000)
        page.wait_for_timeout(40)

    def aim(key: str) -> bool:
        for _ in range(8):
            spot[:] = page.evaluate(_AIM, key) or []
            if spot:
                page.mouse.move(*spot)
                page.wait_for_timeout(30)
                return True
            page.wait_for_timeout(50)
        return False

    def click() -> bool:
        """False when the page froze: a handler can loop for ever, and page.mouse has no time limit of its own."""
        try:
            for kind in ("mousePressed", "mouseReleased"):
                cdp.send("Input.dispatchMouseEvent", {"type": kind, "x": spot[0], "y": spot[1], "button": "left", "clickCount": 1}, timeout=4000)
            return True
        except Timeout:
            return False

    throws: dict[str, list[str]] = {}
    dead, idle, frozen, server, count = [], [], [], [], 0
    cdp = page.context.new_cdp_session(page)
    page.add_init_script(_RECORD)
    for k, f in handlers.items():
        page.on(k, f)
    try:
        page.set_viewport_size({"width": DESKTOP[0], "height": DESKTOP[1]})
        fresh()
        page.evaluate(_REST)
        start = page.evaluate(_FIND)
        at_load = set(errors)
        known = {c["key"] for c in start}
        queue = [[c] for c in {c["same"]: c for c in reversed(start)}.values()][::-1]
        while queue and count < PRESSES and time.monotonic() < end:
            path = queue.pop(0)
            target = path[-1]
            who = target["el"] + (f" after {path[0]['el']}" if len(path) > 1 else "")
            try:
                fresh()
                if len(path) > 1:
                    if not aim(path[0]["key"]) or not click():
                        continue
                    page.evaluate(_REST)
                if not aim(target["key"]):
                    continue
                at_load.update(errors)
                for x in (errors, effects, unserved):
                    x.clear()
                page.evaluate("() => __lumaRec.reset()")
                count += 1
                if not click():
                    frozen.append(who)
                    cdp.send("Runtime.terminateExecution", timeout=3000)
                    continue
                until = time.monotonic() + WAIT_S
                did = False
                while not did and time.monotonic() < until:
                    page.wait_for_timeout(20)
                    did = bool(errors or effects) or page.evaluate("() => window.__lumaRec ? __lumaRec.n : 1") > 0
                if did:
                    page.wait_for_timeout(20)
                new = [e for e in dict.fromkeys(errors) if e not in at_load]
                if new and unserved:
                    server.append(who)
                elif new:
                    throws.setdefault(new[0], []).append(who)
                if not did:  # a menu opened by CSS alone shows up in the text
                    did = page.evaluate("() => document.body.innerText !== __lumaRec.before || __lumaRec.native")
                if not did and not target["chosen"]:
                    (idle if _hears(cdp) else dead).append(who)
                if did and len(path) == 1 and not effects:
                    page.evaluate(_REST)
                    for c in page.evaluate(_FIND):
                        if c["key"] not in known:
                            known.add(c["key"])
                            queue.append([target, c])
            except Exception as ex:  # mostly a press that left the page, which is an effect
                log.info("audit: pressing %s: %s", who, str(ex).split("\n")[0][:200])
    finally:
        for k, f in handlers.items():
            page.remove_listener(k, f)
    problems = [f"Pressing {w} freezes the page: its code never finishes." for w in frozen[:SHOWN]]
    problems += [f"Pressing {_list(who)} throws: {e}" + ("" if e.endswith(".") else ".") for e, who in list(throws.items())[:SHOWN]]
    if len(throws) > SHOWN:
        problems.append(f"{len(throws) - SHOWN} more errors like these come from pressing other buttons.")
    if dead:
        problems.append(f"Nothing happens when these are pressed, and no code handles them: {_list(dead)}.")
    notes = [f"Pressing these changed nothing from the page as it opens; fine if they need something first: {_list(idle)}."] if idle else []
    if server:
        notes.append(f"Pressing these asks a server that doesn't answer here, and an error follows: {_list(server)}.")
    return problems, notes, count


# ---- the whole audit ----------------------------------------------------------------------------------------------

_MOVING = "() => document.getAnimations().some(a => a.playState === 'running' && a.effect && isFinite(a.effect.getComputedTiming().endTime))"
_SCROLL = """async () => {  // down to the bottom and back, so that what appears on scroll is there
  const s = window.__lumaScroll, wait = ms => new Promise(r => setTimeout(r, ms));
  if (!s || s.scrollHeight <= s.clientHeight + 4) return;
  const step = Math.max(s.clientHeight * 0.8, s.scrollHeight / 15);
  for (let y = 0; y < s.scrollHeight; y += step) { s.scrollTo({top: y, behavior: 'instant'}); await wait(40); }
  s.scrollTo({top: s.scrollHeight, behavior: 'instant'}); await wait(60);
  s.scrollTo({top: 0, behavior: 'instant'}); await wait(60);
}"""
_HAS_DARK = r"""() => {
  const dark = /prefers-color-scheme:\s*dark/, any = l => [...l].some(r => (r.media && dark.test(r.media.mediaText))
    || (r.styleSheet && inside(r.styleSheet)) || (r.cssRules && any(r.cssRules)));
  const inside = s => { try { return (s.media && dark.test(s.media.mediaText)) || any(s.cssRules); } catch { return false; } };
  return [...document.styleSheets].some(inside);
}"""


_SIDEWAYS = """() => [...document.querySelectorAll('body *')].filter(e => {
  const r = e.getBoundingClientRect();
  return e.scrollWidth > e.clientWidth + 8 && r.width > 60 && r.height > 10 && /auto|scroll/.test(getComputedStyle(e).overflowX);
}).length"""


def sideways(page) -> str:
    """What a picture of a phone can't show: that a table cut off at the edge can be swiped. Without this, Haiku called it
    a fault on most good pages that had one."""
    n = page.evaluate(_SIDEWAYS)
    return f"On the phone, {n} table{'s' if n != 1 else ''} or box{'es' if n != 1 else ''} can be swiped sideways, so what their edge cuts off can be reached." if n else ""


def run(page, url: str, seconds: float = 20, press: bool = True) -> dict:
    """Open url and say what's wrong with it. page: a fresh 1280x800 page, already kept offline."""
    from .appcheck import _LAYOUT, _SCROLLER, _settle, GAME
    end = time.monotonic() + seconds
    site = "{0.scheme}://{0.netloc}/".format(urlsplit(url))
    found, shots, looked, web = {}, [], [], []
    out = {"problems": [], "notes": [], "design": [], "pressed": 0, "looked_at": looked, "phone": shots, "sideways": ""}

    def failed(r):
        if r.resource_type in ("script", "stylesheet") and not r.url.startswith(site) and "font" not in r.url:
            web.append(r.url)

    def attempt(what: str, f):
        try:
            return f()
        except Exception as ex:
            log.info("audit: %s skipped: %s", what, str(ex).split("\n")[0][:200])

    def ready(size: tuple[int, int]) -> None:
        page.set_viewport_size({"width": size[0], "height": size[1]})
        page.wait_for_timeout(80)
        page.evaluate(_SCROLLER)
        page.evaluate(_SCROLL)
        if page.evaluate(_MOVING):  # one that never ends would only cost the whole wait
            _settle(page)

    def look(size_name: str, size: tuple[int, int]) -> None:
        ready(size)
        found[size_name] = measure(page)
        looked.append(size_name)

    def photograph() -> None:
        s = page.evaluate(_SCROLLER)
        n = max(1, math.ceil((s["length"] - 40) / max(1, s["view"])))
        for i in range(min(n, 3)):
            page.evaluate("y => __lumaScroll && __lumaScroll.scrollTo({top: y, behavior: 'instant'})", i * s["view"])
            page.wait_for_timeout(120)
            shots.append((f"phone, screen {i + 1} of {n}", page.screenshot()))

    def dark() -> None:
        if not page.evaluate(_HAS_DARK):
            return
        page.emulate_media(color_scheme="dark")
        try:
            ready(DESKTOP)
            got = measure(page)
            found["dark"] = {k: {"contrast": v.get("contrast", [])} for k, v in got.items()}
            looked.append("dark")
        finally:
            page.emulate_media(color_scheme="light")

    page.on("requestfailed", failed)
    away = lambda u: u.startswith("http") and not u.startswith(site)  # noqa: E731
    page.context.route(away, lambda r: r.abort("blockedbyclient"))  # a page opened by a press isn't covered by the caller's
    try:
        attempt("opening", lambda: page.goto(url, wait_until="load"))
        page.wait_for_timeout(150)
        attempt("desktop", lambda: look("desktop", DESKTOP))
        share = (attempt("layout", lambda: page.evaluate(_LAYOUT)) or {}).get("canvas_share") or 0
        out["design"] = [] if share >= GAME else attempt("taste", lambda: taste(page)) or []
        attempt("phone", lambda: look("phone", PHONE))
        attempt("phone pictures", photograph)
        out["sideways"] = attempt("swiping", lambda: sideways(page)) or ""
        attempt("dark", dark)
        problems, notes = words(found)
        if press and share < GAME:
            p, n, out["pressed"] = attempt("pressing", lambda: _press_all(page, url, end)) or ([], [], 0)
            problems, notes = p + problems, n + notes
        if web:  # without its styles or a library the page here isn't the page a person gets
            notes = [f"The page needs files from the web that can't load here ({_list(list(dict.fromkeys(web)))}), so what follows may only "
                     "come from that. Better to have them in the project."] + problems + notes
            problems = []
        out["problems"], out["notes"] = problems, notes
    finally:
        page.remove_listener("requestfailed", failed)
        attempt("unrouting", lambda: page.context.unroute(away))
    return out
