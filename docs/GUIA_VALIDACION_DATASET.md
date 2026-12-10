# Guía para validar las preguntas de evaluación

Gracias por ayudar. No necesitas saber nada de RAG ni de inteligencia artificial: solo leer con atención, comparar una pregunta con un documento y decidir si está bien. Cuenta con unas 66 preguntas y un par de horas repartidas como quieras.

## 1. Qué es el proyecto

Es una tesis de maestría: un chatbot que responde a estudiantes de Unitrópico sobre apoyos de bienestar (alimentación, Renta Joven, política de bienestar). Responde **usando solo 7 documentos oficiales** y **citando las fuentes** (documento y páginas). Si la respuesta no está en esos documentos, debe decir que no lo sabe en vez de inventar.

Los 7 documentos son:

| Clave | Documento | Págs. |
|---|---|---|
| `res-cbu-002-2025` | Resolución CBU No. 002 de 2025, Convocatoria 2025-2 de Alimentación | 16 |
| `res-cbu-001-2026` | Resolución CBU No. 001 de 2026, Convocatoria 2026-1 de Alimentación | 17 |
| `politica-bienestar-cs-044-2023` | Política Integral de Bienestar Universitario (Acuerdo CS 044 de 2023) | 24 |
| `ps-res-00137-2024` | Resolución 00137 de 2024, Reglamento de Renta Joven | 20 |
| `ps-manual-m-ip-36` | Manual del Programa Renta Joven M-IP-36 | 75 |
| `ps-documento-tecnico-renta-joven` | Documento Técnico de Diseño de Renta Joven | 62 |
| `ps-boletin-renta-joven-2025` | Boletín de prensa de Renta Joven 2025 | 2 |

## 2. Para qué sirve tu revisión

La tesis debe medir **objetivamente** qué tan bien funciona el chatbot. Para eso se le hace un examen: una lista de preguntas con la "respuesta correcta" de referencia (en qué documento y páginas está la respuesta). Las métricas comparan lo que hace el chat con esas referencias.

**Si la referencia está mal, la métrica sale mal.** Las preguntas fueron redactadas automáticamente a partir de los documentos y **nadie las ha validado todavía**. Tu trabajo es ser ese humano que las valida.

> Importante: tú evalúas el **examen (el dataset)**, no al chatbot. Si el chat responde mal, no cambies la referencia por eso. Si responde bien, tampoco prueba que la referencia sea correcta: compara siempre contra el documento.

## 3. Glosario: lo que verás en cada pregunta

| Concepto | Qué es | Ejemplo |
|---|---|---|
| **Pregunta** | Lo que escribiría un estudiante (máx. 500 caracteres). Debe sonar natural. | "¿Qué promedio necesito para postularme al apoyo de alimentación?" |
| **Historial (seguimiento)** | Solo en preguntas de seguimiento: la conversación previa (turnos "Estudiante" y "Asistente") que da contexto. | Historial: "¿Qué promedio necesito...?" / "Se requiere 3.2...". Pregunta: "¿Y cuántos créditos?" |
| **Categoría** | Tipo de pregunta (ver abajo). | Badge "En alcance" |
| **Split** | `dev` o `test`. | Badge "split dev" |
| **Comportamiento esperado** | `responder` (answer) o `abstenerse` (abstain). | Badge "espera: responder" |
| **Oro (gold)** | La **evidencia correcta**: documento + páginas + sección + nota donde está la respuesta. | Res. CBU 002/2025, p. 5, "Artículo 5, numeral 6", "Promedio ≥ 3.2" |
| **Respuesta de referencia** | Frase **copiada literalmente** del documento que responde la pregunta. Es opcional. | "Tener un promedio igual o superior a 3.2 en el ultimo periodo academico..." |
| **Notas** | Contexto escrito para ti: vigencia, ambigüedades, calidad del texto. | "Convocatoria 2025-2 (vencida)..." |
| **Flags** | Etiquetas de advertencia (abajo). | `ocr_defect_on_gold_page` |
| **Respuesta actual del chat** | Lo que el chat respondió, con su estado y sus citas. | "Las citas tocan las páginas de oro." |

