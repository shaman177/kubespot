"""RAG Policy Engine: Markdown chunking, decision indexing, guardrail, live state, LLM chain."""

from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path
from typing import Any

import requests
import yaml

from kubespot_common.config import settings
from kubespot_common.http import request_json
from services.rag.embeddings import embed_text
from services.rag.vector_store import VectorStore, build_vector_store


def parse_policy_file(path: Path) -> dict[str, Any]:
    raw = path.read_text(encoding="utf-8")
    meta: dict[str, Any] = {}
    body = raw
    if raw.startswith("---"):
        parts = raw.split("---", 2)
        if len(parts) == 3:
            loaded = yaml.safe_load(parts[1]) or {}
            if isinstance(loaded, dict):
                meta = loaded
            body = parts[2].strip()

    slug = str(meta.get("slug") or path.stem)
    title = str(meta.get("title") or slug.replace("-", " ").title())
    category = str(meta.get("category") or "general")
    content_hash = hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]

    chunks = chunk_markdown(body)
    chunk_rows = [
        {
            "doc_id": f"policy_{slug}",
            "source": f"policies/{path.name}",
            "kind": "policy",
            "chunk_index": idx,
            "content": chunk,
            "meta": {"slug": slug, "title": title, "category": category},
            "embedding": embed_text(f"{title}\n{chunk}"),
        }
        for idx, chunk in enumerate(chunks)
    ]

    return {
        "slug": slug,
        "title": title,
        "category": category,
        "file_path": f"policies/{path.name}",
        "content_hash": content_hash,
        "content": body,
        "meta": meta,
        "chunks": chunk_rows,
    }


def chunk_markdown(text: str, max_chars: int = 700) -> list[str]:
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    chunks: list[str] = []
    buf = ""
    for para in paragraphs:
        if buf and len(buf) + len(para) + 2 > max_chars:
            chunks.append(buf)
            buf = para
        else:
            buf = f"{buf}\n\n{para}".strip() if buf else para
    if buf:
        chunks.append(buf)
    return chunks or [text]


def summarize_decision_record(d: dict[str, Any]) -> str:
    pod = f"{d.get('pod_namespace', 'default')}/{d.get('pod_name', 'unknown')}"
    status = d.get("status", "unknown")
    node = d.get("selected_node") or "none"
    score = d.get("winning_score")
    mode = d.get("scoring_mode", "ml")
    verdict = d.get("safety_verdict", "approved")
    candidates = "; ".join(
        f"{c.get('node_name')} (cpu_now={c.get('cpu_now')}%, pred_cpu_5m={c.get('predicted_cpu_5m')}%, "
        f"pred_mem_5m={c.get('predicted_memory_5m')}%, score={c.get('suitability_score')})"
        for c in (d.get("candidates") or [])
    )
    filtered = "; ".join(
        f"{f.get('node_name')}: {f.get('reason')}" for f in (d.get("filtered_out") or [])
    )
    return (
        f"Decision {d.get('decision_id')} at {d.get('created_at')}: pod {pod} status={status}, "
        f"selected_node={node}, score={score}, mode={mode}, safety={verdict}. "
        f"Candidates: [{candidates or 'none'}]. Filtered out: [{filtered or 'none'}]."
    )


def fetch_live_state() -> dict[str, Any]:
    ok, _code, health = request_json(
        "GET", settings.backend_url.rstrip("/") + "/api/v1/health", timeout=2.0, retries=0
    )
    ok_n, _code_n, nodes_body = request_json(
        "GET", settings.backend_url.rstrip("/") + "/api/v1/nodes", timeout=2.0, retries=0
    )
    if not ok or not isinstance(health, dict):
        return {"available": False, "nodes": 0, "ready_nodes": 0, "pods": 0, "summary": "Live backend unreachable"}
    cluster = health.get("cluster") or {}
    nodes = (nodes_body or {}).get("nodes", []) if ok_n and isinstance(nodes_body, dict) else []
    node_desc = ", ".join(
        f"{n['name']} ({n['status']}, cpu={(n.get('metrics') or {}).get('cpu_pct', 'no data')}%)"
        for n in nodes
    )
    return {
        "available": True,
        "cluster_name": cluster.get("name", settings.cluster_name),
        "nodes": cluster.get("nodes", len(nodes)),
        "ready_nodes": cluster.get("ready_nodes", 0),
        "pods": cluster.get("pods", 0),
        "summary": (
            f"Live cluster {cluster.get('name', settings.cluster_name)}: "
            f"{cluster.get('ready_nodes', 0)}/{cluster.get('nodes', len(nodes))} nodes ready, "
            f"{cluster.get('pods', 0)} pods" + (f" [{node_desc}]" if node_desc else "")
        ),
    }


