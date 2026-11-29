# Analista asistido por IA · piloto local

**Fecha:** 29 de noviembre de 2026
**Estado:** piloto local implementado y probado con proveedor simulado. La UI
local está en el PR del sitio (`feat/analista-asistido`), todavía **sin
despliegue de producción ni corrida real** con modelo. La ficha pública pasa a
**En desarrollo** con la evidencia local; no se declara una capacidad de
producción.

## 1. Qué se construyó

Un grafo LangGraph que responde preguntas combinando dos fuentes que ya existían
en la API, sin duplicar su lógica:

```text
preparar → modelo ─┬─ buscar_evidencia_banxico → modelo
                   ├─ consultar_indicador ─────→ modelo
                   ├─ ambas herramientas ──────→ modelo
                   ├─ final con claims validados
                   └─ abstención
```

El modelo decide si necesita evidencia documental, una serie económica o ambas.
Después de cada resultado vuelve a decidir; no hay una secuencia fija. El
servidor es la autoridad: valida el nombre de la herramienta, sus argumentos, los
límites y, al cerrar, cada afirmación contra la evidencia que se consultó.

### Herramientas

| Herramienta | Reutiliza | Entrada | Salida |
|---|---|---|---|
| `buscar_evidencia_banxico` | `BriefingBanxico.recuperar()` y `puntuar()` (léxica, sin embeddings) | `consulta` de 3 a 500 caracteres | hasta 3 fragmentos con `chunk_id`, texto y fuente |
| `consultar_indicador` | catálogo `METRICS`, `construir_sql()`, `ejecutar_lectura()` y `resumen_local()` del copiloto | 1–3 códigos WDI, años 2019–2025 y operación | filas con indicador, año, valor y unidad; SQLite `mode=ro` |

`consultar_indicador` **no** llama al modelo: recibe un plan estructurado ya
validado por Pydantic y ejecuta solo una plantilla SQL permitida. Así el grafo
tiene una sola fuente de llamadas al proveedor (`app/llm/cliente.py`) y no se
duplica el transporte, la cuota ni el presupuesto.

### Archivos

| Archivo | Responsabilidad |
|---|---|
| `app/analista/grafo.py` | estado LangGraph, nodos, límites y validación final |
| `app/analista/herramientas.py` | dos herramientas Pydantic de solo lectura |
| `app/analista/contrato.py` | citas literales y cifras contra filas consultadas |
| `app/analista/observabilidad.py` | spans `analista.run`, `analista.model` y `analista.tool.*` |
| `app/analista/service.py` | caso de uso, salud y validación de la pregunta |
| `app/api/v1/routes/analista.py` | `GET /health`, `GET /tools`, `POST /query` |
| `app/config.py` | límites `LLM_ANALISTA_*` |
| `tests/test_analista_asistido.py` | 19 pruebas de los cuatro casos, rechazos, límites y spans |
| `scripts/evaluar_analista_simulado.py` | evidencia reproducible de los cuatro casos |
| `scripts/evaluar_analista_real.py` | corrida real preparada, acotada a USD 0.50; **no ejecutada** |
| `docs/evidencia-analista-simulado.json` | trazas, eventos y procedencia de la simulación |
| `docs/evidencia-phoenix-analista.json` | recepción real en Phoenix local: 4 trazas y 17 spans sanitizados |
| `dist/dashboards/analista-asistido/` (sitio) | UI local: entrada, cuatro casos, flujo y fuentes separadas |
| `tools/verificar-analista-demo.mjs` (sitio) | 80 comprobaciones de navegador y capturas a 390/1440 |
| `artifacts/analista-demo/` (sitio) | capturas de los cuatro casos y de los estados de API |

## 2. Contrato de salida

El modelo debe cerrar con uno de estos dos objetos:

```json
{
  "answer": "texto de hasta 600 caracteres",
  "claims": [
    {"kind": "documental", "chunk_id": "BM-2026-11-05-TASA", "quote": "cita literal"},
    {"kind": "numerico", "indicator_code": "FP.CPI.TOTL.ZG", "year": 2022,
     "value": 7.8962761917, "unit": "% anual"}
  ]
}
```

o:

```json
{"abstain": true, "reason": "motivo breve"}
```

El servidor comprueba:

- `quote` es una subcadena literal (espacios normalizados) del fragmento que se
  envió al modelo, con `chunk_id` recuperado en esa corrida;
- `indicator_code`, `year`, `value` y `unit` coinciden con una fila devuelta por
  la herramienta SQL, sin tolerancia más allá de `1e-6`;
- hay entre 1 y 3 claims distintos y una respuesta de hasta 600 caracteres;
- una respuesta sin ninguna herramienta se rechaza y se pide corregir; una
  abstención explícita se acepta y no publica claims.

