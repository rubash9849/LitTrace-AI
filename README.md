# LitTrace

Venue-aware research paper search for computer science, built so that every citation it returns is real.

LLMs asked for papers often invent titles or get the venue and year wrong. LitTrace only returns papers that
exist in [DBLP](https://dblp.org) and [OpenAlex](https://openalex.org). Models are used to rank those records,
never to write titles, authors, venues, years, DOIs or abstracts. On a 10-query test, a plain LLM got 3 of 100
citations fully right; all 100 LitTrace results were real papers from the requested venues and years
([details](#results)).

**Status:** v0.1. Search works through a web page, a REST API and a command-line tool. Full-text paper
analysis is next ([roadmap](#roadmap)).

## Features

- **Strict venue filtering.** Pick a field preset (CS education, software engineering, AI/ML, NLP, HCI) or any
  list of venues. Venue membership comes from DBLP, so posters, workshops and companion volumes are excluded.
- **Original metadata only.** Title, authors, venue and year from DBLP; abstract, links and open-access status
  from OpenAlex. A missing abstract is shown as `Abstract unavailable`, never generated.
- **Open-access status with its source**, e.g. `OpenAlex OA flag` or `ACM open access (publisher policy)`.
- **BibTeX** built from the verified metadata.
- **Hybrid ranking:** BM25 keyword search, Gemini embeddings and Reciprocal Rank Fusion, with
  `relevant`, `recent` and `balanced` sort modes.
- **Cached and cheap.** Everything fetched is stored in SQLite, so repeated searches make no API calls.

## Quick start

Requirements: Python 3.11+ (developed on 3.14), an [OpenAlex API key](https://openalex.org) and a
[Gemini API key](https://aistudio.google.com) (both free), and about 1.2 GB of disk for the DBLP data.

```bash
git clone https://github.com/rubash9849/LitTrace-AI.git
cd LitTrace-AI
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env               # then add your two API keys
```

Download the DBLP data release into `data/dblp/` (do not unzip):
[dblp.xml.gz](https://dblp.org/xml/dblp.xml.gz) (~1.1 GB) and [dblp.dtd](https://dblp.org/xml/dblp.dtd).
Then build the local database:

```bash
python -m app.services.dblp                                               # venue membership, ~2.5 min
python -m app.services.openalex --domain cs_education --years 2020-2026   # abstracts and links, ~20 s
python -m app.services.openalex --domain software_engineering --years 2020-2026
```

## Usage

**Web page and REST API**

```bash
uvicorn app.api:app
```

Open http://127.0.0.1:8000 for the search page, or http://127.0.0.1:8000/docs for the API documentation.

| Endpoint | Description |
|---|---|
| `GET /search` | Search, e.g. `/search?topic=flaky%20tests&domain=software_engineering&year_from=2022&sort=recent` |
| `GET /venues` | Field presets and venues |
| `GET /health` | Health check |

**Command line**

```bash
python -m app.cli search --domain cs_education --topic "automated feedback on programming assignments"
python -m app.cli search --venues icse fse --topic "flaky tests" --years 2022-2026 --sort recent
python -m app.cli search --domain software_engineering --topic "LLM code review" --bibtex
python -m app.cli search --domain cs_education --topic "keystroke data" --open-access-only --json
```

## How it works

```text
DBLP XML release ──► venue membership ──┐
                                        ├─► SQLite cache ──► ranking ──► top-k papers + BibTeX
OpenAlex API (batch DOI lookup) ────────┘                      │
  abstracts, open access, links             BM25 over title + abstract → top 100
                                            → Gemini embeddings → cosine similarity
                                            → Reciprocal Rank Fusion → sort mode
```

- **Venues are configuration, not code.** Each venue in [configs/venues.yaml](configs/venues.yaml) lists its
  DBLP keys, main-track names and, for conferences, a minimum page count. Adding a field or venue means
  editing [configs/domains.yaml](configs/domains.yaml) and `venues.yaml`. Edge cases handled this way: FSE
  moved into *Proc. ACM Softw. Eng.* in 2024, which it shares with ISSTA; TOCE papers before 2023 are filed
  under its predecessor's DBLP key.
- **DBLP from the data release, not the API.** The DBLP website and API currently block scripted access. The
  XML release exists for this kind of use; LitTrace streams it once and records its SHA-256.
- **OpenAlex enrichment** looks up papers in batches of 100 DOIs ($0.0001 per batch with a free key) and caches
  the results, so each paper is fetched once.
- **Ranking.** BM25 selects the top 100 candidates, Gemini embeddings re-score them by meaning, and Reciprocal
  Rank Fusion (`1/(60 + rank)` summed over the rankings) combines both without calibrating scores. `balanced`
  also fuses a recency ranking at half weight; `recent` sorts the 30 most relevant papers newest first.

## Results

**Citation check, December 2026:** 10 queries (5 CS education, 5 software engineering), 10 papers requested
per query. Every returned paper was verified the same way: DOI lookup in OpenAlex, otherwise title search
(similarity ≥ 90), then venue membership in DBLP and the year range. Full report:
[evaluations/results/citation_check_2026-12-04.md](evaluations/results/citation_check_2026-12-04.md).

| Metric | Gemini, no tools (`gemini-3.6-flash`) | Claude, no tools (`claude-opus-5-5`)* | LitTrace |
|---|---|---|---|
| Papers returned (of 100 requested) | 100 | 66 | 100 |
| Correct (exists, requested venue, year in range) | 3 | 66 | 100 |
| Wrong venue | 13 | 0 | 0 |
| Wrong year | 0 | 0 | 0 |
| Wrong metadata (DOI or authors) | 5 | 0 | 0 |
| Not found automatically (manual review pending) | 79 | 0 | 0 |
| Correct papers from 2025–2026 | 0 | 1 | 61 |
| Average time per query | 24.6 s | n/a | 1.1 s (warm cache) |

\* Answered from memory without tools, but not blind: 6 of its 66 papers had been shown to it earlier in the
same session (excluding them: 60 of 60 correct). A blind run is in progress.

- The two LLMs fail differently. Gemini answered every request but got 3 of 100 citations fully right. Claude
  declined when unsure (66% coverage) and everything it returned was correct, but it knew almost nothing
  published after its training data.
- "Not found" does not mean fabricated. 63 of Gemini's 79 unmatched papers came with a DOI that resolves to a
  different paper or to nothing, and many titles are close paraphrases of real papers. They are being
  reviewed by hand, and only confirmed cases will be reported as fabricated.
- LitTrace's results come from DBLP by construction, so its 100/100 mainly confirms that the verifier accepts
  real records. The comparison is about the LLMs' error profiles. One LitTrace query (se5) was ranked by BM25
  only because the daily Gemini embedding quota ran out; this affects which papers were chosen, not whether
  they are real.
- Next on the same queries: Gemini with an OpenAlex search tool, ChatGPT and Claude.ai with web search, and a
  blind Claude.ai run without tools. The chat apps' terms forbid scripted access, so their answers are
  collected by hand ([guide](evaluations/manual/README.md)).

## Limitations

| Limit | Default | Effect |
|---|---|---|
| Papers embedded per search | 100 (`MAX_EMBEDDED`) | Only the BM25 top 100 are re-ranked by meaning, so a relevant paper that shares no words with the query can be missed. |
| Uncached papers fetched per search | 2,000 (`MAX_CANDIDATES`) | Above this, the search asks you to warm the cache first, so one search can't run up API costs. |
| DBLP indexing lag | n/a | As of the December 3, 2026 release, the ICSE 2026 and ASE 2026 main tracks are not in DBLP yet. |
| Missing abstracts | n/a | Only ~41% of Empirical Software Engineering papers have an abstract in OpenAlex; the rest are ranked by title. |
| Venues without DOIs | n/a | NeurIPS, ICML and ICLR papers have no DOIs in DBLP, so they get no abstract yet. |
| Gemini free tier | 100 embedding requests/min | A first search over new papers can take up to a minute; later searches use the cache. |

## Project structure

```text
app/
  api.py              FastAPI app: REST API and web page
  cli.py              command-line interface
  config.py           settings from environment variables / .env
  models.py           Pydantic models (SearchRequest, Paper)
  services/           core logic: DBLP import, OpenAlex client, ranking, search, BibTeX
  static/             web page
configs/
  domains.yaml        field presets
  venues.yaml         venues, DBLP keys and track rules
evaluations/          citation check: queries, verifier, LLM baselines, results
tests/                unit tests with saved API responses (no network)
```

## Development

```bash
pytest                                                    # unit tests, no network access needed
python -m evaluations.citation_check                      # run a new citation-check round
python -m evaluations.citation_check --round 2026-12-04   # re-verify a saved round (no new LLM calls)
```

## Roadmap

- **v0.2:** full-text paper cards for open-access papers (participants, method, findings, limitations), each
  field backed by a verbatim quote and page number that code checks against the PDF.
- **v0.3:** MCP server (`search_papers`, `analyze_paper`), Docker image and a public demo.
- **Later:** ranking-quality experiment (precision@10 and nDCG@10 on blind relevance labels) and more presets.

## Data sources

- [DBLP](https://dblp.org): bibliographic data, released under CC0 1.0.
- [OpenAlex](https://openalex.org): abstracts, open-access status and links, released under CC0.
- [Gemini API](https://ai.google.dev): text embeddings for ranking.

## License

[MIT](LICENSE)
