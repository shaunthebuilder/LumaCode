---
name: doc
description: Make, revise or review a Word document (.docx) such as a memo, proposal, report, letter or policy, with charts, diagrams and key figures where they help. Load this before writing a document, and when asked to edit or comment on someone's .docx.
---

# Making a Word document people read

You write a JSON spec, `doc_build` turns it into a Word file, `doc_check` lints it, and `doc_render` shows the pages. The tools draw the charts and diagrams. To change someone else's document, use `doc_revise`, which writes tracked changes they can accept or reject. Never write Word XML or python-docx code yourself.

## Work in this order

1. **Read the sources.** Note the reader, what they must decide or do, and the facts and numbers you'll use.
2. **Outline first**, in `outline.md`: the bottom line in one or two sentences, then the headings in order. Read the headings alone; they should carry the argument. Mark where a table, chart or diagram would replace a paragraph.
3. **Write `doc.json`**, then run `doc_build`.
4. **Run `doc_check`** and fix every issue in the spec. Rebuild until it's clean.
5. **Run `visual_review`** on the file, fix every high-severity issue, then build and review once more. Stop after two rounds.
6. **Run `doc_render`** so the owner can see the pages and the page count. It says how full the last page is.
7. **Reply** with the path, the bottom line, the page count and any assumptions.

To edit a document you built, change `doc.json` and rebuild. If the build is refused, the file has been changed since (often by the user, by hand): make the change with `doc_revise` (`track: false`) on the file itself and leave the spec alone. To edit a `.docx` someone else wrote, run `doc_import` to read it, then use `doc_revise` with exact find and replace pairs, so every change shows as a tracked change. Keep each `find` short and unique.

## Shape by type

- **Decision memo** (1 to 2 pages). `"cover": "band"`. The recommendation and the decision needed, in the first paragraph and a callout. Then background (short), options compared in a table, risks with mitigations, next steps with owners and dates.
- **Proposal** (2 to 5 pages). The problem in the reader's terms, the proposed answer with one diagram of how it works, what it costs and returns, the plan, what you need from them.
- **Report or update.** A summary with `kpis`, then sections by topic with charts where numbers move, then what's next. Over 6 pages: `"cover": "page"` and a `toc`.
- **Explainer for someone new to it.** Open with a scene they can picture (a person, a place, what happens in five seconds). Compare each part with what they use at home, by name. The first chart shows the biggest change over the years, a second one something it changed for people. Say what it does badly too, and end with what it means for them. Plain words: no "rail", "ecosystem" or "adoption" without saying what it is. Amounts also in their currency.
- **A page count is a promise.** Asked for two pages, fill two: no page ends more than a quarter empty, so move or resize the chart, or add the example that was left out.
- **Status update** (half a page). One `status` block, no other blocks: `{"type": "status", "status": "Amber: the clean-up slipped a week", "achieved": "...", "next": ["up to three priorities"], "risks": "...", "need": "Approve by 20 March"}`. `status` opens with Green, Amber or Red; `need` is a dated ask or the word `nothing`.
- **Letter or policy.** `"cover": "none"`. Purpose in the first line, the detail, the ask, a plain close. No figures.

## Show it when showing is quicker

| You're writing about... | Use |
|---|---|
| Two to four headline numbers | `kpis` |
| A trend, or amounts compared | `figure` with `"kind": "chart"` |
| Steps in order | `figure` `flow` (or `numbered` for short instructions) |
| Steps with decisions or loops | `figure` `graph` |
| Who does what | `figure` `swimlane` |
| How a system is built | `figure` `layers`, or `pipeline` for data moving through |
| A plan over months | `figure` `roadmap` |
| Priorities on two scales | `figure` `matrix` |
| Shares of a whole | `figure` `donut` |
| Anything compared on two or more attributes | `table` |
| Two sides of one question | `columns` |
| The one thing the reader must not miss | `callout` (one or two per document) |

