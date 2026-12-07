"""Reader for public Google Patents record pages (patents.google.com/patent/...).

Same approach as portfolio-maintenance-calculator: fetch the record page and parse its itemprop markup.
Uses selectolax rather than BeautifulSoup, because a 0.5 MB page has to parse quickly on a small server.
Only /patent/ pages are read (robots.txt allows those; the site's search endpoint is not used). When the
site says it is busy (429/503) we back off, and after repeated refusals we stop rather than push through.
"""
from __future__ import annotations

import csv
import io
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import httpx
from selectolax.lexbor import LexborHTMLParser as HTML

from .standards import find_standards

UA = "PatentWhitespaceDashboard/1.0 (patent research tool; reads public record pages)"
BASE = "https://patents.google.com/patent/{}/en"
WORKERS = 3


class NotFound(Exception):
    pass


class Blocked(Exception):
    pass


# ---------------------------------------------------------------- numbers
KIND = r"(?:[A-Z]\d?)"
OTHER = re.compile(rf"^(EP|WO|CN|JP|KR|DE|GB|FR|CA|AU|IN|TW|ES|IT|NL|SE|CH|AT|RU|BR|MX|IL|SG|DK|FI|NO|BE|PL)([A-Z]?\d{{5,13}})({KIND})?$")
US_APP = re.compile(r"^(20[0-4]\d)(\d{6,7})(A1|A2|A9)?$")
US_GRANT = re.compile(r"^(RE|D|PP|H)?0*(\d{5,8})(B1|B2|B3|A|E1?|S1?|P2|P3|H)?$")


def normalize(raw: str) -> str | None:
    t = re.sub(r"[^A-Z0-9]", "", (raw or "").upper())
    m = OTHER.match(t)
    if m:
        return t
    had_us = t.startswith("US")
    if had_us:
        t = t[2:]
    m = US_APP.match(t)
    if m and len(m.group(2)) + 4 >= 10:
        return f"US{m.group(1)}{m.group(2).zfill(7)}{m.group(3) or 'A1'}"
    m = US_GRANT.match(t)
    if m and (had_us or m.group(1) or m.group(3) or len(m.group(2)) >= 7):
        return f"US{m.group(1) or ''}{m.group(2)}{m.group(3) or ''}"
    return None


def extract_numbers(text: str) -> tuple[list[str], list[str]]:
    good, bad = [], []
    for tok in re.split(r"[\n;\t|]+|,(?!\d{3}\b)", text or ""):
        tok = tok.strip().strip("\"'")
        if not tok:
            continue
        one = normalize(tok)
        found = [one] if one else [n for n in (normalize(x) for x in tok.split()) if n]
        good += found
        if not found and re.search(r"\d{5,}", tok):
            bad.append(tok[:60])
    return list(dict.fromkeys(good)), bad


def numbers_from_file(name: str, raw: bytes) -> tuple[list[str], list[str]]:
    """Scan every cell. Google Patents CSV exports also hold dates and titles, so when any cell carries a
    country code, bare numbers are ignored."""
    if (name or "").lower().endswith((".xlsx", ".xlsm")):
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
        cells = [str(v) for ws in wb.worksheets for row in ws.iter_rows(values_only=True, max_row=5000, max_col=40) for v in row if v is not None]
    else:
        text = raw.decode("utf-8-sig", errors="ignore")
        cells = [c for row in csv.reader(io.StringIO(text)) for c in row]
    cells = [c.strip() for c in cells if len(c) < 40 and not re.match(r"^\s*\d{4}-\d\d-\d\d", c)]
    coded = [n for c in cells if re.match(r"^[A-Za-z]{2}[\s-]?[A-Za-z]{0,2}\d", c) and (n := normalize(c))]
    if coded:
        return list(dict.fromkeys(coded)), []
    return extract_numbers("\n".join(cells))


def candidates(num: str) -> list[str]:
    if re.search(r"\d[A-Z]\d?$", num):
        return [num]
    if num.startswith("USRE"):
        return [num + "E1", num + "E"]
    if num.startswith("USD"):
        return [num + "S1", num + "S"]
    if num.startswith("US"):
        digits = re.sub(r"\D", "", num)
        return [num + "A", num + "B2", num + "B1"] if len(digits) <= 7 and int(digits) < 6167569 else [num + "B2", num + "B1"]
    if num.startswith("WO"):
        return [num + "A1", num + "A2"]
    if num.startswith("EP"):
        return [num + "B1", num + "A1", num + "A2"]
    return [num, num + "B2", num + "B1", num + "B", num + "A"]


def base_no(pub: str) -> str:
    return re.sub(r"[A-Z]\d?$", "", pub or "")


# ---------------------------------------------------------------- parsing
def _t(n) -> str:
    return re.sub(r"\s+", " ", n.text(separator=" ")).strip() if n else ""


