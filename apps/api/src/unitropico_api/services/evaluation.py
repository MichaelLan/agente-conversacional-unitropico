"""Evaluation dataset review: import, listing, reviews and JSONL export."""

import json
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from typing import Any, Protocol

from unitropico_api.domain.admin import InvalidInput, NotFound, StorageUnavailable
from unitropico_api.domain.evaluation import (
    DECISIONS,
    EvalImport,
    ReviewPut,
    dump_json,
    export_record,
    normalize_snapshot,
    summarize_errors,
    validate_record,
)
from unitropico_api.domain.interactions import iso_timestamp

Row = dict[str, Any]


class EvalRepository(Protocol):
    """Port to the evaluation tables (eval_documents, eval_items, eval_reviews)."""

    async def documents(self) -> list[Row]:
        """Every imported document (key, title, version_id, page_count)."""
        ...

    async def items_brief(self) -> list[Row]:
        """Every item's id, stored item JSON and whether it has a review."""
        ...

    async def items(self) -> list[Row]:
        """Every item in position order joined with its review columns."""
        ...

    async def get_item(self, item_id: str) -> Row | None:
        """One item (id, item_json) or None."""
        ...

    async def import_all(
        self,
        documents: Sequence[Mapping[str, Any]],
        items: Sequence[Mapping[str, Any]],
        now: str,
        *,
        reset_review_ids: Sequence[str] = (),
        remove_item_ids: Sequence[str] = (),
    ) -> None:
        """Replace the item set atomically (chat_json None keeps the old chat).

        Deletes the reviews of reset_review_ids, then the removed items and
        their reviews, then upserts documents and items.
        """
        ...

    async def upsert_review(self, values: Mapping[str, Any]) -> Row:
        """Insert or replace one review and return the stored row."""
        ...

    async def delete_review(self, item_id: str) -> bool:
        """Delete one review; False when there was none."""
        ...


def _not_configured() -> StorageUnavailable:
    """503 error when D1 is not wired."""
    return StorageUnavailable(
        "storage_unavailable", "El almacenamiento no está configurado."
    )


def _item_not_found() -> NotFound:
    """404 for an unknown dataset item."""
    return NotFound("eval_item_not_found", "El ítem de evaluación no existe.")


def _load(text: object) -> Any:
    """Decode a stored JSON column; None for NULL or invalid text."""
    if not isinstance(text, str):
        return None
    try:
        return json.loads(text)
    except ValueError:
        return None


def review_view(row: Mapping[str, Any], item_id: str) -> Row:
    """Review payload from stored columns."""
    return {
        "item_id": item_id,
        "decision": row["decision"],
        "edited_item": _load(row.get("edited_item_json")),
        "comment": row.get("comment"),
        "reviewed_at": row["reviewed_at"],
        "updated_at": row["updated_at"],
    }


def document_map(rows: Sequence[Mapping[str, Any]]) -> dict[str, Row]:
    """{key: {title, version_id, page_count}} from document rows."""
    return {
        row["key"]: {
            "title": row["title"],
            "version_id": row.get("version_id"),
            "page_count": row["page_count"],
        }
        for row in rows
    }


