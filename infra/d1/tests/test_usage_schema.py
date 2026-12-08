"""Migration 0002 (usage log, feedback, FAQ, maintenance runs) on real SQLite.

Run (from repo root):
    uv run --no-project --python 3.14 python -m unittest discover -s infra/d1/tests -v
"""

import json
import sqlite3
import unittest

from test_schema import QUERIES, SchemaTestCase

NOW = "2026-12-07T12:00:00.000Z"
WEEK_AGO = "2026-11-30T12:00:00.000Z"
LONG_AGO = "2026-01-01T00:00:00.000Z"
SEEDS = {
    "seed-bienestar-1": ("¿Qué apoyos ofrece Bienestar Universitario?", "bienestar"),
    "seed-requisitos-1": (
        "¿Cuáles son los requisitos del apoyo socioeconómico de alimentación?",
        "requisitos",
    ),
    "seed-convocatorias-1": (
        "¿Cuándo son las inscripciones de la convocatoria de alimentación 2026-1?",
        "convocatorias",
    ),
    "seed-renta-joven-1": (
        "¿Qué es Renta Joven y quién puede inscribirse?",
        "renta_joven",
    ),
    "seed-renta-joven-2": ("¿Cuánto paga Renta Joven?", "renta_joven"),
    "seed-renta-joven-3": ("¿Cómo me inscribo en Renta Joven?", "renta_joven"),
    "seed-bienestar-2": (
        "¿Qué estímulos da la Política de Bienestar por excelencia académica?",
        "bienestar",
    ),
    "seed-requisitos-2": (
        "¿Qué documentos necesito para postularme al apoyo de alimentación?",
        "requisitos",
    ),
}


def hexid(n: int) -> str:
    return f"{n:032x}"


class UsageTestCase(SchemaTestCase):
    def interaction(self, n: int = 1, **overrides) -> str:
        values = {
            "id": hexid(n),
            "created_at": NOW,
            "log_mode": "full",
            "question": "¿Qué es Renta Joven?",
            "question_normalized": "que es renta joven",
            "signature": "joven renta",
            "pii_redacted": 0,
            "retrieval_question": None,
            "is_followup": 0,
            "history_turns": 0,
            "source": "typed",
            "status": "answered",
            "reason": None,
            "citation_count": 1,
            "cited_document_ids": '["doc-1"]',
            "cited_chunk_ids": '["c1"]',
            "latency_ms": 1000,
            "retrieval_ms": None,
            "generation_ms": None,
            "total_tokens": None,
            "client_hash": "a" * 16,
            "session_hash": None,
        } | overrides
        self.db.execute(QUERIES["insert_interaction"], tuple(values.values()))
        return values["id"]

    def rejects(self, **overrides) -> None:
        with self.assertRaises(sqlite3.IntegrityError):
            self.interaction(99, **overrides)


class InteractionCheckTests(UsageTestCase):
    def test_valid_rows(self) -> None:
        self.interaction(1)
        self.interaction(
            2,
            status="abstained",
            reason="small_talk",
            citation_count=0,
            cited_document_ids="[]",
            cited_chunk_ids="[]",
        )
        self.interaction(
            3,
            log_mode="metrics",
            question=None,
            question_normalized=None,
            signature=None,
            status="unavailable",
            reason="http_503",
            citation_count=0,
        )
        self.interaction(4, is_followup=1, history_turns=6, signature=None)
        count = self.db.execute("SELECT COUNT(*) FROM chat_interactions").fetchone()[0]
        self.assertEqual(count, 4)

    def test_id_and_hash_formats(self) -> None:
        self.rejects(id="A" * 32)
        self.rejects(id="a" * 31)
        self.rejects(id="g" * 32)
        self.rejects(client_hash="A" * 16)
        self.rejects(client_hash="a" * 15)
        self.rejects(session_hash="z" * 16)

    def test_log_mode_coherence(self) -> None:
        self.rejects(log_mode="metrics")  # metrics row with text
        self.rejects(log_mode="full", question=None)
        self.rejects(log_mode="other")
        self.rejects(
            log_mode="metrics",
            question=None,
            question_normalized=None,
            signature=None,
            retrieval_question="x",
        )

    def test_status_invariants(self) -> None:
        self.rejects(citation_count=0)  # answered without citations
        self.rejects(reason="no_evidence")  # answered with a reason
        self.rejects(status="abstained", citation_count=0)  # no reason
        self.rejects(status="abstained", reason="no_evidence")  # citations
        self.rejects(status="weird", reason="x", citation_count=0)
        self.rejects(citation_count=33)
        self.rejects(reason="x" * 65, status="unavailable", citation_count=0)

    def test_followup_iff_history(self) -> None:
        self.rejects(is_followup=1, history_turns=0)
        self.rejects(is_followup=0, history_turns=2)
        self.rejects(is_followup=1, history_turns=7)

    def test_lengths_json_and_numbers(self) -> None:
        self.rejects(question="x" * 501)
        self.rejects(question="")
        self.rejects(signature="x" * 301)
        self.rejects(cited_document_ids="not json")
        self.rejects(cited_document_ids='{"a": 1}')
        self.rejects(latency_ms=-1)
        self.rejects(total_tokens=-5)
        self.rejects(source="email")


