"""Office tools (PowerPoint decks, Word documents, Excel workbooks) served by the luma MCP server."""
from __future__ import annotations


def renderer(suffix: str) -> tuple:
    """(kind, render function) for a file ending, or (None, None). Imported late: the Office libraries load slowly."""
    from . import deck, doc, sheet
    for kind, ends, fn in (("pptx", ("pptx", "ppt", "odp"), deck.render), ("docx", ("docx", "doc", "odt", "rtf"), doc.render),
                           ("xlsx", ("xlsx", "xlsm", "xls", "ods"), sheet.render), ("pdf", ("pdf",), deck.pdf_pages)):
        if suffix.lower().lstrip(".") in ends:
            return kind, fn
    return None, None
