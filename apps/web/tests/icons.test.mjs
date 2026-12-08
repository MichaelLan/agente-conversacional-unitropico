import { test } from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync, readdirSync } from 'node:fs'
import { join } from 'node:path'

const root = join(import.meta.dirname, '..')
const bundled = JSON.parse(readFileSync(join(root, 'bundled-icons.json'), 'utf8'))

const walk = dir => readdirSync(dir, { withFileTypes: true }).flatMap(e =>
  e.isDirectory() ? walk(join(dir, e.name)) : /\.(vue|ts)$/.test(e.name) ? [join(dir, e.name)] : [])

test('todo icono i-lucide-* de src está en la lista explícita de iconos empaquetados', () => {
  const used = new Set()
  for (const file of walk(join(root, 'src'))) {
    for (const [name] of readFileSync(file, 'utf8').matchAll(/i-lucide-[a-z0-9-]+/g)) used.add(name.replace('i-lucide-', 'lucide:'))
  }
  assert.ok(used.size > 20)
  const missing = [...used].filter(n => !bundled.includes(n))
  assert.deepEqual(missing, [])
})

test('las categorías desconocidas usan un icono empaquetado', async () => {
  const { categoryIcon, CATEGORY_ICONS, DEFAULT_CATEGORY_ICON } = await import('./support/load.mjs').then(m => m.loadSrc('data/faq')).then(([d]) => d)
  assert.equal(categoryIcon('categoria-inventada'), DEFAULT_CATEGORY_ICON)
  for (const icon of [...Object.values(CATEGORY_ICONS), DEFAULT_CATEGORY_ICON]) {
    assert.ok(bundled.includes(icon.replace('i-lucide-', 'lucide:')), icon)
  }
})
