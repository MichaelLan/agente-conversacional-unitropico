import asyncio
import time
from datetime import timedelta

import pytest
from admin_fakes import AUTH, TOKEN, FakeD1, call
from usage_support import NOW, add_feedback, add_interaction, iso, repos, usage_app

from unitropico_api.core.settings import Settings
from unitropico_api.domain.faq import FaqPolicy
from unitropico_api.domain.questions import normalize, signature
from unitropico_api.services.maintenance import (
    MaintenanceService,
    cluster_signatures,
    entry_id,
)

WHEN = "¿Cuándo abren la convocatoria?"
WHEN_FOOD = "cuando abre convocatoria de alimentacion"


def ask(db, text, client="a", **kwargs):
    """Insert a typed question with the real normalization."""
    normalized = normalize(text)
    kwargs.setdefault("signature", signature(normalized))
    return add_interaction(
        db, text, normalized=normalized, client=(client * 16)[:16], **kwargs
    )


def service(db, **policy):
    """Maintenance service over FakeD1."""
    return MaintenanceService(repos(db)["faq_repo"], FaqPolicy(**policy))


def run(db, **policy):
    """One run at NOW."""
    return asyncio.run(service(db, **policy).run("cron", NOW))


def auto_entries(db):
    """Auto entries."""
    return db.sql(
        "SELECT id, signature, question, status, category, ask_count, "
        "distinct_clients, answered_rate, up_votes, down_votes, edited "
        "FROM faq_entries WHERE source = 'auto'"
    )


def test_paraphrases_become_one_approved_entry():
    """Two signatures merge (subset rule); stats are aggregated."""
    db = FakeD1()
    ask(db, WHEN, "a")
    ask(db, WHEN, "b")
    ask(db, WHEN, "b")
    ask(db, WHEN_FOOD, "c", status="abstained")
    result = run(db)
    assert result["status"] == "succeeded"
    assert (result["groups_seen"], result["candidates_new"]) == (2, 1)
    [entry] = auto_entries(db)
    key = signature(normalize(WHEN))
    assert entry["id"] == entry_id(key) and entry["signature"] == key
    assert entry["question"] == WHEN
    assert entry["status"] == "approved"
    assert entry["category"] == "convocatorias"
    assert (entry["ask_count"], entry["distinct_clients"]) == (4, 3)
    assert entry["answered_rate"] == 0.75
    assert db.sql("SELECT signature, faq_id, origin FROM faq_signature_aliases") == [
        {
            "signature": signature(normalize(WHEN_FOOD)),
            "faq_id": entry["id"],
            "origin": "cron",
        }
    ]


def test_intents_stay_apart():
    """¿dónde? and ¿cuándo? publican resultados are different entries."""
    db = FakeD1()
    for client in "abc":
        ask(db, "¿Dónde publican los resultados?", client)
        ask(db, "¿Cuándo publican los resultados?", client)
    run(db)
    assert len(auto_entries(db)) == 2


@pytest.mark.parametrize(
    ("rows", "votes", "created"),
    [
        ([("a", "answered")] * 3, (0, 0), False),  # one client
        ([("a", "answered"), ("b", "answered")], (0, 0), False),  # two asks
        ([("a", "abstained"), ("b", "abstained"), ("c", "answered")], (0, 0), False),
        ([("a", "answered"), ("b", "answered"), ("c", "answered")], (0, 3), False),
        ([("a", "answered"), ("b", "answered"), ("c", "answered")], (1, 3), True),
        ([("a", "answered"), ("b", "answered"), ("c", "abstained")], (0, 0), True),
    ],
)
def test_thresholds(rows, votes, created):
    """Count >= 3, clients >= 2, answered >= 60%, down <= up + 2."""
    db = FakeD1()
    ids = [ask(db, WHEN, client, status=status) for client, status in rows]
    up, down = votes
    for interaction in ids[:up]:
        add_feedback(db, interaction, 1)
    for interaction in ids[up : up + down]:
        add_feedback(db, interaction, -1, "incorrect")
    run(db)
    assert bool(auto_entries(db)) is created


def test_followups_clicks_metrics_and_old_rows_are_excluded():
    """Only typed, non-follow-up rows in the window count."""
    db = FakeD1()
    ask(db, WHEN, "a")
    ask(db, WHEN, "b", source="faq")
    ask(db, WHEN, "c", source="suggestion")
    ask(db, WHEN, "d", source="retry")
    ask(db, WHEN, "e", history_turns=2)
    ask(db, WHEN, "f", created_at=NOW - timedelta(days=91))
    add_interaction(db, None, log_mode="metrics", client="1" * 16)
    run(db)
    assert auto_entries(db) == []


