---
name: deck
description: Make or change a PowerPoint deck (.pptx) that tells a convincing story with real charts and drawn diagrams. Load this before writing any slides, and when asked to edit, restyle or tighten an existing .pptx.
---

# Making a deck that lands

You write a JSON spec, `deck_build` turns it into a PowerPoint file, `deck_check` lints it, and `deck_render` shows it. The tools do all the drawing: charts are real PowerPoint charts, diagrams are real editable shapes. Never write PowerPoint XML or python-pptx code, and never draw a diagram as an image yourself.

## Work in this order

1. **Read the sources** (brief, notes, attachments). Pull out the facts, numbers, dates and names. Note the audience and what they must decide.
2. **Write the storyline first**, in `story.md`, before any slide:
   - Audience, and the one question on their mind.
   - The governing thought: one sentence that answers it. This is the whole deck in a line.
   - The ask: what you want them to approve, fund or do.
   - 8 to 12 slide titles in order (fewer if they asked for a short deck). Each title is a full sentence that states a takeaway, with a number where one exists.
   - Next to each title, the layout that shows it best, from the chooser below.
   - Read the titles alone, top to bottom. They must tell the whole argument. Cut what doesn't move it forward, add the step that's missing.
3. **Write `deck.json`**, then run `deck_build`.
4. **Run `deck_check`** and fix every issue in the spec. Rebuild until it's clean.
5. **Run `visual_review`** on the .pptx, fix every high-severity issue, then build and review once more. Stop after two rounds.
6. **Run `deck_render`** so the owner can see the pages.
7. **Reply** with the file path, the governing thought, and the titles as a numbered list. Say what you assumed.

To change a deck you built, edit `deck.json` and rebuild. If the build is refused, the file has been changed since (often by the user, by hand): make the change with `deck_edit` on the file itself and leave the spec alone.

## The story

- **Shape.** For leadership: title, then an executive summary (the recommendation, the ask, the reasons), then situation, complication, the answer in detail, risks and how you'll handle them, then the ask again with next steps. For an update: what changed, why it matters, what's next.
- **Answer first.** The recommendation goes on slide 2, not slide 10.
- **One message per slide.** If a slide makes two points, split it or cut one.
- **Titles are takeaways.** Not "Churn analysis" but "Churn fell 4 points once onboarding got shorter". Under 15 words. The body proves the title, nothing else.
- **Numbers carry the argument.** Use the real figures from the sources, with units and time frame. Never invent a number, an owner, a date or a fix for a risk. If one is missing, say so in the notes, or word it as a proposal.
- **Close with the ask.** The last slide restates the decision and the next steps with owners and dates.

## Choose the layout from the message

| The slide says... | Use |
|---|---|
| The executive summary (slide 2): the ask and 2 to 4 reasons | `summary` |
| One number matters more than everything else | `hero` |
| Two to four numbers side by side | `kpis` |
| It was X, now it's Y | `before_after` |
| A trend over time | `chart` `line`, or `column` for 8 periods or fewer |
| Amounts compared across items | `chart` `bar`, largest first |
| How a total builds up from its parts | `chart` `waterfall` |
| Parts of a whole, up to 6 | `donut` |
| Progress or scores against a target | `bars` |
| Metrics in different units, before and after | `scorecard` (never mix units on one chart) |
| Steps that happen one after another | `flow` |
| Steps with decisions, branches or loops | `graph` |
| Who does what, step by step | `swimlane` |
| Data or work moving through stages | `pipeline` |
| A system in layers, or a stack | `layers` |
| Where each idea sits on two scales | `matrix` |
| A plan with workstreams | `roadmap` |
| A few dated milestones | `timeline` |
| A choice between options | `compare`, with the one you recommend highlighted |
| Options against criteria, or detail people look up | `table` |
| Two sides that balance | `two_col` |
| One bold claim | `statement` |
| Someone's own words | `quote` |
| A picture or screenshot you were given | `image` |
| Points that truly are a list | `bullets` (3 to 5 items) |

