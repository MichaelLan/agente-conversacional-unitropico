"""Public FAQ list (usage + seed fill, ETag) and admin curation."""

import hashlib
import json
import uuid
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from unitropico_api.domain.admin import Conflict, NotFound, StorageUnavailable
from unitropico_api.domain.faq import (
    CATEGORIES,
    SUGGESTION_COUNT,
    FaqCreate,
    FaqMerge,
    FaqPatch,
    FaqPolicy,
    PrivacyInfo,
)
from unitropico_api.domain.interactions import iso_timestamp

Row = dict[str, Any]


class FaqRepository(Protocol):
    """Port to FAQ storage used by the public list and the curation views."""

    async def approved_entries(self) -> list[Row]:
        """Every approved entry."""
        ...

    async def list_entries(self, status: str) -> list[Row]:
        """Entries with a status (or `all`) in admin order."""
        ...

    async def get_entry(self, faq_id: str) -> Row | None:
        """One entry or None."""
        ...

    async def aliases(self) -> list[Row]:
        """Every alias row (signature, faq_id, origin)."""
        ...

    async def insert_manual(self, values: Mapping[str, Any]) -> None:
        """Insert an approved manual entry."""
        ...

    async def update_entry(self, faq_id: str, values: Mapping[str, Any]) -> None:
        """Write the editable fields."""
        ...

    async def delete_manual(self, faq_id: str) -> bool:
        """Delete a manual entry; False when none was deleted."""
        ...

    async def merge(self, source_id: str, target_id: str, now: str) -> None:
        """Attribute the source's signatures to the target and hide the source."""
        ...


def _not_configured() -> StorageUnavailable:
    """503 error when D1 is not wired."""
    return StorageUnavailable(
        "storage_unavailable", "El almacenamiento no está configurado."
    )


def _order_key(entry: Mapping[str, Any]) -> tuple:
    """Public order: pinned, position (nulls last), ask_count desc, id."""
    position = entry.get("position")
    return (
        0 if entry.get("pinned") else 1,
        position is None,
        position or 0,
        -(entry.get("ask_count") or 0),
        entry["id"],
    )


def admin_view(entry: Mapping[str, Any], aliases: Sequence[str]) -> Row:
    """FaqEntryAdmin: every column with booleans plus its aliases."""
    view = dict(entry)
    view["edited"] = bool(view.get("edited"))
    view["pinned"] = bool(view.get("pinned"))
    view["aliases"] = sorted(aliases)
    return view


