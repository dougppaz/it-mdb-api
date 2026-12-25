from it_mdb_api.settings import MetricsSettings, settings


def test_worker_metrics_port_defaults_to_none(monkeypatch):
    monkeypatch.delenv("WORKER_METRICS_PORT", raising=False)

    assert MetricsSettings().worker_metrics_port is None


def test_worker_metrics_port_reads_from_environment(monkeypatch):
    monkeypatch.setenv("WORKER_METRICS_PORT", "9101")

    assert MetricsSettings().worker_metrics_port == 9101


def test_settings_singleton_exposes_the_metrics_group(monkeypatch):
    monkeypatch.delenv("WORKER_METRICS_PORT", raising=False)

    assert settings.metrics.worker_metrics_port is None