**Variety.** At least half the slides between the title and the close show a chart, a big number or a diagram, using three or more different layouts. Never put two text-only slides (`bullets`, `two_col`, `statement`, `quote`) in a row: find the number, comparison or sequence hiding in the second one.

## Writing on slides

- If a voice skill is available, load it before writing any text, and follow it.
- Plain words, short sentences, active voice. No em dashes. No filler ("leverage", "robust", "seamless").
- Under 30 words of body text per slide where you can, 60 at most. Labels in diagrams are 1 to 4 words, their `text` under 10.
- Every slide with data gets a `source`. Detail, caveats and what to say go in `notes`.

## Themes

`"theme": "blue"` is the default: navy and light blue on white. Use `"warm"` (cream, terracotta, olive, steel) only when the owner asks for a warm, softer or editorial look. `cool`, `mono` and `ink` (dark) exist for explicit requests. Never set colors or fonts yourself.

## Spec

Every slide needs `layout`, and a `title` unless it's a `statement` or a `quote`. Any content slide can also take `kicker` (a small label above the title; it shows the section by itself), `takeaway` (one line that says so what), `source` and `notes`.

```json
{
  "title": "Faster invoices", "author": "", "theme": "blue",
  "slides": [
    {"layout": "title", "title": "Invoices can clear in three days", "subtitle": "Proposal to the finance leadership team", "date": "March 2027"},
    {"layout": "summary", "title": "Matching invoices by agent saves 1.6M a year", "ask": "Approve 0.4M to roll out from April", "reasons": [{"head": "The pilot worked", "text": "Median cycle time fell from 11 days to 3"}, {"head": "It pays back fast", "text": "Under two quarters at pilot volumes"}, {"head": "Risk is contained", "text": "People still approve every exception"}]},
    {"layout": "section", "title": "Where the time goes"},
    {"layout": "hero", "title": "One change took eight days out of every invoice", "value": "73%", "label": "faster invoices", "text": "Median cycle time, pilot region", "stats": [{"value": "4,200", "label": "invoices a week", "icon": "file"}, {"value": "0.4M", "label": "saved each quarter", "delta": "+12%", "good": true}], "source": "Pilot logs, 2026"},
    {"layout": "kpis", "title": "Waiting, not work, fills the cycle", "items": [{"value": "14", "label": "hand-offs per invoice", "icon": "shuffle"}, {"value": "2.1 days", "label": "median wait in a shared inbox", "delta": "+0.4 vs 2025", "good": false}, {"value": "98%", "label": "fields read correctly", "trend": [91, 94, 96, 98]}], "source": "Pilot logs, 2026"},
    {"layout": "before_after", "title": "Invoices now clear in three days, not eleven", "before": {"value": "11 days", "label": "Before", "text": "Fourteen hand-offs"}, "after": {"value": "3 days", "label": "After", "text": "Five steps"}, "change": "-73%"},
    {"layout": "chart", "title": "Cycle time fell every month of the pilot", "type": "column", "categories": ["Jul", "Aug", "Sep", "Oct"], "series": [{"name": "Median days", "values": [10.8, 8.2, 5.1, 3.0]}], "number_format": "0.0", "unit": "days", "highlight": "Oct", "takeaway": "Each rule we added removed a hand-off.", "source": "Pilot logs, 2026"},
    {"layout": "chart", "title": "Savings build to 2.3M by year two", "type": "waterfall", "categories": ["Today", "Matching", "Queries", "Discounts", "Run cost", "Year 2"], "series": [{"name": "Saving", "values": [1.1, 0.7, 0.4, 0.5, -0.4, 2.3]}], "unit": "M", "number_format": "0.0"},
    {"layout": "donut", "title": "Price differences cause half of all exceptions", "parts": [{"label": "Price", "value": 52}, {"label": "Missing order", "value": 28}, {"label": "Duplicate", "value": 20}], "center": "600", "center_label": "a week"},
    {"layout": "bars", "title": "Two regions are ready to start now", "items": [{"label": "North", "value": 92, "target": 80}, {"label": "Europe", "value": 81, "target": 80}, {"label": "Asia", "value": 54, "target": 80}], "max": 100, "unit": "%"},
    {"layout": "scorecard", "title": "The pilot beat control on two of three measures", "columns": ["Metric", "Control", "Pilot"], "rows": [["Days to clear", "11", "3", "-8 days"], ["Manual touches", "14", "5", "-9"], ["Cost per query", "40", "44", "+4", "bad"]], "highlight_col": 2},
    {"layout": "flow", "title": "Five steps replace fourteen hand-offs", "steps": [{"label": "Receive", "text": "Mailbox and portal", "icon": "mail", "state": "done"}, {"label": "Read", "text": "Fields pulled out", "icon": "file", "state": "done"}, {"label": "Match", "text": "Order, receipt, price", "icon": "link", "state": "active"}, {"label": "Approve", "text": "Exceptions only", "icon": "check"}, {"label": "Pay", "text": "On the discount date", "icon": "money"}]},
    {"layout": "graph", "title": "Every failed match goes back with a reason", "nodes": [{"id": "in", "label": "Invoice in", "kind": "start"}, {"id": "match", "label": "Match to order", "icon": "link"}, {"id": "ok", "label": "Within 2%?", "kind": "decision"}, {"id": "fix", "label": "Person checks", "icon": "user"}, {"id": "pay", "label": "Pay", "kind": "end"}], "edges": [{"from": "in", "to": "match"}, {"from": "match", "to": "ok"}, {"from": "ok", "to": "pay", "label": "Yes"}, {"from": "ok", "to": "fix", "label": "No"}, {"from": "fix", "to": "match"}]},
    {"layout": "swimlane", "title": "People step in only when a rule fails", "stages": ["Receive", "Match", "Pay"], "lanes": [{"label": "Agent", "cells": ["Read", {"text": "Match", "tone": "accent"}, "Post"]}, {"label": "Finance", "cells": [null, {"text": "Fix exceptions", "tone": "gold"}, null]}]},
    {"layout": "pipeline", "title": "Data passes three checks before it posts", "stages": [{"label": "Collect", "items": [{"label": "Invoices", "text": "Every 5 minutes", "icon": "mail"}]}, {"label": "Clean", "items": [{"label": "Rules", "text": "40 checks", "icon": "filter"}]}, {"label": "Match", "items": [{"label": "Orders"}, {"label": "Receipts"}]}]},
    {"layout": "layers", "title": "The agent sits on systems we already run", "layers": [{"label": "Channels", "items": ["Email", "Portal", "EDI"]}, {"label": "Agents", "items": ["Reader", "Matcher", "Resolver"]}, {"label": "Data", "items": ["Orders", "Suppliers", "Contracts"]}], "side": "Security and audit"},
    {"layout": "matrix", "title": "Start with matching: high value, low effort", "x": "Effort", "y": "Value", "quadrants": ["Do first", "Plan", "Fill in", "Skip"], "items": [{"label": "Three-way match", "x": 22, "y": 86, "highlight": true}, {"label": "Contract reading", "x": 78, "y": 80}, {"label": "Archive search", "x": 80, "y": 18}]},
    {"layout": "compare", "title": "Expanding now gives the best return for the risk", "options": [{"name": "Pause", "points": ["No cost", "No gain"]}, {"name": "Expand", "points": ["Five more entities", "Same team"], "verdict": "Recommended"}, {"name": "Rebuild", "points": ["New platform", "Twelve months"]}], "highlight": 2},
    {"layout": "table", "title": "Three risks, each with an owner", "columns": ["Risk", "What we do", "Level"], "rows": [["Wrong match posted", "Two percent limit, daily sample", {"text": "Low", "tone": "positive"}], ["Supplier data gaps", "Clean-up in April", {"text": "Medium", "tone": "gold"}], ["System outage", "Old process stays on standby", {"text": "Low", "tone": "positive"}]], "highlight_row": 2},
    {"layout": "two_col", "title": "Matching is solved; approvals are not", "left": {"heading": "Working", "items": ["Bank file matching", "Query routing"]}, "right": {"heading": "Still manual", "items": ["Second signature", "Tax sign-off"]}},
    {"layout": "bullets", "title": "Three things must be true by April", "items": ["Supplier data: gaps under 2%", {"text": "Access: read rights in all five entities", "sub": "Requested in February"}, "People: two approvers named per entity"]},
    {"layout": "statement", "text": "Most of the delay is waiting, not work.", "support": "Measured across 14 entities over two quarters"},
    {"layout": "quote", "text": "We closed October on day six for the first time.", "by": "Regional controller"},
    {"layout": "roadmap", "title": "Every region is live by December", "periods": ["Q2", "Q3", "Q4"], "now": "Q2", "lanes": [{"label": "Product", "bars": [{"text": "Matcher", "from": "Q2", "tone": "accent"}, {"text": "Resolver and alerts", "from": "Q3", "to": "Q4"}]}, {"label": "Rollout", "bars": [{"text": "North", "from": "Q2"}, {"text": "Europe", "from": "Q3"}, {"text": "Asia", "from": "Q4"}]}]},
    {"layout": "timeline", "title": "Three dates to hold us to", "steps": [{"label": "April", "text": "Budget and access", "state": "active"}, {"label": "June", "text": "Five entities live"}, {"label": "September", "text": "Savings reviewed"}]},
    {"layout": "closing", "title": "Approve 0.4M today and we start in April", "items": [{"text": "Approve the budget", "owner": "CFO", "date": "20 March"}, {"text": "Name two approvers per entity", "owner": "Controllers", "date": "31 March"}], "contact": ""}
  ]
}
```

