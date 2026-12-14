"""Every setting of every process, as environment variables `WORKER_<NAME>` (e.g. WORKER_DSN)."""

import socket

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="WORKER_")

    dsn: str = "postgresql://worker:worker@localhost:55433/worker"
    id: str = socket.gethostname()
    poll_interval_seconds: float = 2.0
    batch_size: int = 8  # upper bound on tasks per claim; each template has its own (catalog)
    lease_seconds: int = 900  # must cover a whole batch: 8 x (triage + explain) on a slow model
    max_attempts: int = 3
    backoff_seconds: float = 5.0

    # Any OpenAI-compatible endpoint: local Ollama, the cluster model, or `python -m llm_worker fake-llm`.
    llm_base_url: str = "http://localhost:11434/v1"
    llm_model: str = "qwen2.5:7b"
    llm_api_key: str = "unused"
    llm_timeout_seconds: float = 180.0
    llm_concurrency: int = 4  # parallel calls inside one LOTUS batch
    # Two tiers (light: filters and drafts; heavy: explanations and summaries). Unset = the common endpoint above,
    # which is how it runs locally: one Ollama, one model.
    llm_light_base_url: str | None = None
    llm_light_model: str | None = None
    llm_heavy_base_url: str | None = None
    llm_heavy_model: str | None = None

    # Patient directory: names for the UI from db_lord's GraphQL API; unset = mock labels only
    db_lord_url: str | None = None
    db_lord_token: str = ""
    scenarios_dir: str | None = None  # `load-mock` input; default: the scenarios bundled in llm_worker/mock/scenarios
    # Watch rules for a worker running without the scheduler (testing.fakes.InMemoryRuleSource.from_yaml);
    # unset = the scheduler tables
    rules_file: str | None = None

    # Comma-separated templates this worker claims; empty = all. E.g. "shift_review" for a clinical pool.
    templates: str = ""

    web_host: str = "127.0.0.1"
    web_port: int = 8000

    # `python -m llm_worker scheduler`: rules API, plus the tick that enqueues shift reviews
    scheduler_host: str = "127.0.0.1"
    scheduler_port: int = 8001
    tick_seconds: float = 30.0

    @property
    def template_list(self) -> list[str] | None:
        names = [t.strip() for t in self.templates.split(",") if t.strip()]
        return names or None
