"""D1 adapter of the usage log and feedback (tables of migration 0002)."""

from collections.abc import Mapping

from unitropico_api.infra.d1_support import D1Access

# Same statements as infra/d1/queries.sql (insert_interaction, upsert_feedback);
# a test keeps them identical.
INSERT_INTERACTION = (
    "INSERT INTO chat_interactions (id, created_at, log_mode, question, "
    "question_normalized, signature, pii_redacted, retrieval_question, is_followup, "
    "history_turns, source, status, reason, citation_count, cited_document_ids, "
    "cited_chunk_ids, latency_ms, retrieval_ms, generation_ms, total_tokens, "
    "client_hash, session_hash) VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, "
    "?11, ?12, ?13, ?14, ?15, ?16, ?17, ?18, ?19, ?20, ?21, ?22)"
)
INTERACTION_COLUMNS = (
    "id",
    "created_at",
    "log_mode",
    "question",
    "question_normalized",
    "signature",
    "pii_redacted",
    "retrieval_question",
    "is_followup",
    "history_turns",
    "source",
    "status",
    "reason",
    "citation_count",
    "cited_document_ids",
    "cited_chunk_ids",
    "latency_ms",
    "retrieval_ms",
    "generation_ms",
    "total_tokens",
    "client_hash",
    "session_hash",
)
UPSERT_FEEDBACK = (
    "INSERT INTO chat_feedback (interaction_id, rating, reason) VALUES (?1, ?2, ?3) "
    "ON CONFLICT (interaction_id) DO UPDATE SET rating = excluded.rating, "
    "reason = excluded.reason, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')"
)


class D1InteractionRepository:
    """Write interaction rows and feedback; reads live in the analytics adapter."""

    def __init__(self, access: D1Access) -> None:
        """Receive the shared D1 access."""
        self._d1 = access

    async def insert_interaction(self, row: Mapping[str, object]) -> None:
        """Insert one prepared row (keys = INTERACTION_COLUMNS)."""
        values = [row[column] for column in INTERACTION_COLUMNS]
        await self._d1.batch([self._d1.stmt(INSERT_INTERACTION, *values)])

    async def upsert_feedback(
        self, interaction_id: str, rating: int, reason: str | None
    ) -> None:
        """Store or overwrite the rating of an interaction."""
        await self._d1.batch(
            [self._d1.stmt(UPSERT_FEEDBACK, interaction_id, rating, reason)]
        )
