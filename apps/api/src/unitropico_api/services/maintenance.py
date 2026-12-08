"""Retention purge and FAQ recompute (cron every 6 h, or admin on demand).

Grouping is lexical and deterministic: rows are grouped by signature in SQL,
the top groups are merged in Python with union-find (``similar``), and admin
or cron aliases always attribute a signature to its FAQ entry.
"""

import hashlib
from collections import defaultdict
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, Protocol

from unitropico_api.core.logger import get_logger
from unitropico_api.domain.admin import AdminError, Conflict, StorageUnavailable
from unitropico_api.domain.faq import FaqPolicy
from unitropico_api.domain.interactions import iso_timestamp
from unitropico_api.domain.questions import (
    PLACEHOLDER,
    auto_category,
    blocked,
    display_text,
    normalize,
    scrub_pii,
    similar,
)

_log = get_logger()
Row = dict[str, Any]
Trigger = Literal["cron", "admin"]
BUSY_MINUTES = 5
ORPHAN_FEEDBACK_DAYS = 1
RUN_RETENTION_DAYS = 365


class MaintenanceRepository(Protocol):
    """Port to the tables the maintenance job reads and writes."""

    async def groups_window(self, start: str, limit: int) -> list[Row]:
        """Top signatures of eligible rows."""
        ...

    async def group_details(
        self, start: str, signatures: Sequence[str]
    ) -> tuple[list[Row], list[Row], list[Row]]:
        """(client pairs, examples, votes) of the signatures."""
        ...

    async def clicks(self, start: str) -> list[Row]:
        """FAQ-click counts by normalized question."""
        ...

    async def all_entries(self) -> list[Row]:
        """Every FAQ entry."""
        ...

    async def aliases(self) -> list[Row]:
        """Every alias row."""
        ...

    async def apply_recompute(
        self,
        new_entries: Sequence[Mapping[str, Any]],
        stats: Sequence[Mapping[str, Any]],
        aliases: Sequence[tuple[str, str]],
    ) -> None:
        """Persist new entries, aliases and stats."""
        ...

    async def purge_interactions(self, cutoff: str) -> int:
        """Delete old interactions and their feedback; returns rows deleted."""
        ...

    async def purge_orphan_feedback(self, cutoff: str) -> int:
        """Delete old orphan feedback; returns rows deleted."""
        ...

    async def purge_runs(self, cutoff: str) -> None:
        """Delete old finished runs."""
        ...

    async def start_run(self, trigger: str, now: str, busy_since: str) -> int | None:
        """Insert a running row or None when busy."""
        ...

    async def finish_run(self, run_id: int, values: Mapping[str, Any]) -> None:
        """Record a run outcome."""
        ...

    async def get_run(self, run_id: int) -> Row | None:
        """One run."""
        ...

    async def last_run(self) -> Row | None:
        """Most recent run."""
        ...


@dataclass
class _Cluster:
    """Signatures merged into one FAQ group."""

    members: list[str]
    faq_id: str | None
    stats: Row = field(default_factory=dict)


