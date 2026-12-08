# Estado de implementación

Estado ACTUAL y compacto para retomar el proyecto. Fuente de intención: `ARQUITECTURA.md`. Este archivo prevalece sobre cualquier "estado observado" de otros documentos. El detalle de cada contrato y componente está en el README de su proyecto. Última actualización: 2026-12-07.

## 0. Cómo trabajar en este proyecto (OBLIGATORIO)

- **El agente principal NUNCA implementa.** Siempre delega en subagentes: Opus para investigación, implementación compleja y revisiones críticas; Sonnet para tareas sencillas o moderadas. Cada subagente recibe propiedad EXCLUSIVA de archivos y criterios de aceptación. El principal solo define tareas y contratos, revisa diffs, ejecuta verificaciones e integra. Informes breves; esperar informes antes de depender de ellos. Python siempre con `uv`.
- **Commits**: en inglés, cortos, `git commit -s -S`, sin Co-Authored-By. El usuario desbloquea GPG en su terminal: `export GPG_TTY=$(tty); echo test | gpg --clearsign -u DAC79F37ECE1197C >/dev/null`.
- **Memoria**: guardar decisiones y estado importantes en Engram: `engram save … --project agente-conversacional-unitropico`.
- **Límites**: no leer `.env`; no gastos, despliegues, migraciones remotas ni borrado de datos sin autorización expresa. No inventar IDs de modelo, métricas ni afirmar MVP terminado. Código y documentos locales son la fuente de verdad.
- **Ejecutar comandos en la terminal del usuario**: `hc send` NO sirve para shells (envuelve en `<hc …>`). Usar `hc keys t21 b a s h space a z p . s h enter` con un envoltorio `azp.sh` en la raíz (script con `exec bash <ruta real>`, no symlink) y leer solo logs, NUNCA la pantalla (puede contener claves). Borrar `azp.sh` al terminar.

## 1. Traspaso actual

- Último commit: `be19709` en `main` (árbol limpio). La ronda OCR/Azure y las semillas ya están commiteadas; `.artifacts/` y `documents/` NO están en git: respaldarlos. **No commitear `evaluations/rag/reports/`** (salidas de humo). Limitación conocida: `workers/ingestion/services/tables.py` descarta `<caption>`.
- **EN PRODUCCIÓN (2026-12-07/08)** en https://unitropico.michaellan.dev (Custom Domain de `unitropico-web`; `workers.dev` sigue activo hasta proteger `/admin`). Detalle, ids y versiones en `docs/DEPLOYED.md`. Versiones: api `4d5dde1d`, rag `a5061411`, ingestion `19c2768f`, web `b6aeb103` (redesplegada tras corregir los iconos empaquetados). D1 `unitropico` con migraciones 0001 y 0002; R2; Vectorize `unitropico-chunks-1536` con 436 vectores. Los 7 documentos reprocesados con embeddings con contexto de documento y **publicados**; vigencia `effective_from` registrada en Res. CBU 002/2025 (2025-10-27) y 001/2026 (2026-08-04).
- **Novedades de esta ronda** (commits `97d622a`..`be19709`): registro de preguntas anonimizadas, valoraciones (`POST /feedback`), FAQ dinámica con auto-publicación y gestión admin, `GET /sources/{id}` (PDF de las fuentes), analítica admin, mejoras de recuperación/small talk/prompt, embeddings con contexto de documento, web con FAQ/feedback/fuentes/analítica. Detalle en los README de cada app.
- **Calidad en producción** (auditorías manuales de chat, 45 consultas; no es evaluación con dataset validado): 72,5 % buenas antes del despliegue y 82,5 % después; small talk 0/2 -> 2/2; fuera de alcance 3/3; latencia p50 4,1 s, p90 7,6 s. Quedan fallos conocidos (consultas telegráficas como "requisitos renta joven", "descuento en matrícula", "becas?") ya anotados como candidatas de regresión `col-009..011` en el dataset. Hay una segunda ronda de mejoras del RAG en curso, **no desplegada**.
- Costes: Workers Paid (5 USD/mes) activo; el excedente se cobra. Autonomía: sin preguntas rutinarias; consultar solo gasto por encima de Workers Paid.
- **Siguiente para el usuario**: ver §6.

## 2. Estado por componente

