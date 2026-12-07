"""Written insight for every chart, the opportunity briefs, the summary and the conclusion."""
from __future__ import annotations

import json

from . import llm
from .analyze import QUADS

CHARTS = ("quadrant", "problem_solution", "tech_tech", "tech_app", "tech_standard", "trend", "owner_tech")
VERDICTS = ("pursue", "investigate", "likely blocked by physics or cost", "likely covered elsewhere")
pct = lambda x: f"{x * 100:+.0f}%"  # noqa: E731


def _cells(m, top=3):
    flat = [(len(c), m["rows"][i], m["cols"][j]) for i, row in enumerate(m["cells"]) for j, c in enumerate(row) if c and (not m["sym"] or j > i)]
    return sorted(flat, key=lambda x: -x[0])[:top]


def rules(a: dict) -> dict:
    T, M, g = a["themes"]["technologies"]["items"], a["matrices"], a["gaps"]
    quad = {q: [t["name"] for t in T if t["quad"] == q and t["n"]] for q in QUADS}
    say = lambda xs: ", ".join(xs[:4]) or "none"  # noqa: E731
    out = {}

    def block(key, headline, findings, so):
        out[key] = {"headline": headline, "findings": [f for f in findings if f], "so_what": so}
    block("quadrant", f"{len(quad['whitespace'])} of {len(T)} technologies are small but growing faster than the field.",
          [f"Whitespace: {say(quad['whitespace'])}.", f"Highly crowded: {say(quad['crowded'])}.", f"Less crowded, slowing: {say(quad['cooling'])}.", f"Niche: {say(quad['niche'])}."],
          "Start scouting in the whitespace group. In the crowded group, plan for a freedom-to-operate review early.")
    for key, what in (("problem_solution", "problem and solution"), ("tech_tech", "technology"), ("tech_app", "technology and application")):
        c, gg = _cells(M[key]), [x for x in g if x["matrix"] == key]
        block(key, f"The densest {what} pair is {c[0][1]} with {c[0][2]} ({c[0][0]} inventions)." if c else "No pairs were found.",
              [f"{n} inventions combine {x} with {y}." for n, x, y in c[1:]] + [f"Gap: {x['a']} with {x['b']}. Expected about {x['expected']}, found {x['observed']} ({x['confidence']} signal)." for x in gg[:3]],
              "Check each gap against a full search before treating it as open." if gg else "No pair here is clearly under-served in this sample.")
    c = _cells(M["tech_standard"], 4)
    quiet = [t["name"] for t, row in zip(T, M["tech_standard"]["cells"]) if t["n"] and not any(row)]
    block("tech_standard", f"{c[0][1]} with {c[0][2]} is the most standards-heavy pair ({c[0][0]} inventions)." if c else "These patents cite almost no technical standards.",
          [f"{x} with {y}: {n} inventions." for n, x, y in c[1:]] + ([f"No standard is cited in: {say(quiet)}."] if quiet else []),
          "A citation does not make a patent standard-essential. Use this to see where interoperability rules already shape designs.")
    up = sorted((t for t in T if t["n"]), key=lambda t: -t["growth"])
    block("trend", f"Filings across the set are changing by {pct(a['field']['growth'])} a year.",
          ([f"Fastest growth: {up[0]['name']} ({pct(up[0]['growth'])} a year).", f"Slowest: {up[-1]['name']} ({pct(up[-1]['growth'])} a year)."] if up else []) + [f"{a['field']['series'][5]} filings are newer than the 18-month publication delay and are left out of every growth figure."],
          "Treat growth based on fewer than five filings as a hint only.")
    o = a["owners"]
    block("owner_tech", f"The top three owners hold {a['top3_share'] * 100:.0f}% of the set." if o else "Owners are not recorded.",
          [f"{n}: {k} inventions." for n, k in o[:3]] + [f"{a['owner_count']} different owners in total."], "Blank cells in a strong owner's row show where that competitor is not filing.")
    ops = [{"gap_id": x["id"], "name": f"{x['a']} + {x['b']}", "verdict": "not reviewed by AI",
            "why_open": f"Both sides are active, but only {x['observed']} of an expected {x['expected']} inventions combine them.", "hypothesis": "", "first_experiment": "", "obstacles": "", "nearest": x["near"]} for x in g]
    names = [x["name"] for x in ops[:3]]
    return {"engine": "rule-based engine", "charts": out, "opportunities": ops,
            "summary": [f"The set holds {a['n']} inventions from {a['owner_count']} owners.", out["quadrant"]["headline"], f"{a['gap_count']} combinations look under-served with a moderate or strong signal."],
            "conclusion": (f"The strongest leads are {'; '.join(names)}." if names else "No clear gap stands out in this set. A larger set would give a sharper picture.") + " These are statistical leads from a sample. Confirm each one with a full search and an engineering review.",
            "next_steps": ["Run the linked patent search for each lead and read the nearest patents.", "Ask a domain engineer whether each empty combination is technically possible.", "Re-run with a larger set on the best lead."]}


