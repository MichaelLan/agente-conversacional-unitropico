-- Canonical D1 queries used by the adapters (RAG, API admin, ingestion).
-- Each block starts with "-- name: <name>" and holds exactly one statement.
-- All values are bound parameters (?N). Never interpolate user text into SQL.
-- Executed against the schema by infra/d1/tests/test_schema.py.
-- Documentation: infra/d1/queries.md.

-- name: search_chunks
-- ?1 = FTS5 expression from build_fts5_query (never raw user text)
-- ?2 = candidate limit (oversample, e.g. 50, before RRF fusion)
-- Lower bm25 = better. Only published, reviewed, not formally superseded versions.
SELECT
    c.id               AS chunk_id,
    c.version_id       AS version_id,
    v.document_id      AS document_id,
    bm25(chunks_fts)   AS score
FROM chunks_fts
JOIN chunks c ON c.seq = chunks_fts.rowid
JOIN document_versions v ON v.id = c.version_id
WHERE chunks_fts MATCH ?1
  AND v.status = 'published'
  AND v.requires_review = 0
  AND NOT EXISTS (
      SELECT 1 FROM document_versions s
      WHERE s.supersedes_version_id = v.id AND s.status = 'published'
  )
ORDER BY score, c.seq
LIMIT ?2;

-- name: search_chunks_in_force
-- Same as search_chunks plus temporal filter. ?3 = local date YYYY-MM-DD
-- computed by the caller in America/Bogota (never date('now'), which is UTC).
-- NULL bounds mean "unknown/open" and do not exclude.
SELECT
    c.id               AS chunk_id,
    c.version_id       AS version_id,
    v.document_id      AS document_id,
    bm25(chunks_fts)   AS score
FROM chunks_fts
JOIN chunks c ON c.seq = chunks_fts.rowid
JOIN document_versions v ON v.id = c.version_id
WHERE chunks_fts MATCH ?1
  AND v.status = 'published'
  AND v.requires_review = 0
  AND NOT EXISTS (
      SELECT 1 FROM document_versions s
      WHERE s.supersedes_version_id = v.id AND s.status = 'published'
  )
  AND (v.effective_from IS NULL OR v.effective_from <= ?3)
  AND (v.effective_until IS NULL OR v.effective_until >= ?3)
ORDER BY score, c.seq
LIMIT ?2;

-- name: registry_by_chunk_ids
-- ?1 = JSON array of chunk ids, e.g. '["c1","c2"]'. One bound parameter, so the
-- D1 limit of 100 bound parameters per query never applies. Keep arrays <= 100
-- ids anyway (top-k is at most 100 in Vectorize). Returns RegistryEntry and
-- citation fields. Missing ids are simply absent (treat as not admissible).
SELECT
    r.chunk_id, r.document_id, r.document_title, r.version_id, r.version_label,
    r.source_sha256, r.section, r.page_start, r.page_end, r.text, r.text_sha256,
    r.status, r.requires_review, r.formally_superseded,
    r.issued_at, r.effective_from, r.effective_until
FROM v_chunk_registry r
WHERE r.chunk_id IN (SELECT value FROM json_each(?1));

-- name: registry_by_chunk_id
-- ?1 = chunk id. Single-row variant for AsyncEvidenceCatalog.get_current.
SELECT
    r.chunk_id, r.document_id, r.document_title, r.version_id, r.version_label,
    r.source_sha256, r.section, r.page_start, r.page_end, r.text, r.text_sha256,
    r.status, r.requires_review, r.formally_superseded,
    r.issued_at, r.effective_from, r.effective_until
FROM v_chunk_registry r
WHERE r.chunk_id = ?1;

-- name: catalog_by_version_ids
-- ?1 = JSON array of version ids. Citation metadata per version.
SELECT
    v.id AS version_id, v.document_id, d.title AS document_title, v.version_label,
    v.status, v.requires_review, v.issued_at, v.effective_from, v.effective_until,
    v.supersedes_version_id, v.page_count
FROM document_versions v
JOIN documents d ON d.id = v.document_id
WHERE v.id IN (SELECT value FROM json_each(?1));

-- name: chunks_by_version
-- ?1 = version id. Ordered chunks (ingestion re-index, admin preview).
SELECT id, ordinal, text, text_sha256, section, page_start, page_end,
       token_estimate, embedding_model
