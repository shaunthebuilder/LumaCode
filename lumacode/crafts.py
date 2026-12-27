"""Detect which built-in craft guides a prompt needs, and build the [Harness] preamble that carries them."""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

from lumacode import config, skills

ORDER = ("CleanUp", "deck", "showcase", "doc", "sheet", "study", "email", "game", "explainer", "explorable", "poster", "page", "webapp", "macapp", "research", "design")
MAX_PER_PROMPT = 2
LOOKED_AT = {"page", "poster", "webapp", "explorable", "game"}  # these get the design guide beside their own; a Mac app keeps to the Mac's look
VOICE_CRAFTS = {"deck", "doc", "email"}

_WORDS = {
    "deck": r"pptx|decks?|slides?|presentations?|pitch",
    "doc": r"docx|word doc(?:ument)?|word file|memo|reports?|proposals?|policy",
    "sheet": r"xlsx?|excel|spreadsheets?|workbooks?|trackers?|gantt|pivot",
    "email": r"emails?|e-mails?|reply to|draft a reply|thread\.txt|letters?|(?:teams|slack|whatsapp) message|message to",
    "study": r"study page|quiz|revision|worksheet|exam prep|teach me|grade \d+",
    "game": r"games?|arcade|shooter|platformer|gameplay",
    "explorable": r"interactive|simulations?|simulator|explorable|animated explainer|play(?:ing)? (?:around )?with",
    "poster": r"posters?|flyers?|leaflets?|(?:printed|printable) (?:sign|notice|card)",
    "page": r"(?<![-\d]page )(?:web ?pages?|web ?sites?|landing page|invitation|itinerary)|(?:an?|one|single|the|this|beautiful|nice|lovely|simple|little|small|\w+ful) page(?! (?:word|doc\w*|memo|report|pdf|summary|brief|note|letter|cv|resume))",
    "webapp": r"web app|webpage|html|artifact|dashboard",
    "macapp": r"swiftui|mac app|menu-bar|menubar|macos app",
    "research": r"research|cite|sources|latest|what changed|evidence says?|(?:the )?studies (?:say|show)|worth (?:taking|buying|eating)|should (?:I|we) (?:buy|eat|take|drink|cook with)|(?:safe|healthy|healthier|bad|good) (?:for (?:me|you|us|kids|children)|to (?:eat|take|drink))",
    # Only words about the Mac itself: "clean up this function" and "clear the cache on logout" are about code.
    "CleanUp": r"clean(?:ing)?[ -]?up (?:(?:my|the|this) )?(?:mac(?:book)?|computer|laptop|disk|hard drive|storage)|(?:free|clear|reclaim|get back)(?: up)? (?:(?:some|more|disk|storage|mac) )*space"
               r"|(?:disk|storage|mac|macbook|hard drive) is (?:almost |nearly |getting )?full|(?:running )?(?:out of|low on) (?:disk |storage )?space|junk files",
}
PATTERNS = {k: re.compile(rf"\b(?:{v})\b", re.I) for k, v in _WORDS.items()}
WORD_FILE = re.compile(r"\b(?:docx|word doc(?:ument)?|word file)\b", re.I)  # surely a file; "report" and "proposal" may be text
FILE_NAME = re.compile(r"(?<![\w./~-])(?!thread\.txt)[\w./~-]*[\w-]+\.(?=(?:txt|md|pdf|csv|json|docx?|xlsx?|pptx?|html?|png|jpe?g|eml)\b)", re.I)  # "appointment-letter.txt" is no letter to write
EXT = {".pptx": "deck", ".docx": "doc", ".xlsx": "sheet", ".xlsm": "sheet", ".xls": "sheet", ".csv": "sheet", ".eml": "email", ".html": "webapp", ".swift": "macapp"}

# "Write an email about the deck" makes an email; "make a deck and an email about it" makes both.
_VERB = r"make|build|creat|prepar|produc|design|updat|edit|revis|fix|chang|add|turn|convert|generat"
MADE_TOO = {k: re.compile(rf"\b(?:{_VERB})\w*\b(?:(?!\be-?mail|\bletter|\bmessage)[^.?!\n]){{0,60}}\b(?:{v})\b", re.I) for k, v in _WORDS.items()}
# Everyday words that name a thing to make only after a word for making it: "which app is best?" is a question.
LOOSE = {"poster": re.compile(rf"\b(?:{_VERB})\w*\b[^.?!\n]{{0,60}}\b(?:certificates?|(?:one[- ]page|single[- ]page|printable|print[- ]ready|fridge|pocket|wallet|a4)\b[^.?!\n]{{0,40}}\b(?:sheet|card|guide|checklist|chart|handout|one-pager))\b", re.I),
         "webapp": re.compile(rf"\b(?:{_VERB})\w*\b[^.?!\n]{{0,60}}\b(?:apps?|calculator|planner|timer|stopwatch|counter|metronome)\b", re.I)}
