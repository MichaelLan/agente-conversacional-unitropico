-- Migration number: 0002 	 chat interactions log, feedback, FAQ entries, maintenance runs
--
-- Additive only: creates new tables and indexes, never alters 0001 objects, so
-- it is safe on a production database that already holds catalog data.
-- No explicit BEGIN/COMMIT (wrangler wraps each file). Comments avoid semicolons.
--
-- Pseudonymous usage log for analytics and FAQ generation. Never stores raw IPs,
-- answers, conversation history or user agents. question is PII-scrubbed by the
-- API before insert. client_hash rotates daily (HMAC of date + client network).
-- Rows are deleted by the scheduled retention job (RETENTION_DAYS, default 180).

-- ---------------------------------------------------------------------------
-- chat_interactions: one row per /chat call that reached the service.
-- log_mode = 'metrics' (user opt-out) keeps no text at all.
-- ---------------------------------------------------------------------------
CREATE TABLE chat_interactions (
    id                  TEXT PRIMARY KEY NOT NULL
                        CHECK (length(id) = 32 AND id NOT GLOB '*[^0-9a-f]*'),
    created_at          TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    log_mode            TEXT NOT NULL DEFAULT 'full' CHECK (log_mode IN ('full', 'metrics')),
    question            TEXT CHECK (question IS NULL OR length(question) BETWEEN 1 AND 500),
    question_normalized TEXT CHECK (question_normalized IS NULL OR length(question_normalized) <= 500),
    signature           TEXT CHECK (signature IS NULL OR length(signature) BETWEEN 1 AND 300),
    pii_redacted        INTEGER NOT NULL DEFAULT 0 CHECK (pii_redacted IN (0, 1)),
    retrieval_question  TEXT CHECK (retrieval_question IS NULL OR length(retrieval_question) <= 500),
    is_followup         INTEGER NOT NULL DEFAULT 0 CHECK (is_followup IN (0, 1)),
    history_turns       INTEGER NOT NULL DEFAULT 0 CHECK (history_turns BETWEEN 0 AND 6),
    source              TEXT NOT NULL DEFAULT 'typed'
                        CHECK (source IN ('typed', 'faq', 'suggestion', 'retry')),
    status              TEXT NOT NULL
                        CHECK (status IN ('answered', 'abstained', 'unavailable', 'upstream_invalid')),
    reason              TEXT CHECK (reason IS NULL OR length(reason) BETWEEN 1 AND 64),
    citation_count      INTEGER NOT NULL DEFAULT 0 CHECK (citation_count BETWEEN 0 AND 32),
    -- JSON arrays of ids (deduplicated, at most 32), queried with json_each.
    cited_document_ids  TEXT NOT NULL DEFAULT '[]'
                        CHECK (json_valid(cited_document_ids) AND json_type(cited_document_ids) = 'array'),
    cited_chunk_ids     TEXT NOT NULL DEFAULT '[]'
                        CHECK (json_valid(cited_chunk_ids) AND json_type(cited_chunk_ids) = 'array'),
    latency_ms          INTEGER NOT NULL CHECK (latency_ms >= 0),
    retrieval_ms        INTEGER CHECK (retrieval_ms IS NULL OR retrieval_ms >= 0),
    generation_ms       INTEGER CHECK (generation_ms IS NULL OR generation_ms >= 0),
    total_tokens        INTEGER CHECK (total_tokens IS NULL OR total_tokens >= 0),
    client_hash         TEXT CHECK (client_hash IS NULL OR
                                    (length(client_hash) = 16 AND client_hash NOT GLOB '*[^0-9a-f]*')),
    session_hash        TEXT CHECK (session_hash IS NULL OR
                                    (length(session_hash) = 16 AND session_hash NOT GLOB '*[^0-9a-f]*')),
    CHECK (log_mode = 'full' OR (question IS NULL AND question_normalized IS NULL
                                 AND signature IS NULL AND retrieval_question IS NULL)),
    CHECK (log_mode = 'metrics' OR question IS NOT NULL),
    CHECK (status <> 'answered' OR (reason IS NULL AND citation_count >= 1)),
    CHECK (status <> 'abstained' OR (reason IS NOT NULL AND citation_count = 0)),
    CHECK (is_followup = (history_turns > 0))
) STRICT;

