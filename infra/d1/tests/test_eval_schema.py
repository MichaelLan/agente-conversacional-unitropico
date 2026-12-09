"""Migration 0003 (evaluation dataset review) on real SQLite.

Run (from repo root):
    uv run --no-project --python 3.14 python -m unittest discover -s infra/d1/tests -v
"""

import json
import sqlite3
import unittest

from test_schema import QUERIES, SchemaTestCase

NOW = "2026-12-08T12:00:00.000Z"
LATER = "2026-12-09T08:00:00.000Z"


def item(item_id: str = "in-001", **overrides) -> str:
    record = {
        "id": item_id,
        "split": "test",
        "category": "in_scope",
        "question": "¿Qué promedio necesito?",
        "expected_behavior": "answer",
        "gold": [{"document": "res-cbu-002-2025", "pages": [5]}],
        "source": "draft_from_corpus",
        "validated": False,
        "notes": "",
    } | overrides
    return json.dumps(record, ensure_ascii=False)


class EvalTestCase(SchemaTestCase):
    def upsert_item(
        self, item_id: str = "in-001", position: int = 0, chat: str | None = None, **kw
    ) -> None:
        self.db.execute(
            QUERIES["eval_item_upsert"],
            (item_id, position, item(item_id, **kw), chat, NOW),
        )

    def review(self, item_id: str, decision: str, edited: str | None = None, **kw):
        return self.db.execute(
            QUERIES["eval_review_upsert"],
            (item_id, decision, edited, kw.get("comment"), kw.get("now", NOW)),
        ).fetchone()


class EvalDocumentTests(EvalTestCase):
    def test_upsert_replaces_values(self) -> None:
        sql = QUERIES["eval_document_upsert"]
        self.db.execute(sql, ("res-cbu-002-2025", "Res. 002", "ver-1", 16, NOW))
        self.db.execute(sql, ("res-cbu-002-2025", "Res. 002 bis", None, 17, LATER))
        rows = self.db.execute(QUERIES["eval_documents_all"]).fetchall()
        self.assertEqual(
            [tuple(row) for row in rows],
            [("res-cbu-002-2025", "Res. 002 bis", None, 17, LATER)],
        )

    def test_checks(self) -> None:
        sql = QUERIES["eval_document_upsert"]
        for values in (
            ("", "t", None, 1, NOW),
            ("k", "", None, 1, NOW),
            ("k", "t", None, 0, NOW),
            ("k", "t", "", 1, NOW),
        ):
            with self.subTest(values=values), self.assertRaises(sqlite3.IntegrityError):
                self.db.execute(sql, values)


class EvalItemTests(EvalTestCase):
    def test_upsert_keeps_chat_when_not_given(self) -> None:
        chat = json.dumps({"status": "answered", "citations": []})
        self.upsert_item(chat=chat)
        self.upsert_item(position=3, question="Otra")
        row = self.db.execute(
            "SELECT position, chat_json, item_json FROM eval_items"
        ).fetchone()
        self.assertEqual(row["position"], 3)
        self.assertEqual(row["chat_json"], chat)
        self.assertEqual(json.loads(row["item_json"])["question"], "Otra")
        newer = json.dumps({"status": "abstained", "citations": []})
        self.upsert_item(chat=newer)
        stored = self.db.execute("SELECT chat_json FROM eval_items").fetchone()[0]
        self.assertEqual(stored, newer)

    def test_item_json_must_be_object_with_same_id(self) -> None:
        sql = QUERIES["eval_item_upsert"]
        for values in (
            ("in-001", 0, "[]", None, NOW),
            ("in-001", 0, "{not json", None, NOW),
            ("in-001", 0, item("in-002"), None, NOW),
            ("in-001", -1, item("in-001"), None, NOW),
            ("in-001", 0, item("in-001"), "[]", NOW),
            ("", 0, item(""), None, NOW),
        ):
            with (
                self.subTest(values=values[2][:20]),
                self.assertRaises(sqlite3.IntegrityError),
            ):
                self.db.execute(sql, values)

    def test_list_in_position_order_with_reviews(self) -> None:
        self.upsert_item("b", position=1)
        self.upsert_item("a", position=2)
        self.upsert_item("c", position=0)
        self.review("a", "discard", comment="duplicada")
        rows = self.db.execute(QUERIES["eval_items_all"]).fetchall()
        self.assertEqual([row["id"] for row in rows], ["c", "b", "a"])
        self.assertIsNone(rows[0]["decision"])
        self.assertEqual(rows[2]["decision"], "discard")
        self.assertEqual(rows[2]["comment"], "duplicada")
        brief = {
            row["id"]: row["reviewed"]
            for row in self.db.execute(QUERIES["eval_items_brief"])
        }
        self.assertEqual(brief, {"a": 1, "b": 0, "c": 0})
        found = self.db.execute(QUERIES["eval_item_by_id"], ("b",)).fetchone()
        self.assertEqual(json.loads(found["item_json"])["id"], "b")


class EvalReviewTests(EvalTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.upsert_item()

    def test_upsert_keeps_first_review_time(self) -> None:
        first = self.review("in-001", "correct")
        self.assertEqual(tuple(first)[1:], ("correct", None, None, NOW, NOW))
        edited = item("in-001", question="Corregida")
        second = self.review("in-001", "fix", edited, comment="ok", now=LATER)
        self.assertEqual(second["reviewed_at"], NOW)
        self.assertEqual(second["updated_at"], LATER)
        self.assertEqual(second["edited_item_json"], edited)
        self.assertEqual(second["comment"], "ok")

    def test_fix_iff_edited_item(self) -> None:
        with self.assertRaises(sqlite3.IntegrityError):
            self.review("in-001", "fix")
        with self.assertRaises(sqlite3.IntegrityError):
            self.review("in-001", "correct", item("in-001"))

    def test_checks(self) -> None:
        cases = (
            ("in-001", "maybe", None, {}),
            ("in-001", "fix", item("in-002"), {}),
            ("in-001", "fix", "[]", {}),
            ("in-001", "correct", None, {"comment": ""}),
            ("in-001", "correct", None, {"comment": "x" * 2001}),
            ("unknown", "correct", None, {}),  # foreign key
        )
        for item_id, decision, edited, kw in cases:
            with (
                self.subTest(decision=decision, item_id=item_id),
                self.assertRaises(sqlite3.IntegrityError),
            ):
                self.review(item_id, decision, edited, **kw)

    def test_delete_returns_row_once(self) -> None:
        self.review("in-001", "discard")
        sql = QUERIES["eval_review_delete"]
        self.assertIsNotNone(self.db.execute(sql, ("in-001",)).fetchone())
        self.assertIsNone(self.db.execute(sql, ("in-001",)).fetchone())

    def test_item_with_review_cannot_be_deleted(self) -> None:
        self.review("in-001", "correct")
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute("DELETE FROM eval_items WHERE id = 'in-001'")

    def test_reimport_never_touches_reviews(self) -> None:
        self.review("in-001", "correct", comment="bien")
        self.upsert_item(question="Cambiada")
        row = self.db.execute("SELECT decision, comment FROM eval_reviews").fetchone()
        self.assertEqual(tuple(row), ("correct", "bien"))


if __name__ == "__main__":
    unittest.main()
