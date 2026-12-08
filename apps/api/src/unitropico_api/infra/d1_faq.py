"""D1 adapter of FAQ entries, aliases, maintenance runs and the retention purge.

Statements are the same as infra/d1/queries.sql (names in comments); a test
keeps them identical.
"""

import json
from collections.abc import Mapping, Sequence
from typing import Any

from unitropico_api.infra.d1_support import D1Access

FAQ_COLUMNS = (
    "id, source, signature, question, auto_question, edited, category, status, "
    "pinned, position, ask_count, distinct_clients, answered_rate, up_votes, "
    "down_votes, clicks, last_asked_at, stats_at, created_at, updated_at, reviewed_at"
)
RUN_COLUMNS = (
    "id, trigger_kind, started_at, finished_at, status, purged_rows, groups_seen, "
    "candidates_new, entries_updated, error_code"
)
# faq_approved
FAQ_APPROVED = f"SELECT {FAQ_COLUMNS} FROM faq_entries WHERE status = 'approved'"
# faq_list
FAQ_LIST = (
    f"SELECT {FAQ_COLUMNS} FROM faq_entries WHERE (?1 = 'all' OR status = ?1) "
    "ORDER BY CASE status WHEN 'approved' THEN 0 WHEN 'candidate' THEN 1 ELSE 2 END, "
    "pinned DESC, position IS NULL, position, ask_count DESC, id"
)
# faq_by_id
FAQ_BY_ID = f"SELECT {FAQ_COLUMNS} FROM faq_entries WHERE id = ?1"
# faq_aliases
FAQ_ALIASES = (
    "SELECT signature, faq_id, origin FROM faq_signature_aliases "
    "ORDER BY faq_id, signature"
)
# faq_insert_manual
FAQ_INSERT_MANUAL = (
    "INSERT INTO faq_entries (id, source, question, category, status, pinned, "
    "position, reviewed_at, created_at, updated_at) "
    "VALUES (?1, 'manual', ?2, ?3, 'approved', ?4, ?5, ?6, ?6, ?6)"
)
# faq_update
FAQ_UPDATE = (
    "UPDATE faq_entries SET question = ?2, edited = ?3, category = ?4, status = ?5, "
    "pinned = ?6, position = ?7, reviewed_at = ?8, updated_at = ?9 WHERE id = ?1"
)
# faq_delete_manual
FAQ_DELETE_MANUAL = (
    "DELETE FROM faq_entries WHERE id = ?1 AND source = 'manual' RETURNING id"
)
# faq_merge_signature: the source's own signature becomes an admin alias of
# the target (the alias wins over faq_entries.signature in the recompute).
FAQ_MERGE_SIGNATURE = (
    "INSERT INTO faq_signature_aliases (signature, faq_id, origin) "
    "SELECT signature, ?2, 'admin' FROM faq_entries "
    "WHERE id = ?1 AND signature IS NOT NULL "
    "ON CONFLICT (signature) DO UPDATE SET faq_id = excluded.faq_id, origin = 'admin'"
)
# faq_merge_aliases
FAQ_MERGE_ALIASES = (
    "UPDATE faq_signature_aliases SET faq_id = ?2, origin = 'admin' WHERE faq_id = ?1"
)
# faq_hide
FAQ_HIDE = (
    "UPDATE faq_entries SET status = 'hidden', reviewed_at = ?2, updated_at = ?2 "
    "WHERE id = ?1"
)
# faq_groups_window
FAQ_GROUPS_WINDOW = (
    "SELECT signature, COUNT(*) AS n, COUNT(DISTINCT client_hash) AS clients, "
    "SUM(status = 'answered') AS answered, MAX(created_at) AS last_at "
    "FROM chat_interactions WHERE signature IS NOT NULL AND is_followup = 0 "
    "AND source = 'typed' AND created_at >= ?1 "
    "GROUP BY signature ORDER BY n DESC, signature LIMIT ?2"
)
_IN_GROUPS = (
    "signature IN (SELECT value FROM json_each(?2)) AND is_followup = 0 "
    "AND source = 'typed' AND created_at >= ?1"
)
# faq_group_clients: distinct (session, daily client) pairs -> distinct askers.
FAQ_GROUP_CLIENTS = (
    "SELECT signature, session_hash, client_hash FROM chat_interactions "
    f"WHERE {_IN_GROUPS} AND (client_hash IS NOT NULL OR session_hash IS NOT NULL) "
    "GROUP BY signature, session_hash, client_hash"
)
# faq_group_examples
FAQ_GROUP_EXAMPLES = (
    "SELECT signature, question, MAX(pii_redacted) AS pii_redacted, COUNT(*) AS n "
    f"FROM chat_interactions WHERE {_IN_GROUPS} GROUP BY signature, question"
)
# faq_group_votes
FAQ_GROUP_VOTES = (
    "SELECT i.signature, SUM(f.rating = 1) AS up, SUM(f.rating = -1) AS down "
    "FROM chat_interactions i JOIN chat_feedback f ON f.interaction_id = i.id "
    "WHERE i.signature IN (SELECT value FROM json_each(?2)) AND i.is_followup = 0 "
    "AND i.source = 'typed' AND i.created_at >= ?1 GROUP BY i.signature"
)
# faq_clicks
FAQ_CLICKS = (
    "SELECT question_normalized, COUNT(*) AS n FROM chat_interactions "
    "WHERE source = 'faq' AND question_normalized IS NOT NULL AND created_at >= ?1 "
    "GROUP BY question_normalized"
)
# faq_update_stats: only an unedited auto *candidate* follows the current
# display text; approved/hidden entries keep their question (the new wording
# is kept in auto_question for the admin).
FAQ_UPDATE_STATS = (
    "UPDATE faq_entries SET ask_count = ?2, distinct_clients = ?3, "
    "answered_rate = ?4, up_votes = ?5, down_votes = ?6, clicks = ?7, "
    "last_asked_at = COALESCE(?8, last_asked_at), stats_at = ?9, "
    "auto_question = COALESCE(?10, auto_question), "
    "question = CASE WHEN source = 'auto' AND edited = 0 AND status = 'candidate' "
    "AND ?10 IS NOT NULL THEN ?10 ELSE question END WHERE id = ?1"
)
# faq_insert_auto
FAQ_INSERT_AUTO = (
    "INSERT INTO faq_entries (id, source, signature, question, auto_question, "
    "category, status, ask_count, distinct_clients, answered_rate, up_votes, "
    "down_votes, clicks, last_asked_at, stats_at, created_at, updated_at) "
    "VALUES (?1, 'auto', ?2, ?3, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, 0, ?11, ?12, "
    "?12, ?12) ON CONFLICT DO NOTHING"
)
# faq_insert_cron_alias
FAQ_INSERT_CRON_ALIAS = (
    "INSERT INTO faq_signature_aliases (signature, faq_id, origin) "
    "VALUES (?1, ?2, 'cron') ON CONFLICT (signature) DO NOTHING"
)
# purge_feedback_chunk + purge_interactions_chunk run in one batch; both pick
# the same oldest ids (deterministic order) inside the batch transaction.
_OLDEST = (
    "SELECT id FROM chat_interactions WHERE created_at < ?1 "
    "ORDER BY created_at, id LIMIT ?2"
)
PURGE_FEEDBACK_CHUNK = f"DELETE FROM chat_feedback WHERE interaction_id IN ({_OLDEST})"
PURGE_INTERACTIONS_CHUNK = (
    f"DELETE FROM chat_interactions WHERE id IN ({_OLDEST}) RETURNING id"
)
# purge_orphan_feedback
PURGE_ORPHAN_FEEDBACK = (
    "DELETE FROM chat_feedback WHERE created_at < ?1 "
    "AND interaction_id NOT IN (SELECT id FROM chat_interactions) "
    "RETURNING interaction_id"
)
# purge_maintenance_runs
PURGE_RUNS = (
    "DELETE FROM maintenance_runs WHERE started_at < ?1 AND status <> 'running'"
)
# run_expire_stale: runs left running before ?2 (now - BUSY_MINUTES) failed.
RUN_EXPIRE_STALE = (
    "UPDATE maintenance_runs SET status = 'failed', error_code = 'stale', "
    "finished_at = ?1 WHERE status = 'running' AND started_at < ?2"
)
# run_start: refuses while another run started after ?3 is still running.
RUN_START = (
    "INSERT INTO maintenance_runs (trigger_kind, started_at) SELECT ?1, ?2 "
    "WHERE NOT EXISTS (SELECT 1 FROM maintenance_runs "
    "WHERE status = 'running' AND started_at >= ?3) RETURNING id"
)
# run_finish
RUN_FINISH = (
    "UPDATE maintenance_runs SET finished_at = ?2, status = ?3, purged_rows = ?4, "
    "groups_seen = ?5, candidates_new = ?6, entries_updated = ?7, error_code = ?8 "
    "WHERE id = ?1"
)
# run_by_id
RUN_BY_ID = f"SELECT {RUN_COLUMNS} FROM maintenance_runs WHERE id = ?1"
# run_last
RUN_LAST = (
    f"SELECT {RUN_COLUMNS} FROM maintenance_runs "
    "ORDER BY started_at DESC, id DESC LIMIT 1"
)
PURGE_CHUNK = 1000
MAX_PURGE_CHUNKS = 50
STATEMENTS_PER_BATCH = 50