def _v(n) -> str:
    if not n:
        return ""
    a = n.attributes
    return (a.get("datetime") or a.get("content") or _t(n)).strip()


def _rows(doc, prop):
    out = []
    for r in doc.css(f'tr[itemprop="{prop}"]'):
        pub = _v(r.css_first('[itemprop="publicationNumber"]')) or _v(r.css_first('[itemprop="representativePublication"]'))
        if not re.match(r"^[A-Z]{2}[A-Z]?\d", pub):
            continue  # similarDocuments can list non-patent papers
        out.append({"pub": pub, "title": _t(r.css_first('[itemprop="title"]'))[:200],
                    "date": (_v(r.css_first('[itemprop="priorityDate"]')) or _v(r.css_first('[itemprop="publicationDate"]')))[:10],
                    "assignee": _t(r.css_first('[itemprop="assigneeOriginal"]'))})
    return out


def _background(desc, full: str) -> str:
    """Text under the background / technical-problem headings; the opening of the description if there are none."""
    if desc is None:
        return ""
    want = re.compile(r"background|related art|prior art|technical problem|problem to be solved|technical field|citation list", re.I)
    buf, on = [], False
    for n in desc.css("heading, .description-paragraph, .description-line, p"):
        if n.tag == "heading":
            on = bool(want.search(_t(n)))
        elif on:
            buf.append(_t(n))
            if sum(map(len, buf)) > 4000:
                break
    text = " ".join(buf)
    if len(text) < 200:
        m = re.search(r"\bBACKGROUND\b", full)
        text = full[m.end():m.end() + 3500] if m else full[:3000]
    return text[:3500]


DEP = re.compile(r"\b(?:of|in|to|by|with|from|under)\s+(?:any\s+(?:one\s+)?of\s+)?claims?\s+\d+|according to (?:any (?:one )?of )?claims?|as claimed in|claim\s+\d+\s*,?\s+wherein", re.I)


def parse(html: str, requested: str = "") -> dict:
    doc = HTML(html)
    for n in doc.css(".google-src-text"):  # original-language text duplicated beside machine translations
        n.decompose()
    one = lambda sel: _v(doc.css_first(sel))  # noqa: E731
    pub = one('dd[itemprop="publicationNumber"]') or requested
    desc = doc.css_first('section[itemprop="description"]')
    full = _t(desc)
    claims = []
    sec = doc.css_first('section[itemprop="claims"]')
    if sec:
        for n in sec.css("div.claim, claim"):
            if not (n.attributes.get("num") or (n.attributes.get("id") or "").startswith("CLM-")):
                continue
            text = re.sub(r"^\s*\d+\s*\.\s*", "", _t(n))
            if not text or re.match(r"^\(?\s*cancel", text, re.I):
                continue
            cls = (n.parent.attributes.get("class") or "") if n.parent else ""
            claims.append((text, "claim-dependent" in cls or n.css_first("claim-ref") is not None or bool(DEP.search(text[:200]))))
        if not claims:
            text = re.sub(r"^Claims\s*(\(\d+\))?", "", _t(sec)).strip()
            claims = [(text, False)] if text else []
    indep = [c for c, dep in claims if not dep]
    claims_all = " ".join(c for c, _ in claims)
    cpcs = []
    for ul in doc.css('ul[itemprop="classifications"]'):
        leaf = [li for li in ul.css('li[itemprop="classifications"]')]
        if leaf:
            code = _t(leaf[-1].css_first('[itemprop="Code"]'))
            if "/" in code and code not in [c[0] for c in cpcs]:
                cpcs.append((code, _t(leaf[-1].css_first('[itemprop="Description"]'))[:120]))
    title = one('span[itemprop="title"]') or one('meta[name="DC.title"]')
    h1 = _t(doc.css_first('h1[itemprop="pageTitle"]'))
    if h1:
        title = re.sub(r"^\S+\s+-\s+|\s+-\s+Google Patents$", "", h1) or title
    abstract = _t(doc.css_first('section[itemprop="abstract"] .abstract')) or re.sub(r"^Abstract\s*", "", _t(doc.css_first('section[itemprop="abstract"]')))
    fam = {base_no(r["pub"]) for p in ("docdbFamily", "pubs", "priorityApps", "appsClaimingPriority", "applications") for r in _rows(doc, p)}
    for r in doc.css('tr[itemprop="pubs"], tr[itemprop="docdbFamily"]'):
        for s in r.css('[itemprop="publicationNumber"]'):
            fam.add(base_no(_v(s)))
    fam.discard("")
    fwd = _rows(doc, "forwardReferencesOrig") + _rows(doc, "forwardReferencesFamily")
    bwd = _rows(doc, "backwardReferencesOrig") + _rows(doc, "backwardReferencesFamily")
    status = _t(doc.css_first('dd[itemprop="legalStatusIfi"] [itemprop="status"]')) or one('[itemprop="ifiStatus"]')
    front = f"{title}. {abstract} {claims_all}"
    return {
        "id": pub, "title": title[:300], "abstract": abstract[:2500],
        "claim1": " ".join((indep[0] if indep else claims_all).split()[:350]),
        "claims_more": [" ".join(c.split()[:90]) for c in indep[1:4]],
        "background": _background(desc, full),
        "standards": find_standards(front, full),
        "assignee": one('dd[itemprop="assigneeCurrent"]') or one('dd[itemprop="assigneeOriginal"]') or "Not recorded",
        "priority": one('time[itemprop="priorityDate"]')[:10], "filing": one('time[itemprop="filingDate"]')[:10],
        "published": one('time[itemprop="publicationDate"]')[:10], "status": status or "Not recorded",
        "expiry": (_v(doc.css_first('dd[itemprop="legalStatusIfi"] [itemprop="expiration"]')) or one('[itemprop="ifiExpiration"]'))[:10],
        "cpcs": [list(c) for c in cpcs[:8]], "cited_by": len(fwd), "family": sorted(fam)[:80],
        "links": {"similar": _rows(doc, "similarDocuments"), "forward": fwd[:80], "backward": bwd[:60]},
        "url": BASE.format(pub), "depth": "full" if (claims or full) else "abstract",
    }


