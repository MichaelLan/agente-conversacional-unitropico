# infra

Definiciones de datos compartidas por los workers: esquema D1, consultas canónicas y diseño de Vectorize.
Aquí **no** hay código de runtime ni configuración de despliegue. Cada app copia lo que necesite (tipos manuales, sin paquetes compartidos, como en el resto del monorepo).

## Política

**Nada se crea en remoto sin autorización explícita del usuario.** Eso incluye bases D1, índices Vectorize, buckets R2, migraciones `--remote` y despliegues. Ningún comando de este directorio usa una cuenta de Cloudflare, salvo los marcados como remotos, que no se han ejecutado. CI no aplica migraciones remotas.

## Contenido

| Ruta | Qué es |
|---|---|
| `d1/migrations/0001_initial.sql` | Migración inicial en formato `wrangler d1 migrations` (`NNNN_nombre.sql`, sin `BEGIN`/`COMMIT`): `documents`, `document_versions`, `chunks`, `chunks_fts` (FTS5 external-content, `unicode61 remove_diacritics 2`), `processing_events` (append-only: triggers que abortan `UPDATE` y `DELETE` con `processing_events_append_only`; pasos admitidos incluyen `correct`), `text_corrections` (correcciones literales de OCR con borrado lógico), `page_overrides` (sustituciones de página completa con borrado lógico) y la vista `v_chunk_registry`. |
| `d1/migrations/0002_usage_analytics.sql` | Aditiva (solo crea tablas e índices; segura sobre la base de producción con datos): `chat_interactions` (registro seudónimo de `/chat`), `chat_feedback`, `faq_entries` (+ 8 semillas aprobadas), `faq_signature_aliases` y `maintenance_runs`. La escribe solo `apps/api`. |
| `d1/migrations/0003_eval_reviews.sql` | Aditiva: `eval_documents` (clave del dataset → `version_id`, `page_count`), `eval_items` (ítem original `item_json`, última instantánea del chat `chat_json`, `position`) y `eval_reviews` (`decision` `correct\|fix\|discard`, `edited_item_json` obligatorio ⇔ `fix`, `comment` ≤ 2000, FK a `eval_items`). Revisión del dataset RAG desde el panel admin; la escribe solo `apps/api`. Sin datos personales. |
| `d1/queries.sql` | SQL canónico de los adaptadores (búsqueda FTS, catálogo, ingesta idempotente, mantenimiento, registro de uso, FAQ, analítica y retención). |
| `d1/queries.md` | Cómo usar esas consultas, el algoritmo de escape FTS5 y los límites de D1. |
| `d1/tests/fts_query.py` | Referencia pura de `build_fts5_query` (el RAG la copia). |
| `d1/tests/test_schema.py`, `d1/tests/test_fts_query.py`, `d1/tests/test_usage_schema.py`, `d1/tests/test_eval_schema.py` | Verificación con SQLite real (unittest, stdlib); aplican todas las migraciones en orden. |
| `vectorize/README.md` | Diseño del índice, metadatos, comandos (no ejecutados) y límites. |

## Modelo de datos (resumen)

