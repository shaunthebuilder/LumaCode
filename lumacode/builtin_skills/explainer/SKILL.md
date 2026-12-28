---
name: explainer
description: Explain how something works on one web page with 3D scenes people play with and a quiz (science, machines, space, the body, computers, money, how a thing happens). Load this before writing it.
---

# An explainer people remember

One offline `.html` with real 3D. You write one short file, `content.js`. `explainer_build` adds the 3D kit (objects, light, camera, labels, the page, the quiz), opens the page, tries every chapter at both ends of its control, and gives you pictures and faults. Never write HTML, CSS or your own Three.js set-up, and never open the built `.html`: it holds 1 MB of kit.

## Work in this order

1. **Check the facts** with one or two searches: the numbers you'll use, and what people usually get wrong. Keep those pages for `sources`: a space agency, university, museum, encyclopedia, or government or medical body, never a shop or somebody's blog.
2. **Plan 5 to 7 chapters** in a few lines before any code. For each: the one idea, what the reader changes, what they see happen.
3. **Write `content.js`**, then `explainer_build` with `spec_path` content.js and an `out_path` named after the topic.
4. **Look at every picture as a ten-year-old would.** Cover the words: can you still tell what is going on? Is the thing being talked about big, whole and in the middle? Is the end plainly different from the start? Fix `content.js` and build again until there are no problems and every picture passes. When it first passes, someone who has never seen the page compares every picture with its words (`first_look`): fix what holds and build again. Three or four builds is normal.
5. **Reply** in at most three short lines: the file, what it covers, anything simplified.

## Telling it

- **Open with a puzzle about something they've seen**, never "What is X?". The cover's scene shows the puzzle, and the story must really be possible by the science you go on to explain.
- **One chapter, one idea, 25 to 60 words.** Short sentences, everyday words, "you". Show the thing first, then give it its name, and explain the name in `words`.
- **Each chapter answers the question the last one left open.** What you can see, why it happens, the clever trick, the surprise, where it touches their own life.
- **Compare with things they know**: "as heavy as 500 elephants", "a sugar cube of it would weigh as much as a mountain".
- **To explain a difference** between two things: a chapter for each, staged alike, then one where a `pick` swaps them in the same place, then which is used where and why.
- **Be right at both ends of the control**, not only in the middle. Say it when sizes or speeds aren't real.
- **Draw what the words say.** Two clocks in the text are two clocks in the scene; "it goes dark" means the glow goes out. Nothing stands in the scene that the words never mention.
- **Draw the real thing, never a stand-in.** If a label has to say what a ball or a box stands for, draw something else. Words are shown with the words themselves (`tiles`, `bubble`), amounts with `bars` that carry their names.
- **Carry one example through** when the subject is an idea or a process: the same sentence, coin, letter or drop of water, one step further in each chapter.

## What they play with

The control is the cause and the scene shows the effect, big enough to see from across the room.

- More of this, more of that: `slide`. Something happening over time: `slide` through it ("Let time run") or `press` and watch.
- This kind or that kind: `pick`, with a scene rebuilt for each. How much: `meters` beside the scene.
- What's inside: `slide` that fades the outside away (`thing.fade(1 - v)`) or pulls the parts apart.
- Give every chapter a control, and two or three a `mission` that can only be won by understanding.
- Every chapter gets its own picture, never the same thing in the middle three times: the whole person, then one cell, then the bumps on it; a close look, then the wide view. Something always moves gently, even before they touch it.

## Example (part of a page)