class FeedbackTests(UsageTestCase):
    def test_reason_only_with_negative_rating(self) -> None:
        upsert = QUERIES["upsert_feedback"]
        self.db.execute(upsert, (hexid(1), -1, "outdated"))
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute(upsert, (hexid(2), 1, "outdated"))
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute(upsert, (hexid(3), 0, None))
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute(upsert, (hexid(4), -1, "spam"))

    def test_upsert_last_write_wins(self) -> None:
        upsert = QUERIES["upsert_feedback"]
        self.db.execute(upsert, (hexid(1), -1, "incorrect"))
        self.db.execute(upsert, (hexid(1), 1, None))
        rows = self.db.execute("SELECT rating, reason FROM chat_feedback").fetchall()
        self.assertEqual([tuple(r) for r in rows], [(1, None)])

    def test_feedback_without_interaction_is_allowed(self) -> None:
        self.db.execute(QUERIES["upsert_feedback"], (hexid(7), 1, None))


class FaqTests(UsageTestCase):
    def test_seeds(self) -> None:
        rows = self.db.execute(
            "SELECT id, question, category, status, source FROM faq_entries"
        ).fetchall()
        self.assertEqual({r["id"]: (r["question"], r["category"]) for r in rows}, SEEDS)
        self.assertEqual(
            {(r["status"], r["source"]) for r in rows}, {("approved", "seed")}
        )
        self.assertFalse(any("transporte" in r["question"].lower() for r in rows))

    def test_source_signature_coherence(self) -> None:
        insert = "INSERT INTO faq_entries (id, source, signature, question) VALUES (?, ?, ?, ?)"
        self.db.execute(insert, ("faq_1", "auto", "joven renta", "¿Qué es?"))
        for values in (
            ("faq_2", "auto", None, "¿Qué es?"),
            ("man_1", "manual", "sig", "¿Qué es?"),
            ("faq_3", "auto", "joven renta", "¿Duplicada?"),  # UNIQUE signature
            ("faq_4", "manual", None, "ab"),
            (" faq_5", "manual", None, "¿Qué es?"),
        ):
            with self.subTest(values=values), self.assertRaises(sqlite3.IntegrityError):
                self.db.execute(insert, values)
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute(
                "UPDATE faq_entries SET category = 'transporte' WHERE id = 'faq_1'"
            )
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute("UPDATE faq_entries SET position = 1000 WHERE id = 'faq_1'")

    def test_alias_cascade(self) -> None:
        self.db.execute(
            QUERIES["faq_insert_manual"],
            ("man_1", "¿Pregunta?", "otros", 0, None, NOW),
        )
        self.db.execute(QUERIES["faq_insert_cron_alias"], ("sig a", "man_1"))
        self.db.execute(QUERIES["faq_insert_cron_alias"], ("sig a", "seed-bienestar-1"))
        alias = self.db.execute("SELECT faq_id FROM faq_signature_aliases").fetchone()
        self.assertEqual(alias[0], "man_1")  # existing alias kept
        deleted = self.db.execute(QUERIES["faq_delete_manual"], ("man_1",)).fetchall()
        self.assertEqual(len(deleted), 1)
        self.assertEqual(
            self.db.execute("SELECT COUNT(*) FROM faq_signature_aliases").fetchone()[0],
            0,
        )
        self.assertEqual(
            self.db.execute(
                QUERIES["faq_delete_manual"], ("seed-bienestar-1",)
            ).fetchall(),
            [],
        )
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute(QUERIES["faq_insert_cron_alias"], ("sig b", "missing"))

    def test_merge_and_recompute_statements(self) -> None:
        q = QUERIES
        self.db.execute(
            q["faq_insert_auto"],
            ("faq_a", "sig a", "¿A?", "apoyos", "approved", 3, 2, 1.0, 0, 0, NOW, NOW),
        )
        self.db.execute(
            q["faq_insert_auto"],
            ("faq_a", "sig a", "¿A?", "apoyos", "approved", 3, 2, 1.0, 0, 0, NOW, NOW),
        )  # idempotent
        self.db.execute(q["faq_merge_signature"], ("faq_a", "seed-bienestar-1"))
        self.db.execute(q["faq_merge_aliases"], ("faq_a", "seed-bienestar-1"))
        self.db.execute(q["faq_hide"], ("faq_a", NOW))
        alias = self.db.execute(q["faq_aliases"]).fetchall()
        self.assertEqual(
            [tuple(r) for r in alias], [("sig a", "seed-bienestar-1", "admin")]
        )
        self.db.execute(
            q["faq_update_stats"],
            ("seed-bienestar-1", 5, 3, 0.8, 1, 0, 2, NOW, NOW, "¿Texto auto?"),
        )
        row = self.db.execute(
            "SELECT question, auto_question, ask_count, clicks FROM faq_entries "
            "WHERE id = 'seed-bienestar-1'"
        ).fetchone()
        self.assertEqual(
            tuple(row),
            ("¿Qué apoyos ofrece Bienestar Universitario?", "¿Texto auto?", 5, 2),
        )
        self.db.execute(
            q["faq_update_stats"], ("faq_a", 0, 0, None, 0, 0, 0, None, NOW, "¿Nuevo?")
        )
        row = self.db.execute(
            "SELECT question, last_asked_at, status FROM faq_entries WHERE id = 'faq_a'"
        ).fetchone()
        # Approved/hidden entries keep their text; only auto_question moves.
        self.assertEqual(tuple(row), ("¿A?", NOW, "hidden"))
        self.db.execute(
            q["faq_insert_auto"],
            ("faq_c", "sig c", "¿C?", "apoyos", "candidate", 3, 3, 1.0, 0, 0, NOW, NOW),
        )
        self.db.execute(
            q["faq_update_stats"], ("faq_c", 3, 3, 1.0, 0, 0, 0, None, NOW, "¿C2?")
        )
        row = self.db.execute(
            "SELECT question, auto_question FROM faq_entries WHERE id = 'faq_c'"
        ).fetchone()
        self.assertEqual(tuple(row), ("¿C2?", "¿C2?"))

    def test_public_and_admin_lists(self) -> None:
        approved = self.db.execute(QUERIES["faq_approved"]).fetchall()
        self.assertEqual(len(approved), 8)
        listed = self.db.execute(QUERIES["faq_list"], ("all",)).fetchall()
        self.assertEqual(listed[0]["id"], "seed-bienestar-1")
        self.assertEqual(
            self.db.execute(QUERIES["faq_list"], ("hidden",)).fetchall(), []
        )


