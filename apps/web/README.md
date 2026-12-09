# Web · Unitrópico

Chat del **Asistente de Fomento Socioeconómico** de Bienestar Universitario.
Vue 3.5 + Vite 8 + TypeScript 6 + Nuxt UI 4.12 en modo standalone (sin Nuxt).
Envía preguntas a `POST /api/chat` (contrato v1.1, `docs/IMPLEMENTATION_STATUS.md`
sección 4, con cabeceras de metadatos) y muestra respuestas en texto plano con
citas agrupadas y enlace al PDF, abstenciones con texto según el motivo y la
derivación del backend, valoración útil/no útil y errores con «Reintentar». No incluyas
datos personales.

## Estado

- Hecho: chat con conversación por pestaña (`sessionStorage`), «Nueva
  conversación», preguntas frecuentes dinámicas (`GET /api/faq`, con respaldo
  estático), estado vacío con sugerencias, citas agrupadas por documento con
  enlace al PDF en la página citada, copiar respuesta, enlaces clicables,
  valoración útil/no útil con motivos fijos, abstención según motivo, saludo local sin
  API, aviso de privacidad (Ley 1581) con exclusión del registro, 503/errores
  con reintento, cancelación, accesibilidad, **mobile first** e **instalable (PWA)**.
- Las preguntas frecuentes vienen de la API (uso real + curación en el panel +
  semillas). Si `/api/faq` falla, se usa `src/data/faq.ts` (8 preguntas que el
  corpus publicado responde: alimentación 2026-1, Renta Joven, Política de Bienestar).
- Almacenamiento (solo en `src/lib/chat-storage.ts`, comprobado por test):
  `sessionStorage` para la conversación (`unitropico.chat.v1`, últimos 40
  mensajes) y el id de sesión de la pestaña (`unitropico.session.v1`, UUID v4);
  `localStorage` solo para la preferencia «No guardar mis preguntas»
  (`unitropico.log-off.v1`). Sin cookies (`UDashboardGroup` con `:persistent="false"`).
- Sin Router, Pinia, cliente HTTP, Markdown, framework de tests ni paquete de iconos propio (solo la colección lucide empaquetada).

## Ejecutar con la API local

Node 24.15.0 y pnpm 12.18.0. Desde `apps/web/`:

```sh
pnpm install --frozen-lockfile
pnpm dev          # http://localhost:5173
```

Vite reenvía `/api/*` a `http://127.0.0.1:8787/*` (quita `/api`) **solo en
desarrollo**; levanta la API en ese puerto (ver `apps/api/README.md`). Sin API, el
proxy responde 502 sin cuerpo JSON y la UI muestra «No se pudo completar la
consulta» con «Reintentar». En producción el mismo papel lo cumple el Worker de
la web (ver «Despliegue»).

Controles (los mismos que ejecuta `.github/workflows/web.yml`):

```sh
pnpm lint && pnpm typecheck && pnpm test && pnpm build
```

## Comportamiento

- **Envío único**: prompt, sugerencias del estado vacío y preguntas frecuentes
  pasan por la misma función (`ask(question, source)` en `App.vue` → `send` de
  `useChat`) con su origen: `typed`, `suggestion`, `faq`; «Reintentar» envía `retry`.
- **Cabeceras de `POST /api/chat`** (el cuerpo v1 no cambia): `X-Chat-Session`
  (UUID v4 de la pestaña), `X-Chat-Source` y `X-Chat-Log: off` si el estudiante
  activó «No guardar mis preguntas». De la respuesta se lee `X-Interaction-Id`
  (32 hex; otro valor → sin valoración).
- **Saludo local**: «hola», «gracias», «chao»… escritos en el prompt se responden
  en el navegador sin llamar a la API (`lib/small-talk.ts`, conservador: todo el
  mensaje debe ser cortesía). Muestra un saludo y 3 preguntas de ejemplo.
- **Persistencia**: cada transición se guarda en `sessionStorage`; al recargar se
  restaura la conversación (esquema validado; datos corruptos se ignoran). Una
  consulta en curso al recargar aparece como fallo con «Reintentar».
  «Nueva conversación» borra lo guardado.
- **Prompt**: Enter envía, Shift+Enter inserta salto; 1–500 code points tras
  recortar; contador desde 400; mientras se consulta, el botón pasa a «detener»
  (cancela con `AbortController`) y no se aceptan nuevas preguntas.