class FaqService:
    """Build the public FAQ payload and run the admin curation use cases."""

    def __init__(
        self,
        repository: FaqRepository | None,
        policy: FaqPolicy,
        privacy: PrivacyInfo,
        *,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        """Receive the port, policy values, privacy notice and a clock."""
        self._repository = repository
        self._policy = policy
        self._privacy = privacy
        self._now = now

    @property
    def publish_mode(self) -> str:
        """Configured publication mode (`auto` or `review`)."""
        return self._policy.publish_mode

    def _repo(self) -> FaqRepository:
        """The port or a 503."""
        if self._repository is None:
            raise _not_configured()
        return self._repository

    # -- public ----------------------------------------------------------------
    def select_public(self, approved: Sequence[Mapping[str, Any]]) -> list[Row]:
        """Pick and order the public entries (pure).

        Usage and manual entries come first; auto entries only while they were
        asked within the window with an acceptable answered rate. While fewer
        than `min_public` of them qualify, approved seeds are appended; pinned
        seeds always stay. The list is capped at `max_public`.
        """
        policy = self._policy
        start = iso_timestamp(self._now() - timedelta(days=policy.window_days))

        def fresh(entry: Mapping[str, Any]) -> bool:
            """Manual entries always; auto ones while recently and well answered."""
            if entry["source"] == "manual":
                return True
            rate = entry.get("answered_rate")
            asked = entry.get("last_asked_at")
            return (
                asked is not None
                and asked >= start
                and rate is not None
                and rate >= policy.min_answered_rate
            )

        real = [e for e in approved if e["source"] != "seed" and fresh(e)]
        seeds = [e for e in approved if e["source"] == "seed"]
        primary = sorted(real + [s for s in seeds if s.get("pinned")], key=_order_key)
        fill = []
        if len(real) < policy.min_public:
            fill = sorted((s for s in seeds if not s.get("pinned")), key=_order_key)
        return [dict(e) for e in (primary + fill)[: policy.max_public]]

    async def public(self) -> tuple[Row, str]:
        """GET /faq payload and its ETag (computed without `generated_at`)."""
        chosen = self.select_public(await self._repo().approved_entries())
        seed_count = sum(1 for e in chosen if e["source"] == "seed")
        if not chosen or seed_count == len(chosen):
            source = "seed"
        elif seed_count == 0:
            source = "usage"
        else:
            source = "mixed"
        items = {cat: [] for cat, _ in CATEGORIES}
        for entry in chosen:
            category = entry["category"] if entry["category"] in items else "otros"
            items[category].append({"id": entry["id"], "text": entry["question"]})
        privacy = self._privacy
        payload: Row = {
            "source": source,
            "categories": [
                {"id": cat, "label": label, "questions": items[cat]}
                for cat, label in CATEGORIES
                if items[cat]
            ],
            "suggestions": [
                {"id": e["id"], "text": e["question"]}
                for e in chosen[:SUGGESTION_COUNT]
            ],
            "privacy": {
                "controller": privacy.controller,
                "contact_email": privacy.contact_email,
                "policy_url": privacy.policy_url,
                "retention_days": privacy.retention_days,
            },
        }
        canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        etag = '"' + hashlib.sha256(canonical.encode()).hexdigest()[:16] + '"'
        generated = self._now().astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        return {"generated_at": generated, **payload}, etag

    # -- admin -----------------------------------------------------------------
    async def _aliases_by_entry(self) -> dict[str, list[str]]:
        """Alias signatures grouped by FAQ id."""
        grouped: dict[str, list[str]] = {}
        for alias in await self._repo().aliases():
            grouped.setdefault(alias["faq_id"], []).append(alias["signature"])
        return grouped

    async def list_entries(self, status: str) -> Row:
        """GET /admin/faq payload."""
        entries = await self._repo().list_entries(status)
        aliases = await self._aliases_by_entry()
        return {
            "entries": [admin_view(e, aliases.get(e["id"], [])) for e in entries],
            "categories": [{"id": c, "label": label} for c, label in CATEGORIES],
            "publish_mode": self._policy.publish_mode,
        }

    async def _entry(self, faq_id: str) -> Row:
        """One entry in admin form or 404."""
        entry = await self._repo().get_entry(faq_id)
        if entry is None:
            raise NotFound("not_found", "La pregunta frecuente no existe.")
        aliases = await self._aliases_by_entry()
        return admin_view(entry, aliases.get(faq_id, []))

    async def create(self, body: FaqCreate) -> Row:
        """Create an approved manual entry."""
        faq_id = "man_" + uuid.uuid4().hex[:24]
        await self._repo().insert_manual(
            {
                "id": faq_id,
                "question": body.question,
                "category": body.category,
                "pinned": int(body.pinned),
                "position": body.position,
                "now": iso_timestamp(self._now()),
            }
        )
        return await self._entry(faq_id)

    async def update(self, faq_id: str, patch: FaqPatch) -> Row:
        """Apply a partial edit; a new question marks the entry as edited."""
        current = await self._entry(faq_id)
        now = iso_timestamp(self._now())
        changed = patch.model_fields_set
        values = {
            "question": current["question"],
            "edited": int(current["edited"]),
            "category": current["category"],
            "status": current["status"],
            "pinned": int(current["pinned"]),
            "position": current["position"],
            "reviewed_at": current["reviewed_at"],
            "updated_at": now,
        }
        if "question" in changed and patch.question != current["question"]:
            values["question"], values["edited"] = patch.question, 1
        if "category" in changed:
            values["category"] = patch.category
        if "status" in changed and patch.status != current["status"]:
            values["status"], values["reviewed_at"] = patch.status, now
        if "pinned" in changed:
            values["pinned"] = int(bool(patch.pinned))
        if "position" in changed:
            values["position"] = patch.position
        await self._repo().update_entry(faq_id, values)
        return await self._entry(faq_id)

    async def delete(self, faq_id: str) -> None:
        """Delete a manual entry; auto and seed entries must be hidden instead."""
        entry = await self._entry(faq_id)
        if entry["source"] != "manual":
            raise Conflict(
                "faq_not_deletable",
                "Solo se eliminan preguntas manuales; oculte las demás.",
            )
        await self._repo().delete_manual(faq_id)

    async def merge(self, faq_id: str, body: FaqMerge) -> Row:
        """Merge an entry into another and return the target."""
        if body.into == faq_id:
            raise Conflict(
                "faq_merge_invalid", "No se puede fusionar una pregunta consigo misma."
            )
        await self._entry(faq_id)
        await self._entry(body.into)
        await self._repo().merge(faq_id, body.into, iso_timestamp(self._now()))
        return await self._entry(body.into)
