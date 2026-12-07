"""Find starting patents in the USPTO Official Gazette (public, official, no key).

Each weekly issue has one small index file listing every granted US patent by CPC class. AI names the classes for
a technology; the patents, titles and claims then come from USPTO, and AI only judges which titles are on topic.
"""
from __future__ import annotations

import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import httpx

from . import llm
from .patents import UA

BASE = "https://patentsgazette.uspto.gov/week{:02d}/OG/"
CPC = re.compile(r"^([A-HY]\d\d[A-Z])\s*(\d{1,4})(?:/(\d{2,6}))?$")


class Gazette:
    cache: dict[int, dict] = {}  # week -> parsed index, shared by all runs

    def __init__(self, get=None, gap=0.08):
        self.http = None if get else httpx.Client(headers={"User-Agent": UA}, timeout=20, follow_redirects=True)
        self.get = get or (lambda u: self.http.get(u))
        self.gap, self.next, self.lock = (0 if get else gap), 0.0, threading.Lock()

    def _text(self, url) -> str | None:
        with self.lock:
            now = time.monotonic()
            at = max(now, self.next)
            self.next = at + self.gap
        time.sleep(max(0, at - now))
        try:
            r = self.get(url)
            return r.text if r.status_code == 200 else None
        except httpx.HTTPError:
            return None

    def week(self, w: int) -> dict | None:
        """{"date", "folder", "sub": {"H01M10/0562": [numbers]}}"""
        old = self.cache.get(w)
        if old and old["at"] > time.time() - 86400:
            return old
        t = self._text(BASE.format(w) + "classification.html")
        if not t:
            return None
        var = lambda n: (re.search(rf'var {n}\s*=\s*"([^"]*)"', t) or [None, ""])[1]  # noqa: E731
        sub = {}
        for part in var("patentCpcSubgroup2ListString").split(";"):
            m = re.match(r"^([A-HY]\d\d[A-Z])_(\d+)-(\d+)/([\d,]+)$", part)
            if m:
                sub[f"{m[1]}{m[2]}/{m[3]}"] = [x for x in m[4].split(",") if x]
        if not sub:
            return None
        self.cache[w] = {"date": var("IssueDate"), "folder": var("strHtmlFolder"), "sub": sub, "at": time.time()}
        return self.cache[w]

    def entry(self, w: int, num: str) -> dict | None:
        i = self.cache[w]
        t = self._text(f"{BASE.format(w)}{i['folder']}/US{num}-{i['date']}.html")
        if not t:
            return None
        plain = lambda s: re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", s or "")).strip()  # noqa: E731
        title = re.search(r"text-transform: uppercase\"?>(.*?)</td>", t, re.S)
        claim = re.search(r'class="claim_text_root">(.*?)</td>', t, re.S)
        return {"num": num, "title": plain(title[1] if title else ""), "claim": plain(claim[1] if claim else "")[:1500]} if title else None


def classes_for(topic: str) -> dict:
    d = llm.ask(f"""A patent searcher needs the Cooperative Patent Classification (CPC) places where inventions on this technology get their FIRST classification: {topic!r}
Give 8 to 12 CPC subgroups. Cover the different ways the technology is classified: the product, its material, its manufacture and its use. Correct obvious spelling mistakes.
<json>{{"cpc": ["H01M10/0562"], "terms": ["8-14 lower-case phrases of 1-3 words that an on-topic title or claim would contain: synonyms, abbreviations written out, key components"]}}</json>""", max_tokens=3000)
    cpc = []
    for c in d.get("cpc") or []:
        m = CPC.match(str(c).strip().upper())
        if m:
            cpc.append((f"{m[1]}{m[2]}/", m[3] or ""))
    return {"cpc": list(dict.fromkeys(cpc))[:12], "terms": [str(t).lower().strip() for t in d.get("terms") or [] if str(t).strip()][:14]}


