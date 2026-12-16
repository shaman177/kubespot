"""RAG Policy Engine: Markdown chunking, decision indexing, guardrail, live state, LLM chain."""

from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path
from typing import Any

import requests
import yaml  # type: ignore[import-untyped]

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


DECISION_INTENT_RE = re.compile(
    r"\b(why|placed|land|landed|scheduled|selected|chosen|decision|decisions|"
    r"candidate|candidates|score|scored|scoring|reclaim|reclaimed|reclamation|"
    r"evict|evicted|eviction|latest pod|last pod|critical pod|worker-\d+)\b",
    re.IGNORECASE,
)
DECISION_ID_RE = re.compile(r"\bdec-[a-z0-9]+\b", re.IGNORECASE)


def match_decisions_for_question(
    question: str,
    decisions: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Match decisions referenced by decision_id, pod_name, selected_node, or placement intent."""
    if not decisions:
        return []
    q_lower = question.lower()
    id_match = DECISION_ID_RE.search(q_lower)
    if id_match:
        did = id_match.group(0)
        exact = [d for d in decisions if str(d.get("decision_id", "")).lower() == did]
        if exact:
            return exact[:2]

    by_pod = [
        d
        for d in decisions
        if d.get("pod_name") and str(d["pod_name"]).lower() in q_lower
    ]
    if by_pod:
        return by_pod[:2]

    by_node = [
        d
        for d in decisions
        if d.get("selected_node") and str(d["selected_node"]).lower() in q_lower
    ]
    if by_node:
        return by_node[:2]

    if DECISION_INTENT_RE.search(q_lower):
        return decisions[:2]
    return []


def is_decision_question(question: str, decisions: list[dict[str, Any]] | None = None) -> bool:
    if DECISION_ID_RE.search(question) or DECISION_INTENT_RE.search(question):
        return True
    q_lower = question.lower()
    for d in decisions or []:
        pod = str(d.get("pod_name") or "").lower()
        node = str(d.get("selected_node") or "").lower()
        if (pod and pod in q_lower) or (node and node in q_lower):
            return True
    return False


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

    def _fetch_recent_decisions(self) -> list[dict[str, Any]]:
        ok, _code, body = request_json(
            "GET",
            settings.backend_url.rstrip("/") + "/api/v1/decisions?limit=25",
            timeout=2.5,
            retries=0,
        )
        if ok and isinstance(body, dict):
            return list(body.get("decisions") or [])
        return []

    def answer(self, question: str, top_k: int = 4, backend: str | None = None) -> dict[str, Any]:
        live = fetch_live_state()
        decisions = self._fetch_recent_decisions()
        matched_decisions = match_decisions_for_question(question, decisions)
        decision_intent = is_decision_question(question, decisions)

        ret = self.retrieve(question, top_k=top_k)
        chunks = ret["chunks"]
        # Decision/pod/node questions bypass the vector distance guardrail via structured decision lookup,
        # while still attaching top policy chunks for grounded citations.
        if matched_decisions and not chunks:
            chunks = (ret.get("all_candidates") or [])[:2]

        sources: list[dict[str, Any]] = [
            {
                "source": f"decision:{d['decision_id']}",
                "distance": 0.0,
                "excerpt": summarize_decision_record(d)[:220],
            }
            for d in matched_decisions
        ] + [
            {"source": c["source"], "distance": c["distance"], "excerpt": c["content"][:220]}
            for c in chunks
        ]

        if not chunks and not matched_decisions:
            if decision_intent:
                return {
                    "answer": (
                        f"{live['summary']}\n\n"
                        "No scheduling decisions have been recorded yet. Deploy a workload with "
                        "`schedulerName: kubespot-scheduler` or run the demo first."
                    ),
                    "sources": [],
                    "engine_used": "structured_decision",
                    "live_state": live,
                }
            return {
                "answer": "No matching policy or scheduling record found for that question.",
                "sources": [],
                "engine_used": "guardrail",
                "live_state": live,
            }

        decision_context = "\n".join(summarize_decision_record(d) for d in matched_decisions)
        policy_context = "\n\n".join(f"[{c['source']}] {c['content']}" for c in chunks)
        context = "\n\n".join(part for part in (decision_context, policy_context) if part)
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

        # Deterministic structured / retrieval-only fallback
        lines: list[str] = []
        if matched_decisions:
            lines.append("Structured decision records:")
            lines.extend(f"- {summarize_decision_record(d)}" for d in matched_decisions)
        if chunks:
            lines.append("Matching policy citations:")
            lines.extend(f"- **{c['source']}**: {c['content']}" for c in chunks)
        return {
            "answer": f"{live['summary']}\n\n" + "\n".join(lines),
            "sources": sources,
            "engine_used": "structured_decision" if matched_decisions and not ret["chunks"] else "retrieval_only",
            "live_state": live,
        }
