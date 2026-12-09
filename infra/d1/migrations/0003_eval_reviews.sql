-- Migration number: 0003 	 RAG evaluation dataset review (admin panel "Evaluación")
--
-- Additive only: creates new tables and an index, never alters 0001/0002
-- objects, so it is safe on the production database.
-- No explicit BEGIN/COMMIT (wrangler wraps each file). Comments avoid semicolons.
--
-- Holds a copy of evaluations/rag/datasets/candidates.jsonl so the thesis
-- author can validate it item by item from the admin panel. The dataset file in
-- Git stays the source of truth: the panel exports the reviewed JSONL and the
-- author commits it. Written only by apps/api (POST /admin/eval/import and the
-- review endpoints). Contains no personal data.

-- ---------------------------------------------------------------------------
-- eval_documents: dataset document key -> D1 version and page count, as
-- imported from evaluations/rag/datasets/document_map.json. Lets the panel
-- load page text (GET /admin/versions/{id}/pages) and check page ranges.
-- ---------------------------------------------------------------------------
CREATE TABLE eval_documents (
    key         TEXT PRIMARY KEY NOT NULL CHECK (length(key) BETWEEN 1 AND 100),
    title       TEXT NOT NULL CHECK (length(title) BETWEEN 1 AND 300),
    version_id  TEXT CHECK (version_id IS NULL OR length(version_id) BETWEEN 1 AND 64),
    page_count  INTEGER NOT NULL CHECK (page_count BETWEEN 1 AND 100000),
    imported_at TEXT NOT NULL
);

-- ---------------------------------------------------------------------------
-- eval_items: one row per dataset item. item_json is the original candidate
-- record (a JSON object), chat_json the latest production chat snapshot
-- {status, reason, answer, referral, citations, captured_at, http} or NULL.
-- position keeps the file order for the export. Rows are never deleted by the
-- API: a re-import upserts and leaves reviews untouched.
-- ---------------------------------------------------------------------------
CREATE TABLE eval_items (
    id          TEXT PRIMARY KEY NOT NULL CHECK (length(id) BETWEEN 1 AND 64),
    position    INTEGER NOT NULL CHECK (position >= 0),
    item_json   TEXT NOT NULL
                CHECK (json_valid(item_json) AND json_type(item_json) = 'object'
                       AND json_extract(item_json, '$.id') = id),
    chat_json   TEXT CHECK (chat_json IS NULL
                            OR (json_valid(chat_json) AND json_type(chat_json) = 'object')),
    imported_at TEXT NOT NULL
);

CREATE INDEX eval_items_position ON eval_items (position, id);

-- ---------------------------------------------------------------------------
-- eval_reviews: the reviewer's decision on one item (at most one row).
-- correct  -> exported as validated_by_staff, validated true
-- fix      -> edited_item_json (required) exported the same way
-- discard  -> omitted from the export
-- No row   -> pending, exported unchanged.
-- reviewed_at = first decision, updated_at = last change.
-- ---------------------------------------------------------------------------
CREATE TABLE eval_reviews (
    item_id          TEXT PRIMARY KEY NOT NULL REFERENCES eval_items (id),
    decision         TEXT NOT NULL CHECK (decision IN ('correct', 'fix', 'discard')),
    edited_item_json TEXT
                     CHECK (edited_item_json IS NULL
                            OR (json_valid(edited_item_json)
                                AND json_type(edited_item_json) = 'object'
                                AND json_extract(edited_item_json, '$.id') = item_id)),
    comment          TEXT CHECK (comment IS NULL OR length(comment) BETWEEN 1 AND 2000),
    reviewed_at      TEXT NOT NULL,
    updated_at       TEXT NOT NULL,
    CHECK ((decision = 'fix') = (edited_item_json IS NOT NULL))
);
