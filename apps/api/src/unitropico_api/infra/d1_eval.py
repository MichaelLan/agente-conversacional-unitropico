"""D1 adapter of the evaluation dataset review tables (migration 0003).

Statements are the same as infra/d1/queries.sql (names in comments); a test
keeps them identical.
"""

from collections.abc import Mapping, Sequence
from typing import Any

from unitropico_api.domain.admin import StorageUnavailable
from unitropico_api.infra.d1_support import UNAVAILABLE_MESSAGE, D1Access

# eval_document_upsert
EVAL_DOCUMENT_UPSERT = (
    "INSERT INTO eval_documents (key, title, version_id, page_count, imported_at) "
    "VALUES (?1, ?2, ?3, ?4, ?5) ON CONFLICT (key) DO UPDATE SET "
    "title = excluded.title, version_id = excluded.version_id, "
    "page_count = excluded.page_count, imported_at = excluded.imported_at"
)
# eval_documents_all
EVAL_DOCUMENTS_ALL = (
    "SELECT key, title, version_id, page_count, imported_at FROM eval_documents "
    "ORDER BY key"
)
# eval_items_brief
EVAL_ITEMS_BRIEF = (
    "SELECT i.id, i.item_json, r.item_id IS NOT NULL AS reviewed FROM eval_items i "
    "LEFT JOIN eval_reviews r ON r.item_id = i.id"
)
# eval_item_upsert
EVAL_ITEM_UPSERT = (
    "INSERT INTO eval_items (id, position, item_json, chat_json, imported_at) "
    "VALUES (?1, ?2, ?3, ?4, ?5) ON CONFLICT (id) DO UPDATE SET "
    "position = excluded.position, item_json = excluded.item_json, "
    "chat_json = COALESCE(excluded.chat_json, eval_items.chat_json), "
    "imported_at = excluded.imported_at"
)
# eval_items_all
EVAL_ITEMS_ALL = (
    "SELECT i.id, i.position, i.item_json, i.chat_json, i.imported_at, r.decision, "
    "r.edited_item_json, r.comment, r.reviewed_at, r.updated_at FROM eval_items i "
    "LEFT JOIN eval_reviews r ON r.item_id = i.id ORDER BY i.position, i.id"
)
# eval_item_by_id
EVAL_ITEM_BY_ID = "SELECT id, item_json FROM eval_items WHERE id = ?1"
# eval_review_upsert
EVAL_REVIEW_UPSERT = (
    "INSERT INTO eval_reviews (item_id, decision, edited_item_json, comment, "
    "reviewed_at, updated_at) VALUES (?1, ?2, ?3, ?4, ?5, ?5) "
    "ON CONFLICT (item_id) DO UPDATE SET decision = excluded.decision, "
    "edited_item_json = excluded.edited_item_json, comment = excluded.comment, "
    "updated_at = excluded.updated_at RETURNING item_id, decision, "
    "edited_item_json, comment, reviewed_at, updated_at"
)
# eval_item_delete
EVAL_ITEM_DELETE = "DELETE FROM eval_items WHERE id = ?1"
# eval_review_delete
EVAL_REVIEW_DELETE = "DELETE FROM eval_reviews WHERE item_id = ?1 RETURNING item_id"


class D1EvalRepository:
    """EvalRepository over the D1 binding (failures become 503)."""

    def __init__(self, access: D1Access) -> None:
        """Receive the shared D1 access helper."""
        self._d1 = access

    async def documents(self) -> list[dict[str, Any]]:
        """Every imported document."""
        return await self._d1.all(EVAL_DOCUMENTS_ALL)

    async def items_brief(self) -> list[dict[str, Any]]:
        """Every item's id, item JSON and review flag."""
        return await self._d1.all(EVAL_ITEMS_BRIEF)

    async def items(self) -> list[dict[str, Any]]:
        """Every item with its review columns, in position order."""
        return await self._d1.all(EVAL_ITEMS_ALL)

    async def get_item(self, item_id: str) -> dict[str, Any] | None:
        """One item or None."""
        return await self._d1.first(EVAL_ITEM_BY_ID, item_id)

    async def import_all(
        self,
        documents: Sequence[Mapping[str, Any]],
        items: Sequence[Mapping[str, Any]],
        now: str,
        *,
        reset_review_ids: Sequence[str] = (),
        remove_item_ids: Sequence[str] = (),
    ) -> None:
        """Replace the item set in one batch (one transaction).

        Reviews of reset_review_ids and of remove_item_ids are deleted first,
        then remove_item_ids items, then documents and items are upserted.
        """
        statements = [
            self._d1.stmt(EVAL_REVIEW_DELETE, item_id)
            for item_id in (*reset_review_ids, *remove_item_ids)
        ]
        statements += [self._d1.stmt(EVAL_ITEM_DELETE, i) for i in remove_item_ids]
        statements += [
            self._d1.stmt(
                EVAL_DOCUMENT_UPSERT,
                doc["key"],
                doc["title"],
                doc.get("version_id"),
                doc["page_count"],
                now,
            )
            for doc in documents
        ]
        statements += [
            self._d1.stmt(
                EVAL_ITEM_UPSERT,
                item["id"],
                item["position"],
                item["item_json"],
                item.get("chat_json"),
                now,
            )
            for item in items
        ]
        await self._d1.batch(statements)

    async def upsert_review(self, values: Mapping[str, Any]) -> dict[str, Any]:
        """Insert or replace one review and return the stored row."""
        row = await self._d1.first(
            EVAL_REVIEW_UPSERT,
            values["item_id"],
            values["decision"],
            values.get("edited_item_json"),
            values.get("comment"),
            values["now"],
        )
        if row is None:  # RETURNING always yields the row; defensive.
            raise StorageUnavailable("storage_unavailable", UNAVAILABLE_MESSAGE)
        return row

    async def delete_review(self, item_id: str) -> bool:
        """Delete one review; False when there was none."""
        return bool(await self._d1.all(EVAL_REVIEW_DELETE, item_id))
