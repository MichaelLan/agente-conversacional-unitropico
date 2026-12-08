"""Helpers for the usage-analytics tests: app over FakeD1 and row builders."""

import json
import uuid
from datetime import UTC, datetime, timedelta

from admin_fakes import FakeD1

from unitropico_api.core.settings import Settings
from unitropico_api.infra.d1_analytics import D1AnalyticsRepository
from unitropico_api.infra.d1_faq import D1FaqRepository
from unitropico_api.infra.d1_interactions import D1InteractionRepository
from unitropico_api.infra.d1_sources import D1SourceRepository
from unitropico_api.infra.d1_support import D1Access
from unitropico_api.main import create_app

# Real clock: the app services read datetime.now, so rows are placed around it.
NOW = datetime.now(UTC).replace(microsecond=0)


def iso(moment: datetime) -> str:
    """D1 timestamp format."""
    return moment.strftime("%Y-%m-%dT%H:%M:%S.") + f"{moment.microsecond // 1000:03d}Z"


def repos(db: FakeD1 | None) -> dict:
    """create_app kwargs with every usage repository over `db`."""
    access = D1Access(lambda: db)
    return {
        "interactions": D1InteractionRepository(access),
        "faq_repo": D1FaqRepository(access),
        "analytics_repo": D1AnalyticsRepository(access),
        "sources_repo": D1SourceRepository(access),
    }


def usage_app(db: FakeD1 | None, settings: Settings | None = None, **kwargs):
    """App with usage repositories over FakeD1 (or a missing binding)."""
    return create_app(settings=settings or Settings(), **repos(db), **kwargs)


def add_interaction(
    db: FakeD1,
    question: str | None = "¿Qué es Renta Joven?",
    *,
    signature: str | None = "joven renta",
    status: str = "answered",
    reason: str | None = None,
    created_at: datetime = NOW - timedelta(days=1),
    client: str | None = "a" * 16,
    source: str = "typed",
    history_turns: int = 0,
    pii: int = 0,
    latency: int = 1000,
    tokens: int | None = None,
    documents: tuple[str, ...] = ("doc-1",),
    normalized: str | None = None,
    log_mode: str = "full",
) -> str:
    """Insert one chat_interactions row directly and return its id."""
    interaction_id = uuid.uuid4().hex
    answered = status == "answered"
    if status == "abstained" and reason is None:
        reason = "no_evidence"
    if status in ("unavailable", "upstream_invalid") and reason is None:
        reason = "http_503"
    metrics = log_mode == "metrics"
    db.sql(
        "INSERT INTO chat_interactions (id, created_at, log_mode, question, "
        "question_normalized, signature, pii_redacted, is_followup, history_turns, "
        "source, status, reason, citation_count, cited_document_ids, latency_ms, "
        "total_tokens, client_hash) VALUES "
        "(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        interaction_id,
        iso(created_at),
        log_mode,
        None if metrics else question,
        None if metrics else (normalized or (question or "").lower()),
        None if metrics else signature,
        pii,
        int(history_turns > 0),
        history_turns,
        source,
        status,
        None if answered else reason,
        len(documents) if answered else 0,
        json.dumps(list(documents) if answered else []),
        latency,
        tokens,
        client,
    )
    return interaction_id


def add_feedback(db: FakeD1, interaction_id: str, rating: int, reason=None) -> None:
    """Insert a rating directly."""
    db.sql(
        "INSERT INTO chat_feedback (interaction_id, rating, reason) VALUES (?, ?, ?)",
        interaction_id,
        rating,
        reason,
    )
