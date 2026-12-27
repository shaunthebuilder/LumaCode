"""Work out a workbook's formulas with headless LibreOffice and hand back the values.

Writers like XlsxWriter store no results, so previews show 0. LibreOffice also trusts stored results when the file says
Excel made it, and always when it holds charts. So the copy it opens claims to come from LumaCode and carries no
results, which makes it calculate everything again."""
from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
import zipfile
from pathlib import Path

from lxml import etree

NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
      "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships"}
ERRORS = ("#REF!", "#NAME?", "#DIV/0!", "#VALUE!", "#N/A", "#NUM!", "#NULL!")
STORED = re.compile(rb"(<f(?:>|\s[^>]*>)(?:[^<]*</f>)?)<v>[^<]*</v>")  # a formula's stored result
_PARSER = etree.XMLParser(resolve_entities=False, no_network=True, huge_tree=True)


APP = "/Applications/LibreOffice.app/Contents/MacOS/soffice"


def soffice() -> str | None:
    """LibreOffice itself rather than Homebrew's wrapper script: when a conversion takes too long, only what was started
    is ended, and behind a wrapper LibreOffice stays open, with an icon in the Dock."""
    brew = "/opt/homebrew/bin/soffice"
    return APP if Path(APP).exists() else shutil.which("soffice") or (brew if Path(brew).exists() else None)


def xml(data: bytes):
    return etree.fromstring(data, _PARSER)


def sheet_parts(z: zipfile.ZipFile) -> dict[str, str]:
    """Sheet name -> part path, in tab order."""
    rels = {r.get("Id"): r.get("Target") for r in xml(z.read("xl/_rels/workbook.xml.rels"))}
    out = {}
    for s in xml(z.read("xl/workbook.xml")).iterfind("m:sheets/m:sheet", NS):
        target = rels[s.get(f"{{{NS['r']}}}id")]
        out[s.get("name")] = target.lstrip("/") if target.startswith("/") else "xl/" + target
    return out


def cells(path: str | Path) -> dict[tuple[str, str], dict]:
    """(sheet, "A1") -> {value, formula, error} from the results stored in the file."""
    out = {}
    with zipfile.ZipFile(path) as z:
        shared = []
        if "xl/sharedStrings.xml" in z.namelist():
            shared = ["".join(t.text or "" for t in si.iterfind(".//m:t", NS) if t.getparent().tag[-3:] != "rPh")
                      for si in xml(z.read("xl/sharedStrings.xml")).iterfind("m:si", NS)]
        for name, part in sheet_parts(z).items():
            if not part.startswith("xl/worksheets/"):
                continue  # chart sheets hold no cells
            for c in xml(z.read(part)).iterfind("m:sheetData/m:row/m:c", NS):
                v, f, kind = c.findtext("m:v", namespaces=NS), c.find("m:f", NS), c.get("t", "n")
                if v == "" and kind != "str":
                    v = None  # an empty <v/> is an empty cell
                if kind == "s" and v is not None:
                    v = shared[int(v)]
                elif kind == "inlineStr":
                    v = "".join(t.text or "" for t in c.iterfind(".//m:t", NS))
                elif kind == "b" and v is not None:
                    v = v == "1"
                elif kind == "n" and v is not None:
                    v = float(v)
                    v = int(v) if v.is_integer() and abs(v) < 1e15 else v
                if v is not None or f is not None:
                    out[name, c.get("r")] = {"value": v, "formula": (f.text or "") if f is not None else None,
                                             "error": kind == "e"}
    return out


def recalc(path: str | Path, timeout: int = 90) -> dict[tuple[str, str], dict] | None:
    """cells() of a freshly calculated copy. None when LibreOffice is missing or can't open the file."""
    return recalc_all([path], timeout)[0]


def recalc_all(paths: list, timeout: int = 90) -> list[dict | None]:
    """recalc() of several files with one start of LibreOffice, which is what takes the time."""
    exe = soffice()
    if not exe or not paths:
        return [None] * len(paths)
    with tempfile.TemporaryDirectory() as tmp:
        out, srcs = Path(tmp) / "out", [Path(tmp) / f"in{i}.xlsx" for i in range(len(paths))]
        for path, src in zip(paths, srcs):
            with zipfile.ZipFile(path) as z, zipfile.ZipFile(src, "w", zipfile.ZIP_DEFLATED) as o:
                for n in z.namelist():
                    b = z.read(n)
                    if n == "docProps/app.xml":
                        b = re.sub(rb"<Application>[^<]*</Application>", b"<Application>LumaCode</Application>", b)
                    o.writestr(n, STORED.sub(rb"\1", b) if n.startswith("xl/worksheets/") else b)
        try:
            subprocess.run([exe, f"-env:UserInstallation={(Path(tmp) / 'lo').as_uri()}", "--headless", "--convert-to",
                            "xlsx:Calc MS Excel 2007 XML", "--outdir", str(out), *map(str, srcs)],
                           capture_output=True, timeout=timeout, check=False)
        except subprocess.TimeoutExpired:
            return [None] * len(paths)
        return [cells(out / f.name) if (out / f.name).exists() else None for f in srcs]
