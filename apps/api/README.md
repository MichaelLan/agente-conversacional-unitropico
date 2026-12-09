# API Unitrópico

Primer entregable autónomo sobre **CPython 3.14**, FastAPI y Pydantic.
Aplicación no empaquetada, gestionada con uv y lockfile propio; no requiere
workspace ni configuración en la raíz del monorepo.

## Preparación y calidad

Desde `apps/api`, con uv disponible:

```sh
uv sync --locked --group dev
uv run python --version
uv run pytest
uv run ruff check .
uv run ruff format --check .
```

Para aplicar formato: `uv run ruff format .`. Tras un cambio autorizado de
versiones, regenerar el lock con `uv lock` y sincronizar con
`uv sync --group dev`.

Ruff verifica E, F, I, UP, B y D con convención Google. Solo se desactivan
D100/D104: los docstrings de módulo/paquete no se exigen si no aportan contexto,
según la arquitectura. Toda función y clase propia lleva docstring.

## Contrato y composición

- `unitropico_api.main.create_app(*, settings=None, rag_client=None,
  chat_client=None, documents=None, blobs=None, ingestion=None,
  chat_limiter=None, retrieval_limiter=None, feedback_limiter=None,
  interactions=None, faq_repo=None, analytics_repo=None, sources_repo=None,
  rag_probe=None)` es la factory
  ASGI (sin limitadores no hay rate limiting, salvo `RATE_LIMIT_REQUIRED`); sin puertos admin, `/admin/*` responde 503 `storage_unavailable`. Sin `settings` usa
  `Settings.from_mapping(os.environ)`; el Worker pasa settings propios. Solo
  `main.py` y `worker.py` conocen `Settings`; servicios e infra reciben por
  constructor lo que necesitan. Se usa `src/` vía pythonpath de pytest.
- `GET /health`: 200 `{"status":"ok"}`, solo salud HTTP local (no es readiness
  de RAG). Rutas inexistentes: 404 JSON de FastAPI.
- `/docs`, `/redoc` y `/openapi.json` están **desactivados** salvo
  `EXPOSE_DOCS=true`.
- `POST /retrieval/query` (interno/diagnóstico): `{question 1..500, limit 1..20}`
  -> `{status: unavailable|abstained|evidence_found, evidence: [...]}`. Cada
  fragmento: `document_id`, `document_title`, `version_id`, `version_label|null`,
  `chunk_id`, `source_sha256`, `page_start`, `page_end` (>= page_start),
  `section|null`, `text`. Sin binding/fallo: 503; payload inválido: 502
  (ambos `{"status":"unavailable","evidence":[]}`). 429 `rate_limited` y
  413/411 como `/chat` (ver Rate limiting).
- `POST /chat` (público), contrato v1 de `docs/IMPLEMENTATION_STATUS.md` sec. 4.
  Petición: `question` (1..500 code points tras strip), `history` opcional
  (máx. 6; `role` user|assistant, `content` 1..2000), campos extra prohibidos.
  Se reenvía a `POST https://rag.internal/answer` y la respuesta se valida
  estrictamente (invariantes `answered`/`abstained`, `page_end >= page_start`,
  `reason` en el conjunto controlado):
  - 200: payload validado.
  - 503 `{"status":"unavailable","referral":...}`: sin binding, timeout, error
    de transporte, no-2xx o 503 del RAG. Usa el `referral` del RAG si es válido;
    si no, un texto genérico en español sin datos de contacto.
  - 502: payload del RAG inválido (mismo cuerpo que 503).
  - 422: validación de la petición.
  - 429 `{"error":{"code":"rate_limited","message":"Has realizado muchas
    consultas seguidas. Espera un momento e inténtalo de nuevo."}}` con
    `Retry-After: 60`. Ampliación del contrato v1 (que solo define
    200/422/502/503): **el frontend debe tratarlo** mostrando el mensaje y sin
    reintentar automáticamente antes de `Retry-After`.
  - 413 `payload_too_large` (Content-Length > 64 KiB) / 411 `length_required`
    (cuerpo chunked sin Content-Length), mismo sobre `{"error":...}`, decididos
    en el Worker antes de leer el cuerpo.
  El historial no se persiste. Contrato v1.1: `reason` también admite
  `out_of_scope` (pregunta ajena al bienestar universitario) y `small_talk`
  (saludo o agradecimiento que el RAG responde sin recuperación ni LLM); ambos
  son `abstained` con `referral` y la API los reenvía sin cambios.

## Analítica de uso, valoraciones y FAQ (migración `0002_usage_analytics.sql`)

Registro seudónimo de preguntas para analítica y FAQ basadas en el uso real.
No se guardan respuestas, historial, user agent ni IP. Sin coste de LLM ni
embeddings: todo es SQL y Python puro (`domain/questions.py`).

**Registro de `/chat`** (`services/interactions.py`, `infra/d1_interactions.py`):
- Cabeceras opcionales (valores inválidos se ignoran, nunca 4xx):
  `X-Chat-Session` (UUID v4 por pestaña, de `sessionStorage`),
  `X-Chat-Source` `typed|faq|suggestion|retry` (por defecto `typed`) y
  `X-Chat-Log: off` (exclusión voluntaria: fila solo con métricas, sin texto).
- Respuesta: `X-Interaction-Id: <32 hex>` en 200, 502 y 503 (no en
  411/413/422/429 ni con `INTERACTION_LOG_ENABLED=false`). El cuerpo JSON no
  cambia.
- La fila se escribe **después** de enviar la respuesta (`BackgroundTasks` de
  FastAPI). Verificado en el SDK empaquetado (`workers-runtime-sdk` 1.9.6,
  `workers/asgi.py`): `process_request` ejecuta la app completa en una tarea y
  `fetch` la mantiene viva con `wait_until` si no terminó al devolver la
  respuesta; `RequestEnvMiddleware` envuelve toda la llamada ASGI, así que
  `request_binding("DB")` resuelve también en la tarea de fondo. Pendiente de
  confirmar con `pywrangler dev` y D1 local.
- El registrador nunca lanza: un fallo deja `interaction_log_failed
  error=<Tipo>` (WARNING), sin texto de la pregunta.
- Antes de guardar: NFKC, limpieza y `scrub_pii` (correos → `[correo]`, URLs →
  `[enlace]`, ≥ 7 dígitos con separadores y `+` opcional (cédula, celular,
  código) → `[número]`, nombre tras «me llamo», «mi nombre es» o «soy» sin
  importar mayúsculas → `[nombre]`; una lista de condiciones conserva «soy
  estudiante», «soy de primer semestre», «soy víctima…»). `pii_redacted = 1`
  impide que ese texto llegue a una FAQ.
- `client_hash = HMAC_SHA256(RATE_LIMIT_SALT, "analytics-v1|<día UTC>|<IPv4 o
  IPv6 /64>")[:16]`: rota cada día y no enlaza a una persona entre días.
  `session_hash = HMAC(salt, "session-v1|<uuid>")[:16]`. **Configure
  `RATE_LIMIT_SALT`**: con el salt por defecto (público) el hash diario de una
  IPv4 sería reversible por fuerza bruta.
- Con el binding RAG real se guardan además los metadatos opcionales (WP-R1)
  leídos de cabeceras de `/answer`: `Server-Timing` (`retrieval`/`generation`
  `dur` → `retrieval_ms`/`generation_ms`), `X-Usage-Total-Tokens` y
  `X-Retrieval-Question` (UTF-8 percent-encoded, ≤ 500, también depurado; el
  RAG solo la envía para preguntas reformuladas como autónomas, y sin ella
  `retrieval_question` queda `NULL`). Cabeceras ausentes o mal formadas se
  ignoran.
