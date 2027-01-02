"""Hybrid Runbook & Past-Incident RAG for root-cause analysis and safe action suggestions."""

from __future__ import annotations

import hashlib
import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

TOKEN_RE = re.compile(r"[a-z0-9_]+")
ALLOWLIST = ("rollback", "scale", "cache_flush", "feature_flag_off")


@dataclass(frozen=True)
class RunbookDoc:
    """Parsed Markdown runbook document."""

    source: str
    title: str
    recommended_action: str
    content: str
    vector: list[float]


def _embed_text(text: str, dim: int = 64) -> list[float]:
    vec = [0.0] * dim
    tokens = TOKEN_RE.findall(text.lower())
    if not tokens:
        return vec
    for tok in tokens:
        digest = hashlib.sha256(tok.encode("utf-8")).digest()
        idx = int.from_bytes(digest[:2], "big") % dim
        sign = 1.0 if digest[2] % 2 == 0 else -1.0
        vec[idx] += sign
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


def _cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


def _keyword_score(query: str, text: str) -> float:
    q_tokens = set(TOKEN_RE.findall(query.lower()))
    d_tokens = set(TOKEN_RE.findall(text.lower()))
    if not q_tokens or not d_tokens:
        return 0.0
    return len(q_tokens & d_tokens) / len(q_tokens)


def _extract_action(text: str, filename: str) -> str:
    lower = text.lower()
    if "recommended allowlisted action:" in lower:
        for line in lower.splitlines():
            if "recommended allowlisted action:" in line:
                for act in ALLOWLIST:
                    if act in line:
                        return act
    if "spend" in filename or "ai_spend" in lower:
        return "feature_flag_off"
    if "latency" in filename or "p95_latency" in lower:
        return "scale"
    if "cache" in filename or "redis" in filename:
        return "cache_flush"
    return "rollback"


def load_runbooks(runbooks_dir: str | Path) -> list[RunbookDoc]:
    """Load Markdown runbooks from disk (or built-in defaults if directory is empty)."""
    path = Path(runbooks_dir)
    docs: list[RunbookDoc] = []
    if path.exists():
        for md_file in sorted(path.glob("*.md")):
            raw = md_file.read_text(encoding="utf-8")
            first_line = next(
                (ln.lstrip("# ").strip() for ln in raw.splitlines() if ln.strip()), ""
            )
            title = first_line or md_file.stem
            action = _extract_action(raw, md_file.name)
            docs.append(
                RunbookDoc(
                    source=f"docs/runbooks/{md_file.name}",
                    title=title,
                    recommended_action=action,
                    content=raw,
                    vector=_embed_text(f"{title}\n{raw}"),
                )
            )
    return docs


def default_parameters_for_action(action: str, service: str) -> dict[str, Any]:
    """Return safe default remediation parameters for an allowlisted action."""
    if action == "scale":
        return {"service": service, "replicas": 3}
    if action == "cache_flush":
        return {"key_prefix": "nexus:ai:cache:*"}
    if action == "feature_flag_off":
        return {"flag_name": "ai_expensive_models"}
    return {"service": service, "target_revision": "previous-healthy"}


class RunbookRagEngine:
    """Retrieves matching Markdown runbooks and past resolved incidents to diagnose anomalies."""

    def __init__(self, runbooks_dir: str | Path) -> None:
        self.runbooks = load_runbooks(runbooks_dir)

    def diagnose(
        self,
        *,
        service: str,
        metric_name: str,
        symptom_summary: str,
        past_incidents: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Return probable cause, suggested allowlisted action, citations, and similar incidents."""
        query = f"{service} {metric_name} {symptom_summary}"
        q_vec = _embed_text(query)

        scored_runbooks: list[tuple[float, RunbookDoc]] = []
        for rb in self.runbooks:
            kw = _keyword_score(query, f"{rb.title}\n{rb.content}")
            vec = max(0.0, _cosine(q_vec, rb.vector))
            metric_bonus = 0.5 if metric_name.lower() in rb.content.lower() else 0.0
            score = round(0.55 * kw + 0.35 * vec + metric_bonus, 4)
            scored_runbooks.append((score, rb))
        scored_runbooks.sort(key=lambda item: item[0], reverse=True)

        top_rb = scored_runbooks[0][1] if scored_runbooks else None
        suggested_action = top_rb.recommended_action if top_rb else "rollback"
        if suggested_action not in ALLOWLIST:
            suggested_action = "rollback"

        citations = [
            {
                "source": rb.source,
                "title": rb.title,
                "excerpt": rb.content.splitlines()[0][:180] if rb.content else rb.title,
                "score": score,
            }
            for score, rb in scored_runbooks[:2]
        ]

        similar_ids: list[str] = []
        if past_incidents:
            for inc in past_incidents:
                if inc.get("status") in {"mitigated", "resolved"} and (
                    inc.get("service") == service
                    or metric_name in str(inc.get("fingerprint", ""))
                ):
                    similar_ids.append(str(inc["id"]))

        cause_parts = [f"Matched runbook '{top_rb.title}' ({top_rb.source})" if top_rb else ""]
        if top_rb:
            causes = [
                ln.strip("-* ").strip()
                for ln in top_rb.content.splitlines()
                if "**" in ln and ln.strip().startswith(("1.", "2.", "3.", "-"))
            ]
            if causes:
                cause_parts.append("Likely causes: " + "; ".join(causes[:2]))
        if similar_ids:
            joined = ", ".join(similar_ids[:2])
            cause_parts.append(
                f"Correlated with {len(similar_ids)} past incident(s): {joined}."
            )
        probable_cause = " | ".join(p for p in cause_parts if p) or symptom_summary

        return {
            "probable_cause": probable_cause,
            "suggested_action": suggested_action,
            "suggested_parameters": default_parameters_for_action(suggested_action, service),
            "runbook_citations": citations,
            "similar_incident_ids": similar_ids[:5],
        }
