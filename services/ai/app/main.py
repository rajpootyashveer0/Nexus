"""FastAPI application for Nexus AI Service (hybrid search, RAG chat, summarize/rewrite)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import APIRouter, Depends, FastAPI
from pydantic import BaseModel, Field

from app.auth import CallerContext, get_caller_context
from app.config import Settings, get_settings
from app.generator import generate_rag_answer, summarize_or_rewrite
from app.logging import configure_logging
from app.retrieval import HybridRetriever, PostgresHybridRetriever, embed_query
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


class CitationResponse(BaseModel):
    """Grounded citation linking answer claim to source page."""

    index: int
    page_id: str
    page_title: str
    heading: str
    snippet: str
    score: float


class ChatResponse(BaseModel):
    """RAG chat response with inline citations."""

    answer: str
    citations: list[CitationResponse]
    model: str


class TextTransformRequest(BaseModel):
    """Summarize or rewrite request."""

    text: str = Field(min_length=1, max_length=20000)
    instruction: str | None = Field(default=None, max_length=500)


class TextTransformResponse(BaseModel):
    """Summarize or rewrite result."""

    result: str
    model: str


_retriever_singleton: HybridRetriever | None = None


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


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build and configure Nexus AI FastAPI application."""
    cfg = settings or get_settings()
    configure_logging(cfg.service_name, cfg.log_level)

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        yield
        if isinstance(_retriever_singleton, PostgresHybridRetriever):
            await _retriever_singleton.close()

    app = FastAPI(
        title="Nexus AI Service",
        version="0.1.0",
        description="Permission-aware hybrid search, reranking, and RAG chat with citations.",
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
        result = await generate_rag_answer(payload.question, hits, app_settings)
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
        )

    @router.post("/summarize", response_model=TextTransformResponse)
    async def summarize(
        payload: TextTransformRequest,
        _caller: CallerContext = Depends(get_caller_context),
        app_settings: Settings = Depends(get_settings),
    ) -> TextTransformResponse:
        result, model = await summarize_or_rewrite(
            mode="summarize",
            text=payload.text,
            instruction=payload.instruction,
            settings=app_settings,
        )
        return TextTransformResponse(result=result, model=model)

    @router.post("/rewrite", response_model=TextTransformResponse)
    async def rewrite(
        payload: TextTransformRequest,
        _caller: CallerContext = Depends(get_caller_context),
        app_settings: Settings = Depends(get_settings),
    ) -> TextTransformResponse:
        result, model = await summarize_or_rewrite(
            mode="rewrite",
            text=payload.text,
            instruction=payload.instruction,
            settings=app_settings,
        )
        return TextTransformResponse(result=result, model=model)

    app.include_router(router)
    return app


app = create_app()