- Seguimientos (`history` no vacío) y `small_talk` no tienen firma: nunca son FAQ.

**`POST /feedback`** (público, `FEEDBACK_LIMITER`, cuerpo ≤ 1 KiB):
`{"interaction_id": "<32 hex>", "rating": 1|-1, "reason"?: null|incorrect|incomplete|not_relevant|outdated|unclear|other}`;
`reason` solo con `-1`, tipos estrictos, sin campos extra. 204 sin cuerpo
también para ids desconocidos (sin oráculo; los huérfanos se purgan). Reenviar
sobrescribe. 422 (`{"detail": ...}` de FastAPI), 429 `rate_limited`, 413/411
tempranos, 503 `storage_unavailable`.

**`GET /faq`** (público, también HEAD):

```json
{"generated_at": "2026-12-07T06:17:03Z", "source": "usage|mixed|seed",
 "categories": [{"id": "renta_joven", "label": "Renta Joven",
                 "questions": [{"id": "seed-renta-joven-1",
                                "text": "¿Qué es Renta Joven y quién puede inscribirse?"}]}],
 "suggestions": [{"id": "...", "text": "..."}],
 "privacy": {"controller": "Unitrópico – Bienestar Universitario",
             "contact_email": null, "policy_url": null, "retention_days": 180}}
```

Categorías en orden de catálogo (`apoyos`, `convocatorias`, `requisitos`,
`renta_joven`, `bienestar`, `tramites`, `becas`, `otros`), vacías omitidas;
`suggestions` = 4 primeras del orden público. Lista pública: entradas
`approved`; las automáticas solo si se preguntaron en los últimos
`FAQ_WINDOW_DAYS` con tasa de respuesta ≥ `FAQ_MIN_ANSWERED_RATE`; orden:
fijadas, `position` (nulos al final), `ask_count`; máximo `FAQ_MAX_PUBLIC`.
Mientras haya menos de `FAQ_MIN_PUBLIC` entradas reales se añaden las semillas
aprobadas (las 8 de la migración); con ≥ 6 reales solo quedan las semillas
fijadas. Cabeceras `Cache-Control: public, max-age=300,
stale-while-revalidate=86400` y `ETag` (sha256 del contenido sin
`generated_at`); `If-None-Match` → 304. Fallo de D1 → 503
`storage_unavailable` (el web usa su lista estática).

**`GET /public/sources/{version_id}`** (interno, solo para el Worker web; no se
expone en el proxy): 200 `{version_id, r2_key, filename, bytes, sha256, title}`
solo si la versión está `published` (`filename` = slug ASCII de título +
etiqueta + `.pdf`); id mal formado, desconocido o no publicado → 404
`not_found`.

**Generación de FAQ** (`services/maintenance.py`): se agrupan por `signature`
(tokens ordenados tras plegado, cortesías, stopwords sin los interrogativos,
plural ligero y mapa de sinónimos; `None` si vacía o > 12 tokens) las filas
`typed`, no seguimiento y con texto de la ventana. Los 300 grupos mayores se
fusionan por enlace completo (sin encadenar): una firma se une a un grupo solo
si es `similar` a todos sus miembros libres y, si el grupo ya es una entrada, a
su firma propia o a un alias admin (los alias cron no anclan). `similar`: nunca
si los tokens distintos incluyen una intención (interrogativo, requisito,
monto, inscripción, fechas…); si no, Jaccard ≥ 0,75 o subconjunto con
|menor| ≥ 3 y diferencia ≤ 1. Así «renta joven», «requisitos/inscripción/
fechas/monto renta joven» quedan separadas y «¿Cuánto es la beca?» no absorbe
«…de transporte». Un alias admin o cron siempre atribuye su firma a su entrada
y dos entradas distintas nunca se fusionan. Candidata: ≥ `FAQ_MIN_COUNT` (3)
preguntas, ≥ `FAQ_MIN_CLIENTS` (3) preguntantes distintos (filas que comparten
`session_hash` o `client_hash` diario cuentan como uno: una pestaña usada dos
días cuenta una vez), tasa de respuesta ≥ 0,6 y `down ≤ up + 2`. El texto
mostrado es la variante más frecuente sin PII (ni marcada, ni con `[nombre]`
u otro marcador, ni que `scrub_pii` volvería a depurar). Con
`FAQ_PUBLISH_MODE=auto` (por defecto) se publica `approved` si existe esa
variante y no está en la lista de bloqueo; si no, queda `candidate`; con
`review`, siempre `candidate`. Cada ejecución reescribe las estadísticas de
todas las entradas; nunca cambia `status`, `pinned`, `position` ni un texto
editado, y la pregunta de una entrada aprobada u oculta tampoco: la nueva
redacción (solo si es limpia) va a `auto_question` y solo una candidata auto
sin editar adopta su texto. Al empezar, las ejecuciones `running` de hace más
de 5 min pasan a `failed` con `error_code = 'stale'`. Clics en FAQ,
sugerencias y reintentos no cuentan (los clics se cuentan aparte en `clicks`).
5 000 filas sintéticas se procesan en < 2 s en CPython (test).

**Retención**: `RETENTION_DAYS` (180, 30..365) borra interacciones y su
valoración (lotes de 1000), valoraciones huérfanas > 1 día y ejecuciones de
mantenimiento > 365 días.

**Cron**: `triggers.crons ["17 */6 * * *"]` → `Default.scheduled(controller,
*args)`. El SDK Python no define `scheduled`; el glue de workerd
(`python-entrypoint-helper`, visto en las cadenas del binario local) incluye
`scheduled` entre los handlers admitidos de la clase `Default` y le pasa el
controlador (se aceptan argumentos extra por si llegan `env, ctx`). Usa
`self.env.DB` directamente (fuera del bridge ASGI), registra la ejecución en
`maintenance_runs` y nunca lanza. Respaldo manual: `POST /admin/faq/recompute`.
Prueba local: `pywrangler dev --test-scheduled` y
`curl "http://localhost:8787/__scheduled?cron=17+*/6+*+*+*"`.

**Admin** (mismo token y comprobación temprana que `/admin/*`; `days` ∈ {7,
30, 90}, por defecto 30; días en UTC):

