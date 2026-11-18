from datetime import UTC, datetime, timedelta

from accuracy_tracker import build_checks, query_cpu_at, summarize_checks


def decision(minutes_ago: int, predicted: float = 25.0) -> dict:
    timestamp = (datetime.now(UTC) - timedelta(minutes=minutes_ago)).isoformat()
    return {
        "timestamp": timestamp,
        "pod": "default/demo",
        "status": "scheduled",
        "selected_node": "worker-1",
        "candidates": [
            {
                "node_name": "worker-1",
                "ip": "172.18.0.4",
                "predicted_cpu_5m": predicted,
            }
        ],
    }


def test_check_computes_absolute_error():
    checks = build_checks([decision(10, 25.0)], lambda instance, ts: 30.0, min_age_seconds=300)
    assert len(checks) == 1
    assert checks[0]["actual_cpu"] == 30.0
    assert checks[0]["abs_error"] == 5.0


def test_recent_decisions_are_skipped():
    checks = build_checks([decision(1)], lambda instance, ts: 30.0, min_age_seconds=300)
    assert checks == []


def test_decisions_inside_the_forecast_horizon_are_skipped():
    # Four minutes is not enough: the prediction targets decision time + 5m.
    checks = build_checks(
        [decision(4)], lambda instance, ts: 30.0, min_age_seconds=0
    )
    assert checks == []


def test_query_targets_decision_plus_five_minutes():
    seen = {}

    def fake_query(instance, ts):
        seen["ts"] = ts
        return 30.0

    entry = decision(10)
    checked_at = datetime.fromisoformat(entry["timestamp"]).timestamp()
    build_checks([entry], fake_query, min_age_seconds=0)
    assert seen["ts"] == checked_at + 300


def test_missing_sample_is_skipped():
    checks = build_checks([decision(10)], lambda instance, ts: None)
    assert checks == []


def test_summary_mae():
    summary = summarize_checks(
        [{"abs_error": 2.0}, {"abs_error": 4.0}]
    )
    assert summary == {"count": 2, "mae": 3.0}
    assert summarize_checks([])["mae"] is None


def test_query_uses_prometheus_at_modifier(monkeypatch):
    captured = {}

    class Response:
        def raise_for_status(self):
            return None

        def json(self):
            return {
                "data": {
                    "result": [
                        {"metric": {"instance": "172.18.0.4:9100"}, "value": [0, "31.5"]}
                    ]
                }
            }

    def fake_get(url, params, timeout):
        captured["query"] = params["query"]
        return Response()

    monkeypatch.setattr("accuracy_tracker.requests.get", fake_get)
    assert query_cpu_at("172.18.0.4:9100", 1234) == 31.5
    assert "@ 1234" in captured["query"]
    assert 'mode="idle"' in captured["query"]
