"""Build a patent set for a technology.

1. EPO Open Patent Services (official, free key): a sample spread across publication years in proportion to
   real volume, so the sample keeps the field's true shape.
2. Otherwise AI web search, or the user's own patents, gives seeds; the set grows through "similar documents"
   and citations printed on each record, with an on-topic check at every step.
"""
from __future__ import annotations

import math
import os
import re
import threading
import time
from collections import Counter
from datetime import date

import httpx

from . import llm
from .analyze import owner
from .patents import Blocked, Reader, base_no, normalize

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


# ---------------------------------------------------------------- EPO OPS
class OPS:
    URL = "https://ops.epo.org/3.2"

    def __init__(self, http=None):
        self.http = http or httpx.Client(timeout=30)
        self.tok, self.exp, self.lock, self.last = None, 0, threading.Lock(), 0

    @staticmethod
    def ready():
        return bool(os.environ.get("EPO_OPS_KEY", "").strip() and os.environ.get("EPO_OPS_SECRET", "").strip())

    def _token(self):
        if time.time() > self.exp:
            r = self.http.post(f"{self.URL}/auth/accesstoken", data={"grant_type": "client_credentials"},
                               auth=(os.environ["EPO_OPS_KEY"].strip(), os.environ["EPO_OPS_SECRET"].strip()))
            r.raise_for_status()
            self.tok, self.exp = r.json()["access_token"], time.time() + 1000
        return self.tok

    def search(self, cql: str, start=1, n=1) -> tuple[int, list[str]]:
        with self.lock:  # fair use: about 25 searches a minute
            time.sleep(max(0, self.last + 2.2 - time.time()))
            self.last = time.time()
            r = self.http.get(f"{self.URL}/rest-services/published-data/search", params={"q": cql, "Range": f"{start}-{start + n - 1}"},
                              headers={"Authorization": f"Bearer {self._token()}", "Accept": "application/json"})
        if r.status_code == 404:
            return 0, []
        r.raise_for_status()
        return self._read(r.json())

    @staticmethod
    def _read(js):
        s = js["ops:world-patent-data"]["ops:biblio-search"]
        refs = (s.get("ops:search-result") or {}).get("ops:publication-reference") or []
        pubs = []
        for r in refs if isinstance(refs, list) else [refs]:
            d = r["document-id"]
            d = d[0] if isinstance(d, list) else d
            g = lambda k: (d.get(k) or {}).get("$", "")  # noqa: E731
            num, cc = g("doc-number"), g("country")
            if cc == "US" and re.match(r"^20\d{8}$", num):  # DOCDB drops a zero in US application numbers
                num = num[:4] + "0" + num[4:]
            pubs.append(cc + num + g("kind"))
        return int(s["@total-result-count"]), pubs


def _q(s):
    return re.sub(r'[^\w\s\-]', " ", s).strip()


def topic_cql(topic: str) -> str:
    return f'ta all "{_q(topic)}"'


def phrase_cql(terms: list[str]) -> str:
    return "(" + " or ".join(f'ta="{_q(t)}"' for t in terms[:3] if _q(t)) + ")"


