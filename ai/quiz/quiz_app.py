"""
RyanAI Soru Makinesi: endless practice questions from the home AI server.

- Three question types:
    mcq      "what does this print?" with 4 options (Python, TS or concept: Playwright, Git, test theory)
    fill     a working function with 1-3 parts replaced by ___ (fill the blanks)
    scratch  only the function signature; write it from zero
- Questions only use topics already taught (topics.json, exported from the StartOver tracker), and every
  question mixes one focus topic with 2 random older topics, so old lessons keep coming back.
- Every generated question is checked BEFORE it is shown: the model's own solution must pass its own tests,
  and an mcq's correct option must match what the code really prints. Broken questions are thrown away.
- Answers are graded by running the code in a short-lived subprocess with a time and memory limit.
- Every attempt is saved (SQLite), so progress can be copied into ILERLEME.md.
- "Akilli" (auto) mode is the default: it puts new, due-for-review (1-3-7-14-21-30 days) and weak topics first,
  keeps Python and TypeScript side by side, and picks the question type from how the topic is going.
- topics.json follows the lessons: a sync timer pulls the repo every hour, and the app re-reads the file when it changes.

Run on aiserver:
  QUIZ_PIN=<your pin> uvicorn quiz_app:app --host 0.0.0.0 --port 8091
Security: this app RUNS CODE that you type. Keep it LAN only (never port-forward 8091), set QUIZ_PIN, and run it
as an unprivileged user (scripts/setup-quiz.sh creates one).
"""
import asyncio
import json
import os
import random
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import uuid
from typing import Any, Dict, List, Optional

import httpx
from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.environ.get("QUIZ_DATA", os.path.join(HERE, "data"))
DB_PATH = os.path.join(DATA, "quiz.db")
OLLAMA = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434")
MODEL = os.environ.get("QUIZ_MODEL", "qwen2.5-coder:7b")
PIN = os.environ.get("QUIZ_PIN", "")
RUN_TIMEOUT = 5
MAX_CODE = 8000
TRIES = 4
NODE = os.environ.get("QUIZ_NODE") or shutil.which("node")   # setup-quiz.sh installs Node 22 in /opt if needed
if NODE:  # TS needs Node 22.6+ (runs .ts files directly with --experimental-strip-types)
    try:
        _chk = subprocess.run([NODE, "--experimental-strip-types", "-e", "const x: number = 1"], capture_output=True, timeout=10)
        NODE = NODE if _chk.returncode == 0 else None
    except Exception:
        NODE = None

TOPICS_FILE = os.path.join(HERE, "topics.json")
_topics_cache: Dict[str, Any] = {"mtime": 0.0, "data": []}
INTERVALS = [1, 3, 7, 14, 21, 30]  # spaced review days after each correct review (then every 30 days, forever)


# After each lesson the teacher pushes a fresh topics.json to GitHub. The server takes it from there when the app
# starts, when the page opens, or when POST /api/sync is called (no clock-based polling).
TOPICS_URL = os.environ.get("QUIZ_TOPICS_URL",
                            "https://raw.githubusercontent.com/fikoture/device-lab/main/ai/quiz/topics.json")
LIVE_TOPICS = os.path.join(DATA, "topics.json")
_sync: Dict[str, Any] = {"at": 0.0, "newest": set()}   # newest = topic ids that arrived with the last sync


def get_topics() -> List[Dict[str, Any]]:
    """The newest topic list: the synced copy if there is one, else the one shipped with the app."""
    path = LIVE_TOPICS if os.path.exists(LIVE_TOPICS) else TOPICS_FILE
    m = os.path.getmtime(path)
    if (path, m) != _topics_cache["mtime"]:
        _topics_cache["data"] = json.load(open(path, encoding="utf-8"))
        _topics_cache["mtime"] = (path, m)
    return _topics_cache["data"]


def topics_ok(data: Any) -> bool:
    return isinstance(data, list) and len(data) > 0 and all(
        isinstance(t, dict) and all(isinstance(t.get(k), str) for k in ("id", "name", "lang", "status")) for t in data)


async def sync_topics(min_gap: float = 0) -> Dict[str, Any]:
    """Fetch topics.json from GitHub; keep it only if it is valid. Never raises."""
    if time.time() - _sync["at"] < min_gap:
        return {"synced": False, "reason": "recently synced"}
    _sync["at"] = time.time()
    try:
        async with httpx.AsyncClient(timeout=15) as c:
            r = await c.get(TOPICS_URL)
            r.raise_for_status()
            data = r.json()
        if not topics_ok(data):
            return {"synced": False, "reason": "bad topics.json"}
        old = [t["id"] for t in get_topics()]
        os.makedirs(DATA, exist_ok=True)
        tmp = LIVE_TOPICS + ".tmp"
        json.dump(data, open(tmp, "w", encoding="utf-8"), ensure_ascii=False)
        os.replace(tmp, LIVE_TOPICS)
        new = [t["id"] for t in data if t["id"] not in old]
        if new:
            _sync["newest"] = set(new)
            _kick.set()                   # new topics: start making their questions now
        return {"synced": True, "topics": len(data), "new": new}
    except Exception as e:
        return {"synced": False, "reason": str(e)[:200]}
NOT_TAUGHT = ("Use only beginner tools: for loops, if/else statements, lists, dicts with d.get(k, 0), split, strip, "
              "lower/upper, int/str, len, append, in, f-strings (TypeScript: for...of, Record, ?? 0, map with arrow "
              "functions, trim/toLowerCase/split). Do NOT use: dict.fromkeys, set, sorted/sort, enumerate, zip, Counter, "
              ".items(), map()/filter()/any()/all() in Python, while, break, try/except, classes, imports, dict "
              "comprehension, ternary (a if b else c / a ? b : c), JS filter/reduce/forEach/spread/template literals. "
              "Code using these is rejected. "
              "Every variable and parameter name must say what it holds (line, device, count, index, result): "
              "NEVER one-letter names like l, s, k, v, d, i, x, n.")