CREATE INDEX chat_interactions_time ON chat_interactions (created_at);
CREATE INDEX chat_interactions_status_time ON chat_interactions (status, created_at);
-- FAQ grouping scans only eligible rows.
CREATE INDEX chat_interactions_signature
    ON chat_interactions (signature, created_at)
    WHERE signature IS NOT NULL AND is_followup = 0;

-- ---------------------------------------------------------------------------
-- chat_feedback: one rating per interaction, last write wins. No FOREIGN KEY
-- on purpose: the interaction row is written after the response and feedback
-- may race it. Orphans older than one day are purged by the maintenance job.
-- ---------------------------------------------------------------------------
CREATE TABLE chat_feedback (
    interaction_id TEXT PRIMARY KEY NOT NULL
                   CHECK (length(interaction_id) = 32 AND interaction_id NOT GLOB '*[^0-9a-f]*'),
    rating         INTEGER NOT NULL CHECK (rating IN (-1, 1)),
    reason         TEXT CHECK (reason IS NULL OR reason IN
                   ('incorrect', 'incomplete', 'not_relevant', 'outdated', 'unclear', 'other')),
    created_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at     TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    CHECK (rating = -1 OR reason IS NULL)
) STRICT;

CREATE INDEX chat_feedback_rating_time ON chat_feedback (rating, updated_at);

-- ---------------------------------------------------------------------------
-- faq_entries: public FAQ list (seed, manual or generated from usage).
-- Stats columns are rewritten by every recompute. status, pinned, position and
-- an edited question are never changed by the job.
-- ---------------------------------------------------------------------------
CREATE TABLE faq_entries (
    id               TEXT PRIMARY KEY NOT NULL
                     CHECK (length(CAST(id AS BLOB)) BETWEEN 1 AND 64 AND trim(id) = id),
    source           TEXT NOT NULL CHECK (source IN ('auto', 'seed', 'manual')),
    -- Group key of an auto entry. NULL for seed and manual entries.
    signature        TEXT UNIQUE CHECK (signature IS NULL OR length(signature) BETWEEN 1 AND 300),
    question         TEXT NOT NULL CHECK (length(trim(question)) BETWEEN 3 AND 200),
    auto_question    TEXT CHECK (auto_question IS NULL OR length(auto_question) <= 200),
    edited           INTEGER NOT NULL DEFAULT 0 CHECK (edited IN (0, 1)),
    category         TEXT NOT NULL DEFAULT 'otros'
                     CHECK (category IN ('apoyos', 'convocatorias', 'requisitos', 'renta_joven',
                                         'bienestar', 'tramites', 'becas', 'otros')),
    status           TEXT NOT NULL DEFAULT 'candidate'
                     CHECK (status IN ('candidate', 'approved', 'hidden')),
    pinned           INTEGER NOT NULL DEFAULT 0 CHECK (pinned IN (0, 1)),
    position         INTEGER CHECK (position IS NULL OR position BETWEEN 0 AND 999),
    ask_count        INTEGER NOT NULL DEFAULT 0 CHECK (ask_count >= 0),
    distinct_clients INTEGER NOT NULL DEFAULT 0 CHECK (distinct_clients >= 0),
    answered_rate    REAL CHECK (answered_rate IS NULL OR answered_rate BETWEEN 0 AND 1),
    up_votes         INTEGER NOT NULL DEFAULT 0 CHECK (up_votes >= 0),
    down_votes       INTEGER NOT NULL DEFAULT 0 CHECK (down_votes >= 0),
    clicks           INTEGER NOT NULL DEFAULT 0 CHECK (clicks >= 0),
    last_asked_at    TEXT,
    stats_at         TEXT,
    created_at       TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    updated_at       TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    reviewed_at      TEXT,
    CHECK ((source = 'auto') = (signature IS NOT NULL))
) STRICT;