FROM chunks
WHERE version_id = ?1
ORDER BY ordinal;

-- name: chunks_page_by_version
-- ?1 = version id, ?2 = limit (1..100), ?3 = offset. Admin review of the
-- extracted text, any status. chunker_version comes from the version row.
SELECT c.ordinal, c.id, c.section, c.page_start, c.page_end, c.text,
       v.chunker_version
FROM chunks c
JOIN document_versions v ON v.id = c.version_id
WHERE c.version_id = ?1
ORDER BY c.ordinal
LIMIT ?2 OFFSET ?3;

-- name: count_chunks_by_version
-- ?1 = version id. Total for the admin review pagination.
SELECT count(*) AS total FROM chunks WHERE version_id = ?1;

-- name: corrections_by_version
-- ?1 = version id. Every correction (active and logically deleted), oldest first.
-- Ties on created_at are broken by rowid (insertion order), never by the random id.
SELECT id, version_id, page_number, find_text, replace_text, reason,
       created_at, deleted_at
FROM text_corrections
WHERE version_id = ?1
ORDER BY created_at, rowid;

-- name: active_corrections_by_version
-- ?1 = version id. Corrections the ingestion chunk step applies, in this order.
-- Read in the same D1 batch as corrections_rev_by_version (one snapshot).
SELECT id, page_number, find_text, replace_text
FROM text_corrections
WHERE version_id = ?1 AND deleted_at IS NULL
ORDER BY created_at, rowid;

-- name: corrections_rev_by_version
-- ?1 = version id. Revision of the correction set (bumped by every create or
-- logical delete). The ingestion chunk step reads it with the corrections and
-- passes it back to clear_corrections_dirty.
SELECT corrections_rev FROM document_versions WHERE id = ?1;

-- name: clear_corrections_dirty
-- ?1 = version id, ?2 = corrections_rev read with the applied corrections.
-- Compare-and-set: a correction created or deleted after that read bumped the
-- revision, so the flag stays set and the version cannot be published.
UPDATE document_versions SET corrections_dirty = 0
WHERE id = ?1 AND corrections_rev = ?2 AND status = 'extracted';

-- name: insert_correction
-- ?1 id, ?2 version_id, ?3 page_number, ?4 find_text, ?5 replace_text, ?6 reason.
-- Triggers refuse published versions and pages beyond a known page_count.
-- Inserts nothing (RETURNING no row) when the version already has 100 active
-- corrections: count and insert are one statement, so concurrent requests
-- cannot exceed the cap. An active duplicate (same page and find_text) fails
-- with UNIQUE constraint failed (index text_corrections_active_unique).
INSERT INTO text_corrections (id, version_id, page_number, find_text, replace_text, reason)
SELECT ?1, ?2, ?3, ?4, ?5, ?6
WHERE (SELECT count(*) FROM text_corrections
       WHERE version_id = ?2 AND deleted_at IS NULL) < 100
RETURNING id;

-- name: soft_delete_correction
-- ?1 correction id, ?2 version id. Logical delete, only once (database clock,
-- so deleted_at >= created_at holds).
UPDATE text_corrections SET deleted_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
WHERE id = ?1 AND version_id = ?2 AND deleted_at IS NULL
RETURNING id;

-- name: overrides_by_version
-- ?1 = version id. Every page override (active and logically deleted), oldest
-- first, ties broken by rowid (insertion order).
SELECT id, version_id, page_number, text, reason, created_at, deleted_at
FROM page_overrides
WHERE version_id = ?1
ORDER BY created_at, rowid;

-- name: active_overrides_by_version
-- ?1 = version id. Overrides the ingestion chunk step applies (at most one per
-- page). Read in the same D1 batch as active_corrections_by_version and
-- corrections_rev_by_version (one snapshot).
SELECT id, page_number, text
FROM page_overrides
WHERE version_id = ?1 AND deleted_at IS NULL
ORDER BY page_number;

-- name: insert_override
-- ?1 id, ?2 version_id, ?3 page_number, ?4 text, ?5 reason.
-- Triggers refuse published versions and pages beyond a known page_count.
-- A second active override for the same page fails with UNIQUE constraint
-- failed (index page_overrides_active_unique).
INSERT INTO page_overrides (id, version_id, page_number, text, reason)
VALUES (?1, ?2, ?3, ?4, ?5)
RETURNING id;

