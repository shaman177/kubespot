"""Streamlit dashboard for KubeSopt scheduling decisions, the Node Lab and RAG."""

from __future__ import annotations

import html
import json
from pathlib import Path

import pandas as pd
import requests
import streamlit as st

from accuracy_tracker import load_checks, summarize_checks
from cluster_sync import cluster_snapshot, live_context, service_health, sync_decisions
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


# --------------------------------------------------------------------- loading
@st.cache_data(ttl=30)
def sync_log() -> dict:
    """Merge the scheduler pod's decision log into the local JSONL before reading."""
    try:
        return sync_decisions()
    except Exception as exc:  # noqa: BLE001 - dashboard must render offline
        return {"available": False, "error": str(exc), "merged": 0, "added": 0}


@st.cache_data(ttl=30)
def load_snapshot() -> dict:
    try:
        return cluster_snapshot()
    except Exception as exc:  # noqa: BLE001
        return {"available": False, "error": str(exc), "nodes": [], "pods": [], "events": []}


@st.cache_data(ttl=15)
def load_health() -> dict:
    try:
        return service_health()
    except Exception as exc:  # noqa: BLE001
        return {"checks": {}, "error": str(exc)}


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


def lab_get(path: str) -> tuple[bool, dict]:
    try:
        response = requests.get(f"{settings.lab_url}{path}", timeout=3)
        response.raise_for_status()
        return True, response.json()
    except requests.RequestException:
        return False, {}


def lab_post(path: str, payload: dict | None = None) -> tuple[bool, dict, str]:
    try:
        response = requests.post(
            f"{settings.lab_url}{path}", json=payload or {}, timeout=10
        )
        if response.status_code >= 400:
            detail = response.json().get("detail", response.text)
            return False, {}, str(detail)
        return True, response.json(), ""
    except requests.RequestException:
        return False, {}, "Node Lab service is unreachable"


def lab_delete(path: str) -> tuple[bool, str]:
    try:
        response = requests.delete(f"{settings.lab_url}{path}", timeout=10)
        if response.status_code >= 400:
            return False, str(response.json().get("detail", response.text))
        return True, ""
    except requests.RequestException:
        return False, "Node Lab service is unreachable"


sync_status = sync_log()
logs = load_logs(str(settings.log_file))
scheduled = [
    entry
    for entry in logs
    if entry.get("status", "scheduled") in ("scheduled", "dry_run")
]
unschedulable = [entry for entry in logs if entry.get("status") == "unschedulable"]
meta = load_model_meta(str(settings.model_meta_path))
accuracy = load_accuracy()

tab_live, tab_audit, tab_lab, tab_rag = st.tabs(
    ["Live Monitor", "Scheduling Audit", "Node Lab", "RAG Assistant"]
)


# ----------------------------------------------------------------- live monitor
with tab_live:
    if sync_status.get("available"):
        st.caption(
            f"Decision log synced with the scheduler pod: "
            f"{sync_status.get('merged', 0)} entries "
            f"(+{sync_status.get('added', 0)} new) at {sync_status.get('synced_at', '?')}"
        )
    else:
        st.caption(
            "Decision log is local-only (scheduler pod unreachable: "
            f"{sync_status.get('error', 'unknown')[:120]})."
        )

    health = load_health()
    checks = health.get("checks", {})
    if checks:
        cols = st.columns(len(checks))
        for col, check in zip(cols, checks.values(), strict=False):
            badge = "🟢" if check["ok"] else "🔴"
            col.metric(check["name"], f"{badge} UP" if check["ok"] else f"{badge} DOWN")
    else:
        st.info("No service health data (Docker/kubectl not reachable).")

    snapshot = load_snapshot()
    if not snapshot.get("available"):
        st.warning(
            f"Live cluster unavailable: {snapshot.get('error', 'unknown')[:200]}"
        )
    else:
        nodes = snapshot.get("nodes", [])
        pods = snapshot.get("pods", [])
        events = snapshot.get("events", [])

        n1, n2, n3, n4 = st.columns(4)
        ready_count = sum(1 for node in nodes if node["status"] == "Ready")
        user_pods = [
            pod for pod in pods if pod["namespace"] not in ("kube-system", "monitoring")
        ]
        n1.metric("Context", snapshot.get("context", "-"))
        n2.metric("Nodes Ready", f"{ready_count}/{len(nodes)}")
        n3.metric("Pods (all)", len(pods))
        n4.metric("Pods (user)", len(user_pods))

        left, right = st.columns(2)
        with left:
            st.markdown("#### Live nodes")
            st.dataframe(pd.DataFrame(nodes), width="stretch", hide_index=True)
        with right:
            st.markdown("#### Live pods (user namespaces)")
            st.dataframe(pd.DataFrame(user_pods), width="stretch", hide_index=True)

        st.markdown("#### Recent cluster events")
        if events:
            st.dataframe(pd.DataFrame(events), width="stretch", hide_index=True)
        else:
            st.caption("No cluster events in the last hour (they expire quickly).")

        with st.expander("Live state injected into RAG prompts"):
            st.code(live_context(snapshot), language="text")

    st.markdown("#### Latest scheduling decisions")
    if logs:
        feed_rows = [
            {
                "Time": str(entry.get("timestamp", ""))[:19],
                "Pod": str(entry.get("pod", "")).replace("default/", ""),
                "Status": entry.get("status"),
                "Node": entry.get("selected_node") or "-",
                "Score": entry.get("winning_score"),
            }
            for entry in list(reversed(logs))[:10]
        ]
        st.dataframe(pd.DataFrame(feed_rows), width="stretch", hide_index=True)
    else:
        st.info("No scheduling decisions yet.")