def judge(topic: str, texts: list[str], titles_only=False) -> list[int]:
    """Indexes of the texts (titles, or title and claim) that are really about the topic, best first."""
    rows = "\n".join(f"{i + 1}. {t}" for i, t in enumerate(texts))
    d = llm.ask(f"""Technology: {topic!r}
{"These are titles only, and the full patent is checked later. Pick every one that could plausibly belong to this technology, including components, materials, processes and uses. Leave out only those that are clearly about something else." if titles_only else "Which of these patents belong to it? Accept a component, material, process, use or variant of the technology. If the technology joins two subjects, the patent should touch both, though one may be only implied. Reject ones that only share a word."}
<json>[line numbers of the on-topic patents, best match first]</json>

{rows}""", max_tokens=3000)
    out = []
    for x in d if isinstance(d, list) else []:
        m = re.match(r"^\s*(\d+)", str(x))
        if m and 0 < int(m[1]) <= len(texts) and int(m[1]) - 1 not in out:
            out.append(int(m[1]) - 1)
    return out


def find(topic: str, note, gaz: Gazette | None = None, want=45) -> dict:
    gaz = gaz or Gazette()
    note("Choosing patent classes for this technology")
    c = classes_for(topic)
    if not c["cpc"]:
        raise llm.LLMError("The AI did not return any patent classes")
    tw = [w for w in re.findall(r"[a-z0-9]{3,}", topic.lower()) if w not in ("for", "and", "the", "with", "using", "system", "systems", "method", "device")]

    def score(e):
        title, text = e["title"].lower(), (e["title"] + " " + e["claim"]).lower()
        return sum(2 + 2 * (t in title) for t in c["terms"] if t in text) + sum(1.5 + 1.5 * (w.rstrip("s") in title) for w in tw if w.rstrip("s") in text)
    seen, good = {}, []
    for step, start in enumerate((1, 3, 2)):  # every 4th week, then the weeks in between
        note("Searching the USPTO Gazette" + (" again, more widely" if step else ""))
        weeks = list(range(start, 53, 4))
        with ThreadPoolExecutor(4) as ex:
            got = dict(zip(weeks, ex.map(gaz.week, weeks)))
        lanes = [[] for _ in c["cpc"]]  # one lane per class, so no single class fills the list
        for w, i in got.items():
            for key, nums in (i or {"sub": {}})["sub"].items():
                for k, (main, sub) in enumerate(c["cpc"]):
                    if key.startswith(main):
                        s = key[len(main):]
                        near = 0 if s == sub else 1 if sub and s != "00" and (s.startswith(sub[:3]) or sub.startswith(s)) else 2
                        lanes[k] += [(near, w, n) for n in nums]
        for lane in lanes:
            lane.sort(key=lambda x: x[0])
        picks, used = [], set(seen)
        for turn in range(max(map(len, lanes), default=0)):
            for lane in lanes:
                if turn < len(lane) and lane[turn][2] not in used and len(picks) < 220:
                    used.add(lane[turn][2])
                    picks.append(lane[turn][1:])
        rank = picks
        with ThreadPoolExecutor(5) as ex:
            for e in ex.map(lambda x: gaz.entry(*x), picks):
                if e:
                    seen[e["num"]] = e
        ranked = sorted((e for e in seen.values() if e["num"] not in good and score(e) > 0), key=score, reverse=True)[:90]
        print("gazette", c["cpc"], "weeks", sum(bool(v) for v in got.values()), "in class", len(rank), "read", len(seen), "scored", len(ranked), flush=True)
        if ranked:
            note("AI is checking which patents are on topic")
            good += [ranked[i]["num"] for i in judge(topic, [e["title"] + " | " + " ".join(e["claim"].split()[:45]) for e in ranked])]
        if len(good) >= 30:
            break
    print("gazette on topic", len(good), flush=True)
    return {"numbers": ["US" + n for n in good[:want]], "terms": c["terms"]}
