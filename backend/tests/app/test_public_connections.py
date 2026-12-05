"""Public demo: visitors connect their own databases (public internet only, secrets never saved) or the sample."""

import json
import socket
import sqlite3

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from adsci.app.main import create_app
from adsci.app.public import connections
from adsci.app.public.connections import (
    GOOGLE_TOKEN_URI,
    SAMPLE_DB,
    SAMPLE_DB_NAME,
    check_public_connection,
    without_secrets,
)
from adsci.app.sessions import REENTER_SECRET
from adsci.config import Settings
from adsci.data.databases import ConnectionConfig, ConnectionFailed, build_url

PUBLIC = Settings(public=True, demo_db=False)


def _resolves_to(monkeypatch, *addrs):
    def fake(host, port, *a, **kw):
        return [(socket.AF_INET6 if ":" in ip else socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))
                for ip in addrs]
    monkeypatch.setattr(connections.socket, "getaddrinfo", fake)


def _pg(**kw) -> ConnectionConfig:
    return ConnectionConfig(engine="postgresql", host="db.example.com", database="d", username="u",
                            password=SecretStr("pw"), **kw)


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost", "10.0.0.5", "172.16.1.1", "192.168.1.1", "169.254.169.254",
                                  "100.64.0.1", "0.0.0.0", "::1", "fdaa::3", "fe80::1", "::ffff:10.0.0.1"])
def test_private_and_local_addresses_are_refused(host):
    with pytest.raises(ConnectionFailed, match="private or local"):
        check_public_connection(_pg().model_copy(update={"host": host}), PUBLIC)


def test_a_name_that_resolves_to_a_private_address_is_refused(monkeypatch):
    _resolves_to(monkeypatch, "10.1.2.3")
    with pytest.raises(ConnectionFailed, match="private or local"):
        check_public_connection(_pg(), PUBLIC)


def test_any_private_answer_among_public_ones_is_refused(monkeypatch):
    _resolves_to(monkeypatch, "93.184.216.34", "192.168.0.10")
    with pytest.raises(ConnectionFailed, match="private or local"):
        check_public_connection(_pg(), PUBLIC)


def test_a_public_host_is_pinned_to_the_address_checked(monkeypatch):
    _resolves_to(monkeypatch, "2606:2800:220:1::1", "93.184.216.34")
    cfg = check_public_connection(_pg(ssl=True), PUBLIC)
    assert cfg.host == "db.example.com" and cfg.hostaddr == "93.184.216.34"  # IPv4 preferred
    url = build_url(cfg)
    assert url.host == "db.example.com"  # TLS still verifies the name
    assert url.query["hostaddr"] == "93.184.216.34" and url.query["sslmode"] == "verify-full"


def test_mysql_without_tls_connects_to_the_pinned_address(monkeypatch):
    _resolves_to(monkeypatch, "93.184.216.34")
    cfg = check_public_connection(ConnectionConfig(engine="mysql", host="db.example.com", database="d"), PUBLIC)
    assert build_url(cfg).host == "93.184.216.34"


def test_a_hostaddr_sent_by_the_visitor_is_replaced(monkeypatch):
    _resolves_to(monkeypatch, "93.184.216.34")
    assert check_public_connection(_pg(hostaddr="10.0.0.1"), PUBLIC).hostaddr == "93.184.216.34"


@pytest.mark.parametrize("cfg,match", [
    (ConnectionConfig(engine="sqlite", database="/app/data/store.db"), "SQLite"),
    (ConnectionConfig(engine="postgresql", url=SecretStr("postgresql://u:p@10.0.0.1/d")), "URLs"),
    (ConnectionConfig(engine="mssql", host="db.example.com\\instance"), "host name"),
    (ConnectionConfig(engine="postgresql", host="db.example.com", port=70000), "port"),
    (ConnectionConfig(engine="snowflake", account="evil.example/x"), "Snowflake account"),
    (ConnectionConfig(engine="bigquery", project="p"), "key"),
])
def test_disallowed_configs_are_refused(cfg, match):
    with pytest.raises(ConnectionFailed, match=match):
        check_public_connection(cfg, PUBLIC)


@pytest.mark.parametrize("key,match", [
    ("not json", "valid JSON"),
    ({"type": "authorized_user"}, "service-account"),
    ({"type": "service_account", "token_uri": "http://169.254.169.254/token"}, "token_uri"),
    ({"type": "service_account", "universe_domain": "evil.example"}, "universe_domain"),
])
def test_bigquery_keys_may_only_use_google(key, match):
    raw = key if isinstance(key, str) else json.dumps(key)
    cfg = ConnectionConfig(engine="bigquery", project="p", credentials_json=SecretStr(raw))
    with pytest.raises(ConnectionFailed, match=match):
        check_public_connection(cfg, PUBLIC)


