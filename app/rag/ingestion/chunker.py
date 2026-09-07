"""Structure-aware / adaptive chunking with configurable size and overlap."""

from __future__ import annotations

import re

_PARA = re.compile(r"\n\s*\n")


def chunk_text(text: str, *, chunk_size: int = 500, overlap: int = 50) -> list[str]:
    """Split on paragraphs first, then pack into roughly chunk_size characters."""
    cleaned = text.strip()
    if not cleaned:
        return []
    paragraphs = [p.strip() for p in _PARA.split(cleaned) if p.strip()]
    if not paragraphs:
        paragraphs = [cleaned]

    chunks: list[str] = []
    buf = ""
    for para in paragraphs:
        if not buf:
            buf = para
            continue
        if len(buf) + 1 + len(para) <= chunk_size:
            buf = f"{buf}\n\n{para}"
        else:
            chunks.append(buf)
            # overlap: keep tail of previous chunk
            use_overlap = overlap > 0 and len(buf) > overlap
            buf = f"{buf[-overlap:]}\n\n{para}" if use_overlap else para
    if buf:
        chunks.append(buf)

    # Hard-split any oversized chunk
    final: list[str] = []
    for ch in chunks:
        if len(ch) <= chunk_size * 2:
            final.append(ch)
        else:
            step = max(chunk_size - overlap, 1)
            for i in range(0, len(ch), step):
                piece = ch[i : i + chunk_size]
                if piece.strip():
                    final.append(piece)
    return final
