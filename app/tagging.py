"""Read each patent and tag it with problems, solutions, technologies and applications.

Evidence rule (kept strictly separate, two different AI reads):
  problems, solutions, applications <- title, abstract, claims and background
  technologies                      <- title, abstract and claims only
"""
from __future__ import annotations

import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from . import llm
from .search import STOP, words

DIMS = ("problems", "solutions", "technologies", "applications")


def _clip(t, n):
    return " ".join((t or "").split()[:n])


def _front(r, claim=120):
    return f"[{r['id']}] {r['title']}\nAbstract: {_clip(r['abstract'], 110)}\nClaim: {_clip(r['claim1'], claim)}" + "".join(f"\nOther claim: {_clip(c, 35)}" for c in r["claims_more"][:2])


def _deep(r):
    return f"{_front(r, 90)}\nBackground: {_clip(r['background'], 230)}"


# ---------------------------------------------------------------- AI
def _taxonomy(recs, topic, kind):
    n = len(recs)
    lo, hi = (5, 7) if n < 40 else (7, 10) if n < 90 else (8, 12)
    step = max(1, n / 70)
    sample = [recs[int(i * step)] for i in range(min(n, 70)) if int(i * step) < n]
    if kind == "ps":
        body = "\n\n".join(f"{r['title']}\nAbstract: {_clip(r['abstract'], 60)}\nBackground: {_clip(r['background'], 110)}" for r in sample)
        spec = f""""problems": [{lo}-{hi} technical problems these patents try to solve], "solutions": [{lo}-{hi} solution mechanisms they use], "applications": [{max(4, lo - 1)}-{hi - 1} end uses or industries]"""
        rule = "A problem is a technical shortcoming (for example 'Dendrite growth at high current'), never a topic. Applications are the products or industries where the invention is used. A solution is a mechanism (for example 'Graded interface coating'), never a benefit."
    else:
        body = "\n\n".join(f"{r['title']}\nAbstract: {_clip(r['abstract'], 70)}\nClaim: {_clip(r['claim1'], 60)}" for r in sample)
        spec = f""""topic": "2-6 word name of the field", "topic_terms": [2-3 search phrases for the whole field], "technologies": [{lo}-{hi} technology building blocks]"""
        rule = "Technologies are sub-technologies or components an engineer would name a team after. Do not use the whole field as a category."
    return llm.ask(f"""Build the category list for a whitespace analysis of {n} patents{f' on {topic!r}' if topic else ''}.
{rule}
Categories must be specific to this field, distinct from each other, at a similar level of detail, and each should fit several patents (roughly 5% to 45%).
Each category: {{"name": "2-5 words, sentence case", "def": "max 18 words", "terms": ["2-3 short phrases that such patents use in a title or abstract"]}}
Return <json>{{{spec}}}</json>

PATENTS
{body}""", deep=True, max_tokens=8000)


def _tag(recs, cats, dims, text):
    guide = "\n".join(f"{d.upper()}\n" + "\n".join(f"{d[0].upper()}{i + 1} {c['name']}: {c['def']}" for i, c in enumerate(cats[d])) for d in dims)
    keys = ", ".join(f'"{d}": [codes]' for d in dims)
    extra = ', "why": "max 22 words: the problem and how this patent solves it"' if "problems" in dims else ', "off_topic": true only if unrelated to the field'
    out = {}

    def work(batch):
        d = llm.ask(f"""Tag each patent with the codes below. Use only the text given for that patent.
{rule}
{guide}

Return <json>[{{"id": "publication number", {keys}{extra}}}, one per patent]</json>

PATENTS
""" + "\n\n".join(text(r) for r in batch), max_tokens=5000)
        return d if isinstance(d, list) else d.get("patents", [])
    rule = ("Give every technology that is a real element of the claims or abstract, usually 1 to 3 codes (4 at most). Most inventions combine technologies, and the analysis depends on seeing the combinations. Use [] only when none fits."
            if dims == ("technologies",) else "Give 1 or 2 codes per list (3 at most), only where the patent is really about it. Use [] when none fits. Judge what is claimed, not passing mentions.")
    batches = [recs[i:i + 10] for i in range(0, len(recs), 10)]

    def safe(batch):
        for attempt in range(2):
            try:
                return work(batch)
            except llm.LLMError:
                if attempt:
                    return []
    with ThreadPoolExecutor(4 if llm.provider() == "claude" else 2) as ex:
        for rows in ex.map(safe, batches):
            for row in rows:
                if not isinstance(row, dict):
                    continue
                tags = {}
                for d in dims:
                    idx = [int(str(c)[1:]) - 1 for c in row.get(d) or [] if re.match(rf"^{d[0].upper()}\d+$", str(c))]
                    tags[d] = sorted({i for i in idx if 0 <= i < len(cats[d])})[:4]
                out[str(row.get("id"))] = {**tags, "why": str(row.get("why") or "")[:260], "off_topic": row.get("off_topic") is True}
    return out