def _payload(a, recs):
    def mat(m):
        return [f"{m['rows'][i]}: " + ", ".join(f"{m['cols'][j]}={len(c)}" for j, c in enumerate(row) if c and (not m["sym"] or j > i)) for i, row in enumerate(m["cells"])]
    th = lambda d: [f"{t['name']}: {t['n']} inventions, growth {pct(t['growth'])}/yr, {QUADS[t['quad']]}, {t['owners']} owners, top {t['top_owner']} {t['top_share'] * 100:.0f}%, yearly {t['series'][:5]}{' (thin data)' if t['thin'] else ''}" for t in a["themes"][d]["items"]]  # noqa: E731
    return json.dumps({"inventions": a["n"], "owners": a["owners"], "field_growth_per_year": pct(a["field"]["growth"]), "field_yearly": a["field"]["series"][:5], "windows": a["windows"],
                       **{d: th(d) for d in a["themes"]}, **{k: mat(m) for k, m in a["matrices"].items()}}, ensure_ascii=False)


def write(a: dict, recs: list[dict], topic: str, sampled: str) -> dict:
    """AI insight; raises LLMError so the caller can fall back to rules()."""
    by = {r["id"]: r for r in recs}
    base = rules(a)
    data = _payload(a, recs)
    gaps = [{"gap_id": g["id"], "pair": [g["a"], g["b"]], "found": g["observed"], "expected": g["expected"], "signal": g["confidence"], "growth": [pct(g["a_growth"]), pct(g["b_growth"])],
             "hits_in_full_search": g.get("external"), "nearest": [{"id": i, "owner": by[i]["assignee"], "title": by[i]["title"], "how": by[i]["why"], "claim": " ".join(by[i]["claim1"].split()[:60])} for i in g["near"] if i in by]} for g in a["gaps"]]
    ctx = f"Field: {topic}. Sample: {a['n']} inventions (one per family), {sampled}."
    ops = llm.ask(f"""{ctx}
Each item below is a combination that is rarer than chance although both sides are active. For each, judge as an R&D engineer whether it is a real opening. Many are empty for a good reason (physics, cost, no need): say so plainly. If hits_in_full_search is large, it is probably covered elsewhere.
verdict is one of {list(VERDICTS)}.
<json>[{{"gap_id": "...", "name": "max 8 words", "verdict": "...", "why_open": "max 45 words: the technical or market reason nobody is there", "hypothesis": "max 45 words: a specific technical concept that could fill it, naming mechanism and materials or components", "first_experiment": "max 35 words: cheapest test, with the metric to measure and a pass threshold to set", "obstacles": "max 30 words", "nearest": ["publication numbers from the item to read first"]}}]</json>
Order from most to least promising.
ITEMS
{json.dumps(gaps, ensure_ascii=False)}""", deep=True, max_tokens=9000) if gaps else []
    good = []
    ids = {g["id"] for g in a["gaps"]}
    for o in ops if isinstance(ops, list) else []:
        if isinstance(o, dict) and o.get("gap_id") in ids:
            ids.discard(o["gap_id"])
            good.append({**{k: str(o.get(k) or "")[:500] for k in ("gap_id", "name", "why_open", "hypothesis", "first_experiment", "obstacles")},
                         "verdict": o.get("verdict") if o.get("verdict") in VERDICTS else "investigate", "nearest": [i for i in o.get("nearest") or [] if i in by][:4]})
    good += [o for o in base["opportunities"] if o["gap_id"] in ids]
    d = llm.ask(f"""{ctx}
Write the insight text for a whitespace dashboard. Every claim must follow from DATA. Quote counts. Say what the pattern means technically for someone choosing a project, not what the chart looks like.
Quadrants: Whitespace = few patents and growing faster than the field. Niche = few and not growing faster. Highly crowded = many and growing faster. Less crowded = many but slowing relative to the field.
Themes marked (thin data) or with fewer than 5 inventions are hints only: never build a headline, conclusion or recommendation on them.
Never call confidence high: this is a sample. Unless the sample came from EPO search, owner counts reflect how the set was grown, so describe owners as "in this set" and never as market dominance.
tech_standard counts patents that mention a standard; that is not a claim of essentiality.
<json>{{"charts": {{{", ".join(f'"{c}": {{"headline": "max 22 words", "findings": ["3-4 items, max 32 words each"], "so_what": "max 35 words: what an R&D lead should do"}}' for c in CHARTS)}}},
"summary": ["4-5 sentences for an executive, most important first"], "conclusion": "70-120 words: where the whitespace is, where not to go, how sure we are", "next_steps": ["3-5 concrete actions, max 25 words each"]}}</json>
OPPORTUNITIES ALREADY JUDGED
{json.dumps([{k: o[k] for k in ("name", "verdict", "why_open")} for o in good], ensure_ascii=False)}
DATA
{data}""", deep=True, max_tokens=9000)
    charts = {}
    for c in CHARTS:
        x = (d.get("charts") or {}).get(c) or {}
        charts[c] = {"headline": str(x["headline"])[:250], "findings": [str(f)[:350] for f in x.get("findings") or []][:4], "so_what": str(x.get("so_what") or "")[:350]} if x.get("headline") else base["charts"][c]
    lst = lambda k: [str(s)[:450] for s in d.get(k) or []][:6] if isinstance(d.get(k), list) else base[k]  # noqa: E731
    return {"engine": llm.label(), "charts": charts, "opportunities": good, "summary": lst("summary"), "conclusion": str(d.get("conclusion") or base["conclusion"])[:1500], "next_steps": lst("next_steps")}