class GroupingQueryTests(UsageTestCase):
    def test_groups_examples_votes_and_clicks(self) -> None:
        q = QUERIES
        self.interaction(1)
        self.interaction(2, client_hash="b" * 16)
        self.interaction(
            3,
            status="abstained",
            reason="no_evidence",
            citation_count=0,
            cited_document_ids="[]",
            cited_chunk_ids="[]",
        )
        self.interaction(4, source="faq")
        self.interaction(5, is_followup=1, history_turns=1)
        self.interaction(6, created_at=LONG_AGO)
        self.db.execute(q["upsert_feedback"], (hexid(1), 1, None))
        groups = self.db.execute(q["faq_groups_window"], (WEEK_AGO, 300)).fetchall()
        self.assertEqual([tuple(g) for g in groups], [("joven renta", 3, 2, 2, NOW)])
        selected = json.dumps(["joven renta"])
        clients = self.db.execute(
            q["faq_group_clients"], (WEEK_AGO, selected)
        ).fetchall()
        self.assertEqual(
            sorted(tuple(c) for c in clients),
            [("joven renta", None, "a" * 16), ("joven renta", None, "b" * 16)],
        )
        examples = self.db.execute(
            q["faq_group_examples"], (WEEK_AGO, selected)
        ).fetchall()
        self.assertEqual(
            [tuple(e) for e in examples],
            [("joven renta", "¿Qué es Renta Joven?", 0, 3)],
        )
        votes = self.db.execute(q["faq_group_votes"], (WEEK_AGO, selected)).fetchall()
        self.assertEqual([tuple(v) for v in votes], [("joven renta", 1, 0)])
        clicks = self.db.execute(q["faq_clicks"], (WEEK_AGO,)).fetchall()
        self.assertEqual([tuple(c) for c in clicks], [("que es renta joven", 1)])


