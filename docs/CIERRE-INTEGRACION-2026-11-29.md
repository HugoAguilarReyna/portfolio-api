# Cierre de integración · Data Incident Commander · 2026-11-29

Producción y VPS quedan fuera. Los workflows de `push` a `main` ejecutan pruebas y
el stack de CI; no publican en el VPS ni despliegan producción.

## Integrado en `main`

| Repo | PR | Commit de merge | Estado |
|---|---|---|---|
| portfolio-api | #4 | `bd14c8a` | fusionado; CI de main ejecutado |
| portafolio-hugo-aguilar | #8 | `d22a1b4` | fusionado; CI de main ejecutado |

Contrato comprobado: el sitio consume `POST /runs/{id}/agent`, `eventos`, `traza`,
`recomendacion` y `observabilidad.phoenix`; la API integrada mantiene el flujo
determinista y la pestaña de reproducción.

## PR de auditoría

| PR | Cabeza | Estado | CI |
|---|---|---|---|
| API #3 | `25c02cd` | abierto y clean | **4/4 success** |
| Sitio #7 | `e2aefa3` | abierto y clean | integridad, imágenes y build success; navegador en curso al cierre |

API #3 conserva:

- presupuesto de tokens por corrida;
- reserva monetaria por POST con conciliación y retención ante fallo ambiguo;
- métricas por categoría, selector de casos, `run_id`/`trace_id` y baseline
  determinista;
- corrección del umbral léxico de Banxico que rompía el test MCP.

Sitio #7 conserva:

- catálogo/contrato de demos y las cinco fichas embebidas con `demo.modo=ficha`;
- la interfaz única de **«Flujo del agente»**; se retiró el panel `agent-button`
  duplicado y su verificador;
- evidencia regenerada para 18 fichas y 4 áreas.

## Evaluación real

Comprobación de secretos por presencia, sin imprimir valores:

```text
LLM_API_KEY: ausente
LLM_MODEL: ausente
LLM_CUOTA_HMAC_KEY: ausente
```

El comando exacto se ejecutó y abortó antes de cualquier POST:

```bash
python scripts/evaluar_agente_dic.py --proveedor openai \
  --caso i13 --caso i14 --max-costo-usd 0.50 \
  --salida /tmp/evaluacion-dic-real.json
```

Salida: «El proveedor openai requiere en el entorno: LLM_API_KEY, LLM_MODEL,
LLM_CUOTA_HMAC_KEY. No se inició la corrida (no se hizo ninguna llamada).»

- Llamadas reales: **0**.
- Gasto real: **USD 0.00**.
- Tope conservado: **USD 0.50**.
- La tarifa de `gpt-4.1-mini` está respaldada por la página oficial de OpenAI:
  $0.40/M entrada y $1.60/M salida.

Por tanto, la corrida con modelo real queda **BLOQUEADA**, no verificada.

## Verificación integrada en simulación

Desde el commit `bd14c8a` se ejecutaron los dos casos con el doble simulado y
Phoenix local:

```bash
PHOENIX_TRACING=true \
PHOENIX_OTLP_ENDPOINT=http://127.0.0.1:6006/v1/traces \
PHOENIX_PROJECT_NAME=portafolio-dic-integrado \
python scripts/evaluar_agente_dic.py --proveedor simulado \
  --caso i13 --caso i14 --salida /tmp/evaluacion-dic-integrada.json
```

| Caso | run_id | trace_id | Herramientas | Plan | Latencia |
|---|---|---|---|---|---:|
| i13 | `DI-A0EE6BFBB3` | `c62778c7ff22f9c213dc50bc01e5788b` | `perfil_copia→linaje` | quarantine | 349 ms |
| i14 | `DI-CBFC369FD1` | `beeae085ef3a62152a0f41a1c79fbd78` | `perfil_copia→validaciones` | fullreload | 24 ms |

- Phoenix: proyecto `portafolio-dic-integrado`, 2 trazas y 6 spans por traza.
- Modo registrado: `simulado`; modelo `mock-agente-v1`.
- La simulación no reporta tokens de proveedor; no se usan como cifras reales.
- Evidencia: `docs/trazas/evaluacion-integrada-simulada.json`.

La verificación previa de Phoenix (dos trazas con 360 tokens, UI y persistencia)
sigue en `docs/evidencia-phoenix.json` y `docs/evidencia-phoenix-ui.png`.

## Interfaz del sitio

- `npm run verificar`: **96/96**.
- `npm run verificar:agente-flujo`: **32/32**.
- `npm run verificar:config`: **8/8**.
- `npm run verificar:produccion`: **5/5**.
- La etiqueta **«MODELO REAL»** solo se emite para un modelo no simulado; la
  corrida real no se ejecutó, por lo que no se presenta como verificada.
- La pestaña conserva **«Reproducción de la corrida»**.

## Tabla final

| Punto | Estado | Evidencia |
|---|---|---|
| API #4 fusionado en main | **VERIFICADO** | `bd14c8a` |
| Sitio #8 fusionado en main | **VERIFICADO** | `d22a1b4` |
| Contrato API ↔ sitio | **VERIFICADO** | referencias y CI |
| API #3 actualizado y CI | **VERIFICADO** | `25c02cd`, 4/4 |
| Sitio #7 actualizado y CI | **PARCIAL** | `e2aefa3`; navegador pendiente al cierre |
| Una sola interfaz `/agent` | **VERIFICADO** | solo pestaña de flujo; `agent-button` retirado |
| Phoenix local | **VERIFICADO** | 2 trazas integradas, 6 spans cada una |
| Corrida real con OpenAI | **BLOQUEADO** | faltan las tres credenciales; 0 llamadas |
| Misma corrida en Phoenix/sitio | **PARCIAL** | integración simulada; real bloqueada |
| Presupuesto por POST y tope 0.50 | **VERIFICADO** | pruebas de `presupuesto.py` y evaluador |
| Producción/VPS | **VERIFICADO fuera de alcance** | sin despliegue |

## Comandos de reproducción

```bash
# API main
python -m pytest -q

# Sitio main
npm run verificar
npm run verificar:agente-flujo
npm run verificar:config
npm run verificar:produccion

# Phoenix local
docker compose -f compose.phoenix.yml --profile phoenix up -d
```

No se desplegó al VPS ni se modificó producción.