def test_a_google_service_account_key_is_accepted():
    raw = json.dumps({"type": "service_account", "token_uri": GOOGLE_TOKEN_URI})
    cfg = ConnectionConfig(engine="bigquery", project="p", credentials_json=SecretStr(raw))
    assert check_public_connection(cfg, PUBLIC).credentials_json is not None


def test_the_sample_database_is_the_only_local_connection():
    demo = Settings(public=True, demo_db=True)
    assert check_public_connection(SAMPLE_DB, demo) == SAMPLE_DB
    with pytest.raises(ConnectionFailed):  # only when this server runs it
        check_public_connection(SAMPLE_DB, PUBLIC)
    for other in ({"database": "postgres"}, {"username": "postgres"}, {"port": 5433}):
        with pytest.raises(ConnectionFailed):
            check_public_connection(SAMPLE_DB.model_copy(update=other), demo)


def test_saved_configs_drop_secrets_and_the_pinned_address():
    cfg = without_secrets(_pg(hostaddr="93.184.216.34", credentials_json=SecretStr("{}")))
    assert (cfg.password, cfg.credentials_json, cfg.url, cfg.hostaddr) == (None, None, None, None)
    assert cfg.host == "db.example.com"


# -- routes --------------------------------------------------------------------------------------


def _client(tmp_path, **kw) -> TestClient:
    settings = Settings(data_dir=tmp_path / "pub", secret_key_file=tmp_path / "pub.key", public=True,
                        cookie_secure=False, **kw)
    return TestClient(create_app(settings))


def _wid(c: TestClient) -> str:
    return c.get("/api/workspaces").json()["workspaces"][0]["id"]


def test_routes_refuse_private_hosts(tmp_path):
    with _client(tmp_path) as c:
        wid = _wid(c)
        cfg = {"engine": "postgresql", "host": "10.0.0.5", "database": "d", "username": "u", "password": "p"}
        r = c.post("/api/connections/test", json=cfg)
        assert r.status_code == 200 and not r.json()["ok"] and "private or local" in r.json()["error"]
        r = c.post(f"/api/workspaces/{wid}/connections", json={"name": "db", "config": cfg})
        assert r.status_code == 400 and "private or local" in r.json()["detail"]
        assert c.get(f"/api/workspaces/{wid}/schema").json()["sources"] == []


def test_a_visitors_password_is_used_but_never_saved(tmp_path, monkeypatch):
    db = tmp_path / "shop.db"
    sqlite3.connect(db).execute("create table t(x int)").connection.commit()
    # Stand in for a public Postgres: let this SQLite file through the guard, password and all.
    monkeypatch.setattr("adsci.app.routes.data.check_public_connection", lambda cfg, s: cfg)
    with _client(tmp_path) as c:
        wid = _wid(c)
        cfg = {"engine": "sqlite", "database": str(db), "password": "hunter2"}
        r = c.post(f"/api/workspaces/{wid}/connections", json={"name": "shop", "config": cfg})
        assert r.status_code == 200, r.text
        app = c.app
        assert app.state.sessions.get(wid).sources["shop"].cfg.password.get_secret_value() == "hunter2"
        saved = dict(app.state.store.sources(wid))["shop"]
        assert saved.password is None and saved.database == str(db)
        # After a restart the source waits for the password instead of connecting without it.
        app.state.sessions._sessions.clear()
        sources = c.get(f"/api/workspaces/{wid}/schema").json()["sources"]
        assert {"name": "shop", "status": "unavailable", "error": REENTER_SECRET} in [
            {k: s[k] for k in ("name", "status", "error") if k in s} for s in sources]


def test_connection_attempts_are_rate_limited(tmp_path):
    with _client(tmp_path) as c:
        cfg = {"engine": "sqlite", "database": "x.db"}
        codes = [c.post("/api/connections/test", json=cfg).status_code for _ in range(21)]
        assert codes[:20] == [200] * 20 and codes[20] == 429


def test_sample_database_route(tmp_path):
    with _client(tmp_path, demo_db=False) as c:  # no sample database on this server
        assert c.post(f"/api/workspaces/{_wid(c)}/connections/sample").status_code == 404
    with _client(tmp_path / "demo", demo_db=True) as c:
        assert c.get("/api/config").json() == {"public": True, "demo_db": True}
        wid = _wid(c)
        r = c.post(f"/api/workspaces/{wid}/connections/sample")
        if r.status_code == 503:  # no Postgres on 127.0.0.1:5432 here (the Docker image runs one)
            assert "isn't running" in r.json()["detail"]
            assert c.get(f"/api/workspaces/{wid}/schema").json()["sources"] == []
        else:
            assert r.status_code == 200 and r.json()["name"] == SAMPLE_DB_NAME
            assert {t["name"] for t in r.json()["tables"]} >= {"orders", "customers", "experiment"}
