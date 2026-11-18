import json
import os
import pandas as pd
import streamlit as st
from rag_engine import ask_kubesopt_rag

st.set_page_config(
    page_title="KubeSopt | Smart ML + RAG Kubernetes Scheduler",
    layout="wide",
)

st.title("KubeSopt: ML-Powered Kubernetes Scheduler & RAG Observability")
st.caption(
    "Predictive Workload Placement (XGBoost + Prometheus) with Hybrid Cloud/Edge RAG (ChromaDB + Gemini + Qwen)"
)

LOG_FILE = "D:/kubesopt/scheduling_logs.jsonl"

logs = []
if os.path.exists(LOG_FILE):
    with open(LOG_FILE, "r", encoding="utf-8") as f:
        for line in f:
            if line.strip():
                logs.append(json.loads(line))

# Top KPI Summary Row
col1, col2, col3, col4 = st.columns(4)
col1.metric("Cluster Topology", "3 Nodes (1 CP + 2 Workers)")
col2.metric("XGBoost Accuracy (R²)", "0.9915 (RMSE 2.28%)")
col3.metric("ML-Scheduled Pods", len(logs))
col4.metric("RAG Vector Engine", "ChromaDB + Hybrid LLM")

st.divider()

left_col, right_col = st.columns([1.15, 1])

with left_col:
    st.subheader("Live ML Scheduling Audit Trail")
    if logs:
        rows = []
        for entry in reversed(logs[-10:]):
            winner = next(
                (
                    c
                    for c in entry["candidates"]
                    if c["node_name"] == entry["selected_node"]
                ),
                {},
            )
            rows.append(
                {
                    "Pod": entry["pod"].replace("default/", ""),
                    "Selected Node": entry["selected_node"],
                    "CPU Now (%)": winner.get("cpu_now"),
                    "Pred 5m CPU (%)": winner.get("predicted_cpu_5m"),
                    "Free RAM (MB)": winner.get("ram_avail_mb"),
                    "ML Score": entry["winning_score"],
                }
            )
        st.dataframe(pd.DataFrame(rows), width="stretch")
    else:
        st.info("No scheduling logs found yet. Deploy a pod with schedulerName: kubesopt-scheduler!")

with right_col:
    st.subheader("Ask KubeSopt RAG Observability Assistant")
    llm_backend = st.radio(
        "Inference Backend:",
        [
            "Auto (Gemini -> Local Qwen)",
            "Cloud (Gemini 2.5 Flash)",
            "Local Edge (Ollama Qwen)",
        ],
        horizontal=True,
    )
    sample_q = st.selectbox(
        "Sample Cluster & Troubleshooting Queries:",
        [
            "Why was kubesopt-ml-demo placed on kubesopt-cluster-worker?",
            "How does KubeSopt calculate node suitability scores?",
            "Why would a Kubernetes pod get stuck in Pending or OOMKilled?",
        ],
    )
    user_query = st.text_input("Or ask your own question:", value=sample_q)

    if st.button("Query RAG Assistant", type="primary"):
        with st.spinner("Retrieving ChromaDB vectors & generating grounded response..."):
            answer, sources, engine_used = ask_kubesopt_rag(
                user_query, backend=llm_backend
            )
            st.caption(f"Answered via: **{engine_used}**")
            st.markdown(answer)
            with st.expander("Inspect Raw Retrieved Vector Chunks"):
                for s in sources:
                    st.code(s, language="text")
