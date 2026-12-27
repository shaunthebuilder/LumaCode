---
name: design
description: Design taste for anything people look at (a web page, app, poster, invitation, chart, certificate, printed page). Choosing a direction, typefaces, colours and layout that belong to the subject and don't look machine-made. Used together with the guide for that kind of work.
---

# Design with a point of view

Good design is a few decisions made on purpose and kept. The usual result, made by nobody in particular, is a white page, a system font, a purple gradient and rows of rounded boxes with an icon on each. Yours has to look as if someone who loves the subject made it.

## Decide first

Before any HTML, make five decisions and keep them as a comment at the top of the CSS:

```css
/* DIRECTION
   Subject and feeling: a night train across the desert; dust, brass, waiting
   Direction: Field notebook, turned towards dusk
   Remembered for: the route drawn as a railway line that fills in as you scroll
   Colours: ground #F1E7D3, ink #2C2620, strong #A8421F, quiet #7C8060
   Type: Iowan Old Style for titles, Avenir Next for text */
```

- **Take it from the thing itself**: its materials, tools, places, paper, era. Chai can look like a tea tin, pulleys like a workshop drawing, a school notice like a chalkboard. Take the colours from the photos.
- **One thing to remember.** Choose the single part that earns a second look, and make it wonderful. Everything around it stays quiet.
- **Test:** put another subject's title on it. If the design still fits, it isn't designed yet.

## Directions to start from

Choose the one that suits the subject, then bend it. Don't choose the same one every time. Colours are ground, ink, strong, quiet.

| Direction | For | Titles / text | Colours | What gives it character |
|---|---|---|---|---|
| Field notebook | trips, nature, walks | Iowan Old Style / Avenir Next | #F4EEDF #2B2A26 #B4532A #6F7D5C | a drawn route, notes in the margin, dates set large |
| Museum wall | history, art, culture | Didot / Gill Sans | #ECE8E1 #211E1B #9B2F1F #8A8378 | one large picture with air round it, small captions beside it |
| Night instrument | space, science, music, sleep | Avenir Next, light and large / Avenir Next, figures in Menlo | #0B1020 #E9ECF5 #FFB347 #8190B5 | hairline scales, readings that glow |
| Workshop drawing | machines, DIY, how-to | Futura / Avenir Next | #E8EDF0 #16303F #E2571E #6C8796 | measuring lines, numbered callouts, parts laid out |
| Kitchen table | food, home, family, health | Baskerville / Gill Sans | #FBF3E4 #3A2A1E #C8402B #6F8145 | a menu's typesetting, a photo that runs off the edge |
| Big poster | events, notices, one number | Helvetica Neue, heavy, one face | #F2C230 #17130E #FFFFFF #C2571A | enormous type, one shape cropped by the edge |
| Reading room | essays, comparisons, decisions, money | Charter / Avenir Next | #FAF7F1 #22201C #1F5D57 #8C8576 | one text column, notes and figures beside it |
| Playroom | children, quizzes, games | Arial Rounded MT Bold / Avenir Next | #FFF1C9 #2A2118 #E2571E #2F6FDE | fat shapes, buttons that press down |
| Quiet tool | trackers, dashboards, apps | the system font, figures that line up | #F5F4F0 #1D1C1A #2E6B4F #8B877E | the data is the picture; one figure set very large |

These typefaces are on every Mac and iPhone. End each list with a fallback: `"Iowan Old Style", "Palatino Linotype", Georgia, serif` or `"Avenir Next", "Segoe UI", system-ui, sans-serif`.

## The rules that hold it together

- **Size is the loudest voice.** The main title is 4 to 6 times the text on a wide screen, 2.5 times on a phone. Four or five text sizes in all, each clearly different from the next.
- **Colour, 60-30-10.** The ground takes most of the space, ink and its tints most of the rest, and the strong colour one tenth: only what matters most. Greys lean towards the ground's colour. Never pure black on pure white.
- **Two typefaces at most.** Large titles get `line-height: 1` to `1.1` and `letter-spacing: -0.02em`; text gets 1.5 to 1.6 and lines of 45 to 70 characters.
- **One strong left edge** that most things share, and one thing that breaks it on purpose. Centre a title on a poster or an invitation, not a whole page.
- **Space does the grouping.** Three times as much between groups as inside them. Before you draw a box, try space, then a thin line, then another ground colour.
- **Change the rhythm.** Wide after narrow, picture after text, quiet after loud. No two sections in a row are built the same way.
- **Real pictures or real drawings**, big enough to look into. Inline SVG drawn for this page, never emoji as icons.
- **Numbers people compare line up**: `font-variant-numeric: tabular-nums`.
- **Movement once**, where it explains or delights. Not a fade on every section.

A good start for the CSS:

```css
body { margin: 0; background: var(--ground); color: var(--ink); font: 400 clamp(1.05rem, 1rem + .25vw, 1.2rem)/1.55 var(--text); }
h1 { font: 600 clamp(2.8rem, 8vw, 6.4rem)/1.02 var(--title); letter-spacing: -.02em; text-wrap: balance; margin: 0; }
h2 { font: 600 clamp(1.8rem, 3.4vw, 2.9rem)/1.1 var(--title); letter-spacing: -.01em; text-wrap: balance; }
p { max-width: 62ch; text-wrap: pretty; }
small, figcaption { font-size: .82em; color: color-mix(in oklab, var(--ink) 70%, var(--ground)); }
```

## What gives a machine away

Leave all of these out: a purple or blue-violet gradient; titles filled with a gradient; glass panels; three or more equal cards, each with an icon, a heading and a line; cards inside cards; a coloured stripe down a card's left side; a small capital-letter label over every heading; emoji in headings and buttons; everything centred; every corner equally round with the same soft shadow; "Unlock", "Elevate", "Seamless", "Discover the magic"; invented quotes and figures.

## Before you say it's done

- [ ] Squint at the picture: one thing leads, then a second, then the rest.
- [ ] Say what someone would remember tomorrow. If nothing, make that part bigger or bolder.
- [ ] Take one thing away. It's nearly always better.