| Componente | Estado | Qué hace | NO verificado |
|---|---|---|---|
| `apps/web` | Desplegado | Chat público (Vue 3 + Nuxt UI) con FAQ dinámica, valoraciones, texto plano, citas con enlace al PDF, reintentar; panel `/admin/` (revisión de texto, correcciones, sustituciones, FAQ y analítica); Worker `unitropico-web` (Static Assets + proxy `/api/*`, CSP); mobile first y PWA | Dispositivos iOS/Android reales |
| `apps/api` | Desplegado | `/health`, `/chat` (proxy al RAG por service binding, registro anonimizado), `/faq`, `/feedback`, `/sources/{id}`, `/admin/*` (Bearer `ADMIN_TOKEN`; documentos, FAQ, analítica), rate limiting, cron de mantenimiento | Colisión de `namespace_id` 1001-1004 con otros proyectos de la cuenta |
| `apps/rag` | Desplegado | `/answer` y `/retrieval/query`: híbrido D1 FTS5 + Vectorize (RRF k=60), generación con citas literales validadas, small talk y abstención | Calidad medida con dataset validado |
| `workers/ingestion` | Desplegado | Workflow: mark_processing -> ocr (reutiliza R2) -> chunk -> embed (con contexto de documento) -> index -> finalize; nunca publica | Firecrawl desde el Worker (no se llamó: caché R2) |
| `infra/d1` | Desplegado | Migraciones 0001-0002, FTS5, estados, correcciones/sustituciones, analítica y FAQ | |
| `infra/vectorize` | Desplegado | Índice `unitropico-chunks-1536`, cosine, 436 vectores | |
| `evaluations/ocr` | Activo | Pilotos, auditoría visual de 216 páginas, OCR selectivo Firecrawl, pilotos Azure y plan final de fuentes | Revisión humana de las páginas (ver §5) |
| `evaluations/rag` | Implementado, **sin resultados** | Harness (Recall@k, MRR, nDCG, abstención, citas, latencia); 66 preguntas candidatas SIN validar | Dataset validado; ejecución del harness |
| CI | 7 workflows | `web`, `api`, `rag`, `ingestion`, `evaluations`, `evaluations-rag`, `integration`; sin despliegue ni secrets | Estado en GitHub no revisado (no hay push de los últimos commits verificado) |

Despliegue manual (sin CI/CD). Verificación de producción: smoke tests del 2026-12-08 en `docs/DEPLOYED.md` (chat respondido con citas, feedback, fuentes, admin, FAQ). Suites locales: Ruff + pytest/node:test verdes (conteos en cada README).

## 3. Decisiones vigentes

### Stack y arquitectura
- Monorepo de proyectos autónomos: sin pyproject/workspace/package.json raíz, sin contratos generados (tipos manuales por app). Sin despliegues automáticos desde CI.
- Python 3.14 con uv (el `python3` del sistema es 3.12; usar el CPython 3.14 de uv), FastAPI, Pydantic 2.14.3, Ruff 0.17.4, pytest 9.2.0. `pywrangler` exige uv ≥ 0.13.4: `uvx --from uv==0.13.7` (0.13.9 en el README de ingesta), aislado, sin actualizar el global. API, RAG e ingesta son Cloudflare Python Workers (`uv.lock` host + `pylock.toml` WASM); flag `python_workers`; workers-py 1.17.9 / runtime SDK 1.9.6. La ingesta no usa FastAPI; FastAPI 0.162.2 en API/RAG.
- Settings solo en la composición (`main.py`/`worker.py`); puertos con Protocol; docstrings en todo.
- Web: Vue 3.5.45, Vite 8.3.6, plugin-vue 6.0.10, Nuxt UI 4.12.0 standalone, Tailwind 4.3.5, TS 6.0.3 (typescript-eslint exige <6.1; NO TS 7), vue-tsc 3.3.14, ESLint 10.14.0, pnpm. Sin Router, Pinia, cliente HTTP externo ni framework de tests adicional (node:test). Node 24.15.0 / pnpm 12.18.0.
- LangChain opción B (`docs/research/langchain-evaluation.md`): `langchain-core` 1.8.3 con adaptadores propios; sin langgraph, langchain-openai, classic, community ni text-splitters.

