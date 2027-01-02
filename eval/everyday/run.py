"""Everyday test: 12 short, hard office and research asks, run on a private LumaCode, scored by code and a blind judge.

  python3 eval/everyday/run.py run dev NAME [task ...] [--model ID] [--effort E] [--code DIR] [--workers 2]
  python3 eval/everyday/run.py grade dev NAME        score the code checks of a finished run (any run folder with answers)
  python3 eval/everyday/run.py sheet dev A B ...     write a blind sheet for the judge: every run's answers, shuffled
  python3 eval/everyday/run.py score dev SHEET       merge the judge's verdicts and print the table
Runs land in eval/everyday/runs/<set>/<name>/<task>/. The LumaCode in use is never touched.
"""
import argparse, concurrent.futures as cf, importlib.util, json, os, random, re, shutil, signal, socket, subprocess, sys, tempfile, time, urllib.error, urllib.request, zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
PORT, GW = 7831, 7841
URL = re.compile(r"https?://[^\s)\]>\"'|*`]+")
import urllib.parse
norm = lambda u: re.sub(r"^https?://(www\.)?", "", urllib.parse.unquote(u).rstrip(".,;:")).split("#")[0].rstrip("/").lower()


class Answer:
    """What a check sees: the reply, the draft card, the files made, and every address the tools returned."""
    def __init__(self, d: Path):
        j = json.loads((d / "answer.json").read_text())
        self.work, self.reply, self.draft, self.seen = d / "work", j["reply"], j.get("draft", ""), {norm(u) for u in j.get("seen", [])}
        self.all = (self.draft + "\n\n" + self.reply).strip()

        self.finished = self.draft or self._finished()

    def _finished(self):
        """The text to paste, for a model that has no draft card: without its lead-in and its notes to the user."""
        seg = max(re.split(r"(?m)^\s*(?:-{3,}|```\w*|\*{3,})\s*$", self.reply), key=len).strip()
        seg = re.sub(r"\A(?:Here(?:'s| is| are)|Below is|This is|I've (?:written|drafted))[^\n]*\n+", "", seg)
        return re.split(r"(?mi)^\W*(?:notes? (?:for|to) you|before (?:you|it|this)|a few (?:things|notes)|things to (?:check|know)|one thing|two things|to check|check before)[^\n]*$", seg)[0].strip()

    def cited(self): return {norm(u) for u in URL.findall(self.all)}
    def cited_ok(self): return sum(c in self.seen for c in self.cited())
    def cited_bad(self): return sum(not any(c == s or s.startswith(c) for s in self.seen) for c in self.cited())
    def file(self, ext):
        got = sorted((p for p in self.work.rglob("*" + ext) if ".luma" not in p.parts and not p.name.startswith("~")), key=lambda p: -p.stat().st_mtime)
        return got[0] if got else None

    def doc(self, ext):
        p = self.file(ext)
        if not p: return ""
        with zipfile.ZipFile(p) as z:
            return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", re.sub(r"</w:p>", "\n", " ".join(z.read(n).decode("utf8", "ignore") for n in z.namelist() if re.match(r"word/(document|header\d*|footer\d*)\.xml", n)))))

    def tables(self):
        p = self.file(".docx")
        return zipfile.ZipFile(p).read("word/document.xml").count(b"<w:tbl>") if p else 0

    def _convert(self, p, to):
        out = Path(tempfile.mkdtemp())
        subprocess.run(["soffice", f"-env:UserInstallation=file://{out}/prof", "--headless", "--convert-to", to, "--outdir", str(out), str(p)], capture_output=True, timeout=90)
        got = list(out.glob("*." + to.split(":")[0])); return got[0] if got else None

    def pages(self, ext):
        p = self.file(ext); q = p and self._convert(p, "pdf")
        return int(re.search(r"Pages:\s+(\d+)", subprocess.run(["pdfinfo", str(q)], capture_output=True, text=True).stdout)[1]) if q else 0

    def sheet(self):
        import openpyxl
        p = self.file(".xlsx")
        if not p: return [], 0
        q = self._convert(p, "xlsx:Calc MS Excel 2007 XML") or p
        cells = lambda f, v: [c.value for ws in openpyxl.load_workbook(f, data_only=v) for r in ws.iter_rows() for c in r if c.value is not None]
        return cells(q, True), sum(isinstance(x, str) and x.startswith("=") for x in cells(p, False))


