---
name: page
description: Make one beautiful web page people read or carry with them, such as a trip plan, guide, invitation, recipe, story, explainer or comparison. For tools with buttons and saved data use the webapp skill; for something to play with, explorable. Load this before writing the HTML.
---

# A page worth opening

One `.html` file with its CSS and any JavaScript inside. The content does most of the work, so get it right first, then make it lovely.

## Work in this order

1. **Picture the reader** in one line: who opens it, on what, where, and what they need in that moment. A trip page is read on a phone, in the sun, with no signal.
2. **Get the facts.** `web_search`, then `fetch_page`, for everything that could be wrong or have changed: opening hours, prices, closing days, travel times, distances, train numbers, dates. Three to six pages are enough. What you can't confirm, leave out, or say "check before you go" beside it.
3. **Get real pictures** with one `find_pictures` call: a wide one for the top, and one for each main place, dish or part, the most famous sight first. Look at them, and replace any that's dull or wrong. In the page, use them as `images/<name>.jpg`, with `alt` text and the credits in small print at the end.
4. **Write the page**, then `app_check` it. Look at the pictures it returns, desktop and phone. Fix, then check again.
5. **`visual_review`** once, fix the high-severity issues, and stop.
6. **Reply** in at most four short lines. If `app_check` named a `one_file`, that's the file to send to a phone: say so.

## What makes it good

- **Useful before pretty.** Decide for the reader: one plan, with times, how long each thing takes, how to get from one to the next, what it costs, and what to do if it rains, runs late or someone's tired. Real names of real places. No "explore local cuisine": name the place and the dish.
- **Nothing they'll have to look up later.** For a trip: a clock time on every stop, two or three named places to eat and one area or place to stay with a price range, how to get there with one clear pick, what to book ahead, what to pack, what to do about heat, rain and toilets with a child, and a number to call. A recipe has the shopping list, an event the parking. Leave out whatever doesn't apply.
- **Plain, warm sentences.** Read each aloud once; if a person wouldn't say it, rewrite it.
- **The first screen** has the full-width photo with the title on it (dark shading under the words), and the two or three facts they'll want most.
- **Say why, once.** Each main item gets one line that makes them look forward to it: a story, an odd fact, a thing to spot. For a child, a small challenge that keeps the place's rules ("find the elephant with two bodies"): look and count, never touch, tap, strike or climb what's old, and never ask a guide to.
- **Easy to find your place.** Sections in the order they'll be used. On a long page a small sticky bar jumps to them. Addresses are links to `https://www.google.com/maps/search/?api=1&query=...`, phone numbers are `tel:` links.

## The look

- Take the colours from the photos and the subject: one deep colour, one bright one, a warm or cool off-white. Not the default purple, not grey cards on white.
- Two system typefaces with character: a serif such as Georgia or "Iowan Old Style" for titles, the system sans for text. Titles large (clamp(2.2rem, 8vw, 4.5rem)), text 17px or more, lines under 70 characters.
- Vary the sections: a full-width photo, then a timeline, then a two-column block, then a short list. Not the same card ten times.
- Photos at 3:2 or wider with `object-fit: cover`, rounded or running off the edge, never stretched, never tiny.
- Good at 390 px first, then use the space on a desktop: wider photos, two columns. Nothing scrolls sideways. Touch targets 44 px. Text on photos always has shading under it.
- One small touch that delights: ticking off what's done (kept in `localStorage`), a photo that opens large, a countdown. One, working.

## Before you say it's done

- [ ] Everything they asked for is there, and every fact came from a page you read or is marked to check.
- [ ] The phone picture looks as good as the desktop one: no cut-off words, no empty first screen.
- [ ] Every picture shows what its caption says.
