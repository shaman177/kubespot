"""Streamlit dashboard for KubeSopt scheduling decisions and RAG queries."""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import streamlit as st

from accuracy_tracker import load_checks, summarize_checks
from config import settings

st.set_page_config(
    page_title="KubeSopt | ML + RAG Kubernetes Scheduler",
    layout="wide",
)

st.title("KubeSopt: ML-Powered Kubernetes Scheduler & RAG Observability")
st.caption(
    "Predictive workload placement (XGBoost + Prometheus) with hybrid "
    "cloud/edge RAG (ChromaDB + Gemini + Qwen)"
)


@st.cache_data(ttl=5)
def load_logs(path: str) -> list[dict]:
    file = Path(path)
    if not file.exists():
        return []
    entries: list[dict] = []
    with file.open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(entry, dict):
                entries.append(entry)
    return entries


@st.cache_data(ttl=60)
def load_model_meta(path: str) -> dict:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


@st.cache_data(ttl=30)
def load_accuracy() -> dict:
    return summarize_checks(load_checks())


logs = load_logs(str(settings.log_file))
scheduled = [
    entry
    for entry in logs
    if entry.get("status", "scheduled") in ("scheduled", "dry_run")
]
unschedulable = [entry for entry in logs if entry.get("status") == "unschedulable"]
meta = load_model_meta(str(settings.model_meta_path))
accuracy = load_accuracy()

selected_nodes = {entry.get("selected_node") for entry in scheduled if entry.get("selected_node")}

col1, col2, col3, col4, col5 = st.columns(5)
col1.metric("Nodes Observed", len(selected_nodes) or "—")
col2.metric("ML Scheduling Decisions", len(scheduled))
col3.metric(
    "Model R²",
    f"{meta['r2']:.4f}" if isinstance(meta.get("r2"), (int, float)) else "—",
)
col4.metric(
    "Prediction MAE",
    f"{accuracy['mae']:.2f}%" if accuracy.get("mae") is not None else "—",
)
col5.metric("Unschedulable Events", len(unschedulable))

if meta.get("dataset") == "synthetic":
    st.caption(
        "Model metrics come from synthetic telemetry; they measure fit to the "
        "simulator, not real-cluster accuracy."
    )

st.divider()
left_col, right_col = st.columns([1.15, 1])

with left_col:
    st.subheader("ML Scheduling Audit Trail")
    if not scheduled:
        st.info(
            "No scheduling decisions yet. Deploy a pod with "
            "`schedulerName: kubesopt-scheduler`."
        )
    else:
        node_options = ["All"] + sorted(selected_nodes)
        chosen_node = st.selectbox("Filter by selected node", node_options)
        visible = [
            entry
            for entry in scheduled
            if chosen_node == "All" or entry.get("selected_node") == chosen_node
        ]

        rows = []
        for entry in reversed(visible[-10:]):
            winner = next(
                (
                    candidate
                    for candidate in entry.get("candidates", [])
                    if candidate.get("node_name") == entry.get("selected_node")
                ),
                {},
            )
            rows.append(
                {
                    "Pod": str(entry.get("pod", "")).replace("default/", ""),
                    "Selected Node": entry.get("selected_node"),
                    "CPU Now (%)": winner.get("cpu_now"),
                    "Pred 5m CPU (%)": winner.get("predicted_cpu_5m"),
                    "Free RAM (MB)": winner.get("ram_avail_mb"),
                    "Pods": winner.get("pod_count"),
                    "ML Score": entry.get("winning_score"),
                    "Mode": winner.get("scoring_mode", "ml"),
                }
            )
        st.dataframe(pd.DataFrame(rows), width="stretch")

        label_to_entry = {
            f"{entry.get('timestamp', '?')[:19]} | {entry.get('pod', '?')} | "
            f"{entry.get('selected_node', '?')}": entry
            for entry in scheduled[-25:]
        }
        if label_to_entry:
            st.markdown("#### Candidate comparison")
            chosen_label = st.selectbox(
                "Decision", list(reversed(list(label_to_entry))), key="decision"
            )
            chosen_entry = label_to_entry[chosen_label]
            candidates = chosen_entry.get("candidates", [])
            if candidates:
                chart_data = pd.DataFrame(
                    {
                        "Node": [c.get("node_name") for c in candidates],
                        "Suitability score": [
                            c.get("suitability_score") for c in candidates
                        ],
                    }
                ).set_index("Node")
                st.bar_chart(chart_data)
                with st.expander("Why were other nodes rejected?"):
                    rejected = chosen_entry.get("filtered_out", [])
                    if rejected:
                        st.dataframe(pd.DataFrame(rejected), width="stretch")
                    else:
                        st.write("No nodes were filtered out.")
                    st.caption(
                        "Tie-break: "
                        f"{chosen_entry.get('tie_break', {}).get('rule', 'n/a')}"
                    )

        if len(scheduled) > 1:
            st.markdown("#### Winning score over time")
            timeline = pd.DataFrame(
                {
                    "Time": [entry.get("timestamp", "") for entry in scheduled],
                    "Winning score": [entry.get("winning_score") for entry in scheduled],
                }
            )
            timeline["Time"] = pd.to_datetime(timeline["Time"], errors="coerce")
            st.line_chart(timeline.set_index("Time"))

        st.download_button(
            "Download decision log (JSONL)",
            data="\n".join(json.dumps(entry) for entry in scheduled),
            file_name="kubesopt_decisions.jsonl",
            mime="application/jsonl",
        )

with right_col:
    st.subheader("Ask KubeSopt RAG Assistant")
    llm_backend = st.radio(
        "Inference backend",
        [
            "Auto (Gemini -> Local Qwen)",
            "Cloud (Gemini 2.5 Flash)",
            "Local Edge (Ollama Qwen)",
        ],
        horizontal=True,
    )
    latest_pod = (
        str(scheduled[-1].get("pod", "")).split("/")[-1] if scheduled else "kubesopt-test-pod"
    )
    sample_questions = [
        f"Why was {latest_pod} placed on its selected node?",
        "How does KubeSopt calculate node suitability scores?",
        "Why would a Kubernetes pod get stuck in Pending or OOMKilled?",
        "Which nodes were rejected for the latest pod and why?",
    ]
    sample = st.selectbox("Sample queries", sample_questions)
    query = st.text_input("Or ask your own question", value=sample)

    if st.button("Query RAG Assistant", type="primary"):
        with st.spinner("Retrieving vectors and generating a grounded answer..."):
            try:
                from rag_engine import ask_kubesopt_rag

                answer, sources, engine = ask_kubesopt_rag(
                    query, backend=llm_backend
                )
                st.caption(f"Answered via: **{engine}**")
                st.markdown(answer)
                with st.expander("Inspect retrieved vector chunks"):
                    for source in sources:
                        st.code(source, language="text")
            except Exception as exc:  # noqa: BLE001 - keep the dashboard usable
                st.error(f"RAG query failed: {exc}")
