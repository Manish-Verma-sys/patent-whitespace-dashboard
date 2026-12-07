"""Automatic advanced search in Google's official patent data (BigQuery: patents-public-data).

The public table is not partitioned, so searching it directly would use up the monthly free tier in a few runs.
Instead a small search table (one row per family: title, start of abstract and claims, CPC, year) is built about
every 50 days, and each run searches that. Hard byte caps mean a run can never scan more than planned.
AI writes several fielded queries; they all run in one pass and patents found by more queries rank higher.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
from datetime import date

from . import llm
from .patents import normalize

API = "https://bigquery.googleapis.com/bigquery/v2"
DATASET, TABLE = "whitespace", "patents_v1"
BUILD_CAP, RUN_CAP = 520 * 10**9, 12 * 10**9
building = threading.Lock()


class BQError(Exception):
    pass


def key() -> dict | None:
    try:
        k = json.loads(os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON", "").strip() or "null")
        return k if k and k.get("project_id") and k.get("private_key") else None
    except ValueError:
        return None


def _session():
    from google.auth.transport.requests import AuthorizedSession
    from google.oauth2 import service_account
    return AuthorizedSession(service_account.Credentials.from_service_account_info(key(), scopes=["https://www.googleapis.com/auth/bigquery"]))


class BQ:
    def __init__(self, session=None, project=None, pause=2.0):
        self.s, self.pause = session or _session(), pause
        self.project = project or key()["project_id"]
        self.table = f"`{self.project}.{DATASET}.{TABLE}`"

    def _call(self, method, path, **kw):
        r = self.s.request(method, f"{API}/projects/{self.project}{path}", timeout=60, **kw)
        if r.status_code >= 400:
            try:
                msg = r.json()["error"]["message"]
            except (ValueError, KeyError, TypeError):
                msg = "no details"
            print("bigquery error", r.status_code, msg[:400], flush=True)
            raise BQError(f"{r.status_code}: {msg[:200]}")
        return r.json()

    def query(self, sql, cap, params=None, dest=False, wait=600) -> list[list]:
        q = {"query": sql, "useLegacySql": False, "maximumBytesBilled": str(cap)}
        if params:
            q.update(parameterMode="NAMED", queryParameters=[{"name": k, "parameterType": {"type": "INT64" if isinstance(v, int) else "STRING"}, "parameterValue": {"value": str(v)}} for k, v in params.items()])
        if dest:
            q.update(destinationTable={"projectId": self.project, "datasetId": DATASET, "tableId": TABLE}, writeDisposition="WRITE_TRUNCATE")
        job = self._call("POST", "/jobs", json={"configuration": {"query": q}, "jobReference": {"projectId": self.project, "location": "US"}})
        jid, end = job["jobReference"]["jobId"], time.time() + wait
        while job["status"]["state"] != "DONE":
            if time.time() > end:
                raise BQError("the query took too long")
            time.sleep(self.pause)
            job = self._call("GET", f"/jobs/{jid}", params={"location": "US"})
        if job["status"].get("errorResult"):
            print("bigquery job error", job["status"]["errorResult"].get("message", "")[:400], flush=True)
            raise BQError(job["status"]["errorResult"].get("message", "query failed")[:200])
        print("bigquery scanned GB", round(int(job.get("statistics", {}).get("totalBytesProcessed", 0)) / 1e9, 1), flush=True)
        if dest:
            return []
        res = self._call("GET", f"/queries/{jid}", params={"location": "US", "maxResults": 2000})
        return [[c["v"] for c in r["f"]] for r in res.get("rows", [])]

    def ready(self) -> bool:
        """True if the search table exists and is under 50 days old (the sandbox deletes tables after 60)."""
        try:
            t = self._call("GET", f"/datasets/{DATASET}/tables/{TABLE}")
        except BQError as e:
            if str(e).startswith("404"):
                return False
            raise
        return int(t.get("numRows", 0)) > 0 and int(t["creationTime"]) / 1000 > time.time() - 50 * 86400

    def build(self):
        try:
            self._call("POST", "/datasets", json={"datasetReference": {"datasetId": DATASET, "projectId": self.project}, "location": "US"})
        except BQError as e:
            if not str(e).startswith("409"):
                raise
        self.query(f"""
