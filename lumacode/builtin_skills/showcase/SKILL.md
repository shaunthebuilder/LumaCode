---
name: showcase
description: Make a picture-led PowerPoint deck about a subject (science, how something works, nature, history, places, art, food, sport, a person) that people will want to look at. For work decks that argue for a decision, use the deck skill instead. Load this before writing any slides.
---

# A deck people lean in to look at

Big pictures, few words, one surprise a slide. You write a JSON spec, and a short file of 3D scenes when a slide explains how something works. `find_pictures` gets photos, `deck_build` draws the scenes and designs every slide round its picture. Never write PowerPoint code, and never download a picture yourself.

## Work in this order

1. **Plan the slides.** A number of slides means that many in all, the cover included. If the user lists subjects instead, give each one a slide, plus a cover and one closing slide. For each slide write one line: the point in plain words, and the picture that proves it.
2. **Check the facts.** Use `web_search` for every number you'll show and for what people usually get wrong. Rely on a space agency, university, museum, encyclopedia, or government or medical body, never a shop or somebody's blog.
3. **Choose the pictures.** Something that can be photographed gets a photo: all in one `find_pictures` call, one hero for each slide, close-ups where a detail matters. Something nobody can photograph (what's inside, too small, too big, a force, a process, an idea) gets a drawn scene. Something that changes over the years gets a chart of the real figures. A deck that explains how something works needs at least two scenes. Look at what comes back; where a photo is dull, wrong or full of labels, ask again with other words or `pick` another number.
4. **Write `scenes.js` and `deck.json`**, then `deck_build`, then `deck_check`. Fix what they report.
5. **Run `deck_render`** and look at every slide as the user will. Cover the words: does the picture still tell you the point? `first_look` in the answer is what a stranger saw; fix every point that holds. Then run `visual_review` and fix what's really wrong. Two rounds at most.
6. **Reply** in at most three short lines: the file, what's in it, anything you couldn't confirm.

## A story, not a list

- **The cover asks a puzzle** the audience has met without thinking about it: "What makes a mountain explode?" The subtitle hints at the answer.
- **Each slide answers what the last one made them ask**: what's going on inside, why it happens, the twist nobody expects, the time it really happened, where it touches their own life.
- **They should leave able to explain it to a friend.** Before you write, list the four or five things someone who knows the subject would insist on (the cause, the parts, the kinds and what tells them apart, how we know, what to watch for). Every one gets a place on a slide, and the notes carry the detail.
- **One slide goes wide.** The others make one point each; this one lays the whole subject side by side, so that people learn something: what else was carried, the kinds, the parts, the dates. A `gallery` of three or four pictures, a `timeline` or a `compare` does it.
- **Carry one example through.** When the subject is an idea or a process, follow the same sentence, coin, letter or drop of water from slide to slide, each slide one step further on.
- **The last slide sends them off curious**: a picture, one thought to take home, one question that is still open.

## What makes it good

- **A title says the point in words a child knows**: "Sticky lava explodes, runny lava flows". Never a riddle ("Melt, rise, blast") or a label ("Types of lava"). On a slide about one named thing, the name is the title and `hook` says the point.
- **The hook makes someone say "wait, what?"** Concrete, true and short: "A day on Venus is longer than its year."
- **The picture proves the title.** Before you draw, say in one line what a stranger will see. If that isn't the title's point, draw something else, or take a photo or a chart. People stand beside things, never inside them.
- **Draw the real thing, never a stand-in.** If a label has to say what a ball or a glowing box stands for, draw something else. Show words with the words themselves (`tiles`, `bubble`), chances and amounts with `bars` that carry their names, a choice with the person who makes it.
- **No photo that only hints at the subject**: a phone lying on banknotes, a hand on a keyboard, a glowing brain. When the subject is an idea, the cover is a drawn scene too.
- **Compare with things people know**: a bus, a house, a flight to London, a human life. A bare number means little.
- **Two sources, two figures?** Use the one from whoever measured it, or the newer one, and make every comparison on the slide fit it. Prefer pictures in true colour.
- **Text is two or three short sentences** that explain the picture. Don't repeat the facts, and don't put on the slide what the speaker will say.
- **Say what a thing is before you lean on it**: what magma is before how fast it rises, what a "basis point" is before how many.
- **Facts are one to three numbers**, each worth telling a friend. Keep the value short ("465 °C", "24 km"). Vary them from slide to slide.
- **Leave room.** Beside the title and the hook or text, choose one or two of facts, insets and wonder, never all three.
- **Speaker notes on every slide**: two or three sentences of story to tell, and where the facts came from.

## Spec

```json
{
  "title": "How volcanoes work", "theme": "night", "scenes": "scenes.js",
  "slides": [
    {"layout": "cover", "draw": "erupting", "title": "What makes a mountain explode?", "subtitle": "The answer is hiding in your fizzy drink.", "notes": "..."},
    {"layout": "scene", "draw": "inside", "title": "A volcano is a chimney for melted rock", "text": "Magma is lighter than the solid rock around it, so it creeps up and collects in a chamber a few kilometres down. The pipe is its way out.", "wonder": "So why doesn't it just leak out quietly?", "notes": "..."},
    {"layout": "photo", "path": "images/helens.jpg", "kicker": "Washington, 1980", "title": "Mount St Helens", "hook": "One side of the mountain slid away, and the gas burst out sideways.", "facts": [{"value": "400 m", "label": "of the summit gone"}, {"value": "24 km", "label": "how high the ash went"}], "notes": "..."}
  ]
}
```

- `theme`: `night` is dark, for space, the deep sea, fire, electricity and drama. `day` is light and warm, for machines, food, animals, history, people and places, and it takes a `ground` for the whole deck: `sand` `ice` `blush` `mint` `butter` or `lilac`. `night` takes one too: `night` (blue black) `plum` `lagoon` `wine` `moss` or `indigo`. Choose what suits the subject, not the same one every time.
- `cover` and `scene` take `draw`, the name of a scene. `cover` and `photo` take `path`, a photo.
- `scene`: `title`, `text`, and optionally `kicker`, up to 2 `facts` ({value, label}) and `wonder`. About 50 words in all.
- `photo`: `title`, `hook`, and optionally `kicker`, `text`, `facts` (up to 3), `insets` (up to 3 close-ups, each with a `caption` that says what to notice), `wonder`, `frame`. About 60 words in all. `frame`: `whole` (default) shows the entire subject, `close` fills half the slide with it, `horizon` lets a round subject rise from the bottom edge, `full` fills the slide.
- `chart`: when the subject lives in numbers that change (prices, population, temperature, a disease), give one slide to the real figures from whoever measures them, and let the title say what the curve shows. Chart only numbers you read on a page in this chat. If the source gives the shape but no numbers, draw a scene instead: never invent "typical" values, and never put a source's name under numbers it didn't give. `{"layout": "chart", "type": "line", "title": "...", "categories": ["2000", "2010", "2020"], "series": [{"name": "...", "values": [1, 2, 3]}], "unit": "%", "number_format": "0.0", "takeaway": "...", "source": "..."}`. `type` is `line`, `column` or `bar`; `takeaway` is one short sentence.
- `gallery`: three or four things side by side, each with its own photo, a name or a date, and a sentence or two that teaches something. `{"layout": "gallery", "title": "...", "hook": "...", "items": [{"path": "images/paper.jpg", "title": "Paper", "text": "Made in China by 105 AD. Baghdad had its first mill in the 790s."}, ...]}`. The best slide to go wide with. About 75 words in all.
- One slide may be a `timeline`, `kpis` or `compare` from the deck skill, when a comparison is the best surprise of all.
- `"backdrop": "stars"` puts stars behind every slide, for space and night subjects.
- The words' side alternates by itself. Colours, fonts, sizes and picture credits are done for you.

## Scenes

`scenes.js` draws one still picture per name. The words get the other side of the slide, so never write sentences in a scene; labels become real text you can edit in PowerPoint.

```js
X.scene("erupting", { look: "dusk", view: { from: 20, up: 8 }, scene(s) {
  s.volcano({}).erupt(1);
  s.tree({ at: [2.4, 0, 1.6], size: 0.4 }); s.tree({ at: [-2.2, 0, 1.4], size: 0.5 });
} });

X.scene("inside", { look: "dusk", view: { from: 18, up: 8 }, scene(s) {
  const v = s.volcano({ cut: true });
  v.erupt(0.7);
  s.label(v.chamber, "Magma chamber"); s.label(v.pipe, "The pipe");
} });
```

- `look`: with `night`, `lab` (the deck's deep colour), `space` (stars), `dusk` or `sea`; with `day`, `studio` (soft light on the deck's ground colour) or `sky` (outdoors on grass). Leave it out for the usual one.
- **Stage the moment the title is about**: the ball already sinking, the bridge already bending, two versions side by side. One clear subject, large, with 2 to 4 labels.
- `view: { from: 40, up: 20, zoom: 1.3 }` looks from another side (degrees). The camera finds the scene by itself.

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

- [ ] The number of slides is what the user asked for, and every subject they named is there.
- [ ] Every title says something true and surprising. You could say where each number came from.
- [ ] No two slides share a picture, and every picture shows the point of its slide.
- [ ] You looked at every slide after the last build: nothing hides behind words, nothing is cut off badly.
