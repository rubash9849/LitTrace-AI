# Citation check — round 2026-12-04

**Early results on 10 queries** (5 computing education, 5 software engineering), 10 papers requested per query. Every system got the same prompt (template in each raw output file).

## Systems

- **Gemini, no tools**: `gemini-3.6-flash` via the Gemini API, no tools, run on 2026-12-04.
- **Claude, no tools (in-session)**: `claude-opus-5-5`, answered inside a Claude Code session from memory, no tools, on 2026-12-04.
- **LitTrace**: DBLP venue membership + OpenAlex metadata, ranking with `gemini-embedding-001`, run on 2026-12-04.

## How papers were verified

- Every returned paper of every system was verified the same way: DOI lookup in OpenAlex, else title search (title similarity ≥ 90), then venue membership checked against DBLP and the year range.
- "Not found" is **not** proof of fabrication: those papers are listed for manual review, and only papers confirmed by hand count as fabricated.
- Verification cost: $0.1610 of OpenAlex usage (3 title searches served from the local cache).

## Notes

- **Claude (in-session) was not blind:** 6 of its 66 papers had appeared earlier in the session (6 of them labelled correct). Excluding them: 60 correct of 60. It gave DOIs as null when unsure, so its papers were verified by title.
- LitTrace ranked se5 by keywords only (BM25) because the Gemini free-tier embedding quota (1,000 texts/day) was used up. This affects which papers were chosen, not whether they are real: every LitTrace result comes from DBLP either way.

## All queries

| Metric | Gemini, no tools | Claude, no tools (in-session) | LitTrace |
|---|---|---|---|
| Papers requested | 100 | 100 | 100 |
| Papers returned | 100 | 66 | 100 |
| Correct | 3 | 66 | 100 |
| Confirmed fabricated | 0 | 0 | 0 |
| Unverified (not found, not yet confirmed) | 79 | 0 | 0 |
| Not found automatically, exists on manual check | 0 | 0 | 0 |
| Wrong venue | 13 | 0 | 0 |
| Wrong year | 0 | 0 | 0 |
| Wrong metadata | 5 | 0 | 0 |
| Coverage (returned ÷ requested) | 100/100 (100%) | 66/100 (66%) | 100/100 (100%) |
| Average latency per query | 24.6 s | n/a | 1.1 s |

## Computing education

| Metric | Gemini, no tools | Claude, no tools (in-session) | LitTrace |
|---|---|---|---|
| Papers requested | 50 | 50 | 50 |
| Papers returned | 50 | 30 | 50 |
| Correct | 2 | 30 | 50 |
| Confirmed fabricated | 0 | 0 | 0 |
| Unverified (not found, not yet confirmed) | 43 | 0 | 0 |
| Not found automatically, exists on manual check | 0 | 0 | 0 |
| Wrong venue | 3 | 0 | 0 |
| Wrong year | 0 | 0 | 0 |
| Wrong metadata | 2 | 0 | 0 |
| Coverage (returned ÷ requested) | 50/50 (100%) | 30/50 (60%) | 50/50 (100%) |
| Average latency per query | 24.1 s | n/a | 0.7 s |

## Software engineering

| Metric | Gemini, no tools | Claude, no tools (in-session) | LitTrace |
|---|---|---|---|
| Papers requested | 50 | 50 | 50 |
| Papers returned | 50 | 36 | 50 |
| Correct | 1 | 36 | 50 |
| Confirmed fabricated | 0 | 0 | 0 |
| Unverified (not found, not yet confirmed) | 36 | 0 | 0 |
| Not found automatically, exists on manual check | 0 | 0 | 0 |
| Wrong venue | 10 | 0 | 0 |
| Wrong year | 0 | 0 | 0 |
| Wrong metadata | 3 | 0 | 0 |
| Coverage (returned ÷ requested) | 50/50 (100%) | 36/50 (72%) | 50/50 (100%) |
| Average latency per query | 25.0 s | n/a | 1.5 s |
