"""Generate the binary battery fixtures. Idempotent: rewrites the same small files each run.

Usage: .venv/bin/python eval/battery/make_fixtures.py
"""
from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

FIX = Path(__file__).resolve().parent / "fixtures"
SOFFICE = "/opt/homebrew/bin/soffice"


def quarterly(out: Path) -> None:
    """7 topic-titled bullet slides; slide 3 holds monthly revenue so it can become a chart."""
    from pptx import Presentation
    slides = [
        ("Q3 results", ["Revenue up on last quarter", "Two new enterprise customers", "Hiring on plan",
                        "Costs slightly above budget"]),
        ("Customers", ["148 active customers", "Churn 2.1 percent", "NPS 41", "Two logos lost to price"]),
        ("Revenue", ["July: 1.2 million", "August: 1.4 million", "September: 1.6 million",
                     "Q3 total: 4.2 million", "Gross margin 71 percent"]),
        ("Pipeline", ["Q4 pipeline 6.8 million", "Twelve deals in late stage", "Average deal 210 thousand",
                      "Win rate 27 percent"]),
        ("Risks", ["Currency exposure in Europe", "One large renewal in December", "Support backlog growing",
                   "Hiring for two senior roles slow"]),
        ("Team", ["Headcount 64", "Ada leads the platform squad", "Sam joined as head of sales",
                  "Attrition 4 percent"]),
        ("Questions", ["Open discussion"]),
    ]
    prs = Presentation()
    for title, bullets in slides:
        s = prs.slides.add_slide(prs.slide_layouts[1])
        s.shapes.title.text = title
        tf = s.placeholders[1].text_frame
        tf.text = bullets[0]
        for b in bullets[1:]:
            tf.add_paragraph().text = b
    prs.save(out)


def policy(out: Path) -> None:
    from docx import Document
    d = Document()
    d.add_heading("Remote work policy", 0)
    secs = {
        "Eligibility": "Employees may apply for remote work after six months of service. "
                       "Requests go to the line manager.",
        "Core hours": "Remote staff must be reachable from 10:00 to 16:00 local time. "
                      "Meetings should fall inside these hours.",
        "Equipment": "The company provides a laptop and a monitor. Staff look after the equipment "
                     "and return it when they leave.",
        "Appeals": "Managers may revoke remote work at any time without notice. "
                   "Staff may raise concerns with HR.",
        "Review": "This policy is reviewed every three years. HR owns the review.",
    }
    for h, body in secs.items():
        d.add_heading(h, 1)
        d.add_paragraph(body)
    d.save(out)


def notes_docx(out: Path) -> None:
    from docx import Document
    d = Document()
    d.add_heading("Ops review, meeting notes", 1)
    for t in ["Attendees: Ada, Sam.", "Delivery times improved from 6.1 to 4.8 days after the new routing.",
              "Customer complaints fell 18 percent quarter on quarter.",
              "Decision: extend routing to the northern region in Q1.",
              "Action: Sam to confirm the carrier contract by the end of the month."]:
        d.add_paragraph(t)
    d.save(out)


def report_pdf(out: Path) -> None:
    from docx import Document
    from docx.enum.text import WD_BREAK
    d = Document()
    d.add_heading("Routing pilot report", 0)
    d.add_heading("Summary", 1)
    d.add_paragraph("The routing pilot cut average delivery time from 6.1 to 4.8 days across three regions. "
                    "Cost per shipment fell 7 percent. Complaints fell 18 percent.")
    d.add_heading("Results by region", 1)
    for r in ["West: 6.3 to 4.6 days", "Central: 5.9 to 4.9 days", "South: 6.0 to 4.9 days"]:
        d.add_paragraph(r, style="List Bullet")
    d.paragraphs[-1].add_run().add_break(WD_BREAK.PAGE)
    d.add_heading("Recommendation", 1)
    d.add_paragraph("Extend the routing model to the northern region in Q1, then review after eight weeks.")
    d.add_heading("Risks", 1)
    d.add_paragraph("Carrier capacity in the north is thin. The model needs a month of local data.")
    with tempfile.TemporaryDirectory() as td:
        src = Path(td) / "report.docx"
        d.save(src)
        subprocess.run([SOFFICE, "--headless", "--convert-to", "pdf", "--outdir", td, str(src)],
                       check=True, capture_output=True, timeout=120)
        shutil.copy(Path(td) / "report.pdf", out)


