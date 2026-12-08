"""Admin insights over the usage log: KPIs, question groups, interactions."""

import base64
import binascii
import json
import math
from collections import Counter, defaultdict
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from unitropico_api.domain.admin import InvalidInput, NotFound, StorageUnavailable
from unitropico_api.domain.interactions import INTERACTION_ID, iso_timestamp
from unitropico_api.domain.questions import display_text, search_key

Row = dict[str, Any]
WINDOWS = frozenset({7, 30, 90})
MAX_SEARCH = 100


class AnalyticsRepository(Protocol):
    """Port to the analytics reads and per-row deletion."""

    async def summary(self, start: str) -> Row:
        """Totals, feedback, daily, reasons, top documents."""
        ...

    async def latency_at(self, start: str, offsets: Sequence[int]) -> list[int | None]:
        """Latency at offsets of the sorted timed rows."""
        ...

    async def question_groups(
        self, start: str, status: str, sort: str, limit: int, offset: int
    ) -> tuple[list[Row], int]:
        """One page of groups and the total."""
        ...

    async def group_annotations(
        self, start: str, signatures: Sequence[str]
    ) -> tuple[list[Row], list[Row], list[Row]]:
        """Examples, reasons and FAQ ids of signatures."""
        ...

    async def interactions(
        self,
        start: str,
        status: str,
        rating: str | None,
        search: str | None,
        cursor: tuple[str, str] | None,
        limit: int,
    ) -> list[Row]:
        """One page of interactions."""
        ...

    async def delete_interaction(self, interaction_id: str) -> bool:
        """Delete one interaction and its feedback."""
        ...

    async def ping(self) -> bool:
        """True when storage answers."""
        ...


def rate(numerator: int, denominator: int) -> float | None:
    """Ratio rounded to 4 decimals, or None for a zero denominator."""
    return round(numerator / denominator, 4) if denominator > 0 else None


def percentile_offset(count: int, fraction: float) -> int | None:
    """Nearest-rank offset (0-based) of a percentile, None without rows."""
    if count <= 0:
        return None
    return min(count - 1, max(0, math.ceil(fraction * count) - 1))


def encode_cursor(created_at: str, interaction_id: str) -> str:
    """Opaque keyset cursor."""
    raw = f"{created_at}|{interaction_id}".encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(cursor: str) -> tuple[str, str]:
    """Parse a cursor from `encode_cursor` or raise InvalidInput."""
    try:
        padded = cursor + "=" * (-len(cursor) % 4)
        created_at, interaction_id = (
            base64.urlsafe_b64decode(padded.encode()).decode().split("|")
        )
    except ValueError, binascii.Error, UnicodeDecodeError:
        raise InvalidInput("invalid_request", "Cursor inválido.") from None
    if not INTERACTION_ID.match(interaction_id) or len(created_at) > 40:
        raise InvalidInput("invalid_request", "Cursor inválido.")
    return created_at, interaction_id


def _int(value: object) -> int:
    """SQL aggregate to int (NULL -> 0)."""
    return int(value or 0)