class EvalService:
    """Use cases of the admin "Evaluación" section."""

    def __init__(
        self,
        repository: EvalRepository | None,
        *,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        """Receive the storage port (None answers 503) and a clock."""
        self._repository = repository
        self._now = now

    def _repo(self) -> EvalRepository:
        """The port or a 503."""
        if self._repository is None:
            raise _not_configured()
        return self._repository

    async def _page_counts(self) -> dict[str, int]:
        """Page count per imported document key."""
        return {row["key"]: row["page_count"] for row in await self._repo().documents()}

    async def import_items(self, body: EvalImport) -> Row:
        """Replace the item set with the import (full replace).

        Items absent from the import are deleted with their reviews. An item
        whose content changed loses its review (back to pending, listed in
        reviews_reset). Reviews of unchanged items are kept.
        """
        repo = self._repo()
        page_counts = {key: doc.page_count for key, doc in body.documents.items()}
        errors: list[str] = []
        seen: set[str] = set()
        for record in body.items:
            errors.extend(validate_record(record, page_counts))
            item_id = record.get("id")
            if isinstance(item_id, str):
                if item_id in seen:
                    errors.append(f"{item_id}: id duplicado")
                seen.add(item_id)
        unknown_chat = sorted(set(body.chat or {}) - seen)
        if unknown_chat:
            errors.append(f"chat con ids que no están en items: {unknown_chat[:5]}")
        if errors:
            raise InvalidInput("invalid_dataset", summarize_errors(errors))
        existing = {row["id"]: row for row in await repo.items_brief()}
        created = updated = unchanged = chat_updated = 0
        reviews_reset: list[str] = []
        rows = []
        for position, record in enumerate(body.items):
            item_id = record["id"]
            item_json = dump_json(record)
            snapshot = normalize_snapshot((body.chat or {}).get(item_id))
            if snapshot is not None:
                chat_updated += 1
            previous = existing.get(item_id)
            if previous is None:
                created += 1
            elif _load(previous["item_json"]) == record:
                unchanged += 1
            else:
                updated += 1
                if previous.get("reviewed"):
                    reviews_reset.append(item_id)
            rows.append(
                {
                    "id": item_id,
                    "position": position,
                    "item_json": item_json,
                    "chat_json": None if snapshot is None else dump_json(snapshot),
                }
            )
        documents = [
            {"key": key, **doc.model_dump()} for key, doc in body.documents.items()
        ]
        removed = sorted(set(existing) - seen)
        await repo.import_all(
            documents,
            rows,
            iso_timestamp(self._now()),
            reset_review_ids=reviews_reset,
            remove_item_ids=removed,
        )
        return {
            "imported": len(rows),
            "created": created,
            "updated": updated,
            "unchanged": unchanged,
            "chat_updated": chat_updated,
            "documents": len(documents),
            "reviews_reset": reviews_reset,
            "removed": removed,
        }

    async def documents(self) -> Row:
        """The imported document map."""
        return {"documents": document_map(await self._repo().documents())}

    async def list_items(self) -> Row:
        """Items with chat snapshot and review, the document map and counts."""
        repo = self._repo()
        rows = await repo.items()
        items = []
        summary = {"total": len(rows), "pending": 0} | dict.fromkeys(DECISIONS, 0)
        for row in rows:
            decision = row.get("decision")
            summary[decision if decision in DECISIONS else "pending"] += 1
            items.append(
                {
                    "id": row["id"],
                    "position": row["position"],
                    "item": _load(row["item_json"]),
                    "chat": _load(row.get("chat_json")),
                    "imported_at": row["imported_at"],
                    "review": review_view(row, row["id"]) if decision else None,
                }
            )
        return {
            "items": items,
            "documents": document_map(await repo.documents()),
            "summary": summary,
        }

    async def put_review(self, item_id: str, body: ReviewPut) -> Row:
        """Record a decision; a fix carries a corrected item that must validate."""
        repo = self._repo()
        if await repo.get_item(item_id) is None:
            raise _item_not_found()
        edited_json = None
        if body.edited_item is not None:
            if body.edited_item.get("id") != item_id:
                raise InvalidInput(
                    "invalid_item", "El ítem corregido debe conservar su id."
                )
            errors = validate_record(body.edited_item, await self._page_counts())
            if errors:
                raise InvalidInput("invalid_item", summarize_errors(errors))
            edited_json = dump_json(body.edited_item)
        row = await repo.upsert_review(
            {
                "item_id": item_id,
                "decision": body.decision,
                "edited_item_json": edited_json,
                "comment": body.comment,
                "now": iso_timestamp(self._now()),
            }
        )
        return {"review": review_view(row, item_id)}

    async def delete_review(self, item_id: str) -> None:
        """Return the item to pending (idempotent for a known item)."""
        repo = self._repo()
        if await repo.get_item(item_id) is None:
            raise _item_not_found()
        await repo.delete_review(item_id)

    async def export_jsonl(self) -> str:
        """Final dataset as JSONL in file order (discarded items omitted)."""
        lines = []
        for row in await self._repo().items():
            item = _load(row["item_json"])
            if not isinstance(item, dict):
                continue
            edited = _load(row.get("edited_item_json"))
            record = export_record(
                item, row.get("decision"), edited if isinstance(edited, dict) else None
            )
            if record is not None:
                lines.append(json.dumps(record, ensure_ascii=False))
        return "".join(line + "\n" for line in lines)
