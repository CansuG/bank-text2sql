"""Application settings, read from environment variables and an optional .env file.

See .env.example for the full list. Secrets such as LLM_API_KEY are never hardcoded.
"""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    llm_provider: str = "gemini"
    llm_model: str = ""
    llm_api_key: SecretStr = SecretStr("")
    llm_timeout_seconds: float = Field(default=30.0, gt=0)
    # Where a local provider (Ollama) listens. Set only here, never from a request: a URL
    # taken from a request would let callers point the server at any address (SSRF).
    llm_base_url: str = "http://localhost:11434"
    # Ollama models that can think (reason before answering) do so by default, which costs
    # minutes per question on a laptop. Off unless asked for; set explicitly, so a model
    # change does not silently change the behaviour.
    ollama_think: bool = False

    bank_db_path: Path = Path("data/generated/bank.db")
    audit_db_path: Path = Path("data/generated/audit.db")

    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    log_format: Literal["console", "json"] = "console"
    sql_timeout_seconds: float = Field(default=5.0, gt=0)
    sql_max_rows: int = Field(default=1000, gt=0)
    # Rows an MCP tool call returns. The calling agent's own model (often a hosted one) reads
    # them, so fewer leave the machine than through the REST API.
    mcp_max_rows: int = Field(default=100, gt=0)
    # off: every table goes into the prompt. lexical: only the tables the question's
    # Turkish terms point to (app/llm/table_selector.py).
    schema_retrieval: Literal["off", "lexical"] = "lexical"


@lru_cache
def get_settings() -> Settings:
    return Settings()