MADE_TOO["research"] = re.compile(r"\b(?:research|cite|look up|find out)\b", re.I)


# A deck about a subject (volcanoes, jazz, the Mughals), made to be looked at, isn't a case for a decision. It gets the
# picture-led guide. Words of work, or a file to work from, keep the business one.
_LOOKED_AT = re.compile(r"\b(?:beautiful\w*|stunning|gorgeous|visual\w*|illustrat\w*|images?|photos?|photographs?|pictures?|themed?|cinematic|immersive|curious|curiosity|"
                        r"animals?|planets?|oceans?|universe|outer space|dinosaurs?|(?:strangest|weirdest|coolest|deadliest|most amazing)|intrigu\w*|inspir\w*|fascinat\w*|wonder|kids?|child\w*|school|class|birthday|family|for my (?!team|boss|manager|clients?|colleagues?|company|work)\w+|friends|history of|story of|(?:\d+|[a-z]+)[- ]year[- ]old)\b", re.I)
_WORK = re.compile(r"\b(?:leadership|board|budget|steerco|stakeholders?|clients?|customers?|investors?|roadmap|proposal|recommend\w*|approv\w*|quarter\w*|kpis?|revenue|"
                   r"strategy|business case|sales|okrs?|team|executives?|status update|brief\.md|notes\.md)\b", re.I)


def showcase(ask: str, attachments=()) -> bool:
    return bool(_LOOKED_AT.search(ask)) and not _WORK.search(ask) and not any(Path(str(a)).suffix.lower() in (".pptx", ".docx", ".xlsx", ".md", ".pdf", ".csv") for a in attachments or ())


# A page that makes someone understand how a thing works, with scenes to play with. Revising for school is the study
# guide's; a page that sells or reports is a page or an app; one toy with no story is the explorable.
_EXPLAINS = re.compile(r"\b(?:explain\w*|teach(?:es|ing)?|lessons?|how [^.?!\n]{2,60}? works?)\b", re.I)
_ON_SCREEN = re.compile(r"\b(?:web ?pages?|web ?apps?|web ?sites?|html|3-?d|animat\w+|interactive)\b", re.I)
_IN_3D = re.compile(r"\b3-?d\b|\bexplainers?\b", re.I)
_NOT_EXPLAINER = re.compile(r"\b(?:our|dashboard|landing page|portfolio|invitation|video|study page|revision|worksheets?|exams?|grade \d+|class \d+|syllabus|textbook)\b", re.I)


# "Explain how the web app logs in" is a question; "make a page that explains..." and "as a web page" ask for a thing.
_MAKES = re.compile(r"\b(?:mak|build|creat|prepar|produc|design|generat|writ)\w*\b|\b(?:as|into) (?:an?|one)\b|\b(?:want|need|give me|show me) (?:an?|one)\b|^\W*(?:an?|one)\b", re.I)


def explainer(ask: str) -> bool:
    if not (_EXPLAINS.search(ask) and _ON_SCREEN.search(ask) and _MAKES.search(ask)):
        return False
    toy = PATTERNS["explorable"].search(ask) and not re.search(r"\b(?:explain|teach|lesson)", ask, re.I)
    return bool(_IN_3D.search(ask)) or not (toy or _NOT_EXPLAINER.search(ask) or _WORK.search(ask))


def asking(text: str) -> str:
    """The part of a message that says what to do: the start and end of a long one. What's pasted between them is
    material, and its words ("report", "policy", "latest") used to attach guides nobody had asked for."""
    t = text or ""
    return t if len(t) <= 900 else f"{t[:500]}\n{t[-300:]}"


