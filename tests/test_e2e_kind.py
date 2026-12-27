"""End-to-end Kind + Playwright UI tests (requires live Kind stack)."""

from __future__ import annotations

import os
import socket
import subprocess
import time
import urllib.request
from pathlib import Path

import pytest
import requests
from kubernetes import client, config
from kubernetes.client.rest import ApiException

ROOT = Path(__file__).resolve().parent.parent
BACKEND_URL = os.getenv("KUBESPOT_BACKEND_URL", "http://127.0.0.1:8080").rstrip("/")
FRONTEND_URL = os.getenv("KUBESPOT_FRONTEND_URL", "http://127.0.0.1:5173").rstrip("/")
E2E_POD_NAME = "kubespot-e2e-pod"
E2E_NAMESPACE = "default"


def _port_open(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=1.0):
            return True
    except OSError:
        return False


def _load_v1() -> client.CoreV1Api:
    try:
        config.load_kube_config()
    except config.ConfigException:
        config.load_incluster_config()
    return client.CoreV1Api()


@pytest.fixture(scope="module")
def e2e_endpoints():
    """Ensure backend (:8080) and frontend (:5173) are reachable during E2E tests."""
    procs: list[subprocess.Popen[bytes]] = []
    if not _port_open("127.0.0.1", 8080):
        procs.append(
            subprocess.Popen(
                ["kubectl", "-n", "kubespot", "port-forward", "svc/kubespot-backend", "8080:8080"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        )
    if not _port_open("127.0.0.1", 5173):
        npm_cmd = "npm.cmd" if os.name == "nt" else "npm"
        procs.append(
            subprocess.Popen(
                [npm_cmd, "run", "dev", "--", "--host", "127.0.0.1", "--port", "5173"],
                cwd=str(ROOT / "frontend"),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        )

    deadline = time.monotonic() + 30.0
    while time.monotonic() < deadline:
        try:
            r1 = urllib.request.urlopen(f"{BACKEND_URL}/readyz", timeout=2)
            r2 = urllib.request.urlopen(f"{FRONTEND_URL}/", timeout=2)
            if r1.status == 200 and r2.status == 200:
                break
        except Exception:  # noqa: BLE001
            time.sleep(0.5)
    else:
        for p in procs:
            p.terminate()
        pytest.fail("E2E backend/frontend endpoints did not become reachable within 30s")

    yield {"backend": BACKEND_URL, "frontend": FRONTEND_URL}

    for p in procs:
        p.terminate()
        try:
            p.wait(timeout=5)
        except subprocess.TimeoutExpired:
            p.kill()


def _cleanup_pod(v1: client.CoreV1Api, name: str) -> None:
    try:
        v1.delete_namespaced_pod(name=name, namespace=E2E_NAMESPACE, grace_period_seconds=0)
    except ApiException as exc:
        if exc.status != 404:
            raise
    deadline = time.monotonic() + 30.0
    while time.monotonic() < deadline:
        try:
            v1.read_namespaced_pod(name=name, namespace=E2E_NAMESPACE)
            time.sleep(0.5)
        except ApiException as exc:
            if exc.status == 404:
                return
            raise


@pytest.mark.e2e
def test_e2e_deploy_pod_state_sse_decision_and_ask_why(e2e_endpoints):
    base = e2e_endpoints["backend"]
    v1 = _load_v1()
    _cleanup_pod(v1, E2E_POD_NAME)

    # 1. Verify SSE stream connects and emits connected event
    with requests.get(f"{base}/api/v1/stream", stream=True, timeout=10) as sse_resp:
        assert sse_resp.status_code == 200
        seen_connected = False
        for raw_line in sse_resp.iter_lines(decode_unicode=True):
            if raw_line and "event: connected" in raw_line:
                seen_connected = True
                break
        assert seen_connected

    # 2. Deploy a real pod with schedulerName=kubespot-scheduler
    pod = client.V1Pod(
        api_version="v1",
        kind="Pod",
        metadata=client.V1ObjectMeta(
            name=E2E_POD_NAME,
            namespace=E2E_NAMESPACE,
            annotations={"kubespot.io/class": "batch", "kubespot.io/priority": "25"},
        ),
        spec=client.V1PodSpec(
            scheduler_name="kubespot-scheduler",
            termination_grace_period_seconds=1,
            containers=[
                client.V1Container(
                    name="pause",
                    image="registry.k8s.io/pause:3.10",
                    resources=client.V1ResourceRequirements(
                        requests={"cpu": "250m", "memory": "128Mi"}
                    ),
                )
            ],
        ),
    )
    v1.create_namespaced_pod(namespace=E2E_NAMESPACE, body=pod)

    try:
        placed_node = None
        deadline = time.monotonic() + 30.0
        while time.monotonic() < deadline:
            cur = v1.read_namespaced_pod(name=E2E_POD_NAME, namespace=E2E_NAMESPACE)
            if cur.spec and cur.spec.node_name and cur.status and cur.status.phase == "Running":
                placed_node = cur.spec.node_name
                break
            time.sleep(1.0)
        assert placed_node is not None

        # 3. Verify pod + decision appear in /api/v1/state and /api/v1/decisions
        dec = None
        state_deadline = time.monotonic() + 20.0
        while time.monotonic() < state_deadline:
            st = requests.get(f"{base}/api/v1/state", timeout=5).json()
            pod_hit = any(p["name"] == E2E_POD_NAME for p in st.get("pods", []))
            decs = [d for d in st.get("decisions", []) if d["pod_name"] == E2E_POD_NAME]
            if pod_hit and decs:
                dec = decs[0]
                break
            time.sleep(1.0)
        assert dec is not None
        assert dec["selected_node"] == placed_node
        assert dec["status"] == "scheduled"

        # 4. Ask why and verify measured live state + decision evidence
        ask = requests.post(
            f"{base}/api/v1/assistant/query",
            json={
                "question": f"Why did pod {E2E_POD_NAME} land on {placed_node}?",
                "decision_id": dec["decision_id"],
            },
            timeout=35,
        )
        assert ask.status_code == 200
        body = ask.json()
        assert placed_node in body["answer"]
        assert body["live_state"].get("nodes", 0) >= 4
        assert any(dec["decision_id"] in s["source"] for s in body["sources"])
    finally:
        _cleanup_pod(v1, E2E_POD_NAME)


@pytest.mark.e2e
def test_e2e_playwright_full_demo_reclamation_and_terminal(e2e_endpoints):
    from playwright.sync_api import sync_playwright

    base = e2e_endpoints["backend"]
    fe = e2e_endpoints["frontend"]
    requests.post(f"{base}/api/v1/demo/reset", timeout=35).raise_for_status()

    console_errors: list[str] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        page.on(
            "console",
            lambda msg: console_errors.append(msg.text) if msg.type == "error" else None,
        )
        try:
            page.goto(fe, wait_until="domcontentloaded")
            page.get_by_text("KubeSpot operations console").wait_for(timeout=15000)
            page.get_by_text("Cluster ready. Run demo to start.").wait_for(timeout=15000)

            # Verify no sidebar / single page
            assert page.locator("nav").count() == 0

            # Run 7-workload demo via UI primary button (keeps safety rate limit honest: 2 evictions <= 3/300s)
            page.get_by_role("button", name="Run demo").click()
            page.get_by_text("Step 4/4 complete").wait_for(timeout=140000)

            demo = requests.get(f"{base}/api/v1/demo/status", timeout=5).json()
            assert demo["status"] == "completed"
            assert len(demo["batch_placements"]) == 5
            assert set(demo["critical_placements"].keys()) == {
                "api-gateway-prod",
                "payment-engine-critical",
            }
            assert demo["verified_reclaim_actions"] >= 2
            assert any("cache-warmer-std" in item for item in demo["protected_workloads"])

            acts = requests.get(f"{base}/api/v1/actions?limit=15", timeout=5).json()["actions"]
            verified_reclaims = [
                a
                for a in acts
                if a["action_type"] == "reclaim"
                and a["status"] == "executed"
                and any(t["step"] == "verified" for t in (a.get("timeline") or []))
            ]
            assert len(verified_reclaims) >= 2

            term = requests.get(f"{base}/api/v1/terminal?limit=200", timeout=5).json()["events"]
            cats = {e["category"] for e in term}
            assert {"WATCH", "FILTER", "SCORE", "SAFETY", "BIND", "RECLAIM", "EVICT", "VERIFY"}.issubset(cats)

            # Nodes + Chart + Decisions + Reclamation + Terminal + Comparison + Audit updated
            assert page.locator("text=kubespot-cluster-worker").first.is_visible()
            assert page.locator("text=Predicted vs actual CPU (%)").is_visible()
            assert page.locator("text=Reclamation timeline").is_visible()
            assert page.locator("text=Scheduler operations terminal").is_visible()
            assert page.locator("text=CoreV1Api.create_namespaced_pod_binding").first.is_visible()
            assert page.locator("text=verified").first.is_visible()
            assert page.locator("text=Scheduler comparison").is_visible()
            assert page.locator("text=Export CSV").is_visible()

            # Open decision drawer for one of the critical workloads
            page.get_by_role("button", name="default/payment-engine-critical").first.click()
            dialog = page.get_by_role("dialog")
            dialog.wait_for(timeout=10000)
            assert "Candidate nodes" in (dialog.text_content() or "")
            page.keyboard.press("Escape")
            dialog.wait_for(state="detached", timeout=5000)

            # Ask Policy Assistant about the placed critical workload
            page.locator("#ask-why-input").fill("Why was payment-engine-critical placed on its node?")
            page.get_by_role("button", name="Ask", exact=True).click()
            page.get_by_text("Sources:", exact=True).wait_for(timeout=45000)

            # Reset demo cleanly
            page.get_by_role("button", name="Reset").click()
            page.get_by_text("Cluster ready. Run demo to start.").wait_for(timeout=30000)
            assert console_errors == []
        finally:
            browser.close()
            requests.post(f"{base}/api/v1/demo/reset", timeout=35)


@pytest.mark.e2e
def test_e2e_no_llm_assistant_uses_live_backend_state(e2e_endpoints, monkeypatch):
    """Verify Policy Assistant still explains live state cleanly with Gemini and Ollama disabled."""
    import asyncio
    from types import SimpleNamespace

    from services.agent import adk_runner
    from services.agent import tools as agent_tools

    base = e2e_endpoints["backend"]
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    fake_cfg = SimpleNamespace(
        **{**adk_runner.settings.__dict__, "backend_url": base, "ollama_url": "http://127.0.0.1:9"}
    )
    monkeypatch.setattr(adk_runner, "settings", fake_cfg)
    monkeypatch.setattr(agent_tools, "settings", fake_cfg)
    res = asyncio.run(adk_runner.answer_question("Why was payment-engine-critical placed on its node?"))
    assert res["engine_used"] == "deterministic_template"
    assert "payment-engine-critical" in res["answer"]
    assert len(res["sources"]) >= 1
