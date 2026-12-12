---
name: learning-material
description: Build school study notes and a matching mouse-only quiz for a topic, pitched at a specific grade, from a topic name alone or from photos/scans of a textbook or workbook (JPEG, HEIC, folder or zip). Produces local HTML files (dense notes with illustrations, and a Cambridge-style paper whose mark scheme stays hidden until finished), plus A4 PDFs or a two-side revision sheet on request. Builds to exactly the reading and quiz times asked for without leaving out anything the source covers. Use for revision packs, notes, worksheets, quizzes, tests or study guides for a school subject, not for every short homework answer. Defaults to the child in the user's profile.
allowed-tools: Bash, Read, Write, Edit, Glob, Grep
---

# Learning material (LumaCode, local models)

This file holds every rule and number the builder checks. Read it once. Then read
`example-10-6.json` once: a complete pack that passes the build at 10 min read and
6 min quiz. Copy its shape. You don't need `references/` or the scripts' source.

`LM` = this skill's folder (the one holding this file). Run scripts by absolute
path: `python3 "$LM/scripts/build.py" ...`. Work in the task's folder: `ingest/`,
`content.json` and `out/` live there.

## The whole job is about 8 tool calls

1. **Source.** `cat ingest/pages.md ingest/anchors.json` in one call. If there is no
   `ingest/` but there are photos (jpg, heic, zip, folder), call the `ingest_photos`
   tool with the attached paths, then read `ingest/pages.md` and `ingest/anchors.json`.
   Don't run `ingest.py` or write your own OCR: OCR runs outside the sandbox. If it has almost no words, stop and say OCR failed.
   A topic with no photos: build the ledger from the Cambridge framework for her stage
   and say so in one line.
2. **Example.** `cat "$LM/example-10-6.json"`.
3. **Figures.** One call:
   `python3 -c "import json,sys; e=json.load(open(sys.argv[1]))['entries']; [print(k,'|',v.get('term','')) for k,v in e.items()]" "$LM/assets/library.json" | grep -iE 'word1|word2|word3'`
   with 3 to 6 words from the topic. Use only keys it prints. None fit: draw a widget.
4. **Plan file.** `mkdir -p .lm`, then write `.lm/state.md`: `## Plan` (times, tier targets from the
   table below, the ledger items, section titles with what carries each, figure keys,
   quiz questions with type and marks, summing to the target) and `## Progress`
   (one line: "next: write content.json"). Keep it under 40 lines.
5. **Write and build in ONE call.** `cat > content.json <<'EOF'` with the whole pack,
   then on the next line of the same command:
   `python3 "$LM/scripts/build.py" content.json --out ./out 2>&1 | tail -40 | tee .lm/last-build.txt`
6. **Fix and rebuild in ONE call** per round: a `python3 - <<'EOF'` script that loads
   content.json, changes only the fields a THIN/OFF line names, saves it, then the
   same build line. Fix every THIN/OFF line in the same round, not one per round.
7. Stop when the build's last line before `built:` reads
   `every topic clears the floor and fits its time`.
8. **Check the key, no tool call.** For every question, find the line in your notes
   and in pages.md that says its keyed answer and its `why`. If either disagrees,
   fix the quiz to match pages.md and rebuild ("managed retreat lets low-value land
   flood", never "protects" it; "hold the line" keeps existing defences).
9. **Deliver** (final message, see the end).

**Don't plan prose in your thinking.** Decide the plan in a few lines, then write the
text straight into the file. Thinking is for choices, not drafts.

**Never read `scripts/*.py`.** Every THIN/OFF line says what to change, and the fix
table below maps each one to an edit. Reading build.py costs tens of minutes and
fixes nothing.

**If your context was summarised:** read `.lm/state.md` and
`.lm/last-build.txt`, then continue from the next action. Don't re-read
pages.md in full, this file, or the example; open only the lines you need.

## Defaults

- Learner: the child in the user profile above, with their grade and stage
  (`meta.grade`, e.g. "Grade 6"). State it in one line; don't ask. Nobody in the
  profile and no grade in the request: ask for the grade, one question.
- Times: use the ones in the request. None given and nobody to ask: 20 min read,
  12 min quiz, and say so.
- Only one output asked for ("only notes"): leave out `quiz`. "Only a quiz": topics
  with `title`, `budget` and no `sections`.
- One chapter is one topic: `sections[]` at top level, like the example. Split into
  `topics[]` only when the source has 2+ separate units, or one won't fit 20 min.

## Tier targets (the build checks these numbers)

| Asked | words (cap) | sections | visuals | checks | scenarios | glossary | recall rows | marks | thinking marks |
|---|---|---|---|---|---|---|---|---|---|
| 10 min read, 6 min quiz | 500-620 (660) | 3-4 | 3-5 | 1 | 1 | 5-7 | 6-9 | 12-14 | 40%+ |
| 15 min, 12 min | 800-950 (990) | 4 | 3-6 | 2 | 2 | 6-8 | 8-12 | 22-26 | 55%+ |
| 20 min, 12 min | 1,050-1,250 (1,320) | 4-5 | 4-7 | 2 | 2 | 7-10 | 10-14 | 22-26 | 55%+ |
| 20 min, 18 min | as above | | | | | | | 32-38 | 60%+ |

Always exactly 1 or 2 `misconception` blocks per topic, never 0. Glossary never over
10 terms (more: split the topic).

**Reading time the build computes** must land within 80-115% of the time asked:
words/120 + 1 per non-table visual (svg, figure, chart, widget) + 0.2 per table
+ 1 per check + 0.5 per scenario + 0.15 per recall row + 0.35 per glossary term.
The example: 529 words, 2 tables + 3 other visuals, 1 check, 1 scenario, 7 recall,
5 glossary = 11 min for a 10 min ask.

**Quiz time** must land within 75-125% of the time asked: 1.5 to settle, plus per
question: plain MCQ 0.5 per mark; `twotier` 0.2 + 0.85 per mark; `cloze` 0.2 + 0.3
per gap; `truefalse`/`match`/`sort`/`order`/`selectall`/`label` 0.2 + 0.14 per item;
`hotspot` 0.6; `scale` 0.55. The example's 12 marks (truefalse 3, three MCQs, twotier
3, cloze 3) = 7 min for a 6 min ask.