def chart_png(out: Path) -> None:
    from PIL import Image, ImageDraw, ImageFont
    W, H = 1200, 700
    im = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(im)
    try:
        f = ImageFont.truetype("/System/Library/Fonts/Helvetica.ttc", 28)
        ft = ImageFont.truetype("/System/Library/Fonts/Helvetica.ttc", 40)
    except OSError:
        f = ft = ImageFont.load_default()
    d.text((60, 30), "Average delivery time (days), before and after routing", fill="#222", font=ft)
    data = [("West", 6.3, 4.6), ("Central", 5.9, 4.9), ("South", 6.0, 4.9)]
    x0, y0, top = 120, 600, 140
    scale = (y0 - top) / 7
    d.line((x0, top, x0, y0), fill="#444", width=2)
    d.line((x0, y0, W - 60, y0), fill="#444", width=2)
    for v in range(0, 8):
        y = y0 - v * scale
        d.text((x0 - 40, y - 14), str(v), fill="#444", font=f)
    for i, (name, a, b) in enumerate(data):
        gx = x0 + 60 + i * 340
        for j, (val, col) in enumerate([(a, "#9aa5b1"), (b, "#2f6db5")]):
            bx = gx + j * 110
            d.rectangle((bx, y0 - val * scale, bx + 90, y0), fill=col)
            d.text((bx + 20, y0 - val * scale - 36), f"{val}", fill="#222", font=f)
        d.text((gx + 60, y0 + 15), name, fill="#222", font=f)
    d.rectangle((W - 330, 110, W - 310, 130), fill="#9aa5b1"); d.text((W - 300, 104), "Before", fill="#222", font=f)
    d.rectangle((W - 190, 110, W - 170, 130), fill="#2f6db5"); d.text((W - 160, 104), "After", fill="#222", font=f)
    im.save(out)


GAME = """<!doctype html>
<html><head><meta charset="utf-8"><title>Dodge</title>
<style>body{margin:0;background:#111;color:#eee;font-family:sans-serif;text-align:center}canvas{background:#222;display:block;margin:20px auto}</style>
</head><body><h1>Dodge</h1><canvas id="c" width="480" height="640"></canvas><p id="s">Score: 0</p>
<script>
const c=document.getElementById('c'),x=c.getContext('2d'),sEl=document.getElementById('s');
let p={x:220,y:600,w:40,h:20},blocks=[],score=0,over=false,keys={};
addEventListener('keydown',e=>{keys[e.key]=true;if(over&&e.key===' ')reset();});
addEventListener('keyup',e=>keys[e.key]=false);
function reset(){blocks=[];score=0;over=false;p.x=220;}
function step(){
  if(!over){
    if(keys.ArrowLeft)p.x=Math.max(0,p.x-6);
    if(keys.ArrowRight)p.x=Math.min(c.width-p.w,p.x+6);
    if(Math.random()<0.04)blocks.push({x:Math.random()*(c.width-30),y:-30,w:30,h:30});
    for(const b of blocks){b.y+=4;if(b.x<p.x+p.w&&b.x+b.w>p.x&&b.y<p.y+p.h&&b.y+b.h>p.y)over=true;}
    const n=blocks.length;blocks=blocks.filter(b=>b.y<c.height);score+=n-blocks.length;
  }
  x.clearRect(0,0,c.width,c.height);
  x.fillStyle='#4cf';x.fillRect(p.x,p.y,p.w,p.h);
  x.fillStyle='#f54';for(const b of blocks)x.fillRect(b.x,b.y,b.w,b.h);
  sEl.textContent='Score: '+score+(over?'  Game over, press space':'');
  requestAnimationFrame(step);
}
step();
</script></body></html>
"""


def main() -> None:
    for sub in ("deck-iterate", "doc-revise", "attachments", "loop-game"):
        (FIX / sub).mkdir(parents=True, exist_ok=True)
    quarterly(FIX / "deck-iterate" / "quarterly.pptx")
    policy(FIX / "doc-revise" / "policy.docx")
    notes_docx(FIX / "attachments" / "notes.docx")
    report_pdf(FIX / "attachments" / "report.pdf")
    chart_png(FIX / "attachments" / "chart.png")
    (FIX / "loop-game" / "game.html").write_text(GAME)
    for p in sorted(FIX.rglob("*")):
        if p.is_file():
            print(f"{p.relative_to(FIX)}  {p.stat().st_size} B")


if __name__ == "__main__":
    main()
