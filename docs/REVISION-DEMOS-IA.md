# Revisión de las demos de IA: ¿necesitan decisiones multi-paso?

**Fecha:** 29 de noviembre de 2026
**Alcance:** revisión de código y pruebas de Kilómetro Cero, The Ripple Room y
DockMind, comparadas con Data Incident Commander (DIC) y el nuevo piloto del
Analista asistido. No se modificó el comportamiento de las tres demos.

## Criterio

Un bucle de agente con herramientas se justifica cuando se cumplen varias
condiciones a la vez:

1. la respuesta requiere **consultar datos externos** en tiempo de ejecución;
2. el resultado de una consulta **cambia la siguiente decisión** (no es una
   secuencia fija);
3. hay una **política de servidor** que validar (catálogo, límites, evidencia);
4. la abstención es preferible a inventar cuando falta evidencia.

Si el contexto ya llega calculado y la tarea es explicar, resumir o comparar una
sola vez, una llamada `solicitar_json` con validación de esquema es más simple,
más barata y más fácil de auditar. Añadir herramientas sin esas condiciones solo
incrementa la superficie de error.

## Resultado

| Proyecto | Tecnología actual | ¿Decide herramientas? | Capacidad probada | Pendiente |
|---|---|---|---|---|
| **Data Incident Commander** | LangGraph + 7 herramientas Pydantic + OpenAI compatible | **Sí**: `perfil_copia`, `linaje`, `validaciones`, etc.; hasta 6 pasos | Grafo, rutas distintas, evidencia vinculada, límites y spans Phoenix; **desplegado** | Evaluación real con modelo; hoy solo hay doble simulado |
| **Analista asistido** | LangGraph + Banxico + NL-to-SQL + OpenAI compatible | **Sí**: una o ambas herramientas; abstención | Cuatro casos simulados, citas y cifras verificadas; **UI local** | Corrida real, despliegue y cierre de la ficha |
| **Kilómetro Cero** | `cliente.solicitar_json`; catálogo `ACCIONES` | **No**: una sola llamada con el estado del simulador | Plan válido, rechazo de acciones/corredores inventados, 422/503 | Nada multi-paso justificado hoy |
| **The Ripple Room** | `cliente.solicitar_json`; una llamada para tres roles | **No**: no son agentes independientes | Una perspectiva por rol, roles exactos, posturas y motor determinista intacto | Un bucle por rol solo si se demuestra que aporta |
| **DockMind** | `cliente.solicitar_json`; métricas ya calculadas | **No**: explica y propone opciones sobre el plan existente | Opciones del catálogo, rechazo de opciones inválidas, no ordena compras | Simulación de escenarios con herramientas, si el producto lo pide |

## Detalle por demo

### Data Incident Commander

- Archivos: `app/incident_commander/` (grafo, herramientas, servicio y
  observabilidad), más `dist/dashboards/data-incident-commander/` en el sitio.
- **Estado:** el agente y la interfaz están desplegados. La evaluación publicada
  sigue siendo la del doble simulado con `mock-agente-v1`; **la corrida real con
  un modelo sigue pendiente** y no se sustituye por las cifras simuladas.
- **Pendiente:** ejecutar la evaluación real con credenciales aisladas y tope de
  USD 0.50; publicar esos resultados y las trazas correspondientes.

### Analista asistido

- Archivos: `app/analista/` en `portfolio-api` y
  `dist/dashboards/analista-asistido/` en el sitio.
- La UI local permite entrada libre y cuatro ejemplos; separa evidencia
  documental de cifras WDI y reproduce la traza. La ficha del sitio pasa a
  **En desarrollo**, no a producto publicado.
- La demo local no llama a OpenAI: usa cuatro corridas simuladas. La consulta
  real es un botón explícito y requiere que la API esté configurada.
- **Pendiente:** corrida real con credenciales aisladas, publicación de ambos PR
  y despliegue. MCP sigue siendo un piloto independiente y no se usa aquí.

### Kilómetro Cero

- Archivo: `app/analisis/kilometro_cero.py`.
- Recibe `escenario`, `red`, `corredores`, `incidencias` y
  `acciones_disponibles`; toda la simulación ya ocurrió en el cliente.
- `solicitar_json` valida `recomendacion` contra `ACCIONES`, los corredores
  contra los ids recibidos y las acciones alternas contra el catálogo. El
  servidor no ejecuta nada: `puede_despachar=False`, `puede_modificar_rutas=False`.
- No hay una segunda consulta que dependa de la primera: el contexto es completo
  y el resultado es una recomendación consultiva.
- **Pendiente:** si en el futuro el escenario cambia tras una acción y hay que
  consultar el estado real entre pasos, entonces sí se justificaría un grafo con
  herramientas (leer estado → proponer → leer de nuevo → confirmar). Hoy no está
  implementado ni es necesario para la demo.

### The Ripple Room

- Archivo: `app/analisis/ripple_room.py`.
- Una sola llamada devuelve `perspectivas` para exactamente los roles recibidos.
  El propio módulo declara `una_llamada=True` y `agentes_independientes=False`.
- La validación exige roles exactos, sin repetidos, posturas del catálogo y
  justificación/riesgo acotados. El motor determinista sigue siendo la fuente de
  las cifras.
- **Pendiente:** un agente por rol solo tendría sentido si cada rol pudiera
  consultar fuentes distintas y sus respuestas se integraran con una política de
  conflicto. No hay evidencia de que eso mejore la demo; sería más caro y más
  difícil de reproducir.

### DockMind

- Archivo: `app/analisis/dockmind.py`.
- Recibe pronóstico, plan, restricciones e indicadores ya calculados. Prohíbe
  recalcular el pronóstico y da opciones de un catálogo cerrado.
- Una llamada basta para explicar y proponer; no se ordenan compras ni se toca
  inventario.
- **Pendiente:** un bucle de herramientas sería pertinente para un what-if que
  consulte el estado de inventario y reevalúe el plan tras cada opción. Ese
  producto no existe en esta demo y no se simuló.

## Qué se conserva y qué no se declara

- Las tres demos conservan su implementación y sus pruebas
  (`tests/test_analisis_consultivo.py`, `tests/test_llm_cuotas.py`).
- No se les atribuye capacidad de agente ni de multi-paso.
- No se añadieron herramientas, prompts ni llamadas nuevas.
- La comparación con DIC y el analista es de **arquitectura y contrato**, no de
  calidad de respuesta de un modelo real: las corridas de las tres demos siguen
  siendo con proveedor simulado en las pruebas.
