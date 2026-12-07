"""The downloadable PDF: summary, opportunities, every chart with its insight, and the conclusion."""
from __future__ import annotations

import io
from pathlib import Path
from xml.sax.saxutils import escape

from reportlab.graphics.shapes import Circle, Drawing, Line, Rect, String
from reportlab.lib.colors import HexColor, white
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import KeepTogether, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from .analyze import QUADS

A = Path(__file__).resolve().parent.parent / "assets"
pdfmetrics.registerFont(TTFont("DV", str(A / "DejaVuSans.ttf")))
pdfmetrics.registerFont(TTFont("DVB", str(A / "DejaVuSans-Bold.ttf")))
pdfmetrics.registerFontFamily("DV", normal="DV", bold="DVB", italic="DV", boldItalic="DVB")
INK, MUTE, LINE, GAP = HexColor("#14273d"), HexColor("#5a6878"), HexColor("#d9e0e7"), HexColor("#f2a600")
RAMP = ["#e3effb", "#b6d5f8", "#84b9f3", "#519ced", "#2370cd", "#0f4a96"]
QC = {"whitespace": "#f2a600", "niche": "#8b98a7", "crowded": "#0f4a96", "cooling": "#6aabf1"}
S = lambda n, **k: ParagraphStyle(n, **{"fontName": "DV", "fontSize": 9, "leading": 13.5, "textColor": INK, **k})  # noqa: E731
body, small, cell = S("b"), S("s", fontSize=7.5, leading=10.5, textColor=MUTE), S("c", fontSize=7, leading=8.6)
h1, h2, h3 = S("h1", fontName="DVB", fontSize=20, leading=25), S("h2", fontName="DVB", fontSize=13.5, leading=18, spaceAfter=3), S("h3", fontName="DVB", fontSize=9.5, leading=13)
bullet = S("bl", leftIndent=10, bulletIndent=0, spaceBefore=2)
W = landscape(A4)[0] - 30 * mm
TITLES = {"quadrant": "Opportunity quadrant", "problem_solution": "Problem and solution", "tech_tech": "Technology and technology", "tech_app": "Technology and application",
          "tech_standard": "Technology and standards", "trend": "Filing trend by technology", "owner_tech": "Owners and technologies"}
P = lambda t, s=body, **k: Paragraph(escape(str(t)), s, **k)  # noqa: E731


def _color(v, top):
    return HexColor(RAMP[min(5, int((v / top) * 5.999))]) if v else white