def detect(text: str, attachments=(), chat: bool = False) -> list[str]:
    """chat: there's no project folder, so a "report" or "proposal" is text in the chat unless a Word file is asked for."""
    ask = FILE_NAME.sub("", asking(text))
    hits = {k for k, rx in PATTERNS.items() if rx.search(ask)} | {k for k, rx in LOOSE.items() if rx.search(ask)}
    if "email" in hits:
        hits = {k for k in hits if k == "email" or MADE_TOO[k].search(ask)}
    if chat and "doc" in hits and not WORD_FILE.search(ask):
        hits.discard("doc")
    names = [Path(str(a)).name.lower() for a in attachments or ()]
    if "thread.txt" in names:
        hits.add("email")
    if not hits:  # files are usually material; they only say what the task is when the words don't
        hits = {EXT[Path(n).suffix] for n in names if Path(n).suffix in EXT}
    if "game" in hits:  # the game guide covers the page itself; the web guide's forms and columns work against it
        hits.discard("webapp")
        hits -= {"explorable", "page"}
        if "macapp" in hits:
            hits.discard("game")
    if "macapp" in hits:
        hits -= {"webapp", "page", "explorable"}
    if not hits & {"deck", "doc", "sheet", "email", "game", "macapp"} and explainer(ask):
        hits = (hits - {"study", "webapp", "page", "explorable", "poster"}) | {"explainer"}
    # One guide for one page: something to play with, then a tool, then something to read.
    if "explorable" in hits:
        hits -= {"webapp", "page"}
    elif "poster" in hits:
        hits -= {"webapp", "page"}
    elif "webapp" in hits:
        hits.discard("page")
    if hits & {"deck", "showcase", "doc", "sheet", "study"}:
        hits -= {"page", "webapp", "explorable", "poster"} if not MADE_TOO["webapp"].search(ask) else {"page", "explorable", "poster"}
    if "deck" in hits and not FILE_NAME.search(asking(text)) and showcase(ask, attachments):
        hits = (hits - {"deck", "study"}) | {"showcase"}
    return [k for k in ORDER if k in hits]


def body(name: str, home: Path | None = None, project: str | None = None) -> str:
    src = skills.BUILTIN / name / "SKILL.md"
    if not src.is_file():
        src = (home or config.DATA) / "skills" / name / "SKILL.md"
    _, b = skills.parse_frontmatter(src.read_text())
    b = skills.rewrite_paths(b.strip(), name, (home or config.DATA) / "skills" / name)
    kit = src.parent / "kit"
    if project and kit.is_dir():  # tested starter files the guide tells the model to copy
        shutil.copytree(kit, Path(project) / ".luma" / "kit", dirs_exist_ok=True)
    hv = skills.home_vars(src.parent) if project else {}
    if hv:
        copied = skills.seed_home(hv.values(), project)
        b = skills.rewrite_home(b, hv.values(), project)
        names = ", ".join(f"${v}" for v in hv)
        b = (f"[Harness] In LumaCode this skill keeps its files in the project folder {project} ({names} is set to it)"
             + (f"; your settings files were copied there ({', '.join(copied)})" if copied else "")
             + ". Write nothing outside the project folder.\n\n" + b)
    return b


def load_settings(home: Path | None = None) -> dict:
    p = (home or config.DATA) / "settings.json"
    try:
        d = json.loads(p.read_text()) if p.is_file() else {}
    except (OSError, ValueError):
        d = {}
    return d if isinstance(d, dict) else {}


def save_settings(d: dict, home: Path | None = None) -> None:
    p = (home or config.DATA) / "settings.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(d, indent=1))


NAMED = re.compile(r"(?:^|(?<=\s))[/@]([A-Za-z0-9_.-]+)")


def named_skills(text: str, home: Path | None = None) -> list[str]:
    """Installed skill names the text calls out as /name or @name, in order."""
    home = home or config.DATA
    reg = skills.load_registry(home)
    out, cased = [], {n.lower(): n for n in reg}
    for m in NAMED.finditer(text or ""):
        n = m.group(1).rstrip(".")
        n = cased.get(n.lower(), n)  # /cleanup is CleanUp
        if n in reg and n not in out and (home / "skills" / n / "SKILL.md").is_file():
            out.append(n)
    # A hyphenated skill name is distinctive enough to count bare ("make learning-material for ...").
    for n in reg:
        if "-" in n and n not in out and re.search(rf"(?<![\w/@-]){re.escape(n)}(?![\w-])", text or "") \
                and (home / "skills" / n / "SKILL.md").is_file():
            out.append(n)
    return out