-- name: soft_delete_override
-- ?1 override id, ?2 version id. Logical delete, only once (database clock).
UPDATE page_overrides SET deleted_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now')
WHERE id = ?1 AND version_id = ?2 AND deleted_at IS NULL
RETURNING id;

-- name: published_versions_in_force
-- ?1 = local date YYYY-MM-DD (America/Bogota). Admin view of what is in force.
SELECT v.id AS version_id, v.document_id, d.title AS document_title, v.version_label,
       v.effective_from, v.effective_until, v.published_at
FROM document_versions v
JOIN documents d ON d.id = v.document_id
WHERE v.status = 'published'
  AND NOT EXISTS (
      SELECT 1 FROM document_versions s
      WHERE s.supersedes_version_id = v.id AND s.status = 'published'
  )
  AND (v.effective_from IS NULL OR v.effective_from <= ?1)
  AND (v.effective_until IS NULL OR v.effective_until >= ?1)
ORDER BY d.title, v.effective_from;

-- name: insert_version_idempotent
-- ?1 id, ?2 document_id, ?3 version_label, ?4 source_r2_key, ?5 source_sha256,
-- ?6 source_bytes. Re-uploading the same bytes for the same document is a no-op.
-- Follow with version_by_source to obtain the existing or new id.
INSERT INTO document_versions (id, document_id, version_label, source_r2_key,
                               source_sha256, source_bytes)
VALUES (?1, ?2, ?3, ?4, ?5, ?6)
ON CONFLICT (document_id, source_sha256) DO NOTHING;

-- name: version_by_source
-- ?1 document_id, ?2 source_sha256.
SELECT id, status, source_r2_key FROM document_versions
WHERE document_id = ?1 AND source_sha256 = ?2;

-- name: log_event
-- ?1 version_id, ?2 step, ?3 status, ?4 error_code (nullable), ?5 detail (nullable, no PII).
INSERT INTO processing_events (version_id, step, status, error_code, detail)
VALUES (?1, ?2, ?3, ?4, ?5);

-- name: fts_integrity_check
-- Raises SQLITE_CORRUPT_VTAB if chunks_fts disagrees with chunks.
INSERT INTO chunks_fts (chunks_fts, rank) VALUES ('integrity-check', 1);

-- name: fts_rebuild
-- Recovery only: rebuilds chunks_fts from chunks.
INSERT INTO chunks_fts (chunks_fts) VALUES ('rebuild');


-- ---------------------------------------------------------------------------
-- Usage log (migration 0002). Written by apps/api only.
-- ---------------------------------------------------------------------------

-- name: insert_interaction
-- 22 bound params in INTERACTION_COLUMNS order. question is PII-scrubbed by the API;
-- raw IPs never stored.
INSERT INTO chat_interactions (id, created_at, log_mode, question, question_normalized,
signature, pii_redacted, retrieval_question, is_followup, history_turns, source, status,
reason, citation_count, cited_document_ids, cited_chunk_ids, latency_ms, retrieval_ms,
generation_ms, total_tokens, client_hash, session_hash) VALUES (?1, ?2, ?3, ?4, ?5, ?6,
?7, ?8, ?9, ?10, ?11, ?12, ?13, ?14, ?15, ?16, ?17, ?18, ?19, ?20, ?21, ?22);

-- name: upsert_feedback
-- ?1 interaction_id, ?2 rating (1|-1), ?3 reason (only with -1). Last write wins. No FK
-- on purpose (feedback may race the row).
INSERT INTO chat_feedback (interaction_id, rating, reason) VALUES (?1, ?2, ?3) ON
CONFLICT (interaction_id) DO UPDATE SET rating = excluded.rating, reason =
excluded.reason, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now');

-- ---------------------------------------------------------------------------
-- FAQ entries and curation.
-- ---------------------------------------------------------------------------

-- name: faq_approved
-- Every approved entry. The API applies the window, answered rate, seed fill and order.
SELECT id, source, signature, question, auto_question, edited, category, status, pinned,
position, ask_count, distinct_clients, answered_rate, up_votes, down_votes, clicks,
last_asked_at, stats_at, created_at, updated_at, reviewed_at FROM faq_entries WHERE
status = 'approved';