def test_review_mode_pii_and_blocklist_make_candidates():
    """Review mode and blocked wording make candidates; PII variants are skipped."""
    db = FakeD1()
    for client in "abc":
        ask(db, WHEN, client)
    run(db, publish_mode="review")
    assert auto_entries(db)[0]["status"] == "candidate"

    db = FakeD1()
    for client in "ab":
        ask(db, WHEN, client)
    ask(
        db,
        "¿Cuándo abren la convocatoria? mi cédula [número]",
        "c",
        pii=1,
        signature=signature(normalize(WHEN)),
    )
    run(db)
    [entry] = auto_entries(db)
    assert (entry["status"], entry["question"]) == ("approved", WHEN)

    db = FakeD1()
    for client in "abc":  # Unflagged rows that still carry a placeholder or PII.
        ask(db, "¿Cuándo abren la convocatoria? soy [nombre]", client)
        ask(db, "soy ana, ¿cuándo abren la convocatoria?", client)
    run(db)
    assert auto_entries(db) == []

    db = FakeD1()
    for client in "abc":
        ask(db, "¿cuándo abren la mierda de convocatoria?", client)
    run(db)
    assert auto_entries(db)[0]["status"] == "candidate"


def test_edited_text_status_and_pin_survive_runs():
    """The job only rewrites stats (and unedited auto text)."""
    db = FakeD1()
    for client in "abc":
        ask(db, WHEN, client)
    run(db)
    [entry] = auto_entries(db)
    db.sql(
        "UPDATE faq_entries SET question = 'Texto editado', edited = 1, "
        "status = 'hidden', pinned = 1, position = 4 WHERE id = ?",
        entry["id"],
    )
    ask(db, WHEN, "d")
    result = run(db)
    assert result["candidates_new"] == 0
    [row] = db.sql(
        "SELECT question, auto_question, status, pinned, position, ask_count "
        "FROM faq_entries WHERE id = ?",
        entry["id"],
    )
    assert row == {
        "question": "Texto editado",
        "auto_question": WHEN,
        "status": "hidden",
        "pinned": 1,
        "position": 4,
        "ask_count": 4,
    }


def test_admin_alias_attributes_signature_to_entry():
    """An alias to a seed beats creating a new auto entry."""
    db = FakeD1()
    key = signature(normalize("¿Qué es Renta Joven?"))
    db.sql(
        "INSERT INTO faq_signature_aliases (signature, faq_id, origin) "
        "VALUES (?, 'seed-renta-joven-1', 'admin')",
        key,
    )
    for client in "abc":
        ask(db, "¿Qué es Renta Joven?", client)
    run(db)
    assert auto_entries(db) == []
    [seed] = db.sql(
        "SELECT ask_count, distinct_clients FROM faq_entries "
        "WHERE id = 'seed-renta-joven-1'"
    )
    assert seed == {"ask_count": 3, "distinct_clients": 3}


def test_clusters_never_join_two_entries():
    """Similar signatures fixed to different FAQ ids stay separate."""
    clusters = cluster_signatures(
        ["a b c d", "a b c d e", "a b c"], {"a b c d": "faq_1", "a b c d e": "faq_2"}
    )
    by_faq = {c.faq_id: c.members for c in clusters}
    assert set(by_faq) == {"faq_1", "faq_2"}
    assert sorted(len(m) for m in by_faq.values()) == [1, 2]


def test_stats_reset_when_not_asked_and_clicks_counted():
    """Entries without rows get zero stats; FAQ clicks match normalized text."""
    db = FakeD1()
    db.sql("UPDATE faq_entries SET ask_count = 9 WHERE id = 'seed-renta-joven-2'")
    for client in "ab":
        ask(db, "¿Cuánto paga Renta Joven?", client, source="faq")
    run(db)
    [seed] = db.sql(
        "SELECT ask_count, clicks, stats_at FROM faq_entries "
        "WHERE id = 'seed-renta-joven-2'"
    )
    assert seed == {"ask_count": 0, "clicks": 2, "stats_at": iso(NOW)}