**Thinking marks** count `probe` "understand", "apply" or "reason". Tag recall
honestly; turn recall into thinking by asking about a consequence or a situation.
No one `type` may own over 30% of the marks (plain MCQs count as one type).
Quiz over 8 min needs a `twotier` and a `cloze`; give both at every tier anyway.

## The coverage ledger (`scope[]`)

Before writing, list every idea the source teaches, one `scope[]` line each:
`{"item": "...", "depth": "core", "terms": ["word", "word"], "anchors": ["id"]}`.

- `core`: an idea the subject examines. Its `terms` must appear in the notes, in the
  glossary or recall sheet, and in at least one quiz question.
- `brief`: a supporting term. `example`: a statistic, date or named event, one
  mention in the notes, not on the recall sheet. `stretch`: marked extra.
- `dropped` only when it needs a prerequisite she lacks (`needs` says which). Never
  drop or demote anything for time or space. A source heading is always `core`.
- `terms` are words that literally appear in your text (case-insensitive). Pick short
  exact words: "tsunami", not "how tsunamis form".
- Every id in `ingest/anchors.json` goes in some line's `anchors`, or in
  `meta.scope_skip` as `{"id": "why it is page furniture"}`. Set
  `meta.anchors` to `"ingest/anchors.json"`.
- ingest also lists the source's "I can ..." checklist lines and its key words as anchors.
- Each ledger item claims at most one heading and one checklist line.
- Write at least 2 ledger items per source section.
- Every key word must appear in the notes.
- **Keep both sides.** When the source lists advantages and disadvantages, causes and
  effects, or several methods, every one of them goes in the notes (a table row each).
- **Teach a method, never just name it.** A ledger line about methods, defences,
  engineering, management or a process (or with `"kind": "method"`) needs, for each
  of its terms, a table row: `Method | How it works | Advantage | Disadvantage`. A
  list like "sea walls, groynes, gabions" teaches nothing; the build fails it.
- **Facts come only from pages.md.** Don't add numbers, places or events it doesn't
  give. Re-check each table row against the page before writing it.
- **A fact stays with its example.** "Lasts 50+ years" is the source's fact about sea
  walls, so never write it as "all hard engineering lasts 50+ years".

## Writing rules the build counts

- Sentences: mean 12 words or fewer, none over 22. One idea per sentence.
- Reading grade at or under the learner's grade minus 1 (5.0 for Grade 6): short words,
  short sentences.
- Prose block 110 words at most; a section at most 65% prose. Put parallel facts in
  a `table`, processes in a widget.
- Model register: under 2 flagged sentences per 100 words. Never write ", which",
  "not only", "as well as", "both ... and", "results in an X-tion", "an increase
  in", "It is ... that", "it is important to", passive "is ...ed by", "allows X to",
  "tends to", or open a sentence with While/Although/However,/Therefore,/Moreover,.
  Write subject, verb, object: "The waves break the cliff", "so the land floods".
- Every hard word is explained where it first appears.

## content.json shape

Top level: `meta`, `scope`, `primer`, `overview`, `sections`, `glossary`, `recall`,
`quiz`. Exactly as in the example.