-- name: faq_list
-- ?1 = status or 'all'. Admin order: approved, candidate, hidden, then pinned,
-- position, ask_count.
SELECT id, source, signature, question, auto_question, edited, category, status, pinned,
position, ask_count, distinct_clients, answered_rate, up_votes, down_votes, clicks,
last_asked_at, stats_at, created_at, updated_at, reviewed_at FROM faq_entries WHERE (?1
= 'all' OR status = ?1) ORDER BY CASE status WHEN 'approved' THEN 0 WHEN 'candidate'
THEN 1 ELSE 2 END, pinned DESC, position IS NULL, position, ask_count DESC, id;

-- name: faq_by_id
-- ?1 = id.
SELECT id, source, signature, question, auto_question, edited, category, status, pinned,
position, ask_count, distinct_clients, answered_rate, up_votes, down_votes, clicks,
last_asked_at, stats_at, created_at, updated_at, reviewed_at FROM faq_entries WHERE id =
?1;

-- name: faq_aliases
-- Every alias. An alias wins over faq_entries.signature in the recompute.
SELECT signature, faq_id, origin FROM faq_signature_aliases ORDER BY faq_id, signature;

-- name: faq_insert_manual
-- ?1 id, ?2 question, ?3 category, ?4 pinned, ?5 position, ?6 now.
INSERT INTO faq_entries (id, source, question, category, status, pinned, position,
reviewed_at, created_at, updated_at) VALUES (?1, 'manual', ?2, ?3, 'approved', ?4, ?5,
?6, ?6, ?6);

-- name: faq_update
-- ?1 id, ?2 question, ?3 edited, ?4 category, ?5 status, ?6 pinned, ?7 position, ?8
-- reviewed_at, ?9 updated_at.
UPDATE faq_entries SET question = ?2, edited = ?3, category = ?4, status = ?5, pinned =
?6, position = ?7, reviewed_at = ?8, updated_at = ?9 WHERE id = ?1;

-- name: faq_delete_manual
-- Only manual entries are deletable (hide auto and seed ones).
DELETE FROM faq_entries WHERE id = ?1 AND source = 'manual' RETURNING id;

-- name: faq_merge_signature
-- Merge step 1: ?1 source id, ?2 target id. The source signature becomes an admin alias
-- of the target.
INSERT INTO faq_signature_aliases (signature, faq_id, origin) SELECT signature, ?2,
'admin' FROM faq_entries WHERE id = ?1 AND signature IS NOT NULL ON CONFLICT (signature)
DO UPDATE SET faq_id = excluded.faq_id, origin = 'admin';

-- name: faq_merge_aliases
-- Merge step 2: move the source aliases to the target.
UPDATE faq_signature_aliases SET faq_id = ?2, origin = 'admin' WHERE faq_id = ?1;

-- name: faq_hide
-- Merge step 3: ?1 source id, ?2 now.
UPDATE faq_entries SET status = 'hidden', reviewed_at = ?2, updated_at = ?2 WHERE id =
?1;

-- ---------------------------------------------------------------------------
-- FAQ recompute inputs (eligible rows: typed, not follow-up, with signature, in the window).
-- ---------------------------------------------------------------------------

-- name: faq_groups_window
-- ?1 window start, ?2 FAQ_MAX_GROUPS.
SELECT signature, COUNT(*) AS n, COUNT(DISTINCT client_hash) AS clients, SUM(status =
'answered') AS answered, MAX(created_at) AS last_at FROM chat_interactions WHERE
signature IS NOT NULL AND is_followup = 0 AND source = 'typed' AND created_at >= ?1
GROUP BY signature ORDER BY n DESC, signature LIMIT ?2;

-- name: faq_group_clients
-- ?1 window start, ?2 JSON array of signatures. Distinct (signature, session_hash,
-- client_hash) triples: the API joins rows sharing a session or a daily client hash
-- into one asker (a tab used on two days counts once).
SELECT signature, session_hash, client_hash FROM chat_interactions WHERE signature IN
(SELECT value FROM json_each(?2)) AND is_followup = 0 AND source = 'typed' AND
created_at >= ?1 AND (client_hash IS NOT NULL OR session_hash IS NOT NULL) GROUP BY
signature, session_hash, client_hash;