| Método y ruta | Parámetros | Respuesta |
| --- | --- | --- |
| `GET /admin/analytics/summary` | `days` | `{window_days, totals:{questions, answered, abstained, unavailable, small_talk, out_of_scope, abstention_rate, unavailable_rate, followup_rate, opted_out, feedback_up, feedback_down, satisfaction_rate}, latency_ms:{p50,p95}, tokens:{total, per_answer_avg} o null, daily:[{date, questions, answered, abstained, unavailable}], reasons:[{reason,count}], top_documents:[{document_id,title,citations}], last_run}` |
| `GET /admin/analytics/questions` | `days`, `status` (all, answered, abstained), `sort` (count, recent), `limit` 1..100 (50), `offset` | `{groups:[{signature, example, count, distinct_clients, answered, abstained, top_reason, last_asked_at, up_votes, down_votes, faq_id}], total}` |
| `GET /admin/interactions` | `days`, `status` (all, answered, abstained, unavailable), `rating` (up, down, any, none), `q` ≤ 100, `limit` 1..100, `cursor` | `{items:[{id, created_at, question, retrieval_question, status, reason, source, is_followup, citation_count, cited_document_ids, latency_ms, total_tokens, feedback:{rating,reason} o null}], next_cursor}` |
| `DELETE /admin/interactions/{id}` | 32 hex | 204 (borra también su valoración); 404 |
| `GET /admin/faq` | `status` (candidate, approved, hidden, all) | `{entries:[FaqEntryAdmin], categories:[{id,label}], publish_mode}` |
| `POST /admin/faq` | `{question 3..200, category, pinned?, position? 0..999 o null}` | 201 `FaqEntryAdmin` (`manual`, `approved`) |
| `PATCH /admin/faq/{id}` | subconjunto no vacío de `{question, category, status, pinned, position}` | `FaqEntryAdmin`; editar el texto pone `edited`; cambiar `status` pone `reviewed_at` |
| `DELETE /admin/faq/{id}` | | 204 manual; 409 `faq_not_deletable` (auto o semilla: ocultar) |
| `POST /admin/faq/{id}/merge` | `{into}` | `FaqEntryAdmin` destino; 409 `faq_merge_invalid` consigo misma |
| `POST /admin/faq/recompute` | | `MaintenanceRun`; 409 `run_in_progress` si otra empezó hace < 5 min |
| `GET /admin/health` | | `{d1: ok/error, rag: ok/error, last_run}` |

`FaqEntryAdmin` = todas las columnas de `faq_entries` (`edited` y `pinned`
booleanos) + `aliases: [signature]`. `MaintenanceRun = {id, trigger_kind,
started_at, finished_at, status, purged_rows, groups_seen, candidates_new,
entries_updated, error_code}`. Tasas en [0, 1] con 4 decimales o `null` si el
denominador es 0; `abstention_rate` excluye `small_talk` del numerador y del
denominador; latencias p50/p95 por rango más cercano sobre `answered` y
`abstained`.

**Revisión legal pendiente**: las preguntas pueden revelar datos sensibles
(Ley 1581 de 2012, art. 5) sin identidad asociada; el aviso de privacidad y el
responsable (`PRIVACY_*`) deben validarlos Unitrópico. Esto no es asesoría
legal.

## Administración (`/admin`, contrato v1 de `docs/IMPLEMENTATION_STATUS.md` sec. 4b)

**Auth**: todas las rutas exigen `Authorization: Bearer <ADMIN_TOKEN>`, comparado
con `hmac.compare_digest` (bytes UTF-8). Sin token válido: 401 con
`WWW-Authenticate: Bearer`. Si `ADMIN_TOKEN` no está configurado o está vacío,
**todas** las rutas admin responden 503 `admin_disabled` (nunca quedan abiertas).
La autenticación se resuelve antes de leer o validar el cuerpo.

**Rechazo temprano de `/admin/*`** (`src/worker.py` +
`api/rate_limit.early_admin_rejection` y `api/admin.early_upload_rejection`): el
puente ASGI del SDK de Workers lee todo el cuerpo antes de invocar FastAPI, así
que el Worker decide con las cabeceras, **antes de leer el cuerpo**, para toda
ruta `/admin/*` (ruta normalizada: `//` y `/` final):
- Sin `ADMIN_TOKEN`: 503 `admin_disabled`.
- Bearer ausente o inválido: 401 `unauthorized` (con `WWW-Authenticate: Bearer`;
  misma `check_admin_token`/`hmac.compare_digest` que FastAPI).
- Con token válido, `POST`/`PUT`/`PATCH`/`DELETE`: 413 `payload_too_large` si
  `Content-Length` > 64 KiB; 411 `length_required` si falta en un cuerpo
  `chunked`. Única excepción explícita: `POST /admin/versions/{id}/page-overrides`
  admite hasta **256 KiB** (`MAX_PAGE_OVERRIDE_BODY_BYTES`, `admin_body_limit`):
  20 000 caracteres son hasta ~80 KB en UTF-8 crudo (caracteres de 4 bytes) y
  ~240 KB si el cliente escapa todo como `\uXXXX`; el resto de rutas (incluido
  `DELETE …/page-overrides/{oid}`) sigue en 64 KiB, salvo
  `POST /admin/eval/import` (**1 MiB**, `MAX_EVAL_IMPORT_BODY_BYTES`: dataset
  completo + instantáneas del chat). `POST /admin/uploads`
  conserva su propio límite (`ADMIN_MAX_UPLOAD_BYTES`; 411 si falta
  `Content-Length`, 413 si lo supera).
- Cualquier otro método o ruta sigue a FastAPI, que repite auth y límites como
  defensa en profundidad.

Los intentos fallidos (401) consumen la cuota de `ADMIN_AUTH_LIMITER` (ver
«Rate limiting»). No verificado en workerd real (solo con dobles del SDK). El
token nunca se registra en logs (`Settings.admin_token` es `SecretStr`). Sin
cookies ni sesión.

Errores: `{"error": {"code": "...", "message": "texto en español"}}`; también los
422 de validación bajo `/admin` (las rutas públicas conservan el 422 de FastAPI).

| Ruta | Éxito | Errores |
| --- | --- | --- |
| `POST /admin/uploads?title&document_type&version_label[&document_id]` | 201 nuevo / 200 mismo sha | 404 `document_not_found`, 409 `source_registered_elsewhere`/`version_label_taken`, 411 `length_required`, 413 `payload_too_large`, 415 `unsupported_media_type`, 422 `invalid_pdf`/`invalid_request` |
| `GET /admin/documents` | `{documents: [{id,title,document_type,created_at,versions:[...]}]}` | |
| `GET /admin/versions/{id}` | versión + documento + `error_detail` + `processing_events` + `workflow` (o null) | 404 |
| `PATCH /admin/versions/{id}` | `{document, version}` | 404, 409 `version_published`/`document_has_published_version`/`version_label_taken`/`review_not_available`/`corrections_pending`/`supersedes_cycle`, 422 `invalid_request`/`invalid_effective_range`/`invalid_supersedes`/`supersedes_other_document` |
| `POST /admin/versions/{id}/publish` | `{document, version}` | 409 `invalid_status_transition`/`corrections_pending`/`review_required`/`publish_without_chunks`/`chunk_page_out_of_range`/`publish_requirements_unmet` |
| `POST /admin/versions/{id}/unpublish` | `{document, version}` | 409 si no está `published` |
| `POST /admin/versions/{id}/reprocess` | `{document, version, ingestion}` | 409 `invalid_status_transition`/`ingestion_in_progress`, 503 `workflow_launch_failed` |
| `GET /admin/versions/{id}/chunks?offset&limit` | `{version_id, status, total, offset, limit, chunks: [...]}` | 404 `version_not_found`, 422 `invalid_request` |
| `GET /admin/versions/{id}/corrections` | `{version_id, corrections: [...], match_rule}` (activas y borradas) | 404 `version_not_found` |
| `POST /admin/versions/{id}/corrections` | 201 `{correction, version_status, requires_review, corrections_dirty, reprocess_required, message}` | 404, 409 `version_published`/`duplicate_correction`/`too_many_corrections`, 422 `invalid_request`/`page_out_of_range` |
| `DELETE /admin/versions/{id}/corrections/{cid}` | 200, mismo sobre que el POST | 404 `version_not_found`/`correction_not_found`, 409 `version_published` |
| `GET /admin/versions/{id}/pages?page=N` | `{version_id, page_number, page_count, text, source: "ocr"\|"override", override_id, corrections_applied, chunker_version}` | 404 `version_not_found`/`page_text_unavailable`, 422 `invalid_request`/`page_out_of_range` |
| `GET /admin/versions/{id}/page-overrides` | `{version_id, overrides: [...]}` (activas y borradas) | 404 `version_not_found` |
| `POST /admin/versions/{id}/page-overrides` | 201 `{override, version_status, requires_review, corrections_dirty, reprocess_required, message}` | 404, 409 `version_published`/`override_exists`, 422 `invalid_request`/`page_out_of_range` |
| `DELETE /admin/versions/{id}/page-overrides/{oid}` | 200, mismo sobre que el POST (`active: false`) | 404 `version_not_found`/`override_not_found`, 409 `version_published` |