One or two figures in a short memo, about one a page in a report, none where a sentence does it. Say in the text before each figure what the reader should see in it.

## Writing

- If a voice skill is available, load it before writing, and follow it.
- Bottom line first, in every section too. Short paragraphs (2 to 4 sentences). Plain words, active voice, no em dashes, no filler.
- Use real headings (level 1 for sections, 2 and 3 inside them), never bold paragraphs posing as headings.
- Captions state the point ("Cycle time fell to three days"), not the topic. Figures and tables number themselves, so don't type "Figure 1".
- Never invent facts, numbers, owners, dates or how a risk is handled. Your own suggestion reads as one: "We propose...". If something is missing, write "[to confirm: ...]" and list it in your reply.

## Themes

`"theme": "blue"` is the default: navy and light blue. Use `"warm"` (terracotta, olive, steel) only when the owner asks for a warm, softer or editorial look. `cool` and `mono` exist for explicit requests. Never set colors or fonts yourself.

## Spec

```json
{
  "title": "Roll out invoice matching to five entities",
  "subtitle": "Decision memo for the finance leadership team",
  "kicker": "Decision memo", "author": "", "date": "10 March 2027",
  "page": "A4", "theme": "blue", "cover": "band",
  "blocks": [
    {"type": "heading", "level": 1, "text": "Recommendation"},
    {"type": "para", "text": "Approve **0.4M** to take invoice matching from the pilot to five more entities. It pays back within *two quarters*."},
    {"type": "callout", "tone": "info", "title": "Decision needed", "text": "Approve by 20 March to start in April."},
    {"type": "kpis", "items": [{"value": "3 days", "label": "median cycle time, from 11", "delta": "-73%", "good": true}, {"value": "98%", "label": "fields read correctly"}, {"value": "0.4M", "label": "saved each quarter"}]},
    {"type": "heading", "level": 1, "text": "The pilot cut cycle time every month"},
    {"type": "para", "text": "Each rule we added took a hand-off away, and the median fell from 10.8 days to 3.0."},
    {"type": "figure", "kind": "chart", "chart": "column", "categories": ["Jul", "Aug", "Sep", "Oct"], "series": [{"name": "Median days", "values": [10.8, 8.2, 5.1, 3.0]}], "highlight": "Oct", "caption": "Median cycle time fell to three days"},
    {"type": "heading", "level": 2, "text": "How it works now"},
    {"type": "figure", "kind": "flow", "steps": [{"label": "Receive", "text": "Mailbox and portal", "icon": "mail"}, {"label": "Match", "text": "Order, receipt, price", "icon": "link"}, {"label": "Approve", "text": "Exceptions only", "icon": "check"}, {"label": "Pay", "text": "On the discount date", "icon": "money"}], "caption": "Four steps replace fourteen hand-offs"},
    {"type": "heading", "level": 1, "text": "Expanding beats waiting or rebuilding"},
    {"type": "table", "columns": ["Option", "Cost", "Saving a year", "Risk"], "rows": [["Pause", "0", "0", {"text": "Low", "tone": "positive"}], ["Expand", "0.4M", "1.6M", {"text": "Medium", "tone": "gold"}], ["Rebuild", "2.1M", "2.0M", {"text": "High", "tone": "negative"}]], "highlight_row": 2, "caption": "Expand returns most for the money"},
    {"type": "columns", "left": {"heading": "What we gain", "items": ["Eight days off each invoice", "Early payment discounts"]}, "right": {"heading": "What we accept", "items": ["Supplier data needs a clean-up", "Two approvers per entity"]}},
    {"type": "bullets", "items": ["Wrong matches: a two percent limit and a daily sample", {"text": "Outage", "sub": ["The old process stays on standby", "Switch back takes an hour"]}]},
    {"type": "quote", "text": "We closed October on day six for the first time.", "by": "Regional controller"},
    {"type": "heading", "level": 1, "text": "Next steps"},
    {"type": "numbered", "items": ["Approve the budget (CFO, 20 March)", "Name two approvers per entity (controllers, 31 March)"]}
  ]
}
```

