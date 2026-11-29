# Cierre del piloto Data Incident Commander · 2026-11-28

## Estado de los PR

| PR | Cabeza | Estado | CI |
|---|---|---|---|
| API #4 | `d7a06b1` | abierto, clean | integridad, dominio, MongoDB e imagen Docker en verde |
| Sitio #8 | `4ec2cd6` | abierto, clean | integridad, imágenes, build y navegador en verde |
| API #3 (auditoría) | `70026ba` | abierto, unstable | `Dominio sin infraestructura` en fallo; requiere rebase |
| Sitio #7 (auditoría) | `c61b68e` | abierto, dirty | `Integridad del sitio` en fallo; requiere rebase |

Producción no se tocó en esta ronda. Los SHA de esta tabla son la cabeza
funcional; la rama puede avanzar con commits de documentación posteriores.

## Credenciales

Comprobadas por presencia, sin imprimir valores:

```text
LLM_API_KEY: ausente
LLM_MODEL: ausente
LLM_CUOTA_HMAC_KEY: ausente
```

No se generó una HMAC efímera porque tampoco hay proveedor ni modelo. La corrida
real queda **BLOQUEADA** por el entorno, no por el código.

Comando exacto para el entorno aislado que tenga las tres variables:

```bash
PHOENIX_TRACING=true \
PHOENIX_OTLP_ENDPOINT=http://127.0.0.1:6006/v1/traces \
python scripts/evaluar_agente_dic.py --proveedor openai \
  --caso i13 --caso i14 --max-costo-usd 0.50 \
  --salida /tmp/evaluacion-dic-real.json
```

El evaluador exige además una tarifa verificada para el modelo; `gpt-4.1-mini`
es la única verificada en `TARIFAS`. Si el modelo no está tarifado, aborta antes
de la primera solicitud. La reserva monetaria se aplica antes de cada POST y
cada reintento vuelve a reservar.

## Phoenix local

```bash
docker compose -f compose.phoenix.yml --profile phoenix up -d
# UI: http://localhost:6006 · proyecto: portafolio-dic
```

- Imagen fijada `arizephoenix/phoenix:22.1.0`.
- SQLite en `phoenix_data`; los puertos se publican solo en `127.0.0.1`.
- Autenticación local desactivada; no hay cuenta ni clave externa.

Verificación ya realizada y reutilizada:

- Dos corridas sintéticas en `portafolio-dic`: `81de53af…` (`perfil_copia→linaje`)
  y `e4bcca87…` (`perfil_copia→validaciones`).
- 6 spans por corrida (raíz, 3 modelo, 2 herramientas), 360 tokens reportados,
  desenlace `completado`, modo `simulado`.
- UI revisada en ambos detalles; sin campos sensibles.
- Reinicio del contenedor conservó los mismos `trace_id`.
- Evidencia: `docs/evidencia-phoenix.json`, `docs/evidencia-phoenix-ui.png`.

## Selector de dos casos

Se añadió `--caso` repetible y pruebas para el selector. La ejecución simulada
con `i13`/`i14` produjo dos rutas distintas y evidencia reproducible:

```text
i13 · run DI-05B6D2A8C8 · trace 6d62d68b…f020 · perfil_copia→linaje · quarantine
i14 · run DI-1077719E00 · trace 0d4f1fde…daa2 · perfil_copia→validaciones · fullreload
```

Archivo: `docs/trazas/evaluacion-selector-simulado.json`. Los tokens de esa
simulación no son representativos de un modelo real.

## Presupuesto

- Tope duro: **USD 0.50** para la corrida real completa.
- La reserva por POST incluye cuerpo UTF-8 exacto, 256 tokens de margen de
  plantilla, esquemas de herramientas y `max_tokens`.
- Conciliación con `usage`; timeout/5xx/sin uso conserva la reserva.
- Sin tarifa verificada: cero solicitudes.
- Pruebas: `tests/test_presupuesto_llm.py` y `tests/test_eval_agente_dic.py`.

## Estado final

| Punto | Estado | Evidencia |
|---|---|---|
| API #4 / sitio #8 heads y CI | **VERIFICADO** | `cf76cf9` / `4ec2cd6`, ambos clean |
| PR de auditoría #3/#7 | **VERIFICADO** (estado) | #3 CI en fallo; #7 dirty y CI en fallo |
| Credenciales y tarifa | **BLOQUEADO** | faltan `LLM_API_KEY`, `LLM_MODEL`, `LLM_CUOTA_HMAC_KEY` |
| Phoenix local y conexión | **VERIFICADO** | panel y proyecto `portafolio-dic` |
| Dos corridas con OpenAI | **BLOQUEADO** | no se hizo ninguna llamada; comando exacto arriba |
| Misma corrida en Phoenix | **PARCIAL** | dos simuladas verificadas; real pendiente |
| Misma corrida en el sitio | **PARCIAL** | flujo 32/32 y etiquetas; real pendiente |
| Presupuesto por POST y tope 0.50 | **VERIFICADO** | pruebas de reserva, conciliación y fallo ambiguo |
| Una sola interfaz `/agent` | **VERIFICADO** | pestaña de #8; #7 debe retirar `agent-button` |
| Producción | **VERIFICADO** | sin despliegue en esta ronda |

## Orden de integración efectivo

1. **API #4** y **Sitio #8** primero (clean y CI verde).
2. Rebasear **API #3**; corregir su CI, conservar presupuesto por run y por POST.
3. Rebasear **Sitio #7**; retirar el panel `/agent` duplicado, conservar
   catálogo/telemetría/fichas y regenerar evidencia.
4. No fusionar #3/#7 antes de corregir sus fallos de CI.

Detalle: [`INTEGRACION-PRS-DIC.md`](INTEGRACION-PRS-DIC.md).
