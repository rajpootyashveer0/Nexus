"""Grounded RAG answer synthesis, summarize, rewrite, and agent edit proposals via LLMRouter."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

from app.auth import CallerContext
from app.retrieval import RetrievedChunk
from app.router import LLMRouter

SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+|\n+")
TOKEN_RE = re.compile(r"[a-z0-9]+")


@dataclass(frozen=True)
class Citation:
    """Grounded source citation linked to a retrieved page chunk."""

    index: int
    page_id: str
    page_title: str
    heading: str
    snippet: str
    score: float


@dataclass(frozen=True)
class ChatResult:
    """RAG chat response with answer, citations, and router metadata."""

    answer: str
    citations: list[Citation]
    model: str
    prompt_version: str = "rag_chat@v1"
    cached: bool = False
    estimated_cost_usd: float = 0.0
    latency_ms: float = 0.0


def build_citations(chunks: list[RetrievedChunk]) -> list[Citation]:
    """Convert ranked chunks into numbered citations."""
    return [
        Citation(
            index=idx,
            page_id=chunk.page_id,
            page_title=chunk.page_title,
            heading=chunk.heading,
            snippet=chunk.chunk_text[:240],
            score=chunk.score,
        )
        for idx, chunk in enumerate(chunks, start=1)
    ]


def _local_extractive_text(
    question: str, chunks: list[RetrievedChunk], citations: list[Citation]
) -> str:
    q_tokens = set(TOKEN_RE.findall(question.lower()))
    selected_lines: list[str] = []
    for cit, chunk in zip(citations[:3], chunks[:3], strict=True):
        sentences = [s.strip() for s in SENTENCE_SPLIT_RE.split(chunk.chunk_text) if s.strip()]
        best_sentence = chunk.chunk_text.strip()
        best_overlap = -1
        for sentence in sentences:
            s_tokens = set(TOKEN_RE.findall(sentence.lower()))
            overlap = len(q_tokens & s_tokens)
            if overlap > best_overlap:
                best_overlap = overlap
                best_sentence = sentence
        selected_lines.append(f"{best_sentence} [{cit.index}]")
    return " ".join(selected_lines)


def synthesize_extractive_answer(question: str, chunks: list[RetrievedChunk]) -> ChatResult:
    """Produce a grounded answer with inline `[1]` citations from ACL-filtered chunks."""
    if not chunks:
        return ChatResult(
            answer="I couldn't find information answering that in pages you have access to.",
            citations=[],
            model="local-extractive-v1",
        )

    citations = build_citations(chunks)
    answer = _local_extractive_text(question, chunks, citations)
    return ChatResult(answer=answer, citations=citations, model="local-extractive-v1")


async def generate_rag_answer(
    question: str,
    chunks: list[RetrievedChunk],
    *,
    router: LLMRouter,
    caller: CallerContext,
    organization_id: str,
) -> ChatResult:
    """Generate RAG answer through the centralized LLMRouter with caching and budget checks."""
    if not chunks:
        return synthesize_extractive_answer(question, chunks)

    citations = build_citations(chunks)
    context_block = "\n\n".join(
        f"[{c.index}] Page: {c.page_title} ({c.heading})\n{chunk.chunk_text}"
        for c, chunk in zip(citations, chunks, strict=True)
    )
    acl_digest = hashlib.sha256(",".join(sorted(caller.acl_tags)).encode()).hexdigest()[:16]
    user_prompt = f"Context:\n{context_block}\n\nQuestion: {question}"

    routed = await router.complete(
        prompt_id="rag_chat@v1",
        user_input=user_prompt,
        organization_id=organization_id,
        user_id=caller.user_id,
        scope_key=f"org:{organization_id}:acl:{acl_digest}",
        auth_headers=caller.auth_headers,
        local_fn=lambda: _local_extractive_text(question, chunks, citations),
    )

    return ChatResult(
        answer=routed.content,
        citations=citations,
        model=routed.model,
        prompt_version=routed.prompt_version,
        cached=routed.cached,
        estimated_cost_usd=routed.estimated_cost_usd,
        latency_ms=routed.latency_ms,
    )


async def summarize_or_rewrite(
    *,
    mode: str,
    text: str,
    instruction: str | None,
    router: LLMRouter,
    caller: CallerContext,
    organization_id: str,
) -> tuple[str, str, str, bool, float, float]:
    """Summarize or rewrite provided text through the centralized LLMRouter."""
    cleaned = text.strip()
    if not cleaned:
        return "", "local-extractive-v1", f"{mode}@v1", False, 0.0, 0.0

    prompt_id = "summarize@v1" if mode == "summarize" else "rewrite@v1"
    user_input = (
        cleaned
        if mode == "summarize"
        else f"Instruction: {instruction or 'clearer and concise'}\n\n{cleaned}"
    )

    def local_transform() -> str:
        sentences = [s.strip() for s in SENTENCE_SPLIT_RE.split(cleaned) if s.strip()]
        if mode == "summarize":
            return f"Summary: {' '.join(sentences[:3])}"
        return f"[{instruction or 'Polished'}] " + " ".join(sentences)

    routed = await router.complete(
        prompt_id=prompt_id,
        user_input=user_input,
        organization_id=organization_id,
        user_id=caller.user_id,
        scope_key=f"org:{organization_id}:{mode}",
        auth_headers=caller.auth_headers,
        local_fn=local_transform,
    )
    return (
        routed.content,
        routed.model,
        routed.prompt_version,
        routed.cached,
        routed.estimated_cost_usd,
        routed.latency_ms,
    )


async def draft_agent_edit(
    *,
    title: str,
    content_text: str,
    instruction: str,
    router: LLMRouter,
    caller: CallerContext,
    organization_id: str,
) -> tuple[str, str, dict[str, object], str, str, str, bool, float]:
    """Draft proposed page edit via LLMRouter (does NOT mutate the page)."""
    user_input = (
        f"Title: {title}\nInstruction: {instruction}\n\nCurrent Content:\n{content_text}"
    )

    def local_draft() -> str:
        base = content_text.strip()
        addition = (
            f"## Agent Proposal ({instruction.strip()})\n\n"
            "- Reviewed and refined based on instruction."
        )
        return f"{base}\n\n{addition}" if base else addition

    routed = await router.complete(
        prompt_id="agent_edit@v1",
        user_input=user_input,
        organization_id=organization_id,
        user_id=caller.user_id,
        scope_key=f"org:{organization_id}:agent",
        auth_headers=caller.auth_headers,
        local_fn=local_draft,
    )

    proposed_text = routed.content.strip()
    paragraphs = [
        {"type": "paragraph", "content": [{"type": "text", "text": line}]}
        for line in proposed_text.splitlines()
        if line.strip()
    ]
    proposed_json: dict[str, object] = {
        "type": "doc",
        "content": paragraphs or [{"type": "paragraph"}],
    }
    rationale = f"Proposed edit via {routed.prompt_version} ({routed.model}) for: {instruction}"
    return (
        title,
        proposed_text,
        proposed_json,
        rationale,
        routed.prompt_version,
        routed.model,
        routed.cached,
        routed.estimated_cost_usd,
    )