SELECT REPLACE(publication_number, '-', '') AS id, title, SUBSTR(abstract, 1, 600) AS abstract, claims, cpc, filed FROM (
  SELECT publication_number, family_id, country_code, kind_code, publication_date, DIV(filing_date, 10000) AS filed,
    (SELECT text FROM UNNEST(title_localized) WHERE language = 'en' LIMIT 1) AS title,
    (SELECT text FROM UNNEST(abstract_localized) WHERE language = 'en' LIMIT 1) AS abstract,
    (SELECT SUBSTR(text, 1, 400) FROM UNNEST(claims_localized) WHERE language = 'en' LIMIT 1) AS claims,
    ARRAY_TO_STRING(ARRAY(SELECT code FROM UNNEST(cpc) WITH OFFSET o ORDER BY o LIMIT 6), ' ') AS cpc
  FROM `patents-public-data.patents.publications`
  WHERE country_code IN ('US', 'EP', 'WO') AND filing_date >= {date.today().year - 11}0101)
WHERE title IS NOT NULL AND abstract IS NOT NULL
QUALIFY ROW_NUMBER() OVER (PARTITION BY IF(family_id IN ('-1', '0', ''), publication_number, family_id)
  ORDER BY IF(country_code = 'US', 0, 1), IF(STARTS_WITH(kind_code, 'B'), 0, 1), publication_date DESC) = 1""", BUILD_CAP, dest=True, wait=1200)


# ---------------------------------------------------------------- queries
def write_queries(topic: str, feedback: str = "") -> list[dict]:
    d = llm.ask(f"""You are a patent searcher. Write 6 different advanced queries that together find the patents on this technology: {topic!r}
Vary the approach: title only, abstract, claims, synonyms and abbreviations, key components or materials, and patent classes. Correct obvious spelling mistakes.
A query is a list of blocks joined by AND. A block is one field (title, abstract, claims, text or cpc) with words or phrases joined by OR. "text" means title, abstract or claims.
If the technology joins two subjects, every query needs a block for each. Make each block broad: 6 to 12 alternatives, mostly single words or stems, since a two-word phrase only matches when the words are side by side. "abstract" and "claims" hold only the opening lines, so prefer "text". Use word stems without * (for example "orthop" matches orthopedic and orthopaedic). cpc terms are code prefixes such as "A61L27/".
{feedback}
<json>[{{"label": "max 6 words", "blocks": [{{"field": "title", "any": ["term", "two word phrase"]}}, {{"field": "claims", "any": ["..."]}}]}}]</json>""", max_tokens=4000)
    out = []
    for q in d if isinstance(d, list) else []:
        blocks = []
        for b in (q.get("blocks") or []) if isinstance(q, dict) else []:
            f = b.get("field") if isinstance(b, dict) else None
            terms = [str(t).strip() for t in (b.get("any") or []) if len(str(t).strip()) > 1][:14] if f in ("title", "abstract", "claims", "text", "cpc") else []
            if terms:
                blocks.append((f, terms))
        if blocks and not (len(blocks) == 1 and blocks[0][0] == "cpc" and len(blocks[0][1][0]) < 5):
            out.append({"label": str(q.get("label") or "Query")[:60], "blocks": blocks[:4]})
    return out[:6]


def to_sql(queries: list[dict]) -> tuple[list[str], dict]:
    """One boolean expression per query. Terms only ever travel as parameters, never as SQL text."""
    exprs, params = [], {}
    for q in queries:
        parts = []
        for field, terms in q["blocks"]:
            p = f"p{len(params)}"
            if field == "cpc":
                params[p] = r"(?:^| )(?:" + "|".join(re.sub(r"[^A-Z0-9/]", "", t.upper()) for t in terms) + ")"
                parts.append(f"REGEXP_CONTAINS(cpc, @{p})")
            else:
                clean = [r"[\s-]+".join(re.findall(r"[a-z0-9]+", t.lower())) + (r"s?\b" if len(t) <= 4 else "") for t in terms]  # short terms match whole words: PLA, not "plate"
                params[p] = r"(?i)\b(?:" + "|".join(c for c in clean if re.match("[a-z0-9]", c)) + ")"
                cols = ("title", "abstract", "claims") if field == "text" else (field,)
                parts.append("(" + " OR ".join(f"IFNULL(REGEXP_CONTAINS({c}, @{p}), FALSE)" for c in cols) + ")")
        exprs.append("(" + " AND ".join(parts) + ")")
    return exprs, params


def readable(q: dict) -> str:
    return " AND ".join(f"{f}: ({' OR '.join(t)})" for f, t in q["blocks"])


def run(bq: BQ, queries: list[dict], want: int, years: int, note) -> tuple[list, list[dict]]:
    """Run all queries in one scan. A match from a narrow query counts for more than one from a very broad query."""
    exprs, params = to_sql(queries)
    note(f"Running {len(queries)} queries on Google's patent data")
    k = range(len(exprs))
    rows = bq.query(f"""WITH m AS (SELECT id, title, {', '.join(f'{e} AS q{i}' for i, e in enumerate(exprs))} FROM {bq.table} WHERE filed >= @since),
