"""All the numbers: matrices, filing momentum, quadrants and ranked gaps. Deterministic, no AI.

Dates: applications publish about 18 months after first filing, so the newest filings are invisible. Momentum
therefore uses the last five COMPLETE 12-month filing windows, ending 18 months before today.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from datetime import date, timedelta
from statistics import median
from urllib.parse import quote

QUADS = {
    "whitespace": "Whitespace", "niche": "Niche", "crowded": "Highly crowded", "cooling": "Less crowded",
}


def cutoff(today=None) -> date:
    return (today or date.today()) - timedelta(days=548)


def window(filing: str, end: date) -> int | None:
    """0..4 = oldest..newest complete window, 5 = not fully published yet, None = older or unknown."""
    try:
        d = date.fromisoformat(filing[:10])
    except (ValueError, TypeError):
        return None
    if d > end:
        return 5
    k = 4 - int((end - d).days // 365.25)
    return k if k >= 0 else None


def growth(c: list[int]) -> float:
    """Filings gained per year as a share of the yearly average, pulled towards 0 when there is little data."""
    n = sum(c)
    if not n:
        return 0.0
    slope = sum((i - 2) * v for i, v in enumerate(c)) / 10
    return slope / (n / 5) * n / (n + 4)


def poisson_le(k: int, lam: float) -> float:
    t = s = math.exp(-lam)
    for i in range(1, k + 1):
        t *= lam / i
        s += t
    return min(1.0, s)


def owner(a: str) -> str:
    a = re.sub(r"[,.]", " ", a or "")
    a = re.sub(r"\b(inc|llc|ltd|corp|corporation|co|company|limited|gmbh|ag|sa|kk|kabushiki kaisha|plc|lp|bv|nv|se|kg|the)\b", " ", a, flags=re.I)
    a = re.sub(r"\s+", " ", a).strip(" &")
    return (a.title() if a.isupper() and len(a) > 5 else a) or "Not recorded"


def _matrix(recs, rows, cols, rk, ck, sym=False):
    """rk/ck: record -> list of indexes."""
    cell = [[[] for _ in cols] for _ in rows]
    for r in recs:
        for i in rk(r):
            for j in ck(r):
                cell[i][j].append(r["id"])
    return {"rows": rows, "cols": cols, "cells": cell, "sym": sym}


def analyze(recs: list[dict], cats: dict, topic_terms: list[str], today=None) -> dict:
    end, N = cutoff(today), len(recs)
    win = {r["id"]: window(r["filing"], end) for r in recs}
    own = {r["id"]: owner(r["assignee"]) for r in recs}
    tg = lambda d: (lambda r: r["tags"][d])  # noqa: E731
    names = {d: [c["name"] for c in cats[d]] for d in cats}

    def series(ids):
        c = [0] * 6
        for i in ids:
            if win[i] is not None:
                c[win[i]] += 1
        return c
    field = series([r["id"] for r in recs])
    field_g = growth(field[:5])

    themes = {}
    for d in cats:
        rows = []
        for i, name in enumerate(names[d]):
            ids = [r["id"] for r in recs if i in r["tags"][d]]
            s = series(ids)
            oc = Counter(own[x] for x in ids if own[x] != "Not recorded")
            rows.append({"name": name, "def": cats[d][i]["def"], "n": len(ids), "share": len(ids) / N if N else 0, "series": s, "growth": round(growth(s[:5]), 3),
                         "owners": len(oc), "top_owner": oc.most_common(1)[0][0] if oc else "", "top_share": oc.most_common(1)[0][1] / len(ids) if oc else 0,
                         "thin": sum(s[:5]) < 5, "ids": ids})
        live = [t["n"] for t in rows if t["n"]]
        mid = median(live) if live else 0
        for t in rows:
            dense, rising = t["n"] > mid, t["growth"] > field_g
            t["quad"] = ("crowded" if rising else "cooling") if dense else ("whitespace" if rising else "niche")
        themes[d] = {"items": rows, "mid": mid}

    mats = {
        "problem_solution": _matrix(recs, names["problems"], names["solutions"], tg("problems"), tg("solutions")),
        "tech_tech": _matrix(recs, names["technologies"], names["technologies"], tg("technologies"), tg("technologies"), True),
        "tech_app": _matrix(recs, names["technologies"], names["applications"], tg("technologies"), tg("applications")),
    }
    sc = Counter(s for r in recs for s in r["standards"])
    stds = [s for s, _ in sc.most_common(12)]
    mats["tech_standard"] = _matrix(recs, names["technologies"], stds, tg("technologies"), lambda r: [stds.index(s) for s in r["standards"] if s in stds])
    front = {(r["id"], s) for r in recs for s, v in r["standards"].items() if v["front"]}
    mats["tech_standard"]["strong"] = [[sum((i, s) in front for i in c) for s, c in zip(stds, row)] for row in mats["tech_standard"]["cells"]]
    oc = Counter(own[r["id"]] for r in recs if own[r["id"]] != "Not recorded")
    tops = [o for o, _ in oc.most_common(10)]
    mats["owner_tech"] = _matrix(recs, tops, names["technologies"], lambda r: [tops.index(own[r["id"]])] if own[r["id"]] in tops else [], tg("technologies"))

    # ---- gaps: both sides are active, yet far fewer patents combine them than chance would give
    gaps = []
    for key, rd, cd in (("problem_solution", "problems", "solutions"), ("tech_app", "technologies", "applications"), ("tech_tech", "technologies", "technologies")):
        m = mats[key]
        m["gap"] = [[0] * len(m["cols"]) for _ in m["rows"]]
        R, C = themes[rd]["items"], themes[cd]["items"]
        total = sum(len(c) for row in m["cells"] for c in row) if key != "tech_tech" else 0
        rs, cs = [sum(map(len, row)) for row in m["cells"]], [sum(len(row[j]) for row in m["cells"]) for j in range(len(m["cols"]))]
        if key == "tech_tech":  # co-occurrence: compare with the overall pairing rate between technologies
            k = len(R)
            pairs = sum(len(m["cells"][i][j]) for i in range(k) for j in range(i + 1, k))
            base = sum(R[i]["n"] * R[j]["n"] for i in range(k) for j in range(i + 1, k)) or 1
        for i, a in enumerate(R):
            for j, b in enumerate(C):
                if key == "tech_tech" and j <= i:
                    continue
                o = len(m["cells"][i][j])
                e = a["n"] * b["n"] * pairs / base if key == "tech_tech" else (rs[i] * cs[j] / total if total else 0)
                if e < 1 or o > 0.5 * e:
                    continue
                p = poisson_le(o, e)
                mom = (a["growth"] + b["growth"]) / 2 - field_g
                strength = max(0, min(1, (0.4 - p) / 0.38))
                momentum = max(0, min(1, 0.5 + mom * 2))
                activity = min(1, min(a["n"], b["n"]) / max(1, 0.25 * N))
                openness = 1 - max(a["top_share"], b["top_share"])
                score = round(45 * strength + 25 * momentum + 15 * activity + 15 * openness)
                near = sorted((r for r in recs if i in r["tags"][rd] or j in r["tags"][cd]),
                              key=lambda r: (-(i in r["tags"][rd]) - (j in r["tags"][cd]), -(win[r["id"]] if win[r["id"]] is not None else -1), -r["cited_by"]))
                first = [r["id"] for r in near if i in r["tags"][rd]][:2] + [r["id"] for r in near if j in r["tags"][cd]][:2]
                ts = [cats[rd][i]["terms"], cats[cd][j]["terms"]]
                q = "&".join("q=" + quote("(" + " OR ".join(f'"{t}"' for t in x) + ")") for x in ([topic_terms] if topic_terms else []) + ts)
                gaps.append({"id": f"{key}:{i}:{j}", "matrix": key, "row": i, "col": j, "a": a["name"], "b": b["name"], "observed": o, "expected": round(e, 1), "p": round(p, 3),
                             "confidence": "strong" if p < 0.05 else "moderate" if p < 0.15 else "weak", "score": score,
                             "parts": {"gap": round(45 * strength), "momentum": round(25 * momentum), "activity": round(15 * activity), "openness": round(15 * openness)},
                             "a_growth": a["growth"], "b_growth": b["growth"], "near": list(dict.fromkeys(first)), "terms": ts, "check_url": f"https://patents.google.com/?{q}"})
    gaps.sort(key=lambda g: -g["score"])
    picked, used = [], Counter()
    for g in gaps:  # keep the shortlist varied
        if used[g["a"]] < 2 and used[g["b"]] < 2 and used[g["matrix"]] < 4:
            picked.append(g)
            used.update([g["a"], g["b"], g["matrix"]])
        if len(picked) == 8:
            break
    for g in gaps:
        level = 2 if g in picked else 1 if g["confidence"] != "weak" else 0
        mats[g["matrix"]]["gap"][g["row"]][g["col"]] = level
        if g["matrix"] == "tech_tech":
            mats["tech_tech"]["gap"][g["col"]][g["row"]] = level
    labels = []
    for k in range(5):
        a, b = end - timedelta(days=round(365.25 * (5 - k)) - 1), end - timedelta(days=round(365.25 * (4 - k)))
        labels.append(f"{a:%b %y} to {b:%b %y}")
    live = sum(1 for r in recs if re.search(r"active|granted|force", r["status"], re.I))
    return {"n": N, "themes": themes, "matrices": mats, "gaps": picked, "gap_count": sum(g["confidence"] != "weak" for g in gaps), "field": {"series": field, "growth": round(field_g, 3)},
            "windows": labels, "cutoff": end.isoformat(), "owners": oc.most_common(10), "owner_count": len(oc), "active": live,
            "top3_share": sum(c for _, c in oc.most_common(3)) / N if N else 0}
