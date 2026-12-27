/* The explainer kit, part 2: things to put on a stage, as s.name({ at, turn, size, color, ... }). What stands (person, tree, crate) has its feet
   at `at`; what floats or turns (ball, wheel, planet, nucleus) has its middle there. Every one can fade(k), paint(color) and shine(k). */
(() => {
"use strict";
const T = THREE, X = window.X, K = X._, S = K.Stage.prototype, V = K.V, { clamp, mix, smooth, TAU } = X, rnd = K.rnd, UP = new T.Vector3(0, 1, 0);
const C = { red: "#f2553d", orange: "#ff8a3d", yellow: "#ffc53d", green: "#46b36b", teal: "#21b6a8", blue: "#3f8cff", violet: "#8a6bff", pink: "#ff7eb0", wood: "#c98f56", steel: "#a9b8c6", dark: "#38424f", black: "#000000", grey: "#9aa4b0", gray: "#9aa4b0", brown: "#8a5a3b", gold: "#f4b73a", silver: "#c3ccd6", cream: "#fff0d8", white: "#ffffff", rope: "#d8a866", skin: "#e8b08a" };
const col = (c, d) => (c === undefined || c === null ? d : C[c] || c);

/* ---------- surfaces ---------- */
S.mat = function (c = "#d9d4cc", o = {}) {
  if (c && c.isMaterial) return c; const L = this.look, color = new T.Color(col(c, "#d9d4cc")), k = L.envK; let m;
  if (L.white && !o.glass && !o.glow) { const l = 0.2126 * color.r + 0.7152 * color.g + 0.0722 * color.b; if (l > L.white) color.multiplyScalar(L.white / l); } // white things in a dark room don't glare
  if (o.glass) m = new T.MeshPhysicalMaterial({ color, transparent: true, opacity: o.glass === true ? 0.2 : +o.glass, roughness: 0.06, clearcoat: 1, clearcoatRoughness: 0.05, depthWrite: false, side: T.DoubleSide, envMapIntensity: k * 1.7 });
  else if (o.glow) m = new T.MeshStandardMaterial({ color: color.clone().multiplyScalar(0.4), emissive: color, emissiveIntensity: o.glow === true ? (L.dark ? 1.9 : 1.1) : +o.glow, roughness: 0.6, envMapIntensity: k * 0.5 });
  else if (o.metal) m = new T.MeshStandardMaterial({ color, metalness: 0.9, roughness: o.rough ?? 0.32, envMapIntensity: k * 1.35 });
  else m = new T.MeshPhysicalMaterial({ color, roughness: o.rough ?? 0.52, clearcoat: o.rough > 0.7 ? 0 : 0.3, clearcoatRoughness: 0.35, envMapIntensity: k });
  if (o.map) { m.map = o.map; m.color.setScalar(L.white && !o.glow && !o.ghost ? L.white : 1); } if (o.ghost) { m.transparent = true; m.opacity = o.ghost === true ? 0.28 : +o.ghost; m.depthWrite = false; } if (o.flat) m.flatShading = true;
  m.userData.env = 1; return m;
};
S.m = function (c, o = {}) { const k = JSON.stringify([c, o]); this.kept = this.kept || {}; return this.kept[k] || (this.kept[k] = this.mat(c, o)); }; // shared between the parts of a prop
const own = (o) => { if (!o.userData.own) { o.userData.own = 1; const seen = new Map(); o.traverse((m) => { if (m.material && !m.userData.fixed) { const one = (x) => { if (!seen.has(x)) { const c = x.clone(); if (x.uniforms) c.uniforms = x.uniforms; c.userData = { ...x.userData, o: x.opacity, tr: x.transparent, e: x.emissiveIntensity, dw: x.depthWrite }; seen.set(x, c); } return seen.get(x); }; m.material = Array.isArray(m.material) ? m.material.map(one) : one(m.material); } }); } return o; };
const each = (o, f) => own(o).traverse((m) => { if (m.material && !m.userData.fixed) (Array.isArray(m.material) ? m.material : [m.material]).forEach(f); });
Object.assign(T.Object3D.prototype, {
  fade(k) { k = clamp(k); this.visible = k > 0.01; if (this.userData.k === k) return this; this.userData.k = k; each(this, (m) => { if (m.uniforms) { if (m.uniforms.alpha) m.uniforms.alpha.value = k; return; } m.opacity = m.userData.o * k; const tr = m.userData.tr || k < 0.995; if (m.transparent !== tr) { m.transparent = tr; m.needsUpdate = true; } m.depthWrite = m.userData.dw && k > 0.6; }); return this; },
  paint(c) { each(this, (m) => { if (m.color && !m.map) m.color.set(col(c)); if (m.emissive && m.userData.e && m.emissive.getHex()) m.emissive.set(col(c)); }); return this; },
  shine(k = 1, c) { each(this, (m) => { if (m.emissive) { if (!m.userData.lit) { m.userData.lit = m.emissive.getHex() ? m.emissive.clone() : m.color.clone(); m.userData.e0 = m.emissive.getHex() ? m.emissiveIntensity : 0; } m.emissive.copy(c ? new T.Color(col(c)) : m.userData.lit); m.emissiveIntensity = m.userData.e0 + k * 1.6; } }); return this; },
});
const mesh = (g, m, at, r) => { const o = new T.Mesh(g, m); if (at) o.position.set(...at); if (r) o.rotation.set(...r); return o; };
const bunch = (...a) => { const g = new T.Group(); a.flat().forEach((x) => x && g.add(x)); return g; };
K.mesh = mesh; K.bunch = bunch; K.col = col; K.C = C;

/* ---------- plain shapes ---------- */
const softBox = (K.softBox = (w, h, d, r = 0.06) => {
  r = Math.min(r, w / 2.01, h / 2.01, d / 2.01); const n = 7, g = new T.BoxGeometry(1, 1, 1, n, n, n).toNonIndexed(), p = g.attributes.position.array, q = g.attributes.normal.array, b = [w / 2 - r, h / 2 - r, d / 2 - r], half = 0.5 / n, v = new T.Vector3();
  for (let i = 0; i < p.length; i += 3) { v.fromArray(p, i); const s = [Math.sign(v.x), Math.sign(v.y), Math.sign(v.z)]; v.x -= s[0] * half; v.y -= s[1] * half; v.z -= s[2] * half; v.normalize(); for (let j = 0; j < 3; j++) { const e = v.getComponent(j); p[i + j] = b[j] * s[j] + e * r; q[i + j] = e; } }
  const uv = g.attributes.uv.array; for (let i = 0, k = 0; i < p.length; i += 3, k += 2) { const nx = Math.abs(q[i]), ny = Math.abs(q[i + 1]), nz = Math.abs(q[i + 2]); const [a, c] = nz >= nx && nz >= ny ? [p[i] / w, p[i + 1] / h] : nx >= ny ? [p[i + 2] / d, p[i + 1] / h] : [p[i] / w, p[i + 2] / d]; uv[k] = a + 0.5; uv[k + 1] = c + 0.5; } return g;
});
const placeRod = K.placeRod = (m, a, b) => { const d = b.clone().sub(a), l = Math.max(1e-4, d.length()); m.position.copy(a).addScaledVector(d, 0.5); m.quaternion.setFromUnitVectors(UP, d.divideScalar(l)); m.scale.set(1, l, 1); return m; };
const rod = (K.rod = (a, b, r, m, r2 = r) => placeRod(new T.Mesh(new T.CylinderGeometry(r2, r, 1, 20, 1), m), V(a), V(b)));
const lathe = (pts, n = 64) => new T.LatheGeometry(pts.map(([x, y]) => new T.Vector2(x, y)), n);
const shape = (o = {}, def) => ({ metal: o.metal, glow: o.glow, glass: o.glass, ghost: o.ghost, rough: o.rough, flat: o.flat, ...def });

Object.assign(S, {
  box(o = {}) { const { w = 1, h = 1, d = 1 } = o; return this.add(mesh(softBox(w, h, d, o.round ?? 0.05), this.mat(col(o.color, C.blue), shape(o))), o); },
  ball(o = {}) { const m = this.mat(col(o.color, C.red), shape(o)); if (/^(black|#0{3}|#0{6})$/i.test(o.color)) { m.envMapIntensity = 0; m.roughness = 1; m.clearcoat = 0; } return this.add(mesh(new T.SphereGeometry(o.r ?? 0.5, 48, 32), m), o); },
  cylinder(o = {}) { const m = mesh(new T.CylinderGeometry(o.top ?? o.r ?? 0.5, o.r ?? 0.5, o.h ?? 1, 56, 1, !!o.open), this.mat(col(o.color, C.teal), shape(o))); if (o.open) m.material.side = T.DoubleSide; return this.add(m, o); },
  bowl(o = {}) { const r = o.r ?? 1, h = o.h ?? 0.7, w = o.thick ?? 0.07, P = [], n = 18, at = (k, s) => { const a = (k / n) * Math.PI / 2; P.push(new T.Vector2(Math.max(0, Math.sin(a) * (r - s)), h - Math.cos(a) * (h - s))); }; for (let i = 0; i <= n; i++) at(i, 0); for (let i = n; i >= 0; i--) at(i, w); return this.add(mesh(new T.LatheGeometry(P, 64), Object.assign(this.mat(col(o.color, C.teal), shape(o)), { side: T.DoubleSide })), o); }, // round at the bottom, open at the top
  cone(o = {}) { return this.add(mesh(new T.ConeGeometry(o.r ?? 0.5, o.h ?? 1, 56), this.mat(col(o.color, C.orange), shape(o))), o); },
  ring(o = {}) { return this.add(mesh(new T.TorusGeometry(o.r ?? 1, o.thick ?? 0.06, 20, 96), this.mat(col(o.color, C.yellow), shape(o))), o); }, // faces you; turn: [90, 0, 0] lays it flat
  disc(o = {}) { return this.add(mesh(new T.CylinderGeometry(o.r ?? 1, o.r ?? 1, o.h ?? 0.08, 72), this.mat(col(o.color, C.cream), shape(o))), o); },
  rod(o = {}) { const m = rod(o.from || [0, 0, 0], o.to || [0, 1, 0], o.r ?? 0.05, this.mat(col(o.color, C.steel), shape(o, { metal: o.metal ?? !o.color }))); m.set = (a, b) => placeRod(m, V(a), V(b)); return this.add(m, { in: o.in }); },
  arrow(o = {}) {
    const m = this.mat(col(o.color, C.red), shape(o, { glow: o.glow ?? (this.look.dark ? 0.9 : 0.25) })), r = o.r ?? 0.05, g = new T.Group(), shaft = new T.Mesh(new T.CylinderGeometry(r, r, 1, 20), m), head = new T.Mesh(new T.ConeGeometry(r * 2.9, r * 6.2, 28), m); g.add(shaft, head);
    g.set = (a, b) => { a = V(a); b = V(b); const d = b.clone().sub(a), l = d.length(), hl = Math.min(r * 6.2, l * 0.6); g.visible = l > 0.03; if (!g.visible) return g; d.divideScalar(l); placeRod(shaft, a, b.clone().addScaledVector(d, -hl * 0.9)); head.scale.setScalar(hl / (r * 6.2)); head.position.copy(b).addScaledVector(d, -hl / 2); head.quaternion.setFromUnitVectors(UP, d); g.userData.mid = a.clone().lerp(b, 0.5); return g; };
    g.set(o.from || [0, 0, 0], o.to || [0, 1, 0]); this.add(g, { in: o.in }); if (o.label) this.label({ mid: g }, o.label, { color: o.color, side: o.side }); return g;
  },
  measure(o = {}) { // a dimension line with its size written on it
    const m = this.mat(col(o.color, this.look.dark ? "#ffffff" : "#5b4a3a"), { glow: this.look.dark ? 0.6 : 0.05 }), g = new T.Group(), line = rod([0, 0, 0], [0, 1, 0], 0.014, m), a1 = new T.Mesh(new T.ConeGeometry(0.05, 0.14, 16), m), a2 = a1.clone(); g.add(line, a1, a2);
    g.set = (a, b) => { a = V(a); b = V(b); const d = b.clone().sub(a), l = d.length(); g.visible = l > 0.12; if (!g.visible) return g; d.divideScalar(l); placeRod(line, a, b); a1.position.copy(a).addScaledVector(d, 0.07); a1.quaternion.setFromUnitVectors(UP, d.clone().negate()); a2.position.copy(b).addScaledVector(d, -0.07); a2.quaternion.setFromUnitVectors(UP, d); g.userData.mid = a.clone().lerp(b, 0.5); return g; };
    g.set(o.from || [0, 0, 0], o.to || [0, 1, 0]); this.add(g, { in: o.in }); g.tag = this.label({ mid: g }, o.label || "", { side: o.side || "right" }); return g;
  },
  tube(o = {}) { const m = this.mat(col(o.color, C.orange), shape(o)), g = new T.Mesh(new T.BufferGeometry(), m), r = o.r ?? 0.06; g.set = (p) => { const c = new T.CatmullRomCurve3(p.map(V), !!o.closed, "catmullrom", 0.5); g.geometry.dispose(); g.geometry = new T.TubeGeometry(c, Math.max(24, p.length * 12), r, 14, !!o.closed); g.curve = c; return g; }; g.set(o.path || [[-1, 0, 0], [0, 0.5, 0], [1, 0, 0]]); return this.add(g, o); },
  rope(o = {}) { // follows its points exactly; its twist is tied to the rope, so you see it run
    const tex = K.only("rope", () => K.paint(64, 64, (g) => { g.fillStyle = "#e2b678"; g.fillRect(0, 0, 64, 64); g.lineWidth = 15; for (let i = -2; i < 4; i++) { g.strokeStyle = "#9c6b34"; g.lineWidth = 5; g.beginPath(); g.moveTo(-8, i * 32 - 4); g.lineTo(72, i * 32 + 36); g.stroke(); g.strokeStyle = "#f6d6a2"; g.lineWidth = 6; g.beginPath(); g.moveTo(-8, i * 32 + 10); g.lineTo(72, i * 32 + 50); g.stroke(); } }, { wrap: true }));
    const r = o.r ?? 0.045, m = this.mat("#fff", { rough: 0.85 }); m.map = tex; if (o.color) m.color.set(col(o.color)); const g = new T.Mesh(new T.BufferGeometry(), m);
    g.set = (p) => { g.geometry.dispose(); g.geometry = sweep(p.map(V), r); g.userData.ends = [V(p[0]), V(p[p.length - 1])]; return g; }; g.set(o.path || (o.from && o.to ? [o.from, o.to] : [[0, 0, 0], [0, 1, 0]])); return this.add(g, { in: o.in });
  },
  sign(text, o = {}) { // words on a small board in the scene
    const long = String(text).length, h = o.h ?? 0.5, w = o.w ?? Math.max(1.2, Math.min(2.4, 0.4 + long * 0.085)), tex = write(text, w, h, col(o.color, "#2a2118"), col(o.back, "#fff6e6")), m = this.mat("#fff", { rough: 0.8, map: tex }), g = bunch(mesh(softBox(w, h, 0.06, 0.03), m)); g.userData.words = true; return this.add(g, o);
  },
  /* ---------- many small things ---------- */
  dots(o = {}) { // at(i, t) gives each one's place, or null to hide it; scale(i, t) its size
    const n = Math.min(1500, o.count ?? 60), g = new T.InstancedMesh(new T.IcosahedronGeometry(1, 2), this.mat(col(o.color, C.yellow), shape(o, { glow: o.glow ?? (this.look.dark ? 1.6 : 0.4) })), n), M = new T.Matrix4(), q = new T.Quaternion(), p = new T.Vector3(), s = new T.Vector3(), size = o.size ?? 0.06; g.frustumCulled = false; g.userData.air = !!o.air; g.amount = 1; if (o.colors) { g.material.color.set("#fff"); if (g.material.emissive) g.material.emissive.set("#000"); const k = new T.Color(); for (let i = 0; i < n; i++) g.setColorAt(i, k.set(col(o.colors[i % o.colors.length]))); }
    const place = (t) => { for (let i = 0; i < n; i++) { const a = i < n * g.amount && g.visible ? o.at(i, t) : null, k = a ? (o.scale ? o.scale(i, t) : 1) * size : 0; p.set(a ? a[0] ?? a.x : 0, a ? a[1] ?? a.y : 0, a ? a[2] ?? a.z : 0); M.compose(p, q, s.setScalar(k)); g.setMatrixAt(i, M); } g.instanceMatrix.needsUpdate = true; };
    g.spread = () => { const e = g.instanceMatrix.array, ax = [[], [], []]; for (let i = 0; i < n; i++) if (e[i * 16] > 0) for (let j = 0; j < 3; j++) ax[j].push(e[i * 16 + 12 + j]); if (!ax[0].length) return null; const lo = [], hi = []; ax.forEach((a) => { a.sort((x, y) => x - y); lo.push(a[Math.floor(a.length * 0.05)] - size); hi.push(a[Math.ceil(a.length * 0.95) - 1] + size); }); return new T.Box3(new T.Vector3(...lo), new T.Vector3(...hi)); };
    if (typeof o.at !== "function") { const c = V(o.at); o = { ...o, at: (i) => [c.x + Math.sin(i * 12.9) * 0.8, c.y + Math.sin(i * 7.7) * 0.8, c.z + Math.sin(i * 3.3) * 0.8] }; }
    this.tick((t) => g.visible && place(t)); place(0); return this.add(g, { in: o.in });
  },
  flow(o = {}) { // things travelling along a path: current, blood, water, data, light
    let c; const n = o.count ?? 22, sp = o.spread ?? 0, jig = Array.from({ length: n }, () => [rnd() - 0.5, rnd() - 0.5, rnd() - 0.5]); let g = {}, run = 0, last = 0;
    const set = (p) => { c = new T.CatmullRomCurve3(p.map(V), !!o.closed, "catmullrom", o.sharp ? 0 : 0.5); c.arcLengthDivisions = 80; }; set(o.path || [[-2, 0, 0], [2, 0, 0]]);
    g = this.dots({ ...o, count: n, size: o.size ?? 0.07, at: (i, t) => { if (!i) { run += Math.max(0, Math.min(0.1, t - last)) * (g.speed ?? 1); last = t; } const L = c.getLength() || 1, u = ((((i / n) + (run * 1.2) / L) % 1) + 1) % 1, p = c.getPointAt(u); return [p.x + jig[i][0] * sp, p.y + jig[i][1] * sp, p.z + jig[i][2] * sp]; }, scale: (i) => 1 });
    g.speed = o.speed ?? 1; g.set = set; return g;
  },
  swirl(o = {}) { // a turning disk of dust, gas or rings
    const n = o.count ?? 320, [a, b] = Array.isArray(o.r) ? o.r : [0.8, o.r ?? 2], c = V(o.at), thick = o.thick ?? 0.12, q = Array.from({ length: n }, () => [Math.sqrt(mix(a * a, b * b, rnd())), rnd() * TAU, (rnd() - 0.5) * thick, 0.4 + rnd()]);
    const it = {}, g = this.dots({ ...o, at: undefined, count: n, size: o.size ?? 0.035, scale: (i) => q[i][3] * (o.scale || 1), in: undefined, ...{ at: (i, t) => { const [r, f, y] = q[i], w = f + (t * (it.speed ?? 1) * 1.4) / Math.pow(r, 1.5), k = it.squeeze ?? 1; return [Math.cos(w) * r * k, y * k, Math.sin(w) * r * k]; } } }); it.speed = o.speed ?? 1; it.squeeze = 1; for (const k of ["speed", "squeeze"]) Object.defineProperty(g, k, { get: () => it[k], set: (x) => (it[k] = x) }); g.position.copy(c); if (o.turn) g.rotation.set(...(Array.isArray(o.turn) ? o.turn : [o.turn, 0, 0]).map((d) => d * Math.PI / 180)); if (o.in) o.in.add(g); return g;
  },
  burst(o = {}) { // an explosion you can run by hand: go(0) nothing, go(1) all over
    const n = o.count ?? 90, reach = o.reach ?? 2.5, dir = Array.from({ length: n }, () => { const z = rnd() * 2 - 1, f = rnd() * TAU, s = Math.sqrt(1 - z * z); return [s * Math.cos(f), z, s * Math.sin(f), 0.35 + rnd() * 0.65]; }); let k = 0; const c = V(o.at);
    const g = this.dots({ ...o, at: undefined, count: n, size: o.size ?? 0.07, scale: (i) => (k <= 0 || k >= 1 ? 0 : Math.pow(1 - k, 0.7) * (0.5 + dir[i][3])), ...{ at: (i) => { const e = (1 - Math.pow(1 - k, 2.4)) * reach * dir[i][3]; return [dir[i][0] * e, dir[i][1] * e, dir[i][2] * e]; } } }); g.position.copy(c);
    const f = this.glow({ color: o.color ?? "#ffd27a", size: reach * 1.6 }); g.add(f); f.position.set(0, 0, 0); g.go = (x) => { k = clamp(x); g.visible = k > 0 && k < 1; f.power(k > 0 ? Math.exp(-k * 7) * 2.6 : 0); return g; }; g.go(0); return g;
  },
  glow(o = {}) { const m = new T.SpriteMaterial({ map: K.halo(), color: new T.Color(col(o.color, "#ffd27a")), transparent: true, opacity: 1, depthWrite: false, blending: this.look.dark ? T.AdditiveBlending : T.NormalBlending }), g = new T.Sprite(m); g.userData.air = true; g.scale.setScalar(o.size ?? 2); const base = m.color.clone(); g.power = (k) => { g.visible = k > 0.01; m.color.copy(base).multiplyScalar(this.look.dark ? k : 1); m.opacity = this.look.dark ? 1 : clamp(k * 0.8); return g; }; g.power(o.k ?? 0.8); return this.add(g, { at: o.at, in: o.in }); },
  beam(o = {}) { const g = new T.Group(), c = col(o.color, "#ffe08a"), w = o.width ?? 0.035, core = rod([0, 0, 0], [0, 1, 0], w, this.mat(c, { glow: this.look.dark ? 3 : 1.4 })), air = rod([0, 0, 0], [0, 1, 0], w * 3.2, new T.MeshBasicMaterial({ color: c, transparent: true, opacity: 0.16, depthWrite: false })); core.castShadow = false; g.add(core, air); g.set = (a, b) => { a = V(a); b = V(b); g.visible = a.distanceTo(b) > 0.01; placeRod(core, a, b); placeRod(air, a, b); return g; }; g.set(o.from || [0, 0, 0], o.to || [0, 2, 0]); return this.add(g, { in: o.in }); },
  wave(o = {}) { // a wave on its way from one place to another
    const a = V(o.from || [-2, 0, 0]), b = V(o.to || [2, 0, 0]), g = new T.Mesh(new T.BufferGeometry(), this.mat(col(o.color, C.yellow), shape(o, { glow: o.glow ?? (this.look.dark ? 1.8 : 0.4) }))), n = 90; Object.assign(g, { amp: o.amp ?? 0.3, len: o.length ?? 0.9, speed: o.speed ?? 1 }); g.userData.air = false;
    g.reach = 1; const side = o.flat ? new T.Vector3(0, 0, 1) : UP; this.tick((t) => { if (!g.visible) return; const p = []; for (let i = 0; i <= n; i++) { const u = (i / n) * g.reach, l = a.distanceTo(b), k = Math.sin(((u * l) / g.len - t * g.speed) * TAU) * g.amp * smooth(u * 8) * smooth((g.reach - u) * 8 + 0.02); p.push(a.clone().lerp(b, u).addScaledVector(side, k)); } g.geometry.dispose(); g.geometry = sweep(p, o.r ?? 0.03); }); g.set = (x, y) => { a.copy(V(x)); b.copy(V(y)); return g; };
    g.userData.bounds = new T.Box3().setFromPoints([a.clone().addScaledVector(side, -g.amp), b.clone().addScaledVector(side, g.amp), b]); return this.add(g, { in: o.in });
  },
  fabric(o = {}) { // space as a stretchy sheet: well(i, [x, z], depth, width) presses it down
    const w = o.w ?? 9, u = { wells: { value: Array.from({ length: 4 }, () => new T.Vector4(0, 0, 0, 1)) }, c: { value: new T.Color(col(o.color, "#5aa9ff")) }, n: { value: o.cells ?? 22 }, alpha: { value: 1 } };
    const m = new T.ShaderMaterial({ uniforms: u, transparent: true, side: T.DoubleSide, depthWrite: false, toneMapped: false, vertexShader: "uniform vec4 wells[4];varying vec2 q;varying float dip;void main(){vec3 p=position;dip=0.;for(int i=0;i<4;i++){float r=distance(p.xz,wells[i].xy)/wells[i].w;dip+=wells[i].z/sqrt(1.+r*r*3.);}p.y-=dip;q=uv;gl_Position=projectionMatrix*modelViewMatrix*vec4(p,1.);}",
      fragmentShader: "uniform vec3 c;uniform float n,alpha;varying vec2 q;varying float dip;void main(){vec2 g=q*n,d=fwidth(g),l=1.-smoothstep(d*.8,d*2.,abs(fract(g-.5)-.5));float a=max(l.x,l.y),e=1.-smoothstep(.36,.5,distance(q,vec2(.5)));gl_FragColor=vec4(c*(.7+dip*1.5),(a*.85+.05)*e*alpha);}" });
    const geo = new T.PlaneGeometry(w, w, 120, 120); geo.rotateX(-Math.PI / 2); const g = mesh(geo, m); g.userData.clear = true; g.userData.bounds = new T.Box3(new T.Vector3(-w * 0.34, -0.4, -w * 0.3), new T.Vector3(w * 0.34, 0, w * 0.3)); g.well = (i, at, depth, width = 1) => { u.wells.value[i].set(at[0], at[at.length - 1], depth, width); return g; }; g.drop = (x, z) => u.wells.value.reduce((s, q) => s - q.z / Math.sqrt(1 + (Math.pow(Math.hypot(x - q.x, z - q.y) / q.w, 2)) * 3), 0); g.sit = (it, [x, z], r = it.r ?? 0.2) => { it.position.set(x, g.drop(x, z) + r * 0.85, z).add(g.position); return it; }; return this.add(g, o);
  },
  bars(o = {}) { // amounts side by side: items [{ label, value, color }]
    const g = new T.Group(), n = o.items.length, w = o.w ?? 0.8, gap = 0.45, top = Math.max(...o.items.map((x) => x.value)) || 1, h = o.h ?? 3, pal = [C.blue, C.orange, C.green, C.violet, C.yellow]; g.bars = o.items.map((it, i) => { const b = mesh(softBox(w, 1, w, 0.06), this.mat(col(it.color, pal[i % 5]))), x = (i - (n - 1) / 2) * (w + gap); b.position.x = x; g.add(b); const tip = new T.Object3D(); g.add(tip); const set = (v) => { const y = Math.max(0.04, (v / top) * h); b.scale.y = y; b.position.y = y / 2; tip.position.set(x, y + 0.05, 0); }; set(it.value); const l = this.label(tip, it.label, { side: "top" }); return { set, label: l, tip }; }); g.set = (i, v) => g.bars[i].set(v); return this.add(g, o);
  },
});
const sweep = (K.sweep = (P, r, sides = 10) => { // a tube along exact points, its texture tied to length from the start
  P = P.filter((p, i) => !i || p.distanceToSquared(P[i - 1]) > 1e-8); if (P.length < 2) P = [P[0] || new T.Vector3(), (P[0] || new T.Vector3()).clone().add(new T.Vector3(0, 1e-3, 0))];
  const n = P.length, pos = new Float32Array(n * (sides + 1) * 3), nor = new Float32Array(pos.length), uv = new Float32Array(n * (sides + 1) * 2), idx = [], t = new T.Vector3(), a = new T.Vector3(), b = new T.Vector3(), d = new T.Vector3(); let len = 0;
  t.copy(P[1]).sub(P[0]).normalize(); a.set(0, 0, 1); if (Math.abs(t.z) > 0.9) a.set(1, 0, 0); a.addScaledVector(t, -a.dot(t)).normalize();
  for (let i = 0, k = 0, u = 0; i < n; i++) { if (i) len += P[i].distanceTo(P[i - 1]); t.copy(P[Math.min(n - 1, i + 1)]).sub(P[Math.max(0, i - 1)]).normalize(); a.addScaledVector(t, -a.dot(t)).normalize(); b.crossVectors(t, a); for (let j = 0; j <= sides; j++) { const f = (j / sides) * TAU; d.copy(a).multiplyScalar(Math.cos(f)).addScaledVector(b, Math.sin(f)); nor[k] = d.x; nor[k + 1] = d.y; nor[k + 2] = d.z; pos[k] = P[i].x + d.x * r; pos[k + 1] = P[i].y + d.y * r; pos[k + 2] = P[i].z + d.z * r; k += 3; uv[u++] = j / sides; uv[u++] = len / (r * 7); if (i < n - 1 && j < sides) { const q = i * (sides + 1) + j; idx.push(q, q + 1, q + sides + 1, q + 1, q + sides + 2, q + sides + 1); } } }
  const g = new T.BufferGeometry(); g.setAttribute("position", new T.BufferAttribute(pos, 3)); g.setAttribute("normal", new T.BufferAttribute(nor, 3)); g.setAttribute("uv", new T.BufferAttribute(uv, 2)); g.setIndex(idx); return g;
});
const FONT = 'ui-rounded, "SF Pro Rounded", system-ui, sans-serif';
const write = (K.write = (text, w, h, ink, back) => { let big = 0; const tex = K.paint(Math.round(512 * Math.min(1, w / h)), Math.round(512 * Math.min(1, h / w)), (g, W, H) => { // one line, or two or three when that lets the letters be bigger
  if (back) { g.fillStyle = back; g.fillRect(0, 0, W, H); } g.font = `700 100px ${FONT}`; const a = String(text).split(/\s+/).filter(Boolean), wide = (l) => g.measureText(l).width / 100; let best = null;
  for (let n = 1; n <= Math.min(3, a.length); n++) { const goal = wide(a.join(" ")) / n, L = [""]; a.forEach((s) => { const l = L[L.length - 1], t = l ? l + " " + s : s; if (l && L.length < n && wide(t) > goal * 1.12) L.push(s); else L[L.length - 1] = t; }); const f = Math.min(n === 1 ? H * 0.52 : (H * 0.8) / (L.length * 1.1), (W * 0.86) / Math.max(...L.map(wide))); if (!best || f > best.f * 1.1) best = { f, L }; }
  if (!best) return; const { f, L } = best; g.font = `700 ${f}px ${FONT}`; g.textAlign = "center"; g.textBaseline = "middle"; g.fillStyle = ink; L.forEach((l, i) => g.fillText(l, W / 2, H / 2 + (i - (L.length - 1) / 2) * f * 1.1 + f * 0.04)); big = f / H; }); return Object.assign(tex, { big, tall: h, words: String(text) }); });
K.lathe = lathe; K.own = own; K.placeRod = placeRod;
})();
