"""D1 adapter of the admin analytics, interaction browser and deletion.

Statements are the same as infra/d1/queries.sql (names in comments); a test
keeps them identical. Days are UTC (Colombia is UTC-5).
"""

import json
from collections.abc import Sequence
from typing import Any

from unitropico_api.infra.d1_support import D1Access

# analytics_totals
ANALYTICS_TOTALS = (
    "SELECT COUNT(*) AS questions, "
    "COALESCE(SUM(status = 'answered'), 0) AS answered, "
    "COALESCE(SUM(status = 'abstained'), 0) AS abstained, "
    "COALESCE(SUM(status IN ('unavailable', 'upstream_invalid')), 0) AS unavailable, "
    "COALESCE(SUM(status = 'abstained' AND reason = 'small_talk'), 0) AS small_talk, "
    "COALESCE(SUM(status = 'abstained' AND reason = 'out_of_scope'), 0) "
    "AS out_of_scope, "
    "COALESCE(SUM(is_followup), 0) AS followups, "
    "COALESCE(SUM(log_mode = 'metrics'), 0) AS opted_out, "
    "COALESCE(SUM(status IN ('answered', 'abstained')), 0) AS timed, "
    "SUM(total_tokens) AS tokens_total, "
    "SUM(CASE WHEN status = 'answered' THEN total_tokens END) AS tokens_answered, "
    "COUNT(CASE WHEN status = 'answered' THEN total_tokens END) "
    "AS answered_with_tokens "
    "FROM chat_interactions WHERE created_at >= ?1"
)
# analytics_feedback
ANALYTICS_FEEDBACK = (
    "SELECT COALESCE(SUM(f.rating = 1), 0) AS up, "
    "COALESCE(SUM(f.rating = -1), 0) AS down "
    "FROM chat_feedback f JOIN chat_interactions i ON i.id = f.interaction_id "
    "WHERE i.created_at >= ?1"
)
# analytics_daily
ANALYTICS_DAILY = (
    "SELECT substr(created_at, 1, 10) AS date, COUNT(*) AS questions, "
    "SUM(status = 'answered') AS answered, SUM(status = 'abstained') AS abstained, "
    "SUM(status IN ('unavailable', 'upstream_invalid')) AS unavailable "
    "FROM chat_interactions WHERE created_at >= ?1 GROUP BY date ORDER BY date"
)
# analytics_reasons
ANALYTICS_REASONS = (
    "SELECT reason, COUNT(*) AS count FROM chat_interactions "
    "WHERE created_at >= ?1 AND reason IS NOT NULL "
    "GROUP BY reason ORDER BY count DESC, reason LIMIT 20"
)
# top_documents
TOP_DOCUMENTS = (
    "SELECT j.value AS document_id, d.title AS title, COUNT(*) AS citations "
    "FROM chat_interactions i, json_each(i.cited_document_ids) j "
    "LEFT JOIN documents d ON d.id = j.value "
    "WHERE i.created_at >= ?1 GROUP BY j.value ORDER BY citations DESC, j.value "
    "LIMIT 10"
)
# latency_percentile: ?2 = offset computed from the count of timed rows.
LATENCY_PERCENTILE = (
    "SELECT latency_ms FROM chat_interactions WHERE created_at >= ?1 "
    "AND status IN ('answered', 'abstained') ORDER BY latency_ms LIMIT 1 OFFSET ?2"
)
_GROUP_FILTER = (
    "FROM chat_interactions i LEFT JOIN chat_feedback f ON f.interaction_id = i.id "
    "WHERE i.signature IS NOT NULL AND i.is_followup = 0 AND i.source = 'typed' "
    "AND i.created_at >= ?1 GROUP BY i.signature "
    "HAVING ?2 = 'all' OR (?2 = 'answered' AND SUM(i.status = 'answered') > 0) "
    "OR (?2 = 'abstained' AND SUM(i.status = 'abstained') > 0)"
)
# question_groups: ?3 = sort (count|recent), ?4 limit, ?5 offset. With
# status=abstained and sort=count the biggest content gaps come first.
QUESTION_GROUPS = (
    "SELECT i.signature AS signature, COUNT(*) AS count, "
    "COUNT(DISTINCT i.client_hash) AS distinct_clients, "
    "SUM(i.status = 'answered') AS answered, SUM(i.status = 'abstained') AS abstained, "
    "MAX(i.created_at) AS last_asked_at, "
    "COALESCE(SUM(f.rating = 1), 0) AS up_votes, "
    "COALESCE(SUM(f.rating = -1), 0) AS down_votes "
    f"{_GROUP_FILTER} "
    "ORDER BY CASE WHEN ?3 = 'recent' THEN MAX(i.created_at) END DESC, "
    "CASE WHEN ?2 = 'abstained' THEN SUM(i.status = 'abstained') END DESC, "
    "COUNT(*) DESC, MAX(i.created_at) DESC, i.signature LIMIT ?4 OFFSET ?5"
)
# question_groups_total
QUESTION_GROUPS_TOTAL = (
    f"SELECT COUNT(*) AS total FROM (SELECT i.signature {_GROUP_FILTER})"
)
_SELECTED = (
    "i.signature IN (SELECT value FROM json_each(?2)) AND i.is_followup = 0 "
    "AND i.source = 'typed' AND i.created_at >= ?1"
)
# question_group_examples
QUESTION_GROUP_EXAMPLES = (
    "SELECT i.signature AS signature, i.question AS question, "
    "MAX(i.pii_redacted) AS pii_redacted, COUNT(*) AS n "
    f"FROM chat_interactions i WHERE {_SELECTED} GROUP BY i.signature, i.question"
)
# question_group_reasons
QUESTION_GROUP_REASONS = (
    "SELECT i.signature AS signature, i.reason AS reason, COUNT(*) AS n "
    f"FROM chat_interactions i WHERE {_SELECTED} AND i.reason IS NOT NULL "
    "AND i.reason <> 'small_talk' GROUP BY i.signature, i.reason"
)
# question_group_faq: alias first, then an entry's own signature.
QUESTION_GROUP_FAQ = (
    "SELECT s.value AS signature, COALESCE("
    "(SELECT a.faq_id FROM faq_signature_aliases a WHERE a.signature = s.value), "
    "(SELECT e.id FROM faq_entries e WHERE e.signature = s.value)) AS faq_id "
    "FROM json_each(?1) s"
)
# interactions_page: ?2 status, ?3 rating, ?4 search key, ?5/?6 cursor, ?7 limit.
INTERACTIONS_PAGE = (
    "SELECT i.id, i.created_at, i.question, i.retrieval_question, i.status, "
    "i.reason, i.source, i.is_followup, i.citation_count, i.cited_document_ids, "
    "i.latency_ms, i.total_tokens, f.rating AS feedback_rating, "
    "f.reason AS feedback_reason "
    "FROM chat_interactions i LEFT JOIN chat_feedback f ON f.interaction_id = i.id "
    "WHERE i.created_at >= ?1 "
    "AND (?2 = 'all' OR i.status = ?2 "
    "OR (?2 = 'unavailable' AND i.status = 'upstream_invalid')) "
    "AND (?3 IS NULL OR (?3 = 'up' AND f.rating = 1) "
    "OR (?3 = 'down' AND f.rating = -1) OR (?3 = 'any' AND f.rating IS NOT NULL) "
    "OR (?3 = 'none' AND f.rating IS NULL)) "
    "AND (?4 IS NULL OR instr(i.question_normalized, ?4) > 0) "
    "AND (?5 IS NULL OR i.created_at < ?5 OR (i.created_at = ?5 AND i.id < ?6)) "
    "ORDER BY i.created_at DESC, i.id DESC LIMIT ?7"
)
# delete_interaction (feedback first, both in one batch)
DELETE_FEEDBACK = "DELETE FROM chat_feedback WHERE interaction_id = ?1"
DELETE_INTERACTION = "DELETE FROM chat_interactions WHERE id = ?1 RETURNING id"
# d1_ping
D1_PING = "SELECT 1 AS ok"


