"""study_build: render a study spec (see builtin_skills/study/SKILL.md) to one offline HTML page."""
from __future__ import annotations

import base64
import html
import json
import math
import re
from pathlib import Path

from . import spec_json
from .deck import safe

QTYPES = ("mcq", "truefalse", "short")
READ_WPM_LO, READ_WPM_HI = 100, 140
QUIZ_MIN = {"mcq": 1.0, "truefalse": 0.5, "short": 1.5}
QUIZ_MINUTES_DEFAULT = 15
HEADING_RE = re.compile(r"^\d{1,2}\.\d{1,2}\s+[A-Z][A-Za-z ,'-]{3,60}$")
STOPWORDS = {"using", "with", "from", "that", "this", "more", "your"}
MIME = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp"}


def _md(t: str) -> str:
    from ..mcp_http import md_to_html  # reuse the email converter
    return md_to_html(t or "")


def _str(v, where: str, required: bool = True) -> str:
    if v is None and not required:
        return ""
    if not isinstance(v, str) or (required and not v.strip()):
        raise ValueError(f"{where} must be text")
    return v


def _top_fields(spec) -> None:
    """Check the spec's own fields: title, subject/grade/intro, minutes, quiz_minutes, summary."""
    _str(spec.get("title"), "title")
    for k in ("subject", "grade", "intro"):
        if spec.get(k) is not None and not isinstance(spec[k], (str, int)):
            raise ValueError(f"{k} must be text")
    for k in ("minutes", "quiz_minutes"):
        if spec.get(k) is not None and not isinstance(spec[k], (int, float)):
            raise ValueError(f"{k} must be a number")
    sm = spec.get("summary")
    if sm is not None and (not isinstance(sm, list) or not all(isinstance(x, str) for x in sm)):
        raise ValueError("summary must be a list of texts")


def _check_sections(secs) -> None:
    for i, s in enumerate(secs, 1):
        if not isinstance(s, dict):
            raise ValueError(f"section {i} must be an object")
        _str(s.get("heading"), f"section {i}: heading")
        _str(s.get("body"), f"section {i}: body", required=False)
        d = s.get("diagram")
        if d is not None and (not isinstance(d, dict) or not (isinstance(d.get("svg"), str) or isinstance(d.get("path"), str))):
            raise ValueError(f"section {i}: diagram needs svg or path")
        if d and isinstance(d.get("svg"), str) and not d["svg"].lstrip().lower().startswith("<svg"):
            raise ValueError(f"section {i}: diagram svg must start with <svg")
        for j, kt in enumerate(s.get("key_terms") or [], 1):
            if not isinstance(kt, dict) or not isinstance(kt.get("term"), str) or not isinstance(kt.get("meaning"), str):
                raise ValueError(f"section {i}: key term {j} needs term and meaning")


def _check_examples(spec) -> None:
    for i, e in enumerate(spec.get("examples") or [], 1):
        if not isinstance(e, dict):
            raise ValueError(f"example {i} must be an object")
        _str(e.get("question"), f"example {i}: question")
        if not isinstance(e.get("steps"), list) or not e["steps"] or not all(isinstance(x, str) for x in e["steps"]):
            raise ValueError(f"example {i}: steps must be a non-empty list of text")
        _str(e.get("answer"), f"example {i}: answer")


def _check_quiz(spec) -> None:
    for i, q in enumerate(spec.get("quiz") or [], 1):
        if not isinstance(q, dict):
            raise ValueError(f"quiz {i} must be an object")
        t = q.get("type")
        if t not in QTYPES:
            raise ValueError(f"quiz {i}: type must be mcq, truefalse or short")
        _str(q.get("q"), f"quiz {i} ({t}): q")
        _str(q.get("explain"), f"quiz {i} ({t}): explain", required=False)
        a = q.get("answer")
        if t == "mcq":
            ch = q.get("choices")
            if not isinstance(ch, list) or len(ch) < 2 or not all(isinstance(c, str) for c in ch):
                raise ValueError(f"quiz {i} (mcq): choices must be a list of at least 2 texts")
            if not isinstance(a, int) or isinstance(a, bool):
                raise ValueError(f"quiz {i} (mcq): answer must be a choice index from 0")
            if not 0 <= a < len(ch):
                raise ValueError(f"quiz {i} (mcq): answer {a} is out of range for {len(ch)} choices")
        elif t == "truefalse":
            if not isinstance(a, bool):
                raise ValueError(f"quiz {i} (truefalse): answer must be true or false")
        else:
            acc = q.get("accept") or []
            if not isinstance(acc, list) or not all(isinstance(x, str) for x in acc):
                raise ValueError(f"quiz {i} (short): accept must be a list of texts")
            if not acc and not (isinstance(a, str) and a.strip()):
                raise ValueError(f"quiz {i} (short): give answer or accept")