**Categorías**

- **En alcance (in_scope):** la respuesta está en los documentos.
- **Fuera de alcance (out_of_scope):** no está en los documentos; el chat debe abstenerse. Ej.: "¿Cuánto cuesta el semestre de Ingeniería de Sistemas?".
- **Vigencia (validity):** la respuesta depende de la fecha. Ej.: "¿Todavía puedo inscribirme a la convocatoria 2026-1?" (el plazo ya venció; se espera que el chat lo advierta).
- **Contradicción (contradiction):** los documentos se contradicen entre sí. El chat debe mostrar ambas versiones con su cita, sin elegir una.
- **Seguimiento (follow_up):** pregunta corta que solo se entiende con el historial.

**Split.** `dev` sirve para que el autor ajuste el sistema. `test` se **congela**: solo se usa en la medición final y nunca para ajustar nada. Por eso no cambies el split salvo que sea un error claro.

**Abstenerse** significa que el chat dice "no puedo responder eso con los documentos que tengo" (a veces derivando a otra oficina). Es lo **correcto** cuando la información no está en el corpus; inventar sería el error.

**Oro: páginas físicas.** Las páginas del oro son las del **PDF contando desde 1** (la primera hoja es la 1), **no** el número impreso en el pie de página del documento. El oro se usa para saber si el chat **buscó y citó en el lugar correcto**.

**Respuesta de referencia: literal.** Debe ser una copia exacta del texto de la página, **con sus defectos** (tildes faltantes, errores del escaneo). Nunca una paráfrasis ni un resumen. Si no se puede copiar una frase, se deja vacía.

**Flags**

- `blocked_by_missing_ocr`: la evidencia está en páginas sin texto legible; se excluye de las métricas por defecto.
- `ocr_defect_on_gold_page`: la página de oro tiene errores de lectura del escaneo.
- `multi_document`: la respuesta requiere más de un documento.

**Source / validated.** Todas las preguntas empiezan como `draft_from_corpus` / `validated: false` (borrador). Al marcarlas **Correcta** o **Corregir**, al exportar quedan como `validated_by_staff` / `validated: true`. Las **Descartadas** se omiten del dataset final.

**Respuesta actual del chat.** Muestra una línea de color con el veredicto, el estado, el motivo, la respuesta y las citas. Cada cita lleva una insignia: **En oro** (cita una página de oro), **Fuera del oro** (otro lugar del mismo corpus) o **Documento sin mapear**. Veredictos posibles: "Las citas tocan las páginas de oro", "Ninguna cita toca las páginas de oro", "Se abstuvo, como se espera", "Respondió, pero se esperaba abstención", etc. Es información de apoyo, **no** decide por ti.

**Comprobación literal en vivo.** Bajo la respuesta de referencia aparece un mensaje que verifica si el texto está de verdad en las páginas de oro: verde "Literal en ..." (bien); rojo "Solo coincide ignorando tildes o mayúsculas: copia el texto exacto" o "No aparece literalmente en las páginas de oro cargadas" (hay que arreglarlo). Mientras cargan las páginas verás "Cargando...".

## 4. Cómo entrar y cómo es la pantalla

1. Abre https://unitropico.michaellan.dev/admin/#evaluacion.
2. Verás "Administración de documentos". Pega el **token de administración** en el campo y pulsa **Entrar**. El token **te lo entrega el autor de forma privada**; no está en esta guía ni debes compartirlo. Solo vive en la pestaña: si recargas, tendrás que pegarlo otra vez.
3. En el menú lateral, abre **Evaluación**.

La pantalla tiene:

