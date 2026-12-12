---
name: study
description: Make a study page with a quiz for a school topic, pitched at a given grade, as one offline HTML file. Load this for revision notes, worksheets, quizzes, exam prep or "teach me" requests.
---

# Study pages that teach, then test

You write the content as a JSON spec and `study_build` turns it into one HTML file with the layout, diagrams, a working quiz, scoring and print styles built in. Don't hand-write the quiz code.

## Work in this order

1. **Pin the level.** Grade or age, board or syllabus if known (check the profile), and how long the reading and the quiz should take. Default: 15 minutes reading, 10 questions.
2. **List what must be learned**: the key ideas, terms and skills the syllabus expects at this level, and the common mistakes. If sources were given, cover everything in them and nothing beyond the level. If photos were attached, read ALL their OCR `.txt` files in full first (one `cat` over `attachments/**/*.txt`; never `head -c`), and list every textbook section heading (like `2.4 Expanding brackets`): each one needs a section or example on the page.
3. **Write `study.json`** (spec below, with `minutes` for reading and `quiz_minutes` for the quiz), then run `study_build`. It measures reading words, quiz minutes and textbook coverage. If it doesn't report `checks_ok`, do what its message says and rebuild, at most 3 builds.
4. **Run `app_check`** on the page if it's available: no console errors, the quiz scores correctly.
5. **Run `visual_review`** on the file and fix every high-severity issue, then build and review once more. Stop after two review rounds.
6. **Reply** with the path, the topics covered, and the reading and quiz minutes study_build measured, never an estimate of your own.

## Teaching rules

- Explain before you test. Every quiz question must be answerable from the page.
- Short paragraphs, everyday examples the learner knows, one new idea at a time. Define a term the first time it appears and add it to `key_terms`.
- Use a labelled diagram for anything with parts, stages or a cycle.
- Worked examples show every step, then the answer.
- Mix questions: about a third recall, the rest understanding and application ("What would happen if...", "Which explains..."). Wrong choices should be the mistakes learners really make.
- Every question gets an `explain` that teaches, not just "Correct!".
- Accuracy over flourish. If you're not sure a fact is right at this level, leave it out.
- No em dashes.

## Diagrams

Write simple inline SVG: `viewBox="0 0 640 360"`, shapes and arrows with `stroke-width` 2 or more, labels as `<text>` at `font-size` 16 or more, at most 4 colors. Label every part. Arrows show direction of flow. Or use `path` for an image file in the project.

## Spec reference

```json
{
  "title": "The water cycle",
  "subject": "Science",
  "grade": "Grade 6",
  "minutes": 15,
  "quiz_minutes": 15,
  "intro": "Water on Earth keeps moving. In this page you'll learn **how** and **why**.",
  "sections": [
    {
      "heading": "Evaporation",
      "body": "The sun heats water in seas and lakes...",
      "diagram": {"svg": "<svg viewBox='0 0 640 360'>...</svg>", "caption": "The four stages of the water cycle"},
      "key_terms": [{"term": "Evaporation", "meaning": "Liquid water turning into water vapour"}]
    }
  ],
  "examples": [
    {"question": "Why do puddles dry faster on a hot day?", "steps": ["Heat gives water particles more energy", "More particles escape as vapour"], "answer": "Evaporation is faster when it's warmer."}
  ],
  "quiz": [
    {"type": "mcq", "q": "What makes water evaporate?", "choices": ["Heat from the sun", "Wind only", "The moon", "Salt"], "answer": 0, "explain": "The sun's heat gives water particles the energy to escape as vapour."},
    {"type": "truefalse", "q": "Clouds are made of water vapour.", "answer": false, "explain": "Clouds are tiny liquid droplets; vapour is invisible."},
    {"type": "short", "q": "Name the stage where vapour turns back into liquid.", "accept": ["condensation"], "explain": "Cooling vapour condenses into droplets."}
  ],
  "summary": ["The sun drives the cycle", "Four stages repeat forever"]
}
```

`body`, `intro` and `explain` take Markdown (bold, italic, lists). `short` answers match case-insensitively against `accept`.

## Before you say it's done

- [ ] Every quiz question is answerable from the page, and every `explain` teaches.
- [ ] The level fits the grade: words, examples, length.
- [ ] Every diagram is labelled.
- [ ] The page built, and `app_check` (if available) found no errors.
