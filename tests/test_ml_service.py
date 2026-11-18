import pytest
from fastapi.testclient import TestClient

from config import settings
from ml_service import app
from scoring import suitability_score

pytestmark = pytest.mark.skipif(
    not settings.model_path.exists(), reason="model artifact not present"
)


def test_health_reports_model():
    response = TestClient(app).get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "healthy"


def test_predict_returns_score():
    response = TestClient(app).post(
        "/predict",
        json={
            "node_name": "worker-1",
            "cpu_now": 30.0,
            "cpu_1m_ago": 25.0,
            "cpu_5m_avg": 28.0,
            "ram_avail_mb": 2400.0,
            "pod_count": 4,
        },
    )
    assert response.status_code == 200
    body = response.json()
    assert 0 <= body["predicted_cpu_5m"] <= 100
    assert body["cpu_slope"] == 5.0
    assert body["suitability_score"] == round(
        suitability_score(body["predicted_cpu_5m"], 2400.0, 4), 2
    )
    assert body["model_version"] != "unknown"


def test_predict_rejects_invalid_cpu():
    response = TestClient(app).post(
        "/predict",
        json={
            "node_name": "worker-1",
            "cpu_now": 140.0,
            "cpu_1m_ago": 25.0,
            "cpu_5m_avg": 28.0,
            "ram_avail_mb": 2400.0,
            "pod_count": 4,
        },
    )
    assert response.status_code == 422