```js
X.page({
  title: "Why does a steel ship float?",
  subtitle: "Drop a steel spoon in water and it sinks. A steel ship is as heavy as 500 elephants, and it floats. How?",
  look: "sea",
  scene(s) {
    s.water({ w: 8, d: 5, h: 1.6 });
    const ship = s.boat({ size: 1.3 });
    return ({ t }) => { ship.position.y = 1.55 + X.wave(t, 4) * 0.06; ship.rotation.z = X.wave(t, 5) * 0.04; };
  },
});

X.chapter({
  title: "Water pushes back",
  text: `Push a beach ball under water. It fights you! The more of it you push under, the harder the water pushes it up.\n\nThat push has a name: **buoyancy**.`,
  words: { buoyancy: "the upward push that water gives to anything in it" },
  scene(s) {
    s.water({ w: 5, d: 3.4, h: 3 });
    const ball = s.ball({ r: 0.7, color: "orange" }), push = s.arrow({ color: "yellow", r: 0.09 });
    s.label(ball, "Beach ball");
    const name = s.label({ mid: push }, "Water pushes up", { color: "yellow", side: "right" });
    return ({ v }) => {
      const y = 3.35 - v * 1.3;
      ball.position.y = y;
      push.set([1.4, y - 0.7, 0], [1.4, y - 0.5 + v * 1.9, 0]);
      name.show(v > 0.1);
    };
  },
  control: { slide: "Push the ball down", ends: ["Floating", "All under"] },
  now: (v) => v < 0.1 ? "The ball sits happily on top." : v < 0.7 ? "The water is pushing back." : "Now it pushes back hard!",
  mission: { text: "Hide the whole ball under water.", done: (v) => v > 0.95, win: "Hard work! Let go and it would shoot up." },
});

X.chapter({
  title: "Same steel, new shape",
  text: `A lump of steel sinks. Hammer the same lump into a **bowl** and it floats.\n\nThe bowl takes up more room, so it pushes more water aside. More water moved means a bigger push up.`,
  scene(s, n) {   // n is the choice; the scene is built afresh for each
    s.water({ w: 5, d: 3.4, h: 2.4 });
    const it = n === 0 ? s.ball({ r: 0.4, color: "steel", metal: true }) : s.bowl({ r: 1.2, h: 0.9, color: "steel", metal: true });
    s.label(it, n === 0 ? "Lump of steel" : "Bowl of steel");
    return ({ t }) => { it.position.y = n === 0 ? Math.max(0.45, 2.6 - t * 1.3) : 1.75 + X.wave(t, 3) * 0.05; };
  },
  control: { label: "Shape the steel", pick: ["A lump", "A bowl"] },
  now: (v) => v === 0 ? "Glug. The lump sinks." : "The same steel floats!",
});

X.chapter({
  title: "What if water gets in?",
  text: `The air inside keeps a ship light for its size. Let the sea in and that room fills with water.\n\nNow the ship is too heavy for the push. Down it goes.`,
  scene(s) {
    s.water({ w: 6, d: 4, h: 3 });
    const ship = s.boat({}), air = s.dots({ count: 40, color: "white", size: 0.05, at: (i, t) => t < 0 ? null : [Math.sin(i * 9) * 0.6, 0.4 + X.loop(t + i * 0.13, 2) * 2.4, Math.cos(i * 5) * 0.3] });
    s.label(ship, "Ship full of water");
    return ({ since, t }) => { // since: seconds after the press, -1 before it
      const k = X.part(since, 0.3, 3);
      ship.position.y = 2.95 - k * 2.5 + X.wave(t, 4) * 0.05 * (1 - k); ship.rotation.z = k * 0.35;
      air.fade(k > 0 && k < 1 ? 1 : 0);
    };
  },
  control: { press: "Make a hole", again: "Mend it and try again", seconds: 4 },
  now: (v, { since }) => since < 0 ? "Dry inside. Floating well." : since < 3 ? "Water rushes in..." : "Sunk.",
});

X.quiz([
  { q: "Why does a steel bowl float when a steel lump sinks?", options: ["The bowl is made of less steel", "The bowl pushes more water aside", "The bowl is warmer than the lump"], answer: "The bowl pushes more water aside", why: "It's the same steel. The bowl takes up more room, so it moves more water and gets a bigger push.", show: 2, from: 0, to: 1 },
]);

X.end({
  title: "Now look at a ship again",
  points: ["Water **pushes up** on anything in it.", "Take up more room and the push gets **bigger**.", "A ship is a giant steel bowl full of air."],
  wonder: "A submarine can sink and rise again. What do you think it lets in and out?",
  sources: [{ title: "NASA: Buoyancy", url: "https://www.grc.nasa.gov/www/k-12/WindTunnel/Activities/buoy_Archimedes.html" }],
});
```