Other blocks: `{"type": "toc"}`, `{"type": "pagebreak"}`, `{"type": "image", "path": "screen.png", "alt": "...", "caption": "...", "width_in": 6}`, `{"type": "code", "text": "...", "lang": "sql"}`.

Figures take the same fields on every page:

```json
[
  {"type": "figure", "kind": "graph", "nodes": [{"id": "in", "label": "Invoice in", "kind": "start"}, {"id": "ok", "label": "Within 2%?", "kind": "decision"}, {"id": "fix", "label": "Person checks"}, {"id": "pay", "label": "Pay", "kind": "end"}], "edges": [{"from": "in", "to": "ok"}, {"from": "ok", "to": "pay", "label": "Yes"}, {"from": "ok", "to": "fix", "label": "No"}, {"from": "fix", "to": "ok"}]},
  {"type": "figure", "kind": "swimlane", "stages": ["Receive", "Match", "Pay"], "lanes": [{"label": "Agent", "cells": ["Read", {"text": "Match", "tone": "accent"}, "Post"]}, {"label": "Finance", "cells": [null, {"text": "Fix exceptions", "tone": "gold"}, null]}]},
  {"type": "figure", "kind": "layers", "layers": [{"label": "Channels", "items": ["Email", "Portal"]}, {"label": "Agents", "items": ["Reader", "Matcher"]}, {"label": "Data", "items": ["Orders", "Suppliers"]}], "side": "Security"},
  {"type": "figure", "kind": "pipeline", "stages": [{"label": "Collect", "items": [{"label": "Invoices", "text": "Every 5 minutes"}]}, {"label": "Clean", "items": [{"label": "Rules", "text": "40 checks"}]}]},
  {"type": "figure", "kind": "roadmap", "periods": ["Q2", "Q3", "Q4"], "lanes": [{"label": "Rollout", "bars": [{"text": "North", "from": "Q2"}, {"text": "Europe and Asia", "from": "Q3", "to": "Q4"}]}]},
  {"type": "figure", "kind": "matrix", "x": "Effort", "y": "Value", "quadrants": ["Do first", "Plan", "Fill in", "Skip"], "items": [{"label": "Matching", "x": 22, "y": 86, "highlight": true}, {"label": "Archive search", "x": 80, "y": 18}]},
  {"type": "figure", "kind": "donut", "parts": [{"label": "Price", "value": 52}, {"label": "Missing order", "value": 28}, {"label": "Duplicate", "value": 20}], "center": "600", "center_label": "a week"},
  {"type": "figure", "kind": "bars", "items": [{"label": "North", "value": 92, "target": 80}, {"label": "Asia", "value": 54, "target": 80}], "max": 100, "unit": "%"},
  {"type": "figure", "kind": "before_after", "before": {"value": "11 days", "label": "Before"}, "after": {"value": "3 days", "label": "After"}, "change": "-73%"}
]
```

- `cover`: `band` (title on a color band, the usual choice), `page` (a cover page of its own), `none`.
- `chart` in a figure is column, bar or line; `unit` is % or a word. Callout tones: info, note, success, warning, risk. Tones for cells: accent, positive, negative, gold, info, neutral.
- `**bold**` and `*italic*` work in `para`, list items and table cells. `highlight_row` picks a row by number from 1 or by its first words; `"total": true` sets the last row as a total. `page` is `A4` or `Letter`.
- Icons (optional): chart, growth, warning, money, team, user, clock, file, mail, idea, shield, check, target, zap, database, building, globe, chat, workflow, cpu, filter, sync, code, cloud, lock, search, settings, package, truck, ship, link, flag.

## Before you say it's done

- [ ] The first paragraph says what the reader needs to know or decide.
- [ ] Headings alone carry the argument.
- [ ] `doc_check` is clean, you looked at the pages, and the page count fits what was asked.
- [ ] Your reply lists assumptions and anything marked to confirm.