def cluster_signatures(
    signatures: Sequence[str],
    fixed: Mapping[str, str],
    anchors: Mapping[str, Collection[str]] | None = None,
) -> list[_Cluster]:
    """Group signatures (given in descending row count) into clusters.

    Signatures fixed to the same FAQ id form one cluster. A free signature
    joins the first cluster it is ``similar`` to under complete linkage:
    similar to every free member and, for an entry cluster, to at least one
    anchor (the entry's own signature and admin aliases, from `anchors`; the
    fixed members when none is known). Cron aliases never anchor, so wording
    cannot drift from one run to the next by chaining. Otherwise it seeds a
    new cluster. Member order keeps the input order (most rows first).
    """
    anchors = anchors or {}
    order = {s: i for i, s in enumerate(signatures)}
    sets = {s: frozenset(s.split()) for s in signatures}
    clusters: list[_Cluster] = []
    by_faq: dict[str, _Cluster] = {}
    free: dict[int, list[frozenset[str]]] = {}
    anchor_sets: dict[int, list[frozenset[str]]] = {}
    for signature in signatures:
        faq_id = fixed.get(signature)
        if faq_id is None:
            continue
        if faq_id not in by_faq:
            by_faq[faq_id] = _Cluster(members=[], faq_id=faq_id)
            clusters.append(by_faq[faq_id])
            anchor_sets[id(by_faq[faq_id])] = [
                frozenset(a.split()) for a in anchors.get(faq_id, ()) if a
            ]
        by_faq[faq_id].members.append(signature)
    for cluster in clusters:
        if not anchor_sets[id(cluster)]:
            anchor_sets[id(cluster)] = [sets[m] for m in cluster.members]
        free[id(cluster)] = []
    for signature in signatures:
        if signature in fixed:
            continue
        tokens = sets[signature]
        home = next(
            (
                c
                for c in clusters
                if all(similar(tokens, f) for f in free[id(c)])
                and (
                    c.faq_id is None
                    or any(similar(tokens, a) for a in anchor_sets[id(c)])
                )
            ),
            None,
        )
        if home is None:
            home = _Cluster(members=[], faq_id=None)
            clusters.append(home)
            free[id(home)] = []
        home.members.append(signature)
        free[id(home)].append(tokens)
    for cluster in clusters:
        cluster.members.sort(key=order.__getitem__)
    return clusters


def distinct_askers(pairs: Iterable[tuple[str | None, str | None]]) -> int:
    """Count askers from (session_hash, client_hash) pairs.

    Rows sharing a session or a daily client hash belong to the same asker
    (connected components): one tab used on two days, or two tabs on the same
    network and day, count once. Conservative on purpose for auto mode.
    """
    parent: dict[str, str] = {}

    def find(key: str) -> str:
        parent.setdefault(key, key)
        while parent[key] != key:
            parent[key] = parent[parent[key]]
            key = parent[key]
        return key

    for session, client in pairs:
        keys = [f"s:{session}" if session else None, f"c:{client}" if client else None]
        present = [k for k in keys if k]
        if not present:
            continue
        roots = [find(k) for k in present]
        for root in roots[1:]:
            parent[root] = roots[0]
    return len({find(k) for k in parent})


def entry_id(signature: str) -> str:
    """Deterministic id of an auto entry."""
    return "faq_" + hashlib.sha256(signature.encode()).hexdigest()[:24]


