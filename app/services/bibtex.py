"""BibTeX built only from verified metadata (DBLP + OpenAlex). The LLM never writes citations.

Key format: first author's surname + year + first title word, e.g. reeves2024why.
"""

import re
import unicodedata

from app.models import Paper

_STOP_FIRST_WORDS = {"a", "an", "the", "on", "of", "in", "to", "for", "and"}
_LATEX_SPECIAL = {"\\": r"\textbackslash{}", "&": r"\&", "%": r"\%", "$": r"\$", "#": r"\#",
                  "_": r"\_", "{": r"\{", "}": r"\}", "~": r"\textasciitilde{}", "^": r"\textasciicircum{}"}


def _ascii(text: str) -> str:
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()


def escape(text: str) -> str:
    return "".join(_LATEX_SPECIAL.get(ch, ch) for ch in text)


def surname(name: str) -> str:
    return name.split()[-1] if name.split() else "anon"


def citation_key(paper: Paper) -> str:
    first = _ascii(surname(paper.authors[0])) if paper.authors else "anon"
    words = [w for w in re.findall(r"[A-Za-z0-9]+", _ascii(paper.title))]
    word = next((w for w in words if w.lower() not in _STOP_FIRST_WORDS), words[0] if words else "untitled")
    return re.sub(r"[^a-z0-9]", "", f"{first}{paper.year or ''}{word}".lower())


def to_bibtex(paper: Paper) -> str:
    fields: list[tuple[str, str]] = [
        ("title", "{" + escape(paper.title) + "}"),  # double braces keep capitalisation
        ("author", " and ".join(escape(a) for a in paper.authors)),
    ]
    if paper.venue_type == "journal":
        entry = "article"
        fields.append(("journal", escape(paper.venue_name)))
        if paper.volume:
            fields.append(("volume", escape(paper.volume)))
        if paper.number:
            fields.append(("number", escape(paper.number)))
    else:
        entry = "inproceedings"
        fields.append(("booktitle", escape(paper.venue_name)))
    if paper.year:
        fields.append(("year", str(paper.year)))
    if paper.pages:
        fields.append(("pages", escape(paper.pages.replace("-", "--"))))
    if paper.doi:
        fields.append(("doi", paper.doi))
    fields.append(("url", paper.landing_url or (f"https://doi.org/{paper.doi}" if paper.doi else paper.dblp_url)))
    body = ",\n".join(f"  {k} = {{{v}}}" for k, v in fields)
    return f"@{entry}{{{citation_key(paper)},\n{body}\n}}"
