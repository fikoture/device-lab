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
- topics.json follows the lessons: taken from GitHub on start, on page open and on POST /api/sync.
- Accounts: every user has a password login and their own progress (answers, skips, stats). The question bank
  is shared: a new question stays in the system for everyone, but one user's answers never change another's.

Run on aiserver: scripts/setup-quiz.sh (systemd service, port 8091). Users:
  sudo ryanai-quiz-user add <name> [--admin] | passwd <name> | remove <name> | list
Security: this app RUNS CODE that users type. Every run happens inside a bubblewrap sandbox: no network, no view of
the app's files or database, only /usr read-only and an empty /tmp, plus CPU / memory / file-size limits. Without
the sandbox only admins can run code. Keep it LAN / Tailscale only (never port-forward 8091).
"""
import asyncio
import getpass
import hashlib
import hmac
import json
import secrets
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
import warnings
from typing import Any, Dict, List, Optional

import httpx

warnings.filterwarnings("ignore", category=DeprecationWarning)   # keep 'ryanai-quiz-status' output clean
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.environ.get("QUIZ_DATA", os.path.join(HERE, "data"))
DB_PATH = os.path.join(DATA, "quiz.db")
OLLAMA = os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434")
MODEL = os.environ.get("QUIZ_MODEL", "qwen2.5-coder:7b")
# Talking to the learner (chat, hints, examples) uses the bigger model: quality matters more than speed there.
CHAT_MODEL = os.environ.get("QUIZ_CHAT_MODEL", "qwen2.5-coder:7b")
RUN_TIMEOUT = 5
MAX_CODE = 8000
TRIES = 4
NODE = os.environ.get("QUIZ_NODE") or shutil.which("node")   # setup-quiz.sh installs Node 22 in /opt if needed
NODE = os.path.realpath(NODE) if NODE else None              # real path: the sandbox binds its folder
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
_db_ready = {"done": False}


def db() -> sqlite3.Connection:
    os.makedirs(DATA, exist_ok=True)
    con = sqlite3.connect(DB_PATH, timeout=10)
    if not _db_ready["done"]:
        con.execute("""CREATE TABLE IF NOT EXISTS attempts (
            id INTEGER PRIMARY KEY, ts REAL, qtype TEXT, lang TEXT, topics TEXT, title TEXT,
            correct INTEGER, tries INTEGER)""")
        acols = [r[1] for r in con.execute("PRAGMA table_info(attempts)").fetchall()]
        for col, kind in (("user_id", "INTEGER"), ("secs", "REAL"), ("target", "INTEGER"), ("score", "INTEGER"),
                          ("help", "INTEGER"), ("tips", "TEXT")):
            if col not in acols:
                con.execute(f"ALTER TABLE attempts ADD COLUMN {col} {kind}")
        con.execute("""CREATE TABLE IF NOT EXISTS users (id INTEGER PRIMARY KEY, name TEXT UNIQUE NOT NULL,
            pw TEXT NOT NULL, admin INTEGER DEFAULT 0, created REAL)""")
        con.execute("CREATE TABLE IF NOT EXISTS sessions (token TEXT PRIMARY KEY, user_id INTEGER, expires REAL)")
        # per-user state of a shared bank question: served/skipped (comes back at 'later'), answered, reported
        con.execute("""CREATE TABLE IF NOT EXISTS seen (user_id INTEGER, qid TEXT, state TEXT, later REAL,
            PRIMARY KEY (user_id, qid))""")
        con.execute("CREATE TABLE IF NOT EXISTS reports (ts REAL, qid TEXT, note TEXT, data TEXT)")
        # mistakes notebook: a wrong first try comes back after 1, 3 and 7 days until it is right 3 times
        con.execute("""CREATE TABLE IF NOT EXISTS mistakes (user_id INTEGER, qid TEXT, topic TEXT, title TEXT,
            stage INTEGER, due REAL, created REAL, PRIMARY KEY (user_id, qid))""")
        con.execute("""CREATE TABLE IF NOT EXISTS interviews (id INTEGER PRIMARY KEY, user_id INTEGER, ts REAL,
            score INTEGER, data TEXT)""")
        con.execute("""CREATE TABLE IF NOT EXISTS lp_answers (id INTEGER PRIMARY KEY, user_id INTEGER, ts REAL,
            prompt_id TEXT, answer TEXT, feedback TEXT, score INTEGER)""")
        rcols = [r[1] for r in con.execute("PRAGMA table_info(reports)").fetchall()]
        if "user_id" not in rcols:
            con.execute("ALTER TABLE reports ADD COLUMN user_id INTEGER")
        if "done" not in rcols:
            con.execute("ALTER TABLE reports ADD COLUMN done INTEGER DEFAULT 0")
        con.commit()
        _db_ready["done"] = True
    return con


# ------------------------------------------------------------------ accounts
SESSION_DAYS = 30
COOKIE = "quiz_session"
_fails: Dict[str, List[float]] = {}          # login failures per ip and per name (5 in 10 minutes -> wait)


def hash_pw(password: str, salt: Optional[bytes] = None) -> str:
    salt = salt or secrets.token_bytes(16)
    key = hashlib.scrypt(password.encode(), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)
    return "scrypt$" + salt.hex() + "$" + key.hex()


def check_pw(password: str, stored: str) -> bool:
    try:
        _, salt, key = stored.split("$")
        return hmac.compare_digest(hash_pw(password, bytes.fromhex(salt)), stored)
    except ValueError:
        return False


def _tok(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()     # only the hash is stored: a leaked db opens no session


def current_user(request: Request) -> Dict[str, Any]:
    token = request.cookies.get(COOKIE, "")
    if token:
        con = db()
        row = con.execute("""SELECT u.id, u.name, u.admin FROM sessions s JOIN users u ON u.id = s.user_id
                             WHERE s.token = ? AND s.expires > ?""", (_tok(token), time.time())).fetchone()
        con.close()
        if row:
            return {"id": row[0], "name": row[1], "admin": bool(row[2])}
    raise HTTPException(401, "Please log in")


def _too_many(*keys: str) -> bool:
    now = time.time()
    for k in keys:
        _fails[k] = [t for t in _fails.get(k, []) if now - t < 600]
        if len(_fails[k]) >= 5:
            return True
    return False


# ------------------------------------------------------------------ running code (sandboxed)
# Code is run by the system python (not the app's venv) and, when available, inside bubblewrap: own namespaces
# (no network, own pids), only /usr read-only + an empty /tmp + the one program file, no environment variables,
# all capabilities dropped. The app's files, its database and /etc/ryanai-quiz.env are not even visible.
PYTHON = os.path.realpath(shutil.which("python3") or sys.executable)
BWRAP = shutil.which("bwrap")


def _limits(node: bool) -> Any:
    def apply() -> None:     # runs in the child process only (Linux)
        import resource
        resource.setrlimit(resource.RLIMIT_CPU, (RUN_TIMEOUT, RUN_TIMEOUT))
        resource.setrlimit(resource.RLIMIT_FSIZE, (1024 * 1024, 1024 * 1024))     # no big files
        resource.setrlimit(resource.RLIMIT_NOFILE, (64, 64))
        if not node:   # V8 reserves a lot of virtual memory, so node gets a heap cap (--max-old-space-size) instead
            resource.setrlimit(resource.RLIMIT_AS, (512 * 1024 * 1024, 512 * 1024 * 1024))
    return apply


def _jail(cmd: List[str], workdir: str) -> List[str]:
    args = [BWRAP, "--unshare-all", "--die-with-parent", "--new-session", "--cap-drop", "ALL", "--clearenv",
            "--setenv", "PATH", "/usr/bin:/bin", "--setenv", "HOME", "/tmp", "--setenv", "NODE_NO_WARNINGS", "1",
            "--ro-bind", "/usr", "/usr", "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp"]
    for d in ("/bin", "/lib", "/lib64", "/lib32", "/sbin"):
        if os.path.islink(d):
            args += ["--symlink", os.readlink(d), d]
        elif os.path.isdir(d):
            args += ["--ro-bind", d, d]
    for f in ("/etc/ld.so.cache", "/etc/alternatives", "/etc/localtime"):
        if os.path.exists(f):
            args += ["--ro-bind", f, f]
    if NODE and not NODE.startswith("/usr/"):
        root = os.path.dirname(os.path.dirname(NODE))           # e.g. /opt/node22
        args += ["--ro-bind", root, root]
    args += ["--ro-bind", workdir, "/work", "--chdir", "/work"]
    # Inside the sandbox's own user namespace, cap processes+threads at 64 before the real program starts: a fork
    # bomb stops there (the count is per namespace, so it never touches the app's own threads).
    launcher = ("import os, resource, sys; resource.setrlimit(resource.RLIMIT_NPROC, (64, 64)); "
                "os.execv(sys.argv[1], sys.argv[1:])")
    return args + [PYTHON, "-I", "-c", launcher] + cmd


def _sandbox_works() -> bool:
    if not BWRAP or not sys.platform.startswith("linux"):
        return False
    try:
        with tempfile.TemporaryDirectory() as tmp:
            open(os.path.join(tmp, "main.py"), "w").write("import socket\ntry:\n    socket.create_connection(('1.1.1.1', 53), 2)\n    print('net')\nexcept OSError:\n    print('ok')\n")
            p = subprocess.run(_jail([PYTHON, "-I", "/work/main.py"], tmp), capture_output=True, text=True, timeout=15)
            return p.stdout.strip() == "ok"
    except Exception:
        return False


SANDBOX = _sandbox_works()


def _run(cmd: List[str], workdir: str) -> Dict[str, Any]:
    node = cmd[0] == NODE
    full = _jail(cmd, workdir) if SANDBOX else cmd
    p = subprocess.Popen(full, cwd=workdir, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         text=True, start_new_session=True,
                         env={"PATH": "/usr/bin:/bin", "NODE_NO_WARNINGS": "1", "HOME": "/tmp"},
                         preexec_fn=_limits(node) if sys.platform.startswith("linux") else None)
    try:
        out, err = p.communicate(timeout=RUN_TIMEOUT)
        return {"out": out[:200000], "err": err[-1500:], "code": p.returncode}
    except subprocess.TimeoutExpired:
        _kill_tree(p.pid)
        p.communicate()
        return {"out": "", "err": f"Timeout: the code did not finish in {RUN_TIMEOUT} seconds (endless loop?)", "code": -1}


def _kill_tree(pid: int) -> None:
    """Kill a timed-out run and everything it started. In the sandbox the first child of bwrap is pid 1 of the
    run's own pid namespace: killing it makes the kernel kill every process inside (also a fork bomb)."""
    import signal
    try:
        for task in os.listdir(f"/proc/{pid}/task"):
            for child in open(f"/proc/{pid}/task/{task}/children").read().split():
                try:
                    os.kill(int(child), signal.SIGKILL)
                except OSError:
                    pass
    except OSError:
        pass
    for sig_target in (lambda: os.killpg(pid, signal.SIGKILL), lambda: os.kill(pid, signal.SIGKILL)):
        try:
            sig_target()
        except OSError:
            pass


def run_snippet(lang: str, code: str) -> Dict[str, Any]:
    """Run a full program, return its stdout (used to verify mcq answers and to grade code)."""
    with tempfile.TemporaryDirectory() as tmp:
        os.chmod(tmp, 0o755)
        where = "/work" if SANDBOX else tmp
        if lang == "python":
            open(os.path.join(tmp, "main.py"), "w").write(code)
            return _run([PYTHON, "-I", where + "/main.py"], tmp)
        if lang == "ts" and NODE:
            open(os.path.join(tmp, "main.ts"), "w").write(code)
            return _run([NODE, "--max-old-space-size=256", "--experimental-strip-types", where + "/main.ts"], tmp)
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


