"""Unit tests for chunking, deterministic embeddings, ACL tagging, and event handling."""

from __future__ import annotations

import uuid

from app.chunker import chunk_document
from app.config import Settings
from app.embedder import LocalHashEmbedder
from app.store import InMemoryChunkStore
from app.worker import IndexerProcessor


def test_chunker_preserves_headings_and_overlap() -> None:
    """Chunker splits sections by headings and handles long bodies with overlap."""
    md = (
        "## Overview\n"
        + ("Kubernetes pod restart procedure. " * 25)
        + "\n## Verification\n"
        + "Check readiness probes and logs."
    )
    chunks = chunk_document("Runbook", md, chunk_size=200, overlap=40)
    assert len(chunks) >= 3
    assert chunks[0].heading == "Overview"
    assert chunks[-1].heading == "Verification"


async def test_processor_handles_updated_shared_archived_and_reindex() -> None:
    """Processor chunks, embeds, updates ACL tags on share, and deletes on archive."""
    settings = Settings(kafka_enabled=False, otel_enabled=False)
    store = InMemoryChunkStore()
    embedder = LocalHashEmbedder(dim=384)
    processor = IndexerProcessor(store=store, embedder=embedder, settings=settings)

    page_id = str(uuid.uuid4())
    org_id = str(uuid.uuid4())
    ws_id = str(uuid.uuid4())

    await processor.handle_event(
        {
            "event_type": "page.updated",
            "organization_id": org_id,
            "workspace_id": ws_id,
            "page_id": page_id,
            "title": "Kafka Guide",
            "content_text": "## Setup\nConfigure Redpanda bootstrap servers and schema registry.",
            "version": 1,
            "is_archived": False,
            "acl_tags": [f"ws:{ws_id}"],
        }
    )
    assert page_id in store.chunks
    assert len(store.chunks[page_id][0].embedding) == 384
    assert store.chunks[page_id][0].acl_tags == [f"ws:{ws_id}"]

    # page.shared updates ACL tags in-place
    user_id = str(uuid.uuid4())
    await processor.handle_event(
        {
            "event_type": "page.shared",
            "page_id": page_id,
            "acl_tags": [f"ws:{ws_id}", f"user:{user_id}"],
        }
    )
    assert store.chunks[page_id][0].acl_tags == [f"ws:{ws_id}", f"user:{user_id}"]

    # index.requested reloads from store and re-indexes
    store.pages[page_id] = {
        "organization_id": org_id,
        "workspace_id": ws_id,
        "page_id": page_id,
        "title": "Kafka Guide v2",
        "content_text": "Updated content for reindex.",
        "version": 2,
        "is_archived": False,
        "acl_tags": [f"ws:{ws_id}", f"user:{user_id}"],
    }
    await processor.handle_event({"event_type": "index.requested", "page_id": page_id})
    assert store.chunks[page_id][0].page_title == "Kafka Guide v2"

    # archiving removes chunks
    await processor.handle_event(
        {
            "event_type": "page.updated",
            "organization_id": org_id,
            "workspace_id": ws_id,
            "page_id": page_id,
            "title": "Kafka Guide v2",
            "content_text": "",
            "version": 3,
            "is_archived": True,
            "acl_tags": [f"ws:{ws_id}"],
        }
    )
    assert page_id not in store.chunks
