"""Markdown/text aware document chunker preserving section headings and overlap."""

from __future__ import annotations

import re
from dataclasses import dataclass

HEADING_RE = re.compile(r"^(#{1,6})\s+(.+)$")


@dataclass(frozen=True)
class TextChunk:
    """Single document chunk with heading metadata."""

    chunk_index: int
    heading: str
    text: str


def chunk_document(
    title: str,
    content_text: str,
    *,
    chunk_size: int = 500,
    overlap: int = 80,
) -> list[TextChunk]:
    """Split a page into overlapping section-aware chunks."""
    cleaned = content_text.strip()
    if not cleaned:
        return [TextChunk(chunk_index=0, heading=title, text=title)]

    # Split into logical sections by Markdown headings
    sections: list[tuple[str, str]] = []
    current_heading = title
    buffer: list[str] = []

    for line in cleaned.splitlines():
        match = HEADING_RE.match(line.strip())
        if match:
            if buffer:
                sections.append((current_heading, "\n".join(buffer).strip()))
                buffer = []
            current_heading = match.group(2).strip()
        else:
            buffer.append(line)

    if buffer:
        sections.append((current_heading, "\n".join(buffer).strip()))

    chunks: list[TextChunk] = []
    idx = 0
    step = max(1, chunk_size - overlap)

    for heading, body in sections:
        if not body:
            continue
        if len(body) <= chunk_size:
            chunks.append(TextChunk(chunk_index=idx, heading=heading, text=body))
            idx += 1
            continue

        start = 0
        while start < len(body):
            piece = body[start : start + chunk_size].strip()
            if piece:
                chunks.append(TextChunk(chunk_index=idx, heading=heading, text=piece))
                idx += 1
            if start + chunk_size >= len(body):
                break
            start += step

    return chunks or [TextChunk(chunk_index=0, heading=title, text=title)]