- **Historial enviado**: solo turnos completados (pregunta + respuesta o
  abstención; los fallos se excluyen), últimos 6 mensajes, cada uno recortado a
  2000 code points. Las abstenciones se envían con un texto fijo, no con la derivación.
- **Respuesta**: texto plano interpolado por Vue con `white-space: pre-line`
  (nunca `v-html`); URLs http(s)/www, correos y teléfonos colombianos se
  convierten en enlaces (`lib/format.ts › linkify`, `LinkifiedText.vue`; solo
  `https:`/`http:`/`mailto:`/`tel:`). Botón «Copiar respuesta» (texto + fuentes).
- **Citas**: agrupadas por versión de documento (un PDF), con páginas fusionadas
  («pp. 3–5, 9»), versión si existe, «Abrir PDF (p. N)» →
  `/api/sources/{version_id}#page=N` en pestaña nueva, y citas expandibles
  limpias (sin escapes `1\.`, negritas ni barras de tabla; duplicadas fuera).
- **Abstención según motivo** (`lib/chat-state.ts › abstentionText`):
  `small_talk` → saludo + 3 preguntas de ejemplo (sin derivación);
  `out_of_scope` → mensaje de alcance; `no_evidence`, `model_abstained`,
  `invalid_output` o desconocido → sugerir reformular + Bienestar;
  `invalid_citation` → «no pude verificar…»; `stale_source` → reenviar.
  La derivación (`referral`) se muestra debajo con enlaces.
- **Valoración** (respuestas y abstenciones con `X-Interaction-Id`): útil/no útil
  (`aria-pressed`, etiquetas «La respuesta fue útil/no fue útil»); tras «no útil»,
  motivos fijos opcionales (Incorrecta, Incompleta, No responde a mi pregunta,
  Desactualizada, Confusa, Otra; sin texto libre). Actualización optimista;
  si `POST /api/feedback` falla, vuelve al estado anterior con aviso. Revalorar
  sobrescribe. Estado anunciado por `aria-live`.
- **Privacidad**: línea bajo el prompt + botón «Privacidad» que abre
  `PrivacyNotice.vue` (datos, finalidad, conservación, responsable, derechos,
  interruptor «No guardar mis preguntas»). Responsable, contacto, política y días
  de conservación vienen del objeto `privacy` de `GET /api/faq`; contacto y
  política se ocultan si están vacíos (por defecto `data/privacy.ts`).
- **Preguntas frecuentes**: `useFaq` pide `/api/faq` (timeout 5 s, validación
  estricta, categorías desconocidas con etiqueta genérica) y, ante cualquier
  fallo, usa la lista de respaldo. Esqueleto mientras carga; nota «Basadas en las
  consultas más frecuentes» (`usage`) o «Incluye las consultas más frecuentes»
  (`mixed`); sin nota para semillas y respaldo.
- **429 `rate_limited`** (limitador de la API para `POST /chat`): muestra el
  `error.message` del servidor (recortado, ≤ 300 caracteres; si falta o no es
  válido, un texto fijo) con «Reintentar». Un 429 con cuerpo no JSON (p. ej. de
  WAF) se trata como error genérico. 411/413 de la API también son error genérico.
- **503/502 `unavailable`, red, timeout (60 s), contrato inválido, cancelación**:
  aviso con «Reintentar», que reenvía la misma pregunta sin duplicarla.
  Los mensajes de error son fijos en español y nunca exponen detalles internos.
- **Validación estricta** de la respuesta: claves exactas, invariantes
  `answered`/`abstained`, `reason` del conjunto controlado, páginas enteras ≥ 1 con
  `page_end >= page_start`. Cualquier desviación se trata como error.

## Estructura

