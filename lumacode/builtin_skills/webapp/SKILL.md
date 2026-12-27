---
name: webapp
description: Build or improve a small web app, page or interactive artifact. Games have their own guide, the game skill. Load this before writing HTML, CSS or JavaScript for something people will use in a browser.
---

# Small web apps that feel good every day

## Work in this order

1. **Name the main flow** in one line (for example: add a habit, tick today, see the streak). Everything serves it.
2. **One file first.** A single `.html` with inline CSS and JS, no build step and no CDN, so it works offline and opens by double-click. Split files only when the user asks or it passes ~800 lines.
3. **Build the flow end to end** before any polish.
4. **Run `app_check`** on the page with the clicks that walk through the main flow: it uses a real browser, reports errors, and shows you a picture of the whole page. Fix every error and everything that looks wrong.
5. **Polish** (below), then run `app_check` again.
6. **Run `visual_review`** on the page, with `actions` that put some real content in it, so that it isn't judged empty. It sees every screen and the phone layout. Fix every high-severity issue, then build and review once more. Stop after two review rounds.
7. **Reply** with the path, how to use it in two lines, and anything left out.

## Make it work

- Keep state in one object; render from it; save to `localStorage` after every change and load it on start (guard against bad saved data).
- Handle empty, one and many items. Confirm before deleting anything the user typed.
- No `alert()` for normal feedback; show it in the page.
- No external requests unless asked. Never put secrets in the page.

## Make it feel good

- Clear hierarchy: one primary action, visible without scrolling.
- Use the window. Tools, boards, canvases and dashboards fill it edge to edge and refit when it's resized; only reading text, forms and simple lists keep a column (around 720 px).
- **Picture the moment it's used, and let that decide.** In bed at night: near-black, dim warm or violet tones, no white and no large bright shape, no sound unless asked, the screen kept awake (`navigator.wakeLock`). In the sun: strong contrast. While cooking: huge targets.
- **A thing with one job has one thing on the screen.** Tapping anywhere starts and pauses it. The words and numbers sit inside the thing that moves. Settings fade away while it runs, and the ones that matter (how long, which kind) are labelled. It starts at a useful length and ends gently.
- **Follow the design guide**: choose a direction and write its five decisions down first. A tool people use every day starts from "Quiet tool" and gets one thing that is all its own; something for fun, a mood or a child gets more. `app_check` lists under `design` whatever looks machine-made. Text 16 px or more, spacing on an 8 px grid.
- Light and dark via `prefers-color-scheme`, sufficient contrast.
- Keyboard: Enter submits, Esc cancels, visible focus rings, every input labelled.
- Design for a desktop window first, then make sure it still works at 375 px wide. One layout that adapts, not a phone layout shown on a desktop. Touch targets at least 40 px.
- Small motion only (150 to 200 ms) and respect `prefers-reduced-motion`.

## Before you say it's done

- [ ] The main flow works end to end and survives a reload.
- [ ] `app_check` shows no console errors.
- [ ] Keyboard and small screens work.
