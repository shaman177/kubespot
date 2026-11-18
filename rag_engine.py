import json
import os
import requests
import chromadb
from chromadb.utils import embedding_functions

CHROMA_DIR = "D:/kubesopt/chroma_db"
LOG_FILE = "D:/kubesopt/scheduling_logs.jsonl"
OLLAMA_MODEL = "qwen3:8b"  # Update if 'ollama list' shows e.g. qwen2.5:7b or qwen:8b

ef = embedding_functions.DefaultEmbeddingFunction()
client = chromadb.PersistentClient(path=CHROMA_DIR)


def build_or_refresh_index():
    """Index Kubernetes troubleshooting docs + live KubeSopt ML scheduling logs into ChromaDB."""
    try:
        client.delete_collection("kubesopt_knowledge")
    except Exception:
        pass

    collection = client.create_collection(
        name="kubesopt_knowledge",
        embedding_function=ef,
        metadata={"hnsw:space": "cosine"},
    )

    documents = [
        "KubeSopt Architecture: KubeSopt is a custom Kubernetes scheduler written in Python. It watches for Pending pods with spec.schedulerName='kubesopt-scheduler', scrapes live CPU and RAM telemetry from Prometheus, predicts 5-minute future CPU load using an XGBoost regressor (R2=0.9915, RMSE=2.28%), and binds pods to the highest-scoring worker node.",
        "Kubernetes Pending State Troubleshooting: A pod stays in Pending state if no worker node satisfies its CPU/memory resource requests, if nodes have un-tolerated taints (such as control-plane NoSchedule), or if the custom scheduler specified in spec.schedulerName is not running.",
        "Kubernetes OOMKilled (Exit Code 137): Occurs when a container exceeds its memory limit defined in spec.containers[].resources.limits.memory. Fix by increasing memory limits or optimizing application heap usage.",
        "Kubernetes CrashLoopBackOff: Indicates a container starts, crashes repeatedly, and Kubernetes applies an exponential back-off delay. Check logs using 'kubectl logs <pod-name> --previous' and verify environment variables or liveness probes.",
        "KubeSopt ML Scoring Formula: Suitability Score = (100 - predicted_cpu_5m) + (ram_avail_mb / 120) - (pod_count * 0.5). Higher scores indicate healthier nodes with lower predicted future CPU contention and higher available RAM.",
    ]
    metadatas = [{"source": "k8s_docs"} for _ in documents]
    ids = [f"doc_{i}" for i in range(len(documents))]

    if os.path.exists(LOG_FILE):
        with open(LOG_FILE, "r", encoding="utf-8") as f:
            for idx, line in enumerate(f):
                line = line.strip()
                if not line:
                    continue
                entry = json.loads(line)
                candidate_details = "; ".join(
                    f"{c['node_name']} (CPU now: {c['cpu_now']}%, slope: {c['cpu_slope']}%, "
                    f"predicted 5m CPU: {c['predicted_cpu_5m']}%, free RAM: {c['ram_avail_mb']} MB, "
                    f"active pods: {c['pod_count']}, ML score: {c['suitability_score']})"
                    for c in entry.get("candidates", [])
                )
                summary = (
                    f"Scheduling Decision at {entry['timestamp']}: Pod '{entry['pod']}' was scheduled onto "
                    f"node '{entry['selected_node']}' with winning ML suitability score {entry['winning_score']}. "
                    f"Candidate node metrics evaluated: {candidate_details}."
                )
                documents.append(summary)
                metadatas.append({"source": "scheduling_log", "pod": entry["pod"]})
                ids.append(f"log_{idx}")

    collection.add(documents=documents, metadatas=metadatas, ids=ids)
    return len(documents)


def ask_kubesopt_rag(question: str, backend: str = "Auto (Gemini -> Local Qwen)", n_results: int = 3):
    """Retrieve relevant telemetry logs/docs with cosine distance guardrail + Hybrid LLM synthesis."""
    build_or_refresh_index()
    collection = client.get_collection(name="kubesopt_knowledge", embedding_function=ef)
    results = collection.query(
        query_texts=[question],
        n_results=n_results,
        include=["documents", "distances"],
    )

    docs = results["documents"][0] if results["documents"] else []
    distances = results["distances"][0] if results["distances"] else []

    # Guardrail: Reject out-of-scope queries (e.g. cricket scores)
    relevant_docs = [doc for doc, dist in zip(docs, distances) if dist < 0.72]

    if not relevant_docs:
        return (
            "### Out of Scope\n"
            "I am **KubeSopt AI**, specialized strictly in **Kubernetes cluster telemetry, ML scheduling decisions, and pod diagnostics**. "
            "Your question does not match any cluster metrics or Kubernetes documentation in my vector store.",
            [],
            "Guardrail Blocked",
        )

    context = "\n\n".join(f"- {doc}" for doc in relevant_docs)
    system_prompt = (
        "You are KubeSopt AI, an expert Kubernetes & ML scheduling observability assistant. "
        "Answer the user's question clearly, concisely, and naturally using ONLY the retrieved cluster telemetry and docs below. "
        "Cite exact numbers (CPU %, predicted 5m CPU %, RAM MB, ML scores) from the context.\n\n"
        f"Retrieved Context:\n{context}\n\nUser Question: {question}"
    )

    # 1. Cloud Primary: Google Gemini 2.5 Flash
    if backend in ("Auto (Gemini -> Local Qwen)", "Cloud (Gemini 2.5 Flash)"):
        api_key = os.environ.get("GEMINI_API_KEY")
        if api_key:
            try:
                from google import genai
                ai_client = genai.Client(api_key=api_key)
                response = ai_client.models.generate_content(model="gemini-2.5-flash", contents=system_prompt)
                return response.text, relevant_docs, "Gemini 2.5 Flash (Cloud)"
            except Exception as e:
                print(f"[WARN] Gemini failed ({e}), falling back to local Ollama...")

    # 2. Local Edge Fallback: Ollama Qwen 8B
    if backend in ("Auto (Gemini -> Local Qwen)", "Local Edge (Ollama Qwen)"):
        try:
            ollama_resp = requests.post(
                "http://localhost:11434/api/generate",
                json={"model": OLLAMA_MODEL, "prompt": system_prompt, "stream": False},
                timeout=120,
            )
            if ollama_resp.status_code == 200:
                return ollama_resp.json().get("response", ""), relevant_docs, f"Ollama {OLLAMA_MODEL} (Local Edge)"
        except Exception as e:
            print(f"[WARN] Ollama failed: {e}")

    return (
        "### Grounded Telemetry Retrieval *(Check GEMINI_API_KEY or start `ollama serve`)*\n\n"
        + "\n\n".join(f"- {doc}" for doc in relevant_docs),
        relevant_docs,
        "Vector Retrieval Only",
    )