TS_ASSERT = ("function assert(condition: unknown, message?: string): void {\n"
             "  if (!condition) { throw new Error('assert failed' + (message ? ': ' + message : '')); }\n}\n"
             "function assertEqual(actual: unknown, expected: unknown): void {\n"
             "  if (JSON.stringify(actual) !== JSON.stringify(expected)) {\n"
             "    throw new Error('assert failed: got ' + JSON.stringify(actual) + ', expected ' + JSON.stringify(expected));\n  }\n}\n")


def run_testwrite(impl: str, user_tests: str, lang: str = "python") -> Dict[str, Any]:
    """Run the user's test functions against one implementation. Returns {name: 'ok' | 'fail: ..' | 'error: ..'}
    or {'_error': ...} when the test file itself does not run. Python: test_* functions with assert.
    TypeScript: test* functions using assert(condition) / assertEqual(actual, expected)."""
    if lang == "ts":
        names = list(dict.fromkeys(re.findall(r"\bfunction\s+(test\w*)\s*\(", user_tests)))
        calls = "".join(
            f"try {{ {n}(); _r['{n}'] = 'ok'; }} catch (_e) {{ const _m = String((_e as any) && (_e as any).message || _e); "
            f"_r['{n}'] = _m.startsWith('assert failed') ? 'fail' + _m.slice(13) : 'error: ' + _m; }}\n" for n in names)
        prog = (impl + "\n\n" + TS_ASSERT + "\n" + user_tests + "\n\nconst _r: Record<string, string> = {};\n" + calls +
                "console.log('@@' + JSON.stringify(_r));\n")
        r = run_snippet("ts", prog)
        lines = [ln for ln in r["out"].splitlines() if ln.startswith("@@")]
        if not lines:
            return {"_error": (r["err"].strip().splitlines() or ["your test file did not run"])[-1]}
        return json.loads(lines[-1][2:])
    harness = ("\n\nimport json as _j\n_r = {}\nfor _n, _f in list(globals().items()):\n"
               "    if _n.startswith('test') and callable(_f):\n        try:\n            _f()\n            _r[_n] = 'ok'\n"
               "        except AssertionError as _e:\n            _r[_n] = 'fail' + (': ' + str(_e) if str(_e) else '')\n"
               "        except Exception as _e:\n            _r[_n] = 'error: ' + type(_e).__name__ + ': ' + str(_e)\n"
               "print('@@' + _j.dumps(_r))\n")
    r = run_snippet("python", impl + "\n\n" + user_tests + harness)
    lines = [ln for ln in r["out"].splitlines() if ln.startswith("@@")]
    if not lines:
        return {"_error": (r["err"].strip().splitlines() or ["your test file did not run"])[-1]}
    try:
        return json.loads(lines[-1][2:])
    except ValueError:
        return {"_error": "could not read the test results"}


def grade_testwrite(q: Dict[str, Any], user_tests: str) -> Dict[str, Any]:
    """A good test suite passes on the correct code and fails on every buggy version (catches every bug)."""
    lang = q.get("lang", "python")
    on_good = run_testwrite(q["solution"], user_tests, lang)
    rows: List[Dict[str, Any]] = []
    if "_error" in on_good or not on_good:
        msg = on_good.get("_error") or ("no test function found: write functions named test..." if lang == "ts"
                                        else "no test function found: write functions named test_...")
        return {"correct": False, "rows": [{"case": "your tests", "ok": False, "detail": msg}]}
    broken = {k: v for k, v in on_good.items() if v != "ok"}
    rows.append({"case": "correct code: all your tests pass", "ok": not broken,
                 "detail": "; ".join(f"{k}: {v}" for k, v in broken.items())[:300]})
    for index, mutant in enumerate(q["mutants"]):
        res = run_testwrite(mutant, user_tests, lang)
        caught = "_error" in res or any(v != "ok" for v in res.values())
        rows.append({"case": f"bug {index + 1}: your tests catch it", "ok": caught,
                     "detail": "" if caught else "all your tests still pass on this buggy version"})
    return {"correct": all(r["ok"] for r in rows), "rows": rows}


def run_sql(schema: str, query: str) -> Dict[str, Any]:
    """Run one SELECT on a fresh in-memory SQLite database built from schema (inside the sandbox)."""
    prog = ("import json, sqlite3\ncon = sqlite3.connect(':memory:')\ncon.executescript(" + json.dumps(schema) + ")\n"
            "try:\n    cur = con.execute(" + json.dumps(query) + ")\n"
            "    print('@@' + json.dumps({'cols': [d[0] for d in cur.description or []], 'rows': [list(r) for r in cur.fetchmany(200)]}))\n"
            "except Exception as error:\n    print('@@' + json.dumps({'error': type(error).__name__ + ': ' + str(error)}))\n")
    r = run_snippet("python", prog)
    lines = [ln for ln in r["out"].splitlines() if ln.startswith("@@")]
    if not lines:
        return {"error": (r["err"].strip().splitlines() or ["did not run"])[-1]}
    return json.loads(lines[-1][2:])


def grade_sql(q: Dict[str, Any], query: str) -> Dict[str, Any]:
    want = run_sql(q["schema"], q["solution"])
    got = run_sql(q["schema"], query)
    if "error" in got:
        return {"correct": False, "expected": want, "got": got}
    ordered = "order by" in q["solution"].lower()
    a, b = want.get("rows", []), got.get("rows", [])
    same_rows = a == b if ordered else sorted(map(json.dumps, a)) == sorted(map(json.dumps, b))
    return {"correct": same_rows, "expected": want, "got": got, "ordered": ordered}


