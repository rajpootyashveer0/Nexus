"""CI Evaluation Harness for Hybrid RAG recall@k, citation precision, and zero leaks."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.config import Settings
from app.generator import synthesize_extractive_answer
from app.retrieval import IndexedChunk, InMemoryHybridRetriever, embed_local

DEFAULT_GOLDEN_PATH = Path(__file__).parent / "golden_set.json"


@dataclass(frozen=True)
class EvalSummary:
    """Aggregate evaluation metrics across the golden set."""

    total_cases: int
    positive_cases: int
    recall_at_k: float
    citation_precision: float
    answer_grounding_rate: float
    permission_leaks: int
    failed_cases: list[str]


async def run_eval_suite(
    golden_path: Path = DEFAULT_GOLDEN_PATH,
    *,
    top_k: int = 3,
) -> EvalSummary:
    """Execute golden-set retrieval, citation, and adversarial leak checks."""
    data = json.loads(golden_path.read_text(encoding="utf-8"))
    retriever = InMemoryHybridRetriever()

    for doc in data["documents"]:
        vec = embed_local(f"{doc['page_title']}\n{doc['heading']}\n{doc['chunk_text']}")
        retriever.add_chunk(
            IndexedChunk(
                id=doc["id"],
                page_id=doc["page_id"],
                workspace_id=doc["workspace_id"],
                page_title=doc["page_title"],
                heading=doc["heading"],
                chunk_index=int(doc["chunk_index"]),
                chunk_text=doc["chunk_text"],
                acl_tags=list(doc["acl_tags"]),
                embedding=vec,
            )
        )

    recall_hits = 0
    positive_cases = 0
    citation_correct = 0
    citation_total = 0
    grounded_hits = 0
    leaks = 0
    failed_cases: list[str] = []

    for case in data["cases"]:
        case_id = str(case["id"])
        question = str(case["question"])
        caller_tags = list(case["caller_acl_tags"])
        expected_pages = set(case.get("expected_page_ids", []))
        forbidden_pages = set(case.get("forbidden_page_ids", []))
        expected_terms = [t.lower() for t in case.get("expected_answer_terms", [])]
        forbidden_terms = [t.lower() for t in case.get("forbidden_answer_terms", [])]

        q_vec = embed_local(question)
        hits = await retriever.search(
            query=question,
            query_vector=q_vec,
            caller_acl_tags=caller_tags,
            top_k=top_k,
        )
        chat = synthesize_extractive_answer(question, hits)
        hit_pages = {h.page_id for h in hits}
        cit_pages = {c.page_id for c in chat.citations}
        answer_lower = chat.answer.lower()

        # Check forbidden pages or forbidden terms (zero-leak invariant)
        leaked_pages = (hit_pages | cit_pages) & forbidden_pages
        leaked_terms = [t for t in forbidden_terms if t in answer_lower]
        if leaked_pages or leaked_terms:
            leaks += 1
            failed_cases.append(f"{case_id}:permission_leak({leaked_pages},{leaked_terms})")

        if expected_pages:
            positive_cases += 1
            if expected_pages <= hit_pages:
                recall_hits += 1
            else:
                failed_cases.append(f"{case_id}:missed_expected_page")

            citation_total += len(chat.citations)
            citation_correct += sum(1 for c in chat.citations if c.page_id in expected_pages)

            if all(term in answer_lower for term in expected_terms) and "[1]" in chat.answer:
                grounded_hits += 1
            else:
                failed_cases.append(f"{case_id}:answer_grounding_mismatch")

    recall_at_k = recall_hits / max(1, positive_cases)
    citation_precision = citation_correct / max(1, citation_total)
    grounding_rate = grounded_hits / max(1, positive_cases)

    return EvalSummary(
        total_cases=len(data["cases"]),
        positive_cases=positive_cases,
        recall_at_k=round(recall_at_k, 4),
        citation_precision=round(citation_precision, 4),
        answer_grounding_rate=round(grounding_rate, 4),
        permission_leaks=leaks,
        failed_cases=failed_cases,
    )


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint enforcing CI quality gates."""
    parser = argparse.ArgumentParser(description="Run Nexus AI golden-set evaluations.")
    parser.add_argument("--golden", type=Path, default=DEFAULT_GOLDEN_PATH)
    parser.add_argument("--top-k", type=int, default=3)
    parser.add_argument("--min-recall", type=float, default=0.85)
    parser.add_argument("--min-grounding", type=float, default=0.85)
    parser.add_argument("--max-leaks", type=int, default=0)
    args = parser.parse_args(argv)

    _ = Settings(otel_enabled=False)
    summary = asyncio.run(run_eval_suite(args.golden, top_k=args.top_k))
    report: dict[str, Any] = {
        "total_cases": summary.total_cases,
        "positive_cases": summary.positive_cases,
        "recall_at_k": summary.recall_at_k,
        "citation_precision": summary.citation_precision,
        "answer_grounding_rate": summary.answer_grounding_rate,
        "permission_leaks": summary.permission_leaks,
        "failed_cases": summary.failed_cases,
    }
    print(json.dumps(report, indent=2))

    if summary.permission_leaks > args.max_leaks:
        return 2
    if summary.recall_at_k < args.min_recall or summary.answer_grounding_rate < args.min_grounding:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