# -----------------------------------------------------------------audit trail
with tab_audit:
    selected_nodes = {
        entry.get("selected_node") for entry in scheduled if entry.get("selected_node")
    }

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

    with st.container():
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
                    st.dataframe(
                        pd.DataFrame(
                            [
                                {
                                    "Node": c.get("node_name"),
                                    "Suitability score": c.get("suitability_score"),
                                    "CPU now (%)": c.get("cpu_now"),
                                    "Pred 5m CPU (%)": c.get("predicted_cpu_5m"),
                                    "Free RAM (MB)": c.get("ram_avail_mb"),
                                    "Pods": c.get("pod_count"),
                                    "Selected": (
                                        "✓"
                                        if c.get("node_name")
                                        == chosen_entry.get("selected_node")
                                        else ""
                                    ),
                                }
                                for c in candidates
                            ]
                        ),
                        width="stretch",
                        hide_index=True,
                    )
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

            st.download_button(
                "Download decision log (JSONL)",
                data="\n".join(json.dumps(entry) for entry in scheduled),
                file_name="kubesopt_decisions.jsonl",
                mime="application/jsonl",
            )


# -------------------------------------------------------------------- node lab
with tab_lab:
    reachable, lab_state = lab_get("/state")

    if not reachable:
        st.warning("Node Lab service is not reachable.")
        st.markdown(
            f"Start it in another shell, then reload this page:\n\n"
            f"```bash\nuvicorn node_service:app --port 8100\n```\n\n"
            f"Expected endpoint: `{settings.lab_url}`"
        )
        st.caption(
            "The lab keeps node capacity in `lab_state.json` and reuses the same "
            "placement filters and score as the scheduler."
        )
    else:
        ml_badge = "ML service" if lab_state.get("ml_service", {}).get("usable") else "momentum proxy"
        st.caption(
            f"Capacity model backed by `{settings.lab_url}` — scoring with **{ml_badge}**. "
            "kind cannot add nodes at runtime, so the lab models them and runs the "
            "same filters and score as `scheduler.py`."
        )

        form_left, form_right = st.columns(2)

        with form_left:
            st.subheader("Create a node")
            with st.form("create_node", clear_on_submit=True):
                node_name = st.text_input("Node name", value="worker-3")
                cpu_col, mem_col = st.columns(2)
                cpu_cores = cpu_col.number_input(
                    "CPU cores", min_value=1.0, max_value=128.0, value=4.0, step=1.0
                )
                memory_mb = mem_col.number_input(
                    "Memory (MiB)", min_value=512.0, max_value=262144.0,
                    value=8192.0, step=512.0,
                )
                idle_cpu = st.slider("Idle CPU (%)", 0, 60, 8)
                labels_raw = st.text_input(
                    "Labels (comma separated key=value)", value="zone=worker"
                )
                taint_key = st.text_input("Taint key (optional)", value="")
                taint_effect = st.selectbox("Taint effect", ["NoSchedule", "PreferNoSchedule", "NoExecute"])
                create_node = st.form_submit_button("Create node", type="primary")

            if create_node:
                labels = {}
                for part in labels_raw.split(","):
                    if "=" in part:
                        key, value = part.split("=", 1)
                        labels[key.strip()] = value.strip()
                taints = []
                if taint_key.strip():
                    taints = [
                        {
                            "key": taint_key.strip(),
                            "value": "true",
                            "effect": taint_effect,
                        }
                    ]
                ok, payload, error = lab_post(
                    "/nodes",
                    {
                        "name": node_name,
                        "cpu_cores": cpu_cores,
                        "memory_mb": memory_mb,
                        "labels": labels,
                        "taints": taints,
                        "idle_cpu": idle_cpu,
                    },
                )
                if ok:
                    retried = payload.get("node", {}).get("retried", 0)
                    st.success(
                        f"Node {node_name} created"
                        + (f"; placed {retried} pending replica(s)" if retried else "")
                    )
                    st.rerun()
                else:
                    st.error(f"Could not create node: {error}")

        with form_right:
            st.subheader("Submit a workload")
            with st.form("submit_workload", clear_on_submit=True):
                workload_name = st.text_input("Workload name", value="web-frontend")
                wl_cpu, wl_mem = st.columns(2)
                workload_cpu = wl_cpu.number_input(
                    "CPU request (cores)", min_value=0.05, max_value=64.0,
                    value=0.5, step=0.05,
                )
                workload_mem = wl_mem.number_input(
                    "Memory request (MiB)", min_value=16.0, max_value=65536.0,
                    value=256.0, step=16.0,
                )
                replicas = st.number_input(
                    "Replicas", min_value=1, max_value=20, value=3, step=1
                )
                selector_raw = st.text_input(
                    "Node selector (optional, key=value)", value=""
                )
                submit_workload = st.form_submit_button(
                    "Submit workload", type="primary"
                )

            if submit_workload:
                selector = {}
                if "=" in selector_raw:
                    key, value = selector_raw.split("=", 1)
                    selector[key.strip()] = value.strip()
                ok, payload, error = lab_post(
                    "/workloads",
                    {
                        "name": workload_name,
                        "cpu_cores": workload_cpu,
                        "memory_mb": workload_mem,
                        "replicas": int(replicas),
                        "node_selector": selector,
                    },
                )
                if ok:
                    workload = payload.get("workload", {})
                    if workload.get("unplaced"):
                        st.warning(
                            f"{workload['unplaced']} of {workload['replicas']} "
                            "replica(s) are pending: no node fits."
                        )
                    else:
                        st.success(
                            f"{workload.get('replicas')} replica(s) allocated."
                        )
                    st.rerun()
                else:
                    st.error(f"Could not submit workload: {error}")

        st.divider()

        @st.fragment(run_every="3s")
        def live_lab() -> None:
            ok, data = lab_get("/state")
            if not ok:
                st.error("Lost connection to the Node Lab service.")
                return

            summary = data.get("summary", {})
            k1, k2, k3, k4, k5 = st.columns(5)
            k1.metric("Nodes", summary.get("nodes", 0))
            k2.metric("Workloads", summary.get("workloads", 0))
            k3.metric("Replicas", summary.get("replicas", 0))
            k4.metric("Pending Replicas", summary.get("pending_replicas", 0))
            k5.metric("CPU Allocated", f"{summary.get('cpu_percent', 0)}%")

            nodes = data.get("nodes", [])
            if nodes:
                node_rows = [
                    {
                        "Node": node["name"],
                        "CPU %": node["cpu_percent"],
                        "MEM %": node["memory_percent"],
                        "CPU used": f"{node['cpu_used']:g}/{node['cpu_cores']:g}",
                        "MEM used (MiB)": (
                            f"{node['memory_used_mb']:.0f}/{node['memory_mb']:.0f}"
                        ),
                        "Pods": node["pods"],
                        "State": "Cordoned" if node["unschedulable"] else "Ready",
                        "Labels": ", ".join(
                            f"{k}={v}" for k, v in node["labels"].items()
                        ),
                    }
                    for node in nodes
                ]
                st.dataframe(
                    pd.DataFrame(node_rows),
                    width="stretch",
                    column_config={
                        "CPU %": st.column_config.ProgressColumn(
                            "CPU %", min_value=0, max_value=100, format="%.1f%%"
                        ),
                        "MEM %": st.column_config.ProgressColumn(
                            "MEM %", min_value=0, max_value=100, format="%.1f%%"
                        ),
                    },
                    hide_index=True,
                )

                manage_left, manage_right = st.columns([2, 1])
                with manage_left:
                    target = st.selectbox(
                        "Node actions", [node["name"] for node in nodes]
                    )
                with manage_right:
                    st.write("")
                    action_a, action_b = st.columns(2)
                    if action_a.button("Cordon / uncordon", width="stretch"):
                        current = next(
                            node["unschedulable"]
                            for node in nodes
                            if node["name"] == target
                        )
                        ok, _, error = lab_post(
                            f"/nodes/{target}/cordon", {"cordon": not current}
                        )
                        if not ok:
                            st.error(error)
                        st.rerun()
                    if action_b.button("Delete node", width="stretch"):
                        ok, error = lab_delete(f"/nodes/{target}")
                        if not ok:
                            st.error(error)
                        st.rerun()
            else:
                st.info("No nodes yet. Create one to start allocating.")

            workloads = data.get("workloads", [])
            if workloads:
                st.subheader("Allocations")
                rows = []
                for workload in workloads:
                    placements = workload["placements"]
                    rows.append(
                        {
                            "Workload": workload["name"],
                            "CPU": workload["cpu_cores"],
                            "MEM (MiB)": workload["memory_mb"],
                            "Replicas": workload["replicas"],
                            "Status": workload["status"],
                            "Placement": ", ".join(
                                f"{p['node']} ({p['score']})" for p in placements
                            )
                            or "—",
                            "Predicted CPU 5m": ", ".join(
                                f"{p['predicted_cpu_5m']}%" for p in placements
                            )
                            or "—",
                        }
                    )
                st.dataframe(pd.DataFrame(rows), width="stretch", hide_index=True)

                delete_id = st.selectbox(
                    "Release a workload",
                    [
                        f"{workload['name']} · {workload['id']}"
                        for workload in workloads
                    ],
                )
                if st.button("Delete workload"):
                    workload_id = delete_id.split("·")[-1].strip()
                    ok, error = lab_delete(f"/workloads/{workload_id}")
                    if not ok:
                        st.error(error)
                    st.rerun()
            else:
                st.info("No workloads yet. Submit one to see the scheduler allocate it.")

            st.subheader("Monitoring terminal")
            ok, terminal = lab_get("/terminal?limit=200")
            if not ok or not terminal.get("lines"):
                st.code("waiting for scheduler events...", language="text")
                return

            palette = {
                "ok": "#22c55e",
                "info": "#60a5fa",
                "warn": "#f59e0b",
                "error": "#ef4444",
            }
            rendered = []
            for line in terminal["lines"][-120:]:
                level = line[8:13].strip().lower()
                color = palette.get(level, "#e5e7eb")
                rendered.append(
                    f'<span style="color:{color}">{html.escape(line)}</span>'
                )
            st.markdown(
                '<div style="background:#0b1020;color:#e5e7eb;padding:12px;'
                "border-radius:8px;font-family:'Cascadia Code',Consolas,monospace;"
                "font-size:12px;line-height:1.5;height:340px;overflow-y:auto;"
                'white-space:pre;">'
                + "\n".join(rendered)
                + "</div>",
                unsafe_allow_html=True,
            )
            st.caption(
                "Live feed refreshes every 3 seconds. The same stream is available "
                "in a real terminal: `python scripts/terminal.py`."
            )
            st.download_button(
                "Download lab events (JSONL)",
                data="\n".join(json.dumps(event) for event in data.get("events", [])),
                file_name="lab_events.jsonl",
                mime="application/jsonl",
            )

        live_lab()