Detalles:
- **Upload**: cuerpo binario `application/pdf` (se aceptan parámetros de media
  type), ≤ `ADMIN_MAX_UPLOAD_BYTES` (25 MB por defecto, máximo 50 MB; se rechaza antes por `Content-Length`),
  magic `%PDF-`. `version_label` 1..80 y, sin `document_id`, `title` 1..200 (tras strip) y
  `document_type` obligatorios; con `document_id` existente `title` y
  `document_type` son opcionales y se **ignoran** (no modifican el documento),
  `document_type` ∈ `resolucion, reglamento, manual, convocatoria, politica,
  documento_tecnico, boletin, otro`, `document_id` opcional `[A-Za-z0-9_-]{1,64}`;
  parámetros extra prohibidos. Orden: validar → si `raw/{sha256}.pdf` ya está
  registrado, 200 con esa versión solo si pertenece al mismo documento (con
  `document_id`: mismo id; sin él: mismos `title` y `document_type`, reintento
  idempotente), si no 409 `source_registered_elsewhere` (sin escribir ni lanzar nada) → R2 put
  (idempotente: si existe un objeto del mismo tamaño no se re-sube; se envía el
  `sha256` para que R2 verifique la integridad) → D1 (documento + versión
  `uploaded` en un `batch`, `ON CONFLICT (document_id, source_sha256) DO NOTHING`
  y relectura) → Workflow. Respuesta: `{created, document, version, ingestion}`;
  `ingestion.outcome` ∈ `created|existing|restarted|failed`. Si el lanzamiento
  falla, la versión queda `uploaded`, se registra el evento
  `upload/failed/workflow_launch_failed` y `reprocess` la recupera.
- **Unicidad**: `source_r2_key` es UNIQUE global en el esquema y la clave es
  `raw/{sha256}.pdf`, así que los mismos bytes no pueden registrarse en dos
  documentos (409 `source_registered_elsewhere`), aunque el esquema solo exija
  unicidad de sha por documento.
- **PATCH**: JSON estricto (sin campos extra, sin coerción de tipos); al menos un
  campo; `null` borra fechas/`supersedes_version_id`; `title`, `document_type`,
  `version_label` y `requires_review` no admiten null. Fechas `YYYY-MM-DD` reales;
  `effective_until >= effective_from` se valida también contra los valores ya
  guardados. `supersedes_version_id` debe existir y no ser la propia versión.
  `requires_review=false` solo en `review_required|ready|unpublished` y mueve
  `review_required → ready`; `true` mueve `ready|unpublished → review_required`.
  Con `corrections_dirty = true`, `requires_review=false` → 409
  `corrections_pending` (también lo impone la condición del UPDATE, por si la
  marca cambia entre la comprobación y la escritura).
  Versión `published` → 409 (despublicar primero). Documento y versión se
  actualizan en un único `batch`.
- **Publish**: desde `ready` (y `unpublished`, que el esquema permite, para volver
  a publicar tras editar) con `requires_review=false` y `corrections_dirty =
  false` (si no, 409 `corrections_pending`, comprobado en el servicio, en el
  UPDATE y en el trigger `document_versions_publish_guard`); fija
  `published_at`. Los triggers/CHECK del esquema (chunks, rango de páginas,
  `page_count`, etc.) se traducen a 409.
- **Reprocess**: desde `uploaded|failed|review_required|ready|unpublished`. Pone
  `requires_review=1` (la nueva extracción debe revisarse), registra
  `reprocess_requested` y crea la instancia o la reinicia si ya terminó. No cambia
  `status`: las transiciones de procesamiento son del Workflow.
- **Workflow**: instancia `ver_{version_id}` (saneada a `[A-Za-z0-9_-]`, ≤100;
  si hubo que reescribirla se añade un sufijo de hash). Params:
  `{version_id, document_id, source_r2_key, source_sha256}`. `already_exists` →
  `get` + `status`: `errored|terminated` → `restart`; activo
  (`queued|running|waiting|paused|waitingForPause`) → reutiliza en upload y 409 en
  reprocess; `complete` → reutiliza en upload y `restart` en reprocess.
- **Reprocess**: estados `uploaded|processing|extracted|failed|review_required|ready|
  unpublished` (así una versión atascada en `processing`/`extracted` se recupera).
  Orden: (1) consultar la instancia: activa → 409 `ingestion_in_progress` sin tocar
  la base; (2) `mark_for_reprocess` (`requires_review=1` + evento
  `reprocess_requested`); (3) `relaunch`. Si (3) pierde una carrera (409) o falla,
  queda un evento `upload/failed` (`ingestion_in_progress` / `workflow_launch_failed`).
- **PATCH**: `title`/`document_type` cambian el documento; se rechazan con 409
  `document_has_published_version` si otra versión del documento está publicada
  (no se aplica ningún cambio). `supersedes_version_id` debe existir, ser del mismo
  documento (422 `supersedes_other_document`), distinto de sí misma y sin ciclos
  (409 `supersedes_cycle`).
- **processing_events**:
  `upload` para alta (`source_stored`), lanzamientos (`workflow_*` o
  `failed/workflow_launch_failed`) y `reprocess_requested`; `review` para
  `metadata_updated:<campos>`; `correct` para `correction_created id=<cid>
  page=<n>` y `correction_deleted id=<cid>` (la ingesta añade
  `correction_applied id=<cid> page=<n>`); `publish`/`unpublish`. Los eventos de
  transiciones se insertan en el mismo `batch` que el UPDATE, condicionados a que
  este se aplicara.

### Revisión y corrección del texto extraído

Flujo: el Workflow deja la versión en `review_required` → el administrador lee
los chunks → registra correcciones literales → **reprocesa** (reutiliza el OCR
de R2, sin pagarlo otra vez; el paso `chunk` aplica las correcciones, ver
`workers/ingestion/README.md`) → vuelve a leer los chunks → marca revisada →
publica. Crear o borrar una corrección **nunca** lanza el reproceso.

**Campo `corrections_dirty` (bool) en `VersionSummary`** (`GET /admin/documents`
→ `documents[].versions[]`, `GET /admin/versions/{id}` → `version`, y toda
respuesta `{document, version}`), y también en la respuesta de POST/DELETE de
correcciones. `true` = hay correcciones creadas o borradas que el paso `chunk`
de la ingesta aún no ha aplicado: los chunks que se ven no las reflejan.
Mientras sea `true`, `PATCH requires_review=false` y `publish` responden **409
`corrections_pending`**; hay que reprocesar. Lo mantiene D1: cada alta o borrado
lógico pone la columna a 1 e incrementa `corrections_rev` (triggers, misma
transacción), y solo la ingesta la limpia cuando aplica exactamente el conjunto
que leyó (compare-and-set sobre `corrections_rev`). Una corrección creada
mientras el Workflow ya había leído las correcciones deja la marca a 1 aunque
la versión acabe en `review_required`. El panel puede usarla para mostrar
«correcciones pendientes de reprocesar» y deshabilitar «marcar revisada» y
«publicar».