def _clean(items):
    out = []
    if isinstance(items, dict):  # {"Name": {...}} or {"Name": "definition"}
        items = [{"name": k, **(v if isinstance(v, dict) else {"def": v})} for k, v in items.items()]
    for c in items if isinstance(items, list) else []:
        if isinstance(c, str):
            c = {"name": c.split(":")[0], "def": c.partition(":")[2].strip()}
        if isinstance(c, dict) and not c.get("name"):
            c = {**c, "name": c.get("category") or c.get("label") or c.get("title")}
        if isinstance(c, dict) and c.get("name"):
            out.append({"name": str(c["name"])[:60], "def": str(c.get("def", ""))[:180], "terms": [str(t)[:50] for t in (c.get("terms") if isinstance(c.get("terms"), list) else [])][:3] or [str(c["name"])]})
    return out[:12]


def tag_ai(recs, topic, note):
    note("AI is reading the patents to define categories", 0.1)

    def lists(kind, dims):
        """Ask up to three times; keep the best version of each list, since a lighter model can return a partial one."""
        best, extra = {d: [] for d in dims}, {}
        for attempt in range(3):
            try:
                d = _taxonomy(recs, topic, kind)
            except llm.LLMError:
                if attempt == 2 and not all(len(v) > 2 for v in best.values()):
                    raise
                continue
            if isinstance(d, list):
                d = next((x for x in d if isinstance(x, dict)), {})
            extra = extra or d
            for k in dims:
                got = _clean(d.get(k))
                if len(got) > len(best[k]):
                    best[k] = got
            if all(len(v) > 2 for v in best.values()):
                break
            print("category lists incomplete", {k: len(v) for k, v in best.items()}, list(d)[:8], flush=True)
        return best, extra
    with ThreadPoolExecutor(2) as ex:
        a, b = ex.submit(lists, "ps", ("problems", "solutions", "applications")), ex.submit(lists, "ta", ("technologies",))
        (a, _), (tech, b) = a.result(), b.result()
    cats = {"problems": a["problems"], "solutions": a["solutions"], "technologies": tech["technologies"], "applications": a["applications"]}
    if any(len(v) < 2 for v in cats.values()):
        raise llm.LLMError("The AI returned too few categories")
    note("AI is tagging problems, solutions and applications", 0.4)
    ps = _tag(recs, cats, ("problems", "solutions", "applications"), _deep)
    note("AI is tagging technologies", 0.75)
    ta = _tag(recs, cats, ("technologies",), _front)
    if len(ta) < 0.7 * len(recs) or len(ps) < 0.7 * len(recs):
        raise llm.LLMError("The AI tagged too few patents")
    kept = []
    for r in recs:
        p, t = ps.get(r["id"], {}), ta.get(r["id"], {})
        if t.get("off_topic"):
            continue
        kept.append({**r, "tags": {d: (t if d == "technologies" else p).get(d, []) for d in DIMS}, "why": p.get("why", "")})
    return cats, kept, str(b.get("topic") or topic)[:80], [str(x)[:60] for x in b.get("topic_terms") or []][:3]