def tasks(set_, only=()):
    ts = [json.loads(p.read_text()) | {"dir": p.parent} for p in sorted((HERE / set_).glob("*/task.json"))]
    return [t for t in ts if not only or t["id"] in only]


# ---- a private LumaCode ------------------------------------------------------------------------------------------
class Luma:
    def __init__(self, code: Path, home: Path):
        self.code, self.home = code, home
        own = Path.home() / "Library/Application Support/LumaCode"
        home.mkdir(parents=True, exist_ok=True)
        for n in ("skills", "skills-adapted", "skills.json", "profile.md"):
            if (own / n).exists() and not (home / n).exists(): subprocess.run(["/bin/cp", "-Rc", str(own / n), str(home / n)])
        s = json.loads((own / "settings.json").read_text())
        (home / "settings.json").write_text(json.dumps({k: v for k, v in s.items() if k not in ("cloud", "browser")}, indent=1))

    def __enter__(self):
        with socket.socket() as k:
            if k.connect_ex(("127.0.0.1", PORT)) == 0: raise SystemExit(f"port {PORT} is taken: another test run is going")
        env = {k: v for k, v in os.environ.items() if not re.search(r"KEY|TOKEN|SECRET|PASSWORD|^LUMA|^QWEN|^CLAUDE|^ANTHROPIC", k)}
        env.update(LUMACODE_HOME=str(self.home), LUMA_PORT=str(PORT), LUMA_GW_PORT=str(GW), PYTHONPATH=str(self.code), PYTHONDONTWRITEBYTECODE="1")
        self.p = subprocess.Popen([str(self.code / ".venv/bin/python"), "-m", "lumacode.daemon"], cwd=self.code, env=env, stdout=open(self.home / "daemon.out", "a"), stderr=subprocess.STDOUT, start_new_session=True)
        for _ in range(120):
            try: self.api("GET", "/sessions"); return self
            except Exception: time.sleep(.5)
        self.__exit__(); raise SystemExit("the private LumaCode didn't start; see " + str(self.home / "daemon.out"))

    def __exit__(self, *_):
        try: os.killpg(self.p.pid, signal.SIGTERM); self.p.wait(25)
        except (subprocess.TimeoutExpired, ProcessLookupError):
            try: os.killpg(self.p.pid, signal.SIGKILL)
            except ProcessLookupError: pass

    def api(self, m, path, body=None):
        h = {"X-Luma-Token": (self.home / "api.token").read_text().strip(), "Host": f"127.0.0.1:{PORT}", "Content-Type": "application/json"}
        with urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{PORT}{path}", json.dumps(body).encode() if body is not None else None, h, method=m), timeout=30) as r:
            return json.loads(r.read() or b"null")


