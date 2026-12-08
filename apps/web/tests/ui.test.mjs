import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFile, readdir } from 'node:fs/promises'
import { join } from 'node:path'
import { parse, compileTemplate, compileScript } from 'vue/compiler-sfc'
import { srcRoot, webRoot } from './support/load.mjs'

async function walk(dir) {
  const entries = await readdir(dir, { withFileTypes: true })
  const files = await Promise.all(entries.map(e => e.isDirectory() ? walk(join(dir, e.name)) : [join(dir, e.name)]))
  return files.flat()
}
const files = await walk(srcRoot)
const sfcs = files.filter(f => f.endsWith('.vue'))
const read = path => readFile(path, 'utf8')

test('every SFC compiles (script setup + template) without errors', async () => {
  assert.ok(sfcs.length >= 6)
  for (const file of sfcs) {
    const { descriptor, errors } = parse(await read(file), { filename: file })
    assert.deepEqual(errors, [], file)
    assert.equal(descriptor.scriptSetup?.lang, 'ts', `${file} usa <script setup lang="ts">`)
    const script = compileScript(descriptor, { id: file, inlineTemplate: true })
    assert.ok(script.content.length > 0)
    const compiled = compileTemplate({ source: descriptor.template.content, filename: file, id: file,
      compilerOptions: { isTS: true } })
    assert.deepEqual(compiled.errors, [], file)
  }
})

test('no v-html, innerHTML, web storage (outside lib/chat-storage), console or `any` in src', async () => {
  for (const file of files) {
    const source = await read(file)
    assert.doesNotMatch(source, /v-html|innerHTML|console\./, file)
    if (!file.endsWith(join('lib', 'chat-storage.ts'))) {
      assert.doesNotMatch(source, /localStorage|sessionStorage|document\.cookie/, file)
    }
    assert.doesNotMatch(source, /:\s*any\b|as any\b|<any>/, file)
  }
  const storage = await read(join(srcRoot, 'lib/chat-storage.ts'))
  assert.doesNotMatch(storage, /document\.cookie|indexedDB/)
})

