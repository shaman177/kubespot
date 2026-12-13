import warnings

from config import ROOT, Settings
from kubespot_common.config import KubeSpotSettings


def test_env_override(monkeypatch):
    monkeypatch.setenv("KUBESOPT_PROMETHEUS_URL", "http://prom:9090/api/v1/query")
    monkeypatch.setenv("KUBESOPT_NODE_EXPORTER_PORT", "9200")
    monkeypatch.setenv("KUBESOPT_DRY_RUN", "true")
    settings = Settings()
    assert settings.prometheus_url == "http://prom:9090/api/v1/query"
    assert settings.node_exporter_port == 9200
    assert settings.dry_run is True


def test_relative_paths_resolve_against_repo(monkeypatch):
    monkeypatch.setenv("KUBESOPT_LOG_FILE", "local/logs.jsonl")
    settings = Settings()
    assert settings.log_file == (ROOT / "local" / "logs.jsonl").resolve()


def test_defaults_are_repo_relative():
    settings = Settings()
    assert settings.log_file.parent == ROOT
    assert settings.index_state_path == settings.chroma_dir / "index_state.json"


def test_http_timeout_override(monkeypatch):
    monkeypatch.setenv("KUBESOPT_HTTP_TIMEOUT", "2.5")
    assert Settings().http_timeout == 2.5
    monkeypatch.delenv("KUBESOPT_HTTP_TIMEOUT")
    assert Settings().http_timeout == 10.0


def test_kubespot_settings_accepts_legacy_env_with_warning(monkeypatch):
    monkeypatch.delenv("KUBESPOT_HTTP_TIMEOUT", raising=False)
    monkeypatch.setenv("KUBESOPT_HTTP_TIMEOUT", "7.5")
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        cfg = KubeSpotSettings()
    assert cfg.http_timeout == 7.5
    assert any(issubclass(w.category, DeprecationWarning) for w in caught)


def test_kubespot_settings_ignores_k8s_service_link_port_env(monkeypatch):
    monkeypatch.setenv("KUBESPOT_BACKEND_PORT", "tcp://10.96.195.118:8080")
    monkeypatch.setenv("KUBESPOT_ML_PORT", "tcp://10.96.195.119:8000")
    monkeypatch.setenv("KUBESPOT_CONTROLLER_PORT", "tcp://10.96.195.120:8090")
    cfg = KubeSpotSettings()
    assert cfg.backend_port == 8080
    assert cfg.ml_port == 8000
    assert cfg.controller_port == 8090
