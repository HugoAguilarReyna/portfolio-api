"""Herramientas de solo lectura del analista asistido.

El catálogo es deliberadamente pequeño y cerrado:

* ``buscar_evidencia_banxico`` reutiliza la recuperación léxica del briefing y
  devuelve fragmentos literales con su fuente;
* ``consultar_indicador`` reutiliza el catálogo y las plantillas SQL del copiloto
  NL-to-SQL. No pide SQL al modelo ni abre una segunda conexión de escritura.

El modelo elige una, otra o ambas según la pregunta. El servidor valida nombre y
argumentos antes de ejecutar y solo entrega resultados acotados.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Callable, Literal

from langchain_core.utils.function_calling import convert_to_openai_tool
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from app.nl_sql.service import METRICS, SUPPORTED_YEARS, QuestionError

if TYPE_CHECKING:  # pragma: no cover - solo para tipos
    from app.analista.service import AnalistaAsistido


Indicador = Literal[
    "NY.GDP.MKTP.KD.ZG",
    "FP.CPI.TOTL.ZG",
    "SL.UEM.TOTL.ZS",
]
Operacion = Literal["tendencia", "comparacion", "maximo", "minimo"]


class ConsultaBanxico(BaseModel):
    """Argumentos de la búsqueda documental."""

    model_config = ConfigDict(extra="forbid")

    consulta: str = Field(
        min_length=3,
        max_length=500,
        description="Tema a buscar en los comunicados e informes de Banxico.",
    )


class ConsultaIndicador(BaseModel):
    """Plan estructurado que acepta la herramienta de series económicas."""

    model_config = ConfigDict(extra="forbid")

    indicadores: list[Indicador] = Field(
        min_length=1,
        max_length=3,
        description="Uno a tres códigos WDI del catálogo cerrado.",
    )
    anio_inicio: int = Field(ge=SUPPORTED_YEARS[0], le=SUPPORTED_YEARS[1])
    anio_fin: int = Field(ge=SUPPORTED_YEARS[0], le=SUPPORTED_YEARS[1])
    operacion: Operacion = Field(
        description=(
            "tendencia para una serie; comparacion para dos o tres indicadores; "
            "maximo o minimo para ordenar un solo indicador."
        )
    )

    @model_validator(mode="after")
    def _operacion_coherente(self) -> "ConsultaIndicador":
        if self.anio_inicio > self.anio_fin:
            raise ValueError("El año inicial no puede ser mayor que el final.")
        if self.operacion in {"maximo", "minimo"} and len(self.indicadores) != 1:
            raise ValueError("Máximo o mínimo requiere exactamente un indicador.")
        if self.operacion == "comparacion" and len(self.indicadores) < 2:
            raise ValueError("La comparación requiere dos o tres indicadores.")
        if len(self.indicadores) > 1 and self.operacion != "comparacion":
            raise ValueError("Varios indicadores requieren la operación comparacion.")
        return self


@dataclass(frozen=True)
class Herramienta:
    nombre: str
    descripcion: str
    modelo: type[BaseModel]
    ejecutar: Callable[["AnalistaAsistido", BaseModel], dict[str, Any]]

    def esquema(self) -> dict[str, Any]:
        esquema = convert_to_openai_tool(self.modelo)
        funcion = esquema.setdefault("function", {})
        funcion["name"] = self.nombre
        funcion["description"] = self.descripcion
        return esquema


class ArgumentosInvalidos(ValueError):
    """Los argumentos no cumplen el contrato de la herramienta."""


class HerramientaDesconocida(ValueError):
    """El modelo pidió una herramienta fuera del catálogo."""


def _fuente_documental(fila: dict[str, Any]) -> dict[str, Any]:
    fuente = fila.get("source") or {}
    return {
        "source_id": str(fuente.get("source_id") or fila.get("source_id") or ""),
        "title": str(fuente.get("title") or ""),
        "date": str(fuente.get("date") or ""),
        "kind": str(fuente.get("kind") or ""),
        "url": str(fuente.get("url") or ""),
    }


def _envolver(
    nombre: str,
    resumen: str,
    datos: dict[str, Any],
    *,
    evidencia_id: str,
) -> dict[str, Any]:
    return {
        "herramienta": nombre,
        "evidencia_id": evidencia_id,
        "resumen": " ".join(resumen.split())[:320],
        "datos": datos,
        "solo_lectura": True,
    }


def _banxico(servicio: "AnalistaAsistido", args: BaseModel) -> dict[str, Any]:
    consulta = getattr(args, "consulta")
    evidencia, modo = servicio.banxico.recuperar(consulta)
    fragmentos: list[dict[str, Any]] = []
    for fila in evidencia[:3]:
        contenido = " ".join(str(fila.get("content") or "").split())[:700]
        if len(contenido) < 12:
            continue
        fragmentos.append(
            {
                "chunk_id": str(fila.get("chunk_id") or ""),
                "heading": str(fila.get("heading") or ""),
                "content": contenido,
                "source": _fuente_documental(fila),
            }
        )
    if not fragmentos:
        return _envolver(
            "buscar_evidencia_banxico",
            "Sin fragmentos para esa consulta en el corpus cargado.",
            {"retrieval": modo, "vector_search": False, "fragmentos": []},
            evidencia_id="banxico:sin-coincidencias",
        )
    primeros = ", ".join(fila["chunk_id"] for fila in fragmentos)
    return _envolver(
        "buscar_evidencia_banxico",
        f"{len(fragmentos)} fragmento(s) recuperado(s): {primeros}.",
        {
            "retrieval": modo,
            "vector_search": False,
            "consulta": consulta,
            "fragmentos": fragmentos,
        },
        evidencia_id=f"banxico:{fragmentos[0]['chunk_id']}",
    )


def _spec_indicador(args: BaseModel) -> dict[str, Any]:
    indicadores = list(getattr(args, "indicadores"))
    operacion = getattr(args, "operacion")
    if operacion == "maximo":
        kind, rank_order = "ranking", "DESC"
    elif operacion == "minimo":
        kind, rank_order = "ranking", "ASC"
    elif operacion == "comparacion":
        kind, rank_order = "comparison", None
    else:
        kind, rank_order = "trend", None
    return {
        "country_code": "MEX",
        "country": "México",
        "indicator_codes": indicadores,
        "indicator_labels": [METRICS[codigo]["title"] for codigo in indicadores],
        "start_year": int(getattr(args, "anio_inicio")),
        "end_year": int(getattr(args, "anio_fin")),
        "kind": kind,
        "rank_order": rank_order,
    }


def _indicador(servicio: "AnalistaAsistido", args: BaseModel) -> dict[str, Any]:
    spec = _spec_indicador(args)
    try:
        sql, parametros = servicio.nl_sql.construir_sql(spec)
        filas = servicio.nl_sql.ejecutar_lectura(sql, parametros)
    except QuestionError as exc:
        raise ArgumentosInvalidos(str(exc)) from exc

    fuentes = {
        codigo: {
            "indicator_code": codigo,
            "title": servicio.nl_sql.by_code[codigo].get("title"),
            "url": servicio.nl_sql.by_code[codigo].get("url"),
            "unit": METRICS[codigo]["unit"],
        }
        for codigo in spec["indicator_codes"]
    }
    resumen = servicio.nl_sql.resumen_local(spec, filas)
    evidencia = (
        "serie:"
        f"{','.join(spec['indicator_codes'])}:"
        f"{spec['start_year']}-{spec['end_year']}"
    )
    return _envolver(
        "consultar_indicador",
        resumen,
        {
            "spec": spec,
            "filas": filas,
            "fuentes": fuentes,
            "resumen": resumen,
            "snapshot_date": servicio.nl_sql.data.get("snapshot_date"),
            "safety": (
                "catálogo cerrado · plantilla SQL parametrizada · "
                "SQLite de solo lectura"
            ),
        },
        evidencia_id=evidencia,
    )


HERRAMIENTAS: dict[str, Herramienta] = {
    herramienta.nombre: herramienta
    for herramienta in (
        Herramienta(
            "buscar_evidencia_banxico",
            "Busca fragmentos literales en comunicados e informes de Banxico. "
            "Úsala para decisiones de política monetaria, inflación, riesgos o "
            "pronósticos. Devuelve chunk_id, texto y fuente; cualquier cita "
            "documental debe ser literal y provenir de esos fragmentos.",
            ConsultaBanxico,
            _banxico,
        ),
        Herramienta(
            "consultar_indicador",
            "Consulta la serie anual de México del catálogo cerrado WDI: "
            "crecimiento del PIB, inflación o desempleo. Devuelve filas con "
            "indicador, año, valor y unidad, calculadas con SQL de plantilla de "
            "solo lectura. Úsala para cifras, tendencias, comparaciones y extremos.",
            ConsultaIndicador,
            _indicador,
        ),
    )
}


def esquemas() -> list[dict[str, Any]]:
    return [herramienta.esquema() for herramienta in HERRAMIENTAS.values()]


def validar(
    nombre: str, argumentos: str | dict[str, Any] | None
) -> tuple[Herramienta, BaseModel]:
    herramienta = HERRAMIENTAS.get(nombre)
    if herramienta is None:
        raise HerramientaDesconocida(f"Herramienta no permitida: {nombre}")
    try:
        datos = argumentos if isinstance(argumentos, dict) else json.loads(argumentos or "{}")
    except (json.JSONDecodeError, TypeError) as exc:
        raise ArgumentosInvalidos("Los argumentos no son JSON válido.") from exc
    if not isinstance(datos, dict):
        raise ArgumentosInvalidos("Los argumentos deben ser un objeto JSON.")
    try:
        validos = herramienta.modelo.model_validate(datos)
    except ValidationError as exc:
        raise ArgumentosInvalidos(f"Argumentos inválidos para {nombre}.") from exc
    return herramienta, validos


def ejecutar(
    servicio: "AnalistaAsistido",
    nombre: str,
    argumentos: str | dict[str, Any] | None,
) -> dict[str, Any]:
    herramienta, validos = validar(nombre, argumentos)
    return herramienta.ejecutar(servicio, validos)