-- name: faq_group_examples
-- ?1 window start, ?2 JSON array of signatures. Candidate display texts.
SELECT signature, question, MAX(pii_redacted) AS pii_redacted, COUNT(*) AS n FROM
chat_interactions WHERE signature IN (SELECT value FROM json_each(?2)) AND is_followup =
0 AND source = 'typed' AND created_at >= ?1 GROUP BY signature, question;

-- name: faq_group_votes
-- ?1 window start, ?2 JSON array of signatures.
SELECT i.signature, SUM(f.rating = 1) AS up, SUM(f.rating = -1) AS down FROM
chat_interactions i JOIN chat_feedback f ON f.interaction_id = i.id WHERE i.signature IN
(SELECT value FROM json_each(?2)) AND i.is_followup = 0 AND i.source = 'typed' AND
i.created_at >= ?1 GROUP BY i.signature;

-- name: faq_clicks
-- ?1 window start. Matched to normalize(entry.question) in the API.
SELECT question_normalized, COUNT(*) AS n FROM chat_interactions WHERE source = 'faq'
AND question_normalized IS NOT NULL AND created_at >= ?1 GROUP BY question_normalized;

-- ---------------------------------------------------------------------------
-- FAQ recompute outputs.
-- ---------------------------------------------------------------------------

-- name: faq_update_stats
-- ?1 id, ?2..?7 stats, ?8 last_asked_at (NULL keeps), ?9 stats_at, ?10 display text
-- (NULL keeps; the API passes only scrubbed, unblocked wording). Never touches status,
-- pinned, position or an edited question; the question itself follows ?10 only for an
-- unedited auto candidate (approved/hidden entries keep the reviewed text).
UPDATE faq_entries SET ask_count = ?2, distinct_clients = ?3, answered_rate = ?4,
up_votes = ?5, down_votes = ?6, clicks = ?7, last_asked_at = COALESCE(?8,
last_asked_at), stats_at = ?9, auto_question = COALESCE(?10, auto_question), question =
CASE WHEN source = 'auto' AND edited = 0 AND status = 'candidate' AND ?10 IS NOT NULL
THEN ?10 ELSE question END WHERE id = ?1;

-- name: faq_insert_auto
-- ?1 id (faq_ + sha256(signature)[:24]), ?2 signature, ?3 question, ?4 category, ?5
-- status, ?6..?10 stats, ?11 last_asked_at, ?12 now.
INSERT INTO faq_entries (id, source, signature, question, auto_question, category,
status, ask_count, distinct_clients, answered_rate, up_votes, down_votes, clicks,
last_asked_at, stats_at, created_at, updated_at) VALUES (?1, 'auto', ?2, ?3, ?3, ?4, ?5,
?6, ?7, ?8, ?9, ?10, 0, ?11, ?12, ?12, ?12) ON CONFLICT DO NOTHING;

-- name: faq_insert_cron_alias
-- ?1 signature, ?2 faq id. Existing aliases (admin or cron) are kept.
INSERT INTO faq_signature_aliases (signature, faq_id, origin) VALUES (?1, ?2, 'cron') ON
CONFLICT (signature) DO NOTHING;

-- ---------------------------------------------------------------------------
-- Retention (RETENTION_DAYS) and maintenance runs.
-- ---------------------------------------------------------------------------

-- name: purge_feedback_chunk
-- Batch step 1. ?1 cutoff, ?2 chunk size (1000). Same ids as purge_interactions_chunk.
DELETE FROM chat_feedback WHERE interaction_id IN (SELECT id FROM chat_interactions
WHERE created_at < ?1 ORDER BY created_at, id LIMIT ?2);

-- name: purge_interactions_chunk
-- Batch step 2. Repeat while a full chunk is returned.
DELETE FROM chat_interactions WHERE id IN (SELECT id FROM chat_interactions WHERE
created_at < ?1 ORDER BY created_at, id LIMIT ?2) RETURNING id;

-- name: purge_orphan_feedback
-- ?1 = now - 1 day.
DELETE FROM chat_feedback WHERE created_at < ?1 AND interaction_id NOT IN (SELECT id
FROM chat_interactions) RETURNING interaction_id;

-- name: purge_maintenance_runs
-- ?1 = now - 365 days.
DELETE FROM maintenance_runs WHERE started_at < ?1 AND status <> 'running';