PASTE = ("[Harness] Where this skill says to write a text or HTML file for the user to paste, or to use SendUserFile, "
         "give the text with the draft tool instead.\n")


WRITE_ONCE = ("[Harness] That is all of the voice skill you need, so don't load it or open its files. Write the text once, straight "
              "into the draft tool: not to a file first, and without running a checking script. The draft tool checks it.\n")
EXAMPLES_CAP = 12000


def voice_guide(voice: str, home: Path | None = None, project: str | None = None) -> str:
    """The voice skill with its examples. Left to itself the model loads the skill, then opens the examples, writes a
    file, runs the skill's checker and writes it all again as a draft: 10 model calls for one email (1215-eaf2ab)."""
    more = (home or config.DATA) / "skills" / voice / "references" / "examples.md"
    try:
        shown = f"\n\n[references/examples.md]\n{more.read_text()[:EXAMPLES_CAP]}"
    except OSError:
        shown = ""
    return body(voice, home, project) + shown


def voice_skill(home: Path | None = None) -> str:
    """The skill that says how the owner writes, or "" when there's none or it's switched off."""
    v = load_settings(home).get("voice_skill")
    return v if isinstance(v, str) and v and skills.enabled(v, home) else ""


_CLOSE = re.compile(r"\b(?:(?:close|old|best|dear|childhood|school|college) friends?|a friend|my (?:friend|wife|husband|partner|mum|mom|mother|dad|father|sister|brother|cousin|aunt|uncle|kids?|child|neighbou?r|in-laws|family|parents))\b", re.I)


def preamble(text: str, done: list[str], home: Path | None = None, attachments=(),
             project: str | None = None, again=(), chat: bool = False) -> tuple[str, list[str]]:
    """Return (prefix, newly injected crafts). done is the session's already-injected list; again names guides it
    used before a restart, which the model has to be given once more."""
    voice = load_settings(home).get("voice_skill")
    voice = voice if isinstance(voice, str) else ""
    named = [c for c in named_skills(text, home) if c not in done]
    # A skill the user names replaces the guides keyword detection would add (/learning-material, not study). The voice
    # skill doesn't: it says how to write, not what.
    auto = [] if any(c not in skills.BUILTIN_KINDS and c != voice for c in named) else [
        c for c in detect(text, attachments, chat) if c not in done and c not in named and skills.enabled(c, home)]
    picked = named + [c for c in again if c not in named]
    picked = (picked + [c for c in auto if c not in picked])[:max(MAX_PER_PROMPT, len(picked))]
    if not picked:
        return "", []
    if voice and voice not in named and _CLOSE.search(asking(text)) and not _WORK.search(asking(text)):
        voice = ""   # it says how the owner writes at work
    out = "".join((f"[Harness] The user picked the {c} skill. Its full instructions are below, so don't load it or any "
                   f"other skill with the skill tool unless these instructions say to. Follow them.\n"
                   if c in named else f"[Harness] Craft guide for this task, from the {c} skill. Follow it.\n")
                  + (f"{voice_guide(c, home, project)}\n[End of guide]\n{WRITE_ONCE}" if c == voice and "email" in picked
                     else f"{body(c, home, project)}\n[End of guide]\n")
                  + f"{'' if c in skills.BUILTIN_KINDS else PASTE}\n" for c in picked)
    if LOOKED_AT & set(picked) and "design" not in picked and "design" not in done and skills.enabled("design", home):
        out += (f"[Harness] Design guide for everything people look at, from the design skill. Follow it together with the guide above.\n"
                f"{body('design', home, project)}\n[End of guide]\n\n")
        picked.append("design")
    if voice and voice not in picked and voice not in done and "email" in picked and skills.enabled(voice, home):
        try:
            out += (f"[Harness] Write in the owner's voice. This is the {voice} skill.\n{voice_guide(voice, home, project)}\n"
                    f"[End of guide]\n{WRITE_ONCE}{PASTE}\n")
            picked.append(voice)
        except OSError:
            pass
    elif voice and voice not in picked and voice not in done and VOICE_CRAFTS & set(picked) and skills.enabled(voice, home):
        out += f"[Harness] Write all text in the owner's voice: call the skill tool with name {voice} before writing.\n{PASTE}\n"
    return out, picked
