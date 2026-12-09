---
name: deck
description: Make or change a PowerPoint deck that tells a convincing story. Load this before writing any slides, and when asked to edit, restyle or tighten an existing .pptx.
---

# Making a deck that lands

You build decks from a JSON spec with `deck_build`, check them with `deck_check`, and render them with `deck_render`. Never write PowerPoint XML or python-pptx code yourself: the tools guarantee the file opens cleanly in PowerPoint.

## Work in this order

1. **Read the sources** (brief, notes, attachments). Pull out the facts, numbers, dates and names you'll need. Note the audience and what they must decide.
2. **Write the storyline first**, in `story.md`, before any slide:
   - Audience, and the one question on their mind.
   - The governing thought: one sentence that answers it. This is the whole deck in a line.
   - The ask: what you want them to approve, fund or do.
   - 8 to 12 slide titles in order. Each title is a full sentence that states a takeaway, with a number where one exists.
   - Read the titles alone, top to bottom. They must tell the whole argument. If one doesn't move the argument forward, cut it. If a step is missing, add it.
3. **Pick a layout per title** using the chooser below.
4. **Write `deck.json`**, then run `deck_build`.
5. **Run `deck_check`** and fix every issue in the spec. Rebuild until it's clean.
6. **Run `deck_render`** so the owner can see the pages.
7. **Run `visual_review`** on the file and fix every high-severity issue, then build and review once more. Stop after two review rounds.
8. **Reply** with the file path, the governing thought, and the titles as a numbered list. Say what you assumed.

To change a deck later, edit `deck.json` and rebuild. To change a `.pptx` you didn't build, run `deck_import` first, which writes a spec you can edit.

## The story

- **Shape.** For leadership: title, then an executive summary slide (the recommendation, the ask and the three reasons), then situation, complication, the resolution in detail, risks and how you'll handle them, the ask again with next steps. For an update: what changed, why it matters, what's next.
- **Answer first.** The recommendation goes on slide 2, not slide 10.
- **One message per slide.** If a slide makes two points, split it or cut one.
- **Titles are takeaways.** Not "Churn analysis" but "Churn fell 4 points once onboarding got shorter". Keep them under 15 words. The body proves the title, nothing else.
- **Numbers carry the argument.** Use the real figures from the sources, with units and time frame. Never invent a number. If one is missing, say so in the notes.
- **Close with the ask.** The last content slide restates the decision you need and the next steps with owners and dates.

## Layout chooser

| The slide's message is... | Use |
|---|---|
| The executive summary (always slide 2): the governing thought, the ask, 2 to 4 reasons | `summary` |
| One number that matters (or 2 to 4) | `kpis` |
| A trend over time | `chart` with `line` (or `column` for few periods) |
| Amounts compared across items | `chart` with `bar` (sorted, largest first) |
| Parts of a whole, 4 parts or fewer | `chart` with `pie`; more parts, use `bar` |
| Metrics in different units compared before/after or pilot/control | `scorecard` (never mix units on one chart) |
| A choice between options | `compare` (highlight the one you recommend) |
| A plan, process or sequence | `timeline` |
| Options against criteria, or detail people will look up | `table` |
| A single bold claim or the governing thought | `statement` |
| A voice from a customer or user | `quote` |
| Two sides (before and after, problem and fix) | `two_col` |
| A real picture, screenshot or chart image you were given | `image` |
| Supporting points that truly are a list | `bullets` (3 to 5 items, at most) |

Never put more than two text-only slides in a row. If you're writing a third bullet slide, find the number, comparison or sequence hiding in it.

## Writing on slides

- If a voice skill is available, load it before writing any text, and follow it.
- Plain words, short sentences, active voice. No em dashes. No filler ("leverage", "robust", "seamless", "in today's fast-paced world").
- Body text under 30 words per slide where you can, 60 at most. Bullets are fragments in parallel grammar.
- Every data slide gets a `source` line. Put detail, caveats and what to say in `notes`.

## Changing a deck you didn't build

When the owner hands you their own .pptx, their template is part of the deck. Keep it.

1. Read it with `deck_import`. Treat that spec as a read-only snapshot of the text, not something to rebuild.
2. Make the changes with `deck_edit` ops: `set_title`, `replace_text`, `set_bullets`, `chart`, `add_slide`, `delete_slide`, `move_slide`, `notes`. Number slides as they were before the call.
3. Their fonts, colors, masters and untouched slides stay exactly as they are. Charts pick up their theme colors.
4. Only rebuild with `deck_build` when they ask you to restyle or redesign it.

