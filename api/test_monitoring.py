import app as app_module
from fastapi.testclient import TestClient
from prometheus_client.parser import text_string_to_metric_families


client = TestClient(app_module.app)


def test_metrics_auth_exposition_and_secret_exclusion(monkeypatch):
    token = "local-test-metrics-token"
    secrets = (
        token,
        "local-test-gemini-api-key",
        "postgresql://metrics-user:metrics-password@metrics-db.example/liflow",
        "local-test-jwt-secret",
        "local-test-refresh-secret",
    )
    monkeypatch.setattr(app_module.settings, "prometheus_metrics_token", token)
    monkeypatch.setattr(app_module.settings, "gemini_api_key", secrets[1])
    monkeypatch.setattr(app_module.settings, "database_url", secrets[2])
    monkeypatch.setattr(app_module.settings, "jwt_secret", secrets[3])
    monkeypatch.setattr(app_module.settings, "refresh_secret", secrets[4])

    assert client.get("/metrics").status_code == 401
    assert client.get("/metrics", headers={"Authorization": "Bearer wrong"}).status_code == 401
    assert client.get("/metrics", headers={"Authorization": f"Basic {token}"}).status_code == 401
    assert client.get("/monitoring-test-not-found").status_code == 404

    response = client.get("/metrics", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/plain;")
    assert "version=" in response.headers["content-type"]

    samples = {
        sample.name
        for family in text_string_to_metric_families(response.text)
        for sample in family.samples
    }
    assert "liflow_http_requests_total" in samples
    assert "liflow_http_request_duration_seconds_count" in samples
    assert not any(secret in response.text for secret in secrets)