def test_purge_retention_feedback_and_orphans():
    """Rows older than RETENTION_DAYS go with their feedback; orphans > 1 day."""
    db = FakeD1()
    old = add_interaction(db, created_at=NOW - timedelta(days=181))
    edge = add_interaction(db, created_at=NOW - timedelta(days=179))
    add_feedback(db, old, -1, "outdated")
    add_feedback(db, edge, 1)
    db.sql(
        "INSERT INTO chat_feedback (interaction_id, rating, created_at) "
        "VALUES (?, 1, ?), (?, 1, ?)",
        "f" * 32,
        iso(NOW - timedelta(days=2)),
        "e" * 32,
        iso(NOW - timedelta(hours=2)),
    )
    db.sql(
        "INSERT INTO maintenance_runs (trigger_kind, started_at, status, finished_at) "
        "VALUES ('cron', ?, 'succeeded', ?)",
        iso(NOW - timedelta(days=400)),
        iso(NOW - timedelta(days=400)),
    )
    result = run(db)
    assert result["purged_rows"] == 2  # one interaction + one orphan feedback
    assert [r["id"] for r in db.sql("SELECT id FROM chat_interactions")] == [edge]
    assert sorted(
        r["interaction_id"] for r in db.sql("SELECT * FROM chat_feedback")
    ) == sorted([edge, "e" * 32])
    assert db.sql("SELECT COUNT(*) AS n FROM maintenance_runs") == [{"n": 1}]


def test_purge_honours_configured_retention():
    """RETENTION_DAYS=30 deletes a 31-day-old row."""
    db = FakeD1()
    add_interaction(db, created_at=NOW - timedelta(days=31))
    assert run(db, retention_days=30)["purged_rows"] == 1


def test_failed_run_is_recorded():
    """A failure after the run row exists is stored with an error code."""
    db = FakeD1()
    svc = service(db)
    repo = repos(db)["faq_repo"]

    async def boom(*_args):
        """Simulate a failing query."""
        raise RuntimeError("secret detail")

    repo.groups_window = boom
    svc._repository = repo
    result = asyncio.run(svc.run("admin", NOW))
    assert (result["status"], result["error_code"]) == ("failed", "RuntimeError")
    assert result["finished_at"]


def test_concurrent_run_is_409_via_admin_endpoint():
    """A recent running row blocks; an old one does not."""
    db = FakeD1()
    app = usage_app(db, Settings(admin_token=TOKEN))
    status, _, body = call(app, "POST", "/admin/faq/recompute", headers=AUTH)
    assert status == 200 and body["trigger_kind"] == "admin"
    assert body["status"] == "succeeded"
    assert set(body) == {
        "id",
        "trigger_kind",
        "started_at",
        "finished_at",
        "status",
        "purged_rows",
        "groups_seen",
        "candidates_new",
        "entries_updated",
        "error_code",
    }
    db.sql(
        "INSERT INTO maintenance_runs (trigger_kind, started_at) VALUES ('cron', ?)",
        iso(NOW),
    )
    status, _, body = call(app, "POST", "/admin/faq/recompute", headers=AUTH)
    assert (status, body["error"]["code"]) == (409, "run_in_progress")
    db.sql(
        "UPDATE maintenance_runs SET started_at = ? WHERE status = 'running'",
        iso(NOW - timedelta(minutes=10)),
    )
    assert call(app, "POST", "/admin/faq/recompute", headers=AUTH)[0] == 200


def test_run_is_idempotent():
    """A second run over the same data creates nothing new."""
    db = FakeD1()
    for client in "abc":
        ask(db, WHEN, client)
    run(db)
    second = run(db)
    assert second["candidates_new"] == 0
    assert len(auto_entries(db)) == 1


def test_five_thousand_rows_under_two_seconds():
    """CPU budget proxy: 5 k synthetic rows, 300 groups."""
    db = FakeD1()
    topics = [f"tema{i} requisito apoyo" for i in range(400)]
    rows = []
    for n in range(5000):
        text = f"¿Cuáles son los requisitos de {topics[n % 400]}?"
        normalized = normalize(text)
        rows.append(
            (
                f"{n:032x}",
                iso(NOW - timedelta(minutes=n)),
                text,
                normalized,
                signature(normalized),
                f"{n % 50:016x}",
            )
        )
    db.conn.executemany(
        "INSERT INTO chat_interactions (id, created_at, question, question_normalized, "
        "signature, status, citation_count, latency_ms, client_hash) "
        "VALUES (?, ?, ?, ?, ?, 'answered', 1, 100, ?)",
        rows,
    )
    started = time.perf_counter()
    result = run(db)
    assert result["status"] == "succeeded" and result["groups_seen"] == 300
    assert time.perf_counter() - started < 2


