"""Patent Whitespace Dashboard: API, background runs and static hosting."""
from __future__ import annotations

import hmac
import json
import os
import re
import threading
import time
import uuid
from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

from fastapi import FastAPI, File, Header, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import insights, llm
from .analyze import analyze, owner
from .patents import Blocked, extract_numbers, numbers_from_file, one_per_family
from .report import build_pdf
from .search import OPS, build_set, phrase_cql, topic_cql
from .tagging import tag

ROOT = Path(__file__).resolve().parent.parent
RUNS = Path(os.environ.get("RUNS_DIR", ROOT / "runs"))
RUNS.mkdir(parents=True, exist_ok=True)
MAX_SET = int(os.environ.get("MAX_PATENTS", "150"))
DAILY_AI = int(os.environ.get("DAILY_AI_RUNS", "25"))
PER_HOUR = int(os.environ.get("RUNS_PER_HOUR", "6"))

app = FastAPI(title="Patent Whitespace Dashboard", docs_url=None, redoc_url=None, openapi_url=None)
pool = ThreadPoolExecutor(2)
jobs: dict[str, dict] = {}
done: dict[str, dict] = {}
recent: dict[str, deque] = defaultdict(deque)
ai_used = {"day": "", "n": 0}
lock = threading.Lock()


class RunIn(BaseModel):
    topic: str = Field("", max_length=200)
    numbers: str = Field("", max_length=60000)
    grow: bool = False
    size: int = Field(60, ge=10, le=500)
    years: int = Field(10, ge=6, le=20)


def ai_left() -> bool:
    if ai_used["day"] != date.today().isoformat():
        ai_used.update(day=date.today().isoformat(), n=0)
    return bool(llm.provider()) and ai_used["n"] < DAILY_AI


def save(rid: str, run: dict):
    done[rid] = run
    while len(done) > 12:
        done.pop(next(iter(done)))
    (RUNS / f"{rid}.json").write_text(json.dumps(run), encoding="utf-8")


def load(rid: str) -> dict:
    if not re.fullmatch(r"[0-9a-f]{32}", rid):
        raise HTTPException(404, "Run not found")
    if rid not in done:
        p = RUNS / f"{rid}.json"
        if not p.exists():
            raise HTTPException(404, "This run is no longer stored. Start it again.")
        done[rid] = json.loads(p.read_text(encoding="utf-8"))
    return done[rid]


def check_gaps(a: dict, terms: list[str], topic: str, ops=None):
    """Count how often each shortlisted pair appears in titles and abstracts across all EPO data."""
    ops = ops or OPS()
    for g in a["gaps"]:
        field = phrase_cql(terms) if terms else topic_cql(topic)
        g["external"] = ops.search(" and ".join([field, phrase_cql(g["terms"][0]), phrase_cql(g["terms"][1])]))[0]


def execute(body: RunIn, numbers: list[str], use_ai: bool, note, **inject) -> dict:
    want = min(body.size, MAX_SET)
    got = build_set(body.topic.strip(), numbers, body.grow, round(want * (1.25 if use_ai else 1)), body.years, use_ai, lambda m, f=0.0: note(m, 5 + 50 * f), **inject)
    notes = got["notes"]
    recs, merged = one_per_family(got["records"])
    if not (numbers and not body.grow):
        recs = recs[:round(want * (1.25 if use_ai else 1))]  # spare records replace off-topic ones
    if len(recs) < 5:
        raise ValueError(f"Only {len(recs)} separate inventions could be read. The maps need at least 5, and work best with 40 or more.")
    cats, recs, topic, terms, engine, problem = tag(recs, body.topic.strip(), use_ai, lambda m, f=0.0: note(m, 55 + 25 * f))
    if problem:
        notes.append(f"{problem}. The rule-based engine was used for tagging.")
    if not (numbers and not body.grow):
        recs = recs[:want]
    if len(recs) < 5:
        raise ValueError("Fewer than 5 patents were on topic. Try a broader technology name.")
    note("Calculating the maps", 82)
    a = analyze(recs, cats, terms)
    if OPS.ready() and terms and engine != "rule-based engine":
        note("Checking each gap against the full patent database", 85)
        try:
            check_gaps(a, terms, topic)
        except Exception:  # noqa: BLE001
            notes.append("The full-database check of the gaps did not finish. Use the search links instead.")
    note("Writing the insights", 90)
    if engine == "rule-based engine":
        ins = insights.rules(a)
    else:
        try:
            ins = insights.write(a, recs, topic, got["method"])
        except Exception as e:  # noqa: BLE001
            ins = insights.rules(a)
            notes.append(f"{e if isinstance(e, llm.LLMError) else 'The AI insight step failed'}. Insights come from the rule-based engine.")
    if len(recs) < 40:
        notes.append(f"{len(recs)} inventions is a small set. Read the gaps as hints.")
    abstract_only = sum(r["depth"] != "full" for r in recs)
    if abstract_only:
        notes.append(f"{abstract_only} records had no claims or description.")
    keep = [{k: v for k, v in r.items() if k not in ("links", "family", "claims_more")} for r in recs]
    for r in keep:
        r["owner"] = owner(r["assignee"])
        r["background"] = r["background"][:900]
    return {"topic": topic or "Your patent set", "created": date.today().isoformat(), "engine": engine, "method": got["method"], "total": got["total"], "year_totals": got["year_totals"],
            "merged": merged, "failed": got["failed"][:40], "failed_count": len(got["failed"]), "notes": notes, "cats": cats, "terms": terms, "records": keep, "analysis": a, "insights": ins}


