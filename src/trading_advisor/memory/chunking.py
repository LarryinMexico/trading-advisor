from __future__ import annotations


def chunk_text(text: str, *, max_chars: int = 700) -> list[str]:
    normalized = " ".join(text.split())
    if not normalized:
        return []
    if len(normalized) <= max_chars:
        return [normalized]

    chunks: list[str] = []
    current: list[str] = []
    current_len = 0
    for sentence in normalized.split(". "):
        addition = sentence if sentence.endswith(".") else f"{sentence}."
        if current and current_len + len(addition) + 1 > max_chars:
            chunks.append(" ".join(current))
            current = [addition]
            current_len = len(addition)
        else:
            current.append(addition)
            current_len += len(addition) + 1
    if current:
        chunks.append(" ".join(current))
    return chunks
