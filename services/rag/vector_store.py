"""Swappable VectorStore interface with pgvector (via Backend) and ChromaDB implementations."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from kubespot_common.config import settings
from kubespot_common.http import post_internal, request_json
from services.rag.embeddings import embed_text


class VectorStore(ABC):
    """Abstract vector store backend so pgvector and Chroma remain interchangeable."""

    @abstractmethod
    def sync(
        self, policies: list[dict[str, Any]], decision_chunks: list[dict[str, Any]]
    ) -> dict[str, Any]:
        """Persist policy documents and chunk embeddings."""

    @abstractmethod
    def query(self, query_text: str, top_k: int = 4) -> list[dict[str, Any]]:
        """Return nearest chunks with cosine ``distance``."""


class PgVectorStore(VectorStore):
    """Stores embeddings in PostgreSQL (pgvector) via the Backend system of record."""

    def sync(
        self, policies: list[dict[str, Any]], decision_chunks: list[dict[str, Any]]
    ) -> dict[str, Any]:
        ok, status, body = post_internal(
            "/internal/v1/policies/sync",
            {"policies": policies, "decision_chunks": decision_chunks},
            timeout=10.0,
        )
        if not ok:
            return {"ok": False, "status": status, "error": body}
        return {"ok": True, **(body if isinstance(body, dict) else {})}

    def query(self, query_text: str, top_k: int = 4) -> list[dict[str, Any]]:
        vec = embed_text(query_text)
        ok, _status, body = request_json(
            "POST",
            settings.backend_url.rstrip("/") + "/api/v1/policies/search",
            json_body={"embedding": vec, "top_k": top_k},
            timeout=5.0,
        )
        if ok and isinstance(body, dict):
            return list(body.get("chunks") or [])
        return []


class ChromaVectorStore(VectorStore):
    """Optional local ChromaDB fallback adapter."""

    def __init__(self, path: str = "chroma_db", collection_name: str = "kubespot_policies") -> None:
        self.path = path
        self.collection_name = collection_name
        self._col: Any = None

    def _get_col(self) -> Any:
        if self._col is None:
            import chromadb

            client = chromadb.PersistentClient(path=self.path)
            self._col = client.get_or_create_collection(
                name=self.collection_name, metadata={"hnsw:space": "cosine"}
            )
        return self._col

    def sync(
        self, policies: list[dict[str, Any]], decision_chunks: list[dict[str, Any]]
    ) -> dict[str, Any]:
        col = self._get_col()
        all_chunks = [ch for p in policies for ch in p.get("chunks", [])] + decision_chunks
        if not all_chunks:
            return {"ok": True, "chunks": 0}
        col.upsert(
            ids=[f"{c['doc_id']}_{c.get('chunk_index', 0)}" for c in all_chunks],
            embeddings=[c["embedding"] for c in all_chunks],
            documents=[c["content"] for c in all_chunks],
            metadatas=[{"source": c["source"], "kind": c["kind"]} for c in all_chunks],
        )
        return {"ok": True, "chunks": len(all_chunks)}

    def query(self, query_text: str, top_k: int = 4) -> list[dict[str, Any]]:
        col = self._get_col()
        res = col.query(
            query_embeddings=[embed_text(query_text)],
            n_results=top_k,
            include=["documents", "metadatas", "distances"],
        )
        docs = (res.get("documents") or [[]])[0]
        metas = (res.get("metadatas") or [[]])[0]
        dists = (res.get("distances") or [[]])[0]
        ids = (res.get("ids") or [[]])[0]
        return [
            {
                "doc_id": doc_id,
                "source": (meta or {}).get("source", "chroma"),
                "kind": (meta or {}).get("kind", "policy"),
                "content": doc,
                "meta": meta or {},
                "distance": round(float(dist), 4),
            }
            for doc_id, doc, meta, dist in zip(ids, docs, metas, dists, strict=False)
        ]


def build_vector_store() -> VectorStore:
    if settings.vector_store.lower() == "chroma":
        return ChromaVectorStore()
    return PgVectorStore()