class D1AnalyticsRepository:
    """Read-only analytics over the usage log, plus per-row deletion."""

    def __init__(self, access: D1Access) -> None:
        """Receive the shared D1 access."""
        self._d1 = access

    async def summary(self, start: str) -> dict[str, Any]:
        """Totals, feedback, daily buckets, reasons and top documents."""
        totals, feedback, daily, reasons, documents = await self._d1.batch(
            [
                self._d1.stmt(ANALYTICS_TOTALS, start),
                self._d1.stmt(ANALYTICS_FEEDBACK, start),
                self._d1.stmt(ANALYTICS_DAILY, start),
                self._d1.stmt(ANALYTICS_REASONS, start),
                self._d1.stmt(TOP_DOCUMENTS, start),
            ]
        )
        return {
            "totals": totals[0] if totals else {},
            "feedback": feedback[0] if feedback else {},
            "daily": daily,
            "reasons": reasons,
            "top_documents": documents,
        }

    async def latency_at(self, start: str, offsets: Sequence[int]) -> list[int | None]:
        """Latency at each offset of the sorted timed rows."""
        results = await self._d1.batch(
            [self._d1.stmt(LATENCY_PERCENTILE, start, offset) for offset in offsets]
        )
        return [int(rows[0]["latency_ms"]) if rows else None for rows in results]

    async def question_groups(
        self, start: str, status: str, sort: str, limit: int, offset: int
    ) -> tuple[list[dict[str, Any]], int]:
        """One page of signature groups and the total number of groups."""
        page, total = await self._d1.batch(
            [
                self._d1.stmt(QUESTION_GROUPS, start, status, sort, limit, offset),
                self._d1.stmt(QUESTION_GROUPS_TOTAL, start, status),
            ]
        )
        return page, int(total[0]["total"]) if total else 0

    async def group_annotations(
        self, start: str, signatures: Sequence[str]
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
        """(examples, reasons, faq ids) of the given signatures."""
        if not signatures:
            return [], [], []
        selected = json.dumps(list(signatures))
        examples, reasons, faq = await self._d1.batch(
            [
                self._d1.stmt(QUESTION_GROUP_EXAMPLES, start, selected),
                self._d1.stmt(QUESTION_GROUP_REASONS, start, selected),
                self._d1.stmt(QUESTION_GROUP_FAQ, selected),
            ]
        )
        return examples, reasons, faq

    async def interactions(
        self,
        start: str,
        status: str,
        rating: str | None,
        search: str | None,
        cursor: tuple[str, str] | None,
        limit: int,
    ) -> list[dict[str, Any]]:
        """One page of interactions, newest first (keyset pagination)."""
        before, before_id = cursor if cursor else (None, None)
        return await self._d1.all(
            INTERACTIONS_PAGE, start, status, rating, search, before, before_id, limit
        )

    async def delete_interaction(self, interaction_id: str) -> bool:
        """Delete an interaction and its feedback; False when it did not exist."""
        _, deleted = await self._d1.batch(
            [
                self._d1.stmt(DELETE_FEEDBACK, interaction_id),
                self._d1.stmt(DELETE_INTERACTION, interaction_id),
            ]
        )
        return bool(deleted)

    async def ping(self) -> bool:
        """True when D1 answers a trivial query."""
        try:
            return bool(await self._d1.all(D1_PING))
        except Exception:  # Health probes never raise.
            return False