# ---------------------------------------------------------------- rules (no AI key)
PROBLEMS = {
    "Power use and battery life": r"power consumption|energy consumption|battery life|low efficiency|energy loss|waste of energy",
    "Heat build-up": r"overheat|heat generat|heat dissipation|thermal runaway|high temperature|temperature rise",
    "Degradation and short life": r"degrad|deteriorat|corrosi|short(?:er)? (?:life|cycle)|wear|fatigue|cycle life|durab",
    "Cost and complexity": r"costly|expensive|high cost|increas\w+ (?:the )?cost|complex(?:ity)?\b|complicated",
    "Accuracy and noise": r"inaccura|\bnois[ey]|\berrors?\b|false (?:positive|detection)|low accuracy|interference",
    "Delay and throughput": r"latency|\bdelay|slow\b|throughput|bandwidth|time[- ]consuming",
    "Safety risk": r"\bsafety|hazard|\bfire\b|explosion|injur|toxic|short[- ]circuit",
    "Size and weight": r"bulky|miniatur|compact|heavy|large (?:size|volume)|footprint|thickness",
    "Manufacturing and yield": r"mass production|yield|manufactur\w+ (?:difficult|defect)|difficult to (?:manufacture|produce|process)|defects?\b",
    "Security and privacy": r"security|privacy|attack|unauthori[sz]ed|tamper",
    "Weak contact or bonding": r"interfac\w+ resistance|contact resistance|delaminat|adhesi|poor contact|peel",
    "Hard to use": r"inconvenien|user experience|cumbersome|difficult for (?:a |the )?user|discomfort",
}
SOLUTIONS = {
    "Material composition": r"compris\w+ .{0,60}(?:wt ?%|mol ?%|alloy|polymer|oxide|sulfide|compound)|composition|formula",
    "Layer or coating": r"\blayer|coating|\bfilm\b|laminat",
    "Shape and structure": r"housing|groove|protrusion|recess|flange|cavity|bracket|spacer",
    "Control logic": r"controller|control unit|control circuit|threshold|feedback",
    "Machine learning": r"machine learning|neural network|deep learning|trained model|training data",
    "Sensing and monitoring": r"\bsensor|detect(?:or|ing)|monitoring|measur(?:ing|ement)",
    "Process step": r"heating|sinter|anneal|deposit|etching|pressing|mixing|curing|extru",
    "Circuit design": r"transistor|capacitor|inductor|voltage converter|circuitry|amplifier",
    "Signal or data protocol": r"\bpacket|\bmessage|transmit|encod|signal(?:l)?ing",
    "Fluid or thermal path": r"coolant|heat exchanger|heat sink|flow channel|\bfluid|\bpump\b",
    "Cryptography and access": r"encrypt|authenticat|blockchain|\bhash\b|credential",
    "Optical arrangement": r"\blens\b|\blaser|waveguide|optical|light source",
}
APPS = {
    "Automotive and EV": r"vehicle|automo|\bcar\b|driver|electric vehicle", "Consumer electronics": r"smartphone|mobile (?:phone|device|terminal)|wearable|headset|laptop|display device",
    "Medical and health": r"patient|medical|surgical|clinical|therap|diagnos", "Energy and grid": r"power grid|energy storage|solar|photovoltaic|wind turbine|fuel cell",
    "Industrial production": r"factory|industrial|robot|machine tool|production line", "Telecom networks": r"base station|user equipment|wireless network|cellular",
    "Cloud and data centres": r"data cent|server|cloud|virtual machine", "Aerospace and drones": r"aircraft|aerospace|satellite|unmanned aerial|drone",
    "Buildings and home": r"building|household|home appliance|smart home|hvac", "Food and agriculture": r"\bfood|agricult|\bcrop|\bplant growth|livestock",
    "Logistics and retail": r"warehouse|logistic|parcel|retail|supply chain", "Chemicals and materials": r"catalyst|polymeri[sz]|chemical process|resin",
}
BOILER = set("""present invention embodiment disclosure provided provide provides relates claim claims according configured include includes wherein at least one
respective respectively respect predetermined corresponding associated portion part member element element(s) surface side end upper lower inner outer direction
further also may can being second third each other step steps comprise comprises consisting group selected set formed arranged disposed received receiving determine
determining determined generating generate obtain obtaining response plurality disclosed described when such where then than has have had not any all its their these those
it selected more less about over under through during after before wherein thereby capable storing store stored executed execute""".split())


GENERIC = set(words("ray cuk cukα mass weight mole ratio range value amount example number formula following satisfy excellent high low good problem object same general preferably"))


