# Plan: visual decks, documents and workbooks

Status: done, shipped in 0.6. Tested with plain prompts to Qwen4 and opened in PowerPoint, Word and Excel. The figure table below is the spec they were built from; the guides in
`lumacode/builtin_skills/` are the current reference.

One theme, one set of figures, three file types. Figures come from the owner's visual-assets design system, rebuilt so
they live inside `deck`, `doc` and the new `sheet` skill. No extra skill is added for them.

## Decisions
- Themes: `blue` is the default everywhere; `warm` only when asked. `cool`, `mono`, `ink` still load but aren't advertised.
- `lumacode/office/theme.py` (done) owns colours and fonts. No other file may hold a hex colour. Machine-only fonts come
  from settings.json `office_fonts`; the repo never names them.
- Figures are drawn once, through a small canvas with two back ends. In PowerPoint they become native, editable shapes.
  In Word and Excel they become a PNG made by headless Chrome (`channel="chrome"`, as in `appcheck.py`).
- PowerPoint shapes stay conservative: rectangle, rounded rectangle, ellipse, chevron, homePlate, straight connectors,
  text boxes, native tables and charts, pictures. No freeforms, groups, SmartArt, gradients or SVG parts.
- Workbooks are written with XlsxWriter (already installed with python-pptx). Existing workbooks are changed by patching
  only the touched XML parts with lxml, so charts, images, pivots and macros survive. No openpyxl.
- The builder decides layout. The model writes content in a short JSON spec and never gives coordinates or colours.

## Canvas (`office/canvas.py`)
Units are inches, origin top-left. Colours are role names from theme.py, `cat:0`..`cat:5`, `cat_tint:0`.., or a hex.
Every drawing call is clipped to nothing: the figure must keep inside its box.

    class PptxCanvas(slide, theme, warnings: list, where: str)
    class HtmlCanvas(theme, w, h)          # .png(path, scale=2) renders, .html() returns the page
      box(x, y, w, h, fill=None, line=None, radius=0.0, weight=0.75, shape="rect", name="figure")
          # shape: rect | ellipse | chevron | pentagon (homePlate)
      text(x, y, w, h, paras, lo=12, hi=18, color="ink", font="body", bold=False, italic=False, align="l", anchor="t", pad=0.0)
          # paras: str, or list of str | (text, scale, color, bold). Picks the largest size in lo..hi that fits and
          # returns it. Adds a warning naming `where` when it does not fit at lo.
      line(x1, y1, x2, y2, color="line", weight=1.0, dash=False, arrow=False)
      icon(name, x, y, size, color="accent")   # unknown name draws nothing and adds a warning
      ring(x, y, size, parts, hole=0.62)       # parts: [(value, color)]; pptx: native doughnut chart

Both back ends share one `fit_size()` so a figure breaks lines the same way in both.

## Figures (`office/figures.py`)
`draw(cv, spec, x, y, w, h)` dispatches on `spec["kind"]`; `validate(spec, where)` raises ValueError naming the field;
`png(spec, theme_name, path, w, h=None)` draws on an HtmlCanvas. `KINDS` maps kind to function.

| kind | spec | looks like |
|---|---|---|
| `flow` | `steps: [{label, text?, icon?, state?: done/active/todo}]` 3-6 | chevron row, text cards beneath |
| `hero` | `value, label, text?, stats?: [{value, label, icon?, delta?, good?}]` 0-4 | dark banner with a huge number, stat cards below |
| `before_after` | `before: {value, label, text?}, after: {...}, change?` | two tinted halves, arrow between, change pill |
| `bars` | `items: [{label, value, text?, target?}], max?, unit?` 2-8 | horizontal meters with target tick |
| `donut` | `parts: [{label, value}], center?, center_label?` 2-6 | ring with centre number, legend with values |
| `chart` | `type: column/bar/line, categories, series, unit?, highlight?` | used by Word only; decks and sheets have native charts |
| `layers` | `layers: [{label, items: [str | {label, icon?}]}]` 2-6, `side?` | stacked architecture bands with chips |
| `pipeline` | `stages: [{label, items: [{label, text?, icon?}]}]` 2-6 | columns of cards, coloured rule, arrows between |
| `swimlane` | `stages: [str], lanes: [{label, cells: [str | null | {text, tone?}]}]` | roles by stages grid with tinted chips |
| `roadmap` | `periods: [str], lanes: [{label, bars: [{text, from, to?, tone?}]}], now?` | workstreams over time |
| `matrix` | `x, y, quadrants?: [4 texts], items: [{label, x, y, highlight?}]` | items on two scales from 0 to 100 |
| `graph` | `nodes: [{id, label, kind?: step/decision/start/end/store, icon?}], edges: [{from, to, label?}], dir?: right/down` | flowchart or system map, laid out automatically, max 12 nodes |

## Work packages
Each has one owner, its own files, and runs its own tests. Nobody commits; the orchestrator reviews, then commits.

1. **Canvas and simple figures**: canvas.py, figures.py with flow, hero, before_after, bars, donut, chart; icons copied in.
2. **Diagrams**: diagrams.py with layers, pipeline, swimlane, graph, registered in figures.KINDS.
3. **Sheet builder**: sheet.py build, check, render, with tests.
4. **Sheet editor**: sheet_edit.py read and patch, with tests.
5. **Deck**: figure layouts, polish of every existing layout, deck theme part, guide.
6. **Doc**: cover, kpis, chart and figure blocks, guide.
7. **Wiring**: tools, routing, preview, visual review, sheet guide, README; a test that builds every example in every guide.
8. **Live test**: one deck, one document, one workbook by Qwen4 from plain prompts, 15 to 20 minutes in all; fix what fails.

## Done when
- Files open in PowerPoint, Word and Excel on this Mac with no repair prompt.
- Every JSON example in the three guides builds and passes its own check, by test.
- The full test suite passes, apart from `test_vendor_served` (needs `vendor/node_modules`, absent in a worktree).
- The orchestrator has looked at every figure in both themes.