- **`GET /admin/versions/{id}/chunks`**: query `offset` (entero ≥ 0, por
  defecto 0) y `limit` (1..100, por defecto 50); otros parámetros → 422.
  Cualquier estado (también `published`); sin chunks devuelve `total: 0` y
  `chunks: []`. Cada chunk:
  `{ordinal, id, section|null, page_start, page_end, text, chunker_version|null}`
  ordenados por `ordinal` (`chunker_version` es el de la versión).
- **`GET /admin/versions/{id}/corrections`**: todas, por `created_at` y, a
  igualdad, orden de inserción (`rowid`; el id es aleatorio y no desempata).
  Cada una: `{id, version_id, page_number, find_text, replace_text, reason,
  created_at, deleted_at|null, active}` (`active = deleted_at is null`).
  `match_rule` es el texto de ayuda con la regla de coincidencia
  (`domain/admin.MATCH_RULE_HELP`, también en la descripción OpenAPI de
  `find_text`).
- **`POST /admin/versions/{id}/corrections`**: JSON estricto
  `{page_number, find_text, replace_text, reason}`, sin campos extra ni
  coerción (`page_number` entero ≥ 1, no `"2"`, `2.0` ni `true`). `find_text`
  1..500 caracteres tras recortar espacios; `replace_text` 0..500, se guarda tal
  cual (vacío = borrar ruido) y debe ser distinto de `find_text`; `reason`
  1..300 tras recortar. Sin caracteres de control (Unicode `Cc`) salvo
  tabulador y saltos de línea, ni de formato (`Cf`): controles bidi
  (U+202A–U+202E, U+2066–U+2069), espacios de ancho cero, guion suave, BOM y
  también ZWJ/ZWNJ (U+200D/U+200C). Decisión: son invisibles en el panel (una
  corrección podría parecer distinta de lo que hace), el español no los
  necesita y la normalización de la ingesta los elimina del texto de la
  página, así que un `find_text` con ellos nunca correspondería a lo que vio
  el administrador. `page_number > page_count` (si ya se conoce) → 422 `page_out_of_range`
  (el esquema lo vuelve a comprobar). Versión `published` → 409
  `version_published` (despublicar primero; también lo impone un trigger). Una
  corrección activa con la misma página y el mismo `find_text` → 409
  `duplicate_correction`. Máximo 100 activas por versión → 409
  `too_many_corrections`. Ambas reglas se comprueban primero en el servicio
  (mensaje claro) y otra vez de forma atómica en D1: índice único parcial
  `(version_id, page_number, find_text) WHERE deleted_at IS NULL` y un
  `INSERT … SELECT … WHERE (count activas) < 100 RETURNING id` en una sola
  sentencia, así que dos peticiones concurrentes no los superan (la violación
  se traduce al mismo 409). Id `cor_<uuid hex>`. Inserta la fila, un evento
  `correct` (solo si se insertó) y, en el mismo `batch`, pone
  `corrections_dirty = 1` (trigger), `requires_review = 1` y pasa
  `ready`/`unpublished` → `review_required`: con una corrección pendiente la
  versión no puede publicarse sin una nueva revisión (decisión añadida al
  diseño para no publicar por descuido un texto sin corregir). Respuesta 201:
  `{"correction": {...}, "version_status": "review_required",
  "requires_review": true, "corrections_dirty": true, "reprocess_required": true,
  "message": "El cambio se aplicará cuando se reprocese la versión ..."}`.
- **`DELETE /admin/versions/{id}/corrections/{cid}`**: borrado lógico
  (`deleted_at`), idempotente: repetirlo devuelve 200 con la misma corrección sin
  nuevo evento ni cambio de estado. La primera vez registra `correct`
  (`correction_deleted`) y aplica la misma regla de revisión que el POST. `cid`
  de otra versión o inexistente → 404 `correction_not_found`; versión
  `published` → 409 `version_published`. Las filas nunca se borran físicamente.
- **Regla de coincidencia** (`MATCH_RULE_HELP`): `find_text` se busca en el
  texto preparado de su página física, el mismo que muestran los chunks:
  normalizado, sin cabeceras/pies repetidos (solo queda su primera aparición) y
  con las tablas HTML convertidas a filas Markdown (`| celda | celda |`,
  entidades decodificadas, sin etiquetas). Se copia desde un chunk de esa
  página; literal salvo espacios (cualquier secuencia de espacios o saltos
  equivale a otra); exactamente una aparición, contando las solapadas.
- La aplicación la hace la ingesta: si una corrección no aplica, el reproceso deja la versión en
  `failed` con `error_code = correction_not_applicable` y `error_detail =
  "step=chunk correction=<cid> page=<n> matches=<k>"` (visible en
  `GET /admin/versions/{id}`); se borra o se rehace la corrección y se reprocesa.

### Sustitución de página completa (contrato 4c)

Para páginas que las correcciones literales no arreglan (diagramas, tablas
como imagen, texto inventado por el OCR). Mismo Bearer, rechazo temprano y
sobre de error que el resto de `/admin/*`.

- **`GET /admin/versions/{id}/pages?page=N`**: texto preparado final de la
  página tal como lo dejó el último paso `chunk` (sustitución + correcciones),
  leído de R2 en `pages/{version_id}/{chunker_version}.json` (puerto
  `BlobStore.get_json`; `chunker_version` sale de D1). `page` entero ≥ 1
  obligatorio (si no, 422 `invalid_request`); por encima del `page_count` → 422
  `page_out_of_range`. Sin `chunker_version`, sin JSON (versión procesada antes
  de este pipeline) o con un JSON que no corresponde a la versión/chunker o está
  mal formado → 404 `page_text_unavailable` (hay que reprocesar). Una página sin
  texto visible devuelve `text: ""`.
- **`GET /admin/versions/{id}/page-overrides`**: todas, por `created_at, rowid`;
  `O = {id, version_id, page_number, text, reason, created_at, deleted_at, active}`.
- **`POST /admin/versions/{id}/page-overrides`**: JSON estricto
  `{page_number ≥ 1, text, reason}` (extras prohibidos, sin coerción). `text` y
  `reason` se recortan en los extremos y deben quedar en 1..20000 y 1..300
  caracteres (code points). Caracteres `Cc` salvo `\n` y `\t` (también `\r`) y
  cualquier `Cf` → 422 `invalid_request`. Página > `page_count` conocido → 422
  `page_out_of_range` (con `page_count` desconocido se acepta; la ingesta falla
  con `correction_not_applicable` si la página no existe). Versión publicada →
  409 `version_published`. Ya hay una activa para esa página → 409
  `override_exists` (bórrela primero): se comprueba en el servicio y, de forma
  atómica, con el índice único parcial `page_overrides_active_unique`; la
  inserción, la invalidación de la revisión (`requires_review = 1`,
  `ready`/`unpublished` → `review_required`) y el evento `correct`
  `override_created id=… page=…` van en un único batch. Los triggers ponen
  `corrections_dirty = 1` y suben `corrections_rev`, así que revisar/publicar
  da 409 `corrections_pending` hasta reprocesar. Id `pov_<32 hex>`.
- **`DELETE /admin/versions/{id}/page-overrides/{oid}`**: borrado lógico
  idempotente (evento `override_deleted id=…` solo la primera vez, misma regla
  de revisión); 404 `override_not_found` si no existe o es de otra versión, 409
  `version_published`.
- Reglas de aplicación (ingesta): ver `workers/ingestion/README.md`.