def _phrases(recs, topic="", n=10):
    use = re.compile("|".join(APPS.values()), re.I)  # end uses belong to the application list, not here
    core = set(words(topic))
    df, show, N = Counter(), {}, len(recs)
    per = []
    for r in recs:
        seen = set()
        for chunk in re.split(r"[.,;:()\[\]]", f"{r['title']}. {r['abstract']}. {r['claim1']}".lower()):
            toks = re.findall(r"[a-z][a-z0-9\-]+|\d+", chunk)
            for k in (2, 3):
                for i in range(len(toks) - k + 1):
                    g = toks[i:i + k]
                    if any(t in STOP or t in BOILER or t.isdigit() or len(t) < 3 for t in g):
                        continue
                    key = tuple(words(" ".join(g)))
                    if len(key) == k:
                        seen.add(key)
                        show.setdefault(key, Counter())[" ".join(g)] += 1
        per.append(seen)
        df.update(seen)
    need = max(2, round(0.04 * N))
    cand = sorted((g for g, c in df.items() if need <= c <= 0.5 * N), key=lambda g: -df[g] * (1.35 if len(g) == 3 else 1))[:400]
    wdf = Counter(w for s in per for w in {w for g in s for w in g})
    docs = {g: {i for i, s in enumerate(per) if g in s} for g in cand}
    picked = []
    for g in cand:
        label = show[g].most_common(1)[0][0]
        # skip end uses, verb phrases, and phrases built only from words nearly every patent in the set uses
        if use.search(label) or re.search(r"ing\b|ed\b", label.split()[0]) or set(g) & GENERIC or not any(w not in core and wdf[w] < 0.45 * N for w in g):
            continue
        if all(len(docs[g] & docs[p]) / len(docs[g] | docs[p]) < 0.5 and len(set(g) & set(p)) < min(len(g), len(p)) for p in picked):
            picked.append(g)
        if len(picked) == n:
            break
    return [(show[g].most_common(1)[0][0], docs[g]) for g in picked]


def tag_rules(recs, topic, note):
    note("Tagging patents with the rule-based engine", 0.5)
    cats, hits = {}, {}

    def lex(dim, table, text, top, most):
        rows = []
        for name, rx in table.items():
            c = re.compile(rx, re.I)
            rows.append((name, [len(c.findall(text(r))) for r in recs]))
        rows = sorted((x for x in rows if sum(v > 0 for v in x[1]) >= 2), key=lambda x: -sum(v > 0 for v in x[1]))[:top]
        cats[dim] = [{"name": n, "def": "Matched by key phrases", "terms": [re.sub(r"\W.*", "", n).lower()]} for n, _ in rows]
        hits[dim] = [sorted(sorted((j for j in range(len(rows)) if rows[j][1][i]), key=lambda j: -rows[j][1][i])[:most]) for i in range(len(recs))]
    front = lambda r: f"{r['title']} {r['abstract']} {r['claim1']}"  # noqa: E731
    lex("problems", PROBLEMS, lambda r: front(r) + " " + r["background"], 10, 2)
    lex("solutions", SOLUTIONS, lambda r: front(r) + " " + r["background"], 10, 2)
    lex("applications", APPS, lambda r: front(r) + " " + r["background"], 9, 2)
    ph = _phrases(recs, topic)
    cats["technologies"] = [{"name": p[0].upper() + p[1:], "def": "Recurring phrase in titles, abstracts and claims", "terms": [p]} for p, _ in ph]
    hits["technologies"] = [[j for j, (_, d) in enumerate(ph) if i in d][:4] for i in range(len(recs))]
    kept = [{**r, "tags": {d: hits[d][i] for d in DIMS}, "why": ""} for i, r in enumerate(recs)]
    return cats, kept, topic, [topic] if topic else []


def tag(recs, topic, use_ai, note):
    """Returns cats, records, topic, topic_terms, engine, problem."""
    if use_ai and llm.provider():
        try:
            return (*tag_ai(recs, topic, note), llm.label(), None)
        except Exception as e:  # noqa: BLE001
            return (*tag_rules(recs, topic, note), "rule-based engine", str(e) if isinstance(e, llm.LLMError) else f"AI step failed ({type(e).__name__})")
    return (*tag_rules(recs, topic, note), "rule-based engine", None)
