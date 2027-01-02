"""The web page and what it relies on: a per-request LLM choice with the caller's own key.

The key must never come back in a response, reach the audit database or a log line, or stay
in the client cache.
"""

import sqlite3
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from structlog.testing import capture_logs

from app.api import v1
from app.api.v1.query import get_sql_generator
from app.core.config import Settings, get_settings
from app.core.exceptions import LLMAuthError
from app.llm.base import PromptContext, SQLDraft, SQLGenerator
from app.llm.factory import LLMConfig
from app.main import CONTENT_SECURITY_POLICY, app
from app.schemas.query import LLMChoice
from scripts.generate_data import GeneratorConfig, build_database
from tests.fakes import FakeSQLGenerator, fixed_source

URL = "/api/v1/query"
KEY = "AIza-test-SECRET-key-0001"
QUESTION = "Kaç müşteri var?"


@pytest.fixture(scope="module")
def db_path(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("db") / "bank.db"
    build_database(path, GeneratorConfig(
        n_individual=20, n_corporate=4, start=date(2025, 1, 1), end=date(2025, 2, 28)
    ))
    return path


@pytest.fixture
def client(db_path: Path) -> Iterator[TestClient]:
    settings = Settings(_env_file=None, bank_db_path=db_path,  # type: ignore[call-arg]
                        llm_provider="gemini", llm_model="server-model", llm_api_key="server-key",
                        llm_base_url="http://127.0.0.1:11434")
    app.dependency_overrides[get_settings] = lambda: settings
    yield TestClient(app)
    app.dependency_overrides.clear()


def audit_rows(path: Path) -> list[sqlite3.Row]:
    with sqlite3.connect(path) as conn:
        conn.row_factory = sqlite3.Row
        return conn.execute("SELECT * FROM query_audit ORDER BY id").fetchall()


class RecordingSource:
    """A generator source that remembers which LLM choice each request asked for."""

    def __init__(self, generator: SQLGenerator) -> None:
        self.generator = generator
        self.choices: list[LLMChoice | None] = []

    def __call__(self, choice: LLMChoice | None) -> SQLGenerator:
        self.choices.append(choice)
        return self.generator


def gemini(key: str = KEY, model: str = "gemini-3.1-flash-lite", **extra: Any) -> dict[str, Any]:
    return {"question": QUESTION,
            "llm": {"provider": "gemini", "model": model, "api_key": key, **extra}}


# --- per-request choice -------------------------------------------------------------------

def test_request_choice_is_used_and_audited(client: TestClient, audit_db: Path) -> None:
    source = RecordingSource(FakeSQLGenerator("SELECT COUNT(*) FROM customers"))
    app.dependency_overrides[get_sql_generator] = lambda: source

    response = client.post(URL, json=gemini())

    assert response.status_code == 200
    (choice,) = source.choices
    assert choice is not None
    assert (choice.provider, choice.model) == ("gemini", "gemini-3.1-flash-lite")
    (row,) = audit_rows(audit_db)
    assert (row["llm_source"], row["llm_provider"], row["llm_model"]) == (
        "request", "gemini", "gemini-3.1-flash-lite")


def test_without_a_choice_the_server_settings_are_audited(
    client: TestClient, audit_db: Path
) -> None:
    source = RecordingSource(FakeSQLGenerator("SELECT 1"))
    app.dependency_overrides[get_sql_generator] = lambda: source

    assert client.post(URL, json={"question": QUESTION}).status_code == 200

    assert source.choices == [None]
    (row,) = audit_rows(audit_db)
    assert (row["llm_source"], row["llm_provider"], row["llm_model"]) == (
        "server", "gemini", "server-model")


def test_request_key_gets_an_uncached_client_at_the_server_address(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    built: list[tuple[LLMConfig, bool]] = []

    def build(config: LLMConfig, *, cache: bool = True) -> SQLGenerator:
        built.append((config, cache))
        return FakeSQLGenerator("SELECT 1")

    monkeypatch.setattr(v1.query, "build_from_config", build)
    client.post(URL, json=gemini())
    client.post(URL, json={"question": QUESTION,
                           "llm": {"provider": "ollama", "model": "gemma4:12b"}})

    (gemini_config, gemini_cache), (ollama_config, _) = built
    assert (gemini_config.api_key, gemini_cache) == (KEY, False)
    assert ollama_config.api_key == ""
    assert ollama_config.base_url == "http://127.0.0.1:11434"  # from settings, never a request


def test_unconfigured_server_provider_is_audited(client: TestClient, audit_db: Path,
                                                 db_path: Path) -> None:
    app.dependency_overrides[get_settings] = lambda: Settings(  # type: ignore[call-arg]
        _env_file=None, bank_db_path=db_path, llm_provider="gemini", llm_model="m")

    response = client.post(URL, json={"question": QUESTION})

    assert response.json()["error_code"] == "LLM_NOT_CONFIGURED"
    (row,) = audit_rows(audit_db)
    assert (row["outcome"], row["error_code"]) == ("failed", "LLM_NOT_CONFIGURED")


class RejectedKey:
    def generate(self, question: str, context: PromptContext) -> SQLDraft:
        raise LLMAuthError("Gemini rejected the API key: 400 INVALID_ARGUMENT")


def test_rejected_key_is_reported_as_such(client: TestClient) -> None:
    app.dependency_overrides[get_sql_generator] = lambda: fixed_source(RejectedKey())

    response = client.post(URL, json=gemini())

    assert response.status_code == 400
    assert response.json() == {
        "error_code": "LLM_AUTH_FAILED",
        "message": "Dil modeli API anahtarı geçersiz ya da bu model için yetkisi yok.",
    }


# --- validation ---------------------------------------------------------------------------

@pytest.mark.parametrize("llm", [
    {"provider": "gemini", "model": "gemini-3.1-flash-lite"},               # no key
    {"provider": "gemini", "model": "gemini-3.1-flash-lite", "api_key": "  "},
    {"provider": "ollama", "model": "gemma4:12b", "api_key": KEY},          # key not used
    {"provider": "ollama", "model": "gemma4:12b", "base_url": "http://10.0.0.5"},  # SSRF
    {"provider": "openai", "model": "gpt", "api_key": KEY},
    {"provider": "gemini", "model": "../../v1beta/files", "api_key": KEY},
    {"provider": "gemini", "model": "a b", "api_key": KEY},
    {"provider": "gemini", "model": "m" * 101, "api_key": KEY},
    {"provider": "gemini", "model": "gemini", "api_key": "k" * 201},
])
def test_invalid_choice_is_rejected_before_any_llm(client: TestClient, audit_db: Path,
                                                    llm: dict[str, str]) -> None:
    source = RecordingSource(FakeSQLGenerator("SELECT 1"))
    app.dependency_overrides[get_sql_generator] = lambda: source

    response = client.post(URL, json={"question": QUESTION, "llm": llm})

    assert response.status_code == 422
    assert source.choices == []


@pytest.mark.parametrize("payload", [
    gemini(model="bad model"),                        # the key sits next to the bad field
    gemini(key=KEY + "x" * 200),                      # the key itself is the bad field
    gemini(base_url="http://10.0.0.5"),               # extra field in the same object
    {"question": "", "llm": gemini()["llm"]},
])
def test_rejected_request_never_echoes_the_key(client: TestClient, payload: dict[str, Any]) -> None:
    with capture_logs() as logs:
        response = client.post(URL, json=payload)

    assert response.status_code == 422
    assert KEY not in response.text
    assert all("input" not in error for error in response.json()["detail"])
    assert response.json()["detail"][0]["loc"][0] == "body"
    assert KEY not in str(logs)


def test_key_is_not_in_the_audit_logs_or_the_answer(client: TestClient, audit_db: Path) -> None:
    app.dependency_overrides[get_sql_generator] = lambda: fixed_source(
        FakeSQLGenerator("SELECT COUNT(*) FROM customers"))

    with capture_logs() as logs:
        response = client.post(URL, json=gemini())

    assert response.status_code == 200
    assert KEY not in response.text
    assert KEY not in str(logs)
    assert KEY.encode() not in audit_db.read_bytes()


def test_key_does_not_show_in_a_repr() -> None:
    choice = LLMChoice(provider="gemini", model="m", api_key=KEY)  # type: ignore[arg-type]
    assert KEY not in repr(choice)
    assert KEY not in str(choice.model_dump())


# --- the page -----------------------------------------------------------------------------

def test_page_is_served_with_security_headers(client: TestClient) -> None:
    response = client.get("/")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert "Banka Veri Asistanı" in response.text
    assert response.headers["Content-Security-Policy"] == CONTENT_SECURITY_POLICY
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    assert response.headers["Referrer-Policy"] == "no-referrer"


@pytest.mark.parametrize(("path", "kind"), [("/app.js", "javascript"), ("/style.css", "css")])
def test_page_assets_are_served(client: TestClient, path: str, kind: str) -> None:
    response = client.get(path)

    assert response.status_code == 200
    assert kind in response.headers["content-type"]


def test_page_has_no_inline_script_or_html_injection(client: TestClient) -> None:
    page = client.get("/").text
    script = client.get("/app.js").text

    assert "<script>" not in page and "onclick" not in page  # the CSP would block them
    assert ".innerHTML" not in script and "insertAdjacentHTML" not in script
    assert "localStorage" not in script and "sessionStorage" not in script


def test_api_routes_still_win_over_the_page(client: TestClient) -> None:
    assert client.get("/health").json() == {"status": "ok"}
    assert "swagger" in client.get("/docs").text.lower()
    assert "Content-Security-Policy" not in client.get("/docs").headers
