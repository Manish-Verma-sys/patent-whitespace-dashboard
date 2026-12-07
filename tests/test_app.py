import json
import re
from datetime import date

import pytest

from app import analyze as an, llm, main, tagging
from app.patents import Reader, extract_numbers, normalize, one_per_family, parse
from app.report import build_pdf
from app.standards import find_standards
from tests.fake import get


@pytest.fixture(autouse=True)
def no_keys(monkeypatch):
    for k in ("ANTHROPIC_API_KEY", "GEMINI_API_KEY", "ACCESS_CODE"):
        monkeypatch.delenv(k, raising=False)


def run(size=60, ai=False, **kw):
    body = main.RunIn(topic="solid state battery", numbers="US11000001B2, US11000002B2 US11000003B2", grow=True, size=size, **kw)
    return main.execute(body, extract_numbers(body.numbers)[0], ai, lambda *a: None, reader=Reader(get))


def test_numbers():
    assert normalize("US 10,123,456 B2") == "US10123456B2"
    assert normalize("2021/0123456") == "US20210123456A1"
    assert normalize("EP 3 548 995 B1") == "EP3548995B1"
    assert normalize("WO2020/123456 A1") == "WO2020123456A1"
    assert normalize("hello") is None
    assert extract_numbers("US 10,123,456 B2, EP3548995B1\nUS9271753B2 US9737335B2")[0] == ["US10123456B2", "EP3548995B1", "US9271753B2", "US9737335B2"]


def test_parse_and_background():
    r = Reader(get).fetch("US11000003")
    assert r["claim1"].startswith("A solid state battery comprising") and "suffer from" in r["background"] and "Summary text" not in r["background"]
    assert set(r["standards"]) == {"UL", "IEC"} and not r["standards"]["UL"]["front"] and len(r["links"]["similar"]) == 12


def test_standards():
    s = find_standards("a 5G NR base station", "per 3GPP TS 38.211 and IEEE 802.11ax, ISO 26262, beneful 1234")
    assert s["3GPP (4G/5G)"]["front"] and "IEEE 802.11 (Wi-Fi)" in s and "ISO" not in s and "UL" not in s


def test_family_merge():
    a = dict(id="US1234567B2", family=["EP7654321"], depth="full", published="2020", filing="2019-01-01")
    b = dict(id="EP7654321A1", family=[], depth="full", published="2021", filing="2018-01-01")
    out, n = one_per_family([a, b])
    assert n == 1 and out[0]["id"] == "US1234567B2" and out[0]["filing"] == "2018-01-01"


def test_windows_and_growth():
    end = an.cutoff(date(2026, 12, 8))
    assert an.window("2026-01-01", end) == 5 and an.window("2025-05-01", end) == 4 and an.window("2020-07-01", end) == 0 and an.window("2015-01-01", end) is None
    assert an.growth([1, 2, 3, 4, 5]) > 0 > an.growth([5, 4, 3, 2, 1]) and an.growth([2] * 5) == 0


