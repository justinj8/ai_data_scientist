"""Public demo: which database connections a visitor may open, and the built-in sample database.

A visitor's connection is opened by the server, so without checks it would let anyone on the internet reach
whatever the server can: Fly's private network, its metadata API, a database on the machine itself. The rules:
- only network engines (no SQLite file paths) and no raw SQLAlchemy URLs, whose query strings reach the driver;
- the host must resolve only to public internet addresses, and the connection is pinned to the address checked,
  so a DNS answer that changes between the check and the connect can't redirect it (Postgres; MySQL and
  SQL Server without TLS); the container's firewall backstops the rest;
- a BigQuery key may only talk to Google's own token endpoint.
The sample database is the one exception: a read-only Postgres on 127.0.0.1 inside the same machine.
"""

from __future__ import annotations

import ipaddress
import json
import re
import socket

from pydantic import SecretStr

from adsci.config import Settings
from adsci.data.databases import _DEFAULT_PORTS, ConnectionConfig, ConnectionFailed

SAMPLE_DB_NAME = "retail_postgres"
SAMPLE_DB = ConnectionConfig(
    engine="postgresql", host="127.0.0.1", port=5432, database="retail", username="analyst",
    password=SecretStr("analyst"),  # public: a read-only role on public sample data
)

PUBLIC_ENGINES = {"postgresql", "mysql", "mssql", "snowflake", "bigquery"}
_HOSTNAME = re.compile(r"^(?=.{1,253}$)[A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?(\.[A-Za-z0-9]([A-Za-z0-9-]*[A-Za-z0-9])?)*\.?$")
_SNOWFLAKE_ACCOUNT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,254}$")
GOOGLE_TOKEN_URI = "https://oauth2.googleapis.com/token"


def is_sample_db(cfg: ConnectionConfig, settings: Settings) -> bool:
    """The built-in sample database, exactly as the server itself connects to it."""
    return settings.demo_db and cfg == SAMPLE_DB


def _public_address(ip: str) -> bool:
    addr = ipaddress.ip_address(ip.split("%", 1)[0])  # drop an IPv6 zone
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped
    return addr.is_global and not addr.is_multicast


def resolve_public(host: str, port: int) -> str:
    """The address to connect to: ``host`` must resolve, and only to public internet addresses."""
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError):
        raise ConnectionFailed(f"Could not find the host '{host}'. Check the name.") from None
    addrs = list(dict.fromkeys(str(info[4][0]) for info in infos))
    if not addrs or not all(_public_address(a) for a in addrs):
        raise ConnectionFailed(
            f"'{host}' is a private or local address. The public demo can only reach databases on the public internet."
        )
    return next((a for a in addrs if ":" not in a), addrs[0])  # prefer IPv4: Fly machines may lack IPv6 egress


def _check_bigquery_key(raw: str) -> None:
    try:
        key = json.loads(raw)
    except ValueError:
        raise ConnectionFailed("The BigQuery key isn't valid JSON.") from None
    if not isinstance(key, dict) or key.get("type") != "service_account":
        raise ConnectionFailed("Use a BigQuery service-account key (a JSON file with \"type\": \"service_account\").")
    if key.get("token_uri", GOOGLE_TOKEN_URI) != GOOGLE_TOKEN_URI:
        raise ConnectionFailed(f"The key's token_uri must be {GOOGLE_TOKEN_URI}.")
    if key.get("universe_domain", "googleapis.com") != "googleapis.com":
        raise ConnectionFailed("The key's universe_domain must be googleapis.com.")


def check_public_connection(cfg: ConnectionConfig, settings: Settings) -> ConnectionConfig:
    """The config to open for a visitor, pinned to a checked address; raises ConnectionFailed if not allowed."""
    if is_sample_db(cfg, settings):
        return cfg
    if cfg.url is not None:
        raise ConnectionFailed("Connection URLs aren't accepted on the public demo. Fill in the fields instead.")
    if cfg.engine not in PUBLIC_ENGINES:
        raise ConnectionFailed("SQLite files can't be opened on the public demo. Upload CSV or Excel files instead.")
    if cfg.engine == "snowflake":
        if not cfg.account or not _SNOWFLAKE_ACCOUNT.match(cfg.account):
            raise ConnectionFailed("Enter your Snowflake account identifier, for example xy12345.us-east-1.")
        return cfg.model_copy(update={"hostaddr": None})
    if cfg.engine == "bigquery":
        if cfg.credentials_json is None:
            raise ConnectionFailed("Add your BigQuery service-account key.")
        _check_bigquery_key(cfg.credentials_json.get_secret_value())
        return cfg.model_copy(update={"hostaddr": None})
    host = (cfg.host or "").strip()
    if not host or not _HOSTNAME.match(host) and not _is_ip(host):
        raise ConnectionFailed("Enter the database's host name or IP address.")
    port = cfg.port or _DEFAULT_PORTS[cfg.engine]
    if not 1 <= port <= 65535:
        raise ConnectionFailed("The port must be between 1 and 65535.")
    return cfg.model_copy(update={"host": host, "hostaddr": resolve_public(host, port)})


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


def without_secrets(cfg: ConnectionConfig) -> ConnectionConfig:
    """What the public demo saves: no password, key or URL, and no pinned address (it's checked again)."""
    return cfg.model_copy(update={"password": None, "credentials_json": None, "url": None, "hostaddr": None})


def needs_secret(cfg: ConnectionConfig) -> bool:
    """Whether a saved public-demo source can't open until the visitor enters its secret again."""
    return cfg.password is None and cfg.credentials_json is None
