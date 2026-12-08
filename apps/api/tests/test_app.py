import ast
import asyncio
import importlib
import json
import logging
from pathlib import Path

import pytest
from fastapi import FastAPI
from pydantic import ValidationError
from starlette.types import Message

from unitropico_api.core.settings import Settings
from unitropico_api.main import create_app


def make_app() -> FastAPI:
    """Construye la aplicación por su única entrada pública de composición."""
    return importlib.import_module("unitropico_api.main").create_app()


def request(app: FastAPI, path: str) -> list[Message]:
    """Ejecuta un GET ASGI en memoria y conserva sus mensajes de respuesta."""
    messages: list[Message] = []

    async def receive() -> Message:
        """Entrega un GET sin cuerpo al endpoint síncrono o asíncrono."""
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: Message) -> None:
        """Captura los mensajes HTTP emitidos por la aplicación."""
        messages.append(message)

    async def run() -> None:
        """Invoca ASGI sin servidor, red ni cliente HTTP adicional."""
        await app(
            {
                "type": "http",
                "asgi": {"version": "3.0"},
                "http_version": "1.1",
                "method": "GET",
                "scheme": "http",
                "path": path,
                "raw_path": path.encode(),
                "query_string": b"",
                "root_path": "",
                "headers": [],
                "server": ("test", 80),
                "client": ("test", 1234),
            },
            receive,
            send,
        )

    asyncio.run(run())
    return messages


@pytest.mark.parametrize(
    ("path", "status", "body"),
    [("/health", 200, {"status": "ok"}), ("/missing", 404, {"detail": "Not Found"})],
)
def test_http_contract(
    monkeypatch: pytest.MonkeyPatch, path: str, status: int, body: dict[str, str]
) -> None:
    """Verifica estado, JSON y finalización de salud local y ruta inexistente."""
    monkeypatch.delenv("LOG_LEVEL", raising=False)
    messages = request(make_app(), path)
    assert messages[0]["type"] == "http.response.start"
    assert messages[0]["status"] == status
    assert (b"content-type", b"application/json") in messages[0]["headers"]
    assert all(message["type"] == "http.response.body" for message in messages[1:])
    assert json.loads(b"".join(message["body"] for message in messages[1:])) == body
    assert not messages[-1].get("more_body", False)


@pytest.mark.parametrize("level", ["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"])
def test_explicit_log_levels(monkeypatch: pytest.MonkeyPatch, level: str) -> None:
    """Aplica cada nivel permitido al logger propio sin duplicar handlers."""
    monkeypatch.setenv("LOG_LEVEL", level)
    make_app()
    logger = logging.getLogger("unitropico_api")
    assert logger.level == getattr(logging, level)
    handlers = tuple(logger.handlers)
    make_app()
    assert tuple(logger.handlers) == handlers
    assert sum(h.name == "unitropico_api.stderr" for h in handlers) == 1
    assert not logger.propagate


def test_default_and_fresh_configuration(monkeypatch: pytest.MonkeyPatch) -> None:
    """Lee el entorno en cada composición, no al importar ni desde un singleton."""
    monkeypatch.setenv("LOG_LEVEL", "ERROR")
    make_app()
    monkeypatch.delenv("LOG_LEVEL")
    make_app()
    assert logging.getLogger("unitropico_api").level == logging.INFO


@pytest.mark.parametrize("level", ["", "info", "TRACE", "20", " INFO "])
def test_invalid_level_fails_before_logging(
    monkeypatch: pytest.MonkeyPatch, level: str
) -> None:
    """Rechaza configuración inválida sin modificar el logging existente."""
    logger = logging.getLogger("unitropico_api")
    before = (logger.level, tuple(logger.handlers), logger.propagate)
    monkeypatch.setenv("LOG_LEVEL", level)
    with pytest.raises(ValidationError, match="log_level"):
        make_app()
    assert (logger.level, tuple(logger.handlers), logger.propagate) == before