- `meta`: `topic`, `budget` {`read_min`, `quiz_min`}, `subject` (lower case,
  e.g. "geography"), `stage`, `grade`, `learner`, `time` ("10 min read · 6 min
  quiz"), `source`, `anchors`, `objectives` [{`code`, `text`}].
- `primer`: `intuition` (1 or 2 sentences), `terms` [{`term`, `grade`, `def`}]
  with `def` at most 20 words, `known` [{`term`, `grade`}] for words met at grade 4
  or earlier. **Every glossary and keyterms term must be in `primer.terms` or
  `primer.known`**, with no term in both.
- `overview`: `big_idea`, `must_know` [4-7 "can do" lines the quiz tests].
- `sections[]`: {`n`, `title`, `blocks`[]}. Blocks:
  `prose` {text} · `table` {caption, head[], rows[[]]} · `keyterms` {items[{term, def}]}
  · `check` {q, a} · `misconception` {wrong, right} · `example` {title, problem,
  steps[]} · `callout` {text} · `figure` {key, caption, alt, display_width: 480}
  · `svg` {svg, caption} · `chart` {kind: bar|line, x[], ylabel, series[{name, values[]}], caption}
  · widgets: `flow` {caption, stages[] max 5} · `cycle` {caption, stages[] 3-6}
  · `timeline` {events[{when, what}]} · `layers` {bands[{label, note}]}
  · `venn` {left_title, right_title, left[], both[], right[]}.
  · `scenario` {situation, q, options[4 × {text, why}], best: 0-3, links: "the idea
  it tests"}. Wrong options are real student mistakes; each `why` explains itself.
- `glossary` [{term, def}]: every new term, one line each.
- `recall` [{q, a}]: the whole topic, dense. Every core, brief and stretch item and
  every glossary word appears in some row's q or a. Example items stay off it.
- `quiz`: {`instruction`, `sections`: [{`id`: "A"|"B"|"C", `title`, `questions`[]}]}.
  Every question has `type` (omit for a plain MCQ), `marks`, `probe`, `q`, `why`.
  - plain MCQ: `options`[], `answer` (index), marks 1
  - `truefalse`: `statements` [["text", true], ["text", false], ...] (JSON
    booleans), marks = rows
  - `match`: `pairs` [["left", "right"], ...]
  - `selectall`: `options`[], `answer` [indexes]
  - `twotier`: `tier1` {q, options, answer}, `tier2` {q, options, answer} (the
    reason), marks 2-3, probe "reason"
  - `cloze`: `text` with `{0}`, `{1}`, `{2}` gaps, `gaps` [{options, answer}],
    marks = gaps
  - `order`: `steps` [in the right order]; `sort`/`label`/`hotspot`/`scale`: see
    `references/quiz-design.md` only if you need them.
  Nothing is typed: every question is answered with the mouse.

## Fix table (one edit per THIN/OFF line, all in one round)

| THIN/OFF says | Edit |
|---|---|
| `WORD CAP` / `reads in ~N min, over` | Turn a prose paragraph into a table; cut a second example or stretch callout. Never cut a ledger item |
| `reads in ~N min, under` / `words N < M` | Add a table row or a sentence per core idea |
| `paper takes ~N min, over/under` | Remove or add one MCQ or a truefalse row; recompute with the quiz formula |
| `quiz N marks < M` | Add MCQs (1 mark each) or truefalse rows |
| `THINKING SHARE` | Turn recall MCQs into situation questions, probe "understand" |
| `X owns N% of the marks` | Swap one question of that type for another type |
| `no twotier` / `no cloze` | Add one |
| `SCOPE "x" ... notes never use: y` | Put word y in the notes, or change the ledger's `terms` to the word you used |
| `SCOPE ... not on the glossary or the recall sheet` | Add a recall row naming it |
| `SCOPE ... no question ... touches it` | Put one of its terms in a question's text |
| `SCOPE: the source's anchor X is in no topic's ledger` | Add X to the right ledger line's `anchors` |
| `SCOPE "x" METHOD: how it works is never said for y` / `no advantage or disadvantage for y` | Add a table row for y: Method, How it works, Advantage, Disadvantage, from pages.md |
| `TERMS: named but never defined or explained: x` | Add x to `primer.terms` with a def (or `primer.known`), or a table row saying what x is |
| `MARK SCHEME: QN is worth M but ...` | Do what the line says: set `marks` to the count it names, add a row or gap per mark, or delete `answer_text` |
| `REVISION: the recall sheet misses ...` | Add recall rows naming each listed thing |
| `TERMS: taught but neither on the list nor in primer.known: x` | Add x to `primer.terms` (with grade, def) |
| `TERMS: "x" is from grade N ... move it to primer.known` | Move it |
| `TERMS: "x" is defined in N words` | Shorten the def to 20 words |
| `LONG SENTENCES` / `N sentences over 22` / `READS TOO HARD` | Split the named sentences |
| `MODEL REGISTER` | Rewrite each quoted sentence as the arrow says |
| `prose block ... over 110` / `% prose, over 65%` | Split it, or move facts into a table |
| `SCENARIO N` | Four options, each with text and why; `best` 0-3; a `links` line |
| `glossary N < M` / `recall N < M` / `checks` / `visuals` / `misconceptions` | Add one |
| `missing illustration` | Use a key the library listed, or a widget |

## Deliver

Final message, short:
- the absolute paths of `out/study.html` and `out/quiz.html`;
- the reading and quiz times built, from the last build;
- the `COVERAGE VERDICT` line from the last build, copied word for word.
  **Claim only what a build line or a command you ran shows, and quote it.** Never
  write "nothing was left out", "verified", "tested" or "checked" on your own word;
- `out/LICENCES.txt` must travel with the files.

PDFs only when asked: add `--pdf` to the build. A two-side revision sheet only when
asked: `references/revision-sheet.md`.
