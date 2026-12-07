# Collecting answers by hand: ChatGPT and Claude.ai

This is the "LLMs as people really use them" part of the citation check. The apps' terms give you the
rights to the answers you receive but forbid scripted access, which is why this step is done by hand.
Free plans are enough for all of it (both include web search; checked on the pricing pages, Dec 4, 2026).

## The three sheets

Create them with `python -m evaluations.manual --round 2026-12-04` (it never overwrites a sheet that exists):

| Sheet | App | Web search | About |
|---|---|---|---|
| `2026-12-04_chatgpt_web.txt` | ChatGPT | **on** | 15 min |
| `2026-12-04_claudeai_web.txt` | Claude.ai | **on** | 15 min |
| `2026-12-04_claudeai_notools.txt` | Claude.ai | **off**: a blind "Claude, no tools" result | 15 min |

## For each sheet, for each of the 10 queries

1. Open a **new chat** for every query, so earlier answers can't influence the next one. If the app offers a
   temporary or incognito chat, use it; otherwise turn memory off while you collect.
2. Set **web search** as the sheet's header says. With it **on**, the answer should show web sources; if it
   shows none, say so in the `notes:` line, e.g. `notes: cse3 no sources shown`. With it **off**, the answer
   must show no web sources; if it searched anyway, note that.
3. Copy the lines between `--- PROMPT ... ---` and `--- ANSWER ... ---` exactly, and send them.
4. Copy the **whole answer** with the app's copy button and paste it under the `--- ANSWER ... ---` line.
   If the answer contains no JSON list, send this once in the same chat and paste that reply instead:
   `Return the same list as a JSON array with title, authors, venue, year and doi.`
5. Fill in the header lines: `model:` exactly as the app shows it, `date:`, and `plan:` (free / plus / pro).

## Rules that keep the comparison fair

- Never edit titles, authors, venues, years or DOIs. If citation marks break the JSON, delete only the marks.
- One attempt per query: don't ask again because you don't like an answer. If the app fails with an error,
  retry once and write it in `notes:`.
- Leave a query's ANSWER empty if you haven't collected it; the check skips it and reports it as missing.

## Then

```powershell
python -m evaluations.citation_check --round 2026-12-04
```

This imports all three sheets (filled-in queries only), verifies every paper exactly like the other systems, and rewrites the report in
`evaluations/results/`.