```
src/
  App.vue                     UApp (locale es) + UDashboardGroup, skip link, useChat + useFaq
  lib/pwa.ts                  registro del service worker (solo producción)
  components/
    FaqSidebar.vue            UDashboardSidebar: título, colapsar, nueva conversación, FAQs dinámicas
    ChatPanel.vue             UDashboardPanel: encabezado, mensajes, prompt, aria-live, privacidad
    ChatEmptyState.vue        saludo, alcance, sugerencias
    AssistantMessage.vue      respuesta / abstención / error / cancelada + copiar y valorar
    CitationList.vue          fuentes agrupadas por PDF, expandibles, «Abrir PDF»
    LinkifiedText.vue         texto con enlaces (sin HTML)
    PrivacyNotice.vue         UModal del aviso de privacidad + interruptor
  composables/useChat.ts      estado reactivo persistido: send, retry, abort, reset, rate, setLogOff
  composables/useFaq.ts       GET /api/faq con respaldo; isFaq, privacy
  lib/chat-state.ts           lógica pura: historial, transiciones, mapeo, textos, valoración
  lib/chat-storage.ts         sessionStorage/localStorage (único módulo con web storage)
  lib/small-talk.ts           detección local de saludos/agradecimientos/despedidas
  lib/feedback.ts             etiquetas y textos de la valoración
  lib/format.ts               páginas, agrupación de citas, limpieza, linkify, sourceUrl
  services/http.ts            fetch nativo inyectable, timeout, errores saneados, cabeceras, 204
  services/chat.ts            POST /api/chat, cabeceras X-Chat-*, X-Interaction-Id, validación v1.1
  services/feedback.ts        POST /api/feedback
  services/faq.ts             GET /api/faq y validación (incluye `privacy`)
  types/chat.ts               tipos manuales del contrato y de los mensajes
  data/faq.ts                 lista de respaldo e iconos por categoría
  data/privacy.ts             textos del aviso y valores por defecto
  assets/main.css             Tailwind + Nuxt UI, ajustes de tono para contraste
pwa/sw.js                     plantilla del service worker (el build emite dist/sw.js y dist/admin/sw.js)
public/manifest.webmanifest   manifest del chat (+ public/admin/manifest.webmanifest, iconos, offline.html)
public/robots.txt, sitemap.xml  SEO (Disallow /admin/ y /api/; sitemap solo con `/`)
worker/index.js               Worker de despliegue: proxy /api/*, caché de /api/faq, PDF desde R2
public/_headers               cabeceras de seguridad de los Static Assets
wrangler.jsonc                Worker unitropico-web (assets dist/, run_worker_first /api/*)
tests/                        node:test; support/load.mjs transpila src/*.ts con `typescript`
```

Tema: claro único; `primary: green`, `neutral: slate` en `vite.config.ts`
(`ui.colors`); `main.css` sube `--ui-primary` y `--ui-warning` al tono 700 y
`--ui-text-muted` al 600 para contraste AA. Tipografía del sistema, sin fuentes
externas. Chat y panel comparten el mismo lenguaje: fondo `bg-muted`, barra
lateral sin borde sobre el fondo, panel blanco con `ring` y esquinas redondeadas
(desde `lg`), acciones principales en botón oscuro (`color="neutral"`) y un único
acento verde.

### Mobile first

Estilos base pensados para 360–430 px y ampliados con `sm:`/`md:`/`lg:`:
objetivos táctiles ≥ 44 px en móvil (`min-h-11`, compactos desde `sm`/`lg`),
campos de formulario ≥ 44 px y 16 px de texto (sin zoom de iOS; regla base en
`main.css`), `viewport-fit=cover` + `env(safe-area-inset-*)` en prompt, barras y
pies, `h-dvh` en los contenedores (el teclado virtual no tapa el prompt) y nada
que dependa solo de hover. En el chat el estado vacío se apoya abajo, junto al
prompt. En el admin, por debajo de `md` la tabla pasa a tarjetas apiladas por
documento con estado y menú de acciones a mano; subir documento es un modal a
pantalla completa en móvil (`lib/ui.ts`) y el detalle/edición un slideover a
pantalla completa.

### Instalable (PWA, sin dependencias)

- Manifests: `public/manifest.webmanifest` (scope `/`) y
  `public/admin/manifest.webmanifest` (scope `/admin/`, propio), `display:
  standalone`, iconos PNG 192/512 + maskable 512 y `apple-touch-icon` 180 en
  `public/icons/` y `public/admin/icons/` (burbuja genérica en el verde primario
  sobre fondo claro; fuente `icon.svg`, PNG renderizados con Chromium). Metas
  `theme-color`, `mobile-web-app-capable`, `apple-mobile-web-app-*`.
- Service worker escrito a mano: plantilla `pwa/sw.js`; el plugin `pwaPlugin`
  de `vite.config.ts` (solo `build`) emite `dist/sw.js` y `dist/admin/sw.js` con
  la lista de precache (página sin conexión, manifest, iconos y los JS/CSS con
  hash que referencia cada HTML) y una versión de caché derivada del contenido.
  Navegaciones: red primero, sin red `offline.html` («Sin conexión: el asistente
  necesita internet»). Assets con hash: caché primero. **`/api/*` nunca pasa por
  el SW** (no llama a `respondWith`, va a la red), ni peticiones no GET ni de
  otros orígenes; no guarda tokens ni respuestas del chat/admin. El SW del chat
  ignora `/admin/`.