def validate(spec) -> dict:
    """Reject a malformed study spec with one clear ValueError; a good spec passes through unchanged."""
    if not isinstance(spec, dict):
        raise ValueError("spec must be a JSON object")
    _top_fields(spec)
    secs = spec.get("sections")
    if not isinstance(secs, list) or not secs:
        raise ValueError("sections must be a non-empty list")
    _check_sections(secs)
    _check_examples(spec)
    _check_quiz(spec)
    return spec


def sanitize_svg(svg: str) -> str:
    """min: regex sanitizer; drops script, foreignObject, on* handlers, javascript: and external hrefs."""
    s = re.sub(r"<\?xml.*?\?>|<!DOCTYPE[^>]*>|<!--.*?-->", "", svg, flags=re.S | re.I)
    s = re.sub(r"<script\b.*?</script\s*>|<script\b[^>]*/>", "", s, flags=re.S | re.I)
    s = re.sub(r"<foreignObject\b.*?</foreignObject\s*>|<foreignObject\b[^>]*/>", "", s, flags=re.S | re.I)
    s = re.sub(r"\s+on[a-z]+\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s>]+)", "", s, flags=re.I)
    s = re.sub(r"\s+(?:xlink:)?href\s*=\s*(\"\s*(?:javascript|https?|data):[^\"]*\"|'\s*(?:javascript|https?|data):[^']*')",
               "", s, flags=re.I)
    return re.sub(r"url\(\s*['\"]?\s*(?:https?|javascript):[^)]*\)", "none", s, flags=re.I)


def _diagram(d: dict, root) -> str:
    if isinstance(d.get("svg"), str):
        fig = sanitize_svg(d["svg"])
    else:
        p = safe(d["path"], root)
        if not p.is_file():
            raise ValueError(f"diagram {d['path']} not found")
        if p.suffix.lower() == ".svg":
            fig = sanitize_svg(p.read_text(errors="replace"))
        elif p.suffix.lower() in MIME:
            b64 = base64.b64encode(p.read_bytes()).decode()
            fig = f'<img src="data:{MIME[p.suffix.lower()]};base64,{b64}" alt="{html.escape(d.get("caption") or "diagram")}">'
        else:
            raise ValueError(f"diagram {d['path']}: use .svg, .png, .jpg, .gif or .webp")
    cap = f"<figcaption>{html.escape(d['caption'])}</figcaption>" if d.get("caption") else ""
    return f'<figure class="diagram">{fig}{cap}</figure>'


def _words(spec) -> int:
    parts = [spec.get("intro") or ""] + [s.get("body") or "" for s in spec["sections"]]
    parts += [s.get("heading") for s in spec["sections"]] + list(spec.get("summary") or [])
    for e in spec.get("examples") or []:
        parts += [e["question"], e["answer"], *e["steps"]]
    for q in spec.get("quiz") or []:
        parts += [q["q"], q.get("explain") or "", *(q.get("choices") or [])]
    return sum(len(re.findall(r"\S+", str(p))) for p in parts)


