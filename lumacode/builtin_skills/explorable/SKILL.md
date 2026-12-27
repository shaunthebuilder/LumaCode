---
name: explorable
description: Make something interactive that shows how a thing works or happens (a simulation, animated explainer, science toy, instrument, "what if" model). For a game with score and levels use the game skill. Load this before writing it.
---

# Something you understand by playing with it

One `.html` file, no libraries. The person changes something, sees what happens at once, and gets the idea without reading a page of text.

## Work in this order

1. **Write down the one idea** they should walk away with, and the 3 to 6 moments that lead to it, in order. Check the science with one or two searches when a number or order matters.
2. **Choose what they control**: one main thing to drag, slide or press that changes the outcome, not only a Next button. The best control asks a question: "How heavy is your star?" gives a different ending for light and heavy.
3. **Build the scene first**, filling the window: a canvas that refits, objects drawn with light, glow and texture, and a calm state that already moves before anyone touches it.
4. **Then the cause and effect**: every step of the control changes the picture smoothly, over time, so they can see it happen.
5. **`app_check`** with actions that use the main control and wait (`wait_ms`) for each moment. **Look at the pictures**: is the subject the right size, in view, and plain to see? Fix, and check every moment again, the last one too, then again at phone size.
6. **`visual_review`** once, fix what's serious, and stop. **Reply** in at most four short lines.

## Getting the scene right

- Work in the scene's own units: `const S = Math.min(W, H)`, and give every size and speed as a share of it (a star's radius is `0.16 * S`). Sizes in real units, or sizes that forget the window, end up as a blob that covers the screen or a dot nobody sees.
- `ctx.setTransform(dpr, 0, 0, dpr, 0, 0)` at every resize. Never let scales pile up from one frame to the next.
- Keep the main subject in the middle and clear of the panels. Panels sit at the edges, small, on a half-transparent ground, and never overlap each other: at phone width stack them in one bar at the bottom.
- **Follow the design guide** for the colours, the words and the panels: choose a direction from the subject and write its five decisions down first.
- Light makes it beautiful: radial gradients, additive glow (`globalCompositeOperation = "lighter"`), a few hundred particles, a soft vignette. Several layers that move at different speeds.
- One `state`, one `update(dt)` with `dt` capped at 1/30, one `draw()`. Ease every change; nothing jumps.

## Getting the idea across

- One short line of text at a time, beside what it explains, changing with the moment. Plain words for the age of the person; a true comparison ("squeezed to the size of a city") beats a number.
- Two or three endings or surprises to find, so there's a reason to try again. Show quietly which ones they've found.
- "Again" is always one tap away. Mouse and touch both work. Sound is optional, soft, and off until they turn it on.
- Be right. Where you've simplified (sizes, speeds, colours), say so in one small line.

## Before you say it's done

- [ ] You saw a picture of every moment, and the subject is clear in each.
- [ ] The main control changes the outcome, not just the page.
- [ ] It works at phone width with nothing on top of anything else.