Cada claim se devuelve con su fuente: URL del comunicado o del indicador, fecha y
unidad. `cobertura` informa cuántos claims documentales y numéricos hay. Esto
verifica **procedencia**, no relevancia ni suficiencia; la calidad del modelo real
sigue pendiente de evaluación.

## 3. Límites y cuotas

- Punto de entrada `POST /api/v1/analista/query` con `{"question":"..."}`. El
  cuerpo se normaliza y se exige entre 5 y 500 caracteres, sin campos de más;
  una pregunta inválida responde 422 **antes** de reservar cuota o llamar al
  proveedor. La respuesta lleva `Cache-Control: no-store, max-age=0`.
- **Interruptor de consulta pública:** `ANALISTA_CONSULTA_PUBLICA_HABILITADA`
  está en `false` por omisión. Con el interruptor apagado, una solicitud válida a
  `POST /api/v1/analista/query` responde **503** antes de reservar cuota o llamar
  al proveedor. La demo simulada del sitio no depende de este interruptor. No
  cambia el comportamiento de DIC ni de las otras demos, que conservan sus
  propias credenciales y variables.
- Una reserva por corrida (`limites.reservar_run`) antes del grafo; todos los
  pasos usan `cliente.solicitar_chat`, por lo que comparten cuota y tope de salida.
- `LLM_ANALISTA_MAX_PASOS=6`, `LLM_ANALISTA_MAX_SEGUNDOS=60` y
  `LLM_ANALISTA_PRESUPUESTO_TOKENS=23000`.
- Salida por llamada acotada a `min(LLM_MAX_TOKENS, 400)`; el transporte aplica
  además el tope global `LLM_MAX_TOKENS`. El contrato pide respuestas breves para
  que respuesta y claims quepan en ese tope.
- Paradas explícitas: pasos (`AnalistaLimitePasos`), tiempo (`AnalistaTiempo`) y
  tokens (`AnalistaPresupuesto`); la evidencia insuficiente produce una
  abstención, no una respuesta inventada.
- Presupuesto monetario: `scripts/evaluar_analista_real.py` activa
  `app.llm.presupuesto` con tope **USD 0.50** y tarifa verificada de
  `gpt-4.1-mini` (`$0.40/M` entrada, `$1.60/M` salida). Si el modelo no está
  tarifado, falla antes de la primera solicitud.
- Solo lectura: no hay aprobación, escritura, MCP público ni acciones externas.

## 4. Evidencia simulada

La corrida simulada no usa red ni crédito. Reemplaza el transporte por un doble
determinista y comprueba que el grafo, las herramientas y la validación funcionan:

```bash
python scripts/evaluar_analista_simulado.py
```

Resultado observado (`docs/evidencia-analista-simulado.json`):

| Caso | Herramientas | Resultado | Claims |
|---|---|---|---|
| `banxico-solo` | Banxico | completado | 1 documental, cita literal de `BM-2026-11-05-TASA` |
| `nl-sql-solo` | indicador | completado | 1 numérico, inflación 2022 = 7.8962761917 `% anual` |
| `ambas-herramientas` | Banxico + indicador | completado | 1 documental + 1 numérico |
| `abstencion` | Banxico (sin coincidencias) | abstención | 0 claims |

Resumen: 4 casos, 3 completados, 1 abstención, 2 claims documentales, 2 claims
numéricos, 0 escrituras externas. Cada caso incluye `provenance` con la
comprobación contra el corpus y el snapshot WDI, además de su `traza` operativa y
sus eventos. La prueba `test_phoenix_exporta_spans_sanitizados` verifica los
spans con un exportador OTel en memoria.

## 5. Corrida real: bloqueo registrado

**No se ejecutó** una corrida real: en el entorno de esta entrega faltan
`LLM_API_KEY`, `LLM_MODEL` y `LLM_CUOTA_HMAC_KEY`. No se inventaron tokens,
costos ni resultados. El script real falla cerrado antes de cualquier llamada:

```bash
python scripts/evaluar_analista_real.py
# No se ejecutó la corrida real: faltan LLM_API_KEY, LLM_MODEL, LLM_CUOTA_HMAC_KEY.
# La evidencia disponible es la simulación.
```

Cuando existan credenciales aisladas, la corrida:

1. exige las tres variables y `LLM_CUOTA_HMAC_KEY`;
2. usa la misma ruta, grafo y herramientas que `POST /analista/query` con
   `{"question":"..."}`;
3. activa el presupuesto monetario con tope USD 0.50 y tarifa verificada;
4. escribe `docs/evidencia-analista-real.json`, sin sobrescribir la simulación;
5. se detiene si la siguiente solicitud no cabe en el saldo.