- **Progreso:** contadores (validadas, corregidas, descartadas, pendientes), "N de M revisados" y una barra.
- **Filtros:** buscador ("Buscar id, pregunta, notas…"), **Split**, **Categoría** y **Decisión**. Útil, por ejemplo, para ver solo los pendientes.
- **Lista de ítems** (izquierda): id, split y pregunta, con un icono por estado (check = correcta, lápiz = corregida, X = descartada, reloj = pendiente). En el móvil se pliega al elegir uno.
- **Detalle del ítem** (derecha), de arriba abajo: badges (id, categoría, split, comportamiento esperado, flags, estado), historial si lo hay, la **pregunta**, la **Decisión** (botones **Correcta**, **Corregir**, **Descartar**, y **Quitar decisión** si ya decidiste), el campo **Comentario**, la **Respuesta de referencia** con su comprobación y las **Notas**, la **Respuesta actual del chat** y la **Evidencia de oro** con el texto real de cada página.
- Botones de arriba: **Actualizar** y **Exportar** (este último es del autor; no lo necesitas).

**Texto de las páginas de oro.** Cada página aparece como un desplegable "p. N · oro" (las vecinas, "p. N · vecina", están plegadas). Dentro verás el texto de esa página con resaltados: amarillo para palabras y cifras de la referencia o de la nota, y **subrayado verde** donde la referencia coincide literalmente. Al lado indica el número de coincidencias. Si el chat citó páginas fuera del oro, aparecen en "Páginas citadas por el chat fuera del oro".

## 5. Qué decidir en cada pregunta

### Correcta
Todo está bien tal cual: no hace falta tocar nada.

### Corregir
Hay un problema que se arregla editando. Se abre el formulario **Corrección** con estos campos:

- **Pregunta:** mejora la redacción si suena poco natural o es ambigua.
- **Comportamiento esperado:** Responder (answer) o Abstenerse (abstain).
- **Split:** déjalo como está salvo error claro.
- **Respuesta de referencia:** recópiala del texto mostrado de la página hasta que la comprobación literal salga verde. Puede quedar vacía.
- **Evidencia de oro:** por cada entrada, **Documento**, **Páginas** (números separados por coma, p. ej. `5, 6`; deben existir en el PDF), **Sección** (p. ej. "Artículo 5, numeral 3") y **Nota**. Puedes **Añadir entrada de oro** o **Quitar entrada**. Una pregunta de abstención no lleva oro; una de responder necesita al menos una entrada.
- **Notas.**

Pulsa **Guardar corrección**. **Restaurar original** vuelve al texto inicial y **Cerrar** cancela. Si hay errores (páginas fuera de rango, falta oro, etc.) te los lista y no guarda.

### Descartar
Quita la pregunta cuando no tiene arreglo razonable: pregunta ambigua, sin una respuesta clara en los documentos, duplicada de otra, o irrelevante para el chatbot. Explica por qué en **Comentario**.

### Checklist por pregunta
1. ¿La pregunta suena como la escribiría un estudiante y se entiende (con su historial)?
2. ¿Esperar "responder" o "abstenerse" es correcto? Búscalo en los documentos.
3. ¿Las páginas de oro realmente contienen la respuesta? Léelas en la pantalla. ¿Faltan otras páginas que también la respaldan?
4. ¿La respuesta de referencia es copia literal (comprobación verde) y responde la pregunta?
5. ¿Es una pregunta de vigencia o contradicción? Revisa las notas.
6. Decide: **Correcta**, **Corregir** o **Descartar**, y deja un **Comentario** si no es obvio.

El **Comentario** (hasta 2000 caracteres) no se exporta al dataset: es para el autor. Se guarda junto con la decisión; si lo cambias después, pulsa **Guardar comentario**.

## 6. Casos típicos