CREATE INDEX faq_entries_public ON faq_entries (status, pinned, position, ask_count);

-- Extra signatures attributed to an entry (cron merges and admin merges).
CREATE TABLE faq_signature_aliases (
    signature  TEXT PRIMARY KEY NOT NULL CHECK (length(signature) BETWEEN 1 AND 300),
    faq_id     TEXT NOT NULL REFERENCES faq_entries (id) ON DELETE CASCADE,
    origin     TEXT NOT NULL CHECK (origin IN ('cron', 'admin')),
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now'))
) STRICT;

CREATE INDEX faq_signature_aliases_faq ON faq_signature_aliases (faq_id);

-- ---------------------------------------------------------------------------
-- maintenance_runs: one row per retention purge + FAQ recompute (cron/admin).
-- ---------------------------------------------------------------------------
CREATE TABLE maintenance_runs (
    id                INTEGER PRIMARY KEY,
    trigger_kind      TEXT NOT NULL CHECK (trigger_kind IN ('cron', 'admin')),
    started_at        TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ', 'now')),
    finished_at       TEXT,
    status            TEXT NOT NULL DEFAULT 'running'
                      CHECK (status IN ('running', 'succeeded', 'failed')),
    purged_rows       INTEGER CHECK (purged_rows IS NULL OR purged_rows >= 0),
    groups_seen       INTEGER CHECK (groups_seen IS NULL OR groups_seen >= 0),
    candidates_new    INTEGER CHECK (candidates_new IS NULL OR candidates_new >= 0),
    entries_updated   INTEGER CHECK (entries_updated IS NULL OR entries_updated >= 0),
    error_code        TEXT CHECK (error_code IS NULL OR length(error_code) <= 64),
    CHECK (status <> 'failed' OR error_code IS NOT NULL)
) STRICT;

CREATE INDEX maintenance_runs_time ON maintenance_runs (started_at);

-- ---------------------------------------------------------------------------
-- Seed FAQs: questions the published corpus answers well (Bienestar
-- Universitario, apoyo de alimentacion 2026-1, Renta Joven, Politica de
-- Bienestar). Not institutionally validated. Approved so they fill the public
-- list until real usage reaches FAQ_MIN_PUBLIC entries.
-- ---------------------------------------------------------------------------
INSERT INTO faq_entries (id, source, question, category, status, position) VALUES
    ('seed-bienestar-1', 'seed', '¿Qué apoyos ofrece Bienestar Universitario?', 'bienestar', 'approved', 100),
    ('seed-requisitos-1', 'seed', '¿Cuáles son los requisitos del apoyo socioeconómico de alimentación?', 'requisitos', 'approved', 101),
    ('seed-convocatorias-1', 'seed', '¿Cuándo son las inscripciones de la convocatoria de alimentación 2026-1?', 'convocatorias', 'approved', 102),
    ('seed-renta-joven-1', 'seed', '¿Qué es Renta Joven y quién puede inscribirse?', 'renta_joven', 'approved', 103),
    ('seed-renta-joven-2', 'seed', '¿Cuánto paga Renta Joven?', 'renta_joven', 'approved', 104),
    ('seed-renta-joven-3', 'seed', '¿Cómo me inscribo en Renta Joven?', 'renta_joven', 'approved', 105),
    ('seed-bienestar-2', 'seed', '¿Qué estímulos da la Política de Bienestar por excelencia académica?', 'bienestar', 'approved', 106),
    ('seed-requisitos-2', 'seed', '¿Qué documentos necesito para postularme al apoyo de alimentación?', 'requisitos', 'approved', 107);
