---
name: webapp
description: Build or improve a small web app, page, game or interactive artifact. Load this before writing HTML, CSS or JavaScript for something people will use in a browser.
---

# Small web apps that feel good every day

## Work in this order

1. **Name the main flow** in one line (for example: add a habit, tick today, see the streak). Everything serves it.
2. **One file first.** A single `.html` with inline CSS and JS, no build step and no CDN, so it works offline and opens by double-click. Split files only when the user asks or it passes ~800 lines.
3. **Build the flow end to end** before any polish.
4. **Run `app_check`** on the page: it loads it in a real browser, reports console errors and a screenshot, and can run a short click-through. Fix every error.
5. **Polish** (below), then run `app_check` again.
6. **Run `visual_review`** on the page and fix every high-severity issue, then build and review once more. Stop after two review rounds.
7. **Reply** with the path, how to use it in two lines, and anything left out.

## Make it work

- Keep state in one object; render from it; save to `localStorage` after every change and load it on start (guard against bad saved data).
- Handle empty, one and many items. Confirm before deleting anything the user typed.
- No `alert()` for normal feedback; show it in the page.
- No external requests unless asked. Never put secrets in the page.

## Make it feel good

- Clear hierarchy: one primary action, visible without scrolling.
- System font stack, 16 px base, comfortable spacing on an 8 px grid, max width around 720 px for forms and lists.
- Light and dark via `prefers-color-scheme`, sufficient contrast.
- Keyboard: Enter submits, Esc cancels, visible focus rings, every input labelled.
- Responsive down to 375 px wide. Touch targets at least 40 px.
- Small motion only (150 to 200 ms) and respect `prefers-reduced-motion`.

## Games

- `requestAnimationFrame` loop with delta time, fixed-size canvas scaled to fit, pause on blur, a start screen, a score and a restart. Keep frame work light so it holds 60 fps.

## Before you say it's done

- [ ] The main flow works end to end and survives a reload.
- [ ] `app_check` shows no console errors.
- [ ] Keyboard and small screens work.