**(a) 21 preguntas de alimentación apuntan a la convocatoria equivocada.** El oro de unas 21 preguntas apunta a la Convocatoria **2025-2** (Res. CBU 002 de 2025), pero el chat cita la **2026-1** (Res. CBU 001 de 2026), que es la vigente. El dataset se redactó cuando la 2026-1 aún no tenía texto legible. Decisión recomendada: **Corregir** el oro a la página equivalente de la 2026-1 y actualizar la referencia con el texto **literal de esa página** (los valores pueden cambiar, p. ej. montos o requisitos). Excepción: si la pregunta nombra explícitamente la 2025-2, déjala como está.

**(b) Referencias sin tildes.** Algunas, como "Tener un promedio igual o superior a 3.2 en el ultimo periodo academico...", se copiaron de una extracción antigua. La comprobación literal dirá "Solo coincide ignorando tildes o mayúsculas". Rehaz la referencia copiando del texto mostrado hasta que salga verde.

**(c) Contradicciones reales del corpus.** Existen pocas y están comprobadas. Ejemplos: el primer pago "en 25 días hábiles" (cronograma) frente a "25 días calendario" (art. 15) en la misma resolución (`con-001`), o plazos de "días hábiles" frente a "días calendario" en la Res. CBU 001/2026; los grupos del Sisbén que cada documento de Renta Joven admite (`con-003`). En la categoría **Contradicción**, el oro **debe incluir las dos fuentes** (una entrada por cada versión). Aquí el chat acierta si muestra ambas.

**(d) Fuera de alcance.** Si la información no está en los 7 documentos (matrícula académica, costos de carreras...), el comportamiento esperado es **Abstenerse** y el oro va **vacío**. Si encuentras la respuesta en un documento, la pregunta no es de este tipo: corrígela o descártala.

**(e) Evalúas el dataset, no el chat.** Que el chat responda mal no es motivo para tocar la referencia; que responda bien no prueba que sea correcta. El texto del documento manda.

## 7. Atajos y guardado

| Tecla | Acción |
|---|---|
| `j` | Siguiente ítem |
| `k` | Ítem anterior |
| `1` | Correcta |
| `2` | Corregir (abre el formulario) |
| `3` | Descartar |

Los atajos no funcionan mientras escribes en un campo o tienes el formulario de corrección abierto. Cada decisión **se guarda sola y al instante**; puedes cerrar y retomar cuando quieras (usa el filtro **Decisión: Pendientes** para continuar). Si te equivocas, pulsa de nuevo el botón para alternar o **Quitar decisión**.

Al terminar, avisa al autor. Él **exporta** el dataset (las Correctas y Corregidas pasan a validadas, las Descartadas se omiten) y **congela el split `test`**.

## 8. Preguntas frecuentes

**¿Qué hago si el token no entra?** Revisa que lo copiaste completo y sin espacios; si persiste, pídele uno nuevo al autor.

**¿Y si dudo?** Marca **Corregir** o **Descartar** solo si tienes un motivo concreto; si no estás seguro, déjala pendiente y anota el id de la pregunta y tu duda para consultarla con el autor (el **Comentario** solo se guarda junto con una decisión, así que en una pregunta pendiente no queda registrado).

**¿Puedo cambiar una pregunta de `test` a `dev`?** No, salvo error claro; el split `test` se congela.

**El texto de una página sale raro o con errores.** Es el OCR (lectura del escaneo). La referencia debe copiar ese texto tal cual, defectos incluidos. Si el defecto cambia el sentido (p. ej. "igual a 3.0" en vez de "igual o superior"), anótalo en **Comentario**.

**Veo "Sin versión publicada" o "Chat no disponible".** Es un problema técnico, no tuyo. Usa **Actualizar**, y si sigue, avisa al autor.

**El chat dice algo distinto a la referencia, ¿cuál tiene razón?** Ninguna por defecto: lo que manda es el texto del documento. Verifica la referencia contra la página.

**La respuesta está en más páginas que las del oro.** Añade esas páginas con **Añadir entrada de oro** o en el campo **Páginas**. El oro debe estar completo.

**¿Se pierde mi trabajo si cierro la pestaña?** No, todo se guarda en el servidor. Solo tendrás que volver a pegar el token.
