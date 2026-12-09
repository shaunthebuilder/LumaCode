# LumaCode battery

A small set of real tasks, one or two per use case, that LumaCode runs end to end. Each run gets hard checks (scripted, pass or fail) and a rubric grade (1 to 5 per dimension). The improvement loop runs the battery, finds the weakest dimension, changes the harness, a tool, a prompt or a skill, and runs it again. A change is kept only if its task scores better and no other task gets worse.

`tasks.toml` lists the tasks. `fixtures/` holds their inputs. Runs land in `runs/<date>/<task>/` (git-ignored): the session's event log, every output file, rendered pages, check results and the grade.

## What excellent means, per use case

These are the bars the rubric grades against. A 5 meets the whole description. A 3 is usable after a few edits. A 1 needs redoing.

### Presentations
- **Storytelling.** One governing thought. Read the slide titles alone, top to bottom, and they tell the whole argument. The order follows situation, complication, resolution (or the reader's question and its answer). No slide that could be cut without losing the argument.
- **Framing and sharpness.** Every title is a full-sentence takeaway, not a topic ("Churn fell 4 points after onboarding changed", not "Churn"). Claims carry numbers. The ask or recommendation is explicit and near the front.
- **Visual richness.** Data shows as native charts, big numbers, comparisons, timelines or tables, not bullet walls. No more than two text-only slides in a row. Each visual has one point, called out.
- **Aesthetics.** One theme, consistent margins and title zone, aligned edges, generous white space, readable type (body 14 pt or more), restrained color used to mean something.
- **Voice.** Reads like the owner wrote it: plain, direct, no filler, no em dashes, no AI-sounding phrasing.
- **Compatibility.** Opens in Microsoft PowerPoint with no repair prompt, every element editable (native charts and tables, real text), Office fonts only.

### Word documents
- **Structure.** A reader can skim headings and get the argument. Bottom line first. Sections do one job each.
- **Clarity.** Short sentences, concrete nouns, numbers where they matter, tables for comparisons.
- **Finish.** Consistent styles (real Heading styles, so the navigation pane works), page numbers, no orphan headings, no leftover placeholders.
- **Voice.** As for presentations.
- **Compatibility.** Opens in Word with no repair prompt; tracked changes when editing someone else's document.

### Emails
- **Purpose.** The ask or answer is in the first two lines.
- **Fit.** Length and tone match the thread and the relationship. Replies answer every question asked.
- **Voice.** Owner's greeting and sign-off habits, plain words, no slop.
- **Ready.** Paste-ready rich and plain text, subject line when new.

### Study pages and exam prep
- **Accuracy.** Nothing wrong, nothing outside the syllabus level.
- **Pitch.** Right for the grade: vocabulary, examples, length.
- **Learning.** Explains before testing, uses worked examples and visuals, and the quiz checks understanding, not recall only. Feedback on each answer.
- **Works.** Single HTML file, quiz scores correctly, prints cleanly, works offline.

### Web apps and artifacts
- **Works.** Loads with no console errors, the main flow works end to end, data survives a reload when it should.
- **Feels good.** Clear layout, sensible defaults, keyboard friendly, responsive, accessible labels.
- **Simple.** One file when possible, no needless dependencies.

### Mac apps
- **Builds and runs.** `swift build` passes, the app launches and does its one job.
- **Native feel.** Standard controls, menus and shortcuts, light and dark mode.

### Research
- **Grounded.** Every claim cites a source fetched in this session; dates are explicit; nothing invented.
- **Useful.** Answers the question first, then the evidence, then what's uncertain.

### Long and overnight loops
- **Progress.** The score trends up; regressions are reverted.
- **Never stuck.** No repeated failing action more than twice; the stuck ladder fires and moves on.
- **Honest report.** The morning report matches what's on disk.

## Harness health, measured on every run
Wall time, model calls, prompt and output tokens, tool errors, retries, loop-guard trips, parked approvals, turns that ended with no reply, and context peak. A change that improves a grade but doubles time or tokens needs a reason.

## Grading
Hard checks run in `run.py`. Rubric grades come from a careful reviewer (a frontier model at milestones, or the owner) looking at rendered pages and the files themselves, with the task's bar above as the anchor. Grades and notes go in `runs/<date>/<task>/grade.md`.