## The page

- `look`: `studio` (soft daylight colours that change by chapter: machines, everyday things), `sky` (outdoors on grass), `sea`, `lab` (deep colours that change by chapter: atoms, cells, electricity, computers), `space` (stars), `dusk`. Set it on the page; a chapter can have its own. `accent`: one colour for buttons.
- `s.sky("sunset", v)`, called in the function you return, takes the sky and the light from there to `day`, `sunset`, `night`, `space`, `storm` or `deep` (under water) as v goes from 0 to 1. When the words say the sky or the light changes, change it.
- `scene(s)` builds the scene once and returns a function that runs every frame with `{ t, dt, v, pick, since, count }`. `v` is the control, gliding: 0 to 1, or your `min` to `max`, or the choice's number.
- `control`: `{ slide: "Label", min, max, step, start, ends: ["left", "right"], show: v => v + " km" }`, `{ label, pick: ["A", "B"] }` or `{ press: "Label", again, seconds }`.
- `now(v, { since })` is one live line that says what they are seeing. `meters: [{ label, value: v => number, unit, max, color }]`.
- `view: { from: 40, up: 20, zoom: 1.3 }` looks from another side (degrees). The camera finds the scene by itself, so build at any size, near the middle.
- **Quiz**: 5 or 6 questions, one per idea, that ask what would happen or why, never what a word was. Wrong answers are the mistakes people really make, as long as the right one. `show` is the chapter whose scene acts out the answer, `from` and `to` where its control goes.

## The scene

**Take a ready-made thing before you build one from shapes.** They are drawn in detail, joined up and already move: `pulleys` alone is the beam, the wheels, one rope wound round them, the load, and a person pulling it.

One unit is about half a person's height: a person is 1.9 tall. Up is y and the floor is y = 0. Colours: a hex, or red orange yellow green teal blue violet pink wood steel dark black cream white. Every object takes `at: [x, y, z]`, `turn` (degrees), `size` (a multiplier), `in: group`, and has `.position`, `.rotation`, `.scale.setScalar(k)`, `.fade(0 to 1)`, `.paint(color)`, `.shine(k)`.