class AnalyticsService:
    """Compute admin insights; never exposes hashes."""

    def __init__(
        self,
        repository: AnalyticsRepository | None,
        *,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        """Receive the port and a clock."""
        self._repository = repository
        self._now = now

    def _repo(self) -> AnalyticsRepository:
        """The port or a 503."""
        if self._repository is None:
            raise StorageUnavailable(
                "storage_unavailable", "El almacenamiento no está configurado."
            )
        return self._repository

    def _start(self, days: int) -> str:
        """Window start for an allowed number of days."""
        if days not in WINDOWS:
            raise InvalidInput("invalid_request", "days debe ser 7, 30 o 90.")
        return iso_timestamp(self._now() - timedelta(days=days))

    async def summary(self, days: int, last_run: Row | None) -> Row:
        """GET /admin/analytics/summary payload."""
        start = self._start(days)
        data = await self._repo().summary(start)
        t = {key: value for key, value in data["totals"].items()}
        questions, answered = _int(t.get("questions")), _int(t.get("answered"))
        abstained, unavailable = _int(t.get("abstained")), _int(t.get("unavailable"))
        small_talk = _int(t.get("small_talk"))
        up, down = _int(data["feedback"].get("up")), _int(data["feedback"].get("down"))
        timed = _int(t.get("timed"))
        p50_offset, p95_offset = (
            percentile_offset(timed, 0.5),
            percentile_offset(timed, 0.95),
        )
        p50 = p95 = None
        if p50_offset is not None and p95_offset is not None:
            p50, p95 = await self._repo().latency_at(start, [p50_offset, p95_offset])
        with_tokens = _int(t.get("answered_with_tokens"))
        tokens = None
        if t.get("tokens_total") is not None:
            tokens = {
                "total": _int(t.get("tokens_total")),
                "per_answer_avg": round(_int(t.get("tokens_answered")) / with_tokens, 1)
                if with_tokens
                else None,
            }
        return {
            "window_days": days,
            "totals": {
                "questions": questions,
                "answered": answered,
                "abstained": abstained,
                "unavailable": unavailable,
                "small_talk": small_talk,
                "out_of_scope": _int(t.get("out_of_scope")),
                "abstention_rate": rate(abstained - small_talk, questions - small_talk),
                "unavailable_rate": rate(unavailable, questions),
                "followup_rate": rate(_int(t.get("followups")), questions),
                "opted_out": _int(t.get("opted_out")),
                "feedback_up": up,
                "feedback_down": down,
                "satisfaction_rate": rate(up, up + down),
            },
            "latency_ms": {"p50": p50, "p95": p95},
            "tokens": tokens,
            "daily": [
                {
                    "date": row["date"],
                    "questions": _int(row["questions"]),
                    "answered": _int(row["answered"]),
                    "abstained": _int(row["abstained"]),
                    "unavailable": _int(row["unavailable"]),
                }
                for row in data["daily"]
            ],
            "reasons": [
                {"reason": row["reason"], "count": _int(row["count"])}
                for row in data["reasons"]
            ],
            "top_documents": [
                {
                    "document_id": row["document_id"],
                    "title": row["title"],
                    "citations": _int(row["citations"]),
                }
                for row in data["top_documents"]
            ],
            "last_run": last_run,
        }

    async def questions(
        self, days: int, status: str, sort: str, limit: int, offset: int
    ) -> Row:
        """GET /admin/analytics/questions payload."""
        start = self._start(days)
        page, total = await self._repo().question_groups(
            start, status, sort, limit, offset
        )
        signatures = [row["signature"] for row in page]
        examples, reasons, faq = await self._repo().group_annotations(start, signatures)
        texts: dict[str, list[tuple[str, int]]] = defaultdict(list)
        fallback: dict[str, str] = {}
        for row in examples:
            if row["question"] and not row["pii_redacted"]:
                texts[row["signature"]].append((row["question"], _int(row["n"])))
            elif row["question"]:
                fallback.setdefault(row["signature"], row["question"])
        reason_counts: dict[str, Counter[str]] = defaultdict(Counter)
        for row in reasons:
            reason_counts[row["signature"]][row["reason"]] += _int(row["n"])
        faq_ids = {row["signature"]: row["faq_id"] for row in faq}
        groups = []
        for row in page:
            signature = row["signature"]
            top = reason_counts[signature].most_common(1)
            groups.append(
                {
                    "signature": signature,
                    "example": display_text(texts[signature])
                    or fallback.get(signature),
                    "count": _int(row["count"]),
                    "distinct_clients": _int(row["distinct_clients"]),
                    "answered": _int(row["answered"]),
                    "abstained": _int(row["abstained"]),
                    "top_reason": top[0][0] if top else None,
                    "last_asked_at": row["last_asked_at"],
                    "up_votes": _int(row["up_votes"]),
                    "down_votes": _int(row["down_votes"]),
                    "faq_id": faq_ids.get(signature),
                }
            )
        return {"groups": groups, "total": total}

    async def interactions(
        self,
        days: int,
        status: str,
        rating: str | None,
        q: str | None,
        limit: int,
        cursor: str | None,
    ) -> Row:
        """GET /admin/interactions payload (newest first)."""
        start = self._start(days)
        search = search_key(q)[:MAX_SEARCH] if q else None
        position = decode_cursor(cursor) if cursor else None
        found = await self._repo().interactions(
            start, status, rating, search or None, position, limit + 1
        )
        more = len(found) > limit
        items = []
        for row in found[:limit]:
            feedback = None
            if row["feedback_rating"] is not None:
                feedback = {
                    "rating": int(row["feedback_rating"]),
                    "reason": row["feedback_reason"],
                }
            items.append(
                {
                    "id": row["id"],
                    "created_at": row["created_at"],
                    "question": row["question"],
                    "retrieval_question": row["retrieval_question"],
                    "status": row["status"],
                    "reason": row["reason"],
                    "source": row["source"],
                    "is_followup": bool(row["is_followup"]),
                    "citation_count": _int(row["citation_count"]),
                    "cited_document_ids": json.loads(row["cited_document_ids"] or "[]"),
                    "latency_ms": _int(row["latency_ms"]),
                    "total_tokens": row["total_tokens"],
                    "feedback": feedback,
                }
            )
        next_cursor = None
        if more and items:
            next_cursor = encode_cursor(items[-1]["created_at"], items[-1]["id"])
        return {"items": items, "next_cursor": next_cursor}

    async def delete_interaction(self, interaction_id: str) -> None:
        """Delete one interaction (data-subject request) or 404."""
        if not await self._repo().delete_interaction(interaction_id):
            raise NotFound("not_found", "El registro no existe.")

    async def storage_ok(self) -> bool:
        """True when D1 answers (health)."""
        if self._repository is None:
            return False
        return await self._repository.ping()