Antes de ejecutarla hay que confirmar que el modelo real respeta el JSON, que el
tope de 300 tokens de salida alcanza para respuesta + claims y que la cuota
compartida (MongoDB) está disponible. Esas son condiciones de la corrida real, no
resultados ya demostrados.

## 6. Phoenix privado y opcional

La exportación está **apagada por omisión**. Se activa solo con:

```bash
PHOENIX_TRACING=true
PHOENIX_OTLP_ENDPOINT=http://127.0.0.1:6006/v1/traces
PHOENIX_PROJECT_NAME=portafolio-analista
```

Genera un `TracerProvider` propio (servicio `portfolio-api-analista`), separado
del DIC. Spans:

- `analista.run`: id efímero, longitud de la pregunta, modo, orden de herramientas,
  llamadas, tokens, claims por tipo y desenlace;
- `analista.model`: paso, herramientas elegidas, tokens reportados y si fue final;
- `analista.tool.<nombre>`: paso, duración, resumen acotado y `evidencia_id`.

No se exportan pregunta, prompts, mensajes, argumentos, citas, filas, URLs,
credenciales ni IP. Si Phoenix falta o falla, el analista sigue funcionando sin
traza externa. Para levantarlo en local: `docker compose -f compose.phoenix.yml up -d`
y abrir `http://127.0.0.1:6006`. No se publica el panel.

Comprobaciones separadas:

- **Phoenix local (Docker, 29 nov 2026):** se levantó el contenedor
  `portfolio-phoenix-phoenix-1` y se ejecutó la simulación con
  `PHOENIX_PROJECT_NAME=portafolio-analista`. Phoenix recibió **4 trazas y 17
  spans** con 200 tokens reportados por traza. IDs raíz:
  `533d1131668731b37b867460d8d3ac8e`,
  `ae706e610fef0ed62d97bffa375b6cbe`,
  `0becb88b7bb50ba06d784d4caef461d9` y
  `bd6c1cd6b4ecaa3de1d316c0a33b4701`. La evidencia sanitizada está en
  `docs/evidencia-phoenix-analista.json`; no contiene pregunta, citas, cifras,
  argumentos ni credenciales.
- **Exportador en memoria (prueba):** `tests/test_analista_asistido.py` usa un
  `InMemorySpanExporter` para comprobar nombres, jerarquía y atributos. Es una
  comprobación distinta de la recepción real en Phoenix; no se presenta como la
  misma prueba.

## 7. Integración al sitio: local, no desplegada

La demo local ya existe en el PR del sitio: `dist/projects/analista-asistido.js`
monta `dist/dashboards/analista-asistido/index.html` en la ficha, con entrada
libre, cuatro ejemplos, flujo del agente, citas documentales y cifras WDI
separadas. La ficha pasa a `desarrollo`; **no** se presenta como producto
desplegado. La integración realizada:

1. módulo de proyecto con la misma navegación por tarjetas que las demás demos;
2. la consulta real usa `POST /api/v1/analista/query` con cuerpo
   `{"question":"..."}` desde el navegador, sin claves ni acceso directo a
   MongoDB; la respuesta es `Cache-Control: no-store`;
3. la UI muestra `answer`, `claims` y `fuentes`; separa visualmente
   **documental** y **numérico**, y muestra `estado: abstencion` sin inventar una
   respuesta;
4. muestra el modo (simulación local, respuesta real, abstención, cuota agotada o
   error), modelo, llamadas, tokens, `trace_id` si Phoenix está activo y
   `solo_lectura`;
5. mantiene el aviso de cero escrituras y la etiqueta «Reproducción de la
   corrida»; la demo local no hace llamadas pagadas.

Pendiente para cerrar el producto: corrida real con credenciales aisladas,
publicación del PR del sitio y despliegue. Solo entonces se podrá enlazar
evidencia real; hoy la ficha declara explícitamente la simulación.

El sitio no llama a MCP: el piloto MCP sigue siendo local y `stdio`; el analista
usa la recuperación directa de `BriefingBanxico`.

## 8. Comparación breve con otras demos

| Proyecto | Decisión de herramientas | Estado probado |
|---|---|---|
| Data Incident Commander | Sí: grafo con 7 herramientas y hasta 6 pasos | desplegado; evaluación real pendiente |
| Analista asistido | Sí: 2 herramientas, 1–2 pasos, abstención | demo local; sin corrida real ni despliegue |
| Kilómetro Cero | No: una llamada `solicitar_json` | simulado/determinista |
| The Ripple Room | No: una llamada para tres roles | simulado/determinista |
| DockMind | No: una llamada que explica métricas ya calculadas | simulado/determinista |

El detalle de por qué las tres últimas no necesitan un bucle de herramientas está
en [`REVISION-DEMOS-IA.md`](REVISION-DEMOS-IA.md). Añadir herramientas sin una
necesidad de decisión multi-paso solo incrementaría costo y superficie de error.
