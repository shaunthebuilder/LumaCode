# Writing, chats without a folder, projects in the sidebar (2026-12-14)

Why, from one real email chat: 6 s spent picking a task type before anything started; two draft cards because a word limit
made the model rewrite; the email repeated in the reply between "Draft saved" and file paths; and "apply formatting" edited a file
on disk, so the card never changed. Also: a chat typed "write" could not use the web or game guide, and words inside pasted
material ("report", "policy", "latest") attached the wrong guides.

## 1. No task types
One prompt for every chat, `prompts/task.md`. No picker, no model call before the first prompt, no kind in the UI, API or CLI.
Craft guides still attach by what each message asks for. A skill is simply on or off; the registry keeps storing that in `kinds`
(empty = off), so nobody's settings change.

## 2. Drafts
Tool `draft` replaces `email_draft`. Arguments: `text` (Markdown, required), `format` (email, message, post, letter, text; default
text), `subject`, `to`, `cc`, `title`, `id` (the draft being changed). It writes no file. Drafts live in `meta["drafts"]`, newest
text only: `{id, v, format, title, subject, to, cc, text}`; every version is also in the chat's events.

Event `draft`: `{id: "d1", v: 1, format, title, subject, to, cc, text, words, notes: []}`.
Result for the model: `{"id": "d1", "version": 1, "note": ...}`, the note saying to end the turn without a word about it, plus `"fix": [...]` when
there are faults (dash, stock phrase, email without a greeting or subject). No word limit.

Without an `id`, a call is a change to an earlier draft when the subject or title is the same, or when more than half the words are
the same and either the recipient is the same or neither has a title. Otherwise it's a new draft.

A chat that restarts gets its drafts back in the first prompt. A goal or loop judges them along with the reply.

## 3. Chats without a folder
`POST /sessions` without `dir` makes a chat whose working folder is `<session>/work`, inside LumaCode's own data. Deleting the chat
takes it along. `meta["chat"]` and the summary's `chat` are true. The model is told there is no project folder, to answer in the
reply or with `draft`, and to make a file only when asked.

## 4. Eyes on what was asked
Attached pictures go into the prompt itself, and the text of attached documents too (up to 12,000 characters each, 40,000 a message).
`visual_review` gets the user's own words and their attached pictures, and says for each visible thing asked for whether it's met.
A turn that changes something people look at, and ends without looking at it, gets one reminder to look.

## 5. Sidebar
Chats first, then projects. The + on a project shows again on hover (the rule was lost in ee213e7). Right-click, or the ... button, on
a project opens a menu: New task here, Show in Finder, Delete project. Deleting moves its chats to `sessions-trash` after an Undo
window; the folder on disk is never touched.