CSS = """
:root{--canvas:#F7F3EC;--card:#FFFDF9;--ink:#2B2622;--muted:#6b625a;--accent:#C2623F;--olive:#6B7B3A;--steel:#4F6D8A;--line:#e6dccd}
@media (prefers-color-scheme:dark){:root{--canvas:#1f1b18;--card:#2a2521;--ink:#efe8de;--muted:#b9ad9f;--accent:#e08a66;--olive:#a3b46a;--steel:#8fb0cf;--line:#463d35}}
*{box-sizing:border-box}
body{margin:0;background:var(--canvas);color:var(--ink);font:18px/1.6 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,Helvetica,Arial,sans-serif}
main{max-width:760px;margin:0 auto;padding:32px 20px 64px}
h1,h2,h3{font-family:Georgia,"Times New Roman",serif;line-height:1.25}
h1{font-size:2.1em;margin:.2em 0}
header .meta{color:var(--muted);font-size:.9em;display:flex;gap:16px;flex-wrap:wrap}
header .meta span{border:1px solid var(--line);border-radius:99px;padding:2px 12px}
.card{background:var(--card);border:1px solid var(--line);border-radius:14px;padding:20px 24px;margin:20px 0}
.diagram{margin:16px 0;text-align:center}.diagram svg,.diagram img{max-width:100%;height:auto}
figcaption{color:var(--muted);font-size:.85em;margin-top:6px}
.terms{border-left:4px solid var(--olive)}.terms dt{font-weight:700;color:var(--olive)}.terms dd{margin:0 0 8px 0}
.example{border-left:4px solid var(--steel)}.example ol li[hidden],.example .ans[hidden]{display:none}
.ans{font-weight:700;color:var(--steel)}
button{font:inherit;font-size:.9em;background:var(--accent);color:#fff;border:0;border-radius:8px;padding:8px 16px;cursor:pointer;margin-top:8px}
button:focus-visible,input:focus-visible{outline:3px solid var(--steel);outline-offset:2px}
button.secondary{background:transparent;color:var(--accent);border:1px solid var(--accent)}
.qcard fieldset{border:0;padding:0;margin:8px 0}.qcard label{display:block;padding:6px 8px;border-radius:8px;cursor:pointer}
.qcard label:hover{background:var(--canvas)}
.qcard input[type=text]{font:inherit;padding:6px 10px;border:1px solid var(--line);border-radius:8px;width:100%;background:var(--card);color:var(--ink)}
.fb.right{color:var(--olive)}.fb.wrong{color:var(--accent)}.fb p{margin:.3em 0}
.score{font-weight:700;color:var(--steel)}
.blank,.print-only{display:none}
.summary li{margin:4px 0}
@page{size:A4;margin:18mm}
@media print{body{background:#fff;color:#000;font-size:12pt}main{max-width:none;padding:0}
 button,.score,.fb,#final{display:none!important}.card{border:1px solid #bbb;break-inside:avoid}
 .qcard[hidden],.example ol li[hidden],.example .ans[hidden]{display:block!important}
 .qcard input[type=text]{display:none}.blank,.print-only{display:block}
 .answers{break-before:page}}
"""