class AnalyticsQueryTests(UsageTestCase):
    def test_totals_daily_documents_and_percentile(self) -> None:
        q = QUERIES
        self.add_document("doc-1")
        self.interaction(
            1,
            latency_ms=100,
            total_tokens=500,
            cited_document_ids='["doc-1", "doc-2"]',
            citation_count=2,
        )
        self.interaction(
            2,
            latency_ms=300,
            status="abstained",
            reason="small_talk",
            citation_count=0,
            cited_document_ids="[]",
            cited_chunk_ids="[]",
        )
        self.interaction(
            3,
            latency_ms=900,
            status="upstream_invalid",
            reason="malformed",
            citation_count=0,
            created_at="2026-12-06T23:00:00.000Z",
            cited_document_ids="[]",
        )
        totals = self.db.execute(q["analytics_totals"], (WEEK_AGO,)).fetchone()
        self.assertEqual(
            (
                totals["questions"],
                totals["answered"],
                totals["abstained"],
                totals["unavailable"],
                totals["small_talk"],
                totals["timed"],
                totals["tokens_total"],
            ),
            (3, 1, 1, 1, 1, 2, 500),
        )
        daily = self.db.execute(q["analytics_daily"], (WEEK_AGO,)).fetchall()
        self.assertEqual([d["date"] for d in daily], ["2026-12-06", "2026-12-07"])
        top = self.db.execute(q["top_documents"], (WEEK_AGO,)).fetchall()
        self.assertEqual(
            [tuple(t) for t in top],
            [("doc-1", "Documento doc-1", 1), ("doc-2", None, 1)],
        )
        p = self.db.execute(q["latency_percentile"], (WEEK_AGO, 1)).fetchone()
        self.assertEqual(p[0], 300)
        reasons = self.db.execute(q["analytics_reasons"], (WEEK_AGO,)).fetchall()
        self.assertEqual({r["reason"] for r in reasons}, {"small_talk", "malformed"})

    def test_question_groups_interactions_and_delete(self) -> None:
        q = QUERIES
        self.interaction(1)
        self.interaction(
            2,
            client_hash="b" * 16,
            status="abstained",
            reason="no_evidence",
            citation_count=0,
            cited_document_ids="[]",
            cited_chunk_ids="[]",
        )
        self.db.execute(q["upsert_feedback"], (hexid(2), -1, "incomplete"))
        page = self.db.execute(
            q["question_groups"], (WEEK_AGO, "abstained", "count", 10, 0)
        ).fetchall()
        self.assertEqual(
            (page[0]["count"], page[0]["abstained"], page[0]["down_votes"]), (2, 1, 1)
        )
        total = self.db.execute(
            q["question_groups_total"], (WEEK_AGO, "all")
        ).fetchone()
        self.assertEqual(total[0], 1)
        selected = json.dumps(["joven renta", "nada"])
        faq = self.db.execute(q["question_group_faq"], (selected,)).fetchall()
        self.assertEqual(
            [tuple(f) for f in faq], [("joven renta", None), ("nada", None)]
        )
        items = self.db.execute(
            q["interactions_page"], (WEEK_AGO, "all", "down", "renta", None, None, 10)
        ).fetchall()
        self.assertEqual([i["id"] for i in items], [hexid(2)])
        self.db.execute(q["delete_interaction_feedback"], (hexid(2),))
        gone = self.db.execute(q["delete_interaction"], (hexid(2),)).fetchall()
        self.assertEqual(len(gone), 1)
        self.assertEqual(
            self.db.execute("SELECT COUNT(*) FROM chat_feedback").fetchone()[0], 0
        )