def ops_set(topic: str, want: int, years: int, ops: OPS, note) -> dict | None:
    y1 = date.today().year
    totals = {}
    base = f"{topic_cql(topic)} and (pn=US or pn=EP or pn=WO)"
    for y in range(y1 - years + 1, y1 + 1):
        totals[y], _ = ops.search(f'{base} and pd within "{y}0101 {y}1231"')
        note(f"Counting publications in {y}")
    total = sum(totals.values())
    if total < 5:
        return None
    pool = []
    target = min(total, int(want * 1.5) + 10)  # extra, because family members are merged later
    for y, c in totals.items():
        k = min(c, math.ceil(target * c / total))
        if k:
            chunk = min(c, 100, k * 3)
            start = 1 + max(0, (min(c, 2000) - chunk) // 2)
            _, pubs = ops.search(f'{base} and pd within "{y}0101 {y}1231"', start, chunk)
            step = max(1, len(pubs) / k)
            pool.append([pubs[int(i * step)] for i in range(k) if int(i * step) < len(pubs)])
    # interleave years, so a cut-off set still covers the whole period in proportion
    order = [x for _, x in sorted(((i + 0.5) / len(p), x) for p in pool for i, x in enumerate(p))]
    return {"ids": list(dict.fromkeys(order)), "year_totals": totals, "total": total}


# ---------------------------------------------------------------- seeds and expansion
def ai_seeds(topic: str, web: bool) -> dict:
    how = ("""Search patents.google.com several times with different wording (synonyms, sub-approaches, key components, different companies). Prefer US, EP and WO documents filed in the last 8 years, from many different owners.
Return only publication numbers you actually saw in search results.""" if web else
           "List US patents you are confident exist, from different owners, recent where possible. Each number will be checked against the real record.")
    d = llm.ask(f"""Find patents on this technology: {topic!r}
{how}
<json>{{"numbers": ["US...B2", up to 30], "terms": ["6-12 lower-case synonyms or core phrases that an on-topic title or abstract would contain"]}}</json>""", web=web, deep=not web and llm.provider() == "claude", max_tokens=6000)
    nums = [n for n in (normalize(str(x)) for x in d.get("numbers", [])) if n]
    return {"numbers": list(dict.fromkeys(nums))[:30], "terms": [str(t).lower() for t in d.get("terms", [])][:12]}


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


def expand(seeds: list[dict], topic: str, terms: list[str], want: int, years: int, reader: Reader, note) -> tuple[list[dict], list[str]]:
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
    for _ in range(22):
        if len(recs) >= want or reader.refusals >= 8:
            break
        pool = [b for b in votes if b not in have and b not in tried and b not in fams]
        pool.sort(key=lambda b: -(prof.score(info[b]["title"]) * (1 + 0.35 * math.log1p(votes[b]))))
        batch = _varied(pool, info, recs, min(12, want - len(recs) + 3))
        if not batch:
            break
        tried.update(batch)
        new, bad = reader.fetch_many([info[b]["pub"] for b in batch])
        failed += bad
        good = [r for r in new if prof.on_topic(r) and base_no(r["id"]) not in fams and (r["filing"] or "9") >= since]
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


def build_set(topic: str, numbers: list[str], grow: bool, want: int, years: int, use_ai: bool, note, reader=None, ops=None) -> dict:
    reader = reader or Reader()
    terms, meta = [], {"method": "", "year_totals": None, "total": None, "notes": []}
    recs, failed = [], []
    if numbers:
        note(f"Reading {len(numbers)} patents")
        recs, failed = reader.fetch_many(numbers, lambda n: note(f"Reading patents: {n} of {len(numbers)}", n / len(numbers)))
        meta["method"] = "your publication numbers"
        if recs and not grow:
            return {"records": recs, "failed": failed, **meta}
    elif topic:
        if ops or OPS.ready():
            try:
                found = ops_set(topic, want, years, ops or OPS(), note)
            except Exception as e:  # noqa: BLE001
                found = None
                meta["notes"].append(f"EPO search was unavailable ({type(e).__name__}), so another search method was used.")
            if found:
                ids = found["ids"]
                got, failed = reader.fetch_many(ids, lambda n: note(f"Reading patents: {n} of {len(ids)}", n / len(ids)))
                if got:
                    meta.update(method="EPO Open Patent Services, sampled in proportion to each year's publications",
                                year_totals=found["year_totals"], total=found["total"])
                    return {"records": got, "failed": failed, **meta}
                recs = []
        if use_ai and llm.provider():
            problem = None
            for web in (True, False):  # second pass: recalled numbers are only candidates, each is read and topic-checked
                note("Searching the web for starting patents" if web else "Asking AI for more starting patents")
                try:
                    s = ai_seeds(topic, web)
                except llm.LLMError as e:
                    if "key not valid" in str(e).lower():
                        raise
                    problem = e
                    continue
                terms = list(dict.fromkeys(terms + s["terms"]))[:14]
                got, bad = reader.fetch_many([n for n in s["numbers"] if base_no(n) not in {base_no(r["id"]) for r in recs}])
                p = Topic(topic, [], [])
                good = [r for r in got if p.on_topic(r)]
                print("seeds", "web" if web else "recall", len(s["numbers"]), "named,", len(got), "read,", len(good), "on topic", flush=True)
                recs += good
                if len(recs) >= 5:
                    break
            if not recs:
                raise ValueError("The AI could not find starting patents for this technology. " + (f"{problem}. " if problem else "") +
                                 "Type a few patents you know under Starting patents, or load a Google Patents CSV in the Publication numbers tab.")
            meta["method"] = f"{llm.label()} search for starting patents, then citations and similar documents"
    if not recs:
        if reader.refusals >= 8:
            raise Blocked("Google Patents is refusing requests from this server right now. Try again in an hour.")
        raise ValueError("No patents could be read. " + (f"First problem: {failed[0]}" if failed else
                         "Technology search needs an EPO or AI key on the server. Until then, add one or more starting patents."))
    if numbers:
        meta["method"] = "your patents, then their citations and similar documents"
    if len(recs) < want:
        more, bad = expand(recs, topic, terms, want, years, reader, note)
        recs, failed = more, failed + bad
    meta["notes"].append("This set grew along citations, so it follows the starting patents. Filing trends are indicative, not a full count, and owner shares are not market shares.")
    return {"records": recs, "failed": failed, **meta}
