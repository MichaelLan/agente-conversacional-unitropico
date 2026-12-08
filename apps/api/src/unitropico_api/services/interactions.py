"""Record pseudonymous chat interactions and user feedback."""

import hashlib
import hmac
import json
from collections.abc import Mapping
from datetime import UTC
from typing import Protocol

from unitropico_api.core.logger import get_logger
from unitropico_api.domain.admin import StorageUnavailable
from unitropico_api.domain.interactions import (
    MAX_CITED_IDS,
    MAX_QUESTION_LENGTH,
    MAX_REASON_LENGTH,
    SESSION_ID,
    FeedbackRequest,
    InteractionDraft,
    iso_timestamp,
)
from unitropico_api.domain.questions import clean, normalize, scrub_pii, signature
from unitropico_api.services.rate_limit import (
    ANONYMOUS_KEY,
    DEFAULT_SALT,
    normalize_client,
)

_log = get_logger()


class InteractionRepository(Protocol):
    """Port to the interaction log and feedback storage."""

    async def insert_interaction(self, row: Mapping[str, object]) -> None:
        """Insert one prepared chat_interactions row."""
        ...

    async def upsert_feedback(
        self, interaction_id: str, rating: int, reason: str | None
    ) -> None:
        """Store or overwrite one rating."""
        ...


def _hmac16(salt: str, message: str) -> str:
    """First 16 hex characters of HMAC-SHA256(salt, message)."""
    return hmac.new(salt.encode(), message.encode(), hashlib.sha256).hexdigest()[:16]


def client_hash(salt: str, client_ip: str | None, day: str) -> str | None:
    """Daily-rotating client pseudonym; None without a valid IP.

    HMAC over ``analytics-v1|<YYYY-MM-DD>|<IPv4 or IPv6 /64>``: stable within
    one UTC day, unlinkable across days, never the IP itself.
    """
    network = normalize_client(client_ip)
    if network == ANONYMOUS_KEY:
        return None
    return _hmac16(salt or DEFAULT_SALT, f"analytics-v1|{day}|{network}")


def session_hash(salt: str, session_id: str | None) -> str | None:
    """Pseudonym of a per-tab session UUID v4; None for anything else."""
    if not session_id or not SESSION_ID.match(session_id):
        return None
    return _hmac16(salt or DEFAULT_SALT, f"session-v1|{session_id.lower()}")


def _ids(values: tuple[str, ...]) -> str:
    """JSON array of unique ids in first-seen order, at most 32."""
    return json.dumps(list(dict.fromkeys(values))[:MAX_CITED_IDS])


def _stored_text(text: str | None) -> tuple[str | None, bool]:
    """Clean, scrub and cap a question for storage."""
    if text is None:
        return None, False
    cleaned = clean(text)
    if not cleaned:
        return None, False
    scrubbed, redacted = scrub_pii(cleaned)
    return scrubbed[:MAX_QUESTION_LENGTH], redacted


def build_row(draft: InteractionDraft, salt: str) -> dict[str, object]:
    """Turn a draft into a chat_interactions row (scrubbed, hashed, coherent).

    Follow-ups and small talk get no signature (they never become FAQs).
    Metrics-only rows keep no text at all.
    """
    full = draft.log_mode == "full"
    question, redacted = _stored_text(draft.question) if full else (None, False)
    if full and question is None:
        question = "[vacío]"
    retrieval, retrieval_redacted = (
        _stored_text(draft.extras.retrieval_question) if full else (None, False)
    )
    normalized = normalize(question)[:MAX_QUESTION_LENGTH] if question else None
    followup = draft.history_turns > 0
    group = None
    if normalized and not followup and draft.reason != "small_talk":
        group = signature(normalized)
    answered = draft.status == "answered"
    reason = None if answered else (draft.reason or "unknown")[:MAX_REASON_LENGTH]
    return {
        "id": draft.interaction_id,
        "created_at": iso_timestamp(draft.created_at),
        "log_mode": draft.log_mode,
        "question": question,
        "question_normalized": normalized,
        "signature": group,
        "pii_redacted": int(redacted or retrieval_redacted),
        "retrieval_question": retrieval,
        "is_followup": int(followup),
        "history_turns": min(max(draft.history_turns, 0), 6),
        "source": draft.source,
        "status": draft.status,
        "reason": reason,
        "citation_count": min(len(draft.cited_chunk_ids), MAX_CITED_IDS)
        if answered
        else 0,
        "cited_document_ids": _ids(draft.cited_document_ids) if answered else "[]",
        "cited_chunk_ids": _ids(draft.cited_chunk_ids) if answered else "[]",
        "latency_ms": max(draft.latency_ms, 0),
        "retrieval_ms": draft.extras.retrieval_ms,
        "generation_ms": draft.extras.generation_ms,
        "total_tokens": draft.extras.total_tokens,
        "client_hash": client_hash(salt, draft.client_ip, _day(draft)),
        "session_hash": session_hash(salt, draft.session_id),
    }


def _day(draft: InteractionDraft) -> str:
    """UTC day of the interaction (rotation key of the client hash)."""
    return draft.created_at.astimezone(UTC).strftime("%Y-%m-%d")


class InteractionRecorder:
    """Persist one interaction after the response; never raises."""

    def __init__(
        self, repository: InteractionRepository, *, salt: str, enabled: bool = True
    ) -> None:
        """Receive the port, the HMAC salt and the kill switch."""
        self._repository = repository
        self._salt = salt or DEFAULT_SALT
        self.enabled = enabled

    async def record(self, draft: InteractionDraft) -> None:
        """Scrub, hash and insert; failures are logged by type only."""
        if not self.enabled:
            return
        try:
            await self._repository.insert_interaction(build_row(draft, self._salt))
        except Exception as error:  # Logging must never break a response.
            _log.warning("interaction_log_failed error=%s", type(error).__name__)


class FeedbackService:
    """Store thumbs up/down ratings without revealing whether an id exists."""

    def __init__(self, repository: InteractionRepository | None) -> None:
        """Receive the port (None when D1 is not configured)."""
        self._repository = repository

    async def submit(self, feedback: FeedbackRequest) -> None:
        """Upsert the rating; raises StorageUnavailable when D1 fails."""
        if self._repository is None:
            raise StorageUnavailable(
                "storage_unavailable", "El almacenamiento no está configurado."
            )
        await self._repository.upsert_feedback(
            feedback.interaction_id, feedback.rating, feedback.reason
        )
