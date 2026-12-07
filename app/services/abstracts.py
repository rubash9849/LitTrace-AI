"""Rebuild plain-text abstracts from OpenAlex's `abstract_inverted_index`.

OpenAlex stores an abstract as {word: [positions]}, e.g.
    {"Legal": [0], "documents": [1], "and": [5, 10]}
We place every word at each of its positions and join them in order.

If there is no abstract we return None — never a generated one.
"""

ABSTRACT_UNAVAILABLE = "Abstract unavailable"


def rebuild_abstract(inverted_index: dict[str, list[int]] | None) -> str | None:
    if not inverted_index:
        return None

    positions: dict[int, str] = {}
    for word, word_positions in inverted_index.items():
        for pos in word_positions:
            positions[pos] = word

    text = " ".join(positions[pos] for pos in sorted(positions))
    return text.strip() or None