-- name: run_expire_stale
-- ?1 now, ?2 now - 5 min. Runs at the start of every run (same batch as run_start): a
-- run left 'running' (Worker killed) becomes failed/stale instead of lingering.
UPDATE maintenance_runs SET status = 'failed', error_code = 'stale', finished_at = ?1
WHERE status = 'running' AND started_at < ?2;

-- name: run_start
-- ?1 trigger_kind, ?2 now, ?3 now - 5 min. No row returned = another run is in progress
-- (409).
INSERT INTO maintenance_runs (trigger_kind, started_at) SELECT ?1, ?2 WHERE NOT EXISTS
(SELECT 1 FROM maintenance_runs WHERE status = 'running' AND started_at >= ?3) RETURNING
id;

-- name: run_finish
-- ?1 id, ?2 finished_at, ?3 status, ?4..?7 counts, ?8 error_code.
UPDATE maintenance_runs SET finished_at = ?2, status = ?3, purged_rows = ?4, groups_seen
= ?5, candidates_new = ?6, entries_updated = ?7, error_code = ?8 WHERE id = ?1;

-- name: run_by_id
-- ?1 id.
SELECT id, trigger_kind, started_at, finished_at, status, purged_rows, groups_seen,
candidates_new, entries_updated, error_code FROM maintenance_runs WHERE id = ?1;

-- name: run_last
-- Most recent run.
SELECT id, trigger_kind, started_at, finished_at, status, purged_rows, groups_seen,
candidates_new, entries_updated, error_code FROM maintenance_runs ORDER BY started_at
DESC, id DESC LIMIT 1;

-- ---------------------------------------------------------------------------
-- Admin analytics. The first parameter is the window start. Days are UTC
-- (Colombia is UTC-5).
-- ---------------------------------------------------------------------------

-- name: analytics_totals
-- Totals of the window (unavailable includes upstream_invalid).
SELECT COUNT(*) AS questions, COALESCE(SUM(status = 'answered'), 0) AS answered,
COALESCE(SUM(status = 'abstained'), 0) AS abstained, COALESCE(SUM(status IN
('unavailable', 'upstream_invalid')), 0) AS unavailable, COALESCE(SUM(status =
'abstained' AND reason = 'small_talk'), 0) AS small_talk, COALESCE(SUM(status =
'abstained' AND reason = 'out_of_scope'), 0) AS out_of_scope, COALESCE(SUM(is_followup),
0) AS followups, COALESCE(SUM(log_mode = 'metrics'), 0) AS opted_out,
COALESCE(SUM(status IN ('answered', 'abstained')), 0) AS timed, SUM(total_tokens) AS
tokens_total, SUM(CASE WHEN status = 'answered' THEN total_tokens END) AS
tokens_answered, COUNT(CASE WHEN status = 'answered' THEN total_tokens END) AS
answered_with_tokens FROM chat_interactions WHERE created_at >= ?1;

-- name: analytics_feedback
-- Ratings of interactions in the window.
SELECT COALESCE(SUM(f.rating = 1), 0) AS up, COALESCE(SUM(f.rating = -1), 0) AS down
FROM chat_feedback f JOIN chat_interactions i ON i.id = f.interaction_id WHERE
i.created_at >= ?1;

-- name: analytics_daily
-- UTC day buckets.
SELECT substr(created_at, 1, 10) AS date, COUNT(*) AS questions, SUM(status =
'answered') AS answered, SUM(status = 'abstained') AS abstained, SUM(status IN
('unavailable', 'upstream_invalid')) AS unavailable FROM chat_interactions WHERE
created_at >= ?1 GROUP BY date ORDER BY date;

-- name: analytics_reasons
-- Abstention and unavailability reasons.
SELECT reason, COUNT(*) AS count FROM chat_interactions WHERE created_at >= ?1 AND
reason IS NOT NULL GROUP BY reason ORDER BY count DESC, reason LIMIT 20;

-- name: top_documents
-- Most cited documents via json_each.
SELECT j.value AS document_id, d.title AS title, COUNT(*) AS citations FROM
chat_interactions i, json_each(i.cited_document_ids) j LEFT JOIN documents d ON d.id =
j.value WHERE i.created_at >= ?1 GROUP BY j.value ORDER BY citations DESC, j.value LIMIT
10;