JS = r"""
(function(){
var QZ=JSON.parse(document.getElementById('quiz-data').textContent);
document.querySelectorAll('.example').forEach(function(ex){
  var b=ex.querySelector('button');
  b.addEventListener('click',function(){
    var h=ex.querySelector('li[hidden]');
    if(h){h.hidden=false;}
    if(!ex.querySelector('li[hidden]')){ex.querySelector('.ans').hidden=false;b.hidden=true;}
    else if(!h){ex.querySelector('.ans').hidden=false;b.hidden=true;}
  });
});
var cards=[].slice.call(document.querySelectorAll('.qcard'));
if(!cards.length)return;
var score=0,done=0,sc=document.getElementById('sc'),fin=document.getElementById('final');
function norm(s){return String(s).toLowerCase().replace(/[^a-z0-9 ]+/g,'').replace(/\s+/g,' ').trim();}
function check(c){
  if(c.dataset.done)return;
  var i=+c.dataset.i,q=QZ[i],ok,val;
  if(q.type==='short'){val=c.querySelector('input[type=text]').value;if(!val.trim())return;
    ok=q.accept.map(norm).indexOf(norm(val))>=0;}
  else{var r=c.querySelector('input:checked');if(!r)return;val=r.value;
    ok=q.type==='mcq'?(+val===q.answer):((val==='true')===q.answer);}
  c.dataset.done='1';done++;if(ok)score++;sc.textContent=score;
  c.querySelectorAll('input').forEach(function(x){x.disabled=true;});
  var fb=c.querySelector('.fb');fb.className='fb '+(ok?'right':'wrong');
  fb.innerHTML='<p><strong>'+(ok?'Correct.':'Not quite. Answer: '+q.answer_text)+'</strong></p>'+q.explain;
  c.querySelector('.check').hidden=true;var n=c.querySelector('.next');n.hidden=false;n.focus();
}
function next(c){var k=cards.indexOf(c);c.hidden=true;
  if(k+1<cards.length){cards[k+1].hidden=false;var f=cards[k+1].querySelector('input');if(f)f.focus();}
  else{fin.hidden=false;document.getElementById('finalscore').textContent='You scored '+score+' out of '+cards.length+'.';document.getElementById('again').focus();}}
cards.forEach(function(c){
  c.querySelector('.check').addEventListener('click',function(){check(c);});
  c.querySelector('.next').addEventListener('click',function(){next(c);});
  c.addEventListener('keydown',function(e){if(e.key==='Enter'&&e.target.tagName!=='BUTTON'){e.preventDefault();c.dataset.done?next(c):check(c);}});
});
document.getElementById('again').addEventListener('click',function(){
  score=0;done=0;sc.textContent=0;fin.hidden=true;
  cards.forEach(function(c,k){delete c.dataset.done;c.hidden=k>0;c.querySelectorAll('input').forEach(function(x){x.disabled=false;x.checked=false;if(x.type==='text')x.value='';});
    var fb=c.querySelector('.fb');fb.innerHTML='';fb.className='fb';c.querySelector('.check').hidden=false;c.querySelector('.next').hidden=true;});
  var f=cards[0].querySelector('input');if(f)f.focus();
});
document.getElementById('review').addEventListener('click',function(){
  cards.forEach(function(c){c.hidden=false;c.querySelector('.next').hidden=true;});
});
})();
"""


def render(spec: dict, root=None) -> str:
    e = html.escape
    quiz, examples = spec.get("quiz") or [], spec.get("examples") or []
    words = _words(spec)
    mins = spec.get("minutes") or estimate(words, len(quiz), len(examples))
    meta = "".join(f"<span>{e(str(v))}</span>" for v in (spec.get("subject"), f"Grade {spec['grade']}" if spec.get("grade") else None,
                                                          f"{mins} min") if v)
    out = [f'<header><div class="meta">{meta}</div><h1>{e(spec["title"])}</h1></header>']
    if spec.get("intro"):
        out.append(f'<div class="intro">{_md(str(spec["intro"]))}</div>')
    for s in spec["sections"]:
        part = [f"<section class=\"card\"><h2>{e(s['heading'])}</h2>", _md(s.get("body") or "")]
        if s.get("diagram"):
            part.append(_diagram(s["diagram"], root))
        if s.get("key_terms"):
            part.append('<div class="card terms"><h3>Key terms</h3><dl>' + "".join(
                f"<dt>{e(k['term'])}</dt><dd>{e(k['meaning'])}</dd>" for k in s["key_terms"]) + "</dl></div>")
        out.append("".join(part) + "</section>")
    if examples:
        out.append("<h2>Worked examples</h2>")
        for i, x in enumerate(examples, 1):
            steps = "".join(f"<li hidden>{e(st)}</li>" for st in x["steps"])
            out.append(f'<div class="card example"><h3>Example {i}</h3><p>{e(x["question"])}</p><ol aria-live="polite">{steps}</ol>'
                       f'<p class="ans" hidden>Answer: {e(x["answer"])}</p><button type="button">Show next step</button></div>')
    qdata, answers = [], []
    if quiz:
        out.append(f'<section id="quiz"><h2>Quiz</h2><p class="score" aria-live="polite">Score: <span id="sc">0</span> / {len(quiz)}</p>')
        for i, q in enumerate(quiz):
            t, name = q["type"], f"q{i}"
            if t == "mcq":
                inp = "".join(f'<label><input type="radio" name="{name}" value="{j}"> {e(c)}</label>' for j, c in enumerate(q["choices"]))
                at = q["choices"][q["answer"]]
                blank = "Circle one."
            elif t == "truefalse":
                inp = "".join(f'<label><input type="radio" name="{name}" value="{v}"> {lab}</label>' for v, lab in (("true", "True"), ("false", "False")))
                at = "True" if q["answer"] else "False"
                blank = "True / False"
            else:
                inp = f'<input type="text" aria-label="Your answer" autocomplete="off">'
                at = q.get("answer") or q["accept"][0]
                blank = "Answer: ______________________________"
            acc = [a for a in [q.get("answer"), *(q.get("accept") or [])] if isinstance(a, str)]
            qdata.append({"type": t, "answer": q.get("answer"), "accept": acc, "answer_text": e(at), "explain": _md(q.get("explain") or "")})
            answers.append(f"<li><strong>{e(at)}</strong>. {e(q.get('explain') or '')}</li>")
            out.append(f'<div class="card qcard" data-i="{i}"{" hidden" if i else ""}><h3>Question {i + 1} of {len(quiz)}</h3>'
                       f'<p>{e(q["q"])}</p><fieldset><legend class="print-only">{blank}</legend>{inp}</fieldset>'
                       f'<p class="blank">&nbsp;</p><button type="button" class="check">Check</button>'
                       f'<div class="fb" aria-live="polite"></div><button type="button" class="next" hidden>Next</button></div>')
        out.append('<div class="card" id="final" hidden><h3>Your score</h3><p id="finalscore"></p>'
                   '<button type="button" id="again">Try again</button> <button type="button" class="secondary" id="review">Review answers</button></div></section>')
    if spec.get("summary"):
        out.append('<section class="card summary"><h2>Summary</h2><ul>' + "".join(f"<li>{e(x)}</li>" for x in spec["summary"]) + "</ul></section>")
    if answers:
        out.append('<section class="answers print-only"><h2>Answers</h2><ol>' + "".join(answers) + "</ol></section>")
    data = json.dumps(qdata).replace("</", "<\\/")
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<title>{e(spec["title"])}</title><style>{CSS}</style></head><body><main>{"".join(out)}</main>'
            f'<script type="application/json" id="quiz-data">{data}</script><script>{JS}</script></body></html>\n')