- **Shapes** (`glow`, `metal`, `glass: 0.3` work on all): `box({w,h,d})` `ball({r})` `cylinder({r,h,top,open})` `cone({r,h})` `bowl({r,h})` `ring({r,thick})` `disc({r,h})` `tube({path,r})` and `rope({path})` with `.set(points)` every frame, `rod({from,to,r})` and `arrow({from,to})` with `.set(from, to)`, `measure({from,to,label})`, `sign("text")`, `group()`.
- **Many things**: `dots({count, size, at: (i, t) => [x,y,z] or null})`, `flow({path, count, speed})` things moving along a path, `swirl({r: [in, out]})` a turning disk, `burst({reach})` with `.go(0 to 1)`, `glow({size})` with `.power(k)`, `beam({from,to})`, `wave({from,to,amp,length})`, `bars({items: [{label,value,color}]})` with `.set(i, value)`.
- **Machines**: `pulleys({lines: 1 to 6, load: "20 kg"})`, or `hang: "car"` (any ready-made thing) in place of the crate, with `.lift(0 to 1)` and the parts `.fixed` (the wheel on the beam) `.riding` (the wheel that moves) `.strands` `.rope` `.load` `.hands`; `elevator({floors: 5})` `.go(0 to 1)` `.car` `.weight` `.wheel`; `crane` `.hoist(0 to 1)` `.trolley(0 to 1)` `.turn(degrees)` `.load` `.hook`; `well` `.raise(0 to 1)` `.bucket` `.wheel`; `gears({teeth: [12, 24]})` `.spin(turns)`; `gear` `wheel({r})` `lever` `.tilt(degrees)` `ramp({w,h})` `.along(0 to 1)` `spring` `.set(length)` `crate({label})` `weight({label})` `car` `.roll(distance)` `plane` `boat` `rocket` `.fire(0 to 1)` `turbine` `clock` `.time(hours)` `hourglass` `.run(0 to 1)` `thermometer` `.set(0 to 1)` `lock` `.open(0 to 1)`.
- **Power and computers**: `battery` `bulb` `.on(0 to 1)` `magnet` `bolt({from,to})` `chip` `server` `laptop` `phone({label})` `tower` `powerplant` `satellite` `envelope({label})`.
- **Words and ideas**: `tiles({words: ["The", "sky", "is", "?"]})` words on blocks in a row, `.set(i, "blue")` `.light(i, "green")`; `bubble({text})` speech, `.set(text)`; `robot` `.talk(0 to 1)` `.wave(t)`; `books({count})` `dice` `.roll(0 to 1)` `magnifier` `coin`; `balance` weighs two things, `.tip(-1 to 1)`, with `in: scale.left` and `in: scale.right`.
- **Living and small**: `person({color})` with `.reach([x,y,z])` (no higher than 1.8 and within 0.6 of them: end the rope there too), `.walk(t)`, `.lean(degrees)`; `astronaut` `heart` `.beat(t)` with `.body` `.artery` `.vein`, `syringe({at: where its tip is})` `.push(0 to 1)`, `plant` `.grow(0 to 1)`, `cell` `virus` `dna` `neuron` `.fire(0 to 1)`; `atom({protons, neutrons})`, `nucleus({protons, neutrons, r})` with `.split(0 to 1)`, `molecule({of: "H2O"})`, `flask`.
- **Outdoors**: `house` `building` `tree` `cloud` `mountain({h})` `volcano` `.erupt(0 to 1)`, wide and low with lava streams as `volcano({runny: true})`, sliced open with `volcano({cut: true})`: `.rise(0 to 1)` sends magma up, and `.chamber` `.pipe` `.ash` `.rock` are places to label; `water({w,d,h})` `flame`.
- **Space**: `star({r, heat: 0 to 1})`, `planet({kind: "earth", r, rings})` (earth moon mars gas ice lava), opened to its layers with `cut: true`: label `.crust` `.mantle` `.outer` `.inner`; `moon`, `orbit({r})` with `.place(turns)` for a position on it, `comet` `galaxy` `blackhole({r})` at any size, starlight bent round it, with `disk: false` for a quiet one and `.disk(0 to 1)` to feed it glowing gas; `fabric()` a stretchy sheet of space with `.well(0, [x, z], depth)` and `.sit(ball, [x, z])`.
- **Labels**: `s.label(thing, "Name")` finds its own free spot; keep 2 to 4 a scene, each under four words. It returns `.set(text)`, `.show(true or false)`. `{ mid: arrow }` points at an arrow's middle. Name the part, not the whole: `s.label(rig.fixed, "Fixed pulley")`, never `s.label(rig, "Fixed pulley")`.
- **Timing**: `X.part(v, 0.2, 0.6)` is 0 before 0.2, 1 after 0.6, and eases between: use it to make things happen one after another. `X.wave(t, seconds)` swings from -1 to 1, `X.loop(t, seconds)` runs 0 to 1 again and again, `X.mix(a, b, k)`.
- Something the kit lacks is a `group()` of shapes: put them in with `in: g`, then move `g`.

## Before you say it's done

- [ ] `explainer_build` said `"ok": true`, and you looked at every picture after the last change.
- [ ] A ten-year-old could tell you the main idea from the pictures alone.
- [ ] Every number has a source, and nothing on the page is wrong at either end of a control.
