"""Build a patent set.

A technology name alone: the USPTO Gazette gives starting patents (gazette.py). Or the person loads a Google Patents
CSV or types numbers. Every record is then read from its Google Patents page. A short list can grow through the "similar documents" and citations printed on those pages, with an on-topic
check at every step. The site's search endpoint is never called (robots.txt does not allow it).
"""
from __future__ import annotations

import math
import re
from collections import Counter
from datetime import date

from . import bq, gazette, llm
from .analyze import owner
from .patents import Blocked, Reader, base_no

STOP = set("""a an and the of for in on to with by from or as at is are be using use used method methods system systems apparatus device devices
thereof same having including comprising based new improved process means unit via into between within which that this least one more said
wherein first second plurality therefor therein and/or technology technologies patent patents""".split())


def words(t: str) -> list[str]:
    out = []
    for w in re.findall(r"[a-z][a-z0-9]+", (t or "").lower()):
        w = re.sub(r"(?<=[a-z]{3})ies$", "y", w)
        w = re.sub(r"(?<=[a-z]{3})(?<!s)s$", "", w)
        if w not in STOP and len(w) > 1:
            out.append(w)
    return out


# ---------------------------------------------------------------- growing a short list
class Topic:
    """Word profile of the set so far; scores how close a title or abstract is to it."""

    def __init__(self, topic: str, terms: list[str], seeds: list[dict]):
        self.core = set(words(topic + " " + " ".join(terms)))
        df = Counter()
        for r in seeds:
            df.update(set(words(r["title"] + " " + r["abstract"])))
        n = max(1, len(seeds))
        self.w = {w: c / n for w, c in df.most_common(60) if c >= max(2, 0.3 * n)} if n > 2 else {}
        for w in self.core:
            self.w[w] = max(1.5, self.w.get(w, 0))
        if not self.w and seeds:
            self.w = dict(Counter(w for r in seeds for w in set(words(r["title"]))))

    def score(self, text: str) -> float:
        ws = set(words(text))
        return sum(self.w.get(w, 0) for w in ws) / math.sqrt(len(ws) + 3)

    def on_topic(self, r: dict) -> bool:
        ws = set(words(r["title"] + " " + r["abstract"] + " " + r["claim1"]))
        if self.core:
            return len(ws & self.core) >= min(2, len(self.core))
        return sum(1 for w in self.w if w in ws) >= max(1, min(3, len(self.w) // 4))


def _varied(pool: list[str], info: dict, recs: list[dict], k: int) -> list[str]:
    """Walk the ranked pool, holding back titles that nearly repeat ones already in the set, so it covers the field."""
    seen, out, held = [set(words(r["title"])) for r in recs], [], []
    for b in pool[:250]:
        t = set(words(info[b]["title"]))
        if sum(len(t & s) >= 0.75 * len(t | s) for s in seen) >= 2:
            held.append(b)
            continue
        seen.append(t)
        out.append(b)
        if len(out) == k:
            break
    return out or held[:k]


def expand(seeds: list[dict], topic: str, terms: list[str], want: int, years: int, reader: Reader, note, pick=None) -> tuple[list[dict], list[str]]:
    prof = Topic(topic, terms, seeds)
    have = {base_no(r["id"]) for r in seeds}
    fams = set().union(*[set(r["family"]) for r in seeds]) if seeds else set()
    recs, failed, tried, extra = list(seeds), [], set(), []
    owners, cap = Counter(owner(r["assignee"]) for r in seeds), max(4, round(0.15 * want))  # no single owner may fill the map
    votes, info = Counter(), {}
    since = str(date.today().year - years)

    def collect(rs):
        for r in rs:
            for kind, w in (("similar", 1.5), ("forward", 1.0), ("backward", 0.7)):
                for x in r.get("links", {}).get(kind, []):
                    b = base_no(x["pub"])
                    if x["pub"][:2] in ("US", "EP", "WO") and (x["date"] or "9") >= since:
                        votes[b] += w
                        info.setdefault(b, x)
    collect(seeds)
    ready = []  # titles AI has already accepted, best first
    asked = 0
    for _ in range(40):
        if len(recs) >= want or reader.refusals >= 8:
            break
        pool = [b for b in votes if b not in have and b not in tried and b not in fams]
        pool.sort(key=lambda b: -(prof.score(info[b]["title"]) * (1 + 0.35 * math.log1p(votes[b]))))
        size = min(12, want - len(recs) + 3)
        ready = [b for b in ready if b not in tried and b not in fams]
        if pick and not ready and pool and asked < 10:
            asked += 1
            look = _varied(pool, info, recs, 60)
            try:
                ready = [look[i] for i in pick([info[b]["title"] for b in look])]
                tried.update(set(look) - set(ready))
                if not ready:
                    continue
            except llm.LLMError:
                pick = None
        batch = ready[:size] if pick else _varied(pool, info, recs, size)
        if not batch:
            break
        tried.update(batch)
        new, bad = reader.fetch_many([info[b]["pub"] for b in batch])
        failed += bad
        good = [r for r in new if (pick or prof.on_topic(r)) and base_no(r["id"]) not in fams and (r["filing"] or "9") >= since]
        for r in good:
            have.add(base_no(r["id"]))
            fams |= set(r["family"])
        for r in good:
            o = owner(r["assignee"])
            if owners[o] >= cap and o != "Not recorded":
                extra.append(r)
            else:
                owners[o] += 1
                recs.append(r)
        collect(good)
        note(f"Reading patents: {len(recs)} of {want}", min(1, len(recs) / want))
    return (recs + extra)[:want], failed


def build_set(topic: str, numbers: list[str], grow: bool, want: int, years: int, use_ai: bool, note, reader=None) -> dict:
    reader = reader or Reader()
    terms, found = [], not numbers
    pick = (lambda titles: gazette.judge(topic, titles, True)) if use_ai and llm.provider() and topic else None
    pool, problem = None, []
    if found and bq.key():
        try:
            pool = bq.find(topic, want, years, note, lambda titles: gazette.judge(topic, titles, True))
        except Exception as e:  # noqa: BLE001
            print("bigquery failed", repr(e)[:300], flush=True)
            problem = [f"Google's patent database could not be used ({e if isinstance(e, bq.BQError) else type(e).__name__}), so the USPTO Gazette was used."]
    if pool and len(pool["numbers"]) >= 5:
        note(f"Reading {len(pool['numbers'])} patents on Google Patents")
        recs, failed = reader.fetch_many(pool["numbers"], lambda n: note(f"Reading patents: {n} of {len(pool['numbers'])}", n / len(pool["numbers"])))
        if len(recs) >= 5:
            notes = []
            if len(recs) < want * 0.9:  # too few matched: add close relatives, so the maps have enough to show
                start = len(recs)
                recs, bad = expand(recs, topic, [], want, years, reader, note, pick)
                failed += bad
                notes = [f"The search gave {start} patents. {len(recs) - start} more came from their citations and similar documents."] if len(recs) > start else []
            return {"records": recs, "failed": failed, "queries": pool["queries"], "total": pool["total"], "notes": notes,
                    "method": f"Google Patents data: {len(pool['queries'])} advanced queries found {pool['total']:,} patent families. AI checked the {pool['checked']:,} best-matching titles and kept the on-topic ones"}
    if found:
        s = gazette.find(topic, note)
        numbers, terms, grow = s["numbers"], s["terms"], True
        if not numbers:
            raise ValueError("No recent US patents matched this technology. Try a more common technical name, or load a Google Patents CSV.")
    note(f"Reading {len(numbers)} patents on Google Patents")
    recs, failed = reader.fetch_many(numbers, lambda n: note(f"Reading patents: {n} of {len(numbers)}", n / len(numbers)))
    if not recs:
        if reader.refusals >= 8:
            raise Blocked("Google Patents is refusing requests from this server right now. Try again in an hour.")
        raise ValueError("No patents could be read. " + (f"First problem: {failed[0]}" if failed else ""))
    out = {"method": "Google Patents records of US patents found in the USPTO Gazette (last 52 weeks)" if found else "Google Patents, your list", "notes": []}
    if grow and len(recs) < want:
        recs, bad = expand(recs, topic, terms, want, years, reader, note, pick)
        failed += bad
        out = {"method": "Google Patents records. Starting patents from the USPTO Gazette (last 52 weeks), then their citations and similar documents" if found else "Google Patents, your patents plus their citations and similar documents",
               "notes": ["This set grew along citations, so it follows the starting patents. Filing trends are indicative, not a full count, and owner shares are not market shares."]}
    out["notes"] += problem
    return {"records": recs, "failed": failed, **out}