### Decisiones del usuario
- Generador `openai/gpt-6-luna` y embeddings `openai/text-embedding-3-small` (1536 dims) vía Vercel AI Gateway (inferencia y embeddings verificados en producción).
- Respuestas en texto plano; chat con sidebar de FAQ; auth admin por token secreto en la API; web mobile first e instalable (PWA sin dependencias, SW propio que nunca cachea `/api`); ingesta con Python Worker + Cloudflare Workflow.
- Plan Workers Paid activo. Publicación siempre manual.
- Privacidad (2026-12-07): se registran en D1 solo preguntas anonimizadas (sin IP ni respuesta; limpieza de datos personales; hash seudónimo diario de cliente y hash de sesión de pestaña), retención 180 días; no se guardan conversaciones ni respuestas. FAQ con auto-publicación (>=3 consultas de >=3 usuarios distintos y >=60 % respondidas; el admin puede ocultar, fijar, editar y fusionar). Responsable configurable, por defecto "Unitrópico – Bienestar Universitario"; correo y URL de política pendientes de la institución.

### Decisiones de datos
- Vectorize: id = `chunks.id` (`{sha16(version_id‖chunker_version)}:{ordinal:04d}:{sha12(text)}`); upsert por el Workflow; publicar/despublicar solo cambia D1 (el RAG revalida siempre); `deleteByIds` al reprocesar. OCR y embeddings persistidos en R2.
- Publicar: `ready`/`unpublished` → `published` con `requires_review=0`; no exige embeddings en todos los chunks. Convocatorias vencidas se recuperan con su vigencia y el modelo debe advertirlo. `supersedes_version_id` 1:1.
- `source_r2_key = raw/{sha256}.pdf` UNIQUE global (409 `source_registered_elsewhere`). En D1, `meta.changes` incluye filas de triggers: no comparar con `== 1`.
- Todo OCR requiere revisión humana antes de publicar (Firecrawl y Azure alteran o inventan contenido).

## 4. Contratos (detalle en el README de la app)

- **/answer (RAG) y /chat (API) v1**: `{question 1..500, history? ≤6}` → `{status answered|abstained, answer, reason, citations[], referral}`; `answered` ⇒ ≥1 cita y `reason` null; `abstained` ⇒ sin respuesta/citas, con `reason` y `referral`; 503 `unavailable`, 502 RAG inválido, 422; metadatos de cita solo desde D1, quote literal ≥12 caracteres. `usage` no es parte de v1 (medir costo exigiría v2). Detalle: `apps/rag/README.md`, `apps/api/README.md`.
- **Admin v1** (`/admin/*`, Bearer `ADMIN_TOKEN`; 503 `admin_disabled`, 401, 503 `storage_unavailable`): uploads (PDF ≤ 25 MB), documentos/versiones, PATCH, publish/unpublish/reprocess (409 `ingestion_in_progress`), chunks. Payload del Workflow `{version_id, document_id, source_r2_key, source_sha256}`. Detalle: `apps/api/README.md`.
- **Correcciones literales**: por versión y página, `find_text` debe aparecer exactamente una vez; se aplican al reprocesar (paso `chunk`) sin repetir OCR; `corrections_dirty` bloquea revisar/publicar (409 `corrections_pending`) hasta reprocesar; tope 100 activas por versión; `Cf` → 422. Detalle: `apps/api/README.md`, `workers/ingestion/README.md`.
- **Sustitución de página**: D1 `page_overrides` (una activa por versión/página, ≤ 20000 caracteres), aplicada en `chunk` antes de las correcciones; `GET /admin/versions/{id}/pages?page=N` y CRUD `page-overrides`; mismo bloqueo `corrections_dirty`. Detalle: `apps/api/README.md`, `workers/ingestion/README.md`.
- **Rate limiting** (API): bindings `CHAT_LIMITER` 20/60 s, `RETRIEVAL_LIMITER` 30/60 s, `ADMIN_AUTH_LIMITER` 10/60 s (solo 401), `FEEDBACK_LIMITER` 30/60 s, clave HMAC de IP (`RATE_LIMIT_SALT`), 429 `rate_limited` con `Retry-After: 60`, fail-open salvo `RATE_LIMIT_REQUIRED=true`; cuerpos > 64 KiB rechazados pronto. Bindings desplegados; no se pudo comprobar que `namespace_id` 1001-1004 estén libres en la cuenta. Detalle: `apps/api/README.md`.
- **Pendiente de comprobar**: en workerd real que el puente ASGI no lee el cuerpo cuando se responde antes (rechazo temprano de uploads).

