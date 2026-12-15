---
name: sheet
description: Make, change or analyse an Excel workbook (.xlsx), such as a dashboard from data, a tracker or project plan with a Gantt, a table with live formulas, or edits to someone's existing file. Load this before touching any spreadsheet or CSV the user wants as Excel.
---

# Making a workbook people use

For a new workbook you write a JSON spec and `sheet_build` turns it into an Excel file: formatted tables, live formulas, real Excel charts, dropdowns, print setup. For a workbook somebody already has, `sheet_read` shows what's in it and `sheet_edit` changes it in place. Never write openpyxl, XlsxWriter or pandas-to-Excel code, and never type a number that a formula can work out.

## Pick the path

| They want... | Do this |
|---|---|
| A dashboard or analysis from data (CSV, pasted rows, an existing workbook) | Build: the data on `table` sheets, then a `dashboard` in front |
| A tracker, task list, plan, log or Gantt | Build: one `tracker` sheet, plus a `dashboard` only if they ask |
| A calculation, budget or list with totals | Build: `table` sheets with formulas, `notes` for assumptions |
| A change to a workbook you built | Edit its `.sheet.json` and rebuild, so the charts follow. If the build is refused, the file has been changed since: use `sheet_edit` on it |
| A change to their own workbook | `sheet_read`, then `sheet_edit`. Never rebuild their file |
| A new look or a dashboard for their workbook | `sheet_read` with `"csv": true`, then build a **new** file from the CSVs. Leave the original alone |
| An answer from a spreadsheet | `sheet_read`, work it out with a short script on the CSV, reply with the number |

## Building, in order

1. **Read the data first.** Look at the columns, how many rows, the date range, blanks and odd values. Work out the totals you expect with a quick script, so you can check the workbook against them.
2. **Decide what the reader needs to see**: the 3 to 5 numbers they'd ask for, and the 2 to 4 comparisons behind them. Those are the key figures and charts.
3. **Write `<name>.sheet.json`**, then run `sheet_build`. It returns `figures`: every key figure and chart value it worked out. Check the `subtitle`, the notes and your reply against them. Say "steady", "leads" or "best month" only when those figures show it.
4. **Run `sheet_check`** and fix every issue in the spec. Rebuild until it's clean.
5. **Run `visual_review`** on the .xlsx, fix every high-severity issue, and build once more. Compare the key figures with the totals from step 1.
6. **Reply** with the path, what the data says in two or three sentences, and anything you assumed or found wrong in the data.

## What good looks like

- **The answer is on the first sheet.** Dashboard first, then the data, then notes.
- **Formulas, not typed results.** Margin, totals, days late and shares are formulas, so the workbook stays right when the data changes.
- **Chart titles say what's shown** ("Revenue by month"); the dashboard's `subtitle` says the period and the point.
- **Raw data stays clean**: one row per record, one column per fact, dates as dates, no merged cells, no blank rows.
- **Assumptions are written down** on a `notes` sheet: where the data came from, what each measure means, what was left out.
- **Say the currency only if the data or the owner does.** Otherwise leave `currency` out and say so in your reply.
- Plain names for sheets and columns ("Order list", "Due date"), no em dashes, never an invented number.

## Themes

`"theme": "blue"` is the default: navy and light blue. Use `"warm"` (terracotta, olive, steel) only when the owner asks for a warm, softer or editorial look. `cool` and `mono` exist for explicit requests. Never set colors or fonts yourself.

## Spec: a dashboard from data

```json
{
  "title": "Orders review", "author": "", "theme": "blue", "currency": "$",
  "sheets": [
    {"name": "Overview", "type": "dashboard", "title": "Orders review", "subtitle": "September to November 2026: South leads, margin holds above target",
     "kpis": [
       {"label": "Revenue", "formula": "=SUM(Orders[Revenue])", "format": "money", "note": "=COUNTA(Orders[Order])&\" orders\""},
       {"label": "Margin", "formula": "=SUM(Orders[Margin])/SUM(Orders[Revenue])", "format": "percent", "note": "Target 35%", "good": true},
       {"label": "Late orders", "formula": "=COUNTIFS(Orders[Status],\"Late\")", "format": "int", "good": false}],
     "charts": [
       {"title": "Revenue by month", "type": "column", "from": "Orders", "by": "Date", "values": ["Revenue"], "highlight": "Nov 2026"},
       {"title": "Margin by region", "type": "bar", "from": "Orders", "by": "Region", "values": ["Margin"], "sort": "desc"},
       {"title": "Orders by status", "type": "donut", "from": "Orders", "by": "Status", "values": "count"}],
     "tables": [{"title": "Largest orders", "from": "Orders", "columns": ["Order", "Region", "Revenue"], "sort": "Revenue", "top": 5}],
     "notes": ["Margin is revenue less cost.", "Months follow the order date."]},
    {"name": "Orders", "type": "table", "title": "Orders", "source": "Order system export, 1 December 2026",
     "columns": [
       {"name": "Order"}, {"name": "Region"}, {"name": "Date", "format": "date"}, {"name": "Status"},
       {"name": "Revenue", "format": "money", "total": "sum", "rule": "bars"},
       {"name": "Cost", "format": "money", "total": "sum"},
       {"name": "Margin", "format": "money", "formula": "=[@Revenue]-[@Cost]", "total": "sum"}],
     "rows": [
       ["A-100", "North", "2026-09-03", "Delivered", 8000, 5200], ["A-101", "South", "2026-09-07", "Delivered", 9370, 6110],
       ["A-102", "South", "2026-10-15", "Late", 12110, 7930], ["A-103", "East", "2026-10-19", "Delivered", 7600, 4700],
       ["A-104", "South", "2026-11-03", "Delivered", 15340, 9520], ["A-105", "North", "2026-11-21", "Open", 6710, 4430]]},
    {"name": "Notes", "type": "notes", "blocks": [
       {"heading": "Where this comes from", "text": "Order system export of 1 December 2026, all regions."},
       {"heading": "What was left out", "items": ["Cancelled orders", "Internal transfers"]}]}
  ]
}
```