app = FastAPI(title="RyanAI Soru Makinesi")
app.mount("/static", StaticFiles(directory=os.path.join(HERE, "static")), name="static")
PENDING: Dict[str, Dict[str, Any]] = {}      # question id -> full question (with solution), server side only


# ------------------------------------------------------------------ storage
def db() -> sqlite3.Connection:
    os.makedirs(DATA, exist_ok=True)
    con = sqlite3.connect(DB_PATH)
    con.execute("""CREATE TABLE IF NOT EXISTS attempts (
        id INTEGER PRIMARY KEY, ts REAL, qtype TEXT, lang TEXT, topics TEXT, title TEXT,
        correct INTEGER, tries INTEGER)""")
    return con


def check_pin(pin: Optional[str]) -> None:
    if PIN and pin != PIN:
        raise HTTPException(401, "PIN gerekli")


# ------------------------------------------------------------------ running code
def _limits_python() -> None:  # runs in the child process only (Linux)
    import resource
    resource.setrlimit(resource.RLIMIT_CPU, (RUN_TIMEOUT, RUN_TIMEOUT))
    resource.setrlimit(resource.RLIMIT_AS, (512 * 1024 * 1024, 512 * 1024 * 1024))


def _limits_node() -> None:  # V8 reserves a lot of virtual memory, so node gets a heap cap instead of RLIMIT_AS
    import resource
    resource.setrlimit(resource.RLIMIT_CPU, (RUN_TIMEOUT, RUN_TIMEOUT))


def _run(cmd: List[str], path: str) -> Dict[str, Any]:
    lim = _limits_node if cmd[0] == NODE else _limits_python
    try:
        p = subprocess.run(cmd, cwd=os.path.dirname(path), capture_output=True, text=True, timeout=RUN_TIMEOUT,
                           env={"PATH": "/usr/bin:/bin", "NODE_NO_WARNINGS": "1"},
                           preexec_fn=lim if sys.platform.startswith("linux") else None)
        return {"out": p.stdout, "err": p.stderr[-1500:], "code": p.returncode}
    except subprocess.TimeoutExpired:
        return {"out": "", "err": f"Zaman asimi: kod {RUN_TIMEOUT} saniyede bitmedi (sonsuz dongu?)", "code": -1}


def run_snippet(lang: str, code: str) -> Dict[str, Any]:
    """Run a full program, return its stdout (used to verify mcq answers)."""
    with tempfile.TemporaryDirectory() as tmp:
        if lang == "python":
            f = os.path.join(tmp, "main.py")
            open(f, "w").write(code)
            return _run([sys.executable, "-I", f], f)
        if lang == "ts" and NODE:
            f = os.path.join(tmp, "main.ts")
            open(f, "w").write(code)
            return _run([NODE, "--max-old-space-size=256", "--experimental-strip-types", f], f)
    return {"out": "", "err": "TypeScript runner is missing on the server (needs Node 22.6+). Run setup-quiz.sh again.", "code": -1}


