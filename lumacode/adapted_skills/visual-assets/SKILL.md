---
name: visual-assets
description: Make a polished picture file (.png, .svg or .pdf) - an infographic, chart, data story, architecture or system diagram, flowchart, swimlane, data-flow diagram or technical drawing. Use when the user wants the graphic itself, or one for a web page or README. Not for figures in a deck, Word or Excel file, which deck_build, doc_build and sheet_build draw themselves.
allowed-tools: Bash, Read, Write, Edit, Glob, Grep
---

# Visual assets (LumaCode)

You draw the picture as HTML or SVG, and the `picture_build` tool turns it into a sharp .png and shows it to you.
`VA` below is this skill's folder (the one holding this file). Quote it: its path has a space.

`picture_build` puts the skill's fonts and colours in for you. `scripts/render.py` can't make a .png here (no browser
in the shell), and `generate_image.py` and `check_legibility.py` don't run here either. Decorative background: use a
CSS gradient or the dotted grid from the components file.

## The whole job is about 6 tool calls

1. **Pick the nearest example** and read it once. It is the quality bar.

   | You need | Example in `$VA/examples/` | Width |
   |---|---|---|
   | Infographic, one big message | `01-infographic.html` | 1000 |
   | Chart with a summary | `02-dataviz.html` | 1080 |
   | Before, change, after | `03-data-story.html` | 1280 |
   | System design, boxes and arrows | `04-system-design.svg` | own |
   | Classes and interfaces (UML) | `05-design-pattern.svg` | own |
   | Layered architecture | `06-architecture.html` | 1120 |
   | Dimensioned drawing | `07-technical-drawing.svg` | own |
   | Flowchart with decisions | `08-flowchart.svg` | own |
   | Who does what, when (swimlane) | `09-workflow.html` | 1240 |
   | Data-flow diagram | `10-dfd.svg` | own |

   Need another part (table, badge, banner, layer band)? `grep -n '^##' "$VA/templates/components.md"`, then read only
   that section.
2. **Write your own file** in the project, for example `figure.html`: the example's structure and styles with the user's
   content. Leave out its `<link>` or `@import` lines and its comments.
3. **`picture_build`** with `path`, `out_path` and, for .html, the `width` from the table.
4. **Look at the picture and fix.** Fix every line under `problems`, and what you see: arrows that cross a box or miss
   it, text that touches an edge, uneven gaps, large empty areas. Change the file with `edit` and build again. Three
   builds at most.
5. **Reply** with the path and one line on what it shows.

## Rules that keep it good

- The words and numbers are the user's. Never invent a figure, a component or a step. Something missing: leave it out and
  say so.
- One message per picture, as a full sentence in the title: "One removed step doubled activation", not "Funnel".
- HTML with flex or grid for anything with text in boxes: it makes room by itself. SVG only when lines must meet shapes.
- In SVG, text doesn't wrap. Allow 8 px a letter at 14 px (9 px in the mono font) and make the box wider than that, or
  break the text into two `<text>` lines.
- Arrows run straight or at right angles, end on the edge of a box, and are drawn before the boxes. A label on an arrow
  sits on a small `var(--paper)` rectangle.
- Architecture: what works across all layers (a scheduler, a catalog, security) is a rail as tall as all of them.
- Colours only as `var(--...)`: `paper` background, `card` boxes, `ink` and `ink-soft` text, `line` borders, `accent` for
  the one thing that matters, `positive`, `info`, `tint-*` for soft fills. `highlight` once at most.
- Fonts: `var(--font-display)` for the title and big numbers, `var(--font-body)` for text, `var(--font-mono)` for labels
  and code. 14 px or more; 12 px is the floor.
- Gaps of 8, 12, 16, 24, 32, 48 or 64 px.

**Theme**: `theme` on `picture_build`, or `data-theme` on `<html>` or `<svg>`. `warm` is the default, `cool` for technical
work, `mono` for restraint, `blueprint` for drawings. `grep -o '^:root\[data-theme="[a-z]*"' "$VA/templates/tokens.css"`
lists them all; if one carries the name of the company the work is for, use it. One theme for every picture in a job.

**Icons**: a general idea (database, cloud, server, workflow): `cat "$VA/templates/icons/<name>.svg"` and paste it in.
A named product: `python3 "$VA/scripts/icon.py" <name> --color brand` prints its mark; `--search <word>` finds the name.

**Quick graph from text**: write `.d2` or `.dot`, then `python3 "$VA/scripts/render.py" g.d2 --out g.svg` and
`picture_build` on the .svg. Good for a draft with many boxes, plainer than the examples.

## Other files

- **Size**: a figure for a page or slide of known size: pass `width` and `height`, and keep `scale` 2. See-through
  background: `transparent: true`.
- **The .html or .svg itself**: it only carries its look after
  `python3 "$VA/scripts/render.py" figure.html --bundle --out figure-final.html --theme warm` (same for .svg). For an .svg
  also run `xmllint --noout figure-final.svg`, because a browser refuses one with a slip in it. Hand over the bundled file.
- **PDF**: bundle the page with `@page{size:<width>px <height>px;margin:0}` in its style, then `pdf_build`.