More than about 30 rows: don't type them. Give `"csv": "orders.csv"` instead of `rows`. Each input column reads the CSV header with its own name, or the one in `"source"`, as in `{"name": "Revenue", "source": "rev_usd", "format": "money"}`; other CSV columns are left out. Dates in the CSV must look like 2026-03-31, so convert them first with a short script that writes a clean CSV.

- **Formats**: text, int, number, money (right for amounts even with no `currency`), percent (0.35 shows as 35.0%), date. `total`: sum, avg, count, min, max. `rule` colors a column: bars, scale, updown, above:100, below:0.
- **Formulas**: in a table, `[@Column]` is this row (`[@[Two words]]` also works). On a dashboard, `Sheet[Column]` is a whole column, using the sheet's name: `=SUMIFS(Order list[Revenue],Order list[Region],"North")`. Use functions every Excel has: SUM, SUMIFS, COUNTIFS, AVERAGEIFS, IF, IFERROR, ROUND, INDEX, MATCH, TEXT, TODAY.
- **Dashboard**: 1 to 6 `kpis` (3 to 5 is best), up to 6 charts (2 to 4 is best), up to 2 ranked tables, up to 4 notes. `good` colors a figure's note green or red.
- **Charts**: type column, bar, line, area, stacked, donut. `by` is a typed column, not a formula; a date column groups by month by itself. `values` is 1 to 4 number columns or `"count"`. `agg` sum, avg or count; `sort` desc or asc; `top` 3 to 12 keeps the largest and gathers the rest.

## Spec: a tracker or plan

```json
{
  "title": "Rollout plan", "author": "", "theme": "blue",
  "sheets": [
    {"name": "Plan", "type": "tracker", "title": "Rollout plan", "source": "Owner: programme office",
     "columns": [
       {"name": "Task"}, {"name": "Owner"},
       {"name": "Status", "format": "status", "options": ["Not started", "In progress", "At risk", "Blocked", "Done"]},
       {"name": "Priority", "format": "choice", "options": ["High", "Medium", "Low"]},
       {"name": "Start", "format": "date"}, {"name": "Due", "format": "date"},
       {"name": "Days", "format": "int", "formula": "=[@Due]-[@Start]"},
       {"name": "Progress", "format": "progress"}, {"name": "Next step"}],
     "rows": [
       ["Budget approved", "Finance", "Done", "High", "2027-03-01", "2027-03-19", 1, "None"],
       ["Supplier data clean-up", "Data team", "In progress", "High", "2027-03-15", "2027-04-16", 0.4, "Fix the last 300 records"],
       ["Access in five entities", "IT", "At risk", "High", "2027-03-22", "2027-04-09", 0.2, "Two approvals missing"],
       ["Train approvers", "Controllers", "Not started", "Medium", "2027-04-12", "2027-04-30", 0, "Book the sessions"]],
     "done": ["Done"], "due": "Due", "gantt": {"start": "Start", "end": "Due", "unit": "week"}}
  ]
}
```

The strip on top counts each status, the share done and what's overdue, all live. Status and choice columns get dropdowns, overdue rows turn red, and new rows typed below behave the same. `progress` runs from 0 to 1. `gantt` is for tasks with a start and an end (`unit` day or week); leave it out of plain lists. One status column per tracker, and no `total` or `rule`.

## Changing a workbook they already have

1. `sheet_read` first: it lists the sheets, their tables, the first rows with formulas, and whether the file holds charts, pivots or macros.
2. Send every change in one `sheet_edit` call. If one op fails, nothing is written. A backup goes to `.luma/backups`.

```json
[
  {"op": "update_rows", "sheet": "Orders", "where": {"Order": "A-102"}, "values": {"Status": "Delivered"}},
  {"op": "append_rows", "sheet": "Orders", "rows": [["A-106", "West", "2026-12-02", "Open", 8400, 5100]]},
  {"op": "append_rows", "sheet": "Budget", "after": {"Item": "Travel"}, "rows": [{"Item": "Training", "Cost": 1200}]},
  {"op": "delete_rows", "sheet": "Orders", "where": {"Status": "Cancelled"}},
  {"op": "set", "sheet": "Budget", "cell": "F2", "formula": "=SUM(C2:C8)"},
  {"op": "add_column", "sheet": "Orders", "name": "Share", "formula": "=[@Revenue]/SUM([Revenue])"},
  {"op": "replace_text", "find": "FY25", "replace": "FY26"},
  {"op": "add_sheet", "name": "Changes", "columns": ["What", "Why"], "rows": [["West added", "New region"]]}
]
```

- Pick rows by what they hold (`where`, `after`), not by counting. Use `set` with a cell only for a single cell outside the rows.
- `append_rows` puts rows after the last one and above any total; `after` puts them below a matching row. A row is a list of the typed columns in order (leave formula columns out) or an object by column name. Formulas, formatting and dropdowns fill themselves in, and totals and charts grow to include the new rows.
- `table` names the table when a sheet holds more than one. Charts, pivots and macros are kept.
- Run `sheet_check` after, then tell the owner exactly which rows, cells or columns changed, and the new totals.

## Before you say it's done

- [ ] The first sheet answers the question without scrolling.
- [ ] The key figures match the totals you worked out from the source.
- [ ] Everything that can be a formula is one, and `sheet_check` is clean.
- [ ] You looked at the rendered pages: no cut-off text, no empty chart.
- [ ] Your reply says what the data shows, what changed, and what you assumed.