def heat(rows, cols, vals, gap=None, sym=False):
    if not rows or not cols:
        return P("No data for this chart.", small)
    top = max([v for i, r in enumerate(vals) for j, v in enumerate(r) if not (sym and i == j)] or [1]) or 1
    data = [[""] + [P(c, cell) for c in cols]]
    st = [("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("VALIGN", (0, 0), (-1, 0), "BOTTOM"), ("ALIGN", (1, 1), (-1, -1), "CENTER"), ("FONT", (1, 1), (-1, -1), "DV", 8), ("GRID", (1, 1), (-1, -1), 1.5, white),
          ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3), ("LEFTPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 2)]
    for i, r in enumerate(rows):
        line = [P(r, cell)]
        for j, _ in enumerate(cols):
            v, at = vals[i][j], (j + 1, i + 1)
            line.append(str(v) if v else "")
            if sym and i == j:
                st += [("BACKGROUND", at, at, HexColor("#eef1f4")), ("TEXTCOLOR", at, at, MUTE)]
            else:
                st += [("BACKGROUND", at, at, _color(v, top) if v else HexColor("#f6f8fa")), ("TEXTCOLOR", at, at, white if v / top > 0.6 else INK)]
            if gap and gap[i][j] == 2:
                st.append(("BOX", at, at, 1.6, GAP))
        data.append(line)
    first = 40 * mm
    t = Table(data, colWidths=[first] + [min(25 * mm, (W - first) / len(cols))] * len(cols), repeatRows=1, hAlign="LEFT")
    t.setStyle(TableStyle(st))
    return t


def quadrant(a):
    th = a["themes"]["technologies"]
    it = [t for t in th["items"] if t["n"]]
    w, h, pad = W, 285, 30
    d = Drawing(w, h)
    cw = w - pad - 5
    xm = max([t["n"] for t in it] + [th["mid"] * 2, 1]) * 1.12
    fg = a["field"]["growth"]
    ym = max([abs(t["growth"] - fg) for t in it] + [0.1]) * 1.25
    X, Y = (lambda n: pad + cw * n / xm), (lambda g: pad + (h - pad) * ((g - fg) / ym + 1) / 2)  # noqa: E731
    mx, my = X(th["mid"]), Y(fg)
    for x, y, ww, hh, q in ((pad, my, mx - pad, h - my, "whitespace"), (mx, my, pad + cw - mx, h - my, "crowded"), (pad, pad, mx - pad, my - pad, "niche"), (mx, pad, pad + cw - mx, my - pad, "cooling")):
        d.add(Rect(x, y, ww, hh, fillColor=HexColor("#fff7e0" if q == "whitespace" else "#f6f8fa"), strokeColor=white, strokeWidth=2))
        d.add(String(x + 6, (y + hh - 13) if y >= my else y + 7, QUADS[q], fontName="DVB", fontSize=9, fillColor=MUTE))
    placed = []
    for t in sorted(it, key=lambda t: -t["n"]):
        x, y = X(t["n"]), Y(t["growth"])
        d.add(Circle(x, y, 5, fillColor=white if t["thin"] else HexColor(QC[t["quad"]]), strokeColor=HexColor(QC[t["quad"]]), strokeWidth=1.5))
        tw = pdfmetrics.stringWidth(t["name"], "DV", 7.5)
        tx = x + 8 if x + 8 + tw < w else x - 8 - tw
        ty = y - 2.5
        for _ in range(12):
            if all(abs(ty - b) > 9 or tx > c + e or c > tx + tw for c, b, e in placed):
                break
            ty -= 9.5
        placed.append((tx, ty, tw))
        d.add(String(tx, ty, t["name"], fontName="DV", fontSize=7.5, fillColor=INK))
    d.add(String(pad, 10, "Patent density: inventions in the set (line = median)", fontName="DV", fontSize=7.5, fillColor=MUTE))
    d.add(String(w - 5, 10, "Up = growing faster than the field. Hollow = fewer than 5 recent filings", fontName="DV", fontSize=7.5, fillColor=MUTE, textAnchor="end"))
    return d


def insight(x):
    out = [P(x["headline"], h3)] + [Paragraph(escape(f), bullet, bulletText="•") for f in x["findings"]]
    if x["so_what"]:
        out += [Spacer(1, 4), Paragraph("<b>What to do:</b> " + escape(x["so_what"]), body)]
    return out


def build_pdf(run: dict) -> bytes:
    a, ins = run["analysis"], run["insights"]
    by = {r["id"]: r for r in run["records"]}
    gaps = {g["id"]: g for g in a["gaps"]}
    f = [P(f"Whitespace report: {run['topic']}", h1), Spacer(1, 3),
         P(f"{run['created']}. {a['n']} inventions from {a['owner_count']} owners, one per patent family. Source: {run['method']}. Insights: {ins['engine']}.", small), Spacer(1, 8), P("Summary", h2)]
    f += [Paragraph(escape(s), bullet, bulletText="•") for s in ins["summary"]]
    f += [Spacer(1, 8), P("Conclusion", h2), P(ins["conclusion"]), Spacer(1, 8), P("Next steps", h2)]
    f += [Paragraph(escape(s), bullet, bulletText=f"{i}.") for i, s in enumerate(ins["next_steps"], 1)]
    f += [PageBreak(), P("Whitespace technologies", h2), P("Combinations that are rarer than chance although both sides are active. Score out of 100: gap strength 45, momentum 25, activity 15, openness 15.", small), Spacer(1, 4)]
    for i, o in enumerate(ins["opportunities"], 1):
        g = gaps[o["gap_id"]]
        ext = f" Full database check: {g['external']} title or abstract hits." if g.get("external") is not None else ""
        b = [Paragraph(f"<b>{i}. {escape(o['name'])}</b>  ({escape(o['verdict'])}, score {g['score']})", S("o", fontSize=10.5, leading=15)),
             P(f"{g['a']} with {g['b']}. Found {g['observed']}, expected about {g['expected']}; {g['confidence']} signal.{ext}", small)]
        for lab, k in (("Why it is open", "why_open"), ("Concept to test", "hypothesis"), ("First experiment", "first_experiment"), ("Obstacles", "obstacles")):
            if o.get(k):
                b.append(Paragraph(f"<b>{lab}:</b> {escape(o[k])}", body))
        if o["nearest"]:
            b.append(P("Read first: " + "; ".join(f"{n} ({by[n]['owner']})" for n in o["nearest"] if n in by), small))
        f.append(KeepTogether(b + [Spacer(1, 9)]))
    if not ins["opportunities"]:
        f.append(P("No combination passed the gap test in this set."))
    M = a["matrices"]
    for k, title in TITLES.items():
        if k == "quadrant":
            ch = quadrant(a)
        elif k == "trend":
            it = a["themes"]["technologies"]["items"]
            ch = heat([t["name"] for t in it], a["windows"] + ["Newer (incomplete)"], [t["series"] for t in it])
        else:
            m = M[k]
            ch = heat(m["rows"], m["cols"], [[len(c) for c in r] for r in m["cells"]], m.get("gap"), m["sym"])
        f += [PageBreak(), P(title, h2)]
        if k in ("problem_solution", "tech_tech", "tech_app"):
            f.append(P("Numbers are inventions. Amber outline marks a shortlisted gap.", small))
        f += [Spacer(1, 3), ch, Spacer(1, 8), KeepTogether(insight(ins["charts"][k]))]
    f += [PageBreak(), P("How to read this report", h2)]
    for s in [f"Growth uses the five complete 12-month filing windows up to {a['cutoff']}. Newer filings are mostly unpublished.",
              "Problems, solutions and applications were read from title, abstract, claims and background. Technologies were read from title, abstract and claims only.",
              "A standards citation is a mention in the patent text, not a declaration that the patent is essential.",
              "Concepts, experiments and pass thresholds written by AI are suggestions for an engineer to review.",
              "This is a sample, not a full search. It is research support, not a freedom-to-operate or legal opinion."] + run["notes"]:
        f.append(Paragraph(escape(s), bullet, bulletText="•"))
    f += [Spacer(1, 8), P("Patents in the set", h2)]
    rows = [[P(x, h3) for x in ("Publication", "Title", "Owner", "Filed")]] + [[P(r["id"], cell), P(r["title"], cell), P(r["owner"], cell), P(r["filing"], cell)] for r in run["records"]]
    t = Table(rows, colWidths=[34 * mm, W - 114 * mm, 56 * mm, 24 * mm], repeatRows=1)
    t.setStyle(TableStyle([("LINEBELOW", (0, 0), (-1, -1), 0.4, LINE), ("VALIGN", (0, 0), (-1, -1), "TOP"), ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]))
    f.append(t)
    buf = io.BytesIO()

    def foot(c, d):
        c.setFont("DV", 7)
        c.setFillColor(MUTE)
        c.drawString(15 * mm, 8 * mm, "Patent Whitespace Dashboard. Research support, not legal advice.")
        c.drawRightString(landscape(A4)[0] - 15 * mm, 8 * mm, str(d.page))
    SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=15 * mm, rightMargin=15 * mm, topMargin=13 * mm, bottomMargin=15 * mm, title=f"Whitespace report: {run['topic']}").build(f, onFirstPage=foot, onLaterPages=foot)
    return buf.getvalue()
