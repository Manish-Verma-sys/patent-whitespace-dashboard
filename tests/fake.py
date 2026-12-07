"""Invented patent pages in Google Patents markup, for tests only."""
import random
from types import SimpleNamespace

T = ["sulfide solid electrolyte", "lithium metal anode", "cathode active material", "polymer separator film", "bipolar cell stack", "pressure control plate", "dry electrode process", "interface buffer layer"]
P = ["dendrite growth causes a short circuit and a safety hazard", "interface resistance and poor contact", "degradation and short cycle life", "high cost and mass production difficulty", "overheating at high temperature", "bulky size and heavy pack"]
S = ["a coating layer", "a composition comprising 5 wt % oxide", "a housing with a groove and spacer", "a controller with feedback threshold", "a sensor for monitoring", "a pressing and sintering step"]
A = ["electric vehicle", "smartphone or wearable", "power grid energy storage", "aircraft or drone", "medical patient implant"]
O = ["Alpha Cells Inc.", "Beta Energy Co., Ltd.", "Gamma Motors", "Delta Materials", "Epsilon University", "Zeta Labs"]


def page(i):
    r = random.Random(i)
    t, p, s, a = r.sample(T, 2), r.choice(P), r.choice(S), r.choice(A)
    pub, y = f"US{11000000 + i}B2", 2016 + r.randrange(10)
    sim = "".join(f'<tr itemprop="similarDocuments"><td><span itemprop="publicationNumber">US{11000000 + j}B2</span></td><td><time itemprop="publicationDate" datetime="2022-01-01">x</time></td><td itemprop="title">Solid state battery with {T[j % 8]}</td></tr>' for j in r.sample(range(1, 120), 12))
    return f"""<html><body><h1 itemprop="pageTitle">{pub} - Solid state battery with {t[0]} - Google Patents</h1>
<dd itemprop="publicationNumber">{pub}</dd><dd itemprop="assigneeCurrent">{r.choice(O)}</dd>
<time itemprop="priorityDate" datetime="{y}-03-01">x</time><time itemprop="filingDate" datetime="{y}-0{r.randrange(1, 10)}-11">x</time><time itemprop="publicationDate" datetime="{y + 2}-05-01">x</time>
<dd itemprop="legalStatusIfi"><span itemprop="status">Active</span></dd>
<section itemprop="abstract"><div class="abstract">A solid state battery having a {t[0]} and a {t[1]} for an {a}. It uses {s}.</div></section>
<section itemprop="description"><heading>BACKGROUND</heading><div class="description-paragraph">Known solid state batteries suffer from {p}. {'Tests follow UL 1642 and IEC 62133.' if i % 3 == 0 else ''} {'ISO 26262 applies.' if i % 5 == 0 else ''} There is a need for improvement in this respect across many uses and operating conditions of such cells.</div><heading>SUMMARY</heading><div class="description-paragraph">Summary text.</div></section>
<section itemprop="claims"><div class="claim"><div id="CLM-1" num="1" class="claim">1. A solid state battery comprising a {t[0]}, a {t[1]}, and {s}.</div></div><div class="claim-dependent"><div id="CLM-2" num="2" class="claim">2. The battery of claim 1, for an {a}.</div></div></section>
<table>{sim}</table></body></html>"""


def get(url):
    n = int("".join(c for c in url.split("/patent/")[1].split("B2")[0] if c.isdigit()) or 0) - 11000000
    return SimpleNamespace(status_code=200, text=page(n)) if 0 < n < 120 else SimpleNamespace(status_code=404, text="")
