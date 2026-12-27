---
name: showcase
description: Make a picture-led PowerPoint deck about a subject (nature, science, history, places, art, food, sport, a person) that people will want to look at. For work decks that argue for a decision, use the deck skill instead. Load this before writing any slides.
---

# A deck people lean in to look at

Big real pictures, few words, one surprise a slide. You write a JSON spec. `find_pictures` gets the pictures, `deck_build` designs every slide round them. Never write PowerPoint code, and never draw or download a picture yourself.

## Work in this order

1. **Plan the slides.** If the user says how many or which, give exactly those, plus a cover and one closing slide. For each, write one line: the subject, the surprise, the picture that proves it.
2. **Check the facts.** You'll use about three numbers a slide. Use `web_search` for the ones that change or that people get wrong (counts, records, "first", "largest", dates). Several subjects can share one good page.
3. **Get the pictures**, all in one `find_pictures` call: one hero for the cover, one for each subject, and one close-up for at least half the subjects (a detail, a place on it, a thing it made). Say in `for` what the deck is and its mood. Look at what comes back. Where a picture is dull, wrong, full of labels, or the same as another, ask again with other words or `pick` another number.
4. **Write `deck.json`**, then `deck_build`, then `deck_check`. Fix what they report.
5. **Run `deck_render`** and look at every slide as the user will. Then run `visual_review` and fix what's really wrong. Two rounds at most.
6. **Reply** in at most four short lines: the file, what's in it, anything you couldn't confirm.

## What makes it good

- **The hook is the slide.** One sentence that makes someone say "wait, what?". Concrete, true, and short: "A day on Venus is longer than its year." Not "Venus is a fascinating planet."
- **Compare with things people know.** A bus, a house, a flight to London, a human life. A bare number means little.
- **Two sources, two figures?** Use the one from whoever measured it, or the newer one, and make every comparison on the slide fit that figure. Colours and shapes too: a famous picture can be an old, exaggerated one, so prefer true colour.
- **The last slide has a picture as well**: a `photo` with one question or thought to take home, never a bare line of text.
- **Text is two short sentences** that explain the hook. Don't repeat the facts row.
- **Facts are three numbers** with plain labels, each worth telling a friend. Keep the value short ("465 °C", "88 days"). The same three facts on every slide is a table, not a story, so vary them.
- **The wonder line is a question or an unsolved thing** that pulls them to the next slide or to look it up. Not on every slide; about two in three.
- **Show, don't decorate.** Each close-up shows something the text or hook talks about.
- **Vary the framing.** Most subjects `whole`, one or two `close`, the cover `horizon`. Sides alternate by themselves.
- **Write for the person who asked.** For a child, shorter words, never baby talk.
- Speaker notes on every slide: two or three sentences of story to tell, and where the facts came from.

## Spec

```json
{
  "title": "Volcanoes", "theme": "night",
  "slides": [
    {"layout": "cover", "path": "images/cover.jpg", "kicker": "A field guide", "title": "Mountains that breathe fire", "subtitle": "Six volcanoes, and what each one is still hiding", "notes": "..."},
    {"layout": "photo", "path": "images/etna.jpg", "kicker": "Sicily, Italy", "title": "Etna", "hook": "People ski down it while it erupts.", "text": "Etna has been erupting on and off for half a million years. The lava moves slowly enough to walk away from.", "facts": [{"value": "3,400 m", "label": "high, and still changing"}, {"value": "2,700", "label": "years of written records"}, {"value": "25%", "label": "of Sicilians live on its slopes"}], "insets": [{"path": "images/etna-rings.jpg", "caption": "It blows smoke rings"}], "wonder": "Why does it blow perfect rings when no other volcano does it as often?", "notes": "..."},
    {"layout": "photo", "path": "images/kilauea.jpg", "frame": "full", "title": "Kilauea", "hook": "..."},
    {"layout": "statement", "text": "Forty of them are erupting while you read this.", "support": "Most are under the sea, where nobody is looking.", "notes": "..."}
  ]
}
```

- `photo` needs `path`, `title` (the subject's name, a few words at most) and `hook`. `kicker`, `text`, `facts` (up to 4), `insets` (up to 3 close-ups, each with a `caption` of 2 to 8 words that says what to notice), `wonder`, `side` (where the words go: left or right) and `frame` are optional. A slide holds about 70 words in all.
- `frame`: `whole` (default) shows the entire subject; `close` fills half the slide with it; `horizon` lets a round subject rise from the bottom edge, for covers; `full` fills the slide with the photo. A subject photographed on black is cut out and set on a glow of its own colour. Any other photo fills the slide.
- `"backdrop": "stars"` beside `theme` puts stars behind every slide. Only for space, sky and night subjects.
- Themes: `night` (dark, best for pictures).
- One slide may use `chart`, `timeline`, `kpis` or `bars` from the deck skill if a comparison is the best surprise of all. Close with `statement` or a `cover` with another picture.
- Colours, fonts, sizes and picture credits are done for you.

## Before you say it's done

- [ ] Every subject the user named has its own slide, in a sensible order.
- [ ] Every hook is surprising and true. You could say where each number came from.
- [ ] No two slides share a picture, and every picture really shows its subject.
- [ ] You looked at every slide: nothing hides behind words, nothing is cut off badly.