That example shows every layout once. A real deck uses the 8 to 12 that fit its story. `image` takes `path` (a file in the project), `alt`, `caption` and up to 4 `items`.

Limits and options:

- `kpis` 2 to 4 items; `flow` 3 to 6 steps; `graph` 2 to 12 nodes, 1 to 20 edges, node `kind` start, end or decision, `"dir": "down"` for tall flows; `layers` 2 to 6 with 1 to 6 items; `pipeline` 2 to 6 stages; `swimlane` one cell per stage, `null` for empty; `roadmap` 2 to 12 periods, 1 to 7 lanes; `matrix` positions 0 to 100, quadrant names in the order top left, top right, bottom left, bottom right.
- `chart` types: column, bar, line, area, stacked, stacked_bar, pie, waterfall. `unit` is %, $, K, M or a word. `highlight` picks one category out. Sort bars largest first. A waterfall takes one series of signed changes; the first and last bars are totals unless `totals` names others.
- `highlight_row` and `highlight` pick by number from 1 or by name. Tones for table cells, roadmap bars and swimlane cells: accent, positive, negative, gold, info, neutral.
- `state` on steps: done, active, todo. `delta` is the change; `good` true or false colors it.
- Icons (optional, only where they help): chart, growth, warning, money, team, user, clock, file, mail, idea, shield, check, target, zap, database, building, globe, chat, pencil, workflow, cpu, filter, sync, code, cloud, server, lock, key, search, settings, package, truck, ship, plane, link, list, flag, bell, download, upload.

## Changing a deck you didn't build

When the owner hands you their own .pptx, their template is part of the deck. Keep it.

1. Read it with `deck_import`. Treat that spec as a snapshot of the text, not something to rebuild.
2. Make the changes with `deck_edit` ops: `set_title`, `replace_text`, `set_bullets`, `chart`, `add_slide`, `delete_slide`, `move_slide`, `notes`. Number slides as they were before the call.
3. Their fonts, colors, masters and untouched slides stay exactly as they are.
4. Rebuild with `deck_build` only when they ask you to restyle or redesign it.

## Before you say it's done

- [ ] The titles alone tell the story, and slide 2 holds the recommendation.
- [ ] Every number came from the sources.
- [ ] Half the slides or more show a chart, a big number or a diagram, in three or more layouts.
- [ ] `deck_check` is clean, and you looked at the rendered slides.
- [ ] Your reply lists the titles and any assumptions.
