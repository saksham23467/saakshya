"""The single-process site: API under /api and the built SPA at /."""

from fastapi.testclient import TestClient

from saakshya.api.app import create_site


def test_create_site_serves_health_assets_and_spa_fallback(settings, tmp_path, monkeypatch):
    dist = tmp_path / "dist"
    assets = dist / "assets"
    assets.mkdir(parents=True)
    (dist / "index.html").write_text("<!doctype html><title>Saakshya</title>", encoding="utf-8")
    (assets / "app.js").write_text("console.log('ok')", encoding="utf-8")
    monkeypatch.setenv("SAAKSHYA_STATIC_DIR", str(dist))
    settings.config_dir.mkdir(parents=True, exist_ok=True)
    with TestClient(create_site(settings)) as client:
        health = client.get("/api/health")
        assert health.status_code == 200 and health.json() == {"ok": True}
        home = client.get("/")
        assert home.status_code == 200 and "Saakshya" in home.text
        asset = client.get("/assets/app.js")
        assert asset.status_code == 200 and "console.log" in asset.text
        deep = client.get("/cases/tonbo/policy")
        assert deep.status_code == 200 and "Saakshya" in deep.text
        missing_asset = client.get("/assets/missing.js")
        assert missing_asset.status_code == 404