- `documents` 1─N `document_versions` 1─N `chunks`. `chunks_fts` indexa `chunks(text, section)` y lo mantienen sincronizado los triggers.
- La **vigencia no depende del orden de carga**. `effective_from`, `effective_until` (fechas `YYYY-MM-DD`) y `supersedes_version_id` son metadatos manuales del administrador. Una versión está *formalmente sustituida* solo cuando otra versión **publicada** la sustituye (`v_chunk_registry.formally_superseded`).
- La lógica de estados, la publicación (revisada, con chunks y con páginas válidas) y la inmutabilidad de los chunks publicados las aplican CHECKs y triggers. No dependen solo del código de las apps.
- `document_versions` 1─N `text_corrections`: correcciones literales del texto OCR por página (`find_text` ≤ 500 no vacío, `replace_text` ≤ 500 que puede ser vacío, `reason` ≤ 300 no vacío). Las filas no se borran ni se editan: solo `deleted_at` pasa una vez de NULL a la hora de la base (borrado lógico, trazabilidad). Triggers: no se insertan ni se borran lógicamente en una versión `published` (`published_version_immutable`), ni con `page_number > page_count` conocido (`correction_page_out_of_range`); `DELETE` aborta con `text_corrections_append_only`. La ingesta aplica las activas en el paso `chunk` (ver `workers/ingestion/README.md`); el OCR cacheado en R2 no cambia. Índice único parcial `text_corrections_active_unique (version_id, page_number, find_text) WHERE deleted_at IS NULL` (sin duplicados activos); orden de aplicación `created_at, rowid`. Cada alta o borrado lógico pone `document_versions.corrections_dirty = 1` e incrementa `corrections_rev` (triggers `text_corrections_dirty_*`); solo el paso `chunk` de la ingesta limpia la marca, por compare-and-set sobre `corrections_rev` (`clear_corrections_dirty`). Con `corrections_dirty = 1` no se puede publicar: `document_versions_publish_guard` aborta con `corrections_pending` y el `CHECK` de `published` exige `corrections_dirty = 0`.
- `document_versions` 1─N `page_overrides`: texto completo que sustituye al del OCR de una página física (contrato 4c; `text` 1..20000 caracteres no vacío, `reason` 1..300, id `pov_<32 hex>` desde la API). Como máximo una activa por página: índice único parcial `page_overrides_active_unique (version_id, page_number) WHERE deleted_at IS NULL`. Mismas reglas que `text_corrections`: solo `deleted_at` cambia, una vez (`page_override_immutable`); sin altas ni bajas en versiones `published` (`published_version_immutable`); `page_number > page_count` conocido → `override_page_out_of_range`; `DELETE` aborta con `page_overrides_append_only`; altas y bajas ponen `corrections_dirty = 1` y suben `corrections_rev` (triggers `page_overrides_dirty_*`, mismo contador que las correcciones). La ingesta la aplica en el paso `chunk` antes de las correcciones literales y guarda el texto final por página en R2 (`pages/{version_id}/{chunker_version}.json`).
- `chunks.seq INTEGER PRIMARY KEY` es el rowid estable del índice FTS (un rowid implícito puede cambiar con `VACUUM`). `chunks.id` (≤64 bytes) es el id público y el id del vector en Vectorize.
- **Uso (0002)**: `chat_interactions` guarda una fila por `/chat` atendido (id de 32 hex que la API devuelve en `X-Interaction-Id`). Solo la pregunta depurada de PII (`question`, ≤500; `question_normalized`; `signature` de agrupación), nunca respuesta, historial, IP ni user agent; `client_hash`/`session_hash` son HMAC truncados (16 hex) con rotación diaria del cliente. CHECKs: `log_mode = 'metrics'` (exclusión voluntaria) ⇒ sin ningún texto; `answered` ⇒ sin `reason` y ≥ 1 cita; `abstained` ⇒ `reason` y 0 citas; `is_followup = (history_turns > 0)`; `cited_*_ids` son arrays JSON (`json_each`). `chat_feedback` (PK `interaction_id`, `rating` ±1, `reason` solo con −1) **sin FK a propósito**: la fila de interacción se escribe tras la respuesta y la valoración puede llegar antes; los huérfanos > 1 día se purgan. `faq_entries`: `source` `auto|seed|manual` (`signature` no nula ⇔ `auto`), `status` `candidate|approved|hidden`, categorías fijas, estadísticas de la ventana reescritas por el cron. `faq_signature_aliases` (`ON DELETE CASCADE`) atribuye firmas extra a una entrada (fusiones cron/admin). `maintenance_runs` registra cada purga + recálculo (`failed` ⇒ `error_code`). Retención: `RETENTION_DAYS` (180) en la API.
- Los campos de cita del contrato v1 (`document_title`, `version_label`, `section`, `page_start`, `page_end`) salen de `v_chunk_registry`, nunca del LLM.

## Verificación local

Desde la raíz del repo. No hace falta proyecto, dependencias ni red:

