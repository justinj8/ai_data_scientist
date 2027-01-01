"""Application settings, loaded from environment variables prefixed with ``ADSCI_``."""

from functools import lru_cache
from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="ADSCI_", env_file=".env", extra="ignore")

    data_dir: Path = Path("data")
    max_agent_steps: int = 12
    # Investigate mode ("why did churn rise?"): a few steps to scope the change, then up to this many hypotheses,
    # each tested in its own branch with its own step budget, a few at a time, then a ranked report.
    investigate_scope_steps: int = 4
    investigate_max_hypotheses: int = 5
    investigate_steps_per_hypothesis: int = 6
    investigate_parallel: int = 3
    investigate_report_steps: int = 2
    history_char_budget: int = 600_000
    verifier_critic: bool = True
    kernel_timeout_s: int = 60
    sql_row_limit: int = 10_000  # default rows returned to the UI / model
    analysis_row_limit: int = 1_000_000  # max rows loaded for analysis (tools, kernel sql())
    sql_timeout_s: int = 30
    preview_rows: int = 50
    model_summary_chars: int = 4000
    session_idle_minutes: int = 60
    bigquery_max_bytes_billed: int = 1_000_000_000
    public_base_url: str = "http://127.0.0.1:8000"
    sample_dir: Path | None = None
    internal_base_url: str = "http://127.0.0.1:8000"
    xai_oauth_client_id: str | None = None  # only an ID xAI issued to you; enables SuperGrok sign-in
    secret_key_file: Path | None = None
    secret_key: SecretStr | None = None  # when set, wins over the key file and the keychain
    # Run analysis kernels as another OS user (Docker sets these) so they can't read credentials.
    # One OS user per running kernel (each with a same-named group); Docker creates them. Empty = no sandbox.
    kernel_users: list[str] = []
    kernel_work_root: Path | None = None
    static_dir: Path | None = None  # built frontend (frontend/dist); served at / when set
    host: str = "127.0.0.1"
    # Host headers the API answers to; blocks DNS-rebinding attacks from web pages.
    allowed_hosts: list[str] = ["127.0.0.1", "localhost", "::1"]
    public: bool = False  # public demo: per-visitor workspaces, caps and rate limits
    demo_db: bool = False  # the Docker image runs the read-only sample Postgres on 127.0.0.1:5432
    cookie_secure: bool = True  # Secure flag on the visitor cookie; off only for plain-http tests
    # After startup, import the slow libraries (models, plotting, provider SDKs) in a background thread, so the
    # port opens at once and the first question rarely waits for them. The test suite turns it off.
    warm_imports: bool = True
    # Start the analysis kernel (about 2 s) as soon as a question comes in, while the model plans its first step,
    # instead of when the first Python step needs it. Off where kernels come from a small sandbox pool, which a
    # question that never runs Python mustn't hold. The test suite turns it off.
    prestart_kernel: bool = True
    port: int = 8000  # set in Docker; otherwise the OS keychain holds the key


@lru_cache
def get_settings() -> Settings:
    return Settings()