## Spec reference

```json
{
  "title": "Onboarding redesign",
  "author": "",
  "theme": "warm",
  "slides": [
    {"layout": "title", "title": "Onboarding redesign: a faster path to first value", "subtitle": "Proposal to the leadership team", "date": "March 2027"},
    {"layout": "summary", "title": "Shorter onboarding pays for itself within two quarters", "ask": "Approve 1.2M for Q2 and Q3", "reasons": [{"head": "Churn tracks onboarding", "text": "Slow starters churn at three times the rate"}, {"head": "The pilot worked", "text": "First value in 6 days instead of 18"}, {"head": "Fast payback", "text": "Under two quarters"}]},
    {"layout": "scorecard", "title": "The pilot beat control on every metric", "columns": ["Metric", "Control", "Pilot"], "rows": [["Days to first value", "18", "6", "-12 days"], ["Day-30 NPS", "14", "38", "+24"], ["Support cost per customer", "40", "44", "+4", "bad"]], "highlight_col": 2},
    {"layout": "statement", "title": "Shorter onboarding pays for itself within two quarters", "support": "Approve 1.2M for Q2 and Q3"},
    {"layout": "kpis", "title": "Slow onboarding is costing us customers", "items": [{"value": "38%", "label": "drop off before first report", "delta": "+6 pts YoY"}, {"value": "11 days", "label": "median time to first value"}]},
    {"layout": "chart", "title": "Churn rises with every extra onboarding day", "type": "line", "categories": ["Q1", "Q2", "Q3", "Q4"], "series": [{"name": "Churn %", "values": [7.1, 7.8, 8.4, 9.2]}], "takeaway": "+2.1 pts in a year", "number_format": "0.0", "source": "CRM, 2026"},
    {"layout": "compare", "title": "Option B gets the most for the least risk", "options": [{"name": "A: Patch", "points": ["Low cost", "Little gain"]}, {"name": "B: Redesign", "points": ["Halves time to value", "Two quarters"], "verdict": "Recommended"}], "highlight": 2},
    {"layout": "timeline", "title": "We can ship in three steps by September", "steps": [{"label": "April", "text": "Research"}, {"label": "June", "text": "Pilot"}, {"label": "Sept", "text": "Roll out"}]},
    {"layout": "table", "title": "B wins on four of five criteria", "columns": ["Criterion", "A", "B"], "rows": [["Cost", "Low", "Medium"], ["Impact", "Low", "High"]], "highlight_row": 2},
    {"layout": "two_col", "title": "...", "left": {"heading": "Today", "items": ["..."]}, "right": {"heading": "After", "items": ["..."]}},
    {"layout": "bullets", "title": "...", "items": ["...", {"text": "...", "sub": "..."}]},
    {"layout": "image", "title": "...", "path": "chart.png", "caption": "...", "items": ["..."]},
    {"layout": "quote", "text": "...", "by": "..."},
    {"layout": "section", "number": "02", "title": "...", "kicker": "..."},
    {"layout": "closing", "title": "Approve the budget today and we start in April", "items": ["Approve 1.2M", "Name a sponsor", "Review the pilot in June"], "contact": ""}
  ]
}
```

Themes: `warm` (cream, terracotta, olive, steel; the default), `cool` (white and navy), `mono` (black and white with one red), `ink` (dark). Any slide can take `notes` and `source`.

A table's `highlight_row` and a compare's `highlight` pick the row or option to stress, counting from 1, or the first words of the row (or option name). `summary` takes 2 to 4 reasons, shown as numbered cards under the ask. `scorecard` takes 2 or 3 value columns; each row is `[metric, values..., change?, "good"|"bad"?]`, the change shows in olive (good, the default) or red (bad), and `highlight_col` (1-based value column) marks the winner. Charts get data labels by default (`"labels": false` turns them off); a bar chart lists the first category on top, so sort largest first. `deck_check` flags a chart whose categories mix units or whose values span more than 50x.

## Before you say it's done

- [ ] The titles alone tell the story, and slide 2 holds the recommendation.
- [ ] Every number came from the sources.
- [ ] No more than two text-only slides in a row; data shows as charts or big numbers.
- [ ] `deck_check` is clean, and the deck rendered.
- [ ] Your reply lists the titles and any assumptions.
