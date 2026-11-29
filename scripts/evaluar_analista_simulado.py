"""Evalúa el piloto del analista con un proveedor simulado y guarda evidencia.

    python scripts/evaluar_analista_simulado.py
    python scripts/evaluar_analista_simulado.py --salida docs/otra.json --forzar

La corrida NO hace llamadas de red ni gasta crédito: reemplaza el transporte por
un doble determinista. Verifica los cuatro escenarios del piloto (Banxico solo,
serie solo, ambas herramientas y abstención), que cada afirmación se vincule a la
evidencia consultada y que no haya escrituras.

La corrida real, si existen credenciales, es un paso separado y acotado a USD 0.50
(ver docs/ANALISTA-ASISTIDO.md). Este script no la ejecuta.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

RAIZ = Path(__file__).resolve().parents[1]
if str(RAIZ) not in sys.path:
    sys.path.insert(0, str(RAIZ))

from app.analista import observabilidad  # noqa: E402
from app.analista.service import AnalistaAsistido  # noqa: E402
from app.config import BACKEND_DIR, Settings  # noqa: E402
from app.llm import cliente, limites  # noqa: E402
from app.nl_sql.service import CopilotoNlSql  # noqa: E402
from app.rag_banxico.service import BriefingBanxico  # noqa: E402

CITA_TASA = (
    "El 5 de noviembre de 2026, la Junta de Gobierno redujo en 25 puntos base "
    "el objetivo de la tasa interbancaria a un día, a 6.25%."
)

CASOS: list[dict[str, Any]] = [
    {
        "id": "banxico-solo",
        "pregunta": "¿Qué decidió Banxico sobre la tasa en noviembre de 2026?",
        "esperado": ["buscar_evidencia_banxico"],
        "pasos": [
            (
                "herramienta",
                "buscar_evidencia_banxico",
                {"consulta": "decisión sobre la tasa y vigencia"},
            ),
            (
                "final",
                {
                    "answer": (
                        "Banxico redujo la tasa objetivo a 6.25% en su anuncio "
                        "de noviembre de 2026."
                    ),
                    "claims": [
                        {
                            "kind": "documental",
                            "chunk_id": "BM-2026-11-05-TASA",
                            "quote": CITA_TASA,
                        }
                    ],
                },
            ),
        ],
    },
    {
        "id": "nl-sql-solo",
        "pregunta": "¿En qué año fue mayor la inflación entre 2019 y 2025?",
        "esperado": ["consultar_indicador"],
        "pasos": [
            (
                "herramienta",
                "consultar_indicador",
                {
                    "indicadores": ["FP.CPI.TOTL.ZG"],
                    "anio_inicio": 2019,
                    "anio_fin": 2025,
                    "operacion": "maximo",
                },
            ),
            (
                "final",
                {
                    "answer": "La inflación anual más alta del periodo fue 7.90% en 2022.",
                    "claims": [
                        {
                            "kind": "numerico",
                            "indicator_code": "FP.CPI.TOTL.ZG",
                            "year": 2022,
                            "value": 7.8962761917,
                            "unit": "% anual",
                        }
                    ],
                },
            ),
        ],
    },
    {
        "id": "ambas-herramientas",
        "pregunta": "¿Cómo se relacionan la decisión de tasa y la inflación de 2022?",
        "esperado": ["buscar_evidencia_banxico", "consultar_indicador"],
        "pasos": [
            (
                "herramientas",
                [
                    (
                        "buscar_evidencia_banxico",
                        {"consulta": "decisión sobre la tasa"},
                    ),
                    (
                        "consultar_indicador",
                        {
                            "indicadores": ["FP.CPI.TOTL.ZG"],
                            "anio_inicio": 2022,
                            "anio_fin": 2022,
                            "operacion": "tendencia",
                        },
                    ),
                ],
            ),
            (
                "final",
                {
                    "answer": (
                        "Banxico redujo la tasa a 6.25% mientras la inflación "
                        "anual de 2022 fue 7.90%."
                    ),
                    "claims": [
                        {
                            "kind": "documental",
                            "chunk_id": "BM-2026-11-05-TASA",
                            "quote": CITA_TASA,
                        },
                        {
                            "kind": "numerico",
                            "indicator_code": "FP.CPI.TOTL.ZG",
                            "year": 2022,
                            "value": 7.8962761917,
                            "unit": "% anual",
                        },
                    ],
                },
            ),
        ],
    },
    {
        "id": "abstencion",
        "pregunta": "¿Cuál es la capital de Francia según Banxico?",
        "esperado": ["buscar_evidencia_banxico"],
        "pasos": [
            (
                "herramienta",
                "buscar_evidencia_banxico",
                {"consulta": "capital de Francia"},
            ),
            (
                "final",
                {
                    "abstain": True,
                    "reason": (
                        "El corpus de Banxico no contiene evidencia sobre la "
                        "capital de Francia."
                    ),
                },
            ),
        ],
    },
]


class ProveedorGuiado:
    """Doble determinista: sigue la secuencia del caso y no usa red."""

    def __init__(self) -> None:
        self.caso: dict[str, Any] | None = None
        self.paso = 0
        self.llamadas = 0

    def empezar(self, caso: dict[str, Any]) -> None:
        self.caso = caso
        self.paso = 0

    def __call__(self, settings, payload, *, timeout=None):
        assert self.caso is not None
        self.llamadas += 1
        self.paso += 1
        pasos = self.caso["pasos"]
        if self.paso > len(pasos):
            raise AssertionError("El modelo simulado pidió más pasos de los previstos.")
        paso = pasos[self.paso - 1]
        tipo = paso[0]
        if tipo == "herramienta":
            nombre, argumentos = paso[1], paso[2]
            return {
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": "",
                            "tool_calls": [
                                {
                                    "id": f"call-{self.paso}",
                                    "type": "function",
                                    "function": {
                                        "name": nombre,
                                        "arguments": json.dumps(argumentos, ensure_ascii=False),
                                    },
                                }
                            ],
                        }
                    }
                ],
                "usage": {"total_tokens": 100, "prompt_tokens": 70, "completion_tokens": 30},
            }
        if tipo == "herramientas":
            contenido = paso[1]
            return {
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": "",
                            "tool_calls": [
                                {
                                    "id": f"call-{self.paso}-{indice + 1}",
                                    "type": "function",
                                    "function": {
                                        "name": nombre,
                                        "arguments": json.dumps(argumentos, ensure_ascii=False),
                                    },
                                }
                                for indice, (nombre, argumentos) in enumerate(contenido)
                            ],
                        }
                    }
                ],
                "usage": {"total_tokens": 100, "prompt_tokens": 70, "completion_tokens": 30},
            }
        contenido = paso[1]
        return {
            "choices": [
                {
                    "message": {
                        "role": "assistant",
                        "content": json.dumps(contenido, ensure_ascii=False),
                    }
                }
            ],
            "usage": {"total_tokens": 100, "prompt_tokens": 70, "completion_tokens": 30},
        }


class DbFalsa:
    ping = False
    client = None


def ajustes(db_path: Path) -> Settings:
    return Settings(
        _env_file=None,
        rag_banxico_corpus_path=str(
            BACKEND_DIR / "data" / "snapshots" / "banxico" / "corpus.json"
        ),
        nl_sql_data_path=str(
            BACKEND_DIR / "data" / "snapshots" / "copiloto" / "data.json"
        ),
        nl_sql_db_path=str(db_path),
        nl_sql_audit_enabled=False,
        llm_base_url="https://proveedor-simulado.invalid/v1",
        llm_api_key="clave-ficticia-de-evaluacion",
        llm_model="mock-analista-v1",
        llm_consultas_por_minuto=120,
        llm_analista_max_pasos=6,
        llm_analista_max_segundos=60,
        llm_analista_presupuesto_tokens=23_000,
    )


def _provenance(
    resultado: dict[str, Any],
    corpus: dict[str, Any],
    datos: dict[str, Any],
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
                    "source_title": source.get("title"),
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


def evaluar() -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="analista-eval-") as carpeta:
        settings = ajustes(Path(carpeta) / "wdi.sqlite3")
        servicio = AnalistaAsistido(
            settings,
            BriefingBanxico(DbFalsa(), settings),
            CopilotoNlSql(None, settings),
        )
        proveedor = ProveedorGuiado()
        original = cliente.post_chat
        original_run = limites.reservar_run
        cliente.post_chat = proveedor
        limites.reservar_run = lambda *a, **k: {"visitante_del_dia": 1}
        observabilidad.reiniciar()
        try:
            filas: list[dict[str, Any]] = []
            for caso in CASOS:
                proveedor.empezar(caso)
                resultado = servicio.consultar(caso["pregunta"])
                procedencias, comprobaciones = _provenance(
                    resultado, servicio.banxico.corpus, servicio.nl_sql.data
                )
                esperado = set(caso["esperado"])
                usadas = set(resultado["herramientas_usadas"])
                if caso["id"] == "abstencion":
                    checks = {
                        "herramientas_esperadas": usadas == esperado,
                        "abstencion": bool(resultado["abstencion"]),
                        "sin_afirmaciones": resultado["claims"] == [],
                        "sin_escrituras": resultado["external_writes"] == 0,
                    }
                else:
                    checks = {
                        "herramientas_esperadas": usadas == esperado,
                        "estado_completado": resultado["estado"] == "completado",
                        "claims_vinculados": bool(procedencias)
                        and all(comprobaciones),
                        "sin_escrituras": resultado["external_writes"] == 0,
                    }
                if caso["id"] == "ambas-herramientas":
                    checks["dos_tipos_de_claim"] = {
                        claim["kind"] for claim in resultado["claims"]
                    } == {"documental", "numerico"}
                filas.append(
                    {
                        "id": caso["id"],
                        "pregunta": caso["pregunta"],
                        "esperado": caso["esperado"],
                        "modo_ejecucion": "simulado",
                        "resultado": {
                            "estado": resultado["estado"],
                            "abstencion": resultado["abstencion"],
                            "answer": resultado["answer"],
                            "herramientas_usadas": resultado["herramientas_usadas"],
                            "pasos": resultado["pasos"],
                            "llamadas_modelo": resultado["llamadas_modelo"],
                            "llamadas_herramientas": resultado["llamadas_herramientas"],
                            "tokens_consumidos": resultado["tokens_consumidos"],
                            "claims": resultado["claims"],
                            "fuentes": resultado["fuentes"],
                            "cobertura": resultado["cobertura"],
                            "solo_lectura": resultado["solo_lectura"],
                            "external_writes": resultado["external_writes"],
                            "trace_id": resultado.get("trace_id"),
                        },
                        "provenance": procedencias,
                        "checks": checks,
                        "traza": resultado["traza"],
                        "eventos": resultado["eventos"],
                    }
                )
                if not all(checks.values()):
                    raise AssertionError(
                        f"El caso {caso['id']} no cumplió: "
                        + ", ".join(clave for clave, valor in checks.items() if not valor)
                    )
            return {
                "generado_en": datetime.now(timezone.utc).isoformat(),
                "modo": "simulado",
                "proveedor": "doble-determinista",
                "modelo": "mock-analista-v1",
                "llamadas_reales": 0,
                "costo_usd": 0.0,
                "phoenix": {
                    **observabilidad.estado_publico(),
                    "nota": (
                        "La exportación privada está apagada por omisión; si está "
                        "activada, los trace_id de cada caso quedan en el resultado. "
                        "Las pruebas cubren los spans con un exportador en memoria."
                    ),
                },
                "corpus": {
                    "snapshot": servicio.banxico.corpus.get("snapshot"),
                    "chunks": len(servicio.banxico.corpus["chunks"]),
                    "retrieval": "lexical",
                },
                "indicadores": {
                    "snapshot_date": servicio.nl_sql.data.get("snapshot_date"),
                    "observations": len(servicio.nl_sql.rows),
                    "engine": "sqlite-read-only",
                },
                "casos": filas,
                "resumen": {
                    "casos": len(filas),
                    "completados": sum(
                        1 for fila in filas if fila["resultado"]["estado"] == "completado"
                    ),
                    "abstenciones": sum(
                        1 for fila in filas if fila["resultado"]["abstencion"]
                    ),
                    "claims_documentales": sum(
                        1
                        for fila in filas
                        for claim in fila["resultado"]["claims"]
                        if claim["kind"] == "documental"
                    ),
                    "claims_numericos": sum(
                        1
                        for fila in filas
                        for claim in fila["resultado"]["claims"]
                        if claim["kind"] == "numerico"
                    ),
                    "escrituras_externas": sum(
                        fila["resultado"]["external_writes"] for fila in filas
                    ),
                },
            }
        finally:
            cliente.post_chat = original
            limites.reservar_run = original_run
            observabilidad.reiniciar()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--salida",
        type=Path,
        default=RAIZ / "docs" / "evidencia-analista-simulado.json",
    )
    parser.add_argument(
        "--forzar",
        action="store_true",
        help="Reemplaza el archivo de evidencia si ya existe.",
    )
    args = parser.parse_args()
    if args.salida.exists() and not args.forzar:
        raise SystemExit(
            f"El destino ya existe: {args.salida}. Usa --forzar para reemplazarlo."
        )
    evidencia = evaluar()
    args.salida.parent.mkdir(parents=True, exist_ok=True)
    args.salida.write_text(
        json.dumps(evidencia, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    resumen = evidencia["resumen"]
    print(
        "simulación completada: "
        f"{resumen['casos']} casos, {resumen['completados']} completados, "
        f"{resumen['abstenciones']} abstención(es), "
        f"{resumen['escrituras_externas']} escrituras externas"
    )
    print(f"evidencia: {args.salida}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