def test_configuration_boundary() -> None:
    """Solo la composición lee el entorno o importa settings."""
    make_app()
    source = Path(__file__).parents[1] / "src" / "unitropico_api"
    settings_importers = set()
    environment_readers = set()
    for path in source.rglob("*.py"):
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                if "settings" in node.module.split("."):
                    settings_importers.add(path.relative_to(source).as_posix())
                if node.module == "os":
                    environment_readers.add(path.relative_to(source).as_posix())
            if isinstance(node, ast.Import):
                if any(alias.name == "os" for alias in node.names):
                    environment_readers.add(path.relative_to(source).as_posix())
    assert settings_importers == {"main.py"}
    assert environment_readers == {"main.py"}


def test_settings_from_mapping_defaults_and_overrides() -> None:
    """Construye settings desde un mapping, con defaults documentados."""
    default = Settings.from_mapping({})
    assert default.expose_docs is False
    assert default.rag_retrieval_timeout_seconds == 10
    assert default.rag_answer_timeout_seconds == 45
    custom = Settings.from_mapping(
        {"EXPOSE_DOCS": "true", "RAG_ANSWER_TIMEOUT_SECONDS": "30", "OTHER": "x"}
    )
    assert custom.expose_docs is True
    assert custom.rag_answer_timeout_seconds == 30
    with pytest.raises(ValidationError, match="rag_answer_timeout_seconds"):
        Settings.from_mapping({"RAG_ANSWER_TIMEOUT_SECONDS": "0"})


@pytest.mark.parametrize("expose", [False, True])
def test_docs_flag(expose: bool) -> None:
    """Expone /docs, /redoc y /openapi.json solo con EXPOSE_DOCS."""
    app = create_app(settings=Settings(expose_docs=expose))
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert request(app, path)[0]["status"] == (200 if expose else 404)


def test_usage_settings_defaults_and_validation() -> None:
    """Usage-log, FAQ and privacy settings have documented defaults and bounds."""
    default = Settings.from_mapping({})
    assert default.interaction_log_enabled is True
    assert default.retention_days == 180
    assert default.faq_publish_mode == "auto"
    assert (default.faq_min_public, default.faq_max_public) == (6, 12)
    assert default.privacy_controller == "Unitrópico – Bienestar Universitario"
    assert default.privacy_contact_email == default.privacy_policy_url == ""
    custom = Settings.from_mapping(
        {
            "INTERACTION_LOG_ENABLED": "false",
            "RETENTION_DAYS": "30",
            "FAQ_PUBLICATION_MODE": "review",
            "PRIVACY_CONTACT_EMAIL": "datos@unitropico.edu.co",
        }
    )
    assert custom.interaction_log_enabled is False
    assert custom.faq_publish_mode == "review"
    both = {"FAQ_PUBLICATION_MODE": "review", "FAQ_PUBLISH_MODE": "auto"}
    assert Settings.from_mapping(both).faq_publish_mode == "auto"
    for bad in (
        {"RETENTION_DAYS": "29"},
        {"RETENTION_DAYS": "366"},
        {"FAQ_PUBLISH_MODE": "manual"},
        {"FAQ_MIN_PUBLIC": "13"},
        {"FAQ_MIN_ANSWERED_RATE": "1.5"},
        {"PRIVACY_POLICY_URL": "http://inseguro.example"},
        {"PRIVACY_CONTACT_EMAIL": "no es correo"},
    ):
        with pytest.raises(ValidationError):
            Settings.from_mapping(bad)


def test_app_composes_without_usage_repositories() -> None:
    """Default composition: FAQ, feedback and sources answer 503."""
    from admin_fakes import call

    app = create_app(settings=Settings())
    for method, path, body in (
        ("GET", "/faq", None),
        ("POST", "/feedback", {"interaction_id": "a" * 32, "rating": 1}),
        ("GET", "/public/sources/ver-1", None),
    ):
        status, _, payload = call(app, method, path, body=body)
        assert (status, payload["error"]["code"]) == (503, "storage_unavailable")
