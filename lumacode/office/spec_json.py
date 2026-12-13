"""Read the JSON a model wrote for a deck, document, workbook or study page. Long specs often lose a bracket or gain a
comma, and a model spends minutes finding it, so those are mended here and everything else gets a pointed error."""
from __future__ import annotations

import json
from pathlib import Path

_PAIR = {"{": "}", "[": "]"}


def _mend(text: str) -> tuple[str, list[str]]:
    """Balance the brackets outside strings and drop trailing commas. Returns the text and what changed."""
    out, stack, notes, line, quoted, skip = [], [], [], 1, False, False

    def drop_comma():
        i = len(out) - 1
        while i >= 0 and out[i].isspace():
            i -= 1
        if i >= 0 and out[i] == ",":
            del out[i]
            notes.append(f"line {line}: removed a trailing comma")

    for ch in text:
        line += ch == "\n"
        if quoted:
            quoted, skip = ch != '"' or skip, ch == "\\" and not skip
        elif ch == '"':
            quoted = True
        elif ch in _PAIR:
            stack.append(_PAIR[ch])
        elif ch in "}]":
            drop_comma()
            if ch not in stack:
                notes.append(f"line {line}: removed an extra {ch}")
                continue
            while stack[-1] != ch:
                notes.append(f"line {line}: added a missing {stack[-1]}")
                out.append(stack.pop())
            stack.pop()
        out.append(ch)
    if stack and not quoted:
        drop_comma()
        notes.append(f"end of file: added {''.join(reversed(stack))}")
        out += reversed(stack)
    return "".join(out), notes


def load(path: Path) -> tuple[object, list[str]]:
    """(value, what was mended). A mended file is saved back, so later edits match it. Raises ValueError."""
    text = path.read_text(encoding="utf-8")
    try:
        return json.loads(text), []
    except json.JSONDecodeError as e:
        fixed, notes = _mend(text)
        try:
            value = json.loads(fixed)
        except json.JSONDecodeError:
            a, b = max(0, e.pos - 60), e.pos + 40
            near = (text[a:e.pos] + " <<HERE>> " + text[e.pos:b]).replace("\n", " ")
            raise ValueError(f"spec is not valid JSON: {e.msg} on line {e.lineno}, near: {near}") from None
    path.write_text(fixed, encoding="utf-8")
    return value, [f"spec JSON mended and saved, {n}" for n in notes]