class D1FaqRepository:
    """FAQ curation, recompute inputs/outputs, runs and purge over D1."""

    def __init__(self, access: D1Access) -> None:
        """Receive the shared D1 access."""
        self._d1 = access

    # -- public and admin reads -------------------------------------------------
    async def approved_entries(self) -> list[dict[str, Any]]:
        """Every approved entry (the service filters and orders)."""
        return await self._d1.all(FAQ_APPROVED)

    async def list_entries(self, status: str) -> list[dict[str, Any]]:
        """Entries with `status` (or `all`) in admin order."""
        return await self._d1.all(FAQ_LIST, status)

    async def get_entry(self, faq_id: str) -> dict[str, Any] | None:
        """One entry or None."""
        return await self._d1.first(FAQ_BY_ID, faq_id)

    async def aliases(self) -> list[dict[str, Any]]:
        """Every alias (signature, faq_id, origin)."""
        return await self._d1.all(FAQ_ALIASES)

    # -- admin writes ------------------------------------------------------------
    async def insert_manual(self, values: Mapping[str, Any]) -> None:
        """Insert an approved manual entry."""
        await self._d1.batch(
            [
                self._d1.stmt(
                    FAQ_INSERT_MANUAL,
                    values["id"],
                    values["question"],
                    values["category"],
                    values["pinned"],
                    values["position"],
                    values["now"],
                )
            ]
        )

    async def update_entry(self, faq_id: str, values: Mapping[str, Any]) -> None:
        """Write the editable fields of an entry."""
        await self._d1.batch(
            [
                self._d1.stmt(
                    FAQ_UPDATE,
                    faq_id,
                    values["question"],
                    values["edited"],
                    values["category"],
                    values["status"],
                    values["pinned"],
                    values["position"],
                    values["reviewed_at"],
                    values["updated_at"],
                )
            ]
        )

    async def delete_manual(self, faq_id: str) -> bool:
        """Delete a manual entry; False when nothing was deleted."""
        [deleted] = await self._d1.batch([self._d1.stmt(FAQ_DELETE_MANUAL, faq_id)])
        return bool(deleted)

    async def merge(self, source_id: str, target_id: str, now: str) -> None:
        """Attribute the source's signatures to the target and hide the source."""
        await self._d1.batch(
            [
                self._d1.stmt(FAQ_MERGE_SIGNATURE, source_id, target_id),
                self._d1.stmt(FAQ_MERGE_ALIASES, source_id, target_id),
                self._d1.stmt(FAQ_HIDE, source_id, now),
            ]
        )

    # -- recompute ---------------------------------------------------------------
    async def groups_window(self, start: str, limit: int) -> list[dict[str, Any]]:
        """Top signatures of eligible rows in the window."""
        return await self._d1.all(FAQ_GROUPS_WINDOW, start, limit)

    async def group_details(
        self, start: str, signatures: Sequence[str]
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
        """(client pairs, example questions, votes) of the given signatures."""
        if not signatures:
            return [], [], []
        selected = json.dumps(list(signatures))
        clients, examples, votes = await self._d1.batch(
            [
                self._d1.stmt(FAQ_GROUP_CLIENTS, start, selected),
                self._d1.stmt(FAQ_GROUP_EXAMPLES, start, selected),
                self._d1.stmt(FAQ_GROUP_VOTES, start, selected),
            ]
        )
        return clients, examples, votes

    async def clicks(self, start: str) -> list[dict[str, Any]]:
        """FAQ-click counts by normalized question."""
        return await self._d1.all(FAQ_CLICKS, start)

    async def all_entries(self) -> list[dict[str, Any]]:
        """Every entry (for stats attribution)."""
        return await self._d1.all(FAQ_LIST, "all")

    async def apply_recompute(
        self,
        new_entries: Sequence[Mapping[str, Any]],
        stats: Sequence[Mapping[str, Any]],
        aliases: Sequence[tuple[str, str]],
    ) -> None:
        """Insert new auto entries, then aliases, then stats, in chunked batches."""
        statements = [
            self._d1.stmt(
                FAQ_INSERT_AUTO,
                e["id"],
                e["signature"],
                e["question"],
                e["category"],
                e["status"],
                e["ask_count"],
                e["distinct_clients"],
                e["answered_rate"],
                e["up_votes"],
                e["down_votes"],
                e["last_asked_at"],
                e["stats_at"],
            )
            for e in new_entries
        ]
        statements += [
            self._d1.stmt(FAQ_INSERT_CRON_ALIAS, signature, faq_id)
            for signature, faq_id in aliases
        ]
        statements += [
            self._d1.stmt(
                FAQ_UPDATE_STATS,
                s["id"],
                s["ask_count"],
                s["distinct_clients"],
                s["answered_rate"],
                s["up_votes"],
                s["down_votes"],
                s["clicks"],
                s["last_asked_at"],
                s["stats_at"],
                s["auto_question"],
            )
            for s in stats
        ]
        for index in range(0, len(statements), STATEMENTS_PER_BATCH):
            await self._d1.batch(statements[index : index + STATEMENTS_PER_BATCH])

    # -- retention ---------------------------------------------------------------
    async def purge_interactions(self, cutoff: str) -> int:
        """Delete interactions older than `cutoff` with their feedback."""
        purged = 0
        for _ in range(MAX_PURGE_CHUNKS):
            _, deleted = await self._d1.batch(
                [
                    self._d1.stmt(PURGE_FEEDBACK_CHUNK, cutoff, PURGE_CHUNK),
                    self._d1.stmt(PURGE_INTERACTIONS_CHUNK, cutoff, PURGE_CHUNK),
                ]
            )
            purged += len(deleted)
            if len(deleted) < PURGE_CHUNK:
                break
        return purged

    async def purge_orphan_feedback(self, cutoff: str) -> int:
        """Delete feedback older than `cutoff` whose interaction does not exist."""
        [deleted] = await self._d1.batch([self._d1.stmt(PURGE_ORPHAN_FEEDBACK, cutoff)])
        return len(deleted)

    async def purge_runs(self, cutoff: str) -> None:
        """Delete finished maintenance runs older than `cutoff`."""
        await self._d1.batch([self._d1.stmt(PURGE_RUNS, cutoff)])

    # -- runs --------------------------------------------------------------------
    async def start_run(self, trigger: str, now: str, busy_since: str) -> int | None:
        """Expire stale runs, then insert a running row (None while busy)."""
        _, created = await self._d1.batch(
            [
                self._d1.stmt(RUN_EXPIRE_STALE, now, busy_since),
                self._d1.stmt(RUN_START, trigger, now, busy_since),
            ]
        )
        return int(created[0]["id"]) if created else None

    async def finish_run(self, run_id: int, values: Mapping[str, Any]) -> None:
        """Record the outcome of a run."""
        await self._d1.batch(
            [
                self._d1.stmt(
                    RUN_FINISH,
                    run_id,
                    values["finished_at"],
                    values["status"],
                    values.get("purged_rows"),
                    values.get("groups_seen"),
                    values.get("candidates_new"),
                    values.get("entries_updated"),
                    values.get("error_code"),
                )
            ]
        )

    async def get_run(self, run_id: int) -> dict[str, Any] | None:
        """One run or None."""
        return await self._d1.first(RUN_BY_ID, run_id)

    async def last_run(self) -> dict[str, Any] | None:
        """The most recent run or None."""
        return await self._d1.first(RUN_LAST)
