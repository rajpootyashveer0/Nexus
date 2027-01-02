"""FastAPI application for Nexus AI Service (hybrid RAG, LLM router, caching, budgets, agents)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any, Protocol

import httpx
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Response, status
from pydantic import BaseModel, Field

from app.auth import CallerContext, get_caller_context
from app.config import Settings, get_settings
from app.generator import draft_agent_edit, generate_rag_answer, summarize_or_rewrite
from app.logging import configure_logging
from app.retrieval import HybridRetriever, PostgresHybridRetriever, embed_query
from app.router import (
    BudgetController,
    CoreApiBudgetController,
    InMemoryResponseCache,
    LLMRouter,
    RedisResponseCache,
    ResponseCache,
    UsagePublisher,
)
from app.telemetry import setup_telemetry


class SearchRequest(BaseModel):
    """Hybrid search request."""

    query: str = Field(min_length=1, max_length=1000)
    top_k: int = Field(default=5, ge=1, le=20)
    workspace_id: str | None = None


class SearchHitResponse(BaseModel):
    """Ranked search hit with citation metadata."""

    chunk_id: str
    page_id: str
    workspace_id: str
    page_title: str
    heading: str
    chunk_index: int
    snippet: str
    score: float
    vector_score: float
    keyword_score: float


class SearchResponse(BaseModel):
    """Hybrid search response."""

    query: str
    results: list[SearchHitResponse]


class ChatRequest(BaseModel):
    """RAG chat request."""

    question: str = Field(min_length=1, max_length=2000)
    top_k: int = Field(default=5, ge=1, le=15)
    workspace_id: str | None = None
    organization_id: str | None = None


class CitationResponse(BaseModel):
    """Grounded citation linking answer claim to source page."""

    index: int
    page_id: str
    page_title: str
    heading: str
    snippet: str
    score: float


class ChatResponse(BaseModel):
    """RAG chat response with inline citations and cost/cache telemetry."""

    answer: str
    citations: list[CitationResponse]
    model: str
    prompt_version: str = "rag_chat@v1"
    cached: bool = False
    estimated_cost_usd: float = 0.0
    latency_ms: float = 0.0


class TextTransformRequest(BaseModel):
    """Summarize or rewrite request."""

    text: str = Field(min_length=1, max_length=20000)
    instruction: str | None = Field(default=None, max_length=500)
    organization_id: str | None = None


class TextTransformResponse(BaseModel):
    """Summarize or rewrite result."""

    result: str
    model: str
    prompt_version: str
    cached: bool = False
    estimated_cost_usd: float = 0.0
    latency_ms: float = 0.0


class AgentProposeRequest(BaseModel):
    """Ask the edit agent to propose an edit to a page (approval required before apply)."""

    page_id: str
    instruction: str = Field(min_length=1, max_length=2000)
    organization_id: str | None = None


class AgentProposeResponse(BaseModel):
    """Pending agent edit proposal returned to the user for approval."""

    proposal: dict[str, Any]
    cached: bool
    estimated_cost_usd: float


class ProposalClient(Protocol):
    """Protocol for fetching pages and creating pending proposals in Core API."""

    async def get_page(self, page_id: str, auth_headers: dict[str, str]) -> dict[str, Any]:
        """Fetch page metadata & role."""

    async def create_proposal(
        self, page_id: str, payload: dict[str, Any], auth_headers: dict[str, str]
    ) -> dict[str, Any]:
        """Persist a pending edit proposal (never mutating the page)."""


class CoreApiProposalClient:
    """HTTP client talking to Core API page/proposal endpoints."""

    def __init__(self, settings: Settings) -> None:
        self.base_url = settings.core_api_url.rstrip("/")

    async def get_page(self, page_id: str, auth_headers: dict[str, str]) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=10.0) as client:
            res = await client.get(
                f"{self.base_url}/api/v1/pages/{page_id}", headers=auth_headers
            )
        if res.status_code >= 400:
            raise HTTPException(status_code=res.status_code, detail=res.text)
        return dict(res.json())

    async def create_proposal(
        self, page_id: str, payload: dict[str, Any], auth_headers: dict[str, str]
    ) -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=10.0) as client:
            res = await client.post(
                f"{self.base_url}/api/v1/pages/{page_id}/proposals",
                headers=auth_headers,
                json=payload,
            )
        if res.status_code >= 400:
            raise HTTPException(status_code=res.status_code, detail=res.text)
        return dict(res.json())


_retriever_singleton: HybridRetriever | None = None
_cache_singleton: ResponseCache | None = None
_budget_singleton: BudgetController | None = None
_usage_publisher_singleton: UsagePublisher | None = None


def get_retriever(settings: Settings = Depends(get_settings)) -> HybridRetriever:
    """Dependency returning configured HybridRetriever (overrideable in tests)."""
    global _retriever_singleton
    if _retriever_singleton is None:
        _retriever_singleton = PostgresHybridRetriever(
            database_url=settings.database_url,
            opensearch_url=settings.opensearch_url,
            opensearch_index=settings.opensearch_index,
        )
    return _retriever_singleton


def get_cache(settings: Settings = Depends(get_settings)) -> ResponseCache:
    """Dependency returning response cache."""
    global _cache_singleton
    if _cache_singleton is None:
        _cache_singleton = (
            RedisResponseCache(settings.redis_url)
            if settings.redis_url
            else InMemoryResponseCache()
        )
    return _cache_singleton


def get_budget_controller(settings: Settings = Depends(get_settings)) -> BudgetController:
    """Dependency returning per-tenant AI budget controller."""
    global _budget_singleton
    if _budget_singleton is None:
        _budget_singleton = CoreApiBudgetController(settings)
    return _budget_singleton


def get_usage_publisher(settings: Settings = Depends(get_settings)) -> UsagePublisher:
    """Dependency returning usage.logged Kafka publisher."""
    global _usage_publisher_singleton
    if _usage_publisher_singleton is None:
        _usage_publisher_singleton = UsagePublisher(settings)
    return _usage_publisher_singleton


def get_proposal_client(settings: Settings = Depends(get_settings)) -> ProposalClient:
    """Dependency returning Core API proposal client."""
    return CoreApiProposalClient(settings)


def get_llm_router(
    settings: Settings = Depends(get_settings),
    cache: ResponseCache = Depends(get_cache),
    budgets: BudgetController = Depends(get_budget_controller),
    publisher: UsagePublisher = Depends(get_usage_publisher),
) -> LLMRouter:
    """Assemble centralized LLMRouter."""
    return LLMRouter(settings=settings, cache=cache, budgets=budgets, usage_publisher=publisher)


def _resolve_org_id(explicit: str | None, caller: CallerContext) -> str:
    if explicit:
        return explicit
    return caller.organization_ids[0] if caller.organization_ids else ""


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build and configure Nexus AI FastAPI application."""
    cfg = settings or get_settings()
    configure_logging(cfg.service_name, cfg.log_level)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        if _usage_publisher_singleton is not None:
            await _usage_publisher_singleton.start()
        yield
        if _usage_publisher_singleton is not None:
            await _usage_publisher_singleton.stop()
        if isinstance(_retriever_singleton, PostgresHybridRetriever):
            await _retriever_singleton.close()

    app = FastAPI(
        title="Nexus AI Service",
        version="0.1.0",
        description=(
            "Permission-aware hybrid RAG, centralized LLM router, caching, budgets & agents."
        ),
        lifespan=lifespan,
    )
    setup_telemetry(app, cfg)

    router = APIRouter(prefix="/api/v1/ai", tags=["ai"])

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/readyz")
    async def readyz() -> dict[str, str]:
        return {"status": "ready"}

    @app.get("/metrics")
    async def metrics() -> Response:
        body = (
            "# HELP nexus_service_up Whether nexus-ai is serving traffic.\n"
            "# TYPE nexus_service_up gauge\n"
            'nexus_service_up{service="nexus-ai"} 1\n'
        )
        return Response(content=body, media_type="text/plain; version=0.0.4")

    @router.post("/search", response_model=SearchResponse)
    async def hybrid_search(
        payload: SearchRequest,
        caller: CallerContext = Depends(get_caller_context),
        retriever: HybridRetriever = Depends(get_retriever),
        app_settings: Settings = Depends(get_settings),
    ) -> SearchResponse:
        q_vec = await embed_query(
            payload.query,
            provider=app_settings.embedding_provider,
            model=app_settings.embedding_model,
            dim=app_settings.embedding_dim,
            api_base=app_settings.embedding_api_base,
            api_key=app_settings.embedding_api_key,
        )
        hits = await retriever.search(
            query=payload.query,
            query_vector=q_vec,
            caller_acl_tags=caller.acl_tags,
            top_k=payload.top_k,
            workspace_id=payload.workspace_id,
        )
        return SearchResponse(
            query=payload.query,
            results=[
                SearchHitResponse(
                    chunk_id=h.chunk_id,
                    page_id=h.page_id,
                    workspace_id=h.workspace_id,
                    page_title=h.page_title,
                    heading=h.heading,
                    chunk_index=h.chunk_index,
                    snippet=h.chunk_text[:280],
                    score=h.score,
                    vector_score=h.vector_score,
                    keyword_score=h.keyword_score,
                )
                for h in hits
            ],
        )

    @router.post("/chat", response_model=ChatResponse)
    async def rag_chat(
        payload: ChatRequest,
        caller: CallerContext = Depends(get_caller_context),
        retriever: HybridRetriever = Depends(get_retriever),
        llm_router: LLMRouter = Depends(get_llm_router),
        app_settings: Settings = Depends(get_settings),
    ) -> ChatResponse:
        q_vec = await embed_query(
            payload.question,
            provider=app_settings.embedding_provider,
            model=app_settings.embedding_model,
            dim=app_settings.embedding_dim,
            api_base=app_settings.embedding_api_base,
            api_key=app_settings.embedding_api_key,
        )
        hits = await retriever.search(
            query=payload.question,
            query_vector=q_vec,
            caller_acl_tags=caller.acl_tags,
            top_k=payload.top_k,
            workspace_id=payload.workspace_id,
        )
        org_id = _resolve_org_id(payload.organization_id, caller)
        result = await generate_rag_answer(
            payload.question,
            hits,
            router=llm_router,
            caller=caller,
            organization_id=org_id,
        )
        return ChatResponse(
            answer=result.answer,
            citations=[
                CitationResponse(
                    index=c.index,
                    page_id=c.page_id,
                    page_title=c.page_title,
                    heading=c.heading,
                    snippet=c.snippet,
                    score=c.score,
                )
                for c in result.citations
            ],
            model=result.model,
            prompt_version=result.prompt_version,
            cached=result.cached,
            estimated_cost_usd=result.estimated_cost_usd,
            latency_ms=result.latency_ms,
        )

    @router.post("/summarize", response_model=TextTransformResponse)
    async def summarize(
        payload: TextTransformRequest,
        caller: CallerContext = Depends(get_caller_context),
        llm_router: LLMRouter = Depends(get_llm_router),
    ) -> TextTransformResponse:
        text, model, prompt_ver, cached, cost, latency = await summarize_or_rewrite(
            mode="summarize",
            text=payload.text,
            instruction=payload.instruction,
            router=llm_router,
            caller=caller,
            organization_id=_resolve_org_id(payload.organization_id, caller),
        )
        return TextTransformResponse(
            result=text,
            model=model,
            prompt_version=prompt_ver,
            cached=cached,
            estimated_cost_usd=cost,
            latency_ms=latency,
        )

    @router.post("/rewrite", response_model=TextTransformResponse)
    async def rewrite(
        payload: TextTransformRequest,
        caller: CallerContext = Depends(get_caller_context),
        llm_router: LLMRouter = Depends(get_llm_router),
    ) -> TextTransformResponse:
        text, model, prompt_ver, cached, cost, latency = await summarize_or_rewrite(
            mode="rewrite",
            text=payload.text,
            instruction=payload.instruction,
            router=llm_router,
            caller=caller,
            organization_id=_resolve_org_id(payload.organization_id, caller),
        )
        return TextTransformResponse(
            result=text,
            model=model,
            prompt_version=prompt_ver,
            cached=cached,
            estimated_cost_usd=cost,
            latency_ms=latency,
        )

    @router.post("/agent/propose", response_model=AgentProposeResponse)
    async def agent_propose(
        payload: AgentProposeRequest,
        caller: CallerContext = Depends(get_caller_context),
        llm_router: LLMRouter = Depends(get_llm_router),
        proposal_client: ProposalClient = Depends(get_proposal_client),
    ) -> AgentProposeResponse:
        page = await proposal_client.get_page(payload.page_id, caller.auth_headers)
        if page.get("effective_role") not in ("editor", "owner"):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Requires editor or owner role to propose edits",
            )

        org_id = _resolve_org_id(payload.organization_id, caller)
        (
            proposed_title,
            proposed_text,
            proposed_json,
            rationale,
            prompt_version,
            model,
            cached,
            cost,
        ) = await draft_agent_edit(
            title=str(page["title"]),
            content_text=str(page.get("content_text", "")),
            instruction=payload.instruction,
            router=llm_router,
            caller=caller,
            organization_id=org_id,
        )

        created = await proposal_client.create_proposal(
            payload.page_id,
            {
                "instruction": payload.instruction,
                "proposed_title": proposed_title,
                "proposed_content_text": proposed_text,
                "proposed_content_json": proposed_json,
                "rationale": rationale,
                "prompt_version": prompt_version,
                "model": model,
            },
            caller.auth_headers,
        )
        return AgentProposeResponse(
            proposal=created,
            cached=cached,
            estimated_cost_usd=cost,
        )

    app.include_router(router)
    return app


app = create_app()