-- name: latency_percentile
-- ?2 = nearest-rank offset from analytics_totals.timed. Run once per percentile.
SELECT latency_ms FROM chat_interactions WHERE created_at >= ?1 AND status IN
('answered', 'abstained') ORDER BY latency_ms LIMIT 1 OFFSET ?2;

-- name: question_groups
-- ?2 status (all|answered|abstained), ?3 sort (count|recent), ?4 limit, ?5 offset.
SELECT i.signature AS signature, COUNT(*) AS count, COUNT(DISTINCT i.client_hash) AS
distinct_clients, SUM(i.status = 'answered') AS answered, SUM(i.status = 'abstained') AS
abstained, MAX(i.created_at) AS last_asked_at, COALESCE(SUM(f.rating = 1), 0) AS
up_votes, COALESCE(SUM(f.rating = -1), 0) AS down_votes FROM chat_interactions i LEFT
JOIN chat_feedback f ON f.interaction_id = i.id WHERE i.signature IS NOT NULL AND
i.is_followup = 0 AND i.source = 'typed' AND i.created_at >= ?1 GROUP BY i.signature
HAVING ?2 = 'all' OR (?2 = 'answered' AND SUM(i.status = 'answered') > 0) OR (?2 =
'abstained' AND SUM(i.status = 'abstained') > 0) ORDER BY CASE WHEN ?3 = 'recent' THEN
MAX(i.created_at) END DESC, CASE WHEN ?2 = 'abstained' THEN SUM(i.status = 'abstained')
END DESC, COUNT(*) DESC, MAX(i.created_at) DESC, i.signature LIMIT ?4 OFFSET ?5;

-- name: question_groups_total
-- ?2 status.
SELECT COUNT(*) AS total FROM (SELECT i.signature FROM chat_interactions i LEFT JOIN
chat_feedback f ON f.interaction_id = i.id WHERE i.signature IS NOT NULL AND
i.is_followup = 0 AND i.source = 'typed' AND i.created_at >= ?1 GROUP BY i.signature
HAVING ?2 = 'all' OR (?2 = 'answered' AND SUM(i.status = 'answered') > 0) OR (?2 =
'abstained' AND SUM(i.status = 'abstained') > 0));

-- name: question_group_examples
-- ?2 JSON array of signatures.
SELECT i.signature AS signature, i.question AS question, MAX(i.pii_redacted) AS
pii_redacted, COUNT(*) AS n FROM chat_interactions i WHERE i.signature IN (SELECT value
FROM json_each(?2)) AND i.is_followup = 0 AND i.source = 'typed' AND i.created_at >= ?1
GROUP BY i.signature, i.question;

-- name: question_group_reasons
-- ?2 JSON array of signatures. small_talk excluded.
SELECT i.signature AS signature, i.reason AS reason, COUNT(*) AS n FROM
chat_interactions i WHERE i.signature IN (SELECT value FROM json_each(?2)) AND
i.is_followup = 0 AND i.source = 'typed' AND i.created_at >= ?1 AND i.reason IS NOT NULL
AND i.reason <> 'small_talk' GROUP BY i.signature, i.reason;

-- name: question_group_faq
-- ?1 JSON array of signatures. Alias first, then the entry's own signature.
SELECT s.value AS signature, COALESCE((SELECT a.faq_id FROM faq_signature_aliases a
WHERE a.signature = s.value), (SELECT e.id FROM faq_entries e WHERE e.signature =
s.value)) AS faq_id FROM json_each(?1) s;

-- name: interactions_page
-- ?2 status, ?3 rating (up|down|any|none|NULL), ?4 folded search key or NULL, ?5/?6
-- keyset cursor (created_at, id) or NULL, ?7 limit.
SELECT i.id, i.created_at, i.question, i.retrieval_question, i.status, i.reason,
i.source, i.is_followup, i.citation_count, i.cited_document_ids, i.latency_ms,
i.total_tokens, f.rating AS feedback_rating, f.reason AS feedback_reason FROM
chat_interactions i LEFT JOIN chat_feedback f ON f.interaction_id = i.id WHERE
i.created_at >= ?1 AND (?2 = 'all' OR i.status = ?2 OR (?2 = 'unavailable' AND i.status
= 'upstream_invalid')) AND (?3 IS NULL OR (?3 = 'up' AND f.rating = 1) OR (?3 = 'down'
AND f.rating = -1) OR (?3 = 'any' AND f.rating IS NOT NULL) OR (?3 = 'none' AND f.rating
IS NULL)) AND (?4 IS NULL OR instr(i.question_normalized, ?4) > 0) AND (?5 IS NULL OR
i.created_at < ?5 OR (i.created_at = ?5 AND i.id < ?6)) ORDER BY i.created_at DESC, i.id
DESC LIMIT ?7;

