"""Answers collected BY HAND from chat apps for the citation check: ChatGPT and Claude.ai with web search on,
and Claude.ai with web search off (a blind "Claude, no tools" result, asked in fresh chats).

Why by hand: these apps are what people really use, they are free, and their terms give you the rights to the
answers you receive but forbid scripted access. So a person pastes the same prompts in and the answers out; this
module writes the paste-in sheets and reads them back. Collection guide: evaluations/manual/README.md

  python -m evaluations.manual --round 2026-12-04          # writes evaluations/manual/2026-12-04_<system>.txt
  ...fill in the sheets...
  python -m evaluations.citation_check --round 2026-12-04  # imports the sheets and verifies every paper
"""

import argparse
import re
from pathlib import Path

from evaluations.prompting import PROMPT, extract_papers, make_prompt

HERE = Path(__file__).parent
SHEETS = HERE / "manual"
APPS = {"chatgpt_web": "ChatGPT", "claudeai_web": "Claude.ai", "claudeai_notools": "Claude.ai"}  # system -> app
WEB_SEARCH = {"chatgpt_web": True, "claudeai_web": True, "claudeai_notools": False}

QUERY_LINE = re.compile(r"^=== QUERY (\S+) ===[ \t]*$", re.M)
PROMPT_LINE = "--- PROMPT (copy the lines between this one and the ANSWER line) ---"
ANSWER_LINE = "--- ANSWER (paste the whole answer below this line) ---"
HEADER_FIELDS = ("model", "date", "plan", "notes")


class SheetError(ValueError):
    """A filled-in sheet can't be read (e.g. an answer without a JSON list). The message says which query."""


def sheet_path(round_id: str, system: str, folder: Path = SHEETS) -> Path:
    return folder / f"{round_id}_{system}.txt"


def write_sheet(round_id: str, system: str, queries: list[dict], registry, folder: Path = SHEETS) -> Path:
    """Create an empty sheet. Never overwrites one that exists (it may hold pasted answers)."""
    path = sheet_path(round_id, system, folder)
    if path.exists():
        return path
    app, search = APPS[system], "ON" if WEB_SEARCH[system] else "OFF"
    lines = [f"# LitTrace citation check, round {round_id}: answers from {app} with web search {search}, "
             "collected by hand.",
             "# Guide: evaluations/manual/README.md. Fill in the header lines, then for each query paste the",
             f"# PROMPT into a NEW {app} chat (web search {search}) and paste the whole answer under its ANSWER line.",
             "model: ", "date: ", "plan: ", "notes: ", ""]
    for q in queries:
        lines += [f"=== QUERY {q['id']} ===", PROMPT_LINE, make_prompt(q, registry), ANSWER_LINE, "", ""]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def read_sheet(path: Path, system: str, queries: list[dict], registry) -> dict:
    """Raw output in the same shape as the automated systems. Queries with an empty ANSWER are left out."""
    text = path.read_text(encoding="utf-8")
    parts = QUERY_LINE.split(text)  # [header, id1, body1, id2, body2, ...]
    header = {k: v.strip() for k, v in re.findall(rf"^({'|'.join(HEADER_FIELDS)}):[ \t]*(.*)$", parts[0], re.M)}
    known = {q["id"]: q for q in queries}
    out = {"system": system, "app": APPS[system], "model": header.get("model") or "not recorded",
           "date": header.get("date") or "not recorded", "plan": header.get("plan") or "not recorded",
           "notes": header.get("notes") or "", "web_search": WEB_SEARCH[system],
           "tools": "web search (chat app)" if WEB_SEARCH[system] else "none (web search off)",
           "collection": "by hand",
           "prompt_template": PROMPT, "queries": []}
    unreadable = []
    for qid, body in zip(parts[1::2], parts[2::2]):
        if qid not in known:
            raise SheetError(f"{path.name}: unknown query id {qid!r}")
        answer = body.split(ANSWER_LINE, 1)[1].strip() if ANSWER_LINE in body else ""
        if not answer:
            continue  # not collected yet
        papers = extract_papers(answer)
        if papers is None:
            unreadable.append(qid)
            continue
        out["queries"].append({"id": qid, "prompt": make_prompt(known[qid], registry), "raw_text": answer,
                               "seconds": None, "papers": papers})
    if unreadable:
        raise SheetError(f"{path.name}: no JSON list found in the answer for {', '.join(unreadable)}. "
                         "Follow step 4 of evaluations/manual/README.md.")
    return out


def main() -> int:
    import json

    from app.services.venues import get_registry

    ap = argparse.ArgumentParser(description="Write the paste-in sheets for hand-collected answers.")
    ap.add_argument("--round", required=True, metavar="DATE", help="evaluation round, e.g. 2026-12-04")
    args = ap.parse_args()
    queries = json.loads((HERE / "queries.json").read_text(encoding="utf-8"))
    for system in APPS:
        print(write_sheet(args.round, system, queries, get_registry()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