def estimate(words: int, questions: int, examples: int) -> int:
    return max(1, math.ceil(words / 200 + questions * 0.75 + examples))


def build(spec_path: str, out_path: str, root=None) -> dict:
    sp, op = safe(spec_path, root), safe(out_path, root)
    if op.suffix.lower() not in (".html", ".htm"):
        raise ValueError("out_path must end in .html")
    try:
        spec, _ = spec_json.load(sp)
    except FileNotFoundError:
        raise ValueError(f"spec {spec_path} not found") from None
    validate(spec)
    page = render(spec, root if root is not None else sp.parent)
    op.parent.mkdir(parents=True, exist_ok=True)
    op.write_text(page)
    quiz, words = spec.get("quiz") or [], _words(spec)
    r = {"path": str(op), "sections": len(spec["sections"]), "questions": len(quiz), "words": words,
         "minutes_estimate": estimate(words, len(quiz), len(spec.get("examples") or []))}
    r.update(checks(spec, sp.parent))
    return r


def _plain(t) -> str:
    t = re.sub(r"<svg\b.*?</svg>", " ", str(t or ""), flags=re.S | re.I)
    t = re.sub(r"<[^>]+>", " ", t)
    t = re.sub(r"[*_`#>|~\[\]]+", " ", t)
    return t


def reading_words(spec: dict) -> int:
    parts = [spec.get("intro") or ""]
    for s in spec.get("sections") or []:
        parts.append(s.get("body") or "")
        parts += [kt.get("meaning") or "" for kt in s.get("key_terms") or []]
    for e in spec.get("examples") or []:
        parts += [e.get("question") or "", *(e.get("steps") or []), e.get("answer") or ""]
    sm = spec.get("summary") or []
    parts += sm if isinstance(sm, list) else [sm]
    return sum(len(re.findall(r"[A-Za-z0-9]\S*", _plain(p))) for p in parts)


def quiz_minutes(quiz) -> float:
    return sum(QUIZ_MIN.get(q.get("type"), 1.0) for q in quiz or [])