**Capas**: `domain/admin.py` (DTOs Pydantic, errores, ids), `services/admin.py`
(`AdminService` y los puertos `DocumentRepository`, `BlobStore`,
`IngestionLauncher` como `Protocol`), `infra/d1.py`, `infra/r2.py`,
`infra/workflow.py` (adaptadores; reciben un *provider* del binding),
`api/admin.py` (router, auth y manejadores de error).

### Evaluación del dataset RAG (migración `0003_eval_reviews.sql`)

Sección «Evaluación» del panel: el autor valida
`evaluations/rag/datasets/candidates.jsonl` ítem a ítem. El archivo en Git sigue
siendo la fuente de verdad: se importa, se revisa y se exporta el JSONL final
para commitearlo. Mismo Bearer, sobre de error y 503 `storage_unavailable`.

| Ruta | Respuesta | Errores |
|---|---|---|
| `POST /admin/eval/import` | `{items[], documents{key: {title, version_id, page_count}}, chat?{id: snapshot}}` → `{imported, created, updated, unchanged, chat_updated, documents, reviews_reset[], removed[]}` | 422 `invalid_request`/`invalid_dataset` |
| `GET /admin/eval/items` | `{items: [{id, position, item, chat, imported_at, review}], documents, summary{total, pending, correct, fix, discard}}` | |
| `GET /admin/eval/documents` | `{documents}` | |
| `POST /admin/eval/reviews/{id}` | `{decision: correct\|fix\|discard, edited_item?, comment?}` → `{review: {item_id, decision, edited_item, comment, reviewed_at, updated_at}}` | 404 `eval_item_not_found`, 422 `invalid_request`/`invalid_item` |
| `DELETE /admin/eval/reviews/{id}` | 204 (vuelve a pendiente) | 404 `eval_item_not_found` |
| `GET /admin/eval/export` | `text/plain` JSONL en el orden original | |

- La importación valida cada ítem con las reglas de `evaluations/rag/datasets/schema.md`
  (`domain/evaluation.py:validate_record`, port de `unitropico_eval/dataset.py`:
  mantener ambos alineados), con los `page_count` de `documents`. Hace upsert de
  ítems y documentos en un solo batch. **La importación reemplaza el conjunto de
  ítems completo**: los ítems ausentes se borran con su revisión (`removed[]`), y
  los ítems cuyo contenido cambió pierden su revisión y vuelven a pendiente
  (`reviews_reset[]`); las revisiones de ítems sin cambios se conservan. Una
  instantánea de chat ausente conserva la anterior.
- `fix` exige `edited_item` (mismo `id`, válido con el mismo esquema); `correct`
  y `discard` lo prohíben. `reviewed_at` guarda la primera decisión.
- Exportación: `correct` → `source: validated_by_staff`, `validated: true`;
  `fix` → ítem corregido con lo mismo; `discard` → omitido; pendiente → sin
  cambios. Sin revisiones, el export es idéntico byte a byte al archivo importado.
- Las revisiones solo se guardan con `POST` (sin `PUT`): el proxy de `apps/web`
  solo reenvía GET/POST/PATCH/DELETE a `/api/admin/*`.
- Capas: `domain/evaluation.py`, `services/evaluation.py` (`EvalService`,
  puerto `EvalRepository`), `infra/d1_eval.py`, `api/evaluation.py`.

## Configuración (env del Worker)

| Variable | Default | Uso |
| --- | --- | --- |
| `LOG_LEVEL` | `INFO` | DEBUG/INFO/WARNING/ERROR/CRITICAL exactos; otro valor falla al componer |
| `EXPOSE_DOCS` | `false` | Expone `/docs`, `/redoc`, `/openapi.json` |
| `RAG_BASE_URL` | `https://rag.internal` | Base de las URLs del service binding |
| `RAG_RETRIEVAL_TIMEOUT_SECONDS` | `10` | Timeout de `/retrieval/query` |
| `RAG_ANSWER_TIMEOUT_SECONDS` | `45` | Timeout de `/chat`: cubre retrieval + LLM |
| `ADMIN_TOKEN` | sin valor | **Secret** de Wrangler; sin él `/admin/*` responde 503 |
| `ADMIN_MAX_UPLOAD_BYTES` | `26214400` | Límite del PDF subido (≤ 50 MB: la ingesta rechaza PDFs mayores) |
| `RATE_LIMIT_SALT` | `unitropico-rate-limit-v1` | **Secret** opcional: salt del hash de la IP usado como clave del limitador |
| `RATE_LIMIT_REQUIRED` | `false` | `true`: limitador ausente o fallido → 503 (fail-closed) en vez de dejar pasar |
| `INTERACTION_LOG_ENABLED` | `true` | Interruptor del registro de uso; `false`: sin fila ni `X-Interaction-Id` |
| `RETENTION_DAYS` | `180` | 30..365; purga de interacciones y valoraciones |
| `FAQ_WINDOW_DAYS` | `90` | Ventana de estadísticas y frescura de FAQ (7..365) |
| `FAQ_MIN_COUNT` / `FAQ_MIN_CLIENTS` | `3` / `3` | Umbrales de candidata (preguntas / preguntantes distintos) |
| `FAQ_MIN_ANSWERED_RATE` | `0.6` | Tasa mínima de respuesta (0..1) |
| `FAQ_MIN_PUBLIC` / `FAQ_MAX_PUBLIC` | `6` / `12` | Relleno con semillas / tamaño máximo de la lista pública |
| `FAQ_MAX_GROUPS` | `300` | Grupos considerados por ejecución |
| `FAQ_PUBLISH_MODE` | `auto` | `auto` o `review`; también se acepta el alias `FAQ_PUBLICATION_MODE` (gana `FAQ_PUBLISH_MODE`) |
| `PRIVACY_CONTROLLER` | `Unitrópico – Bienestar Universitario` | Responsable mostrado en `GET /faq` |
| `PRIVACY_CONTACT_EMAIL` | vacío | Correo de contacto; vacío → `null` |
| `PRIVACY_POLICY_URL` | vacío | URL `https://` de la política de datos; vacío → `null` |

El secret se crea con `wrangler secret put ADMIN_TOKEN` (no ejecutado; requiere
login y el Worker desplegado). Para desarrollo local, en `.dev.vars` (ignorado
por Git). Los secretos del proveedor LLM viven en `apps/rag`.

Bindings (`wrangler.jsonc`): `RAG` (service binding), `DB` (D1 `unitropico`,
`migrations_dir: ../../infra/d1/migrations`; **`database_id` es un placeholder**
`REPLACE_WITH_D1_DATABASE_ID` hasta crear la base), `DOCUMENTS` (R2
`unitropico-documents`) e `INGESTION` (Workflow `ingestion`, clase
`IngestionWorkflow`, script `unitropico-ingestion`), `CHAT_LIMITER`,
`RETRIEVAL_LIMITER`, `ADMIN_AUTH_LIMITER` y `FEEDBACK_LIMITER` (Rate Limiting,
ver abajo). Además: `triggers.crons ["17 */6 * * *"]`, `vars` con los valores
de uso por defecto, `observability {enabled: true, head_sampling_rate: 1}`
(Workers Logs) y `preview_urls: false`. Claves verificadas contra
`config-schema.json` de Wrangler 4.165.0 (cache npx local; el archivo valida
con `jsonschema` contra ese esquema).

Logging: el logger `unitropico_api` registra fallos de upstream con ruta y tipo
de error/estado (`route=answer reason=TimeoutError`), nunca la pregunta, el
historial, el cuerpo ni textos de evidencia.