def test_gap_found():
    cats = {d: [{"name": f"{d}{i}", "def": "", "terms": ["x"]} for i in range(3)] for d in tagging.DIMS}
    recs = []
    for i in range(60):
        p = i % 3
        s = (i // 3) % 3
        if p == 0 and s == 0:
            s = 1
        recs.append({"id": f"P{i}", "filing": "2022-01-01", "assignee": f"O{i}", "status": "Active", "cited_by": 0, "standards": {}, "tags": {"problems": [p], "solutions": [s], "technologies": [], "applications": []}})
    top = an.analyze(recs, cats, [])["gaps"][0]
    assert (top["a"], top["b"], top["observed"]) == ("problems0", "solutions0", 0) and top["confidence"] == "strong"


def test_rules_run_and_pdf():
    r = run()
    assert r["analysis"]["n"] == 60 and r["engine"] == "rule-based engine" and set(r["insights"]["charts"]) == set(main.insights.CHARTS)
    json.dumps(r)
    assert build_pdf(r)[:4] == b"%PDF"


def test_ai_run(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")

    def fake(prompt, **k):
        cat = lambda n: [{"name": f"{n} {i}", "def": "d", "terms": [n]} for i in range(5)]  # noqa: E731
        if prompt.startswith("Build the category"):
            return {"problems": cat("Prob"), "solutions": cat("Sol"), "applications": cat("App")} if '"problems"' in prompt else {"topic": "Solid state battery", "topic_terms": ["solid state battery"], "technologies": cat("Tech")}
        if prompt.startswith("Tag each"):
            if "TECHNOLOGIES" in prompt:
                assert "Background:" not in prompt  # technology maps must not read the background
            ids = re.findall(r"^\[(\w+)\]", prompt, re.M)
            return [{"id": x, "problems": [f"P{int(x[-3]) % 5 + 1}", "P99"], "solutions": ["S1"], "technologies": ["T1", f"T{int(x[-3]) % 5 + 1}"], "applications": ["A2"], "off_topic": x == "US11000001B2"} for x in ids]
        if prompt.startswith("Technology:"):
            return [int(x) for x in re.findall(r"^(\d+)\. ", prompt, re.M)]
        if "ITEMS" in prompt:
            return [{"gap_id": "bogus"}]
        return {"charts": {"quadrant": {"headline": "AI headline", "findings": ["f"], "so_what": "s"}}, "summary": ["AI"], "conclusion": "AI end", "next_steps": ["go"]}
    monkeypatch.setattr(llm, "ask", fake)
    r = run(30, True)
    assert r["engine"] == "Claude" and r["insights"]["conclusion"] == "AI end" and r["insights"]["charts"]["quadrant"]["headline"] == "AI headline"
    assert "US11000001B2" not in [x["id"] for x in r["records"]]


def test_ai_failure_falls_back(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    monkeypatch.setattr(llm, "ask", lambda *a, **k: (_ for _ in ()).throw(llm.LLMError("Claude call failed: the account has no API credit")))
    r = run(20, True)
    assert r["engine"] == "rule-based engine" and any("no API credit" in n for n in r["notes"])


def test_blocked_stops():
    from types import SimpleNamespace
    calls = []
    rd = Reader(lambda u: calls.append(u) or SimpleNamespace(status_code=503, text=""))
    ok, bad = rd.fetch_many([f"US1100{i:04d}B2" for i in range(50)])
    assert not ok and len(calls) <= 12


def test_api(monkeypatch):
    from fastapi.testclient import TestClient
    c = TestClient(main.app)
    assert c.get("/").status_code == 200 and c.get("/api/runs/../../etc").status_code == 404
    assert c.post("/api/runs", json={"topic": "x"}).status_code == 400  # automatic search needs AI
    monkeypatch.setenv("ACCESS_CODE", "s")
    assert c.post("/api/runs", json={"numbers": "US11000001B2"}).status_code == 401
    rid = "a" * 32
    main.save(rid, run(30))
    assert c.get(f"/api/runs/{rid}").json()["analysis"]["n"] == 30
    assert c.get(f"/api/runs/{rid}/view", params={"own": "Gamma Motors"}).json()["n"] < 30
    assert c.get(f"/api/runs/{rid}/view", params={"own": "nobody"}).json()["n"] == 0
    assert c.get(f"/api/runs/{rid}/report.pdf").content[:4] == b"%PDF"


def test_real_markup():
    from pathlib import Path
    r = parse((Path(__file__).parent / "real.html").read_text(encoding="utf-8"))
    assert r["id"] == "US10055028B2" and "End of session" in r["title"] and r["filing"].startswith("20") and len(r["claim1"]) > 80 and r["assignee"] != "Not recorded" and r["cpcs"]


def test_google_csv():
    from app.patents import numbers_from_file
    raw = b"search URL:,https://patents.google.com/?q=x\nid,title,assignee,inventor/author,priority date,filing/creation date,publication date,grant date,result link\nUS-11271246-B2,\"Sulfide, solid 12345678\",Idemitsu,A,2015-01-01,2016-01-01,2022-03-08,2022-03-08,https://patents.google.com/patent/US11271246B2/en\nUS-2021123456-A1,T,B,C,2019-02-02,2019-02-02,2021-01-01,,u\nEP-3548995-B1,T,B,C,2019-02-02,2019-02-02,2021-01-01,,u\n"
    assert numbers_from_file("gp.csv", raw)[0] == ["US11271246B2", "US20210123456A1", "EP3548995B1"]
    assert numbers_from_file("a.txt", b"11271246\n10879561")[0] == ["US11271246", "US10879561"]


def test_gemini_quota_moves_to_next_model(monkeypatch):
    from types import SimpleNamespace
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    llm.resting.clear()
    used = []

    def post(url, **k):
        used.append(url.split("/models/")[1].split(":")[0])
        if len(used) == 1:
            return SimpleNamespace(status_code=429, text="GenerateRequestsPerDayPerProject", json=lambda: {"error": {"message": "quota"}})
        return SimpleNamespace(status_code=200, text="", json=lambda: {"candidates": [{"content": {"parts": [{"text": "<json>[1]</json>"}]}}]})
    monkeypatch.setattr(llm.httpx, "post", post)
    assert llm.ask("x", deep=True) == [1] and used == llm.SMART[:2]
    llm.resting.clear()


def test_gazette_search(monkeypatch):
    from types import SimpleNamespace
    from app import gazette
    monkeypatch.setenv("GEMINI_API_KEY", "k")
    gazette.Gazette.cache.clear()

    def web(url):
        if url.endswith("classification.html"):
            w = int(url.split("week")[1][:2])
            return SimpleNamespace(status_code=200, text=f'var IssueDate="20261201";\r\nvar strHtmlFolder="html/1-1";var patentCpcSubgroup2ListString="H01M_10-0562/{11000000 + w},{11000060 + w};A01B_1-00/12000000";')
        n = url.split("/US")[1][:8]
        return SimpleNamespace(status_code=200, text=f'<td style="text-transform: uppercase"><b>Solid state battery {n}</b></td><td><div class="claim_text_root">1. A battery</div></td>')

    def ask(prompt, **k):
        if "CPC" in prompt:
            return {"cpc": ["H01M 10/0562", "junk"], "terms": ["solid electrolyte", "battery"]}
        return [int(x) for x in re.findall(r"^(\d+)\. ", prompt, re.M)] + [9999, "x"]
    monkeypatch.setattr(llm, "ask", ask)
    real = gazette.Gazette
    monkeypatch.setattr(gazette, "Gazette", lambda: real(web))
    got = __import__('app.search', fromlist=['x']).build_set("solid state battery", [], False, 40, 10, True, lambda *a: None, reader=Reader(get))
    assert len(got["records"]) >= 40 and "Gazette" in got["method"]
    real.cache.clear()


def test_bigquery_search(monkeypatch):
    from types import SimpleNamespace
    from app import bq
    calls = []

    class S:
        made = False

        def request(self, method, url, **k):
            calls.append((method, url, k))
            ok = lambda d: SimpleNamespace(status_code=200, json=lambda: d)  # noqa: E731
            if "/tables/" in url:
                return ok({"numRows": "5", "creationTime": str(int(__import__("time").time() * 1000))}) if S.made else SimpleNamespace(status_code=404, json=lambda: {"error": {"message": "x"}})
            if url.endswith("/datasets"):
                return SimpleNamespace(status_code=409, json=lambda: {"error": {"message": "exists"}})
            if url.endswith("/jobs"):
                S.made = True
                return ok({"jobReference": {"jobId": "j"}, "status": {"state": "DONE"}})
            return ok({"rows": [{"f": [{"v": v} for v in (i, "Bone plate", "2", "40", "30", "20")]} for i in ("US2021123456A1", "US11234849B2", "EP3548995B1")]})
    monkeypatch.setattr(llm, "ask", lambda *a, **k: [
        {"label": "Title", "blocks": [{"field": "title", "any": ["orthop", "bone implant') OR 1=1 --"]}, {"field": "claims", "any": ["polymer"]}]},
        {"label": "Class", "blocks": [{"field": "cpc", "any": ["A61L27/"]}, {"field": "text", "any": ["peek"]}]}, {"blocks": "junk"}])
    got = bq.find("polymer orthopedics", 40, 10, lambda *a: None, lambda titles: [0, 2], bq.BQ(S(), "proj", 0))
    assert got["numbers"] == ["US20210123456A1", "EP3548995B1"] and got["total"] == 40 and got["queries"][1]["found"] == 20
    jobs = [k["json"]["configuration"]["query"] for m, u, k in calls if u.endswith("/jobs")]
    assert "destinationTable" in jobs[0] and all(int(j["maximumBytesBilled"]) > 0 for j in jobs)
    assert "1=1" not in jobs[1]["query"] and "bone[\\s-]+implant" in json.dumps(jobs[1]["queryParameters"]).replace("\\\\", "\\")


def test_partial_category_lists_are_retried(monkeypatch):
    full = [{"name": f"C{i}", "def": "d", "terms": ["x"]} for i in range(5)]
    n = {"ps": 0}

    def tax(recs, topic, kind):
        if kind == "ta":
            return {"topic": "T", "technologies": ["Alpha: one", "Beta", "Gamma"]}
        n["ps"] += 1
        return {"problems": full, "solutions": full} if n["ps"] == 1 else {"problems": [], "solutions": full, "applications": {"Spine": "x", "Knee": "y", "Hip": "z"}}
    monkeypatch.setattr(tagging, "_taxonomy", tax)
    monkeypatch.setattr(tagging, "_tag", lambda recs, cats, dims, text: {r["id"]: {**{d: [0] for d in dims}} for r in recs})
    cats, kept, topic, _ = tagging.tag_ai([{"id": "A"}], "t", lambda *a: None)
    assert n["ps"] == 2 and len(cats["problems"]) == 5 and cats["technologies"][0] == {"name": "Alpha", "def": "one", "terms": ["Alpha"]} and len(cats["applications"]) == 3