```sh
uv run --no-project --python 3.14 python -m unittest discover -s infra/d1/tests -v
uvx ruff check infra && uvx ruff format --check infra
```

**Por qué unittest sin `pyproject.toml`**: solo se necesita `sqlite3` de la stdlib. Un proyecto con pytest añadiría un lockfile y dependencias sin aportar nada. Además, `evaluations/ocr` ya usa unittest. Si más adelante `infra` tiene CI propio, bastará con un workflow que ejecute los dos comandos anteriores.

### Aplicar la migración con wrangler en local (sin login)

`wrangler d1 ... --local` usa la SQLite de workerd/miniflare y no contacta con la cuenta. Hace falta un `wrangler.jsonc` con el binding. Usa uno temporal fuera del repo, con un `database_id` ficticio:

```jsonc
{
  "name": "d1-schema-local-check",
  "compatibility_date": "2026-11-08",
  "d1_databases": [{
    "binding": "DB",
    "database_name": "unitropico-local-check",
    "database_id": "00000000-0000-0000-0000-000000000000",
    "migrations_dir": "<ruta absoluta>/infra/d1/migrations"
  }]
}
```

```sh
npx wrangler d1 migrations apply DB --local --persist-to ./state
npx wrangler d1 execute DB --local --persist-to ./state --command "SELECT name FROM sqlite_master WHERE type = 'table'"
```

Ejecutado el 2026-11-18 con wrangler 4.165.0 (caché local de npx): «25 commands executed successfully». El 2026-12-07 se aplicó también `0002_usage_analytics.sql` en local (wrangler de un proyecto local, «14 commands executed successfully»): semillas, `json_each`, el CHECK `json_type(...) = 'array'` e `INSERT … SELECT … RETURNING` funcionan igual que en Python. FTS con y sin tildes, triggers de update/delete, `integrity-check`, `json_each` y el trigger de transición de estados se comportan igual que en Python. **D1 remoto sigue sin verificar** (ver `d1/queries.md` §5).

## Bindings que deberán declararse (propuesta, no aplicada)

Las apps son dueñas de su `wrangler.jsonc`. Este directorio no lo modifica.

| Binding | Tipo | Recurso propuesto | Quién lo usa |
|---|---|---|---|
| `DB` | D1 | `unitropico` | RAG (lectura: FTS y catálogo), API admin e ingesta (escritura); API también registro de uso, FAQ y cron de retención |
| `VECTORIZE` | Vectorize | `unitropico-chunks-<modelo>-<dims>` | RAG (consulta), ingesta (upsert/delete) |
| `DOCUMENTS` | R2 | `unitropico-documents` | API admin (carga), ingesta (lectura de fuentes y escritura de extracciones) |

```jsonc
// apps/<worker>/wrangler.jsonc (fragmento; database_id se obtiene al crear la base remota)
"d1_databases": [{
  "binding": "DB",
  "database_name": "unitropico",
  "database_id": "<pendiente>",
  "migrations_dir": "../../infra/d1/migrations"
}],
"vectorize": [{ "binding": "VECTORIZE", "index_name": "unitropico-chunks-1536" }],
"r2_buckets": [{ "binding": "DOCUMENTS", "bucket_name": "unitropico-documents" }]
```

- Las migraciones remotas se aplican desde **un solo** worker, para que no haya dos `migrations_dir` con historiales distintos.
- Claves R2 recomendadas, deterministas e idempotentes:
  - `raw/{source_sha256}.pdf`
  - `ocr/{source_sha256}/{ocr_version}-p{max_pages}.json` (solo respuestas válidas y completas; `max_pages` = `OCR_MAX_PAGES`), `chunks/{version_id}/{chunker_version}.jsonl`, `embeddings/...`, `vectors/{version_id}/manifest.json`
  - `embeddings/{version_id}/{modelo}.json`

Comandos remotos de referencia (**NO ejecutados**, requieren autorización):

```sh
npx wrangler d1 create unitropico
npx wrangler r2 bucket create unitropico-documents
npx wrangler d1 migrations apply DB --remote      # desde el worker que declara migrations_dir
```