def run_tests(lang: str, code: str, fn: str, tests: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Run fn(*args) for every test; return one result per test: ok, got, expected, error."""
    args = json.dumps([t["args"] for t in tests])
    if lang == "python":
        prog = (code + "\n\nimport json as _j\nfor _a in _j.loads(" + repr(args) + "):\n"
                "    try:\n        print(_j.dumps({'ok': True, 'v': " + fn + "(*_a)}))\n"
                "    except Exception as _e:\n        print(_j.dumps({'ok': False, 'e': type(_e).__name__ + ': ' + str(_e)}))\n")
    else:
        prog = (code + "\n\nconst _A: any[] = JSON.parse(" + json.dumps(args) + ");\n"
                "for (const _a of _A) {\n  try { const _v = (" + fn + " as any)(..._a); "
                "console.log(JSON.stringify({ ok: true, v: _v === undefined ? null : _v })); }\n"
                "  catch (_e) { console.log(JSON.stringify({ ok: false, e: String(_e) })); }\n}\n")
    r = run_snippet(lang, prog)
    lines = [ln for ln in r["out"].splitlines() if ln.startswith("{")]
    results = []
    for i, t in enumerate(tests):
        res = {"args": t["args"], "expected": t["expected"], "ok": False, "got": None, "error": ""}
        if i < len(lines):
            try:
                o = json.loads(lines[i])
            except ValueError:
                o = {"ok": False, "e": "okunamadi"}
            if o.get("ok"):
                res["got"] = o["v"]
                res["ok"] = same(o["v"], t["expected"])
            else:
                res["error"] = o.get("e", "")
        else:
            res["error"] = (r["err"].strip().splitlines() or ["calismadi"])[-1]
        results.append(res)
    return results


def same(a: Any, b: Any) -> bool:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool):
        return abs(a - b) < 1e-9
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(same(a[k], b[k]) for k in a)
    return a == b


# ------------------------------------------------------------------ generating questions
def history() -> List[tuple]:
    try:
        con = db()
        rows = con.execute("SELECT topics, correct, tries, qtype FROM attempts ORDER BY ts DESC LIMIT 200").fetchall()
        con.close()
        return rows
    except sqlite3.Error:
        return []


def topic_rate(tid: str, rows: List[tuple]) -> Optional[float]:
    """Share of first-try correct answers among the last 10 questions whose FOCUS was this topic."""
    mine = [r for r in rows if (r[0] or "").split(",")[0] == tid][:10]
    if len(mine) < 2:
        return None
    return sum(1 for r in mine if r[1] and r[2] == 1) / len(mine)


def weight(t: Dict[str, Any], rows: List[tuple]) -> float:
    """Smart mode: new, due, weak topics come first; just-asked topics rest."""
    w = 1.0
    if t["status"] == "goruldu":
        w *= 3                                    # seen but not yet solid
    try:
        days = (time.time() - time.mktime(time.strptime(t.get("last_ok") or "2000-01-01", "%Y-%m-%d"))) / 86400
    except ValueError:
        days = 99
    if days >= INTERVALS[min(t.get("reps", 0), len(INTERVALS) - 1)]:
        w *= 3                                    # due for spaced review
    rate = topic_rate(t["id"], rows)
    if rate is not None and rate < 0.6:
        w *= 3                                    # weak in this app
    recent = [(r[0] or "").split(",")[0] for r in rows[:6]]
    if t["id"] in recent:
        w *= 0.2                                  # was a focus a moment ago
    return w


def pick_topics(lang: str, focus: Optional[str]) -> List[Dict[str, Any]]:
    topics = get_topics()
    pool = [t for t in topics if t["lang"] == lang] or topics
    rows = history()
    first = next((t for t in topics if t["id"] == focus), None) or \
        random.choices(pool, weights=[weight(t, rows) for t in pool])[0]
    rest = [t for t in pool if t["id"] != first["id"]]
    return [first] + random.sample(rest, min(2, len(rest)))


def smart_choice(qtype: str, lang: str) -> tuple:
    """'auto' = the recommended mode: Python and TS side by side, some concept questions, and the question type
    follows how well the topic is going (weak -> multiple choice / fill, solid -> write from zero)."""
    if lang == "auto":
        lang = random.choices(["python", "ts", "concept"], weights=[45, 40, 15])[0]
    if qtype == "auto":
        qtype = "auto_pending"   # decided after the focus topic is known (make_question)
    return qtype, lang


def prompt_for(qtype: str, lang: str, topics: List[Dict[str, Any]], qlang: str) -> str:
    tl = "\n".join(f"- {t['id']}: {t['name']}" + (f" ({t['limit']})" if t["limit"] else "") for t in topics)
    words = "simple Turkish (short sentences)" if qlang == "tr" else "simple English (short sentences)"
    ctx = ("Context must be real SDET work: test logs, Jenkins build results, device battery or online status, "
           "proof-of-play logs from digital signage screens, API status codes. No fruit, no toy examples.")
    if qtype == "mcq":
        kind = "Python" if lang == "python" else ("TypeScript" if lang == "ts" else "a QA/test automation concept")
        body = (f"Write ONE multiple choice question about {kind}.\n"
                + ("It shows a SHORT program (3-8 lines) that prints exactly one line; the question is 'what does it print?'. "
                   "The program must be complete and runnable as is. Options are possible outputs; exactly one is right; "
                   "the wrong ones are common beginner mistakes.\n" if lang in ("python", "ts") else
                   "It asks about a concept (Playwright locator/assertion, Git, test types, test design). "
                   "Set code to an empty string unless a short code sample helps.\n")
                + 'JSON keys: "title", "question" (in ' + words + '), "code", "options" (list of 4 strings), '
                '"answer_index" (0-3), "explanation" (in ' + words + ').')
    else:
        lname = "Python" if lang == "python" else "TypeScript (typed parameters and return type)"
        body = (f"Write ONE small {lname} coding exercise: one function, 5-12 lines, beginner level.\n"
                'JSON keys: "title", "task" (one line: what to return, in ' + words + '), '
                '"rules" (2-4 short lines, each with a tiny example like  input -> output, in ' + words + '), '
                '"function_name", "solution" (the full working function only, no prints), '
                '"template" (the solution with 1-3 key parts replaced by ___ ; same as solution otherwise), '
                '"signature" (only the first line of the function, e.g. def f(lines): or '
                'function f(lines: string[]): number {), '
                '"tests" (4-6 items, each {"args": [JSON arguments], "expected": JSON result}; '
                'include a normal case, an empty input and one tricky case), '
                '"explanation" (2-3 sentences in ' + words + ': why the solution works and the most common mistake).')
    return (f"You write practice questions for a QA engineer preparing for SDET interviews.\n{ctx}\n"
            f"The question MUST practise all of these topics together, in a natural way:\n{tl}\n{NOT_TAUGHT}\n"
            f"{body}\nReturn ONLY one JSON object.")


async def ask_model(prompt: str) -> Dict[str, Any]:
    async with httpx.AsyncClient(timeout=180) as c:
        r = await c.post(f"{OLLAMA}/api/generate", json={
            "model": MODEL, "prompt": prompt, "format": "json", "stream": False,
            "keep_alive": "60m", "options": {"temperature": 0.8, "num_ctx": 3072, "num_predict": 900}})
        r.raise_for_status()
        return json.loads(r.json()["response"])


# Tools NOT taught yet. The prompt asks the model to avoid them, but small models forget, so every question's code
# is checked and thrown away if it uses one (Fikret's rule: a question never uses something not taught).
FORBIDDEN = {
    "python": [r"\bdict\.fromkeys\b", r"\bset\(", r"\bsorted\(", r"\.sort\(", r"\benumerate\(", r"\bzip\(",
               r"\bCounter\b", r"^\s*(import|from)\s", r"\btry\s*:", r"\bclass\s", r"\bfilter\(", r"\breduce\(",
               r"\bmap\(", r"\bany\(", r"\ball\(", r"\.items\(\)", r"\.isdigit\(", r"\.isalpha\(", r"\bwhile\b",
               r"\bbreak\b", r"\{[^{}]*\bfor\b[^{}]*\}", r"=[^=\n]*\bif\b[^:\n]*\belse\b", r"\breturn\b[^\n]*\bif\b[^:\n]*\belse\b",
               r"\bdefault\s*="],
    "ts": [r"\.filter\(", r"\.reduce\(", r"\.sort\(", r"\bnew Set\b", r"\bnew Map\b", r"\bObject\.(keys|values|entries)\b",
           r"\?[^?:\n]*:", r"\.forEach\(", r"\.\.\.", r"`", r"\bclass\s", r"\btry\s*\{", r"\bwhile\b", r"\bimport\b",
           r"\bJSON\.", r"\binterface\b"],
}


def untaught(lang: str, code: str) -> Optional[str]:
    for pat in FORBIDDEN.get(lang, []):
        m = re.search(pat, code or "", re.MULTILINE)
        if m:
            return m.group(0).strip()
    return None


# Fikret's rule: no one-letter variable names (l, s, k, d, i...): they make code hard to read. Names must say what
# they hold (line, device, count, index).
_STRINGS = re.compile(r"""("(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'|`[^`]*`)""")
_SHORT = {
    "python": [r"\bfor\s+([A-Za-z_]\w*(?:\s*,\s*[A-Za-z_]\w*)*)\s+in\b", r"\blambda\s+([^:]*):",
               r"^\s*([A-Za-z_]\w*(?:\s*,\s*[A-Za-z_]\w*)*)\s*(?:[-+*/]?=)(?!=)", r"\bdef\s+\w+\s*\(([^)]*)\)"],
    "ts": [r"\b(?:const|let|var)\s+\[?([A-Za-z_$][\w$]*(?:\s*,\s*[A-Za-z_$][\w$]*)*)\]?",
           r"\(([A-Za-z_$][\w$]*(?:\s*:\s*[^,)]+)?(?:\s*,\s*[A-Za-z_$][\w$]*(?:\s*:\s*[^,)]+)?)*)\)\s*(?::\s*[^={]+)?(?:=>|\{)",
           r"(?<![\w$.])([A-Za-z_$])\s*=>"],
}


def one_letter_name(lang: str, code: str) -> Optional[str]:
    """Return a one-letter variable / parameter name used in the code, or None."""
    text = _STRINGS.sub('""', code or "")
    for pat in _SHORT.get(lang, []):
        for m in re.finditer(pat, text, re.MULTILINE):
            for part in m.group(1).split(","):
                name = part.split(":")[0].split("=")[0].strip().lstrip("*")
                if len(name) == 1 and name != "_" and (name.isalpha() or name == "$"):
                    return name
    return None


def validate(q: Dict[str, Any], qtype: str, lang: str) -> Optional[str]:
    """Return None if the question is usable, else the reason it is not."""
    for field in ("code", "solution", "template"):
        bad = untaught(lang, str(q.get(field) or ""))
        if bad:
            return f"ogretilmemis arac kullandi: {bad}"
        short = one_letter_name(lang, str(q.get(field) or ""))
        if short:
            return f"tek harfli degisken adi: {short}"
    if qtype == "mcq":
        opts = q.get("options")
        if not (isinstance(opts, list) and len(opts) == 4 and isinstance(q.get("answer_index"), int)
                and 0 <= q["answer_index"] < 4 and q.get("question")):
            return "mcq bicimi bozuk"
        opts = [str(o) for o in opts]
        if len(set(o.strip() for o in opts)) < 4:
            return "secenekler ayni"
        q["options"] = opts
        if lang in ("python", "ts") and q.get("code"):
            r = run_snippet(lang, q["code"])
            if r["code"] != 0 and not r["err"]:
                return "kod calismadi"
            out = (r["out"].strip() or (r["err"].strip().splitlines() or [""])[-1])
            hits = [i for i, o in enumerate(opts) if norm(o) == norm(out) or (r["code"] != 0 and norm(o) in norm(out))]
            if len(hits) != 1:
                return f"dogru secenek gercek ciktiyla uyusmuyor (cikti: {out!r})"
            q["answer_index"] = hits[0]
        return None
    for k in ("task", "function_name", "solution", "tests"):
        if not q.get(k):
            return f"{k} eksik"
    if not re.fullmatch(r"[A-Za-z_]\w*", str(q["function_name"])):
        return "fonksiyon adi bozuk"
    tests = q["tests"]
    if not (isinstance(tests, list) and len(tests) >= 3 and all(isinstance(t, dict) and isinstance(t.get("args"), list)
                                                                  and "expected" in t for t in tests)):
        return "testler bozuk"
    if qtype == "fill" and "___" not in str(q.get("template", "")):
        return "doldurulacak bosluk yok"
    res = run_tests(lang, q["solution"], q["function_name"], tests)
    bad = [r for r in res if not r["ok"]]
    if bad:
        return f"cozum kendi testini gecmedi: {bad[0]}"
    return None


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", str(s).strip().strip("'\"`")).replace('"', "'")


async def make_question(qtype: str, lang: str, focus: Optional[str], qlang: str) -> Dict[str, Any]:
    if qtype == "random":
        qtype = random.choice(["mcq", "fill", "scratch"])
    if lang == "mixed":
        lang = random.choice(["python", "python", "ts", "concept"])
    qtype, lang = smart_choice(qtype, lang)
    if lang == "ts" and not NODE:
        lang = "python"
    if lang == "concept":
        qtype = "mcq"
    auto_type = qtype == "auto_pending"
    last = ""
    for _ in range(TRIES):
        topics = pick_topics(lang, focus)
        if auto_type and lang != "concept":
            rate = topic_rate(topics[0]["id"], history())
            if rate is None or topics[0]["status"] == "goruldu":
                qtype = random.choices(["mcq", "fill", "scratch"], weights=[30, 45, 25])[0]
            elif rate < 0.6:
                qtype = random.choices(["mcq", "fill"], weights=[40, 60])[0]
            else:
                qtype = random.choices(["mcq", "fill", "scratch"], weights=[15, 25, 60])[0]
        try:
            q = await ask_model(prompt_for(qtype, lang, topics, qlang))
        except Exception as e:  # model down, bad JSON
            last = f"model hatasi: {e}"
            continue
        why = await asyncio.to_thread(validate, q, qtype, lang)
        if why is None:
            q.update({"id": uuid.uuid4().hex, "qtype": qtype, "lang": lang,
                      "topics": [t["id"] for t in topics], "tries": 0})
            return q
        last = why
    raise HTTPException(503, f"The model could not make a valid question ({last}). Try again.")


def public(q: Dict[str, Any]) -> Dict[str, Any]:
    """What the browser may see: never the solution or the answer."""
    keep = ["id", "qtype", "lang", "topics", "title", "question", "code", "options", "task", "rules",
            "function_name"]
    p = {k: q[k] for k in keep if k in q}
    if q["qtype"] == "fill":
        p["starter"] = q["template"]
    elif q["qtype"] == "scratch":
        sig = (q.get("signature") or "").strip() or q["solution"].splitlines()[0]
        p["starter"] = sig + ("\n    \n" if q["lang"] == "python" else "\n  \n}\n")
    if q["qtype"] != "mcq":
        p["examples"] = q["tests"][:2]
    return p


# ------------------------------------------------------------------ API
class NewQ(BaseModel):
    qtype: str = "auto"     # auto (recommended) | random | mcq | fill | scratch
    lang: str = "auto"      # auto (recommended) | mixed | python | ts | concept
    focus: Optional[str] = None
    qlang: str = "en"       # the page is English; the "Turkce" button translates one question on demand
    prev: Optional[str] = None   # the question on screen before this one; unanswered = skipped, comes back later


class Answer(BaseModel):
    id: str
    choice: Optional[int] = None
    code: Optional[str] = None


def key(n: NewQ) -> str:
    return f"{n.qtype}|{n.lang}|{n.focus}|{n.qlang}"


BANK_TARGET = int(os.environ.get("QUIZ_BANK", "400"))  # unused, already-verified questions kept on disk
PER_TOPIC = int(os.environ.get("QUIZ_PER_TOPIC", "10"))  # ready questions kept for every topic
PER_NEW = int(os.environ.get("QUIZ_PER_NEW", "25"))      # ...and for a new topic (status goruldu): more practice
BANK_MAX = int(os.environ.get("QUIZ_BANK_MAX", "3000"))  # hard ceiling (a question is ~2 KB: 3000 = ~6 MB)
GEN_TASK: Dict[str, Any] = {"task": None}                # the background generation in flight (chat can stop it)
CHAT_AT = {"t": 0.0}                                     # last chat message time: background waits while you chat
WANTED: Dict[str, NewQ] = {}          # specific settings someone asked for -> make sure the bank has some
_kick = asyncio.Event()


def bank_db() -> sqlite3.Connection:
    con = db()
    con.execute("""CREATE TABLE IF NOT EXISTS bank (id TEXT PRIMARY KEY, created REAL, qtype TEXT, lang TEXT,
        focus TEXT, qlang TEXT, data TEXT, used INTEGER DEFAULT 0)""")
    cols = [r[1] for r in con.execute("PRAGMA table_info(bank)").fetchall()]
    if "later" not in cols:   # skipped questions wait until this time, then come back
        con.execute("ALTER TABLE bank ADD COLUMN later REAL DEFAULT 0")
    return con


def bank_add(q: Dict[str, Any], qlang: str) -> None:
    con = bank_db()
    con.execute("INSERT OR IGNORE INTO bank (id, created, qtype, lang, focus, qlang, data) VALUES (?,?,?,?,?,?,?)",
                (q["id"], time.time(), q["qtype"], q["lang"], q["topics"][0], qlang, json.dumps(q)))
    con.commit()
    con.close()


def bank_where(n: NewQ) -> tuple:
    cond, args = ["used = 0", "qlang = ?", "(later IS NULL OR later <= ?)"], [n.qlang, time.time()]
    if not NODE:
        cond.append("NOT (lang = 'ts' AND qtype != 'mcq')")   # no TS runner: never serve a TS question it cannot check
    if n.qtype in ("mcq", "fill", "scratch"):
        cond.append("qtype = ?"); args.append(n.qtype)
    if n.lang in ("python", "ts", "concept"):
        cond.append("lang = ?"); args.append(n.lang)
    if n.focus:
        cond.append("focus = ?"); args.append(n.focus)
    return " AND ".join(cond), args


SKIP_WAIT = 30 * 60   # a skipped question comes back after 30 minutes (it is never thrown away)


def postpone(qid: Optional[str]) -> None:
    """You moved on without answering: the question goes back to the bank and waits SKIP_WAIT seconds."""
    q = PENDING.get(qid or "")
    if not q or q["tries"] > 0:
        return
    q = dict(q, tries=0)
    con = bank_db()
    con.execute("INSERT OR IGNORE INTO bank (id, created, qtype, lang, focus, qlang, data) VALUES (?,?,?,?,?,?,?)",
                (q["id"], time.time(), q["qtype"], q["lang"], q["topics"][0], "en", json.dumps(q)))
    con.execute("UPDATE bank SET used = 0, later = ? WHERE id = ?", (time.time() + SKIP_WAIT, q["id"]))
    con.commit()
    con.close()
    PENDING.pop(q["id"], None)


def bank_count(n: Optional[NewQ] = None) -> int:
    con = bank_db()
    if n is None:
        c = con.execute("SELECT COUNT(*) FROM bank WHERE used = 0").fetchone()[0]
    else:
        w, a = bank_where(n)
        c = con.execute(f"SELECT COUNT(*) FROM bank WHERE {w}", a).fetchone()[0]
    con.close()
    return c


def bank_take(n: NewQ) -> Optional[Dict[str, Any]]:
    """Take one ready question. Smart mode prefers questions whose focus topic is new, due or weak right now."""
    w, a = bank_where(n)
    con = bank_db()
    rows = con.execute(f"SELECT id, focus, data FROM bank WHERE {w} ORDER BY RANDOM() LIMIT 200", a).fetchall()
    if not rows:
        con.close()
        return None
    topics = {t["id"]: t for t in get_topics()}
    hist = history()
    rows = [r for r in rows if r[1] in topics] or rows
    pick = random.choices(rows, weights=[weight(topics[r[1]], hist) if r[1] in topics else 0.1 for r in rows])[0]
    con.execute("UPDATE bank SET used = 1 WHERE id = ?", (pick[0],))
    con.commit()
    con.close()
    return json.loads(pick[2])


def on_battery() -> bool:
    """True when the laptop runs on battery: then generation waits, so the GPU does not drain the battery."""
    import glob
    for f in glob.glob("/sys/class/power_supply/*/online"):
        try:
            if open(f).read().strip() == "1":
                return False          # an AC adapter is plugged in
        except OSError:
            pass
    return bool(glob.glob("/sys/class/power_supply/BAT*"))


def thin_topic() -> Optional[NewQ]:
    """A topic with fewer ready questions than its goal (PER_NEW for new topics, PER_TOPIC otherwise), new first. This is how a topic
    added to topics.json after a lesson gets its own questions on top of the full bank."""
    con = bank_db()
    have = dict(con.execute("SELECT focus, COUNT(*) FROM bank WHERE used = 0 GROUP BY focus").fetchall())
    con.close()
    goal = lambda t: PER_NEW if t["status"] == "goruldu" else PER_TOPIC   # noqa: E731
    thin = [t for t in get_topics() if have.get(t["id"], 0) < goal(t) and (t["lang"] != "ts" or NODE)]
    if not thin:
        return None
    thin.sort(key=lambda t: (t["id"] not in _sync["newest"], t["status"] != "goruldu", have.get(t["id"], 0)))
    t = thin[0]
    return NewQ(qlang="en", lang=t["lang"] if t["lang"] in ("python", "ts", "concept") else "auto", focus=t["id"])


async def bank_worker() -> None:
    """While plugged in, keep the bank full: first any setting you asked for that has nothing ready, then smart
    (Akilli) questions up to BANK_TARGET. One question at a time, short pause between them so the GPU cools."""
    while True:
        if on_battery():
            await asyncio.sleep(60)
            continue
        if time.time() - CHAT_AT["t"] < 120:
            await asyncio.sleep(5)            # you are chatting: the model answers you first
            continue
        urgent = [n for n in list(WANTED.values()) if bank_count(n) < 3]
        thin = thin_topic() if bank_count() < BANK_MAX else None
        if urgent:
            n = urgent[0]
        elif thin:
            n = thin
        elif bank_count() < BANK_TARGET:
            n = NewQ(qlang="en")
        else:
            _kick.clear()
            try:
                await asyncio.wait_for(_kick.wait(), timeout=600)
            except asyncio.TimeoutError:
                pass
            continue
        try:
            GEN_TASK["task"] = asyncio.create_task(make_question(n.qtype, n.lang, n.focus, n.qlang))
            q = await GEN_TASK["task"]
            bank_add(q, n.qlang)
        except asyncio.CancelledError:
            pass                              # stopped because you started chatting
        except Exception:
            await asyncio.sleep(10)
        finally:
            GEN_TASK["task"] = None
        await asyncio.sleep(3)


def want(n: NewQ) -> None:
    if n.qtype in ("mcq", "fill", "scratch") or n.lang in ("python", "ts", "concept") or n.focus or n.qlang != "tr":
        WANTED[key(n)] = n
        while len(WANTED) > 4:
            WANTED.pop(next(iter(WANTED)))
    _kick.set()


def load_seed() -> int:
    """Put the hand-checked seed.json questions into the bank once. Stable ids + INSERT OR IGNORE: a seed question
    you already answered is never added back."""
    path = os.path.join(HERE, "seed.json")
    if not os.path.exists(path):
        return 0
    con = bank_db()
    before = con.total_changes
    for q in json.load(open(path, encoding="utf-8")):
        con.execute("INSERT OR IGNORE INTO bank (id, created, qtype, lang, focus, qlang, data) VALUES (?,?,?,?,?,?,?)",
                    (q["id"], time.time(), q["qtype"], q["lang"], q["topics"][0], "en", json.dumps(q)))
    con.execute("DELETE FROM bank WHERE used = 0 AND qlang != 'en'")     # old Turkish questions: page is English now
    for qid, lang, data in con.execute("SELECT id, lang, data FROM bank WHERE used = 0").fetchall():
        q = json.loads(data)                 # questions made before the no-one-letter-names rule: throw away
        if one_letter_name(lang, (q.get("code") or "") + "\n" + (q.get("solution") or "")):
            con.execute("DELETE FROM bank WHERE id = ?", (qid,))
    con.commit()
    added = con.total_changes - before
    con.close()
    return added


@app.on_event("startup")
async def start_bank() -> None:
    bank_db().close()
    load_seed()
    asyncio.create_task(sync_topics())
    asyncio.create_task(bank_worker())


@app.post("/api/sync")
async def sync_now():
    """Called by the teacher after a lesson push (from the Mac on the same network). It only fetches the public
    topics.json from GitHub, so it needs no PIN; at most once every 20 seconds."""
    return await sync_topics(min_gap=20)


@app.get("/api/topics")
async def topics(x_pin: Optional[str] = Header(default=None)):
    check_pin(x_pin)
    await sync_topics(min_gap=300)        # page opened: take the newest list (at most every 5 minutes)
    return {"topics": get_topics(), "model": MODEL, "ts_runner": bool(NODE)}


@app.post("/api/question")
async def new_question(n: NewQ, x_pin: Optional[str] = Header(default=None)):
    check_pin(x_pin)
    if n.qtype not in ("auto", "random", "mcq", "fill", "scratch") or \
            n.lang not in ("auto", "mixed", "python", "ts", "concept"):
        raise HTTPException(400, "bilinmeyen secim")
    want(n)
    await asyncio.to_thread(postpone, n.prev)
    q = await asyncio.to_thread(bank_take, n) or await make_question(n.qtype, n.lang, n.focus, n.qlang)
    _kick.set()                            # the bank refills while you solve this one
    PENDING[q["id"]] = q
    if len(PENDING) > 200:
        PENDING.pop(next(iter(PENDING)))
    return public(q)


@app.post("/api/warm")
async def warm(n: NewQ, x_pin: Optional[str] = Header(default=None)):
    """Called when the page opens or settings change: start filling that pool before the first click."""
    check_pin(x_pin)
    want(n)
    return {"ready": bank_count(n)}


@app.post("/api/answer")
async def answer(a: Answer, x_pin: Optional[str] = Header(default=None)):
    check_pin(x_pin)
    q = PENDING.get(a.id)
    if not q:
        raise HTTPException(404, "question not found (the server may have restarted)")
    if q["qtype"] != "mcq" and "___" in (a.code or ""):
        return {"correct": False, "results": [], "message": "There is still a ___ left. Fill in the blanks."}
    q["tries"] += 1
    if q["qtype"] == "mcq":
        if a.choice is None:
            raise HTTPException(400, "secim yok")
        correct = a.choice == q["answer_index"]
        out = {"correct": correct, "answer_index": q["answer_index"], "explanation": q.get("explanation", ""),
               "answer_text": q["options"][q["answer_index"]]}
    else:
        code = (a.code or "")[:MAX_CODE]
        results = await asyncio.to_thread(run_tests, q["lang"], code, q["function_name"], q["tests"])
        correct = all(r["ok"] for r in results)
        out = {"correct": correct, "results": results, "explanation": q.get("explanation", "")}
        if not correct:
            out["solution"] = q["solution"]      # wrong: show the working solution and why, right away
    if q["tries"] == 1 or q["qtype"] == "mcq":     # score the FIRST attempt (honest stats)
        con = db()
        con.execute("INSERT INTO attempts (ts, qtype, lang, topics, title, correct, tries) VALUES (?,?,?,?,?,?,?)",
                    (time.time(), q["qtype"], q["lang"], ",".join(q["topics"]), q.get("title", ""),
                     1 if correct else 0, q["tries"]))
        con.commit()
        con.close()
    return out


@app.post("/api/reveal")
def reveal(a: Answer, x_pin: Optional[str] = Header(default=None)):
    check_pin(x_pin)
    q = PENDING.get(a.id)
    if not q or q["qtype"] == "mcq" or q["tries"] < 1:
        raise HTTPException(400, "cozum bir denemeden sonra acilir")
    return {"solution": q["solution"]}


class Chat(BaseModel):
    id: str
    messages: List[Dict[str, str]]     # [{"role": "user"|"assistant", "content": "..."}]
    code: Optional[str] = None         # what you have written so far (coding questions)
    reply_lang: Optional[str] = None   # "tr" when the Turkish view is on: answer in Turkish


CHAT_RULES = (
    "You help Fikret, a QA engineer preparing for SDET interviews. He is solving the practice question below and "
    "asks you about it.\n"
    "- Reply in the language he writes in (Turkish or English). Simple, short sentences, at most 6-8. If useful, a "
    "tiny code piece and a step-by-step trace.\n"
    "- Everyday analogies are welcome (drawer, counter, football).\n"
    "- If he has NOT answered yet, do not give the answer or the full solution: ask one guiding question or give a "
    "small hint. Only if he clearly asks for the answer or the solution, give it.\n"
    "- If he HAS answered (see below), explain the correct answer and why, plainly.\n"
    "- The 'correct answer' below was found by really running the code: trust it. If the question has a typo or "
    "something unclear or wrong, be honest and say so, and why.\n"
    "- Talk only about this question and Python / TypeScript / testing. Do not suggest tools he has not learned "
    "(set, sorted, dict comprehension, filter, reduce, ternary).\n")


def chat_context(q: Dict[str, Any], code: Optional[str]) -> str:
    lang = {"python": "Python", "ts": "TypeScript", "concept": "Concept"}[q["lang"]]
    parts = [f"QUESTION ({lang}, type: {q['qtype']}, topics: {', '.join(q['topics'])}): {q.get('title', '')}"]
    if q["qtype"] == "mcq":
        parts.append("Question: " + q.get("question", ""))
        if q.get("code"):
            parts.append("Code:\n" + q["code"])
        parts.append("Options: " + " | ".join(q["options"]))
        parts.append("Correct answer: " + q["options"][q["answer_index"]])
    else:
        parts.append("Task: " + q.get("task", ""))
        parts.append("Rules: " + " / ".join(q.get("rules") or []))
        parts.append("Tests: " + json.dumps(q["tests"], ensure_ascii=False)[:1500])
        parts.append("Correct solution:\n" + q["solution"])
        if code:
            parts.append("Fikret's code so far:\n" + code[:MAX_CODE])
    if q.get("explanation"):
        parts.append("Explanation: " + q["explanation"])
    parts.append("Has Fikret answered: " + ("yes" if q["tries"] > 0 else "no, not yet"))
    return "\n".join(parts)


@app.post("/api/chat")
async def chat(c: Chat, x_pin: Optional[str] = Header(default=None)):
    check_pin(x_pin)
    q = PENDING.get(c.id)
    if not q:
        raise HTTPException(404, "question not found (the server may have restarted). Get a new question.")
    CHAT_AT["t"] = time.time()
    t = GEN_TASK["task"]
    if t and not t.done():
        t.cancel()                            # free the GPU for your answer
    rules = CHAT_RULES + ("- Always reply in simple Turkish.\n" if c.reply_lang == "tr" else "")
    msgs = [{"role": "system", "content": rules + "\n" + chat_context(q, c.code)}]
    for m in c.messages[-10:]:
        if m.get("role") in ("user", "assistant") and isinstance(m.get("content"), str):
            msgs.append({"role": m["role"], "content": m["content"][:2000]})
    try:
        async with httpx.AsyncClient(timeout=180) as cl:
            r = await cl.post(f"{OLLAMA}/api/chat", json={
                "model": MODEL, "messages": msgs, "stream": False, "keep_alive": "60m",
                "options": {"temperature": 0.3, "num_ctx": 4096, "num_predict": 450}})
            r.raise_for_status()
            text = r.json()["message"]["content"].strip()
    except Exception as e:
        raise HTTPException(503, f"The model could not answer: {e}")
    finally:
        CHAT_AT["t"] = time.time()
    return {"reply": text}


TR_FIELDS = ("title", "question", "task", "rules", "explanation", "options")


def tr_view(q: Dict[str, Any]) -> Dict[str, Any]:
    """Turkish texts the browser may see now: the explanation only after an answer, options only for concept
    questions (code-output options stay exactly as printed)."""
    t = dict(q["tr"])
    if q["tries"] < 1:
        t.pop("explanation", None)
    if q["lang"] != "concept" or not isinstance(t.get("options"), list) or len(t["options"]) != len(q["options"]):
        t.pop("options", None)
    return t


@app.post("/api/translate")
async def translate(a: Answer, x_pin: Optional[str] = Header(default=None)):
    """'Turkce' button: the question's texts in simple Turkish. Code, outputs and test values are never changed.
    Seed questions carry their Turkish original; model-made ones are translated once and kept."""
    check_pin(x_pin)
    q = PENDING.get(a.id)
    if not q:
        raise HTTPException(404, "question not found (server may have restarted). Get a new question.")
    if not q.get("tr"):
        src = {k: q[k] for k in TR_FIELDS if q.get(k) and (k != "options" or q["lang"] == "concept")}
        prompt = ("Translate the values of this JSON object into simple Turkish (short, plain sentences). Keep the "
                  "same keys and list lengths. Do NOT translate code, function names, variable names, file names, "
                  "quoted strings or examples like  input -> output ; copy them exactly. Return ONLY the JSON.\n"
                  + json.dumps(src, ensure_ascii=False))
        CHAT_AT["t"] = time.time()
        t = GEN_TASK["task"]
        if t and not t.done():
            t.cancel()
        try:
            out = await ask_model(prompt)
        except Exception as e:
            raise HTTPException(503, f"Translation failed: {e}")
        q["tr"] = {k: out[k] for k in src if k in out and type(out[k]) is type(src[k])}
    return tr_view(q)


class TrText(BaseModel):
    text: str


@app.post("/api/translate-text")
async def translate_text(t: TrText, x_pin: Optional[str] = Header(default=None)):
    """'Turkce' under a chat reply: that one reply in simple Turkish, code kept as is."""
    check_pin(x_pin)
    CHAT_AT["t"] = time.time()
    g = GEN_TASK["task"]
    if g and not g.done():
        g.cancel()
    prompt = ("Translate this text into simple Turkish (short, plain sentences). Keep code, names and examples "
              "exactly as they are. Return only the translation.\n\n" + t.text[:3000])
    try:
        async with httpx.AsyncClient(timeout=180) as cl:
            r = await cl.post(f"{OLLAMA}/api/generate", json={
                "model": MODEL, "prompt": prompt, "stream": False, "keep_alive": "60m",
                "options": {"temperature": 0.2, "num_ctx": 4096, "num_predict": 600}})
            r.raise_for_status()
            return {"text": r.json()["response"].strip()}
    except Exception as e:
        raise HTTPException(503, f"Translation failed: {e}")
    finally:
        CHAT_AT["t"] = time.time()


class Report(BaseModel):
    id: str
    note: Optional[str] = None


@app.post("/api/report")
def report(r: Report, x_pin: Optional[str] = Header(default=None)):
    """'Bu soru hatali': kept for review (the teacher reads these) and not counted as a wrong answer."""
    check_pin(x_pin)
    q = PENDING.get(r.id)
    if not q:
        raise HTTPException(404, "soru bulunamadi")
    con = db()
    con.execute("CREATE TABLE IF NOT EXISTS reports (ts REAL, qid TEXT, note TEXT, data TEXT)")
    con.execute("INSERT INTO reports VALUES (?,?,?,?)", (time.time(), q["id"], (r.note or "")[:1000], json.dumps(q)))
    con.execute("DELETE FROM attempts WHERE id = (SELECT MAX(id) FROM attempts WHERE title = ? AND ts > ?)",
                (q.get("title", ""), time.time() - 3600))
    con.commit()
    con.close()
    PENDING.pop(q["id"], None)        # reported: never comes back as a skipped question
    return {"ok": True}


@app.get("/api/stats")
def stats(x_pin: Optional[str] = Header(default=None)):
    check_pin(x_pin)
    con = db()
    rows = con.execute("SELECT ts, correct, tries, topics FROM attempts ORDER BY ts").fetchall()
    con.close()
    day = time.time() - 86400
    today = [r for r in rows if r[0] >= day]
    streak = 0
    for r in reversed(rows):
        if r[1] and r[2] == 1:
            streak += 1
        else:
            break
    weak: Dict[str, List[int]] = {}
    for r in rows[-100:]:
        for t in (r[3] or "").split(","):
            weak.setdefault(t, []).append(r[1])
    weakest = sorted(((sum(v) / len(v), t) for t, v in weak.items() if len(v) >= 2))[:5]
    return {"today": len(today), "today_correct": sum(r[1] for r in today), "streak": streak,
            "total": len(rows), "weakest": [{"topic": t, "rate": round(s * 100)} for s, t in weakest],
            "bank": bank_count()}


@app.get("/sw.js")
def service_worker():
    # served from the root so the installed app controls the whole site
    return FileResponse(os.path.join(HERE, "static", "sw.js"), media_type="application/javascript")


@app.get("/", response_class=HTMLResponse)
def page():
    return open(os.path.join(HERE, "quiz_ui.html"), encoding="utf-8").read()