- Registro solo en producción (`src/lib/pwa.ts`, `import.meta.env.PROD`,
  `updateViaCache: 'none'`). Actualización segura: sin `skipWaiting`; el SW nuevo
  espera a que se cierren las pestañas con el anterior y al activarse borra las
  cachés `unitropico-shell:<scope>:*` de otras versiones.
- `_headers`: CSP con `worker-src 'self'` y `manifest-src 'self'`; `/sw.js` y
  `/manifest.webmanifest` con `Cache-Control: no-cache` (lo de `/admin/*` ya es
  `no-store`). El Worker del proxy no cambia: SW y manifest son Static Assets.
- Verificación (build + `pnpm preview` con API falsa, Playwright): ambos SW se
  registran con su scope, `Page.getInstallabilityErrors` = `[]`, las respuestas
  `/api/chat` y `/api/admin/documents` no salen del SW (`fromServiceWorker=false`),
  ninguna entrada `/api` ni el token en Cache Storage, y sin red aparece la página
  sin conexión.

Criterios de instalabilidad consultados (noviembre de 2026):

- Chrome ([web.dev, «What does it take to be installable?»](https://web.dev/articles/install-criteria)):
  HTTPS, manifest con `name`/`short_name`, iconos 192 y 512, `start_url`,
  `display` (`standalone`, `fullscreen`, `minimal-ui` o
  `window-controls-overlay`), `prefer_related_applications` ausente o `false`,
  y para el aviso automático interacción del usuario (un clic y 30 s).
- MDN ([Making PWAs installable](https://developer.mozilla.org/en-US/docs/Web/Progressive_web_apps/Guides/Making_PWAs_installable)):
  manifest enlazado en cada página, origen seguro (o `localhost`); el service
  worker no es requisito de instalación; en iOS ≥ 16.4 se instala desde el menú
  Compartir de Safari, Chrome, Edge, Firefox u Orion; `beforeinstallprompt` no
  existe en iOS.
- Apple/WebKit ([Web Push for Web Apps on iOS and iPadOS](https://webkit.org/blog/13878/web-push-for-web-apps-on-ios-and-ipados/)
  y [Configuring Web Applications](https://developer.apple.com/library/archive/documentation/AppleApplications/Reference/SafariWebContent/ConfiguringWebApplications/ConfiguringWebApplications.html)):
  una web con manifest y `display` `standalone`/`fullscreen` se abre como app
  de pantalla de inicio; `apple-touch-icon` tiene prioridad sobre los iconos del
  manifest; `apple-mobile-web-app-capable` y `apple-mobile-web-app-status-bar-style`.

## Pruebas

Pruebas `node:test` (`pnpm test`; chat, admin, PWA y Worker). Del chat: cabeceras
`X-Chat-*` e `X-Interaction-Id`, persistencia (ida y vuelta, datos corruptos, tope
de 40, consulta en curso → fallo, reset), valoración (optimista, rollback, sobrescritura,
sin id no hay petición, 429), saludo local, `/api/faq` (validador, respaldo ante red,
503, timeout y JSON inválido, notas, `isFaq`, `privacy`), `linkify`, limpieza y
agrupación de citas, `sourceUrl`, rutas nuevas del Worker (caché de FAQ, PDF con
Range/304/404/502) y plantillas (aria-pressed, aviso de privacidad). Además: validación del contrato (válidos, invariantes rotas,
429 rate_limited, 502/503, basura, claves extra), petición enviada, saneado de errores, timeout vs
cancelación, historial acotado y recortado, transiciones
send→answered/abstained/error/cancelada y reintento, una sola consulta en curso,
`reset`, FAQ por el mismo `send`, compilación de todos los SFC, y comprobación
estática de ausencia de `v-html`, `innerHTML`, web storage, `console` y `any`; proxy del Worker (rutas permitidas/bloqueadas, 405, conservación de cabeceras y cuerpo, `CF-Connecting-IP`, 429 + `Retry-After`, 502 saneado) y contenido de `_headers` y `wrangler.jsonc`.

## Limitaciones y pendientes

- **Iconos**: los `i-lucide-*` van empaquetados en el build (`@iconify-json/lucide` +
  `icon.clientBundle.scan` en `vite.config.ts`); no hay peticiones a Iconify en runtime.
  Un icono nuevo debe escribirse como literal `i-lucide-…` para que el escaneo lo incluya.
- **CSP** (verificada contra `dist/`): sin scripts inline ni `eval` →
  `script-src 'self'`. `style-src 'unsafe-inline'` es necesario porque Nuxt UI/vaul
  inyectan `<style>` en runtime. `connect-src 'self'` e `img-src data:`. Sin fuentes ni recursos externos más.
- `/admin` y `/admin/index.html` redirigen (307) a `/admin/` (`html_handling:
  auto-trailing-slash`). El panel sigue protegido solo por `ADMIN_TOKEN` en la API;
  Cloudflare Access sobre `/admin/*` y `/api/admin/*` sigue pendiente (ARQUITECTURA).
- El `service` del binding debe coincidir con el `name` real del Worker de la API
  (hoy `unitropico-api` en `apps/api/wrangler.jsonc`); si la API se
  despliega con otro nombre, cambiarlo aquí.

Comandos (documentados, **no ejecutados**; requieren cuenta y desplegar antes la
API). Wrangler no está en `package.json`: se usa con `npx` (el Worker no necesita
build propio ni dependencias, wrangler lo empaqueta).

```sh
pnpm build
npx wrangler@4 deploy --dry-run            # valida config y bundle, sin subir nada
npx wrangler@4 deploy                      # despliega unitropico-web (+ assets)
```

Prueba local sin cuenta (dev registry de wrangler):

```sh
# Terminal 1 (apps/api): la API registra `unitropico-api` localmente
uvx --from uv==0.13.7 uv run pywrangler dev --local --port 8787
# Terminal 2 (apps/web)
pnpm build && npx wrangler@4 dev --local --port 8788
curl -i http://127.0.0.1:8788/api/health    # {"status":"ok"} con cabeceras de seguridad
curl -i http://127.0.0.1:8788/admin/        # HTML + noindex + no-store
```

La CI (`.github/workflows/web.yml`) no despliega (ARQUITECTURA §8); los tests del
proxy y de `_headers` corren con `pnpm test` (`tests/worker-proxy.test.mjs`).

### Política local de scripts de dependencias

`pnpm-workspace.yaml` autoriza solo los postinstall de `esbuild@0.27.7`
(prepara el binario de plataforma) y `vue-demi@0.14.10` (copia adaptadores de
Vue 3), revisados manualmente. No define un workspace ni afecta otras apps.

## Panel de administración (`/admin/`)

App Vite multipágina sin router: `admin/index.html` → `src/admin/main.ts` →
`AdminApp.vue`. El chat público (`/`) **no enlaza** al panel. Dev:
`http://localhost:5173/admin/`; el build genera `dist/admin/index.html`
(`build.rollupOptions.input` en `vite.config.ts`). Producción necesita servir
`/admin/` y el proxy de mismo origen `/api` → API (`/api/admin/*`).

- **Acceso**: pantalla donde el administrador pega su token (`ADMIN_TOKEN` de la
  API). Decisión de seguridad: el token vive **solo en memoria**
  (`useAdminSession`); recargar o «Cerrar sesión» lo borra. Nunca se escribe en
  almacenamiento del navegador, cookies, URL ni logs (hay un test estático). Se envía como
  `Authorization: Bearer` en cada petición. 401 vuelve al acceso con aviso; 503
  `admin_disabled` muestra «El panel no está habilitado en este entorno». La
  protección real es del servidor; la interfaz solo oculta controles.
- **Capa de datos**: `src/admin/services/adminApi.ts` sobre `services/http.ts`
  (`requestJson`: método, headers y cuerpo binario; subida con timeout de 120 s,
  resto 30 s). Valida en runtime las respuestas según los DTO de
  `apps/api/.../domain/admin.py` y muestra el `error.message` del servidor.
- **Listado** (UTable) con estado en UBadge, revisión pendiente, intentos,
  actualización y vigencia; refresco manual y automático cada 10 s solo mientras
  haya versiones `uploaded/processing/extracted` (se detiene al desmontar).
- **Subir**: PDF ≤ 25 MB (el backend no expone el límite; constante
  `MAX_UPLOAD_BYTES`), cuerpo `application/pdf` con `title`, `document_type`,
  `version_label` y `document_id` opcional en query. Distingue 201/200 y
  `ingestion.outcome = failed` (indica usar Reprocesar).
- **Detalle** (USlideover): metadatos, `error_code`/`error_detail`, Workflow y
  eventos cronológicos; desde ahí se edita (fechas AAAA-MM-DD,
  `effective_until ≥ effective_from`, sustitución, «Marcar como revisado»). Los 409
  se muestran con el mensaje del servidor.
- **Acciones** por estado (`lib/versions.ts › allowedActions`): Publicar
  (`ready`/`unpublished` con revisión resuelta), Despublicar (`published`),
  Reprocesar (`uploaded`, `failed`, `review_required`, `ready`, `unpublished`),
  siempre con confirmación y toast.
- **Diseño**: misma familia que el chat. `AdminSidebar` (colapsable; panel
  deslizante en móvil): icono + «Administración», «Subir documento», filtros por
  estado como lista simple con contadores (`lib/versions.ts › STATUS_FILTERS`:
  Todos, En proceso, En revisión, Listos, Publicados, Con error) y «Cerrar sesión»
  abajo. Panel con encabezado discreto (vista + Actualizar). Tabla (`md+`) con
  versiones agrupadas bajo su documento (`groupByDocument`) y menú de acciones por
  fila (`UDropdownMenu`: Ver detalle, Publicar/Despublicar/Reprocesar); en móvil,
  tarjetas apiladas. Estados en `UBadge` subtle (neutral en proceso, info listo,
  success publicado, warning revisión, error fallido). Detalle con `UTabs`.
- Sin dependencias nuevas (lockfile intacto). Tests: `tests/admin-*.test.mjs`.

### Evaluación (`#evaluacion`)

Validación del dataset RAG ítem a ítem (`EvalPanel.vue`, `useEvalReview.ts`,
`lib/evaluation.ts`, `services/evalAdminApi.ts`) sobre `GET /api/admin/eval/items`,
`POST|DELETE /api/admin/eval/reviews/{id}` (POST porque el proxy no admite PUT) y
`GET /api/admin/eval/export` (`text/plain`). Progreso, filtros (split, categoría,
decisión), búsqueda sin tildes, lista + detalle (dos columnas en `lg`, lista
plegable en móvil). El detalle muestra pregunta e historial, comportamiento
esperado, referencia con comprobación literal (espacios normalizados; aviso si solo
coincide sin tildes), notas y flags, el oro con el texto de página bajo demanda
(`GET /admin/versions/{version_id}/pages`, caché por versión/página; páginas de oro
abiertas y vecinas ±1 plegadas; resaltado por segmentos con `<mark>`) y la respuesta
guardada del chat con indicador de intersección con el oro. Decisiones
Correcta/Corregir/Descartar optimistas con reversión (pulsar la actual la quita);
«Corregir» abre un formulario validado como `schema.md` (páginas dentro de
`page_count`). Atajos `j`/`k` y `1`/`2`/`3`, ignorados al escribir o con
modificadores. «Exportar» muestra el JSONL para copiar. Sin ítems, indica importar
con `evaluations/rag/import_admin.py`. Tests: `tests/admin-eval.test.mjs`.

### Revisión de texto y correcciones OCR

El detalle de versión tiene tres pestañas: **Resumen**, **Texto extraído** y **Correcciones**.

- **Texto extraído**: chunks paginados (`GET /admin/versions/{id}/chunks?offset&limit`, 50 por página) con ordinal, sección y páginas («p. 3», «pp. 13–14»). El texto se muestra con `white-space: pre-line` e interpolación (nunca `v-html`). El filtro es local (sin tildes ni mayúsculas) sobre la página cargada y no hace peticiones.
- **Correcciones**: lista (activas y borradas), alta (`POST .../corrections`) con validación de longitudes (buscar 1–500, reemplazo 0–500, motivo 1–300) y borrado con confirmación (`DELETE .../corrections/{id}`). Regla: el texto a buscar debe aparecer exactamente una vez en la página. Desde un chunk, «Corregir texto de este fragmento» precarga la página (select si abarca varias) y el texto seleccionado. Con la versión `published` crear y borrar quedan deshabilitados (despublicar primero). Tras cada cambio se muestra el `message` del servidor y «Reprocesar ahora» (las correcciones se aplican al reprocesar, reutilizando el OCR en caché).
- Eventos: el paso `correct` se muestra como «Corrección»; el error `correction_not_applicable` se explica en español a partir de `step=chunk correction=<id> page=<n> matches=<k>` (con texto genérico si el detalle no se puede interpretar).
- Código: `src/admin/lib/corrections.ts` (lógica pura), `composables/useVersionReview.ts`, componentes `ChunksList`, `CorrectionsPanel`, `VersionReviewPanel`; servicios y validadores en `services/adminApi.ts`. El Worker proxy permite `DELETE` en `/api/admin/*`.