## Rate limiting de rutas públicas

Contexto: chat público sin autenticación (~100 consultas/día, ~10 usuarios
simultáneos) y cada `/chat` cuesta una llamada al LLM (ARQUITECTURA.md §6).

| Binding | Ruta | Cuota por defecto | `namespace_id` |
| --- | --- | --- | --- |
| `CHAT_LIMITER` | `POST /chat` | 20 peticiones / 60 s por cliente | `"1001"` |
| `RETRIEVAL_LIMITER` | `POST /retrieval/query` | 30 peticiones / 60 s por cliente | `"1002"` |
| `ADMIN_AUTH_LIMITER` | `/admin/*`, solo intentos fallidos (401) | 10 / 60 s por cliente | `"1003"` |
| `FEEDBACK_LIMITER` | `POST /feedback` | 30 peticiones / 60 s por cliente | `"1004"` |

Trade-off del NAT de campus: el chat sube de 10 a 20 por minuto porque muchos
estudiantes pueden compartir una IP pública; si aparecen 429 legítimos, ajustar
`limit` en `wrangler.jsonc`.

`ADMIN_AUTH_LIMITER` solo se consulta cuando la autenticación temprana de
`/admin/*` falla (401). Al excederse responde 429 `rate_limited` con
`Retry-After: 60`. Es fail-open con un WARNING en el log; los 503
(`admin_disabled`) y los 413/411 no cuentan. Las peticiones admin autenticadas
no pasan por ningún limitador.

**Cambiar la cuota**: editar `ratelimits[].simple` en `wrangler.jsonc`
(`limit` entero; `period` solo admite **10 o 60** segundos según el esquema de
Wrangler 4.165.0 y la documentación) y redesplegar; el código no conoce los
valores. `namespace_id` es una cadena con un entero positivo **único en la
cuenta** (dos bindings con el mismo id comparten contadores, incluso entre
Workers): revisar que `1001`/`1002`/`1003`/`1004` no estén en uso antes de desplegar.
`Retry-After` es fijo a 60 (el periodo máximo); si se usa `period: 10` sigue
siendo una cota superior válida.

**Diseño** (capas como el resto del API):
- `services/rate_limit.py`: puerto `RateLimiter` (`Protocol`, `async allow(key) -> bool`,
  lanza `RateLimiterUnavailable`), `client_key` y `RateLimitGuard` (política
  fail-open/fail-closed; recibe salt y flag como valores, no `Settings`).
- `infra/rate_limit.py`: `WorkersRateLimiter(provider)` llama
  `await binding.limit(key=...)` (el wrapper del SDK 1.9.6 convierte los kwargs
  en el objeto de opciones `{key}` y el resultado `{success}` a dict; también se
  acepta acceso por atributo). Sin binding → `BindingMissing`; excepción del
  binding → nombre del tipo; `success` no booleano → `InvalidResult`.
- `api/rate_limit.py`: dependencia FastAPI añadida a las dos rutas, manejador del
  429 y chequeo temprano de tamaño. `main.py` compone; `worker.py` pasa
  `WorkersRateLimiter(lambda: request_binding("CHAT_LIMITER" | "RETRIEVAL_LIMITER"))`.
- El límite se evalúa como dependencia de la ruta: antes del servicio y por tanto
  **antes de llamar al RAG/LLM** (también antes de la validación del cuerpo: un
  cliente sobre la cuota recibe 429 aunque el JSON sea inválido). `/health` y
  `/docs` no se limitan; en `/admin/*` solo cuentan los 401 (`ADMIN_AUTH_LIMITER`).

**Clave del cliente**: HMAC-SHA256 (sal `RATE_LIMIT_SALT`), truncado a 32 hex,
de `CF-Connecting-IP` (la pone Cloudflare con la IP del cliente) normalizada:
- IPv4: la IP completa.
- IPv6: el prefijo /64 (un cliente suele controlar un /64 entero).
- IPv4-mapped (`::ffff:a.b.c.d`) se trata como IPv4; si falta o es inválida, la
  clave es `anonymous`.

El salt es el secret
`RATE_LIMIT_SALT` o, si falta/está vacío, el valor por defecto documentado
`unitropico-rate-limit-v1` (no es secreto: solo evita pasar IPs en claro al
limitador). Sin cabecera (desarrollo local) todos comparten la cuota de
`anonymous`. La IP y la clave **nunca se registran**: los logs son
`rate limited route=chat` (INFO) y `rate limiter unavailable route=... reason=...
fail=open|closed` (WARNING). Limitaciones conocidas: Cloudflare desaconseja
claves por IP porque NAT/redes móviles/proxys comparten IP (un campus detrás de
una sola IP compartiría cuota; subir `limit` si ocurre); a falta de cuentas de
usuario es el único identificador estable disponible.

**Proxy desde la web**: si `apps/web` reenvía la petición por service binding,
debe **preservar `CF-Connecting-IP`** (reenviar el `Request` original o copiar
la cabecera). Si no, todas las peticiones compartirían una clave (`anonymous` o
la IP del Worker: en subrequests entre zonas Cloudflare la sustituye por
`2a06:98c0:3600::103`). Con `workers_dev: false` y sin ruta pública el API solo
es alcanzable por service binding, así que la cabecera la controla la web.

**Fallo del limitador**: por defecto **fail-open** con WARNING (un fallo o la
ausencia del binding no debe tumbar el chat; el coste queda acotado por el bajo
tráfico y el timeout del RAG). Con `RATE_LIMIT_REQUIRED=true`, **fail-closed**:
503 con el cuerpo propio de cada ruta (`/chat`: `{"status":"unavailable",
"referral":...}`; `/retrieval/query`: `{"status":"unavailable","evidence":[]}`),
sin llamar al RAG. Ese flag también cierra las rutas si `create_app` se compone
sin limitadores.

**Tamaño del cuerpo**: `ChatRequest` ya limita `question` ≤ 500 y `history`
≤ 6 × 2000 code points, pero esa validación ocurre después de que el puente
ASGI haya leído todo el cuerpo. Por eso `Default.fetch` aplica
`early_public_body_rejection` junto a `early_upload_rejection`: `POST /chat` y
`POST /retrieval/query` con `Content-Length` > 64 KiB → 413; sin
`Content-Length` (o inválido) con `Transfer-Encoding: chunked` → 411. Sin
ninguna de las dos cabeceras se deja pasar (cuerpo vacío → 422). 64 KiB cubre un
historial máximo en UTF-8 (~50 KB en el peor caso); un cliente que escape todo a
`\uXXXX` con emojis podría superarlo, caso que se acepta.

**Semántica del binding** (documentación oficial): el límite es **por
ubicación** de Cloudflare (cada PoP cuenta por separado), los contadores son
**eventualmente consistentes** y la cuota es **aproximada** (puede superarse
mientras se sincroniza); un límite estricto global requeriría Durable Objects.
Una petición rechazada no incrementa el contador. El binding no aparece en el
dashboard: observar los 429 en Workers Logs. Estado: estable (GA) desde
2025-09-19. En `wrangler dev --local`, Miniflare de Wrangler 4.165.0 incluye una
emulación (`miniflare/dist/src/workers/ratelimit/`, contador por ventana fija en
un Durable Object local; valida que las opciones solo sean
`key|limit|period|delta` y `period` ∈ {10, 60}), leída en el código de la cache
npx, **no ejecutada**.

