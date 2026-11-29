"""Contrato de salida del analista: respuesta vinculada o abstención.

El modelo no publica prosa libre con referencias añadidas. Su salida final debe
ser una abstención explícita o una respuesta con afirmaciones estructuradas:

* ``documental``: ``chunk_id`` recuperado y ``quote`` literal de su contenido;
* ``numerico``: indicador, año, valor y unidad de una fila devuelta por la
  herramienta SQL.

Las citas se comparan contra los fragmentos y las filas que realmente se
enviaron al modelo. Esto verifica procedencia textual y numérica; no demuestra
relevancia ni suficiencia de la evidencia.
"""

from __future__ import annotations

import json
from typing import Any

from app.llm import cliente

MAX_CLAIMS = 3
MAX_ANSWER = 600
MAX_QUOTE = 600


def _normalizar(texto: Any) -> str:
    return " ".join(str(texto or "").split())


def _entero(valor: Any, *, campo: str) -> int:
    if isinstance(valor, bool) or not isinstance(valor, int):
        raise cliente.LlmRespuestaInvalida(f"El campo «{campo}» debe ser un entero.")
    return valor


def _numero(valor: Any, *, campo: str) -> float:
    if isinstance(valor, bool) or not isinstance(valor, (int, float)):
        raise cliente.LlmRespuestaInvalida(f"El campo «{campo}» debe ser numérico.")
    return float(valor)


def _documental(
    fila: dict[str, Any], documentos: dict[str, dict[str, Any]]
) -> dict[str, Any]:
    if set(fila) != {"kind", "chunk_id", "quote"}:
        raise cliente.LlmRespuestaInvalida("Una cita documental tiene campos de más o de menos.")
    chunk_id = _normalizar(fila.get("chunk_id"))
    documento = documentos.get(chunk_id)
    if documento is None:
        raise cliente.LlmRespuestaInvalida(
            "La cita documental usa un chunk_id que no se recuperó."
        )
    quote = _normalizar(fila.get("quote"))
    if not 12 <= len(quote) <= MAX_QUOTE:
        raise cliente.LlmRespuestaInvalida("La cita documental está fuera de los límites.")
    contenido = _normalizar(documento.get("content"))
    if quote not in contenido:
        raise cliente.LlmRespuestaInvalida(
            "La afirmación documental no es una cita literal del fragmento recuperado."
        )
    return {
        "kind": "documental",
        "chunk_id": chunk_id,
        "quote": quote,
        "heading": str(documento.get("heading") or ""),
        "source": dict(documento.get("source") or {}),
    }