## 5. OCR y corpus

- 7 PDF en `documents/documentos_bienestar/` (ignorado por Git), 216 páginas. Hay contradicciones reales útiles para evaluación: Res. CBU 002-2025 (25 días hábiles vs calendario), Jóvenes en Paz (Res. 00137 vs Documento Técnico), grupos Sisbén (Documento Técnico vs Res. CBU 002-2025). No existen FAQs institucionales verificadas.
- **Plan final de fuentes (216 páginas)**: 110 reutilizables (102 pdftotext + 8 Firecrawl previo) + 34 Firecrawl lotes 01–03 + 7 Azure piloto + 65 Azure v2. **120 correcciones literales obligatorias en 59 páginas** (21 opcionales cosméticas) y **1 sustitución de página** (Documento Técnico p54, diagrama de Insumos; BPIN corregido a 202300000000204). Incluye Res. 00137 p18 ("igual o superior a 3.0") y releer Res. CBU p3 tras sus 17 correcciones. Evidencia: `evaluations/ocr/reports/alt-ocr-v2-audit.{md,json}` (`final_source_plan`), `alt-ocr-pilot-v1-comparison.*`, `selective-ocr-v1-audit.*`, `extraction-quality-audit.*`; rationale de proveedores en `docs/research/ocr-alternatives.md`.
- **Gasto OCR**: Firecrawl 67 créditos consumidos de 106+22 autorizados; no hace falta más (lotes 04–07 sin enviar y descartados). Azure Document Intelligence F0 (`unitropico-ocr`, westus2): 79 páginas de las 500/mes gratuitas.
- **Salvaguardas Firecrawl vigentes** (detalle en `evaluations/ocr/README.md`): NUNCA reenviar `send`, borrar ledger/`execution/` ni regenerar lotes; los scripts `pilot.py`, `remaining_send.py`, `selective_send.py` y `alt_ocr.py send` hacen llamadas de pago y solo los ejecuta el usuario con su clave.
- **Por verificar por humanos**: DT p54 (transcripción del diagrama de Insumos; verificación obligatoria), las páginas con correcciones, comparación final contra los originales antes de publicar, y política de publicación del OCR revisado.

## 6. Pendientes y bloqueos

**Usuario**:
1. Privacidad: correo de contacto y URL de política (institución) y revisión legal por el oficial de protección de datos.
2. Cloudflare Access sobre `/admin/*` y después `workers_dev: false` en `apps/web`.
3. Verificación humana de DT p54 (`page_overrides.json`); si es correcta, registrar la sustitución y reprocesar.
4. Validar el dataset de evaluación y congelar el split test; ejecutar el harness para las métricas de la tesis.
5. Tras la evaluación offline, considerar `GENERATION_REASONING_EFFORT=medium`.
6. Revisión humana continua del OCR publicado; FAQs institucionales verificadas.

**Agentes**: desplegar la segunda ronda de mejoras del RAG (cuando esté lista y probada); completar y ejecutar la evaluación; revisar la FAQ auto-publicada.

## 7. Referencias

- `ARQUITECTURA.md` — intención del usuario (no modificar sin su orden).
- `docs/DEPLOYMENT.md` — runbook de despliegue (orden, recursos, secretos, dry-run).
- `docs/research/langchain-evaluation.md` — compatibilidad de LangChain en Workers y opción B.
- `docs/research/python-workflows-bindings.md` — Workflows Python, bindings D1/R2/Vectorize, límites.
- `docs/research/ocr-alternatives.md` — comparativa de OCR y justificación de Azure.
- `apps/{api,rag,web}/README.md`, `workers/ingestion/README.md` — contratos, configuración y pruebas de cada proyecto.
- `infra/README.md`, `infra/d1/queries.md`, `infra/vectorize/README.md` — esquema D1, consultas canónicas y diseño de Vectorize.
- `evaluations/ocr/README.md` y `evaluations/ocr/reports/` — herramientas y evidencia del OCR; `evaluations/rag/README.md` — harness y dataset.
