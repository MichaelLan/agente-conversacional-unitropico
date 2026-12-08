/**
 * Aviso de privacidad (Ley 1581 de 2012, Decreto 1377 de 2013). Los datos del
 * responsable llegan de la API en `GET /faq` (`privacy`); estos son los valores
 * por defecto si la lista no carga. Contacto y política se ocultan si faltan.
 */

export interface PrivacyInfo {
  controller: string
  contact_email: string | null
  policy_url: string | null
  retention_days: number
}

export const DEFAULT_PRIVACY: PrivacyInfo = {
  controller: 'Unitrópico – Bienestar Universitario',
  contact_email: null,
  policy_url: null,
  retention_days: 180,
}

/** Línea visible bajo el prompt. */
export const PRIVACY_LINE = 'No escribas datos personales. Guardamos tus preguntas de forma anónima para mejorar el servicio.'
export const PRIVACY_LINE_LOG_OFF = 'No escribas datos personales. Elegiste no guardar el texto de tus preguntas.'

/** Contacto por defecto cuando la API no informa un correo: los derechos siempre tienen un canal. */
export const PRIVACY_CONTACT_FALLBACK = 'a través de la oficina de Bienestar Universitario'

export const PRIVACY_TITLE = 'Privacidad y tratamiento de datos'

export interface PrivacySection {
  id: string
  title: string
  body: string
}

/** Secciones del aviso; `retention_days` y el responsable se interpolan. */
export function privacySections(info: PrivacyInfo): PrivacySection[] {
  return [
    {
      id: 'datos',
      title: 'Qué datos guardamos',
      body: 'El texto de tus preguntas. Antes de guardarlas intentamos quitar correos, enlaces, números largos '
        + '(cédulas, teléfonos, códigos) y tu nombre cuando te presentas; la limpieza no es perfecta, por eso no escribas datos personales. '
        + 'Guardamos un identificador seudónimo de la pestaña y del día, no reversible; no guardamos tu IP ni la respuesta. '
        + 'También guardamos datos técnicos de cada consulta (resultado, tiempo de respuesta, '
        + 'documentos citados) y tus valoraciones («útil» / «no útil»).',
    },
    {
      id: 'finalidad',
      title: 'Para qué',
      body: 'Mejorar las respuestas, construir la lista de preguntas frecuentes y evaluar el asistente '
        + 'en el marco de un trabajo académico de la institución.',
    },
    {
      id: 'conservacion',
      title: 'Cuánto tiempo',
      body: `Las preguntas se borran automáticamente a los ${info.retention_days} días. `
        + 'La conversación de esta pestaña solo vive en tu navegador y se borra al cerrarla o con «Nueva conversación».',
    },
    {
      id: 'responsable',
      title: 'Responsable',
      body: `${info.controller}.`,
    },
    {
      id: 'derechos',
      title: 'Tus derechos',
      body: 'Puedes conocer, actualizar, rectificar y pedir la supresión de tus datos, y revocar la '
        + `autorización (Ley 1581 de 2012). Para ejercerlos, escribe ${info.contact_email ? `a ${info.contact_email}` : PRIVACY_CONTACT_FALLBACK}. `
        + 'Como no guardamos datos que te identifiquen, indica el texto aproximado de la pregunta y la fecha.',
    },
    {
      id: 'opcion',
      title: 'Tu elección',
      body: 'Si activas «No guardar mis preguntas», solo registramos datos técnicos sin el texto de la pregunta. '
        + 'La preferencia se recuerda en este navegador.',
    },
  ]
}
