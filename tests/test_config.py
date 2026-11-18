from config import ROOT, Settings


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
