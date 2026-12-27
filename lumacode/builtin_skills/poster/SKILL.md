---
name: poster
description: Make one printed page people see on a wall or in their hand, such as a poster, sign, notice, flyer, certificate or printed card. Load this before writing it.
---

# A poster that works from two metres away

Somebody glances at it for three seconds, on the move. Make those three seconds enough.

## Work in this order

1. **Write the three-second version first:** one headline of at most eight words, and the one thing to do. If only that survived, would it still work?
2. **Choose one big picture idea** that says it without words: a drawing in inline SVG, or a real photo from `find_pictures`. It takes a third to half of the page. Small icons in boxes are not a picture.
3. **Add at most 40 more words.** Say what to do instead ("bikes go in the basement rack"), never only what not to do. Leave out reasons they already know, long lists and anything they could argue with. Never ask readers to police or touch each other's things. If a place, a date or a phone number isn't known, use words that are true anywhere, or tell the owner in your reply; don't invent one. "The ground-floor bike room" is an invention unless they said it exists.
4. **Write one `.html`** with everything inside, sized for A4 upright: `@page { size: A4; margin: 0 }` and one 210mm by 297mm sheet that nothing spills out of. Then `pdf_build` it and look at the page.
5. **`visual_review`** once, fix what's really wrong, build the PDF again, and stop.
6. **Reply** in two lines: the PDF, and only what they must fill in or decide.

## What makes it good

- Headline 60 pt or more, everything else at least 22 pt. Nothing smaller, credits aside.
- Fill the sheet: the picture and words reach all four parts of it, with even margins. No empty bottom third, no page dots, no decoration without a job.
- Nothing cut off: every drawing has room inside its `viewBox`. Break headlines by sense with `<br>`, never leaving one word alone on a line.
- **Follow the design guide**: choose a direction that suits the subject and write its five decisions down first. Two or three colours with strong contrast, one or two typefaces, and one shape or picture so large that the edge crops it.
- **Tone:** a neighbour with a sense of humour, not an office. A light joke or a kind picture gets more done than a rule. Never "please note", "kindly", "strictly" or red capitals, unless there's real danger.
- Check it at thumbnail size: is it still clear what it's about?