class MaintenanceService:
    """Purge expired rows and refresh FAQ entries from the usage log."""

    def __init__(
        self,
        repository: MaintenanceRepository | None,
        policy: FaqPolicy,
        *,
        now: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        """Receive the port, the policy and a clock."""
        self._repository = repository
        self._policy = policy
        self._now = now

    def _repo(self) -> MaintenanceRepository:
        """The port or a 503."""
        if self._repository is None:
            raise StorageUnavailable(
                "storage_unavailable", "El almacenamiento no está configurado."
            )
        return self._repository

    async def last_run(self) -> Row | None:
        """Most recent run or None."""
        return await self._repo().last_run()

    async def run(self, trigger: Trigger, now: datetime | None = None) -> Row:
        """Purge + recompute once and return the run row.

        Runs left `running` for more than BUSY_MINUTES are first marked
        `failed` with error_code `stale` (see run_start). Raises
        Conflict(`run_in_progress`) while another run started less than
        five minutes ago is still running. Failures after the run row exists
        are recorded (`failed`, error_code) and returned, not raised.
        """
        repo = self._repo()
        moment = now or self._now()
        stamp = iso_timestamp(moment)
        busy = iso_timestamp(moment - timedelta(minutes=BUSY_MINUTES))
        run_id = await repo.start_run(trigger, stamp, busy)
        if run_id is None:
            raise Conflict(
                "run_in_progress", "Ya hay un recálculo en curso. Inténtelo más tarde."
            )
        outcome: Row
        try:
            purged = await self._purge(repo, moment)
            counts = await self._recompute(repo, moment)
            outcome = {"status": "succeeded", "purged_rows": purged, **counts}
        except Exception as error:  # Record any failure on the run row.
            code = error.code if isinstance(error, AdminError) else type(error).__name__
            _log.warning("maintenance_failed trigger=%s error=%s", trigger, code)
            outcome = {"status": "failed", "error_code": code[:64]}
        outcome["finished_at"] = iso_timestamp(self._now() if now is None else moment)
        await repo.finish_run(run_id, outcome)
        _log.info(
            "maintenance_run trigger=%s status=%s purged=%s groups=%s new=%s",
            trigger,
            outcome["status"],
            outcome.get("purged_rows"),
            outcome.get("groups_seen"),
            outcome.get("candidates_new"),
        )
        return await repo.get_run(run_id) or {"id": run_id, **outcome}

    async def _purge(self, repo: MaintenanceRepository, moment: datetime) -> int:
        """Apply retention: interactions + feedback, orphans, old runs."""
        cutoff = iso_timestamp(moment - timedelta(days=self._policy.retention_days))
        purged = await repo.purge_interactions(cutoff)
        orphans = iso_timestamp(moment - timedelta(days=ORPHAN_FEEDBACK_DAYS))
        purged += await repo.purge_orphan_feedback(orphans)
        await repo.purge_runs(
            iso_timestamp(moment - timedelta(days=RUN_RETENTION_DAYS))
        )
        return purged

    async def _recompute(
        self, repo: MaintenanceRepository, moment: datetime
    ) -> dict[str, int]:
        """Refresh stats of every entry and create entries for new groups."""
        policy = self._policy
        start = iso_timestamp(moment - timedelta(days=policy.window_days))
        stamp = iso_timestamp(moment)
        groups = await repo.groups_window(start, policy.max_groups)
        by_signature = {g["signature"]: g for g in groups}
        signatures = [g["signature"] for g in groups]
        entries = await repo.all_entries()
        fixed = {e["signature"]: e["id"] for e in entries if e["signature"]}
        alias_rows = await repo.aliases()
        known_aliases = {a["signature"] for a in alias_rows}
        fixed.update({a["signature"]: a["faq_id"] for a in alias_rows})
        anchors: dict[str, set[str]] = defaultdict(set)
        for e in entries:
            if e["signature"]:
                anchors[e["id"]].add(e["signature"])
        for a in alias_rows:
            if a.get("origin") == "admin":
                anchors[a["faq_id"]].add(a["signature"])
        clients, examples, votes = await repo.group_details(start, signatures)
        client_sets: dict[str, list[tuple[str | None, str | None]]] = defaultdict(list)
        for row in clients:
            client_sets[row["signature"]].append(
                (row.get("session_hash"), row.get("client_hash"))
            )
        example_rows: dict[str, list[Row]] = defaultdict(list)
        for row in examples:
            example_rows[row["signature"]].append(row)
        vote_rows = {row["signature"]: row for row in votes}

        stats_by_entry: dict[str, Row] = {}
        new_entries: list[Row] = []
        new_aliases: list[tuple[str, str]] = []
        for cluster in cluster_signatures(signatures, fixed, anchors):
            stats = self._cluster_stats(
                cluster.members, by_signature, client_sets, example_rows, vote_rows
            )
            if cluster.faq_id is not None:
                stats_by_entry[cluster.faq_id] = stats
                own = next(
                    (e["signature"] for e in entries if e["id"] == cluster.faq_id),
                    None,
                )
                new_aliases += [
                    (s, cluster.faq_id)
                    for s in cluster.members
                    if s != own and s not in known_aliases
                ]
                continue
            if not self._eligible(stats) or stats["display"] is None:
                continue
            key = cluster.members[0]
            faq_id = entry_id(key)
            normalized = normalize(stats["display"])
            approved = policy.publish_mode == "auto" and stats["clean"]
            new_entries.append(
                {
                    "id": faq_id,
                    "signature": key,
                    "question": stats["display"],
                    "category": auto_category(
                        f"{normalized} {' '.join(cluster.members)}"
                    ),
                    "status": "approved" if approved else "candidate",
                    "ask_count": stats["ask_count"],
                    "distinct_clients": stats["distinct_clients"],
                    "answered_rate": stats["answered_rate"],
                    "up_votes": stats["up_votes"],
                    "down_votes": stats["down_votes"],
                    "last_asked_at": stats["last_asked_at"],
                    "stats_at": stamp,
                }
            )
            new_aliases += [(s, faq_id) for s in cluster.members[1:]]

        click_counts: dict[str, int] = {}
        for row in await repo.clicks(start):
            click_counts[row["question_normalized"]] = int(row["n"])
        updates = []
        for entry in entries:
            stats = stats_by_entry.get(entry["id"])
            updates.append(
                {
                    "id": entry["id"],
                    "ask_count": stats["ask_count"] if stats else 0,
                    "distinct_clients": stats["distinct_clients"] if stats else 0,
                    "answered_rate": stats["answered_rate"] if stats else None,
                    "up_votes": stats["up_votes"] if stats else 0,
                    "down_votes": stats["down_votes"] if stats else 0,
                    "clicks": click_counts.get(normalize(entry["question"]), 0),
                    "last_asked_at": stats["last_asked_at"] if stats else None,
                    "stats_at": stamp,
                    # Only a clean wording may replace the text (and only of a
                    # candidate: see faq_update_stats).
                    "auto_question": stats["display"]
                    if stats and stats["clean"]
                    else None,
                }
            )
        await repo.apply_recompute(new_entries, updates, new_aliases)
        return {
            "groups_seen": len(groups),
            "candidates_new": len(new_entries),
            "entries_updated": len(updates),
        }

    @staticmethod
    def _cluster_stats(
        members: Sequence[str],
        groups: Mapping[str, Row],
        clients: Mapping[str, Sequence[tuple[str | None, str | None]]],
        examples: Mapping[str, list[Row]],
        votes: Mapping[str, Row],
    ) -> Row:
        """Aggregate counts, distinct clients, votes and display text."""
        ask = sum(int(groups[s]["n"]) for s in members)
        answered = sum(int(groups[s]["answered"] or 0) for s in members)
        pairs = [pair for s in members for pair in clients.get(s, ())]
        member_examples = [row for s in members for row in examples.get(s, [])]
        # Never show a redacted row or a placeholder; prefer publishable text.
        shown = [
            (row["question"], int(row["n"]))
            for row in member_examples
            if not row["pii_redacted"]
            and row["question"]
            and not PLACEHOLDER.search(row["question"])
            and not scrub_pii(row["question"])[1]
        ]
        clean_display = display_text(
            [(text, n) for text, n in shown if not blocked(text)]
        )
        return {
            "ask_count": ask,
            "distinct_clients": distinct_askers(pairs),
            "answered_rate": round(answered / ask, 4) if ask else None,
            "up_votes": sum(int(votes.get(s, {}).get("up") or 0) for s in members),
            "down_votes": sum(int(votes.get(s, {}).get("down") or 0) for s in members),
            "last_asked_at": max(groups[s]["last_at"] for s in members),
            "display": clean_display or display_text(shown),
            "clean": clean_display is not None,
        }

    def _eligible(self, stats: Mapping[str, Any]) -> bool:
        """Candidate thresholds: asks, distinct clients, answered rate, votes."""
        policy = self._policy
        rate = stats["answered_rate"]
        return (
            stats["ask_count"] >= policy.min_count
            and stats["distinct_clients"] >= policy.min_clients
            and rate is not None
            and rate >= policy.min_answered_rate
            and stats["down_votes"] <= stats["up_votes"] + 2
        )