Fuentes consultadas:
- https://developers.cloudflare.com/workers/runtime-apis/bindings/rate-limit/
- https://developers.cloudflare.com/changelog/2025-09-19-ratelimit-workers-ga/
- https://developers.cloudflare.com/fundamentals/reference/http-headers/
  (`CF-Connecting-IP` y su valor en subrequests de Workers)
- `config-schema.json` de Wrangler 4.165.0 (`ratelimits`: `name`,
  `namespace_id`, `simple.{limit, period ∈ {10, 60}}`, sin propiedades extra) y
  `workers/rpc.py` del SDK 1.9.6 (`Ratelimit` está en `_EnvWrapper._BINDING_TYPES`,
  se envuelve con `_BindingWrapper`).

**No verificado**: el binding real en Cloudflare y en `pywrangler dev --local`
(solo dobles en CPython), la conversión real de `limit(key=...)` en Pyodide, la
disponibilidad/precio por plan (la documentación no lo indica), que el puente
ASGI no lea el cuerpo cuando el Worker responde antes, y la presencia de
`CF-Connecting-IP` al llegar por service binding desde la web.

## Workers

Los SDK `workers-py==1.17.9` y `workers-runtime-sdk==1.9.6` están en el grupo
`dev`. `src/worker.py` exporta `Default(WorkerEntrypoint)`: compone una vez por
isolate (lazy) Settings (desde las variables del `env`) y la app FastAPI,
envuelta en `RequestEnvMiddleware`. `asgi.fetch` coloca el `env` de la petición
en `scope["env"]`; el middleware lo expone en un `ContextVar` y
`RequestScopedRagClient` resuelve `env.RAG` por llamada (sin binding:
`UpstreamUnavailable`, es decir 503). Los adaptadores admin reciben
`lambda: request_binding("DB" | "DOCUMENTS" | "INGESTION")` y fallan cerrados
(503) si el binding falta. Solo este bridge importa el SDK.

`wrangler.jsonc` conserva `2026-11-08`, `python_workers`, `workers_dev: false` y
`services: [{"binding":"RAG","service":"unitropico-rag"}]`, y añade D1, R2 y
Workflow y los dos `ratelimits` (ver Configuración). Es JSON sin comentarios (lo lee un test). No despliega.

`RagServiceBindingClient(binding, *, base_url, retrieval_timeout, answer_timeout)`
hace un único `await binding.fetch` (POST JSON) por llamada, sin retries ni HTTPX.
`ServiceBinding` es un `Protocol`. Fallos de transporte, timeout, status no entero
o no-2xx lanzan `UpstreamUnavailable(reason, referral=None)`; JSON no decodificable
lanza `MalformedUpstream`. El `except Exception` solo envuelve `binding.fetch`,
porque las excepciones JS no comparten base.

**Compatibilidad con apps/rag**: `RagServiceBindingClient(binding)` sigue
aceptando un solo argumento. `apps/rag/tests/test_api_integration.py` espera
evidencia con `page` (formato antiguo) y que no se emita ningún log en fallo, lo
cual contradice el formato nuevo y el logging de fallos de upstream; hay que
actualizarla.

Herramientas observadas durante la preparación: Node **24.15.0**, npm **11.12.1**,
Wrangler **4.158.0**, workerd **1.20261104.1** (metadatos del paquete instalado).
Wrangler requiere Node >=22. Pywrangler invoca `npx --yes wrangler`, por lo que
su versión efectiva depende del entorno/cache npm y no queda fijada en uv.lock.
El código instalado de pywrangler 1.17.9 fija ese comando y no ofrece una opción
pequeña de configuración para seleccionar Wrangler 4.158.0. No se añadieron
package.json, parches del SDK ni herramientas alternativas; comprobar la versión
efectiva antes de repetir la PoC.

Workers-py 1.17.9 requiere uv >=**0.13.4** para preparar Pyodide y Wrangler
>=**4.127.1**. Se verificó usando uv **0.13.7** aislado mediante uvx, sin
actualizar el uv global **0.13.0**. Desde `apps/api`:

```sh
uvx --from uv==0.13.7 uv --version
uv sync --locked --group dev
uv run pywrangler --version
uv run pywrangler --help
WRANGLER_SEND_METRICS=false uvx --from uv==0.13.7 uv run pywrangler dev --local --ip 127.0.0.1 --port 8787
```

El último comando histórico mantiene un servidor: no se ejecutó para este
transporte. Para una futura prueba API→RAG, el operador deberá disponer de ambos
Workers en desarrollo local y enlazar el nombre exacto `unitropico-rag`.
Usar únicamente Wrangler ya disponible en cache y modo local; el wrapper
pywrangler sincroniza dependencias e invoca `npx --yes`, así que no garantiza
una ejecución offline. No se verificó aquí un comando de arranque multiworker.
Sin login, tokens, `--remote` ni deploy. La prueba anterior consistió en probar
`GET http://127.0.0.1:8787/health` (200) y `/missing` (404), y detenerlo al terminar.
No requiere Uvicorn ni un cliente HTTP Python adicional.

La PoC fue ejecutada por el operador padre: `/health` devolvió **200** con
`{"status":"ok"}` y `/missing` **404** con `{"detail":"Not Found"}`. El job local
terminó con exit 0 en 14 segundos. El builder Pyodide utilizó Python **3.14.2**;
el host de pruebas CPython utilizó **3.14.6**. Son verificaciones distintas.

Pywrangler prepara `.venv-workers/`, `python_modules/` y estado `.wrangler/`
(ignorados por Git y excluidos explícitamente mediante `tool.ruff.extend-exclude`,
también en copias autónomas sin `.git`).
Se conserva **pylock.toml** como evidencia reproducible, sin ignorarlo:

- **uv.lock** fija dependencias de aplicación y desarrollo para el host CPython.
- **pylock.toml** fija la resolución para Pyodide/WASM, con URLs y hashes de
  wheels. Contiene FastAPI **0.162.2**, Pydantic **2.14.3**, pydantic-core
  **2.50.4** con wheel `cp314-cp314-pyemscripten_2026_0_wasm32`, y
  workers-runtime-sdk **1.9.6**.

No son locks intercambiables. Pywrangler resuelve automáticamente el SDK y
reutiliza pylock.toml como restricciones en siguientes resoluciones; revisar
sus cambios, especialmente tras regenerarlo o solicitar una actualización.
El pin del grupo dev por sí solo no fija el SDK del runtime.

## Límites de este entregable

**Probado únicamente en Workers local (workerd), no en Cloudflare remoto.**
La PoC anterior verifica el bootstrap y dos rutas HTTP, no el transporte
API→RAG nuevo ni la compatibilidad de dependencias futuras. El transporte solo
se verificó mediante pruebas deterministas ASGI con binding de test; falta la
prueba funcional con ambos Workers locales. No hubo login, deploy ni creación
de recursos remotos. Ingesta, OCR, frontend, generación LLM y publicación de
corpus quedan fuera de este cambio.

**Admin**: probado solo con dobles en memoria. El adaptador D1 se ejecuta contra
sqlite3 con todas las migraciones reales de `infra/d1/migrations` en orden (triggers,
CHECK y UNIQUE reales), imitando la forma `{"results": [...]}` de D1. No se ha
verificado en workerd ni contra bindings reales: la conversión de `bytes` a
`Uint8Array` en `R2.put`, los kwargs como objeto de opciones, el texto exacto de
los errores de D1/Workflow (se detectan por subcadena: códigos de trigger,
`UNIQUE/CHECK/FOREIGN KEY constraint failed`, `already_exists`, `not_found`) y
`RETURNING` en D1.