c AS (SELECT *, COUNT(*) OVER () AS total, {', '.join(f'COUNTIF(q{i}) OVER () AS n{i}' for i in k)} FROM m WHERE {' OR '.join(f'q{i}' for i in k)})
SELECT id, title, total, {', '.join(f'n{i}' for i in k)} FROM c
ORDER BY {' + '.join(f'IF(q{i}, 1 / LN(n{i} + 3), 0)' for i in k)} DESC, FARM_FINGERPRINT(id) LIMIT {min(1800, want * 12)}""", RUN_CAP, {**params, "since": date.today().year - years})
    log = [{"label": q["label"], "query": readable(q), "found": int(rows[0][3 + i]) if rows else 0} for i, q in enumerate(queries)]
    print("bigquery pool", rows[0][2] if rows else 0, "per query", [x["found"] for x in log], flush=True)
    return rows, log


def find(topic: str, want: int, years: int, note, judge, bq: BQ | None = None) -> dict:
    bq = bq or BQ()
    with building:
        if not bq.ready():
            note("Preparing Google's patent data. This happens once every 50 days and takes a few minutes")
            bq.build()
    note("Writing advanced search queries")
    queries = write_queries(topic)
    if not queries:
        raise BQError("no usable queries were written")
    rows, log = run(bq, queries, want, years, note)
    thin = [x for x in log if x["found"] < 25]
    if len(thin) >= 2:  # a searcher would widen these, so do the same once
        note("Widening the queries that found too little")
        more = write_queries(topic, "These earlier queries found too few patents. Write broader ones, with simpler and more common words:\n" + "\n".join(f"{x['found']} found: {x['query']}" for x in thin))
        if more:
            keep = [q for q, x in zip(queries, log) if x["found"] >= 25]
            rows, log = run(bq, (keep + more)[:8], want, years, note)
    if not rows:
        return {"numbers": [], "total": 0, "queries": log}
    good, checked = [], 0
    for i in range(0, len(rows), 100):  # AI checks titles, best-supported first, until there are enough
        if len(good) >= want:
            break
        part = rows[i:i + 100]
        note(f"AI is checking titles: {len(good)} on topic so far")
        good += [part[j][0] for j in sorted(judge([r[1] for r in part]))]
        checked += len(part)
    print("bigquery titles checked", checked, "on topic", len(good), flush=True)
    nums = [n for n in (normalize(g) for g in good) if n]
    return {"numbers": list(dict.fromkeys(nums))[:want], "total": int(rows[0][2]), "checked": checked, "queries": log}
