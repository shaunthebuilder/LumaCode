---
name: game
description: Build or improve a game that runs in the browser. Load this before writing any game, whatever its style.
---

# Games people play again

A game is judged in its first ten seconds, then on whether the next minute is better than the last. Build the whole thing, not a demo of it: every feature the user named, working together, from the first version.

## Start from the kit

A tested starter is in the project at `.luma/kit/`. For any canvas game:

1. Copy it: `cp .luma/kit/game.html index.html` (or into the folder the user named). It's one self-contained file.
2. Read `.luma/kit/example.js`, 40 lines that show how the parts fit together.
3. Read the copy's last 15 lines (the edit tool needs a read first). There is the line `/* GAME GOES HERE */`: replace it with your game, starting with a working skeleton.

The kit is the first script in the file. It does the window, loop, title, pause and game-over screens, input, effects, sound and music, so all your work goes into the game itself: enemies, weapons, waves, levels and surprises. Don't rewrite the kit or read it through; the list below is all of it. A game that already exists without the kit keeps its own code.

Globals: `ctx`, `W`, `H` (window size now), `U` (1 on a 900-high window; multiply every size and speed by it) and `K`:

- `K.game({ title, tagline, help, accent, start(), update(dt), draw(), hud(), key(k), tap(x, y), resize(fx, fy) })` runs it. `start` also runs on every restart. End a run with `K.over(score, ["Wave 7", "Best combo x9"])`; the best score is kept.
- `K.steer(o, dt, { speed, pad, top, axis })` moves the player by mouse, touch, arrows and WASD and sets `o.tilt`. `K.keys.x`, `K.pointer.{x,y,down}`. Space, Enter, P, M and Escape are taken.
- `K.backdrop({ kind: "space" | "grid" | "soft", colors: [3 hex], base, speed })`, or give `K.game` a `background(dt)` that paints its own scene.
- `K.body(shape, color, size, { eye })` makes a shaded, glowing sprite. Shapes: fighter, dart, saucer, crab, beetle, moth, tank, spike, orb, gem, boss, or the points of its right half, top to bottom. `K.sprite(w, h, (g) => ..., { glow })` with `K.hull(g, points, color)` and `K.eye(g, x, y, r, color)` makes anything else. Make sprites once, outside `draw`; draw them with `K.stamp(sprite, x, y, { angle, scale, alpha, flash, sx, sy })`.
- `K.bolt(x, y, { len, width, color, angle })`, `K.beam(x1, y1, x2, y2, width, color)`, `K.glow(x, y, r, color, alpha)`.
- `K.explode(x, y, color, size)`, size 1 small, 2 big, 4 boss: particles, ring, shake, pause and sound in one. Single effects: `K.burst(x, y, color, n, { speed, size, life, angle, spread })`, `K.ring(x, y, color, r)`, `K.trail(x, y, color, r)`, `K.float(x, y, text, color, size)`, `K.banner("WAVE 3", "Weavers incoming")`, `K.shake(px)`, `K.freeze(ms)`, `K.flash(color, alpha)`.
- `K.sound(name, { pitch, volume })`: shoot, laser, hit, explode, boom, pickup, power, hurt, shield, warn, level, jump, click, over. `K.music({ bpm, root, mood: "dark" | "bright" | "calm" })`. Raise `K.intensity` from 0 to 1 as it heats up: the music fills out and the background speeds up.
- `K.text(str, x, y, { size, color, align, glow, alpha })`, `K.bar(x, y, w, h, 0 to 1, color)`, `K.hearts(n, max, x, y)`, `K.chips([{ name, color, left: 0 to 1 }])` for active power-ups.
- `K.rand(a, b)`, `K.pick(list)`, `K.clamp`, `K.lerp`, `K.dist(a, b)`, `K.hit(a, b)` (circles with `x, y, r`), `K.time`, `K.slow` (0.5 is half speed; only the game slows), `K.mode`.

## The screen

- It fills the whole window, edge to edge, at any size, and refits on resize. The kit does this; keep it that way. Read `W` and `H` everywhere, never a fixed width, and never a phone-shaped column on a desktop.
- Design for a desktop window with mouse and keyboard first. Touch steers the same ship or character; it doesn't get its own layout.
- Fill it. On a 1440 px window a player is about 64 px, small enemies 45 to 70, big ones 100, bosses 200 or more. From the first seconds there's always something to aim at: 5 to 10 enemies on screen in the first wave, 15 to 30 later, coming in formations as well as alone.

## Control

- It answers instantly: move towards the pointer, and with arrows or WASD, in every direction the game allows. Use the whole play area, not one line at the bottom, unless the genre needs the line.
- One thing to learn at a time. If firing or jumping can be automatic, make it automatic. The player's hit area is smaller than it looks.
- Start with a click, Enter or Space. Restart the same way, in under a second. P pauses, M mutes.

## Content, as data

Put every enemy, weapon, power-up, level and wave in a table at the top (`const ENEMIES = {...}`), each with its own numbers, colour, shape and behaviour function. Adding one is then one entry. Give each kind its own silhouette and its own way of moving or attacking, so a player can name them.

- Firepower is the fun part. The player starts with a fast, satisfying stream (6 or more shots a second), gets the first upgrade within 10 seconds, and fills a good part of the screen with fire after two minutes.
- Enemies: at least 6 kinds that behave differently, brought in one at a time, then mixed. A boss with a health bar and 2 or 3 attack patterns every few waves.
- Power-ups: at least 8 when the user asks for many. They change what the player sees and does (more barrels, piercing, homing, drones, beam, shield, slow time, bomb, magnet), they stack, and they drop often. Show what's active and how long it lasts.
- Help the player: losing a life costs little, a drop comes sooner when they're struggling, the first minute can't be lost.
- Always something close to reach: a combo, the next weapon level, the next wave, the best score (kept in `localStorage`).

## Make it feel good

Every event answers in three ways at once: picture, motion and sound.

- Hits: `flash` on the stamp, a small burst and a sound. Kills: `K.explode` and a floating score. Big ones: a bigger size, so the screen shakes and time holds for a moment.
- Pickups: a banner or floating name, `K.ring`, `K.sound("power")`, and a change in the firing anyone can see.
- Sounds rise in pitch with the combo; `K.intensity` follows the wave.
- Give each wave or level its own look: new backdrop colours, a banner with its name, a new enemy in the lead.
- Without the kit, the same bar holds: glows stamped from an offscreen canvas instead of `shadowBlur`, 3 background layers, sprites with gradients and parts, Web Audio sounds made of more than one beep.

## Build it so it doesn't break

- One `state` object, one `update(dt)`, one `draw()`, `dt` capped at 1/30 s. Update order: input, player, spawns, enemies, bullets, hits, pickups, effects.
- The crash that kills most games: reading an array or property that isn't set yet, or looping an array while removing from it. Create every array when the game starts and again on restart; remove with `filter` or a backwards loop.
- Write it in parts: copy the kit, put in a skeleton (player, one weapon, one enemy), then add each section with its own edit.

## Check it by playing it

Run `app_check` with `"play": 20`. It presses Start, steers for 20 seconds, and reports crashes with line numbers, frozen screens, how much of the window the game fills, and frames a second. Fix everything it lists, then play again. Then run `visual_review` on the page: it plays the game and judges the title and the play. Fix what looks weak.

## Before you say it's done

- [ ] Every feature the user named is in the game and turns up within the first two or three minutes.
- [ ] `app_check` with `play` lists no problems.
- [ ] Start, play, lose, restart all work without a reload.