# ---------------------------------------------------------------------- RAG UI
with tab_rag:
    st.subheader("Ask KubeSopt RAG Assistant")
    st.caption(
        "Indexes `docs/knowledge/` plus every scheduling decision in "
        "`scheduling_logs.jsonl` (auto-synced from the scheduler pod), and injects "
        "a live `kubectl` snapshot of nodes/pods into every prompt so counts are "
        "measured, not remembered."
    )
    llm_backend = st.radio(
        "Inference backend",
        [
            "Auto (Gemini -> Local Qwen)",
            "Cloud (Gemini 2.5 Flash)",
            "Local Edge (Ollama Qwen)",
        ],
        horizontal=True,
        key="rag_backend",
    )
    latest_pod = (
        str(scheduled[-1].get("pod", "")).split("/")[-1]
        if scheduled
        else "kubesopt-test-pod"
    )
    sample_questions = [
        f"Why was {latest_pod} placed on its selected node?",
        "How does KubeSopt calculate node suitability scores?",
        "Why would a Kubernetes pod get stuck in Pending or OOMKilled?",
        "Which nodes were rejected for the latest pod and why?",
    ]
    sample = st.selectbox("Sample queries", sample_questions, key="rag_sample")
    query = st.text_input("Or ask your own question", value=sample, key="rag_query")

    if st.button("Query RAG Assistant", type="primary", key="rag_ask"):
        with st.spinner("Retrieving vectors and generating a grounded answer..."):
            try:
                from rag_engine import ask_kubesopt_rag

                answer, sources, engine = ask_kubesopt_rag(query, backend=llm_backend)
                st.caption(f"Answered via: **{engine}**")
                st.markdown(answer)
                with st.expander("Inspect retrieved vector chunks"):
                    for source in sources:
                        st.code(source, language="text")
            except Exception as exc:  # noqa: BLE001 - keep the dashboard usable
                st.error(f"RAG query failed: {exc}")