test('assistant text is linkified via escaped interpolation with pre-line, citations shown', async () => {
  const source = await read(join(srcRoot, 'components/AssistantMessage.vue'))
  assert.match(source, /<LinkifiedText :text="message\.text" \/>/)
  assert.match(source, /<LinkifiedText :text="message\.referral" \/>/)
  assert.match(source, /whitespace-pre-line/)
  assert.match(source, /<CitationList/)
  assert.match(source, /Reintentar/)
  assert.match(source, /:title="abstentionText\(message\.reason\)"/)
  assert.match(source, /showReferral\(message\.reason, message\.referral\)/)
  // small_talk: saludo + preguntas de ejemplo que se envían como sugerencia.
  assert.match(source, /abstentionText\(message\.reason, message\.smallTalk\)/)
  assert.match(source, /emit\('ask', question\)/)
  const linkified = await read(join(srcRoot, 'components/LinkifiedText.vue'))
  assert.match(linkified, /:href="segment\.href"/)
  assert.match(linkified, /v-text="segment\.value"/)
  assert.match(linkified, /rel="segment\.kind === 'url' \? 'noopener noreferrer'/)
  const citations = await read(join(srcRoot, 'components/CitationList.vue'))
  assert.match(citations, /UCollapsible/)
  assert.match(citations, /groupCitations\(props\.citations\)/)
  assert.match(citations, /Abrir PDF/)
  assert.match(citations, /target="_blank"[\s\S]*?rel="noopener"/)
})

test('feedback controls expose aria-pressed, labels, fixed reasons and a live status', async () => {
  const source = await read(join(srcRoot, 'components/AssistantMessage.vue'))
  assert.match(source, /icon="i-lucide-thumbs-up"[\s\S]*?:aria-label="FEEDBACK_UP_LABEL"[\s\S]*?:aria-pressed=/)
  assert.match(source, /icon="i-lucide-thumbs-down"[\s\S]*?:aria-label="FEEDBACK_DOWN_LABEL"[\s\S]*?:aria-pressed=/)
  assert.match(source, /v-for="option in FEEDBACK_REASON_OPTIONS"/)
  assert.match(source, /aria-label="Copiar respuesta"/)
  assert.match(source, /role="status"\s+aria-live="polite"/)
  assert.match(source, /navigator\.clipboard\.writeText/)
  assert.doesNotMatch(source, /<UTextarea|<UInput|<textarea/, 'sin texto libre en la valoración')
})

test('privacy notice: sections, toggle, hidden empty contact/policy, footer link', async () => {
  const notice = await read(join(srcRoot, 'components/PrivacyNotice.vue'))
  assert.match(notice, /<UModal/)
  assert.match(notice, /<USwitch[\s\S]*?label="No guardar mis preguntas"/)
  assert.match(notice, /v-if="privacy\.contact_email"/)
  assert.match(notice, /PRIVACY_CONTACT_FALLBACK/, 'contacto alterno si no hay correo')
  assert.match(notice, /v-if="privacy\.policy_url"/)
  assert.match(notice, /Ley 1581 de 2012/)
  const panel = await read(join(srcRoot, 'components/ChatPanel.vue'))
  assert.match(panel, /<PrivacyNotice/)
  assert.match(panel, /label="Privacidad"/)
  assert.match(panel, /PRIVACY_LINE_LOG_OFF : PRIVACY_LINE/)
  assert.doesNotMatch(panel, /data\/faq/, 'ChatPanel recibe las sugerencias por prop')
})

test('FAQ sidebar and prompt share the single `ask` → `send` path with their source', async () => {
  const app = await read(join(srcRoot, 'App.vue'))
  assert.match(app, /<FaqSidebar[\s\S]*?@select="ask"/)
  assert.match(app, /<ChatPanel[\s\S]*?@send="ask"/)
  assert.match(app, /function ask\(question: string, source: ChatSource = 'typed'\)[\s\S]*?send\(question, source\)/)
  assert.match(app, /if \(!canSend\(question\)\) \{[\s\S]*?return\s*\}\s*sidebarOpen\.value = false/, 'sin envío: no cierra la barra ni marca la FAQ')
  assert.match(app, /<FaqSidebar[\s\S]*?:cooldown="cooldown"/)
  assert.match(app, /useFaq\(\)/)
  assert.match(app, /@feedback="\(id, rating, reason\) => rate\(id, rating, reason\)"/)
  assert.match(app, /@update:log-off="setLogOff"/)
  assert.match(app, /:persistent="false"/, 'DashboardGroup no persiste en cookies/storage')
  const panel = await read(join(srcRoot, 'components/ChatPanel.vue'))
  assert.match(panel, /<ChatEmptyState[\s\S]*?@select="emit\('send', \$event, 'suggestion'\)"/)
  assert.match(panel, /emit\('send', input\.value, 'typed'\)/)
  assert.match(panel, /aria-live="polite"/)
  assert.match(panel, /id="conversacion"/)
  const sidebar = await read(join(srcRoot, 'components/FaqSidebar.vue'))
  assert.match(sidebar, /emit\('select', question\.text, 'faq'\)/)
  assert.match(sidebar, /Preguntas frecuentes/)
  assert.match(sidebar, /<USkeleton/)
  assert.doesNotMatch(sidebar, /en revisión|FAQ_IS_PLACEHOLDER/)
})

test('index.html declares Spanish, title, canonical, Open Graph and noscript; skip link exists', async () => {
  const html = await read(join(webRoot, 'index.html'))
  assert.match(html, /<html lang="es">/)
  assert.match(html, /<title>[^<]+<\/title>/)
  assert.match(html, /<link rel="canonical" href="https:\/\/unitropico\.michaellan\.dev\/"/)
  for (const property of ['og:type', 'og:title', 'og:description', 'og:url', 'og:image', 'og:locale']) {
    assert.match(html, new RegExp(`<meta property="${property}" content="[^"]+"`), property)
  }
  assert.match(html, /<meta name="twitter:card" content="summary"/)
  assert.match(html, /<noscript>Activa JavaScript para usar el asistente\.<\/noscript>/)
  assert.doesNotMatch(html, /<script(?![^>]*type="module")/, 'sin scripts inline (CSP)')
  assert.match(await read(join(srcRoot, 'App.vue')), /href="#conversacion"/)
})

test('feedback reason chips stay visible after a failed send; stale_source offers Reintentar', async () => {
  const message = await read(join(srcRoot, 'components/AssistantMessage.vue'))
  assert.match(message, /const askReason = computed\(\(\) => feedback\.value\?\.rating === -1 && feedback\.value\.reason === null\)/)
  assert.doesNotMatch(message, /status !== 'error'/)
  assert.match(message, /v-else-if="message\.kind === 'abstention'"[\s\S]*?v-if="retryable"[\s\S]*?label="Reintentar"/)
})