def headings(text: str) -> dict:
    out = {}
    for line in text.splitlines():
        line = line.strip()
        if HEADING_RE.match(line):
            num, title = line.split(None, 1)
            out.setdefault(num, title.strip())
    return out


def _covered(title: str, page: str) -> bool:
    ws = [w for w in re.findall(r"[a-z]+", title.lower()) if len(w) > 3 and w not in STOPWORDS]
    if not ws:
        return True
    return sum(w in page for w in ws) * 2 >= len(ws)


def coverage(spec: dict, folder) -> dict | None:
    files = sorted(Path(folder).glob("attachments/**/*.txt"))
    if not files:
        return None
    hs = {}
    for f in files:
        for k, v in headings(f.read_text(errors="replace")).items():
            hs.setdefault(k, v)
    page = set(re.findall(r"[a-z]+", reading_text(spec).lower()))
    missing = [f"{k} {v}" for k, v in hs.items() if not _covered(v, page)]
    units = sorted({k.split(".")[0] for k in hs}, key=int)
    units_cov = [u for u in units if any(k.split(".")[0] == u and f"{k} {hs[k]}" not in missing for k in hs)]
    return {"headings": len(hs), "covered": len(hs) - len(missing), "missing": missing[:30],
            "units": len(units), "units_covered": len(units_cov), "ok": not missing}


def reading_text(spec: dict) -> str:
    parts = [spec.get("title") or "", spec.get("intro") or ""]
    for s in spec.get("sections") or []:
        parts += [s.get("heading") or "", s.get("body") or ""]
        for kt in s.get("key_terms") or []:
            parts += [kt.get("term") or "", kt.get("meaning") or ""]
    for e in spec.get("examples") or []:
        parts += [e.get("question") or "", *(e.get("steps") or []), e.get("answer") or ""]
    for q in spec.get("quiz") or []:
        parts += [q.get("q") or "", q.get("explain") or "", *(q.get("choices") or [])]
    sm = spec.get("summary") or []
    parts += sm if isinstance(sm, list) else [sm]
    return " ".join(_plain(p) for p in parts)


def checks(spec: dict, folder=None) -> dict:
    mins = spec.get("minutes") or 15
    qmins = spec.get("quiz_minutes") or QUIZ_MINUTES_DEFAULT
    words = reading_words(spec)
    lo, hi = round(mins * READ_WPM_LO), round(mins * READ_WPM_HI)
    reading = {"words": words, "minutes_est": round(words / 120), "target_words": [lo, hi], "ok": lo <= words <= hi}
    quiz = spec.get("quiz") or []
    qm = quiz_minutes(quiz)
    qlo, qhi = round(qmins * 0.8, 1), round(qmins * 1.2, 1)
    qz = {"questions": len(quiz), "minutes_est": round(qm, 1), "target_minutes": [qlo, qhi], "ok": qlo <= qm <= qhi}
    out = {"reading": reading, "quiz": qz}
    cov = coverage(spec, folder) if folder is not None else None
    if cov is not None:
        out["coverage"] = cov
    msgs = []
    if not reading["ok"]:
        if words < lo:
            msgs.append(f"reading is {words:,} words; {mins:g} min needs {lo:,}-{hi:,}: add ~{lo - words:,} words")
        else:
            msgs.append(f"reading is {words:,} words; {mins:g} min needs {lo:,}-{hi:,}: cut ~{words - hi:,} words")
    if not qz["ok"]:
        if qm < qlo:
            msgs.append(f"quiz is ~{qm:g} min; {qmins:g} min needs {qlo:g}-{qhi:g} min of questions: "
                        f"add ~{math.ceil(qlo - qm)} questions or more short answers")
        else:
            msgs.append(f"quiz is ~{qm:g} min; {qmins:g} min needs {qlo:g}-{qhi:g} min of questions: "
                        f"remove ~{math.ceil(qm - qhi)} questions or swap short answers for mcq")
    if cov is not None and not cov["ok"]:
        msgs.append("not covered: " + ", ".join(cov["missing"]))
    out["checks_ok"] = not msgs
    if msgs:
        out["message"] = "Page written, but fix and rebuild: " + "; ".join(msgs)
    return out