# ---------------------------------------------------------------- fetching
class Reader:
    """Shared, polite client: few workers, a small gap between requests, and a circuit breaker."""

    def __init__(self, get=None):
        self._http = None if get else httpx.Client(headers={"User-Agent": UA, "Accept-Language": "en"}, timeout=25, follow_redirects=True)
        self._get = get or (lambda url: self._http.get(url))
        self._lock = threading.Lock()
        self._next = 0.0
        self.gap = 0 if get else 0.35
        self.refusals = 0

    def _wait(self):
        with self._lock:
            now = time.monotonic()
            at = max(now, self._next)
            self._next = at + self.gap
        time.sleep(max(0, at - now))

    def fetch(self, num: str) -> dict:
        last = "not found"
        for pid in candidates(num):
            for attempt in range(3):
                if self.refusals >= 8:
                    raise Blocked("Google Patents is refusing requests from this server right now. Try again later or use a smaller set.")
                self._wait()
                try:
                    r = self._get(BASE.format(pid))
                except httpx.HTTPError as e:
                    last = type(e).__name__
                    continue
                if r.status_code in (429, 503):
                    self.refusals += 1
                    last = f"busy ({r.status_code})"
                    if self.gap:
                        time.sleep(4 * (attempt + 1))
                    continue
                if r.status_code == 200 and "publicationNumber" in r.text:
                    self.refusals = 0
                    return parse(r.text, pid)
                last = f"HTTP {r.status_code}"
                break
        raise NotFound(f"{num}: {last}")

    def fetch_many(self, nums: list[str], on_done=None) -> tuple[list[dict], list[str]]:
        ok, failed = {}, []

        def work(n):
            try:
                return n, self.fetch(n), None
            except Exception as e:  # noqa: BLE001
                return n, None, str(e) if isinstance(e, (NotFound, Blocked)) else f"{n}: {type(e).__name__}"
        with ThreadPoolExecutor(WORKERS) as ex:
            for n, rec, err in ex.map(work, nums):
                if rec:
                    ok[n] = rec
                else:
                    failed.append(err)
                if on_done:
                    on_done(len(ok))
        return [ok[n] for n in nums if n in ok], failed


def one_per_family(recs: list[dict]) -> tuple[list[dict], int]:
    """Count an invention once: merge members of one family, keeping the best-documented, newest grant."""
    parent = list(range(len(recs)))

    def root(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i
    owner: dict[str, int] = {}
    for i, r in enumerate(recs):
        for k in {base_no(r["id"]), *r.get("family", [])}:
            if k in owner:
                parent[root(i)] = root(owner[k])
            else:
                owner[k] = i
    groups: dict[int, list[dict]] = {}
    for i, r in enumerate(recs):
        groups.setdefault(root(i), []).append(r)
    out = []
    for g in groups.values():
        best = max(g, key=lambda r: (r["depth"] == "full", bool(re.search(r"B\d?$", r["id"])), r.get("published") or ""))
        # an invention's activity date is its first filing in the set, not its latest continuation
        dates = [r["filing"] for r in g if r.get("filing")]
        out.append({**best, "filing": min(dates) if dates else best.get("filing", ""), "merged": [r["id"] for r in g if r is not best]})
    return out, len(recs) - len(out)