def run_one(L: Luma, t: dict, out: Path, a) -> str:
    d = out / t["id"]; shutil.rmtree(d, ignore_errors=True); work = d / "work"; work.mkdir(parents=True)
    if (t["dir"] / "files").exists(): shutil.copytree(t["dir"] / "files", work, dirs_exist_ok=True)
    body = {"dir": str(work), "title": t["id"], "request": t["prompt"]} | {k: v for k, v in (("model", a.model), ("effort", a.effort)) if v}
    sid = L.api("POST", "/sessions", body)["id"]
    t0 = time.monotonic(); L.api("POST", f"/sessions/{sid}/prompt", {"text": t["prompt"]})
    since, ev, asked, status = 0, [], [], "timeout"
    while time.monotonic() - t0 < a.timeout:
        r = L.api("GET", f"/sessions/{sid}/events?since={since}"); since = r.get("next", since); new = r.get("events", []); ev += new
        for e in new:
            if e.get("type") == "parked":  # nobody is here to answer: count it, and say no
                asked.append(str(e.get("action") or e.get("reason") or e)[:300])
                try: L.api("POST", f"/approvals/{e.get('approval')}", {"decision": "deny"})
                except Exception: pass
        end = next((e for e in new if e.get("type") in ("turn_end", "error", "acp_ended")), None)
        if end: status = end["type"]; break
        time.sleep(1)
    wall = round(time.monotonic() - t0)
    for p in ("cancel", "end") if status == "timeout" else ("end",):
        try: L.api("POST", f"/sessions/{sid}/{p}", {})
        except Exception: pass
    say, seg, second, before = [], [], [], []
    drafts, calls = {}, {}
    for e in ev:
        u = e.get("update") or {}; k = u.get("sessionUpdate")
        if k == "agent_message_chunk": seg.append((u.get("content") or {}).get("text") or "")
        elif k in ("tool_call", "tool_call_update"):
            if seg: say.append("".join(seg)); seg = []
            c = calls.setdefault(u.get("toolCallId"), {}); c.update({x: u[x] for x in ("title", "status", "rawInput") if u.get(x)})
            c["name"] = (u.get("_meta") or {}).get("toolName") or c.get("name")
        elif e.get("type") == "second":  # the second reader (lumacode/second.py): a corrected answer takes the first one's place
            second.append({x: e[x] for x in e if x not in ("type", "ts")})
            if e["state"] == "fixing": before = [*say, "".join(seg)]
            if e["state"] == "changed" and seg: say.append("".join(seg)); seg = []
            if e["state"] == "same" and before: say, seg = before[:-1], before[-1:]
        elif e.get("type") == "mend" and e.get("state") == "start" and seg: say.append("".join(seg)); seg = []
        elif e.get("type") == "mend" and e.get("state") == "done" and (e.get("text") or any(say)):  # lumacode/mend.py: corrected where it stood
            while say and not say[-1].strip(): say.pop()
            last = say.pop() if say else ""; seg = [e.get("text") or last]
        elif e.get("type") == "draft": drafts[e.get("id")] = (f"Subject: {e['subject']}\n\n" if e.get("subject") else "") + e.get("text", "")
    say.append("".join(seg))
    ans = {"task": t["id"], "status": status, "wall": wall, "reply": say[-1].strip() or "\n".join(say).strip(), "draft": "\n\n---\n\n".join(drafts.values()), "asked": asked, "second": second,
           "tools": [f"{c.get('name')}{'' if c.get('status') != 'failed' else ' FAILED'}" for c in calls.values()], "seen": sorted(set(URL.findall(json.dumps(ev).replace("\\n", " ").replace("\\", " "))) if t.get("web") else [])}
    if t.get("web"):  # an address the answer itself wrote doesn't prove it was seen
        tool = json.dumps([e for e in ev if (e.get("update") or {}).get("sessionUpdate") in ("tool_call", "tool_call_update")] + [e.get("found") for e in ev if e.get("type") == "second"], ensure_ascii=False).replace("\\n", " ").replace("\\", " ")
        ans["seen"] = sorted(set(URL.findall(tool)))
    (d / "events.jsonl").write_text("\n".join(json.dumps(e) for e in ev)); (d / "answer.json").write_text(json.dumps(ans, indent=1))
    return f"{t['id']:18} {status:9} {wall:4}s  {len(calls)} calls" + (f"  ASKED {len(asked)}" if asked else "")


def grade(set_, name, only=()):
    n = ok = 0
    for t in tasks(set_, only):
        d = HERE / "runs" / set_ / name / t["id"]
        if not (d / "answer.json").exists(): print(f"{t['id']:18} no answer"); continue
        spec = importlib.util.spec_from_file_location("c_" + re.sub(r"\W", "_", t["id"]), t["dir"] / "checks.py"); m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
        try: c = m.check(Answer(d))
        except Exception as e: c = {f"check crashed: {type(e).__name__} {e}": False}
        c = {k: bool(v) for k, v in c.items()}; (d / "code.json").write_text(json.dumps(c)); n += len(c); ok += sum(c.values())
        print(f"{t['id']:18} {sum(c.values())}/{len(c)}  " + ", ".join(k for k, v in c.items() if not v))
    print(f"code checks {ok}/{n}")


