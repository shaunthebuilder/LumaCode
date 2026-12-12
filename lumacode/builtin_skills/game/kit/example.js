// A tiny game on the kit, to show how the parts fit together. Read it, then write your own from the plan.
K.backdrop({ kind: "space", colors: ["#2b3f9e", "#7a2a8c", "#11706e"] });
K.music({ bpm: 112, mood: "dark" });

const SHIP = K.body("fighter", "#7fd8ff", 64);
const ENEMIES = {
  moth: { sprite: K.body("moth", "#ff5d5d", 56), color: "#ff5d5d", hp: 2, r: 24, score: 10, move(e, dt) { e.y += 170 * U * dt; e.x += Math.sin(e.t * 3) * 140 * U * dt; } },
};
let ship, shots, foes, score, spawnIn;

K.game({
  title: "Example", tagline: "Replace me", accent: "#7fd8ff",
  start() { ship = { x: W / 2, y: H * 0.8, r: 14 * U, gun: 0, lives: 3, safe: 0 }; shots = []; foes = []; score = 0; spawnIn = 0; },
  update(dt) {
    K.steer(ship, dt); K.trail(ship.x, ship.y + 30 * U, "#7fd8ff", 12); ship.safe -= dt;
    if ((ship.gun -= dt) <= 0) { ship.gun = 0.14; shots.push({ x: ship.x, y: ship.y - 34 * U, vy: -1300 * U, r: 6 * U }); K.sound("shoot"); }
    if ((spawnIn -= dt) <= 0) { spawnIn = 0.6; const d = ENEMIES.moth; foes.push({ d, x: K.rand(60, W - 60), y: -40, r: d.r * U, hp: d.hp, t: K.rand(6), hurt: 0 }); }
    for (const s of shots) s.y += s.vy * dt;
    for (const f of foes) {
      f.t += dt; f.hurt -= dt * 8; f.d.move(f, dt);
      for (const s of shots) if (!s.dead && K.hit(s, f)) { s.dead = true; f.hp--; f.hurt = 1; K.sound("hit"); K.burst(s.x, s.y, f.d.color, 4); if (f.hp <= 0) { f.dead = true; score += f.d.score; K.explode(f.x, f.y, f.d.color); K.float(f.x, f.y, "+" + f.d.score); break; } }
      if (!f.dead && ship.safe <= 0 && K.hit(f, ship)) { f.dead = true; ship.safe = 1.5; K.sound("hurt"); K.shake(12); K.flash("#ff5d5d"); if (--ship.lives <= 0) K.over(score); }
    }
    shots = shots.filter((s) => !s.dead && s.y > -40); foes = foes.filter((f) => !f.dead && f.y < H + 60);
  },
  draw() {
    for (const s of shots) K.bolt(s.x, s.y, { color: "#7fd8ff" });
    for (const f of foes) K.stamp(f.d.sprite, f.x, f.y, { angle: Math.sin(f.t * 3) * 0.2, flash: f.hurt });
    if (ship.safe <= 0 || Math.sin(K.time * 30) > 0) K.stamp(SHIP, ship.x, ship.y, { angle: ship.tilt * 0.35, sx: 1 - Math.abs(ship.tilt) * 0.2 });
  },
  hud() { K.text(score.toLocaleString(), 24, 34, { size: 34 }); K.hearts(ship.lives, 3, 24, 72); },
});
