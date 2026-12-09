/** Secciones del panel (sin router): la vista se refleja en `location.hash`. */
export const ADMIN_VIEWS = [
  { id: 'documents', hash: 'documentos', label: 'Documentos', icon: 'i-lucide-files' },
  { id: 'analytics', hash: 'analitica', label: 'Analítica', icon: 'i-lucide-chart-column' },
  { id: 'faq', hash: 'preguntas-frecuentes', label: 'Preguntas frecuentes', icon: 'i-lucide-list-checks' },
  { id: 'feedback', hash: 'comentarios', label: 'Comentarios', icon: 'i-lucide-message-square-text' },
  { id: 'evaluation', hash: 'evaluacion', label: 'Evaluación', icon: 'i-lucide-clipboard-check' },
] as const

export type AdminView = (typeof ADMIN_VIEWS)[number]['id']

/** `#analitica` → 'analytics'; cualquier otro valor → 'documents'. */
export function viewFromHash(hash: string): AdminView {
  const clean = hash.replace(/^#/, '')
  return ADMIN_VIEWS.find(view => view.hash === clean)?.id ?? 'documents'
}

export const hashForView = (view: AdminView): string =>
  `#${ADMIN_VIEWS.find(item => item.id === view)?.hash ?? 'documentos'}`