def _numerico(
    fila: dict[str, Any],
    filas: list[dict[str, Any]],
    fuentes: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    if set(fila) != {"kind", "indicator_code", "year", "value", "unit"}:
        raise cliente.LlmRespuestaInvalida("Una cita numérica tiene campos de más o de menos.")
    codigo = _normalizar(fila.get("indicator_code"))
    if codigo not in fuentes:
        raise cliente.LlmRespuestaInvalida(
            "La cifra usa un indicador que no se consultó."
        )
    anio = _entero(fila.get("year"), campo="year")
    valor = _numero(fila.get("value"), campo="value")
    unidad = _normalizar(fila.get("unit"))
    coincidencias = [
        observacion
        for observacion in filas
        if observacion.get("indicator_code") == codigo
        and observacion.get("year") == anio
        and _normalizar(observacion.get("unit")) == unidad
        and abs(float(observacion.get("value")) - valor) <= 1e-6
    ]
    if not coincidencias:
        raise cliente.LlmRespuestaInvalida(
            "La cifra no coincide con ninguna fila devuelta por la herramienta SQL."
        )
    observacion = coincidencias[0]
    return {
        "kind": "numerico",
        "indicator_code": codigo,
        "indicator": str(observacion.get("indicator") or ""),
        "year": anio,
        "value": float(observacion.get("value")),
        "unit": unidad,
        "source": dict(fuentes[codigo]),
    }


def _fuentes(claims: list[dict[str, Any]]) -> list[dict[str, Any]]:
    vistas: dict[tuple[str, str, str], dict[str, Any]] = {}
    for claim in claims:
        source = claim.get("source") or {}
        if claim["kind"] == "documental":
            clave = (
                "documental",
                str(source.get("source_id") or claim.get("chunk_id")),
                str(source.get("url") or ""),
            )
            item = {
                "tipo": "documental",
                "id": clave[1],
                "titulo": str(source.get("title") or ""),
                "url": clave[2],
                "fecha": str(source.get("date") or ""),
                "clase": str(source.get("kind") or ""),
            }
        else:
            clave = (
                "indicador",
                str(claim.get("indicator_code")),
                str(source.get("url") or ""),
            )
            item = {
                "tipo": "indicador",
                "id": clave[1],
                "titulo": str(source.get("title") or claim.get("indicator") or ""),
                "url": clave[2],
                "unidad": str(claim.get("unit") or ""),
            }
        vistas.setdefault(clave, item)
    return list(vistas.values())


def validar_salida(
    bruto: str,
    *,
    documentos: dict[str, dict[str, Any]],
    filas: list[dict[str, Any]],
    fuentes: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Devuelve una abstención o una respuesta con procedencia verificada."""
    try:
        datos = json.loads(bruto)
    except (json.JSONDecodeError, TypeError) as exc:
        raise cliente.LlmRespuestaInvalida("El modelo no devolvió un JSON válido.") from exc
    if not isinstance(datos, dict):
        raise cliente.LlmRespuestaInvalida("El modelo no devolvió un objeto JSON.")

    if "abstain" in datos:
        if not isinstance(datos["abstain"], bool):
            raise cliente.LlmRespuestaInvalida("«abstain» debe ser booleano.")
        if datos["abstain"]:
            if set(datos) != {"abstain", "reason"}:
                raise cliente.LlmRespuestaInvalida(
                    "La abstención solo admite «abstain» y «reason»."
                )
            motivo = _normalizar(datos.get("reason"))
            if not 10 <= len(motivo) <= 500:
                raise cliente.LlmRespuestaInvalida(
                    "La abstención debe explicar el motivo en 10 a 500 caracteres."
                )
            return {"abstain": True, "reason": motivo}
        datos = {clave: valor for clave, valor in datos.items() if clave != "abstain"}

    if set(datos) != {"answer", "claims"}:
        raise cliente.LlmRespuestaInvalida(
            "La respuesta debe contener exactamente «answer» y «claims»."
        )
    answer = _normalizar(datos.get("answer"))
    if not answer or len(answer) > MAX_ANSWER:
        raise cliente.LlmRespuestaInvalida(
            f"La respuesta debe ser texto de 1 a {MAX_ANSWER} caracteres."
        )
    claims_brutos = datos.get("claims")
    if (
        not isinstance(claims_brutos, list)
        or not 1 <= len(claims_brutos) <= MAX_CLAIMS
    ):
        raise cliente.LlmRespuestaInvalida(
            f"La respuesta debe incluir entre 1 y {MAX_CLAIMS} afirmaciones verificables."
        )

    claims: list[dict[str, Any]] = []
    vistos: set[tuple[Any, ...]] = set()
    for fila in claims_brutos:
        if not isinstance(fila, dict):
            raise cliente.LlmRespuestaInvalida("Cada afirmación debe ser un objeto.")
        kind = fila.get("kind")
        if kind == "documental":
            claim = _documental(fila, documentos)
            clave = ("documental", claim["chunk_id"], claim["quote"])
        elif kind == "numerico":
            claim = _numerico(fila, filas, fuentes)
            clave = (
                "numerico",
                claim["indicator_code"],
                claim["year"],
                claim["value"],
            )
        else:
            raise cliente.LlmRespuestaInvalida(
                "Cada afirmación debe ser documental o numerico."
            )
        if clave in vistos:
            continue
        vistos.add(clave)
        claims.append(claim)
    if not claims:
        raise cliente.LlmRespuestaInvalida("No hay afirmaciones verificables distintas.")

    return {
        "abstain": False,
        "answer": answer,
        "claims": claims,
        "fuentes": _fuentes(claims),
    }
