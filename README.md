# Patent Whitespace Dashboard

Enter a technology or a list of publication numbers. The app reads the patents, maps them and ranks under-served combinations for R&D teams, with written insight for every map and a PDF report.

## Maps

| Map | Reads |
|---|---|
| Opportunity quadrant: whitespace, niche, highly crowded, less crowded | Patent density against five-year filing growth |
| Problem x solution | Title, abstract, claims, background |
| Technology x technology | Title, abstract, claims |
| Technology x application | Technologies: title, abstract, claims. Applications: background too |
| Technology x standard | Standards mentioned anywhere in the text (not a claim of essentiality) |
| Filing trend, owners x technologies | Record data |

Click any cell or dot to see the patents behind it. Filter by owner, filing year and status.

## How the numbers work

- **One record per family**, so one invention is counted once.
- **Growth** uses the last five complete 12-month filing windows, ending 18 months ago, because newer applications are mostly unpublished. Small themes are pulled towards zero.
- **Quadrant**: right of the median = dense. Above the line = growing faster than the whole field.
- **Gap**: both sides are active, but the pair occurs at most half as often as expected. Poisson probability under 0.05 is strong, under 0.15 moderate.
- **Score (100)**: gap strength 45, momentum 25, activity 15, owner openness 15.
- AI then judges whether each gap is a real opening or empty for a good reason. AI never does the arithmetic.

## Where patents come from

With `GOOGLE_SERVICE_ACCOUNT_JSON` set (role: BigQuery User), AI writes six fielded queries (title, abstract, claims, CPC) and runs them on Google's public patent data in BigQuery. A small search table is built about every 50 days, with hard scan caps. Without it: AI names the CPC classes, the USPTO Official Gazette gives real recent patents, and AI checks the titles. Or load a Google Patents CSV, or enter publication numbers. Each record is read from its Google Patents page (`/patent/` pages only, slowly, and it stops when refused). A list under 20 grows through citations and similar documents. The app does not call Google's search endpoint, which robots.txt disallows.

## Settings (environment variables)

| Name | Purpose |
|---|---|
| `ANTHROPIC_API_KEY` or `GEMINI_API_KEY` | AI tagging and insight. Without one, a simpler rule-based engine runs |
| `ACCESS_CODE` | Only people with the code can start a run |
| `DAILY_AI_RUNS` (25), `RUNS_PER_HOUR` (6), `MAX_PATENTS` (150) | Limits |
| `ANTHROPIC_MODEL`, `ANTHROPIC_FAST_MODEL`, `GEMINI_MODEL` | Model names |

## Run

    pip install -r requirements.txt
    uvicorn app.main:app --reload
    pip install pytest && python -m pytest -q

`render.yaml` deploys it to Render. On the free plan saved runs are lost on restart, so download the report.

Research support only. Not a freedom-to-operate or legal opinion.
