"""RAG observability assistant over KubeSopt docs and scheduling decisions."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
from collections.abc import Iterable
from typing import Any

import requests

from config import settings

AUTO_BACKEND = "Auto (Gemini -> Local Qwen)"
CLOUD_BACKEND = "Cloud (Gemini 2.5 Flash)"
LOCAL_BACKEND = "Local Edge (Ollama Qwen)"
BACKENDS = (AUTO_BACKEND, CLOUD_BACKEND, LOCAL_BACKEND)

EMBEDDING = None
COLLECTION = None

FALLBACK_DOCS = [
    "KubeSopt is a custom Python Kubernetes scheduler that predicts 5-minute CPU load with XGBoost and binds Pending pods to the best-scoring worker node.",
    "A Kubernetes pod stays Pending when no node satisfies its resource requests, taints, nodeSelector or affinity, or when its custom scheduler is not running.",
    "OOMKilled (exit code 137) means a container exceeded its memory limit. CrashLoopBackOff means a container exits repeatedly and Kubernetes backs off restarts.",
    "KubeSopt suitability score = (100 - predicted_cpu_5m) + (ram_avail_mb / 120) - (pod_count * 0.5). Higher is better.",
]


def _hash(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:16]


def _collection():
    global EMBEDDING, COLLECTION
    if COLLECTION is not None:
        return COLLECTION
    import chromadb
    from chromadb.utils import embedding_functions

    settings.chroma_dir.mkdir(parents=True, exist_ok=True)
    if EMBEDDING is None:
        EMBEDDING = embedding_functions.DefaultEmbeddingFunction()
    client = chromadb.PersistentClient(path=str(settings.chroma_dir))
    COLLECTION = client.get_or_create_collection(
        name=settings.rag_collection,
        embedding_function=EMBEDDING,
        metadata={"hnsw:space": "cosine"},
    )
    return COLLECTION


def load_knowledge_docs() -> list[tuple[str, str, dict]]:
    docs: list[tuple[str, str, dict]] = []
    if settings.knowledge_dir.exists():
        for path in sorted(settings.knowledge_dir.glob("*.md")):
            text = path.read_text(encoding="utf-8").strip()
            if text:
                docs.append(
                    (
                        f"doc_{path.stem}",
                        text,
                        {"source": path.name, "kind": "knowledge"},
                    )
                )
    if not docs:
        docs = [
            (f"doc_fallback_{i}", text, {"source": "fallback", "kind": "knowledge"})
            for i, text in enumerate(FALLBACK_DOCS)
        ]
    return docs


def iter_log_entries() -> Iterable[dict]:
    path = settings.log_file
    if not path.exists():
        return
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(entry, dict):
                yield entry


def summarize_log(entry: dict) -> str:
    status = entry.get("status", "scheduled")
    pod = entry.get("pod", "unknown pod")
    timestamp = entry.get("timestamp", "unknown time")

    if status in ("scheduled", "dry_run"):
        details = "; ".join(
            f"{c.get('node_name')} (CPU now: {c.get('cpu_now')}%, "
            f"slope: {c.get('cpu_slope')}%, predicted 5m CPU: "
            f"{c.get('predicted_cpu_5m')}%, free RAM: {c.get('ram_avail_mb')} MB, "
            f"active pods: {c.get('pod_count')}, ML score: "
            f"{c.get('suitability_score')})"
            for c in entry.get("candidates", [])
        )
        tie = entry.get("tie_break", {}).get("rule")
        return (
            f"Scheduling decision at {timestamp}: pod {pod} was placed on node "
            f"{entry.get('selected_node')} with winning score "
            f"{entry.get('winning_score')}. Tie-break rule: {tie}. "
            f"Candidate node metrics: {details}."
        )

    reasons = "; ".join(
        f"{f.get('node_name')}: {f.get('reason')}"
        for f in entry.get("filtered_out", [])
    )
    return (
        f"Unschedulable event at {timestamp}: pod {pod} could not be placed by "
        f"KubeSopt. Rejected nodes: {reasons}."
    )


def log_metadata(entry: dict) -> dict:
    return {
        "source": "scheduling_log",
        "kind": "decision",
        "pod": str(entry.get("pod", "")),
        "status": str(entry.get("status", "scheduled")),
        "selected_node": str(entry.get("selected_node") or ""),
        "timestamp": str(entry.get("timestamp", "")),
    }


def build_documents() -> list[tuple[str, str, dict]]:
    docs = load_knowledge_docs()
    for entry in iter_log_entries():
        text = summarize_log(entry)
        docs.append((f"log_{_hash(text)}", text, log_metadata(entry)))
    return docs


def _read_state() -> dict[str, str]:
    try:
        return json.loads(settings.index_state_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def _write_state(state: dict[str, str]) -> None:
    settings.index_state_path.parent.mkdir(parents=True, exist_ok=True)
    settings.index_state_path.write_text(json.dumps(state, indent=2), encoding="utf-8")


def refresh_index(force: bool = False) -> dict:
    """Incrementally upsert changed documents and delete stale ones."""
    collection = _collection()
    docs = build_documents()
    hashes = {doc_id: _hash(text) for doc_id, text, _ in docs}
    state = _read_state()

    changed = [
        (doc_id, text, meta)
        for doc_id, text, meta in docs
        if force or state.get(doc_id) != hashes[doc_id]
    ]
    if changed:
        collection.upsert(
            ids=[item[0] for item in changed],
            documents=[item[1] for item in changed],
            metadatas=[item[2] for item in changed],
        )

    try:
        existing = set(collection.get()["ids"])
    except Exception:  # noqa: BLE001 - empty/new collection
        existing = set()
    stale = existing - set(hashes)
    if stale:
        collection.delete(ids=sorted(stale))

    _write_state(hashes)
    return {
        "documents": len(docs),
        "upserted": len(changed),
        "deleted": len(stale),
    }


def is_relevant(distance: float | None, threshold: float | None = None) -> bool:
    if distance is None:
        return False
    return float(distance) <= (settings.rag_max_distance if threshold is None else threshold)


def build_prompt(question: str, context: str, live: str = "") -> str:
    live_block = (
        f"\n\nLive cluster state (measured now via kubectl - treat it as ground "
        f"truth for counts, node names and pod status):\n{live}\n"
        if live
        else ""
    )
    return (
        "You are KubeSopt AI, an expert Kubernetes and ML scheduling observability "
        "assistant. Answer clearly and concisely using the retrieved context and "
        "the live cluster state. "
        "Cite exact numbers (CPU %, predicted 5m CPU %, RAM MB, ML scores) when they "
        "appear. If the context is insufficient, say so instead of inventing facts.\n\n"
        f"Retrieved context:\n{context}{live_block}\n"
        f"User question: {question}"
    )


def ask_gemini(prompt: str) -> str | None:
    api_key = os.environ.get("GEMINI_API_KEY")
    if not api_key:
        return None
    try:
        from google import genai
    except ImportError:
        return None

    kwargs: dict[str, Any] = {"api_key": api_key}
    try:
        from google.genai import types

        kwargs["http_options"] = types.HttpOptions(timeout=60_000)
    except Exception:  # noqa: BLE001 - older SDKs do not expose HttpOptions
        pass

    try:
        client = genai.Client(**kwargs)
        response = client.models.generate_content(
            model=settings.gemini_model, contents=prompt
        )
        return (response.text or "").strip() or None
    except Exception as exc:  # noqa: BLE001 - caller falls back to Ollama
        print(f"[WARN] Gemini failed ({exc}), falling back to local Ollama...")
        return None


def _strip_thinking(text: str) -> str:
    return re.sub(r"<think(?:ing)?>.*?</think(?:ing)?>", "", text, flags=re.S).strip()


def ask_ollama(prompt: str) -> str | None:
    base = settings.ollama_url.rstrip("/")
    try:
        tags = requests.get(base + "/api/tags", timeout=3).json()
        names = {model.get("name", "") for model in tags.get("models", [])}
        if settings.ollama_model not in names and not any(
            name.startswith(settings.ollama_model.split(":")[0]) for name in names
        ):
            print(f"[WARN] Ollama model {settings.ollama_model} is not pulled.")
            return None
    except Exception as exc:  # noqa: BLE001 - treat as unavailable
        print(f"[WARN] Ollama is not reachable: {exc}")
        return None

    url = base + "/api/generate"
    payload: dict[str, Any] = {
        "model": settings.ollama_model,
        "prompt": prompt,
        "stream": False,
    }
    if settings.ollama_model.split(":")[0].startswith("qwen3"):
        payload["think"] = False
    try:
        response = requests.post(url, json=payload, timeout=120)
        response.raise_for_status()
        answer = _strip_thinking(response.json().get("response", ""))
        return answer or None
    except Exception as exc:  # noqa: BLE001 - caller shows retrieval-only result
        print(f"[WARN] Ollama failed: {exc}")
        return None


def ask_kubesopt_rag(
    question: str,
    backend: str = AUTO_BACKEND,
    n_results: int = 3,
) -> tuple[str, list[str], str]:
    """Return ``(answer, retrieved_documents, engine_used)``."""
    try:
        from cluster_sync import cluster_snapshot, live_context, sync_decisions

        sync_decisions()  # pull new pod-side decisions before indexing
        live = live_context(cluster_snapshot())
    except Exception:  # noqa: BLE001 - RAG must work fully offline
        live = ""
    refresh_index()
    collection = _collection()
    results = collection.query(
        query_texts=[question],
        n_results=max(1, n_results),
        include=["documents", "distances"],
    )

    documents = results.get("documents", [[]])[0]
    distances = results.get("distances", [[]])[0]
    relevant = [
        doc
        for doc, distance in zip(documents, distances, strict=False)
        if is_relevant(distance)
    ]

    if not relevant and not live:
        return (
            "### Out of Scope\n"
            "I am **KubeSopt AI**, specialized in Kubernetes cluster telemetry, "
            "ML scheduling decisions, and pod diagnostics. Your question does not "
            "match any cluster metrics or Kubernetes documentation in my vector store.",
            [],
            "Guardrail Blocked",
        )

    context = "\n\n".join(f"- {doc}" for doc in relevant)
    prompt = build_prompt(question, context, live)

    if backend in (AUTO_BACKEND, CLOUD_BACKEND):
        answer = ask_gemini(prompt)
        if answer:
            return answer, relevant, "Gemini 2.5 Flash (Cloud)"

    if backend in (AUTO_BACKEND, LOCAL_BACKEND):
        answer = ask_ollama(prompt)
        if answer:
            return answer, relevant, f"Ollama {settings.ollama_model} (Local Edge)"

    return (
        "### Grounded Telemetry Retrieval\n"
        "*(Set `GEMINI_API_KEY` or start `ollama serve` for a generated answer.)*\n\n"
        + "\n\n".join(f"- {doc}" for doc in relevant),
        relevant,
        "Vector Retrieval Only",
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="KubeSopt RAG assistant")
    parser.add_argument("--reindex", action="store_true", help="rebuild the vector index and exit")
    parser.add_argument("--ask", help="ask a question from the command line")
    parser.add_argument("--backend", default=AUTO_BACKEND, choices=BACKENDS)
    parser.add_argument("--n-results", type=int, default=3)
    args = parser.parse_args()

    if args.reindex:
        print(refresh_index(force=True))
        return
    if args.ask:
        answer, sources, engine = ask_kubesopt_rag(
            args.ask, backend=args.backend, n_results=args.n_results
        )
        print(f"Engine: {engine}\n")
        print(answer)
        print("\nSources:")
        for source in sources:
            print(f"- {source[:160]}...")
        return
    parser.print_help()


if __name__ == "__main__":
    main()
