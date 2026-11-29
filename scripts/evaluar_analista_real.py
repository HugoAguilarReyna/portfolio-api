"""Corrida real y aislada del analista, acotada a USD 0.50.

    python scripts/evaluar_analista_real.py

No se ejecutó en esta entrega: el entorno no tiene `LLM_API_KEY`, `LLM_MODEL` ni
`LLM_CUOTA_HMAC_KEY`, y la cuota compartida exige MongoDB. El script falla antes
de cualquier llamada si falta una credencial, si el modelo no tiene tarifa
verificada o si el presupuesto no permite la siguiente solicitud.

La corrida usa exactamente el mismo grafo y las mismas herramientas que la ruta
HTTP. El tope monetario se aplica en el transporte compartido
(`app.llm.presupuesto`), no en este script. La evidencia se escribe en
`docs/evidencia-analista-real.json`; nunca sustituye a la simulación.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

RAIZ = Path(__file__).resolve().parents[1]
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))

from app.analista.service import AnalistaAsistido  # noqa: E402
from app.config import Settings  # noqa: E402
from app.llm import cliente, contexto, presupuesto  # noqa: E402
from app.nl_sql.service import CopilotoNlSql  # noqa: E402
from app.rag_banxico.service import BriefingBanxico  # noqa: E402

TARIFAS = {"gpt-4.1-mini": (0.40, 1.60)}
MAX_COSTO_USD = 0.50
IDENTIFICADOR_EVALUACION = "evaluacion-analista"
CASOS = [
    {
        "id": "banxico-solo",
        "pregunta": "¿Qué decidió Banxico sobre la tasa en noviembre de 2026?",
        "esperado": ["buscar_evidencia_banxico"],
    },
    {
        "id": "nl-sql-solo",
        "pregunta": "¿En qué año fue mayor la inflación entre 2019 y 2025?",
        "esperado": ["consultar_indicador"],
    },
    {
        "id": "ambas-herramientas",
        "pregunta": "¿Cómo se relacionan la decisión de tasa y la inflación de 2022?",
        "esperado": ["buscar_evidencia_banxico", "consultar_indicador"],
    },
    {
        "id": "abstencion",
        "pregunta": "¿Cuál es la capital de Francia según Banxico?",
        "esperado": ["buscar_evidencia_banxico"],
    },
]


def _provenance(
    resultado: dict[str, Any], corpus: dict[str, Any], datos: dict[str, Any]
) -> tuple[list[dict[str, Any]], list[bool]]:
    chunks = {fila["chunk_id"]: fila for fila in corpus["chunks"]}
    fuentes = {fila["source_id"]: fila for fila in corpus["sources"]}
    observaciones = {
        (fila["indicator_code"], fila["year"]): fila
        for fila in datos["observations"]
    }
    fuentes_indicador = {
        fila["indicator_code"]: fila for fila in datos["sources"]
    }
    procedencias: list[dict[str, Any]] = []
    comprobaciones: list[bool] = []
    for claim in resultado.get("claims") or []:
        if claim["kind"] == "documental":
            chunk = chunks.get(claim["chunk_id"]) or {}
            literal = " ".join(claim["quote"].split()) in " ".join(
                str(chunk.get("content") or "").split()
            )
            source = fuentes.get(str(chunk.get("source_id"))) or {}
            procedencias.append(
                {
                    "kind": "documental",
                    "chunk_id": claim["chunk_id"],
                    "quote": claim["quote"],
                    "literal_en_fragmento": literal,
                    "source_url": source.get("url"),
                }
            )
            comprobaciones.append(literal and bool(source.get("url")))
        elif claim["kind"] == "numerico":
            fila = observaciones.get((claim["indicator_code"], claim["year"]))
            coincide = bool(fila) and (
                float(fila["value"]) == float(claim["value"])
                and fila["unit"] == claim["unit"]
            )
            fuente = fuentes_indicador.get(claim["indicator_code"]) or {}
            procedencias.append(
                {
                    "kind": "numerico",
                    "indicator_code": claim["indicator_code"],
                    "year": claim["year"],
                    "value": claim["value"],
                    "unit": claim["unit"],
                    "coincide_con_fila": coincide,
                    "source_url": fuente.get("url"),
                }
            )
            comprobaciones.append(coincide and bool(fuente.get("url")))
    return procedencias, comprobaciones


def _settings() -> Settings:
    faltantes = [
        nombre
        for nombre in ("LLM_API_KEY", "LLM_MODEL", "LLM_CUOTA_HMAC_KEY")
        if not (os.environ.get(nombre) or "").strip()
    ]
    if faltantes:
        raise SystemExit(
            "No se ejecutó la corrida real: faltan "
            + ", ".join(faltantes)
            + ". La evidencia disponible es la simulación."
        )
    ajustes = Settings(_env_file=None)
    if not (ajustes.llm_base_url or "").strip():
        ajustes = ajustes.model_copy(
            update={"llm_base_url": "https://api.openai.com/v1"}
        )
    if ajustes.llm_model not in TARIFAS:
        raise SystemExit(
            f"El modelo «{ajustes.llm_model}» no tiene tarifa verificada; "
            "no se hizo ninguna solicitud."
        )
    return ajustes


def evaluar(settings: Settings) -> dict[str, Any]:
    servicio = AnalistaAsistido(
        settings,
        BriefingBanxico(None, settings),
        CopilotoNlSql(None, settings),
    )
    gestor = presupuesto.PresupuestoMonetario.para_modelo(
        tope_usd=MAX_COSTO_USD,
        modelo=str(settings.llm_model),
        tarifas=TARIFAS,
    )
    filas: list[dict[str, Any]] = []
    token_ip = contexto.fijar_ip(IDENTIFICADOR_EVALUACION)
    try:
        with presupuesto.usar(gestor):
            for caso in CASOS:
                try:
                    resultado = servicio.consultar(caso["pregunta"])
                except presupuesto.PresupuestoAgotado as exc:
                    filas.append(
                        {
                            "id": caso["id"],
                            "ok": False,
                            "motivo": "presupuesto",
                            "detalle": str(exc),
                        }
                    )
                    break
                except Exception as exc:  # noqa: BLE001 - se registra, no se oculta
                    filas.append(
                        {
                            "id": caso["id"],
                            "ok": False,
                            "motivo": type(exc).__name__,
                            "detalle": str(exc)[:500],
                        }
                    )
                    break
                procedencias, comprobaciones = _provenance(
                    resultado, servicio.banxico.corpus, servicio.nl_sql.data
                )
                usadas = set(resultado["herramientas_usadas"])
                esperadas = set(caso["esperado"])
                checks = {
                    "herramientas_esperadas": usadas == esperadas,
                    "sin_escrituras": resultado["external_writes"] == 0,
                }
                if caso["id"] == "abstencion":
                    checks["abstencion"] = bool(resultado["abstencion"])
                    checks["sin_afirmaciones"] = resultado["claims"] == []
                else:
                    checks["estado_completado"] = (
                        resultado["estado"] == "completado"
                    )
                    checks["claims_vinculados"] = bool(procedencias) and all(
                        comprobaciones
                    )
                if caso["id"] == "ambas-herramientas":
                    checks["dos_tipos_de_claim"] = {
                        claim["kind"] for claim in resultado["claims"]
                    } == {"documental", "numerico"}
                filas.append(
                    {
                        "id": caso["id"],
                        "pregunta": caso["pregunta"],
                        "esperado": caso["esperado"],
                        "ok": all(checks.values()),
                        "resultado": {
                            "estado": resultado["estado"],
                            "abstencion": resultado["abstencion"],
                            "answer": resultado["answer"],
                            "herramientas_usadas": resultado["herramientas_usadas"],
                            "pasos": resultado["pasos"],
                            "llamadas_modelo": resultado["llamadas_modelo"],
                            "llamadas_herramientas": resultado[
                                "llamadas_herramientas"
                            ],
                            "tokens_consumidos": resultado["tokens_consumidos"],
                            "claims": resultado["claims"],
                            "fuentes": resultado["fuentes"],
                            "trace_id": resultado.get("trace_id"),
                            "external_writes": resultado["external_writes"],
                        },
                        "provenance": procedencias,
                        "checks": checks,
                        "traza": resultado["traza"],
                        "eventos": resultado["eventos"],
                    }
                )
    finally:
        contexto.restablecer(token_ip)
    return {
        "generado_en": datetime.now(timezone.utc).isoformat(),
        "modo": "real",
        "proveedor": "openai-compatible",
        "modelo": str(settings.llm_model),
        "tope_usd": MAX_COSTO_USD,
        "presupuesto": gestor.resumen(),
        "casos": filas,
        "resumen": {
            "casos": len(filas),
            "ok": sum(1 for fila in filas if fila.get("ok")),
            "fallidos": sum(1 for fila in filas if not fila.get("ok")),
            "escrituras_externas": sum(
                int((fila.get("resultado") or {}).get("external_writes", 0))
                for fila in filas
            ),
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--salida",
        type=Path,
        default=RAIZ / "docs" / "evidencia-analista-real.json",
    )
    parser.add_argument("--forzar", action="store_true")
    args = parser.parse_args()
    if args.salida.exists() and not args.forzar:
        raise SystemExit(
            f"El destino ya existe: {args.salida}. Usa --forzar para reemplazarlo."
        )
    settings = _settings()
    evidencia = evaluar(settings)
    args.salida.parent.mkdir(parents=True, exist_ok=True)
    args.salida.write_text(
        json.dumps(evidencia, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(
        f"corrida real: {evidencia['resumen']['casos']} casos, "
        f"{evidencia['resumen']['ok']} correctos, "
        f"USD {evidencia['presupuesto']['gastado_usd']:.6f}"
    )
    print(f"evidencia: {args.salida}")
    return 0 if evidencia["resumen"]["fallidos"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