def ask_gemini(prompt: str) -> str | None:
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        return None
    try:
        from google import genai
    except ImportError:
        return None
    try:
        client = genai.Client(api_key=api_key)
        resp = client.models.generate_content(model=settings.gemini_model, contents=prompt)
        return (resp.text or "").strip() or None
    except Exception:  # noqa: BLE001
        return None


def ask_ollama(prompt: str) -> str | None:
    base = settings.ollama_url.rstrip("/")
    try:
        tags = requests.get(base + "/api/tags", timeout=2).json()
        names = {m.get("name", "") for m in tags.get("models", [])}
        prefix = settings.ollama_model.split(":")[0]
        if settings.ollama_model not in names and not any(n.startswith(prefix) for n in names):
            return None
        payload: dict[str, Any] = {
            "model": settings.ollama_model,
            "prompt": prompt,
            "stream": False,
        }
        if prefix.startswith("qwen3"):
            payload["think"] = False
        resp = requests.post(base + "/api/generate", json=payload, timeout=60)
        resp.raise_for_status()
        text = re.sub(r"<think(?:ing)?>.*?</think(?:ing)?>", "", resp.json().get("response", ""), flags=re.S).strip()
        return text or None
    except Exception:  # noqa: BLE001
        return None


class RagPolicyEngine:
    """Orchestrates policy indexing, vector retrieval, guardrail, and LLM explanations."""

    def __init__(self, store: VectorStore | None = None, policies_dir: Path | None = None) -> None:
        self.store = store or build_vector_store()
        self.policies_dir = policies_dir or settings.policies_dir

    def reindex(self) -> dict[str, Any]:
        policies: list[dict[str, Any]] = []
        if self.policies_dir.exists():
            for path in sorted(self.policies_dir.glob("*.md")):
                policies.append(parse_policy_file(path))

        decision_chunks: list[dict[str, Any]] = []
        ok, _code, body = request_json(
            "GET", settings.backend_url.rstrip("/") + "/api/v1/decisions?limit=50", timeout=3.0, retries=0
        )
        if ok and isinstance(body, dict):
            for d in body.get("decisions", []):
                text = summarize_decision_record(d)
                decision_chunks.append(
                    {
                        "doc_id": f"decision_{d['decision_id']}",
                        "source": f"decision:{d['decision_id']}",
                        "kind": "decision",
                        "chunk_index": 0,
                        "content": text,
                        "meta": {"decision_id": d["decision_id"], "pod": f"{d.get('pod_namespace')}/{d.get('pod_name')}"},
                        "embedding": embed_text(text),
                    }
                )
        res = self.store.sync(policies, decision_chunks)
        return {"policies_count": len(policies), "decisions_indexed": len(decision_chunks), **res}

    def retrieve(self, query: str, top_k: int = 4) -> dict[str, Any]:
        chunks = self.store.query(query, top_k=top_k)
        # Recalibrated relevance guardrail for 384-dim normalized cosine distance
        threshold = settings.rag_max_distance
        relevant = [c for c in chunks if float(c.get("distance", 1.0)) <= threshold]
        return {
            "relevant": bool(relevant),
            "threshold": threshold,
            "chunks": relevant,
            "all_candidates": chunks,
        }

    def answer(self, question: str, top_k: int = 4, backend: str | None = None) -> dict[str, Any]:
        live = fetch_live_state()
        ret = self.retrieve(question, top_k=top_k)
        chunks = ret["chunks"]
        sources = [{"source": c["source"], "distance": c["distance"], "excerpt": c["content"][:220]} for c in chunks]

        if not chunks:
            return {
                "answer": "No matching policy or scheduling record found for that question.",
                "sources": [],
                "engine_used": "guardrail",
                "live_state": live,
            }

        context = "\n\n".join(f"[{c['source']}] {c['content']}" for c in chunks)
        prompt = (
            "You are the KubeSpot Policy Assistant. Answer clearly using only the retrieved policies, "
            "scheduling records, and measured live cluster state below. Cite exact source paths and numbers.\n\n"
            f"Live cluster state: {live['summary']}\n\n"
            f"Retrieved context:\n{context}\n\n"
            f"Question: {question}"
        )

        if backend in (None, "auto", "gemini"):
            ans = ask_gemini(prompt)
            if ans:
                return {"answer": ans, "sources": sources, "engine_used": f"gemini:{settings.gemini_model}", "live_state": live}

        if backend in (None, "auto", "ollama"):
            ans = ask_ollama(prompt)
            if ans:
                return {"answer": ans, "sources": sources, "engine_used": f"ollama:{settings.ollama_model}", "live_state": live}

        # Deterministic retrieval-only fallback
        summary_lines = [f"- **{c['source']}**: {c['content']}" for c in chunks]
        return {
            "answer": (
                f"{live['summary']}\n\n"
                "Matching policy & decision records (retrieval-only mode):\n"
                + "\n".join(summary_lines)
            ),
            "sources": sources,
            "engine_used": "retrieval_only",
            "live_state": live,
        }
