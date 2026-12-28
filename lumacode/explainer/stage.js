/* The explainer kit, part 1: light, camera and drawing. Part 2 is props.js (things to put on a stage), part 3 is page.js
   (chapters, controls, labels, quiz). Three.js r160 is loaded before it. A stage is one chapter's scene. */
(() => {
"use strict";
const T = THREE, X = (window.X = {}), K = (X._ = {});
const TAU = Math.PI * 2;
const clamp = (x, a = 0, b = 1) => Math.min(b, Math.max(a, x)), mix = (a, b, k) => a + (b - a) * k;
const smooth = (x) => { x = clamp(x); return x * x * (3 - 2 * x); };
Object.assign(X, {
  clamp, mix, smooth, TAU,
  part: (v, a = 0, b = 1) => smooth((v - a) / (b - a || 1e-6)),       // how far v has come from a to b, 0 to 1, eased
  loop: (t, seconds = 2) => (((t / seconds) % 1) + 1) % 1,              // 0 to 1, again and again
  wave: (t, seconds = 2) => Math.sin((t / seconds) * TAU),              // -1 to 1 and back
  bounce: (x) => { x = clamp(x); const n = 7.5625, d = 2.75; return x < 1 / d ? n * x * x : x < 2 / d ? n * (x -= 1.5 / d) * x + 0.75 : x < 2.5 / d ? n * (x -= 2.25 / d) * x + 0.9375 : n * (x -= 2.625 / d) * x + 0.984375; },
  mixAt: (a, b, k) => V(a).lerp(V(b), k),
});
let seed = 7; const rnd = () => { seed = (seed + 0x6d2b79f5) | 0; let t = Math.imul(seed ^ (seed >>> 15), 1 | seed); t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t; return ((t ^ (t >>> 14)) >>> 0) / 4294967296; };
X.rand = (a = 1, b) => (b === undefined ? rnd() * a : a + rnd() * (b - a));
const V = (K.V = (a) => a && a.isVector3 ? a.clone() : Array.isArray(a) ? new T.Vector3(+a[0] || 0, +a[1] || 0, +a[2] || 0) : a && a.isObject3D ? a.getWorldPosition(new T.Vector3()) : a && typeof a === "object" ? new T.Vector3(+a.x || 0, +a.y || 0, +a.z || 0) : new T.Vector3());
/* position.set([x, y, z]) and scale.set(2) are natural to write; Three turns them into no place at all, without a word. */
{ const P = T.Vector3.prototype, set = P.set; P.set = function (x, y, z) { return y !== undefined || x === undefined ? set.call(this, x, y, z) : typeof x === "number" ? set.call(this, x, x, x) : this.copy(V(x)); }; const E = T.Euler.prototype, turn = E.set; E.set = function (x, y, z, o) { return Array.isArray(x) ? turn.call(this, +x[0] || 0, +x[1] || 0, +x[2] || 0) : turn.call(this, x, y, z, o); }; }
K.rnd = rnd; K.reseed = (n) => { seed = n | 0; };

/* ---------- looks: the light, the air and the ground of a scene ---------- */
K.LOOKS = {
  studio: { dark: 0, top: "#fffaf2", bottom: "#eed9bd", glow: "#ffffff", gk: 0.35, floor: "shadow", shade: "#7a4d22", env: "day", envK: 0.75, key: ["#fff0d9", 2.6], fill: ["#cfe2ff", 0.5], rim: ["#ffffff", 0.7], bloom: 0.1, over: 1.6, ink: "#2a2118", card: "#fffdf9", accent: "#e2571e" },
  sky: { dark: 0, top: "#4aa5ee", bottom: "#bfe1f8", glow: "#fff6dd", gk: 0.3, floor: "#8dbb70", shade: "#24501c", env: "day", envK: 0.7, key: ["#fff3d6", 3], fill: ["#bfe0ff", 0.7], rim: ["#ffffff", 0.5], bloom: 0.1, over: 1.6, ink: "#15304a", card: "#ffffff", accent: "#e2571e" },
  lab: { dark: 1, top: "#0c1a3c", bottom: "#050a1a", glow: "#1d5fa8", gk: 0.55, floor: "", env: "dark", envK: 0.8, key: ["#eef4ff", 2.3], fill: ["#5b7cff", 0.6], rim: ["#58d6ff", 2.2], white: 0.72, bloom: 0.55, over: 0.95, dust: 1, ink: "#eef4ff", card: "#0d1732", accent: "#ffb347" },
  space: { dark: 1, top: "#03040c", bottom: "#03040c", glow: "#1b2350", gk: 0.0, stars: 1, floor: "", env: "dark", envK: 0.16, key: ["#fff3dd", 3.1], fill: ["#34408a", 0.35], rim: ["#7fb4ff", 0.9], bloom: 0.42, over: 0.95, ink: "#f1f3ff", card: "#0b0e20", accent: "#ffb454" },
  dusk: { dark: 1, top: "#171a45", bottom: "#e07a52", glow: "#ffb27a", gk: 0.35, floor: "#2c2440", shade: "#0b0716", env: "dark", envK: 0.9, key: ["#ffc79a", 2.4], fill: ["#6a6cff", 0.8], rim: ["#ff9d6b", 1.4], white: 0.72, bloom: 0.45, over: 1.0, ink: "#fff3ea", card: "#1b1838", accent: "#ffb454" },
  sea: { dark: 1, top: "#1687b8", bottom: "#03223f", glow: "#46c7e0", gk: 0.45, floor: "", env: "dark", envK: 1.0, key: ["#dff8ff", 2.4], fill: ["#1c7fc0", 0.9], rim: ["#7df0ff", 1.2], white: 0.72, bloom: 0.35, over: 1.0, dust: 1, ink: "#eafaff", card: "#062a48", accent: "#ffcf5c" },
};

/* The studio comes in soft colours, one after another through a page. */
Object.entries({ sand: ["#f9ead0", "#eccf9f", "#fff6e2", "#8a5a2a"], ice: ["#dcf0f8", "#a9d6e8", "#f4fcff", "#2f6c86"], blush: ["#fde3d8", "#f4b9a4", "#fff3ec", "#94452c"], mint: ["#def3e0", "#abdab7", "#f6fff4", "#2f7550"], butter: ["#fff2c4", "#f8d679", "#fffbe6", "#8a6413"], lilac: ["#ebe4fa", "#c6b5ec", "#fbf8ff", "#5a4690"] }).forEach(([k, [top, bottom, glow, shade]]) => { K.LOOKS[k] = { ...K.LOOKS.studio, top, bottom, glow, shade }; });
/* What s.sky(name, 0 to 1) turns the air and the light into while the control moves. */
K.SKIES = {
  day: K.LOOKS.sky, sunset: { top: "#46529a", bottom: "#ff9b52", glow: "#ffd28c", gk: 0.6, floor: "#6d7a45", key: ["#ffb27a", 2.2], fill: ["#8f7cff", 0.6], rim: ["#ff8a4a", 1.2] }, night: { top: "#050817", bottom: "#1a2c5c", glow: "#22356e", gk: 0.2, stars: 0.85, floor: "#1c3a3a", key: ["#a9c1ff", 1.0], fill: ["#3a4d9a", 0.5], rim: ["#8fb0ff", 0.9] },
  space: { ...K.LOOKS.space, floor: "#0b1020" }, storm: { top: "#3c4753", bottom: "#8b97a1", glow: "#a9b4bd", gk: 0.2, floor: "#5b6c57", key: ["#dfe6ee", 1.3], fill: ["#8fa0b5", 0.5], rim: ["#ffffff", 0.3] }, deep: { top: "#07405f", bottom: "#01070f", glow: "#0b4f74", gk: 0.25, floor: "#08222e", key: ["#8fd8ff", 1.2], fill: ["#0f4f7a", 0.6], rim: ["#5fd0ff", 0.8] },
};
K.TINTS = ["sand", "ice", "blush", "mint", "butter", "lilac"];
/* The lab's deep colours do the same. */
Object.entries({ night: ["#0c1a3c", "#050a1a", "#1d5fa8", "#58d6ff", "#0d1732"], plum: ["#24103c", "#0d0518", "#7a3fb0", "#d79bff", "#201033"], lagoon: ["#07303a", "#021217", "#14909a", "#6ff0ea", "#08252c"], wine: ["#360f26", "#13040d", "#a83560", "#ff9dbd", "#2b0d1f"], moss: ["#0c3024", "#03120c", "#239164", "#8ff5c0", "#0b271d"], indigo: ["#1a1650", "#080620", "#4d43c4", "#a3a0ff", "#151240"] }).forEach(([k, [top, bottom, glow, rim, card]]) => { K.LOOKS[k] = { ...K.LOOKS.lab, top, bottom, glow, rim: [rim, 2.2], card }; });
K.DEEPS = ["night", "plum", "lagoon", "wine", "moss", "indigo"];

/* ---------- renderer ---------- */
const canvas = (K.canvas = document.createElement("canvas")); canvas.id = "stage"; canvas.setAttribute("aria-hidden", "true");
let R; try { R = K.R = new T.WebGLRenderer({ canvas, antialias: false, alpha: false, powerPreference: "high-performance", stencil: false }); } catch (e) { K.dead = String(e); }
if (R) { R.shadowMap.enabled = true; R.shadowMap.type = T.PCFSoftShadowMap; R.autoClear = false; R.info.autoReset = false; }
const TYPE = R && (R.extensions.has("EXT_color_buffer_float") || R.extensions.has("EXT_color_buffer_half_float")) ? T.HalfFloatType : T.UnsignedByteType;

const NOISE = (K.NOISE = `
float h1(vec3 p){p=fract(p*.3183099+.1);p*=17.;return fract(p.x*p.y*p.z*(p.x+p.y+p.z));}
float vn(vec3 x){vec3 i=floor(x),f=fract(x);f=f*f*(3.-2.*f);
 return mix(mix(mix(h1(i),h1(i+vec3(1,0,0)),f.x),mix(h1(i+vec3(0,1,0)),h1(i+vec3(1,1,0)),f.x),f.y),mix(mix(h1(i+vec3(0,0,1)),h1(i+vec3(1,0,1)),f.x),mix(h1(i+vec3(0,1,1)),h1(i+vec3(1,1,1)),f.x),f.y),f.z);}
float fbm(vec3 p){float a=.5,s=0.;for(int i=0;i<5;i++){s+=a*vn(p);p=p*2.03+vec3(1.7,9.2,3.1);a*=.5;}return s;}`);
const PASS = "varying vec2 uv_;void main(){uv_=uv;gl_Position=vec4(position.xy,0.,1.);}";
const quad = new T.Mesh(new T.PlaneGeometry(2, 2)), flat = new T.Scene(), eye = new T.Camera(); quad.frustumCulled = false; flat.add(quad);
const pass = (frag, uniforms) => new T.ShaderMaterial({ vertexShader: PASS, fragmentShader: "varying vec2 uv_;" + frag, uniforms, depthTest: false, depthWrite: false, toneMapped: false });
const draw = (m, to) => { quad.material = m; R.setRenderTarget(to || null); R.render(flat, eye); };

const down = pass(`uniform sampler2D a;uniform vec2 px;uniform float over,first;
vec3 s(vec2 o){return min(texture2D(a,uv_+o*px).rgb,vec3(24.));}
void main(){vec3 c=s(vec2(0))*.125+(s(vec2(-2,-2))+s(vec2(2,-2))+s(vec2(-2,2))+s(vec2(2,2)))*.03125+(s(vec2(0,-2))+s(vec2(0,2))+s(vec2(-2,0))+s(vec2(2,0)))*.0625+(s(vec2(-1,-1))+s(vec2(1,-1))+s(vec2(-1,1))+s(vec2(1,1)))*.125;
if(first>.5){float l=max(c.r,max(c.g,c.b));c*=smoothstep(over*.75,over*1.5,l);}gl_FragColor=vec4(c,1.);}`, { a: { value: null }, px: { value: new T.Vector2() }, over: { value: 1 }, first: { value: 0 } });
const up = pass(`uniform sampler2D a;uniform vec2 px;void main(){vec3 c=texture2D(a,uv_).rgb*4.;
c+=(texture2D(a,uv_+px*vec2(-1,0)).rgb+texture2D(a,uv_+px*vec2(1,0)).rgb+texture2D(a,uv_+px*vec2(0,-1)).rgb+texture2D(a,uv_+px*vec2(0,1)).rgb)*2.;
c+=texture2D(a,uv_+px*vec2(-1,-1)).rgb+texture2D(a,uv_+px*vec2(1,-1)).rgb+texture2D(a,uv_+px*vec2(-1,1)).rgb+texture2D(a,uv_+px*vec2(1,1)).rgb;gl_FragColor=vec4(c/16.,1.);}`, { a: { value: null }, px: { value: new T.Vector2() } });
up.blending = T.CustomBlending; up.blendSrc = T.OneFactor; up.blendDst = T.OneFactor; up.transparent = true;
const finish = pass(`uniform sampler2D a,b,old;uniform float bloom,fade,vig,day;
vec3 clean(vec3 c){float x=min(c.r,min(c.g,c.b)),o=x<.08?x-6.25*x*x:.04;c-=o;float p=max(c.r,max(c.g,c.b));if(p<.76)return c;float n=1.-.0576/(p-.52);c*=n/p;return mix(c,vec3(n),1.-1./(.15*(p-n)+1.));}
vec3 aces(vec3 x){x*=.82;return clamp((x*(2.51*x+.03))/(x*(2.43*x+.59)+.14),0.,1.);}
vec3 film(vec3 c){return mix(c*12.92,1.055*pow(max(c,vec3(.0031308)),vec3(1./2.4))-.055,step(.0031308,c));}
void main(){vec3 c=texture2D(a,uv_).rgb+texture2D(b,uv_).rgb*bloom;vec2 q=uv_-.5;c*=1.-vig*smoothstep(.25,1.,dot(q,q)*2.);
c=film(day>.5?clean(c):aces(c));if(fade>0.){vec2 z=(uv_-.5)*(1.-.06*(1.-fade))+.5;c=mix(c,texture2D(old,z).rgb,smoothstep(0.,1.,fade));}
float n=fract(sin(dot(gl_FragCoord.xy,vec2(12.9898,78.233)))*43758.5453);gl_FragColor=vec4(c+(n-.5)/255.,1.);}`,
  { a: { value: null }, b: { value: null }, old: { value: null }, bloom: { value: 0.4 }, fade: { value: 0 }, vig: { value: 0.3 }, day: { value: 0 } });

let main, mips = [], old, W = 1, H = 1, ratio = Math.min(2, window.devicePixelRatio || 1);
K.size = (w, h) => {
  if (!R) return; W = Math.max(2, w); H = Math.max(2, h); R.setPixelRatio(ratio); R.setSize(W, H, false);
  const pw = Math.round(W * ratio), ph = Math.round(H * ratio), rt = (x, y, o) => new T.WebGLRenderTarget(x, y, { type: TYPE, depthBuffer: false, ...o });
  [main, old, ...mips].forEach((m) => m && m.dispose());
  main = rt(pw, ph, { depthBuffer: true, samples: 4 }); old = rt(pw, ph, { type: T.UnsignedByteType });
  mips = []; for (let i = 1, x = pw, y = ph; i <= 6; i++) { x = Math.max(2, x >> 1); y = Math.max(2, y >> 1); mips.push(rt(x, y)); }
};
K.slower = () => { if (ratio > 0.8) { ratio = Math.max(0.75, ratio * 0.75); K.size(W, H); return true; } };
K.ratio = () => ratio;

/* One picture: the stage in full light range, then its glow, then film. fade 1 shows the picture kept by K.keep(). */
K.render = (st, fade = 0) => {
  const L = st.look, u = finish.uniforms;
  R.info.reset(); R.setRenderTarget(main); R.clear(); R.render(st.scene, st.camera);
  down.uniforms.over.value = L.over; let from = main;
  mips.forEach((m, i) => { down.uniforms.a.value = from.texture; down.uniforms.px.value.set(1 / from.width, 1 / from.height); down.uniforms.first.value = i ? 0 : 1; draw(down, m); from = m; });
  for (let i = mips.length - 1; i > 0; i--) { up.uniforms.a.value = mips[i].texture; up.uniforms.px.value.set(1 / mips[i].width, 1 / mips[i].height); draw(up, mips[i - 1]); }
  u.a.value = main.texture; u.b.value = mips[0].texture; u.old.value = old.texture; u.bloom.value = L.bloom; u.vig.value = L.dark ? 0.35 : 0.05; u.day.value = L.dark ? 0 : 1; u.fade.value = fade;
  draw(finish, null);
};
K.keep = () => { finish.uniforms.fade.value = 0; finish.uniforms.old.value = null; if (main) draw(finish, old); }; // a picture can't be read while it is being drawn: with old still set, every change of chapter flashed black

/* ---------- skies ---------- */
const STARS = `${NOISE}
vec3 grid(vec3 d,float n,float some,float r){vec3 i=floor(d*n);vec3 c=vec3(0);float k=h1(i+.5);if(k<some){vec3 o=vec3(h1(i+3.1),h1(i+7.7),h1(i+11.3))*.5+.25;vec3 s=normalize(i+o);float a=length(cross(d,s));
 float m=pow(h1(i+17.),5.);vec3 tint=mix(vec3(1.,.78,.55),vec3(.62,.78,1.),h1(i+23.));c=tint*(exp(-a*a/(r*r))*(.35+5.*m));}return c;}
vec3 heavens(vec3 d){vec3 c=grid(d,26.,.10,.0016)+grid(d.yzx,58.,.10,.0011)+grid(d.zxy,110.,.12,.0008)*.8;
 float band=exp(-pow(dot(d,normalize(vec3(.35,.86,-.36)))*2.6,2.));float n=fbm(d*3.2+4.),m=fbm(d*7.+n*2.);
 c+=band*(vec3(.09,.075,.13)*m*m*1.7+vec3(.05,.07,.13)*n*.35)*smoothstep(.25,.9,n+m*.45);
 c+=vec3(.10,.02,.12)*pow(fbm(d*2.1+9.),4.)*1.4+vec3(.0,.05,.09)*pow(fbm(d*1.7+21.),4.)*1.3;return c+vec3(.0022,.0028,.007);}`;
let cube;
K.heavens = () => { // one starry sky for the whole page, kept as a cube so a black hole can bend it
  if (cube || !R) return cube && cube.texture;
  cube = new T.WebGLCubeRenderTarget(1024, { type: TYPE, generateMipmaps: false });
  const s = new T.Scene(); s.add(new T.Mesh(new T.SphereGeometry(5, 48, 32), new T.ShaderMaterial({ side: T.BackSide, depthWrite: false, toneMapped: false, vertexShader: "varying vec3 d;void main(){d=position;gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.);}", fragmentShader: `varying vec3 d;${STARS} void main(){gl_FragColor=vec4(heavens(normalize(d)),1.);}` })));
  new T.CubeCamera(0.1, 20, cube).update(R, s); return cube.texture;
};
const skyOf = (L) => {
  const m = new T.Mesh(new T.SphereGeometry(1, 48, 24), new T.ShaderMaterial({ side: T.BackSide, depthWrite: false, depthTest: false, toneMapped: false,
    uniforms: { top: { value: new T.Color(L.top) }, bottom: { value: new T.Color(L.bottom) }, glow: { value: new T.Color(L.glow) }, gk: { value: L.gk }, mid: { value: new T.Vector2(0.5, 0.5) }, res: { value: new T.Vector2(1, 1) }, stars: { value: L.stars ? 1 : 0 }, cube: { value: L.stars ? K.heavens() : null } },
    vertexShader: "varying vec3 d;void main(){d=position;vec4 p=projectionMatrix*vec4(mat3(viewMatrix)*position,1.);gl_Position=p.xyww;}",
    fragmentShader: `varying vec3 d;uniform vec3 top,bottom,glow;uniform float gk,stars;uniform vec2 mid,res;uniform samplerCube cube;
void main(){vec3 n=normalize(d);vec3 c=mix(bottom,top,smoothstep(-.32,.6,n.y));vec2 q=(gl_FragCoord.xy/res-mid)*vec2(res.x/res.y,1.);c=mix(c,glow,gk*exp(-dot(q,q)*3.2));
if(stars>.003){vec3 s=textureCube(cube,vec3(-n.x,n.y,n.z)).rgb;c=stars>.999?s:c+s*stars*stars;}gl_FragColor=vec4(c,1.);}` }));
  m.frustumCulled = false; m.renderOrder = -1000; m.userData.air = true; return m;
};
const envs = {};
const envOf = (kind) => { // what shiny things reflect: soft boxes of light in a room
  if (envs[kind] || !R) return envs[kind]; const s = new T.Scene(), g = new T.PMREMGenerator(R), day = kind === "day";
  const box = (w, h, at, c, k) => { const m = new T.Mesh(new T.PlaneGeometry(w, h), new T.MeshBasicMaterial({ color: new T.Color(c).multiplyScalar(k), side: T.DoubleSide })); m.position.set(...at); m.lookAt(0, 0, 0); s.add(m); };
  s.add(new T.Mesh(new T.SphereGeometry(20, 32, 16), new T.ShaderMaterial({ side: T.BackSide, vertexShader: "varying vec3 d;void main(){d=position;gl_Position=projectionMatrix*modelViewMatrix*vec4(position,1.);}", fragmentShader: `varying vec3 d;void main(){float y=normalize(d).y;gl_FragColor=vec4(${day ? "mix(vec3(.62,.5,.4),vec3(.95,.97,1.),smoothstep(-.5,.6,y))" : "mix(vec3(.02,.03,.07),vec3(.10,.16,.32),smoothstep(-.4,.8,y))"},1.);}` })));
  if (day) { box(9, 5, [5, 9, 6], "#fff6e8", 6); box(6, 8, [-10, 3, 3], "#dcebff", 2.6); box(10, 2, [0, 5, -10], "#ffffff", 3); }
  else { box(7, 3, [4, 9, 5], "#ffffff", 7); box(3, 9, [-10, 2, -2], "#4fc4ff", 4.5); box(3, 8, [10, 1, -4], "#8a6bff", 3); box(12, 3, [-2, 3, 12], "#d6e4ff", 1.5); }
  const e = g.fromScene(s, 0.035).texture; g.dispose(); return (envs[kind] = e);
};

/* ---------- a stage ---------- */
/* How far things reach in 42 directions: a close outline for the camera, where a box would leave too much air. */
const WAYS = []; for (let i = 0; i < 42; i++) { const y = 1 - (2 * (i + 0.5)) / 42, r = Math.sqrt(1 - y * y), a = i * 2.39996; WAYS.push(new T.Vector3(Math.cos(a) * r, y, Math.sin(a) * r)); }
class Outline extends T.Box3 {
  constructor() { super(); this.far = WAYS.map(() => -Infinity); this.pts = WAYS.map(() => null); }
  union(b) { super.union(b); const p = new T.Vector3(); for (let i = 0; i < 8; i++) { p.set(i & 1 ? b.max.x : b.min.x, i & 2 ? b.max.y : b.min.y, i & 4 ? b.max.z : b.min.z); for (let j = 0; j < 42; j++) { const d = p.dot(WAYS[j]); if (d > this.far[j]) { this.far[j] = d; this.pts[j] = p.clone(); } } } return this; }
  intersect(b) { super.intersect(b); this.pts.forEach((p) => p && p.clamp(b.min, b.max)); return this; }
}
K.Outline = Outline;
class Stage {
  constructor(look, free) {
    this.look = { ...K.LOOKS.studio, ...(typeof look === "object" ? { ...K.LOOKS[look.base || "studio"], ...look } : K.LOOKS[look] || {}) };
    const L = this.look; this.scene = new T.Scene(); this.root = new T.Group(); this.scene.add(this.root); this.camera = new T.PerspectiveCamera(30, 1, 0.1, 500);
    this.labels = []; this.ticks = []; this.view = {}; this.focus = { k: 1, at: null }; this.now = { k: 1, at: new T.Vector3() }; this.turn = { az: 0, el: 0 }; this.t = 0; this.free = free;
    if (!R) return;
    this.scene.environment = envOf(L.env); this.dome = skyOf(L); this.scene.add(this.dome);
    const light = (c, at, k = 1) => { const d = new T.DirectionalLight(c[0], c[1] * k); d.position.set(...at); this.scene.add(d, d.target); return d; };
    this.key = light(L.key, [4, 7, 6]); this.fill = light(L.fill, [-6, 2, 4]); this.rim = light(L.rim, [-3, 4, -7]);
    if (L.floor) { this.key.castShadow = true; this.key.shadow.mapSize.set(2048, 2048); this.key.shadow.bias = -0.0004; this.key.shadow.normalBias = 0.03; this.key.shadow.radius = 5; }
    if (L.dust) this.dust = this.motes();
  }
  add(o, opts = {}) { // every thing on the stage comes through here: at, turn (degrees), size, in (a group)
    if (opts.at) o.position.copy(V(opts.at)); if (opts.turn !== undefined) { const r = Array.isArray(opts.turn) ? opts.turn : [0, opts.turn, 0]; o.rotation.set(...r.map((d) => (+d || 0) * Math.PI / 180)); }
    if (opts.size !== undefined && typeof opts.size === "number") o.scale.setScalar(opts.size); if (opts.name) o.name = opts.name;
    o.traverse((m) => { if (m.isMesh && m.castShadow === false && !m.userData.air && !(m.material && (m.material.transparent || m.material.isShaderMaterial))) { m.castShadow = m.receiveShadow = true; } });
    (opts.in && opts.in.isObject3D ? opts.in : this.root).add(o); return o;
  }
  group(opts = {}) { return this.add(new T.Group(), opts); }
  tick(f) { this.ticks.push(f); return f; }
  motes() { const n = 160, g = new T.BufferGeometry(), p = new Float32Array(n * 3); for (let i = 0; i < n * 3; i++) p[i] = rnd() * 2 - 1; g.setAttribute("position", new T.BufferAttribute(p, 3));
    const m = new T.Points(g, new T.PointsMaterial({ color: new T.Color(this.look.rim[0]), size: 0.035, map: K.dot(), transparent: true, opacity: 0.35, depthWrite: false, blending: T.AdditiveBlending })); m.userData.air = true; m.frustumCulled = false; this.scene.add(m); return m; }
  sky(name, k = 1) { if (!K.SKIES[name]) throw new Error(`there is no sky "${name}"; there are ${Object.keys(K.SKIES).join(", ")}`); (this.mood = this.mood || {})[name] = clamp(+k || 0); return this; }
  air() { // the look's own sky and light, taken towards each sky asked for
    if (!this.dome) return; const L = this.look, c = (x) => new T.Color(x), u = this.dome.material.uniforms, A = { top: c(L.top), bottom: c(L.bottom), glow: c(L.glow), floor: c(L.floor && L.floor !== "shadow" ? L.floor : "#777777"), gk: L.gk, stars: L.stars ? 1 : 0, lights: [L.key, L.fill, L.rim].map(([x, y]) => [c(x), y]) };
    for (const [n, k] of Object.entries(this.mood)) { const M = K.SKIES[n]; for (const p of ["top", "bottom", "glow", "floor"]) A[p].lerp(c(M[p]), k); A.gk = mix(A.gk, M.gk, k); A.stars = mix(A.stars, M.stars || 0, k); [M.key, M.fill, M.rim].forEach(([x, y], i) => { A.lights[i][0].lerp(c(x), k); A.lights[i][1] = mix(A.lights[i][1], y, k); }); }
    for (const p of ["top", "bottom", "glow"]) u[p].value.copy(A[p]); u.gk.value = A.gk; u.stars.value = A.stars; if (A.stars > 0.003 && !u.cube.value) u.cube.value = K.heavens();
    [this.key, this.fill, this.rim].forEach((l, i) => { l.color.copy(A.lights[i][0]); l.intensity = A.lights[i][1]; }); if (this.ground && L.floor !== "shadow") this.ground.material.color.copy(A.floor);
  }
  zoom(k = 1, at = null) { this.focus.k = k; this.focus.at = at; }       // called every frame by a scene that moves in on something

  /* The box round everything that matters, over the whole range of the control, so nothing leaves the picture. */
  extent(into = new T.Box3(), from) {
    if (!from) this.scene.updateMatrixWorld(true); const b = new T.Box3();
    const walk = (o) => { if (!o.visible || o.userData.air || isNaN(o.matrixWorld.elements[12])) return; if (o.spread) { const r = o.spread(); if (r) into.union(r.applyMatrix4(o.matrixWorld)); return; } if (o.userData.round) { const s = o.userData.round * o.matrixWorld.getMaxScaleOnAxis() * 2; b.setFromCenterAndSize(new T.Vector3().setFromMatrixPosition(o.matrixWorld), new T.Vector3(s, s, s)); into.union(b); return; } if (o.userData.bounds) { b.copy(o.userData.bounds).applyMatrix4(o.matrixWorld); into.union(b); return; }
      if (o.isMesh || o.isLine || o.isPoints) { b.setFromObject(o, false); if (o.isInstancedMesh || !o.children.length) { if (!b.isEmpty() && isFinite(b.min.x)) into.union(b); } else { const g = o.geometry; if (!g.boundingBox) g.computeBoundingBox(); b.copy(g.boundingBox).applyMatrix4(o.matrixWorld); into.union(b); } }
      o.children.forEach(walk); };
    walk(from || this.root); return into;
  }
  frame(b) { // set the camera for that box
    if (b.isEmpty()) b.set(new T.Vector3(-2, 0, -1), new T.Vector3(2, 3, 1)); this.bounds = b; this.pts = b.pts && b.pts[0] ? b.pts : Array.from({ length: 8 }, (_, i) => new T.Vector3(i & 1 ? b.max.x : b.min.x, i & 2 ? b.max.y : b.min.y, i & 4 ? b.max.z : b.min.z)); const c = b.getCenter(new T.Vector3()), s = b.getSize(new T.Vector3()); this.mid = c; this.radius = Math.max(0.5, s.length() / 2);
    const L = this.look; if (L.floor && R) {
      const y = Math.min(0, b.min.y) - 0.002; if (!this.ground) {
        if (L.floor === "shadow") this.ground = new T.Mesh(new T.PlaneGeometry(1, 1), new T.ShadowMaterial({ color: L.shade, opacity: 0.32 }));
        else { this.ground = new T.Mesh(new T.CircleGeometry(0.5, 96), new T.MeshStandardMaterial({ color: L.floor, roughness: 1, transparent: true, alphaMap: K.fadeOut(), envMapIntensity: 0.4 })); }
        this.ground.rotation.x = -Math.PI / 2; this.ground.receiveShadow = true; this.ground.userData.air = true; this.ground.renderOrder = -900; this.scene.add(this.ground);
      } this.ground.position.set(c.x, y, c.z); this.ground.scale.setScalar(L.floor === "shadow" ? this.radius * 14 : this.radius * 16 + 20);
    }
    const r = this.radius * 1.25, k = this.key; if (k) { k.position.copy(c).add(new T.Vector3(0.45, 0.95, 0.75).normalize().multiplyScalar(r * 3)); k.target.position.copy(c); const q = k.shadow.camera; q.left = q.bottom = -r; q.right = q.top = r; q.near = r * 0.5; q.far = r * 6; q.updateProjectionMatrix();
      this.fill.position.copy(c).add(new T.Vector3(-6, 2, 4)); this.fill.target.position.copy(c); this.rim.position.copy(c).add(new T.Vector3(-3, 4, -7)); this.rim.target.position.copy(c); }
    this.now.at.copy(c); this.fit = null;
  }
  aim(dt = 0, calm = false) { // camera for the free part of the window (what the card leaves), with the reader's own turn and a slow sway
    const f = this.free(), cam = this.camera, v = this.view, L = this.look; const base = [v.from !== undefined && !Array.isArray(v.from) ? +v.from : 24, v.up !== undefined ? +v.up : L.floor ? 13 : 12];
    if (Array.isArray(v.from)) { const d = V(v.from); base[0] = Math.atan2(d.x, d.z) * 180 / Math.PI; base[1] = Math.atan2(d.y, Math.hypot(d.x, d.z)) * 180 / Math.PI; }
    const sway = calm ? 0 : 1, az = (base[0] + this.turn.az + sway * Math.sin(this.t * 0.22) * 5) * Math.PI / 180, el = clamp(base[1] + this.turn.el + sway * Math.sin(this.t * 0.31) * 1.2, L.floor ? 1 : -80, 84) * Math.PI / 180;
    const dir = new T.Vector3(Math.sin(az) * Math.cos(el), Math.sin(el), Math.cos(az) * Math.cos(el)); cam.aspect = f.W / f.H; cam.fov = 30; const tan = Math.tan(cam.fov * Math.PI / 360);
    const key = [f.W, f.H, f.x, f.y, f.w, f.h, base[0], base[1]].join(); if (!this.fit || this.fit.key !== key) { // how far back every corner of the box fits the free rectangle
      const right = new T.Vector3(Math.cos(base[0] * Math.PI / 180), 0, -Math.sin(base[0] * Math.PI / 180)), e = base[1] * Math.PI / 180, d0 = new T.Vector3(Math.sin(base[0] * Math.PI / 180) * Math.cos(e), Math.sin(e), Math.cos(base[0] * Math.PI / 180) * Math.cos(e)), upv = new T.Vector3().crossVectors(d0, right);
      const hx = (f.w / f.H) * tan * 0.9, hy = (f.h / f.H) * tan * 0.88; let lo = 0; const q = new T.Vector3(), mid = this.mid, P = this.pts.map((p) => { q.copy(p).sub(mid); return [q.dot(right), q.dot(upv), q.dot(d0)]; });
      for (const p of P) lo = Math.max(lo, p[2] + Math.abs(p[0]) / hx, p[2] + Math.abs(p[1]) / hy);
      let cx = 0, cy = 0; for (let n = 0; n < 6; n++) { let x0 = 9, x1 = -9, y0 = 9, y1 = -9; for (const p of P) { const z = lo - p[2]; x0 = Math.min(x0, (p[0] - cx) / z); x1 = Math.max(x1, (p[0] - cx) / z); y0 = Math.min(y0, (p[1] - cy) / z); y1 = Math.max(y1, (p[1] - cy) / z); } cx += (x0 + x1) / 2 * lo; cy += (y0 + y1) / 2 * lo; lo *= Math.max((x1 - x0) / (2 * hx), (y1 - y0) / (2 * hy)); }
      this.fit = { key, d: lo, off: right.clone().multiplyScalar(cx).add(upv.multiplyScalar(cy)) };
    }
    const k = 1 - Math.exp(-dt * 3.2), F = this.focus; const want = F.at ? V(F.at) : this.mid.clone().add(this.fit.off); if (!this.settled || !dt) { this.now.k = F.k; this.now.at.copy(want); this.settled = true; } this.now.k += (F.k - this.now.k) * k; this.now.at.lerp(want, k);
    const d = this.fit.d / Math.max(0.05, this.now.k * (v.zoom || 1)); cam.position.copy(this.now.at).addScaledVector(dir, d); cam.near = Math.max(0.02, d * 0.02); cam.far = d + this.radius * 30 + 80; cam.lookAt(this.now.at);
    cam.setViewOffset(f.W, f.H, f.W / 2 - (f.x + f.w / 2), f.H / 2 - (f.y + f.h / 2), f.W, f.H); cam.updateMatrixWorld();
    if (this.mood) this.air(); if (this.dome) { const u = this.dome.material.uniforms; u.res.value.set(f.W * ratio, f.H * ratio); u.mid.value.set((f.x + f.w / 2) / f.W, 1 - (f.y + f.h / 2) / f.H); }
    if (this.dust) { this.dust.position.copy(this.now.at); this.dust.scale.setScalar(this.radius * 1.9); this.dust.material.size = this.radius * 0.03; this.dust.rotation.y = this.t * 0.02; }
  }
  /* The surroundings' light at its set strength; Three has it per material. */
  tidy() { const k = this.look.envK; this.root.traverse((o) => { const m = o.material; if (m && m.envMapIntensity !== undefined && !m.userData.env) { m.userData.env = 1; m.envMapIntensity *= k; } }); }
}
K.Stage = Stage;
const canvasTexture = (K.paint = (w, h, f, o = {}) => { const c = document.createElement("canvas"); c.width = w; c.height = h; f(c.getContext("2d"), w, h); const t = new T.CanvasTexture(c); t.colorSpace = o.data ? T.NoColorSpace : T.SRGBColorSpace; t.anisotropy = 8; if (o.wrap) t.wrapS = t.wrapT = T.RepeatWrapping; return t; });
const once = {}; const only = (k, f) => once[k] || (once[k] = f());
K.only = only;
K.dot = () => only("dot", () => canvasTexture(64, 64, (g) => { const r = g.createRadialGradient(32, 32, 0, 32, 32, 32); r.addColorStop(0, "#fff"); r.addColorStop(0.35, "rgba(255,255,255,.75)"); r.addColorStop(1, "rgba(255,255,255,0)"); g.fillStyle = r; g.fillRect(0, 0, 64, 64); }));
K.halo = () => only("halo", () => canvasTexture(256, 256, (g) => { const r = g.createRadialGradient(128, 128, 0, 128, 128, 128); [[0, 1], [0.12, 0.62], [0.3, 0.24], [0.55, 0.07], [1, 0]].forEach(([a, b]) => r.addColorStop(a, `rgba(255,255,255,${b})`)); g.fillStyle = r; g.fillRect(0, 0, 256, 256); }));
K.fadeOut = () => only("fade", () => canvasTexture(512, 512, (g) => { g.fillStyle = "#000"; g.fillRect(0, 0, 512, 512); const r = g.createRadialGradient(256, 256, 60, 256, 256, 256); r.addColorStop(0, "#fff"); r.addColorStop(0.45, "#fff"); r.addColorStop(1, "#000"); g.fillStyle = r; g.fillRect(0, 0, 512, 512); }, { data: true }));
})();
