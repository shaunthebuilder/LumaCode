---
name: doc
description: Make, revise or review a Word document (.docx) such as a memo, proposal, report, letter or policy. Load this before writing a document, and when asked to edit or comment on someone's .docx.
---

# Making a Word document people read

You build documents from a JSON spec with `doc_build`, check them with `doc_check`, and render them with `doc_render`. To change someone else's document, use `doc_revise`, which writes tracked changes they can accept or reject. Never write Word XML or python-docx code yourself.

## Work in this order

1. **Read the sources.** Note the reader, what they must decide or do, and the facts and numbers you'll use.
2. **Outline first**, in `outline.md`: the bottom line in one or two sentences, then the headings in order. Read the headings alone; they should carry the argument.
3. **Write `doc.json`**, then run `doc_build`.
4. **Run `doc_check`** and fix every issue in the spec. Rebuild until it's clean.
5. **Run `doc_render`** so the owner can see the pages and the page count.
6. **Run `visual_review`** on the file and fix every high-severity issue, then build and review once more. Stop after two review rounds.
7. **Reply** with the path, the bottom line, the page count and any assumptions.

To edit a document you built, change `doc.json` and rebuild. To edit a `.docx` someone else wrote, run `doc_import` to read it as a spec, then use `doc_revise` with exact find and replace pairs, so every change shows as a tracked change. Keep each `find` short and unique.

## Shape by type

- **Decision memo.** Recommendation and the decision needed, in the first paragraph. Then background (short), options compared in a table, risks with mitigations, next steps with owners and dates.
- **Proposal.** The problem in the reader's terms, the proposed answer, what it costs and returns, the plan, what you need from them.
- **Report or update.** Summary of what changed and what it means, then sections by topic, then what's next. Data in tables.
- **Letter.** Purpose in the first line, the detail, the ask, a plain close.

## Writing

- If a voice skill is available, load it before writing, and follow it.
- Bottom line first, in every section too. Short paragraphs (2 to 4 sentences). Plain words, active voice, no em dashes, no filler.
- Use real headings (level 1 for sections, level 2 inside them), never bold paragraphs posing as headings.
- Use a table whenever you compare things on more than one attribute.
- Callouts only for the one thing the reader must not miss.
- Never invent facts or numbers. If something is missing, write "[to confirm: ...]" and list it in your reply.

## Spec reference

```json
{
  "title": "Decision memo: onboarding redesign",
  "subtitle": "For the leadership team",
  "author": "",
  "date": "10 March 2027",
  "page": "A4",
  "theme": "warm",
  "blocks": [
    {"type": "heading", "level": 1, "text": "Recommendation"},
    {"type": "para", "text": "Approve **1.2M** for the redesign. It pays back within *two quarters*."},
    {"type": "callout", "tone": "info", "title": "Decision needed", "text": "Approve by 20 March to start in April."},
    {"type": "bullets", "items": ["First point", "Second point"]},
    {"type": "numbered", "items": ["Step one", "Step two"]},
    {"type": "table", "columns": ["Option", "Cost", "Impact"], "rows": [["A", "Low", "Low"], ["B", "Medium", "High"]], "highlight_row": 2},
    {"type": "quote", "text": "...", "by": "..."},
    {"type": "image", "path": "chart.png", "caption": "Churn by quarter", "width_in": 6},
    {"type": "pagebreak"},
    {"type": "toc"}
  ]
}
```

Inline `**bold**` and `*italic*` work in `para`, list items and table cells. A table's `highlight_row` picks the row to stress, counting from 1, or the first words of the row. `page` is `A4` or `Letter`. Themes: `warm`, `cool`, `mono`.

## Before you say it's done

- [ ] The first paragraph says what the reader needs to know or decide.
- [ ] Headings alone carry the argument.
- [ ] `doc_check` is clean and the page count fits what was asked.
- [ ] Your reply lists assumptions and anything marked to confirm.