def sheet(set_, names):
    """One file per task: the ask, the facts, the statements, and each run's answer under a random letter."""
    R = random.Random(); out = HERE / "runs" / set_ / ("sheet-" + "-".join(names)); shutil.rmtree(out, ignore_errors=True); out.mkdir(parents=True); key = {}
    for t in tasks(set_):
        have = [n for n in names if (HERE / "runs" / set_ / n / t["id"] / "answer.json").exists()]; R.shuffle(have); key[t["id"]] = dict(zip("ABCDEFGH", have))
        ref = t["ref"] if t["ref"] != "see expect.json" else (t["dir"] / "expect.json").read_text()
        parts = [f"# Task {t['id']}\n\n## The ask\n{t['prompt']}\n\n## Facts (reliable)\n{ref}\n\n## Statements\n" + "\n".join(f"{i}. {s}" for i, s in enumerate(t["judge"], 1))]
        for L, n in key[t["id"]].items():
            a = Answer(HERE / "runs" / set_ / n / t["id"]); doc = a.doc(".docx")
            parts.append(f"\n\n=================== ANSWER {L} ===================\n" + (f"[Finished text to send]\n{a.draft}\n\n[Message with it]\n" if a.draft else "") + a.reply + (f"\n\n[Text of the document it made]\n{doc[:9000]}" if doc else ""))
        (out / f"{t['id']}.md").write_text("".join(parts))
    (HERE / "runs" / set_ / f"key-{'-'.join(names)}.json").write_text(json.dumps(key)); print(out)


def score(set_, names):
    tag = "-".join(names); key = json.loads((HERE / "runs" / set_ / f"key-{tag}.json").read_text()); V = json.loads((HERE / "runs" / set_ / f"sheet-{tag}" / "verdicts.json").read_text())
    tot = {n: [0, 0, 0, 0] for n in names}; best = {n: 0. for n in names}; miss = {n: [] for n in names}
    print(f"{'task':18}" + "".join(f"{n:>26}" for n in names))
    for t in tasks(set_):
        line = f"{t['id']:18}"; back = {n: L for L, n in key.get(t["id"], {}).items()}; v = V.get(t["id"], {})
        for n in names:
            if n not in back: line += f"{'-':>26}"; continue
            yes = v["answers"][back[n]]; code = json.loads((HERE / "runs" / set_ / n / t["id"] / "code.json").read_text()); w = json.loads((HERE / "runs" / set_ / n / t["id"] / "answer.json").read_text()).get("wall", 0)
            tot[n][0] += sum(map(bool, yes)); tot[n][1] += len(yes); tot[n][2] += sum(code.values()); tot[n][3] += len(code)
            miss[n] += [f"{t['id']}: {s[:110]}" for s, y in zip(t["judge"], yes) if not y] + [f"{t['id']}: [code] {k}" for k, y in code.items() if not y]
            line += f"{sum(map(bool, yes))}/{len(yes)} + {sum(code.values())}/{len(code)} {w:>4}s".rjust(26)
        for L in v.get("best", []): best[key[t["id"]][L]] += 1 / len(v["best"])
        print(line)
    for n in names:
        j, J, c, C = tot[n]; print(f"\n{n}: {100 * (j + c) / max(1, J + C):.1f}%  (judge {j}/{J}, code {c}/{C}), best answer on {best[n]:.1f}"); print("  misses:\n   " + "\n   ".join(miss[n]))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("cmd"); ap.add_argument("set"); ap.add_argument("names", nargs="+")
    ap.add_argument("--model"); ap.add_argument("--effort"); ap.add_argument("--code", default=str(HERE.parent.parent)); ap.add_argument("--workers", type=int, default=2); ap.add_argument("--timeout", type=int, default=420)
    a = ap.parse_args()
    if a.cmd == "run":
        name, only = a.names[0], a.names[1:]; out = HERE / "runs" / a.set / name; t0 = time.monotonic()
        with Luma(Path(a.code).resolve(), HERE / "runs" / "home") as L, cf.ThreadPoolExecutor(a.workers) as ex:
            for f in cf.as_completed([ex.submit(run_one, L, t, out, a) for t in tasks(a.set, only)]):
                try: print(f.result(), flush=True)
                except Exception as e: print("run failed:", type(e).__name__, e, flush=True)
        print(f"wall {time.monotonic() - t0:.0f}s"); grade(a.set, name, only)
    elif a.cmd == "grade": grade(a.set, a.names[0], a.names[1:])
    elif a.cmd == "sheet": sheet(a.set, a.names)
    elif a.cmd == "score": score(a.set, a.names)