class RetentionTests(UsageTestCase):
    def test_purge_chunks_orphans_and_runs(self) -> None:
        q = QUERIES
        for n in range(1, 4):
            self.interaction(n, created_at=LONG_AGO)
            self.db.execute(q["upsert_feedback"], (hexid(n), 1, None))
        self.interaction(9)
        self.db.execute(q["upsert_feedback"], (hexid(50), 1, None))
        self.db.execute(
            "UPDATE chat_feedback SET created_at = ? WHERE interaction_id = ?",
            (LONG_AGO, hexid(50)),
        )
        self.db.execute(q["purge_feedback_chunk"], (WEEK_AGO, 2))
        first = self.db.execute(q["purge_interactions_chunk"], (WEEK_AGO, 2)).fetchall()
        self.db.execute(q["purge_feedback_chunk"], (WEEK_AGO, 2))
        second = self.db.execute(
            q["purge_interactions_chunk"], (WEEK_AGO, 2)
        ).fetchall()
        self.assertEqual((len(first), len(second)), (2, 1))
        orphans = self.db.execute(q["purge_orphan_feedback"], (WEEK_AGO,)).fetchall()
        self.assertEqual([tuple(o) for o in orphans], [(hexid(50),)])
        remaining = self.db.execute(
            "SELECT interaction_id FROM chat_feedback"
        ).fetchall()
        self.assertEqual(remaining, [])
        self.assertEqual(
            self.db.execute("SELECT id FROM chat_interactions").fetchall()[0][0],
            hexid(9),
        )

    def test_stale_runs_expire(self) -> None:
        q = QUERIES
        self.db.execute(q["run_start"], ("cron", LONG_AGO, LONG_AGO))
        self.db.execute(q["run_expire_stale"], (NOW, WEEK_AGO))
        row = self.db.execute(
            "SELECT status, error_code, finished_at FROM maintenance_runs"
        ).fetchone()
        self.assertEqual(tuple(row), ("failed", "stale", NOW))
        self.assertEqual(
            len(self.db.execute(q["run_start"], ("cron", NOW, WEEK_AGO)).fetchall()),
            1,
        )

    def test_runs_lifecycle(self) -> None:
        q = QUERIES
        first = self.db.execute(q["run_start"], ("cron", NOW, WEEK_AGO)).fetchall()
        self.assertEqual(len(first), 1)
        busy = self.db.execute(q["run_start"], ("admin", NOW, WEEK_AGO)).fetchall()
        self.assertEqual(busy, [])
        run_id = first[0][0]
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute(
                q["run_finish"], (run_id, NOW, "failed", None, None, None, None, None)
            )
        self.db.execute(q["run_finish"], (run_id, NOW, "succeeded", 1, 2, 3, 4, None))
        row = self.db.execute(q["run_by_id"], (run_id,)).fetchone()
        self.assertEqual((row["status"], row["entries_updated"]), ("succeeded", 4))
        self.assertEqual(self.db.execute(q["run_last"]).fetchone()["id"], run_id)
        self.db.execute(q["purge_maintenance_runs"], ("2100-01-01T00:00:00.000Z",))
        self.assertIsNone(self.db.execute(q["run_last"]).fetchone())


class SourceQueryTests(UsageTestCase):
    def test_published_source_only(self) -> None:
        self.add_document("doc-1")
        self.add_version("ver-1", "doc-1")
        self.assertIsNone(
            self.db.execute(QUERIES["published_source"], ("ver-1",)).fetchone()
        )
        self.add_chunk("c1", "texto")
        self.to_ready("ver-1")
        self.publish("ver-1")
        row = self.db.execute(QUERIES["published_source"], ("ver-1",)).fetchone()
        self.assertEqual(
            (row["r2_key"], row["title"], row["bytes"]),
            ("sources/ver-1.pdf", "Documento doc-1", 1000),
        )


if __name__ == "__main__":
    unittest.main()