def same(a: Any, b: Any) -> bool:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool):
        return abs(a - b) < 1e-9
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(same(x, y) for x, y in zip(a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(same(a[k], b[k]) for k in a)
    return a == b


# ------------------------------------------------------------------ generating questions
def history(uid: Optional[int] = None) -> List[tuple]:
    try:
        con = db()
        rows = con.execute("SELECT topics, correct, tries, qtype FROM attempts WHERE user_id IS ? "
                           "ORDER BY ts DESC LIMIT 200", (uid,)).fetchall()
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


def pick_topics(lang: str, focus: Optional[str], uid: Optional[int] = None) -> List[Dict[str, Any]]:
    topics = get_topics()
    pool = [t for t in topics if t["lang"] == lang] or topics
    rows = history(uid)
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


# Concept questions cannot be checked by running code, so the model gets a sheet of correct facts to build on, and
# every concept question must pass a blind check (below) before it is kept.
CONCEPT_FACTS = (
    "FACTS YOU MUST FOLLOW (Playwright, TypeScript):\n"
    "- getByRole takes a role and an options object: page.getByRole('button', { name: 'Login' }). Add exact: true for an "
    "exact name match. Writing getByRole('button', 'Login') is wrong.\n"
    "- Locators are lazy: creating one never fails. A strict mode violation error happens only when you act on it "
    "(click, fill) or assert on it and it matches more than one element. Use first(), last(), nth() or a better locator.\n"
    "- nth() is zero-based: nth(0) is the first element, nth(2) the third.\n"
    "- Web-first assertions must be awaited and retry until the timeout (default 5 seconds): "
    "await expect(locator).toBeVisible(); await expect(page).toHaveTitle(/Shop/); await expect(page).toHaveURL(/devices/); "
    "await expect(locator).toHaveText('Saved'); toContainText checks part of the text.\n"
    "- expect(locator) with no matcher checks nothing, so the test passes anyway.\n"
    "- A missing await before an action or an assertion makes the next line run too early: a flaky or falsely passing test.\n"
    "- getByText matches part of the text and ignores case by default; { exact: true } makes it exact.\n"
    "- getByTestId uses the data-testid attribute by default. getByLabel finds an input by its label text. "
    "getByPlaceholder by its placeholder.\n"
    "- locator.fill('text') types into an input; locator.press('Enter') presses a key; locator.click() clicks.\n"
    "- page.waitForTimeout() is a fixed sleep: avoid it in tests, use web-first assertions instead.\n"
    "- With baseURL in playwright.config.ts, page.goto('/devices') opens baseURL + '/devices'. Run tests: npx playwright test.\n"
    "- Test types: smoke = quick check that the build basically works; sanity = narrow check of one change or fix; "
    "regression = re-running existing tests after a change.\n"
    "- Boundary values for 'below 20': 19, 20, 21.\n"
    "- Git: git add, then git commit, then git push. git status does not contact GitHub; git fetch does.\n")
SQL_TOPIC = {"id": "D00", "name": "SQL basics: SELECT, WHERE, ORDER BY, COUNT, GROUP BY, JOIN (preview, not taught yet)",
             "lang": "sql", "status": "goruldu", "limit": ""}
TEST_TOPIC = {"id": "C00", "name": "writing tests: test_ functions with assert (preview, not taught yet)",
              "lang": "python", "status": "goruldu", "limit": ""}


def prompt_for(qtype: str, lang: str, topics: List[Dict[str, Any]], qlang: str) -> str:
    tl = "\n".join(f"- {t['id']}: {t['name']}" + (f" ({t.get('limit')})" if t.get("limit") else "") for t in topics)
    words = "simple Turkish (short sentences)" if qlang == "tr" else "simple English (short sentences)"
    ctx = ("Context must be real SDET work: test logs, Jenkins build results, device battery or online status, "
           "proof-of-play logs from digital signage screens, API status codes. No fruit, no toy examples.")
    if qtype == "query":
        return (f"You write practice questions for a QA engineer preparing for SDET interviews.\n{ctx}\n"
                "Write ONE beginner SQL exercise for SQLite.\n"
                'JSON keys: "title", "task" (one line: what the query must return, in ' + words + '), '
                '"rules" (1-3 short lines), "schema" (CREATE TABLE statements plus 5-10 INSERT rows, real QA data like '
                'test_runs, devices, builds), "solution" (one SELECT statement; add ORDER BY only if the task asks '
                'for an order), "explanation" (2 sentences in ' + words + '). Use full table names, no one-letter '
                'aliases. Return ONLY one JSON object.')
    if qtype == "testwrite":
        return (f"You write practice questions for a QA engineer preparing for SDET interviews.\n{ctx}\n"
                f"Topics to use in the function under test:\n{tl}\n{NOT_TAUGHT}\n"
                f"Write ONE test-writing exercise: a small {'TypeScript (typed parameters and return type)' if lang == 'ts' else 'Python'} function (5-10 lines) that the learner must TEST.\n"
                'JSON keys: "title", "task" (what the function does, one line, in ' + words + '), '
                '"rules" (2-4 short lines with tiny examples like  input -> output), "function_name", '
                '"solution" (the correct function), '
                '"mutants" (exactly 3 buggy copies of the function, each with ONE realistic bug such as an off-by-one, '
                'a wrong comparison, a missing strip or lower, a wrong empty-input result), '
                '"tests" (4-6 items {"args": [...], "expected": ...} that the correct function passes; together they '
                'must catch every mutant), "explanation" (which bug each mutant has, in ' + words + ').\n'
                "Return ONLY one JSON object.")
    if qtype == "mcq":
        kind = "Python" if lang == "python" else ("TypeScript" if lang == "ts" else "a QA/test automation concept")
        body = (f"Write ONE multiple choice question about {kind}.\n"
                + ("It shows a SHORT program (3-8 lines) that prints exactly one line; the question is 'what does it print?'. "
                   "The program must be complete and runnable as is. Options are possible outputs; exactly one is right; "
                   "the wrong ones are common beginner mistakes.\n" if lang in ("python", "ts") else
                   "It asks about a concept (Playwright locator/assertion, Git, test types, test design). "
                   "Set code to an empty string unless a short code sample helps. The right option must be clearly "
                   "and only right according to the facts below; wrong options must be clearly wrong.\n" + CONCEPT_FACTS)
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


async def ask_model(prompt: str, temperature: float = 0.8, model: Optional[str] = None) -> Dict[str, Any]:
    async with httpx.AsyncClient(timeout=httpx.Timeout(120, connect=10)) as c:
        r = await c.post(f"{OLLAMA}/api/generate", json={
            "model": model or MODEL, "prompt": prompt, "format": "json", "stream": False,
            "keep_alive": "3m" if (model and model != MODEL) else "60m", "options": {"temperature": temperature, "num_ctx": 3072, "num_predict": 900}})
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
    if qtype == "query":
        for k in ("task", "schema", "solution"):
            if not q.get(k):
                return f"{k} eksik"
        if not str(q["solution"]).strip().lower().startswith(("select", "with")):
            return "cozum SELECT degil"
        res = run_sql(q["schema"], q["solution"])
        if "error" in res or not res.get("rows"):
            return f"SQL cozumu calismadi ya da bos: {res.get('error', 'no rows')}"
        return None
    if qtype == "testwrite":
        for k in ("task", "function_name", "solution", "mutants", "tests"):
            if not q.get(k):
                return f"{k} eksik"
        if not (isinstance(q["mutants"], list) and len(q["mutants"]) >= 2):
            return "hatali surum eksik"
        for code in [q["solution"]] + list(q["mutants"]):
            bad = untaught(lang, str(code)) or one_letter_name(lang, str(code))
            if bad:
                return f"kod kurala uymuyor: {bad}"
        if any(not r["ok"] for r in run_tests(lang, q["solution"], q["function_name"], q["tests"])):
            return "dogru kod kendi testini gecmedi"
        for mutant in q["mutants"]:
            if all(r["ok"] for r in run_tests(lang, mutant, q["function_name"], q["tests"])):
                return "bir hatali surum testlerden kacti (hata yok ya da testler yetersiz)"
        return None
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


async def make_question(qtype: str, lang: str, focus: Optional[str], qlang: str,
                        uid: Optional[int] = None) -> Dict[str, Any]:
    if qtype == "query" or lang == "sql":
        qtype, lang = "query", "sql"
    if qtype == "testwrite" and (lang not in ("python", "ts") or (lang == "ts" and not NODE)):
        lang = "python"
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
        if lang == "sql":
            topics = [SQL_TOPIC]
        elif qtype == "testwrite":
            topics = pick_topics(lang, focus, uid)[:2] + [dict(TEST_TOPIC, lang=lang)]
        else:
            topics = pick_topics(lang, focus, uid)
        if auto_type and lang != "concept":
            rate = topic_rate(topics[0]["id"], history(uid))
            if rate is None or topics[0]["status"] == "goruldu":
                qtype = random.choices(["mcq", "fill", "scratch"], weights=[30, 45, 25])[0]
            elif rate < 0.6:
                qtype = random.choices(["mcq", "fill"], weights=[40, 60])[0]
            else:
                qtype = random.choices(["mcq", "fill", "scratch"], weights=[15, 25, 60])[0]
        try:
            q = await ask_model(prompt_for(qtype, lang, topics, qlang))
        except Exception as e:  # model down, bad JSON
            last = f"model hatasi: {type(e).__name__} {e}".strip()
            if isinstance(e, httpx.TimeoutException):
                break                      # the model is not answering: do not wait 3 more minutes per try
            continue
        why = await asyncio.to_thread(validate, q, qtype, lang)
        if why is None and lang == "concept":
            why = await blind_check(q)
        if why is None:
            q.update({"id": uuid.uuid4().hex, "qtype": qtype, "lang": lang,
                      "topics": [t["id"] for t in topics], "tries": 0, "checked": True})
            return q
        last = why
    raise HTTPException(503, f"The model could not make a valid question ({last}). Try again.")


# Recommended finish time per question type (seconds). The page shows a countdown; the first answer is scored like
# the lessons: 60 right, 20 speed, 20 no help (speed and no-help points only for a right answer).
TARGET_SECS = {"mcq": 90, "fill": 300, "scratch": 600, "testwrite": 600, "query": 300}


def score_answer(correct: bool, secs: float, target: int, helped: bool) -> Dict[str, Any]:
    right = 60 if correct else 0
    if not correct:
        speed = 0
    elif secs <= target:
        speed = 20
    else:                                  # late: points shrink, half the points at double the time, 0 at triple
        speed = max(0, round(20 * (1 - (secs - target) / (2 * target))))
    alone = 20 if (correct and not helped) else 0
    return {"total": right + speed + alone, "right": right, "speed": speed, "alone": alone,
            "secs": round(secs), "target": target, "in_time": secs <= target, "helped": helped}


async def blind_check(q: Dict[str, Any]) -> Optional[str]:
    """A concept question is kept only if the model, answering it fresh (without the marked answer, with the facts
    sheet, temperature 0, options in a new order), picks the same option."""
    order = list(range(len(q["options"])))
    random.shuffle(order)
    shown = [q["options"][i] for i in order]
    prompt = (CONCEPT_FACTS + "\nAnswer this multiple choice question for a QA engineer. Think about each option "
              "against the facts. Return JSON {\"answer\": <the exact text of the one correct option>}.\n"
              f"Question: {q.get('question', '')}\n" + (f"Code:\n{q['code']}\n" if q.get("code") else "") +
              "\n".join(f"- {o}" for o in shown))
    try:
        got = str((await ask_model(prompt, temperature=0.0)).get("answer", ""))
    except Exception as e:
        return f"kontrol yapilamadi: {e}"
    if norm(got) != norm(q["options"][q["answer_index"]]):
        return "kontrol: model cevabi isaretli secenekle uyusmadi (soru belirsiz ya da yanlis)"
    return None


def public(q: Dict[str, Any]) -> Dict[str, Any]:
    """What the browser may see: never the solution or the answer."""
    keep = ["id", "qtype", "lang", "topics", "title", "question", "code", "options", "task", "rules",
            "function_name"]
    p = {k: q[k] for k in keep if k in q}
    p["target"] = TARGET_SECS.get(q["qtype"], 300)
    if q["qtype"] == "query":
        p["schema"] = q["schema"]
        p["starter"] = "SELECT "
        return p
    if q["qtype"] == "testwrite":
        fn = q["function_name"]
        if q["lang"] == "ts":
            p["starter"] = (f"// assert(condition) and assertEqual(actual, expected) are ready to use\n"
                            f"function testNormalCase(): void {{\n  assertEqual({fn}(...), ...);\n}}\n\n"
                            f"function testEmptyInput(): void {{\n  assertEqual({fn}(...), ...);\n}}\n")
        else:
            p["starter"] = (f"def test_normal_case():\n    assert {fn}(...) == ...\n\n\n"
                            f"def test_empty_input():\n    assert {fn}(...) == ...\n")
        p["examples"] = q["tests"][:2]
        p["bugs"] = len(q["mutants"])
        return p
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


def bank_where(n: NewQ, uid: int) -> tuple:
    """Questions this user may get now: not answered or reported by them, and not a skip still waiting."""
    cond = ["qlang = ?", "id NOT IN (SELECT qid FROM seen WHERE user_id = ? AND (state != 'skipped' OR later > ?))"]
    args: List[Any] = [n.qlang, uid, time.time()]
    if not NODE:
        cond.append("NOT (lang = 'ts' AND qtype != 'mcq')")   # no TS runner: never serve a TS question it cannot check
    if n.qtype in ("mcq", "fill", "scratch", "testwrite", "query"):
        cond.append("qtype = ?"); args.append(n.qtype)
    elif n.lang != "sql":
        cond.append("qtype NOT IN ('testwrite', 'query')")   # previews come only when picked on purpose
    if n.lang in ("python", "ts", "concept", "sql"):
        cond.append("lang = ?"); args.append(n.lang)
    if n.focus:
        cond.append("focus = ?"); args.append(n.focus)
    return " AND ".join(cond), args


SKIP_WAIT = 30 * 60   # a skipped (or left open) question comes back after 30 minutes; it is never thrown away


def mark(uid: int, qid: str, state: str, later: float = 0.0) -> None:
    con = db()
    con.execute("INSERT OR REPLACE INTO seen (user_id, qid, state, later) VALUES (?,?,?,?)", (uid, qid, state, later))
    con.commit()
    con.close()


def bank_count(uid: int, n: Optional[NewQ] = None) -> int:
    """Ready questions for this user: for one setting, or (n=None) for any setting."""
    con = bank_db()
    w, a = bank_where(n or NewQ(qtype="any", lang="any"), uid)
    c = con.execute(f"SELECT COUNT(*) FROM bank WHERE {w}", a).fetchone()[0]
    con.close()
    return c


def bank_take(n: NewQ, uid: int) -> Optional[Dict[str, Any]]:
    """Take one ready question for this user. Smart mode prefers their new, due or weak topics. It is marked as
    'skipped until SKIP_WAIT' right away: if they leave it unanswered it simply comes back later."""
    w, a = bank_where(n, uid)
    con = bank_db()
    rows = con.execute(f"SELECT id, focus, data FROM bank WHERE {w} ORDER BY RANDOM() LIMIT 200", a).fetchall()
    con.close()
    if not rows:
        return None
    topics = {t["id"]: t for t in get_topics()}
    hist = history(uid)
    rows = [r for r in rows if r[1] in topics] or rows
    boost = BOOST.get(uid, {})
    def score_row(row: tuple) -> float:
        base = weight(topics[row[1]], hist) if row[1] in topics else 0.1
        return base * (6 if boost.get(row[1], 0) > 0 else 1)     # a topic just given up on comes back soon
    pick = random.choices(rows, weights=[score_row(r) for r in rows])[0]
    if boost.get(pick[1], 0) > 0:
        boost[pick[1]] -= 1
    mark(uid, pick[0], "skipped", time.time() + SKIP_WAIT)
    return json.loads(pick[2])


BOOST: Dict[int, Dict[str, int]] = {}
TOPIC_COOLDOWN: Dict[str, float] = {}   # topic -> time it may be tried again after failing 2 times in a row
TOPIC_FAILS: Dict[str, int] = {}   # user -> {topic: how many more similar questions to bring soon}
MISTAKE_DAYS = [1, 3, 7]    # a wrong question comes back after 1, then 3, then 7 days; 3 right in a row = learned


def mistake_take(n: NewQ, uid: int) -> Optional[Dict[str, Any]]:
    """A question this user got wrong earlier and is due again (filtered by the chosen type / language)."""
    con = bank_db()
    rows = con.execute("""SELECT m.qid, b.data, b.qtype, b.lang FROM mistakes m JOIN bank b ON b.id = m.qid
                          WHERE m.user_id = ? AND m.due <= ? ORDER BY m.due LIMIT 50""", (uid, time.time())).fetchall()
    con.close()
    for qid, data, qtype, lang in rows:
        if n.qtype in ("mcq", "fill", "scratch", "testwrite", "query") and qtype != n.qtype:
            continue
        if n.lang in ("python", "ts", "concept", "sql") and lang != n.lang:
            continue
        if n.focus and json.loads(data)["topics"][0] != n.focus:
            continue
        if qtype in ("testwrite", "query") and n.qtype not in ("testwrite", "query"):
            continue
        q = json.loads(data)
        q["review"] = True               # shown as "Review of a past mistake"
        return q
    return None


def mistake_update(uid: int, q: Dict[str, Any], correct: bool) -> Optional[str]:
    """Called after the first try of a question. Wrong: into the notebook (due tomorrow). A review answered right:
    next step (3 days, 7 days, then learned). A review answered wrong: back to tomorrow."""
    con = db()
    row = con.execute("SELECT stage FROM mistakes WHERE user_id = ? AND qid = ?", (uid, q["id"])).fetchone()
    note = None
    if not correct:
        con.execute("INSERT OR REPLACE INTO mistakes (user_id, qid, topic, title, stage, due, created) "
                    "VALUES (?,?,?,?,0,?,?)", (uid, q["id"], q["topics"][0], q.get("title", ""),
                                               time.time() + MISTAKE_DAYS[0] * 86400, time.time()))
        note = "Added to your mistakes. It comes back tomorrow."
    elif row:
        stage = row[0] + 1
        if stage >= len(MISTAKE_DAYS):
            con.execute("DELETE FROM mistakes WHERE user_id = ? AND qid = ?", (uid, q["id"]))
            note = "Learned: right 3 times in a row, removed from your mistakes."
        else:
            con.execute("UPDATE mistakes SET stage = ?, due = ? WHERE user_id = ? AND qid = ?",
                        (stage, time.time() + MISTAKE_DAYS[stage] * 86400, uid, q["id"]))
            note = f"Right again. Next review in {MISTAKE_DAYS[stage]} days."
    con.commit()
    con.close()
    return note


def active_users() -> List[int]:
    """Users who used the app in the last 14 days (the bank is kept full for them)."""
    con = db()
    rows = con.execute("SELECT DISTINCT user_id FROM sessions WHERE expires > ?",
                       (time.time() + (SESSION_DAYS - 14) * 86400,)).fetchall()
    con.close()
    return [r[0] for r in rows] or [0]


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
    """A topic with fewer ready questions than its goal (PER_NEW for new topics, PER_TOPIC otherwise) for any
    active user, new topics first. This is how a topic added after a lesson gets its own questions."""
    con = bank_db()
    have: Dict[str, int] = {}
    for uid in active_users():
        w, a = bank_where(NewQ(), uid)
        mine = dict(con.execute(f"SELECT focus, COUNT(*) FROM bank WHERE {w} GROUP BY focus", a).fetchall())
        for t in get_topics():
            have[t["id"]] = min(have.get(t["id"], 10 ** 9), mine.get(t["id"], 0))
    con.close()
    goal = lambda t: PER_NEW if t["status"] == "goruldu" else PER_TOPIC   # noqa: E731
    now = time.time()
    thin = [t for t in get_topics() if have.get(t["id"], 0) < goal(t) and (t["lang"] != "ts" or NODE)
            and TOPIC_COOLDOWN.get(t["id"], 0) <= now]          # a topic that just failed waits; others go first
    if not thin:
        return None
    thin.sort(key=lambda t: (t["id"] not in _sync["newest"], t["status"] != "goruldu", have.get(t["id"], 0)))
    t = thin[0]
    return NewQ(qlang="en", lang=t["lang"] if t["lang"] in ("python", "ts", "concept") else "auto", focus=t["id"])


STATUS_FILE = os.path.join(DATA, "status.json")
_status: Dict[str, Any] = {"made": 0, "failed": 0, "started": time.time()}


def status(state: str, **extra: Any) -> None:
    """What the background worker is doing now: written to status.json (read by 'ryanai-quiz-status') and, when
    it changes, printed to the service log ('journalctl -u ryanai-quiz -f')."""
    changed = state != _status.get("state") or "line" in extra
    _status.update(extra, state=state, at=time.strftime("%Y-%m-%d %H:%M:%S"))
    line = _status.pop("line", None)
    if changed:
        print(f"[worker] {line or state}", flush=True)
    try:
        tmp = STATUS_FILE + ".tmp"
        json.dump(_status, open(tmp, "w"))
        os.replace(tmp, STATUS_FILE)
    except OSError:
        pass


async def check_gpu() -> None:
    """Warn when the model runs on the CPU (on this laptop: the GPU in the keyboard base was lost). Ten times slower,
    and long questions time out. Fix on the server: sudo reboot, then nvidia-smi should list the GTX 1060."""
    try:
        async with httpx.AsyncClient(timeout=5) as cl:
            models = (await cl.get(f"{OLLAMA}/api/ps")).json().get("models", [])
        mine = [m for m in models if m.get("name", "").startswith(MODEL.split(":")[0])]
        if mine and all(not m.get("size_vram") for m in mine):
            if not _status.get("gpu_warned"):
                print("[worker] WARNING: the model is running on the CPU, not the GPU (nvidia-smi: is the GTX 1060 there?). "
                      "Fix: sudo reboot", flush=True)
            _status["gpu_warned"] = True
            _status["gpu"] = "MISSING: model runs on CPU (slow). Fix: sudo reboot, then check nvidia-smi"
        else:
            _status["gpu_warned"] = False
            _status["gpu"] = "ok"
    except Exception:
        pass


async def bank_worker() -> None:
    """While plugged in, keep the bank full: first any setting you asked for that has nothing ready, then smart
    (Akilli) questions up to BANK_TARGET. One question at a time, short pause between them so the GPU cools."""
    while True:
        if on_battery():
            status("paused: on battery (plug in the charger to make questions)")
            await asyncio.sleep(60)
            continue
        if time.time() - CHAT_AT["t"] < 120:
            _status["chat_unloaded"] = False
            status("paused: someone is chatting or translating (the model answers them first)")
            await asyncio.sleep(5)            # you are chatting: the model answers you first
            continue
        urgent = [n for (uid, n) in list(WANTED.values()) if bank_count(uid, n) < 3]
        total = bank_size()
        thin = thin_topic() if total < BANK_MAX else None
        if urgent:
            n = urgent[0]
        elif thin:
            n = thin
        elif total < BANK_MAX and min(bank_count(uid) for uid in active_users()) < BANK_TARGET:
            n = NewQ(qlang="en")
        else:
            status(f"idle: bank is full ({total} questions); waits until questions are used or new topics come",
                   bank=total)
            _kick.clear()
            try:
                await asyncio.wait_for(_kick.wait(), timeout=600)
            except asyncio.TimeoutError:
                pass
            continue
        if CHAT_MODEL != MODEL and not _status.get("chat_unloaded"):
            # the 6 GB card cannot hold both models: free the chat model so question making runs on the GPU
            try:
                async with httpx.AsyncClient(timeout=20) as cl:
                    await cl.post(f"{OLLAMA}/api/generate", json={"model": CHAT_MODEL, "keep_alive": 0})
            except Exception:
                pass
            _status["chat_unloaded"] = True
        why = "a setting someone picked" if urgent else ("topic " + (n.focus or "") + " needs more" if thin else "filling the bank")
        status(f"making a question: {n.focus or 'any topic'} ({why})", bank=total, topic=n.focus)
        started = time.time()
        try:
            GEN_TASK["task"] = asyncio.create_task(make_question(n.qtype, n.lang, n.focus, n.qlang))
            q = await GEN_TASK["task"]
            bank_add(q, n.qlang)
            _status["made"] += 1
            status("made", line=f"made {q['qtype']} {q['lang']} {q['topics'][0]} in {time.time() - started:.0f}s "
                                f"(bank {total + 1})", bank=total + 1, last_made=q.get("title", ""))
            await check_gpu()
        except asyncio.CancelledError:
            pass                              # stopped because you started chatting
        except Exception as e:
            _status["failed"] += 1
            detail = str(getattr(e, "detail", "") or e)
            status("failed", line=f"could not make a valid question for {n.focus or 'any topic'}: {detail[:160]}")
            if n.focus:
                TOPIC_FAILS[n.focus] = TOPIC_FAILS.get(n.focus, 0) + 1
                if TOPIC_FAILS[n.focus] >= 2:          # stop hammering one hard topic: try others, come back later
                    TOPIC_COOLDOWN[n.focus] = time.time() + 30 * 60
                    TOPIC_FAILS[n.focus] = 0
            if "Timeout" in detail or "ConnectError" in detail:
                status("waiting: the model (Ollama) is not answering; check: ollama ps / sudo systemctl restart ollama")
                await asyncio.sleep(120)
            await asyncio.sleep(10)
        else:
            if n.focus:
                TOPIC_FAILS[n.focus] = 0
        finally:
            GEN_TASK["task"] = None
        await asyncio.sleep(3)


def bank_size() -> int:
    con = bank_db()
    c = con.execute("SELECT COUNT(*) FROM bank").fetchone()[0]
    con.close()
    return c


WANTED: Dict[str, tuple] = {}     # (user id, setting) someone asked for -> make sure the bank has some


def want(n: NewQ, uid: int) -> None:
    if n.qtype in ("mcq", "fill", "scratch", "testwrite", "query") or n.lang in ("python", "ts", "concept", "sql") or n.focus:
        WANTED[f"{uid}|{key(n)}"] = (uid, n)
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
    con.execute("DELETE FROM bank WHERE qlang != 'en'")     # old Turkish questions: the page is English now
    for qid, lang, data in con.execute("SELECT id, lang, data FROM bank").fetchall():
        q = json.loads(data)                 # questions made before the no-one-letter-names rule: throw away
        if one_letter_name(lang, (q.get("code") or "") + "\n" + (q.get("solution") or "")):
            con.execute("DELETE FROM bank WHERE id = ?", (qid,))
        elif lang == "concept" and not qid.startswith("seed") and not q.get("checked"):
            con.execute("DELETE FROM bank WHERE id = ?", (qid,))     # concept made before the blind check
    con.commit()
    added = con.total_changes - before
    con.close()
    return added


@app.middleware("http")
async def same_origin(request: Request, call_next):
    """A page on another site cannot make the browser send requests here with your login cookie."""
    if request.method == "POST" and request.url.path != "/api/sync":
        origin = request.headers.get("origin")
        hosts = {request.headers.get("host", ""), request.headers.get("x-forwarded-host", "")}
        local_proxy = request.headers.get("host", "").split(":")[0] in ("127.0.0.1", "localhost")   # tailscale serve
        if origin and origin.split("://", 1)[-1] not in hosts and not local_proxy:
            return Response("cross-site request blocked", status_code=403)
    return await call_next(request)


def backup_now() -> Optional[str]:
    """One copy of the database per day in DATA/backups (last 14 kept). Safe while the app runs (SQLite backup)."""
    folder = os.path.join(DATA, "backups")
    os.makedirs(folder, exist_ok=True)
    dest = os.path.join(folder, time.strftime("quiz-%Y-%m-%d.db"))
    if os.path.exists(dest):
        return None
    src = sqlite3.connect(DB_PATH, timeout=30)
    out = sqlite3.connect(dest)
    src.backup(out)
    out.close()
    src.close()
    for old in sorted(f for f in os.listdir(folder) if f.startswith("quiz-"))[:-14]:
        os.remove(os.path.join(folder, old))
    return dest


async def backup_loop() -> None:
    while True:
        try:
            made = await asyncio.to_thread(backup_now)
            if made:
                print(f"[backup] {made}", flush=True)
        except Exception as e:
            print(f"[backup] failed: {e}", flush=True)
        await asyncio.sleep(3600)


@app.on_event("startup")
async def start_bank() -> None:
    bank_db().close()
    load_seed()
    asyncio.create_task(backup_loop())
    asyncio.create_task(sync_topics())
    asyncio.create_task(bank_worker())


@app.post("/api/sync")
async def sync_now():
    """Called by the teacher after a lesson push (from the Mac on the same network). It only fetches the public
    topics.json from GitHub, so it needs no login; at most once every 20 seconds."""
    return await sync_topics(min_gap=20)


class Login(BaseModel):
    name: str
    password: str


@app.post("/api/login")
def login(body: Login, request: Request, response: Response):
    ip = request.client.host if request.client else "?"
    name = body.name.strip().lower()[:40]
    if _too_many("ip:" + ip, "name:" + name):
        raise HTTPException(429, "Too many wrong tries. Wait 10 minutes.")
    con = db()
    row = con.execute("SELECT id, pw FROM users WHERE name = ?", (name,)).fetchone()
    ok = bool(row) and check_pw(body.password, row[1])
    if not row:
        check_pw(body.password, hash_pw("x"))         # same time whether or not the name exists
    if not ok:
        con.close()
        _fails.setdefault("ip:" + ip, []).append(time.time())
        _fails.setdefault("name:" + name, []).append(time.time())
        raise HTTPException(401, "Wrong name or password")
    token = secrets.token_urlsafe(32)
    con.execute("DELETE FROM sessions WHERE expires < ?", (time.time(),))
    con.execute("INSERT INTO sessions VALUES (?,?,?)", (_tok(token), row[0], time.time() + SESSION_DAYS * 86400))
    con.commit()
    con.close()
    https = request.headers.get("x-forwarded-proto") == "https" or request.url.scheme == "https"
    response.set_cookie(COOKIE, token, max_age=SESSION_DAYS * 86400, httponly=True, samesite="lax", secure=https)
    return {"ok": True}


@app.post("/api/logout")
def logout(request: Request, response: Response):
    con = db()
    con.execute("DELETE FROM sessions WHERE token = ?", (_tok(request.cookies.get(COOKIE, "")),))
    con.commit()
    con.close()
    response.delete_cookie(COOKIE)
    return {"ok": True}


@app.get("/api/me")
def me(user: Dict[str, Any] = Depends(current_user)):
    return {"name": user["name"], "admin": user["admin"], "can_run_code": SANDBOX or user["admin"]}


def pkey(user: Dict[str, Any], qid: str) -> str:
    return f"{user['id']}:{qid}"      # every user has their own copy of a question on screen (own tries)


def pending(user: Dict[str, Any], qid: str) -> Dict[str, Any]:
    q = PENDING.get(pkey(user, qid))
    if not q:
        raise HTTPException(404, "question not found (the server may have restarted). Get a new question.")
    return q


@app.get("/api/topics")
async def topics(user: Dict[str, Any] = Depends(current_user)):
    await sync_topics(min_gap=300)        # page opened: take the newest list (at most every 5 minutes)
    return {"topics": get_topics(), "model": MODEL, "ts_runner": bool(NODE)}


@app.post("/api/question")
async def new_question(n: NewQ, user: Dict[str, Any] = Depends(current_user)):
    if n.qtype not in ("auto", "random", "mcq", "fill", "scratch", "testwrite", "query") or \
            n.lang not in ("auto", "mixed", "python", "ts", "concept", "sql"):
        raise HTTPException(400, "unknown setting")
    if n.lang == "sql" or n.qtype == "query":
        n.qtype, n.lang = "query", "sql"
    if n.qtype == "testwrite" and (n.lang not in ("python", "ts") or (n.lang == "ts" and not NODE)):
        n.lang = "python"
    if not (SANDBOX or user["admin"]):   # no sandbox on this server: guests get questions that run no code
        n.qtype, n.lang = "mcq", n.lang if n.lang in ("python", "ts", "concept") else "concept"
    n.qlang = "en"
    want(n, user["id"])
    q = await asyncio.to_thread(mistake_take, n, user["id"])          # a mistake due for review comes first
    if not q:
        q = await asyncio.to_thread(bank_take, n, user["id"])
    if not q:
        q = await make_question(n.qtype, n.lang, n.focus, n.qlang, user["id"])
        bank_add(q, n.qlang)                  # a new question stays in the system for everyone
        mark(user["id"], q["id"], "skipped", time.time() + SKIP_WAIT)
    _kick.set()                               # the bank refills while you solve this one
    PENDING[pkey(user, q["id"])] = dict(q, tries=0, served_at=time.time(), help=False)
    while len(PENDING) > 500:
        PENDING.pop(next(iter(PENDING)))
    return public(q)


@app.post("/api/warm")
async def warm(n: NewQ, user: Dict[str, Any] = Depends(current_user)):
    """Called when the page opens or settings change: start filling that pool before the first click."""
    n.qlang = "en"
    want(n, user["id"])
    return {"ready": bank_count(user["id"], n)}


@app.post("/api/answer")
async def answer(a: Answer, user: Dict[str, Any] = Depends(current_user)):
    q = pending(user, a.id)
    if q["qtype"] != "mcq" and not (SANDBOX or user["admin"]):
        raise HTTPException(403, "Running code is turned off on this server.")
    if q["qtype"] != "mcq" and "___" in (a.code or ""):
        return {"correct": False, "results": [], "message": "There is still a ___ left. Fill in the blanks."}
    q["tries"] += 1
    if q["qtype"] == "mcq":
        if a.choice is None:
            raise HTTPException(400, "secim yok")
        correct = a.choice == q["answer_index"]
        out = {"correct": correct, "answer_index": q["answer_index"], "explanation": q.get("explanation", ""),
               "answer_text": q["options"][q["answer_index"]]}
    elif q["qtype"] == "testwrite":
        graded = await asyncio.to_thread(grade_testwrite, q, (a.code or "")[:MAX_CODE])
        correct = graded["correct"]
        out = {"correct": correct, "rows": graded["rows"], "explanation": q.get("explanation", "")}
        if not correct:
            out["solution"] = "# The correct function:\n" + q["solution"] + "\n\n# The buggy versions your tests had to catch:\n" + \
                "\n\n".join(q["mutants"])
    elif q["qtype"] == "query":
        graded = await asyncio.to_thread(grade_sql, q, (a.code or "")[:MAX_CODE])
        correct = graded["correct"]
        out = {"correct": correct, "sql": graded, "explanation": q.get("explanation", "")}
        if not correct:
            out["solution"] = q["solution"]
    else:
        code = (a.code or "")[:MAX_CODE]
        results = await asyncio.to_thread(run_tests, q["lang"], code, q["function_name"], q["tests"])
        correct = all(r["ok"] for r in results)
        out = {"correct": correct, "results": results, "explanation": q.get("explanation", "")}
        if not correct:
            out["solution"] = q["solution"]      # wrong: show the working solution and why, right away
    if q["tries"] == 1:                        # score the FIRST attempt (honest stats); time is measured on the server
        target = TARGET_SECS.get(q["qtype"], 300)
        sc = score_answer(correct, time.time() - q.get("served_at", time.time()), target, bool(q.get("help")))
        sc["tips"] = q.get("tips", [])
        out["score"] = sc
        con = db()
        con.execute("INSERT INTO attempts (ts, qtype, lang, topics, title, correct, tries, user_id, secs, target, score, "
                    "help, tips) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (time.time(), q["qtype"], q["lang"], ",".join(q["topics"]), q.get("title", ""), 1 if correct else 0,
                     q["tries"], user["id"], sc["secs"], target, sc["total"], 1 if sc["helped"] else 0,
                     ",".join(q.get("tips", []))))
        con.commit()
        con.close()
        mark(user["id"], q["id"], "answered")
        out["mistake"] = mistake_update(user["id"], q, correct)
    return out


@app.post("/api/reveal")
def reveal(a: Answer, user: Dict[str, Any] = Depends(current_user)):
    q = pending(user, a.id)
    if q["qtype"] == "mcq" or q["tries"] < 1:
        raise HTTPException(400, "cozum bir denemeden sonra acilir")
    return {"solution": q["solution"]}


def add_tip(q: Dict[str, Any], kind: str) -> None:
    q.setdefault("tips", [])
    if kind not in q["tips"]:
        q["tips"].append(kind)


EXAMPLE_PROMPT = (
    "You teach a QA engineer preparing for SDET interviews. Write ONE worked example that teaches the SAME pattern "
    "and tools as the question below, but with DIFFERENT data and a different task, so it does not give away the "
    "answer. Real SDET context (logs, test results, devices). {rules}\n"
    'JSON keys: "title", "code" (a complete runnable {lang} program, 4-12 lines, that prints its result; for a '
    'concept question a short code sample or empty string), "steps" (3-6 short strings: how the code works, step by '
    'step, in simple English), "key_rule" (one sentence: the rule to remember).\nQUESTION:\n{question}\n'
    "Return ONLY one JSON object.")


async def make_example(q: Dict[str, Any]) -> Dict[str, Any]:
    """A solved example of the same pattern, checked by running it (Python / TS): the output shown is the real one."""
    lang = "python" if q["lang"] in ("python", "sql") and q["qtype"] != "query" else q["lang"]
    if q["qtype"] == "query":
        lang = "sql"
    text = "\n".join(str(q.get(k) or "") for k in ("title", "question", "task", "code")) + \
        ("\nRules: " + " / ".join(q.get("rules") or []) if q.get("rules") else "")
    rules = NOT_TAUGHT if lang in ("python", "ts") else (CONCEPT_FACTS if lang == "concept" else "Use SQLite SELECT.")
    lname = {"python": "Python", "ts": "TypeScript", "concept": "TypeScript (Playwright)", "sql": "SQL"}[lang]
    last = ""
    for _ in range(3):
        try:
            ex = await ask_model(EXAMPLE_PROMPT.format(rules=rules, lang=lname, question=text[:2500]), temperature=0.5,
                                 model=CHAT_MODEL)
        except Exception as e:
            last = str(e)
            continue
        code = str(ex.get("code") or "")
        steps = [str(x) for x in (ex.get("steps") or []) if str(x).strip()][:6]
        if not steps:
            last = "no steps"
            continue
        if lang in ("python", "ts"):
            bad = untaught(lang, code) or one_letter_name(lang, code)
            if bad:
                last = f"rule: {bad}"
                continue
            run = await asyncio.to_thread(run_snippet, lang, code)
            if run["code"] != 0 or not run["out"].strip():
                last = "example did not run"
                continue
            ex["output"] = run["out"].strip()[:1500]
        return {"title": str(ex.get("title") or "Example"), "code": code, "steps": steps,
                "key_rule": str(ex.get("key_rule") or ""), "output": ex.get("output", ""), "lang": lang}
    raise HTTPException(503, f"Could not make a checked example right now ({last}). Try again.")


@app.post("/api/example")
async def example(a: Answer, user: Dict[str, Any] = Depends(current_user)):
    """Tip 1: a worked example of the same pattern (different data). Counts as a tip (no 'no help' points)."""
    q = pending(user, a.id)
    if q["tries"] == 0:
        q["help"] = True
        add_tip(q, "example")
    if not q.get("example"):
        CHAT_AT["t"] = time.time()
        g = GEN_TASK["task"]
        if g and not g.done():
            g.cancel()
        try:
            q["example"] = await make_example(q)
        finally:
            CHAT_AT["t"] = time.time()
        con = bank_db()                     # keep it with the shared question, so others get it at once
        row = con.execute("SELECT data FROM bank WHERE id = ?", (q["id"],)).fetchone()
        if row:
            data = json.loads(row[0])
            data["example"] = q["example"]
            con.execute("UPDATE bank SET data = ? WHERE id = ?", (json.dumps(data), q["id"]))
            con.commit()
        con.close()
    return dict(q["example"], tips=q.get("tips", []))


def _fmt(value: Any, lang: str) -> str:
    if lang == "python":
        return repr(value) if not isinstance(value, list) else "[" + ", ".join(_fmt(x, lang) for x in value) + "]"
    return json.dumps(value)


def _call(q: Dict[str, Any], test: Dict[str, Any]) -> str:
    return f"{q['function_name']}({', '.join(_fmt(a, q['lang']) for a in test['args'])})"


@app.post("/api/hint")
async def hint(a: Answer, user: Dict[str, Any] = Depends(current_user)):
    """Tip 2: one concrete, checked hint. For code questions it comes from really running things (never a guess):
    which input your code gets wrong, or which input catches a hidden bug. Each call gives the next hint."""
    q = pending(user, a.id)
    if q["tries"] == 0:
        q["help"] = True
        add_tip(q, "hint")
    level = q.get("hint_level", 0)
    q["hint_level"] = level + 1
    code = (a.code or "")[:MAX_CODE]
    text = ""
    if q["qtype"] == "testwrite":
        # tests from the question that catch a hidden bug: tell one input + its right result per hint
        catching = []
        for test in q["tests"]:
            caught = [index for index, mutant in enumerate(q["mutants"])
                      if not run_tests(q["lang"], mutant, q["function_name"], [test])[0]["ok"]]
            if caught:
                catching.append(test)
        if level == 0:
            text = ("Recipe: one test for a normal case, one for an empty input, one for the tricky case in the rules. "
                    "Each assert compares the function's result with the right result.")
        elif catching:
            test = catching[(level - 1) % len(catching)]
            text = (f"Write a test for this input: {_call(q, test)} should return {_fmt(test['expected'], q['lang'])}. "
                    f"A hidden buggy version gets this one wrong.")
    elif q["qtype"] in ("fill", "scratch"):
        if code.strip() and "___" not in code:
            results = await asyncio.to_thread(run_tests, q["lang"], code, q["function_name"], q["tests"])
            wrong = [(t, r) for t, r in zip(q["tests"], results) if not r["ok"]]
            if wrong:
                test, res = wrong[0]
                got = res["error"] or _fmt(res["got"], q["lang"])
                text = (f"Your code gives {got} for {_call(q, test)}, but the right result is "
                        f"{_fmt(test['expected'], q['lang'])}. Trace this input line by line.")
            else:
                text = "Your code already passes every test. Press Check."
        else:
            test = q["tests"][min(level, len(q["tests"]) - 1)]
            text = (f"Start from this case: {_call(q, test)} should return {_fmt(test['expected'], q['lang'])}. "
                    "Write the steps for this one input first, then turn them into code.")
    elif q["qtype"] == "query":
        if code.strip():
            graded = await asyncio.to_thread(grade_sql, q, code)
            if "error" in graded["got"]:
                text = f"Your query does not run: {graded['got']['error']}. Check the spelling of tables and columns."
            elif graded["correct"]:
                text = "Your query already returns the right rows. Press Check."
            else:
                want, got = graded["expected"], graded["got"]
                text = (f"Your query returns {len(got.get('rows', []))} rows with columns {got.get('cols')}; the right "
                        f"answer has {len(want.get('rows', []))} rows with columns {want.get('cols')}.")
        else:
            text = "Recipe: 1) which table (FROM), 2) which rows (WHERE), 3) which columns (SELECT), 4) GROUP BY or ORDER BY only if asked."
    if not text:      # multiple choice and concept questions: the bigger model, told not to give the answer away
        prompt = (CONCEPT_FACTS + "\nGive ONE short hint (1-2 simple English sentences) for this question. Do NOT say which "
                  "option is right and do not repeat the right answer. For code, tell the learner what to trace. "
                  f"Hint number {level + 1}: each next hint can be a bit more direct.\n"
                  f"Question: {q.get('question', '')}\n" + (f"Code:\n{q['code']}\n" if q.get("code") else "") +
                  "Options: " + " | ".join(q.get("options", [])) + f"\nThe right answer (secret): {q['options'][q['answer_index']]}\n"
                  f"Why (secret): {q.get('explanation', '')}\n" 'Return JSON {"hint": "..."}.')
        CHAT_AT["t"] = time.time()
        g = GEN_TASK["task"]
        if g and not g.done():
            g.cancel()
        try:
            text = str((await ask_model(prompt, temperature=0.3, model=CHAT_MODEL)).get("hint", "")).strip()
        except Exception:
            text = ""
        finally:
            CHAT_AT["t"] = time.time()
        secret = norm(q["options"][q["answer_index"]])
        if not text or (len(secret) > 3 and secret in norm(text)):
            text = "Trace the code line by line and write down each variable's value after every line." if q.get("code") \
                else "Read each option and ask: is this always true? Cross out the ones that are wrong in at least one case."
    return {"hint": text, "tips": q.get("tips", [])}


@app.post("/api/giveup")
def give_up(a: Answer, user: Dict[str, Any] = Depends(current_user)):
    """Tip 3: show the answer. It counts as a wrong answer (score 0), goes to the mistakes notebook, and a similar
    question on the same topic comes back soon."""
    q = pending(user, a.id)
    if q["tries"] == 0:
        q["tries"] = 1
        add_tip(q, "answer")
        target = TARGET_SECS.get(q["qtype"], 300)
        secs = time.time() - q.get("served_at", time.time())
        con = db()
        con.execute("INSERT INTO attempts (ts, qtype, lang, topics, title, correct, tries, user_id, secs, target, score, "
                    "help, tips) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (time.time(), q["qtype"], q["lang"], ",".join(q["topics"]), q.get("title", ""), 0, 1, user["id"],
                     round(secs), target, 0, 1, ",".join(q["tips"])))
        con.commit()
        con.close()
        mark(user["id"], q["id"], "answered")
        mistake_update(user["id"], q, False)
        topic = q["topics"][0]
        BOOST.setdefault(user["id"], {})[topic] = 2      # the next questions lean to this topic (2 similar ones)
    out: Dict[str, Any] = {"explanation": q.get("explanation", ""), "tips": q.get("tips", []),
                           "note": "Counted as not solved. It is in your mistakes, and similar questions on this topic come soon."}
    if q["qtype"] == "mcq":
        out.update(answer_index=q["answer_index"], answer_text=q["options"][q["answer_index"]])
    elif q["qtype"] == "testwrite":
        out["solution"] = "# The correct function:\n" + q["solution"] + "\n\n# The buggy versions your tests had to catch:\n" + "\n\n".join(q["mutants"])
    else:
        out["solution"] = q["solution"]
    return out


class Chat(BaseModel):
    id: str
    messages: List[Dict[str, str]]     # [{"role": "user"|"assistant", "content": "..."}]
    code: Optional[str] = None         # what you have written so far (coding questions)
    reply_lang: Optional[str] = None   # "tr" when the Turkish view is on: answer in Turkish


CHAT_RULES = (
    "You help NAME, a QA engineer preparing for SDET interviews. He is solving the practice question below and "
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
    "(set, sorted, dict comprehension, filter, reduce, ternary).\n"
    "- NAME sees ONLY: the title, the task, the rules, the examples and (for multiple choice) the code and options. "
    "NAME CANNOT see the correct solution, the hidden tests or the hidden buggy versions: never tell NAME to look at, "
    "open or run them. Talk about what NAME can see.\n")


def chat_context(q: Dict[str, Any], code: Optional[str], name: str) -> str:
    lang = {"python": "Python", "ts": "TypeScript", "concept": "Concept", "sql": "SQL"}.get(q["lang"], q["lang"])
    parts = [f"QUESTION ({lang}, type: {q['qtype']}, topics: {', '.join(q['topics'])}): {q.get('title', '')}"]
    if q["qtype"] == "mcq":
        parts.append("Question: " + q.get("question", ""))
        if q.get("code"):
            parts.append("Code:\n" + q["code"])
        parts.append("Options: " + " | ".join(q["options"]))
        parts.append("Correct answer: " + q["options"][q["answer_index"]])
    elif q["qtype"] == "query":
        parts.append("Task: " + q.get("task", ""))
        parts.append("Database:\n" + q["schema"][:2000])
        parts.append("Correct query:\n" + q["solution"])
        if code:
            parts.append(f"{name}'s query so far:\n" + code[:MAX_CODE])
    elif q["qtype"] == "testwrite":
        parts.append("Task: write test_ functions with assert that pass on the correct function and fail on each "
                     "buggy version. Function: " + q.get("task", ""))
        parts.append("Correct function:\n" + q["solution"])
        parts.append("Buggy versions:\n" + "\n\n".join(q["mutants"]))
        if code:
            parts.append(f"{name}'s tests so far:\n" + code[:MAX_CODE])
    else:
        parts.append("Task: " + q.get("task", ""))
        parts.append("Rules: " + " / ".join(q.get("rules") or []))
        parts.append("Tests: " + json.dumps(q["tests"], ensure_ascii=False)[:1500])
        parts.append("Correct solution:\n" + q["solution"])
        if code:
            parts.append(f"{name}'s code so far:\n" + code[:MAX_CODE])
    if q.get("explanation"):
        parts.append("Explanation: " + q["explanation"])
    parts.append(f"Has {name} answered: " + ("yes" if q["tries"] > 0 else "no, not yet"))
    return "\n".join(parts)


@app.post("/api/chat")
async def chat(c: Chat, user: Dict[str, Any] = Depends(current_user)):
    q = pending(user, c.id)
    if q["tries"] == 0:
        q["help"] = True              # asked before answering: no "no help" points for this one
        add_tip(q, "hint")
    CHAT_AT["t"] = time.time()
    t = GEN_TASK["task"]
    if t and not t.done():
        t.cancel()                            # free the GPU for your answer
    name = user["name"].capitalize()
    rules = CHAT_RULES.replace("NAME", name) + ("- Always reply in simple Turkish.\n" if c.reply_lang == "tr" else "")
    msgs = [{"role": "system", "content": rules + "\n" + chat_context(q, c.code, name)}]
    for m in c.messages[-10:]:
        if m.get("role") in ("user", "assistant") and isinstance(m.get("content"), str):
            msgs.append({"role": m["role"], "content": m["content"][:2000]})
    try:
        async with httpx.AsyncClient(timeout=180) as cl:
            r = await cl.post(f"{OLLAMA}/api/chat", json={
                "model": CHAT_MODEL, "messages": msgs, "stream": False, "keep_alive": "3m",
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
async def translate(a: Answer, user: Dict[str, Any] = Depends(current_user)):
    """'Turkce' button: the question's texts in simple Turkish. Code, outputs and test values are never changed.
    Seed questions carry their Turkish original; model-made ones are translated once and kept."""
    q = pending(user, a.id)
    if q["tries"] == 0:
        q["help"] = True
        add_tip(q, "translation")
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
async def translate_text(t: TrText, user: Dict[str, Any] = Depends(current_user)):
    """'Turkce' under a chat reply: that one reply in simple Turkish, code kept as is."""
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
def report(r: Report, user: Dict[str, Any] = Depends(current_user)):
    """'Report question': kept for review (the teacher reads these), not counted as a wrong answer, and this user
    does not get it again. Other users are not affected."""
    q = pending(user, r.id)
    con = db()
    con.execute("INSERT INTO reports (ts, qid, note, data, user_id) VALUES (?,?,?,?,?)",
                (time.time(), q["id"], (r.note or "")[:1000], json.dumps(q), user["id"]))
    con.execute("DELETE FROM attempts WHERE id = (SELECT MAX(id) FROM attempts WHERE user_id = ? AND title = ? "
                "AND ts > ?)", (user["id"], q.get("title", ""), time.time() - 3600))
    con.commit()
    con.close()
    mark(user["id"], q["id"], "reported")
    PENDING.pop(pkey(user, q["id"]), None)
    return {"ok": True}


# ------------------------------------------------------------------ mistakes, review, interview, LP, admin
@app.get("/api/mistakes")
def mistakes(user: Dict[str, Any] = Depends(current_user)):
    con = db()
    rows = con.execute("SELECT qid, topic, title, stage, due FROM mistakes WHERE user_id = ? ORDER BY due",
                       (user["id"],)).fetchall()
    con.close()
    now = time.time()
    return {"due": sum(1 for r in rows if r[4] <= now),
            "items": [{"topic": r[1], "title": r[2], "step": f"{r[3]}/{len(MISTAKE_DAYS)}",
                       "due_in_days": max(0, round((r[4] - now) / 86400, 1))} for r in rows]}


def topic_report(uid: int, days: Optional[int] = None) -> Dict[str, Any]:
    """Per-topic numbers for one user: first-try right rate, how many, open mistakes, last practice."""
    con = db()
    since = time.time() - days * 86400 if days else 0
    rows = con.execute("SELECT ts, topics, correct, tries, score, secs, target, qtype FROM attempts "
                       "WHERE user_id = ? AND ts >= ?", (uid, since)).fetchall()
    open_m = dict(con.execute("SELECT topic, COUNT(*) FROM mistakes WHERE user_id = ? GROUP BY topic",
                              (uid,)).fetchall())
    con.close()
    names = {t["id"]: t["name"] for t in get_topics()}
    names.update({SQL_TOPIC["id"]: SQL_TOPIC["name"], TEST_TOPIC["id"]: TEST_TOPIC["name"]})
    per: Dict[str, Dict[str, Any]] = {}
    timed: Dict[str, List[tuple]] = {}
    for ts, topics, correct, tries, score, secs, target, qtype in rows:
        tid = (topics or "").split(",")[0]
        item = per.setdefault(tid, {"topic": tid, "name": names.get(tid, tid), "n": 0, "right": 0, "last": 0,
                                    "scores": [], "in_time": 0, "timed": 0})
        item["n"] += 1
        item["right"] += 1 if (correct and tries == 1) else 0
        item["last"] = max(item["last"], ts)
        if score is not None:
            item["scores"].append(score)
            item["timed"] += 1
            item["in_time"] += 1 if (secs or 0) <= (target or 0) else 0
            timed.setdefault(qtype, []).append((secs or 0, target or 0, score))
    out = []
    for tid, item in per.items():
        item["rate"] = round(100 * item["right"] / item["n"])
        scores = item.pop("scores")
        item["avg_score"] = round(sum(scores) / len(scores)) if scores else None
        item["in_time_rate"] = round(100 * item["in_time"] / item["timed"]) if item["timed"] else None
        item["open_mistakes"] = open_m.get(tid, 0)
        item["days_ago"] = round((time.time() - item["last"]) / 86400, 1)
        out.append(item)
    out.sort(key=lambda x: (x["rate"], -x["n"]))
    practiced = {x["topic"] for x in out}
    untouched = [{"topic": t["id"], "name": t["name"]} for t in get_topics() if t["id"] not in practiced]
    by_type = [{"type": qtype, "n": len(v), "avg_secs": round(sum(x[0] for x in v) / len(v)), "target": v[0][1],
                "in_time_rate": round(100 * sum(1 for x in v if x[0] <= x[1]) / len(v)),
                "avg_score": round(sum(x[2] for x in v) / len(v))} for qtype, v in timed.items()]
    all_scores = [x[2] for v in timed.values() for x in v]
    return {"topics": out, "untouched": untouched, "total": len(rows), "by_type": by_type,
            "avg_score": round(sum(all_scores) / len(all_scores)) if all_scores else None,
            "weak": [x for x in out if x["n"] >= 3 and x["rate"] < 60],
            "strong": [x for x in out if x["n"] >= 4 and x["rate"] >= 80],
            "open_mistakes": sum(open_m.values())}


def _private_client(request: Request) -> bool:
    """True only for a direct connection from the home network (not through tailscale serve, which arrives
    from 127.0.0.1): the lesson summary is readable from the Mac at home, never from shared users."""
    import ipaddress
    try:
        ip = ipaddress.ip_address(request.client.host if request.client else "")
    except ValueError:
        return False
    return ip.is_private and not ip.is_loopback


@app.get("/api/lesson-summary")
def lesson_summary(request: Request, user: str = "ryan", days: int = 14):
    """For the teacher at lesson start (from the Mac, home network only): weak topics and open mistakes, so the
    warm-up can practise what the app shows is weak."""
    if not _private_client(request):
        raise HTTPException(403, "home network only")
    con = db()
    row = con.execute("SELECT id FROM users WHERE name = ?", (user.lower(),)).fetchone()
    con.close()
    if not row:
        raise HTTPException(404, "no such user")
    rep = topic_report(row[0], days=max(1, min(days, 90)))
    rep["mistakes_due"] = mistakes_for(row[0])
    return rep


def mistakes_for(uid: int) -> List[Dict[str, Any]]:
    con = db()
    rows = con.execute("SELECT topic, title, stage FROM mistakes WHERE user_id = ? AND due <= ?",
                       (uid, time.time())).fetchall()
    con.close()
    return [{"topic": r[0], "title": r[1], "step": r[2]} for r in rows]


def tip_counts(uid: int) -> Dict[str, int]:
    """How often each tip was used (example / hint / translation / answer = given up)."""
    con = db()
    rows = con.execute("SELECT tips FROM attempts WHERE user_id = ? AND tips IS NOT NULL AND tips != ''", (uid,)).fetchall()
    con.close()
    out: Dict[str, int] = {}
    for (tips,) in rows:
        for kind in tips.split(","):
            out[kind] = out.get(kind, 0) + 1
    return out


_review_cache: Dict[int, tuple] = {}


@app.post("/api/review")
async def review(user: Dict[str, Any] = Depends(current_user)):
    """'My review': what to study, what looks weak, what is strong. Numbers are computed; the model only words
    them (and if the model is busy or down, a plain version is shown)."""
    cached = _review_cache.get(user["id"])
    if cached and time.time() - cached[0] < 600:
        return cached[1]
    all_time = await asyncio.to_thread(topic_report, user["id"])
    week = await asyncio.to_thread(topic_report, user["id"], 7)
    line = lambda x: f"{x['topic']} ({x['name']}): {x['rate']}% right first try, {x['n']} questions"   # noqa: E731
    facts = {
        "questions_all_time": all_time["total"], "questions_last_7_days": week["total"],
        "average_score_out_of_100": all_time["avg_score"],
        "tips": tip_counts(user["id"]),
        "time_by_question_type": [f"{x['type']}: average {x['avg_secs']}s vs recommended {x['target']}s, in time {x['in_time_rate']}%"
                                  for x in all_time["by_type"]],
        "weak": [line(x) for x in all_time["weak"]][:6], "strong": [line(x) for x in all_time["strong"]][:6],
        "open_mistakes": all_time["open_mistakes"],
        "topics_with_mistakes": [f"{x['topic']} ({x['open_mistakes']})" for x in all_time["topics"] if x["open_mistakes"]][:6],
        "not_practised_yet": [f"{x['topic']} ({x['name']})" for x in all_time["untouched"]][:8],
        "not_practised_this_week": [x["topic"] for x in all_time["topics"] if x["days_ago"] > 7][:8],
    }
    plain = (f"Questions: {facts['questions_all_time']} in total, {facts['questions_last_7_days']} this week. "
             f"Average score: {facts['average_score_out_of_100'] if facts['average_score_out_of_100'] is not None else '-'}/100.\n"
             f"Study these first: {', '.join(facts['weak']) or 'no weak topic yet (answer more questions)'}.\n"
             f"Open mistakes: {facts['open_mistakes']} {('in ' + ', '.join(facts['topics_with_mistakes'])) if facts['topics_with_mistakes'] else ''}.\n"
             f"Strong: {', '.join(facts['strong']) or 'not enough answers yet'}.\n"
             f"Not practised yet: {', '.join(facts['not_practised_yet']) or 'none'}.")
    text = plain
    if facts["questions_all_time"] >= 5:
        prompt = ("You are a friendly SDET interview coach. Using ONLY these facts, write a short personal review in "
                  "simple English with 3 parts and these headings: 'Study next', 'Looks weak', 'Going well'. Under "
                  "each, 1-3 short bullet points that name the topics and say one concrete thing to practise. "
                  "Do not invent numbers or topics. Plain text, no markdown symbols except '- ' bullets.\nFACTS: "
                  + json.dumps(facts, ensure_ascii=False))
        CHAT_AT["t"] = time.time()
        g = GEN_TASK["task"]
        if g and not g.done():
            g.cancel()
        try:
            async with httpx.AsyncClient(timeout=120) as cl:
                r = await cl.post(f"{OLLAMA}/api/generate", json={
                    "model": MODEL, "prompt": prompt, "stream": False, "keep_alive": "60m",
                    "options": {"temperature": 0.3, "num_ctx": 4096, "num_predict": 500}})
                r.raise_for_status()
                worded = r.json()["response"].strip()
                if worded:
                    text = worded + "\n\n" + "Numbers: " + plain.split("\n")[0]
        except Exception:
            pass
        finally:
            CHAT_AT["t"] = time.time()
    out = {"text": text, "facts": facts, "tips": facts["tips"], "topics": all_time["topics"][:30], "by_type": all_time["by_type"],
           "avg_score": all_time["avg_score"]}
    _review_cache[user["id"]] = (time.time(), out)
    return out


class InterviewResult(BaseModel):
    score: int
    items: List[Dict[str, Any]]


@app.post("/api/interview")
def save_interview(body: InterviewResult, user: Dict[str, Any] = Depends(current_user)):
    con = db()
    con.execute("INSERT INTO interviews (user_id, ts, score, data) VALUES (?,?,?,?)",
                (user["id"], time.time(), max(0, min(100, body.score)), json.dumps(body.items[:20])[:20000]))
    con.commit()
    rows = con.execute("SELECT ts, score FROM interviews WHERE user_id = ? ORDER BY ts DESC LIMIT 10",
                       (user["id"],)).fetchall()
    con.close()
    return {"history": [{"date": time.strftime("%Y-%m-%d %H:%M", time.localtime(r[0])), "score": r[1]} for r in rows]}


@app.get("/api/interview")
def interview_history(user: Dict[str, Any] = Depends(current_user)):
    con = db()
    rows = con.execute("SELECT ts, score FROM interviews WHERE user_id = ? ORDER BY ts DESC LIMIT 10",
                       (user["id"],)).fetchall()
    con.close()
    return {"history": [{"date": time.strftime("%Y-%m-%d %H:%M", time.localtime(r[0])), "score": r[1]} for r in rows]}


LP_PROMPTS = [
    ("customer", "Customer Obsession", "Tell me about a time you went out of your way for a customer or user."),
    ("ownership", "Ownership", "Tell me about a time you took on something outside your job because it mattered."),
    ("invent", "Invent and Simplify", "Tell me about a time you made a test process simpler or faster."),
    ("right", "Are Right, A Lot", "Tell me about a time you made a decision with incomplete data."),
    ("learn", "Learn and Be Curious", "Tell me about a time you learned a new tool or skill quickly to finish a task."),
    ("hire", "Hire and Develop the Best", "Tell me about a time you helped a teammate get better at testing."),
    ("standards", "Insist on the Highest Standards", "Tell me about a time you refused to sign off on a release."),
    ("big", "Think Big", "Tell me about a time you proposed a bigger improvement than what was asked."),
    ("action", "Bias for Action", "Tell me about a time you acted quickly to stop a problem from growing."),
    ("frugality", "Frugality", "Tell me about a time you got a lot done with very few resources."),
    ("trust", "Earn Trust", "Tell me about a time you made a mistake. What did you do?"),
    ("dive", "Dive Deep", "Tell me about a hard bug you tracked down. How did you find the root cause?"),
    ("backbone", "Have Backbone; Disagree and Commit", "Tell me about a time you disagreed with a developer or manager."),
    ("deliver", "Deliver Results", "Tell me about a time you delivered under a tight deadline."),
    ("employer", "Strive to be Earth's Best Employer", "Tell me about a time you made your team's work easier or safer."),
    ("scale", "Success and Scale Bring Broad Responsibility", "Tell me about a time you thought about how your work affects people outside your team."),
]


@app.get("/api/lp/prompts")
def lp_prompts(user: Dict[str, Any] = Depends(current_user)):
    con = db()
    best = dict(con.execute("SELECT prompt_id, MAX(score) FROM lp_answers WHERE user_id = ? GROUP BY prompt_id",
                            (user["id"],)).fetchall())
    con.close()
    return {"prompts": [{"id": pid, "principle": lp, "question": text, "best": best.get(pid)}
                        for pid, lp, text in LP_PROMPTS]}


class LPAnswer(BaseModel):
    prompt_id: str
    answer: str


@app.post("/api/lp/feedback")
async def lp_feedback(body: LPAnswer, user: Dict[str, Any] = Depends(current_user)):
    item = next((p for p in LP_PROMPTS if p[0] == body.prompt_id), None)
    if not item:
        raise HTTPException(404, "unknown question")
    answer = body.answer.strip()[:4000]
    if len(answer.split()) < 25:
        raise HTTPException(400, "Write a longer answer (at least 25 words): situation, task, action, result.")
    prompt = ("You are an Amazon bar-raiser coaching a QA/SDET candidate. Judge this behavioral answer for the "
              f"Leadership Principle '{item[1]}'. Question: {item[2]}\nANSWER:\n{answer}\n"
              'Return JSON with keys: "score" (1-10), "star" ({"situation": true/false, "task": true/false, '
              '"action": true/false, "result": true/false}), "strengths" (2-3 short strings), "improve" (2-4 short, '
              'concrete strings: what to add or cut), "english" (up to 3 corrected sentences from the answer, as '
              '"original -> better"), "better_opening" (one strong first sentence). Use simple English. Count-based '
              "facts are better than percentages.")
    CHAT_AT["t"] = time.time()
    g = GEN_TASK["task"]
    if g and not g.done():
        g.cancel()
    try:
        fb = await ask_model(prompt)
        score = int(fb.get("score", 0))
    except Exception as e:
        raise HTTPException(503, f"The model could not give feedback: {e}")
    finally:
        CHAT_AT["t"] = time.time()
    con = db()
    con.execute("INSERT INTO lp_answers (user_id, ts, prompt_id, answer, feedback, score) VALUES (?,?,?,?,?,?)",
                (user["id"], time.time(), item[0], answer, json.dumps(fb)[:8000], max(0, min(10, score))))
    con.commit()
    con.close()
    return fb


def require_admin(user: Dict[str, Any] = Depends(current_user)) -> Dict[str, Any]:
    if not user["admin"]:
        raise HTTPException(403, "admins only")
    return user


@app.get("/api/admin/overview")
def admin_overview(user: Dict[str, Any] = Depends(require_admin)):
    con = db()
    week = time.time() - 7 * 86400
    users = []
    for uid, name, admin in con.execute("SELECT id, name, admin FROM users ORDER BY id").fetchall():
        last, total, n7, r7 = con.execute(
            "SELECT MAX(ts), COUNT(*), SUM(ts >= ?), SUM(CASE WHEN ts >= ? AND correct = 1 AND tries = 1 THEN 1 ELSE 0 END) "
            "FROM attempts WHERE user_id = ?", (week, week, uid)).fetchone()
        open_m = con.execute("SELECT COUNT(*) FROM mistakes WHERE user_id = ?", (uid,)).fetchone()[0]
        users.append({"name": name, "admin": bool(admin), "total": total or 0, "week": n7 or 0,
                      "week_rate": round(100 * (r7 or 0) / n7) if n7 else None, "open_mistakes": open_m,
                      "last": time.strftime("%Y-%m-%d %H:%M", time.localtime(last)) if last else "never"})
    reports = []
    for rid, ts, qid, note, data, uid in con.execute(
            "SELECT rowid, ts, qid, note, data, user_id FROM reports WHERE done = 0 ORDER BY ts DESC LIMIT 50").fetchall():
        q = json.loads(data)
        who = con.execute("SELECT name FROM users WHERE id = ?", (uid,)).fetchone()
        reports.append({"id": rid, "date": time.strftime("%Y-%m-%d %H:%M", time.localtime(ts)), "user": who[0] if who else "?",
                        "title": q.get("title", ""), "type": f"{q.get('qtype')} {q.get('lang')}", "note": note,
                        "question": q.get("question") or q.get("task", ""), "code": q.get("code") or q.get("solution", "")})
    con.close()
    return {"users": users, "reports": reports, "bank": bank_size(), "sandbox": SANDBOX}


@app.post("/api/admin/report/{rid}/{action}")
def admin_report(rid: int, action: str, user: Dict[str, Any] = Depends(require_admin)):
    if action not in ("remove", "dismiss"):
        raise HTTPException(400, "remove or dismiss")
    con = db()
    row = con.execute("SELECT qid FROM reports WHERE rowid = ?", (rid,)).fetchone()
    if not row:
        con.close()
        raise HTTPException(404, "no such report")
    if action == "remove":            # the question leaves the shared bank for everyone
        con.execute("DELETE FROM bank WHERE id = ?", (row[0],))
        con.execute("DELETE FROM mistakes WHERE qid = ?", (row[0],))
    con.execute("UPDATE reports SET done = 1 WHERE qid = ?", (row[0],))
    con.commit()
    con.close()
    return {"ok": True}


@app.get("/api/stats")
def stats(user: Dict[str, Any] = Depends(current_user)):
    con = db()
    rows = con.execute("SELECT ts, correct, tries, topics FROM attempts WHERE user_id = ? ORDER BY ts",
                       (user["id"],)).fetchall()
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
            "bank": bank_count(user["id"]), "mistakes_due": len(mistakes_for(user["id"]))}


@app.get("/sw.js")
def service_worker():
    # served from the root so the installed app controls the whole site
    return FileResponse(os.path.join(HERE, "static", "sw.js"), media_type="application/javascript")


@app.get("/", response_class=HTMLResponse)
def page():
    return open(os.path.join(HERE, "quiz_ui.html"), encoding="utf-8").read()


# ------------------------------------------------------------------ status (command line, on the server)
def _print_status() -> int:
    """ryanai-quiz-status: what the background worker is doing, and how full the bank is per topic."""
    try:
        st = json.load(open(STATUS_FILE))
    except (OSError, ValueError):
        st = {}
    print(f"Now ({st.get('at', '?')}): {st.get('state', 'unknown (service not started yet?)')}")
    print(f"Made since start: {st.get('made', 0)}   failed checks: {st.get('failed', 0)}   last: {st.get('last_made', '-')}")
    if st.get("gpu"):
        print(f"GPU: {st['gpu']}")
    con = bank_db()
    total = con.execute("SELECT COUNT(*) FROM bank").fetchone()[0]
    by_topic = dict(con.execute("SELECT focus, COUNT(*) FROM bank GROUP BY focus").fetchall())
    con.close()
    print(f"Bank: {total} questions (shared by all users)")
    short, missing = [], 0
    for t in get_topics():
        goal = PER_NEW if t["status"] == "goruldu" else PER_TOPIC
        if by_topic.get(t["id"], 0) < goal:
            short.append(f"{t['id']} {by_topic.get(t['id'], 0)}/{goal}")
            missing += goal - by_topic.get(t["id"], 0)
    print("Topics still filling: " + (", ".join(short) if short else "none, all topics have their goal"))
    hours = (time.time() - st.get("started", time.time())) / 3600
    if missing and st.get("made") and hours > 0.05:
        rate = st["made"] / hours
        print(f"Still to make: {missing} questions. Speed now: {rate:.0f} per hour, so about {missing / rate:.1f} more hours "
              "(only while plugged in; chatting pauses it).")
    elif missing:
        print(f"Still to make: {missing} questions (speed shows after the first questions are made).")
    print("Live log: sudo journalctl -u ryanai-quiz -f")
    return 0


# ------------------------------------------------------------------ user admin (command line, on the server)
def _cli(argv: List[str]) -> int:
    """python quiz_app.py user add <name> [--admin] | passwd <name> | remove <name> | list
    Passwords are typed (not shown) and stored only as scrypt hashes."""
    if argv[:1] == ["status"]:
        return _print_status()
    if len(argv) < 2 or argv[0] != "user" or argv[1] not in ("add", "passwd", "remove", "list"):
        print(_cli.__doc__)
        return 2
    con = db()
    if argv[1] == "list":
        for row in con.execute("SELECT name, admin, created FROM users ORDER BY id"):
            print(f"{row[0]:20} {'admin' if row[1] else 'user ':5}  since {time.strftime('%Y-%m-%d', time.localtime(row[2] or 0))}")
        return 0
    if len(argv) < 3 or not re.fullmatch(r"[a-z0-9._-]{2,40}", argv[2].lower()):
        print("Name: 2-40 characters, letters / numbers / . _ -")
        return 2
    name = argv[2].lower()
    exists = con.execute("SELECT id FROM users WHERE name = ?", (name,)).fetchone()
    if argv[1] == "remove":
        if not exists:
            print("No such user.")
            return 1
        con.execute("DELETE FROM sessions WHERE user_id = ?", (exists[0],))
        con.execute("DELETE FROM users WHERE id = ?", (exists[0],))
        con.commit()
        print(f"Removed {name} (their answers stay in the database, they can no longer log in).")
        return 0
    if argv[1] == "add" and exists:
        print("That name already exists. Use: passwd")
        return 1
    if argv[1] == "passwd" and not exists:
        print("No such user.")
        return 1
    pw = getpass.getpass(f"New password for {name} (at least 8 characters, not shown while typing): ")
    if len(pw) < 8:
        print(f"Too short: {len(pw)} characters. Use at least 8. Nothing was saved.")
        return 1
    if pw != getpass.getpass("Type the same password again: "):
        print("The two passwords are different. Nothing was saved.")
        return 1
    if argv[1] == "passwd":
        con.execute("UPDATE users SET pw = ? WHERE id = ?", (hash_pw(pw), exists[0]))
        con.execute("DELETE FROM sessions WHERE user_id = ?", (exists[0],))     # log out everywhere
        con.commit()
        print("Password changed.")
        return 0
    first = con.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0
    cur = con.execute("INSERT INTO users (name, pw, admin, created) VALUES (?,?,?,?)",
                      (name, hash_pw(pw), 1 if ("--admin" in argv or first) else 0, time.time()))
    uid = cur.lastrowid
    if first:   # the first account takes over the progress made before accounts existed
        con.execute("UPDATE attempts SET user_id = ? WHERE user_id IS NULL", (uid,))
        bank_db().close()
        con.execute("INSERT OR IGNORE INTO seen (user_id, qid, state, later) "
                    "SELECT ?, id, 'answered', 0 FROM bank WHERE used = 1", (uid,))
    con.commit()
    print(f"Added {name}" + (" (admin)" if ("--admin" in argv or first) else "") + ".")
    return 0


if __name__ == "__main__":
    sys.exit(_cli(sys.argv[1:]))