-- name: delete_interaction_feedback
-- Data-subject deletion, batch step 1.
DELETE FROM chat_feedback WHERE interaction_id = ?1;

-- name: delete_interaction
-- Batch step 2. No row returned = 404.
DELETE FROM chat_interactions WHERE id = ?1 RETURNING id;

-- ---------------------------------------------------------------------------
-- Public sources (web streams the PDF from R2).
-- ---------------------------------------------------------------------------

-- name: published_source
-- ?1 version id. Only published versions.
SELECT v.id AS version_id, v.source_r2_key AS r2_key, v.source_bytes AS bytes,
v.source_sha256 AS sha256, v.version_label AS version_label, d.title AS title FROM
document_versions v JOIN documents d ON d.id = v.document_id WHERE v.id = ?1 AND
v.status = 'published';

-- ---------------------------------------------------------------------------
-- RAG evaluation dataset review (0003, admin panel "Evaluación").
-- ---------------------------------------------------------------------------

-- name: eval_document_upsert
-- ?1 key, ?2 title, ?3 version_id or NULL, ?4 page_count, ?5 now.
INSERT INTO eval_documents (key, title, version_id, page_count, imported_at) VALUES
(?1, ?2, ?3, ?4, ?5) ON CONFLICT (key) DO UPDATE SET title = excluded.title,
version_id = excluded.version_id, page_count = excluded.page_count, imported_at =
excluded.imported_at;

-- name: eval_documents_all
SELECT key, title, version_id, page_count, imported_at FROM eval_documents ORDER BY key;

-- name: eval_items_brief
-- Current item JSON and whether it has a review (import diff).
SELECT i.id, i.item_json, r.item_id IS NOT NULL AS reviewed FROM eval_items i LEFT JOIN
eval_reviews r ON r.item_id = i.id;

-- name: eval_item_upsert
-- ?1 id, ?2 position, ?3 item JSON, ?4 chat JSON or NULL (NULL keeps the stored
-- snapshot), ?5 now. Never touches eval_reviews.
INSERT INTO eval_items (id, position, item_json, chat_json, imported_at) VALUES (?1, ?2,
?3, ?4, ?5) ON CONFLICT (id) DO UPDATE SET position = excluded.position, item_json =
excluded.item_json, chat_json = COALESCE(excluded.chat_json, eval_items.chat_json),
imported_at = excluded.imported_at;

-- name: eval_items_all
-- Items in file order with their review (NULL decision = pending).
SELECT i.id, i.position, i.item_json, i.chat_json, i.imported_at, r.decision,
r.edited_item_json, r.comment, r.reviewed_at, r.updated_at FROM eval_items i LEFT JOIN
eval_reviews r ON r.item_id = i.id ORDER BY i.position, i.id;

-- name: eval_item_by_id
SELECT id, item_json FROM eval_items WHERE id = ?1;

-- name: eval_review_upsert
-- ?1 item id, ?2 decision, ?3 edited item JSON or NULL, ?4 comment or NULL, ?5 now.
-- reviewed_at keeps the first decision time.
INSERT INTO eval_reviews (item_id, decision, edited_item_json, comment, reviewed_at,
updated_at) VALUES (?1, ?2, ?3, ?4, ?5, ?5) ON CONFLICT (item_id) DO UPDATE SET decision
= excluded.decision, edited_item_json = excluded.edited_item_json, comment =
excluded.comment, updated_at = excluded.updated_at RETURNING item_id, decision,
edited_item_json, comment, reviewed_at, updated_at;

-- name: eval_item_delete
-- ?1 item id. Run after eval_review_delete for the same id (FK from eval_reviews).
DELETE FROM eval_items WHERE id = ?1;

-- name: eval_review_delete
-- Back to pending. No row returned = there was no review.
DELETE FROM eval_reviews WHERE item_id = ?1 RETURNING item_id;