def work(rid: str, body: RunIn, numbers: list[str], use_ai: bool):
    j = jobs[rid]

    def note(msg, pct=None):
        j["message"] = msg
        if pct is not None:
            j["progress"] = max(j["progress"], round(pct))
    try:
        j["state"] = "running"
        save(rid, execute(body, numbers, use_ai, note))
        j.update(state="done", progress=100, message="Ready")
    except (ValueError, Blocked, llm.LLMError) as e:
        j.update(state="failed", message=str(e))
    except Exception as e:  # noqa: BLE001
        print("run failed", rid, repr(e), flush=True)
        j.update(state="failed", message="Something went wrong while building the map. Please try again.")


@app.get("/healthz")
def healthz():
    return {"ok": True}


@app.get("/api/status")
def status():
    return {"ai": llm.label() if llm.provider() else None, "ai_available": ai_left(), "epo": OPS.ready(), "code": bool(os.environ.get("ACCESS_CODE")), "max": MAX_SET}


@app.post("/api/numbers")
async def read_file(file: UploadFile = File(...)):
    raw = await file.read(5_000_001)
    if len(raw) > 5_000_000:
        raise HTTPException(413, "The file is larger than 5 MB.")
    try:
        good, bad = numbers_from_file(file.filename or "", raw)
    except Exception:  # noqa: BLE001
        raise HTTPException(400, "This file could not be read. Use .xlsx, .csv or .txt.")
    total = len(good)
    if total > MAX_SET:  # take an even spread, not just the top of the list
        good = [good[int(i * total / MAX_SET)] for i in range(MAX_SET)]
    return {"numbers": good, "found": total, "rejected": bad[:20]}


@app.post("/api/runs")
def start(body: RunIn, request: Request, x_access_code: str = Header("")):
    code = os.environ.get("ACCESS_CODE", "")
    if code and not hmac.compare_digest(code.encode(), x_access_code.encode()):
        raise HTTPException(401, "Enter the access code to start a run.")
    numbers, bad = extract_numbers(body.numbers)
    if not numbers and not body.topic.strip():
        raise HTTPException(400, "Enter a technology or at least one publication number.")
    if not numbers and not (OPS.ready() or ai_left()):
        raise HTTPException(400, "Add patents for this technology first: open the Google Patents search below, download the CSV and load it here, or type a few patent numbers.")
    if len(numbers) > MAX_SET:
        raise HTTPException(400, f"{len(numbers)} numbers found. The limit is {MAX_SET} per run.")
    ip = request.client.host if request.client else "?"
    with lock:
        q, now = recent[ip], time.time()
        while q and q[0] < now - 3600:
            q.popleft()
        if len(q) >= PER_HOUR:
            raise HTTPException(429, "You have reached the hourly limit. Please try again later.")
        if sum(j["state"] in ("queued", "running") for j in jobs.values()) >= 6:
            raise HTTPException(429, "The server is busy. Please try again in a few minutes.")
        q.append(now)
        use_ai = ai_left()
        ai_used["n"] += use_ai
        for k in [k for k, v in jobs.items() if v["at"] < now - 7200]:
            jobs.pop(k)
        rid = uuid.uuid4().hex
        jobs[rid] = {"state": "queued", "progress": 2, "message": "Waiting to start", "at": now}
    pool.submit(work, rid, body, numbers, use_ai)
    return {"id": rid, "numbers": len(numbers), "rejected": bad[:20]}


@app.get("/api/runs/{rid}/progress")
def progress(rid: str):
    if rid in jobs:
        return {k: jobs[rid][k] for k in ("state", "progress", "message")}
    load(rid)
    return {"state": "done", "progress": 100, "message": "Ready"}


@app.get("/api/runs/{rid}")
def result(rid: str):
    return load(rid)


@app.get("/api/runs/{rid}/view")
def view(rid: str, own: str = "", since: str = "", live: bool = False):
    """Recalculate every map for part of the set."""
    run = load(rid)
    recs = [r for r in run["records"] if (not own or r["owner"] == own) and (not since or (r["filing"] or "") >= since)
            and (not live or re.search(r"active|granted|force|pending", r["status"], re.I))]
    return analyze(recs, run["cats"], run["terms"])


@app.get("/api/runs/{rid}/report.pdf")
def report(rid: str):
    run = load(rid)
    name = re.sub(r"[^A-Za-z0-9]+", "-", run["topic"]).strip("-").lower()[:50] or "patent-set"
    return Response(build_pdf(run), media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="whitespace-{name}.pdf"'})


@app.middleware("http")
async def headers(request: Request, call_next):
    r = await call_next(request)
    r.headers["X-Content-Type-Options"] = "nosniff"
    r.headers["Referrer-Policy"] = "no-referrer"
    r.headers["Content-Security-Policy"] = ("default-src 'self'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src https://fonts.gstatic.com; "
                                            "img-src 'self' data:; frame-ancestors 'self'; base-uri 'none'; form-action 'self'")
    return r


@app.get("/")
def index():
    return FileResponse(ROOT / "static" / "index.html", headers={"Cache-Control": "no-cache"})


app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")