def members_of(texts):
    """Clusters of raw questions as sorted lists of their texts."""
    by_sig = {}
    for text in texts:
        by_sig.setdefault(signature(normalize(text)), []).append(text)
    clusters = cluster_signatures(list(by_sig), {})
    return sorted(sorted(t for m in c.members for t in by_sig[m]) for c in clusters)


def test_distinct_intents_do_not_chain():
    """Topic-only and intent variants of Renta Joven stay apart."""
    texts = [
        "renta joven",
        "requisitos renta joven",
        "inscripción renta joven",
        "fechas renta joven",
        "monto renta joven",
    ]
    assert members_of(texts) == sorted([t] for t in texts)
    assert (
        len(members_of(["¿Cuánto es la beca?", "¿Cuánto es la beca de transporte?"]))
        == 2
    )
    assert members_of(
        ["requisitos para renta joven", "qué requisitos pide renta joven"]
    ) == [["qué requisitos pide renta joven", "requisitos para renta joven"]]


def test_complete_linkage_against_seed():
    """A chain a~b~c where a and c differ by two tokens does not merge a with c."""
    clusters = cluster_signatures(["a b c d", "a b c d e", "a b c d e f"], {})
    assert [c.members for c in clusters] == [
        ["a b c d", "a b c d e"],
        ["a b c d e f"],
    ]


def test_cron_alias_does_not_anchor_drift():
    """Only the entry's own signature (and admin aliases) anchor joins."""
    clusters = cluster_signatures(
        ["a b c d e", "a b c d e f"],
        {"a b c d e": "faq_1"},
        {"faq_1": {"a b c d"}},
    )
    assert {c.faq_id: c.members for c in clusters} == {
        "faq_1": ["a b c d e"],
        None: ["a b c d e f"],
    }


def test_approved_question_is_not_rewritten():
    """New wording reaches auto_question; only a candidate's text follows it."""
    other = "cuando abren las convocatorias"
    shown = "¿Cuando abren las convocatorias?"
    for mode, expected in (("auto", WHEN), ("review", shown)):
        db = FakeD1()
        for client in "abc":
            ask(db, WHEN, client)
        run(db, publish_mode=mode)
        for client in "def01":
            ask(db, other, client)
        run(db, publish_mode=mode)
        [row] = db.sql(
            "SELECT question, auto_question FROM faq_entries WHERE source = 'auto'"
        )
        assert row == {"question": expected, "auto_question": shown}


def test_distinct_askers_join_sessions_and_clients():
    """One session across days counts once; three sessions count three."""
    db = FakeD1()
    session = "1" * 16
    ids = [ask(db, WHEN, client) for client in "abc"]
    for interaction in ids:
        db.sql(
            "UPDATE chat_interactions SET session_hash = ? WHERE id = ?",
            session,
            interaction,
        )
    run(db)
    assert auto_entries(db) == []  # One tab on three days: one asker < 3.
    for interaction, value in zip(ids, "234", strict=True):
        db.sql(
            "UPDATE chat_interactions SET session_hash = ? WHERE id = ?",
            value * 16,
            interaction,
        )
    run(db)
    [entry] = auto_entries(db)
    assert entry["distinct_clients"] == 3


def test_default_policy_needs_three_askers():
    """FAQ_MIN_CLIENTS defaults to 3 in settings and policy."""
    assert Settings().faq_min_clients == 3
    assert FaqPolicy().min_clients == 3


def test_stale_running_row_is_failed_at_run_start():
    """A run left running over BUSY_MINUTES becomes failed/stale."""
    db = FakeD1()
    db.sql(
        "INSERT INTO maintenance_runs (trigger_kind, started_at) VALUES ('cron', ?)",
        iso(NOW - timedelta(minutes=30)),
    )
    assert run(db)["status"] == "succeeded"
    [stale] = db.sql(
        "SELECT status, error_code, finished_at FROM maintenance_runs "
        "ORDER BY id LIMIT 1"
    )
    assert stale == {"status": "failed", "error_code": "stale", "finished_at": iso(NOW)}
