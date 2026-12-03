"""DockMind · comparación consultiva de dos políticas ya calculadas.

El motor del navegador calcula el plan base y una alternativa de colchón. Esta
capa recibe ambos resultados, valida su forma y los identificadores, y pide al
modelo una recomendación consultiva. No recalcula ni verifica las cifras, no
ordena pedidos y no modifica inventario.

Si la evidencia no alcanza (por ejemplo, presupuesto agotado o alternativas
idénticas), la abstención es determinista y no consume proveedor ni cuota.
"""

from __future__ import annotations

from typing import Any

from app.config import Settings
from app.llm import cliente

ALTERNATIVAS = ("base", "equilibrio", "efectivo")

SISTEMA = (
    "Eres un analista de planificación de demanda. Recibes dos o tres alternativas "
    "ya calculadas por un motor determinista para un SKU y una red de 48 SKU. "
    "Cada alternativa incluye política, presupuesto, plan de compra y métricas "
    "observadas: servicio proyectado, unidades no cubiertas, gasto, órdenes y "
    "métricas del SKU. Las cifras provienen de una simulación del navegador: "
    "úsalas como evidencia recibida, nunca como cifras verificadas por el "
    "servidor. Compara solo esas cifras. Recomienda exactamente una de las "
    "alternativas recibidas y explica qué métrica sostiene la elección. "
    "Devuelve SOLO JSON con el esquema "
    '{"explicacion":"...","evidencia":["..."],"riesgos":["..."],'
    '"recomendacion":{"alternativa_id":"<id recibido>","justificacion":"..."}}. '
    "Reglas: no inventes ni recalcules cifras; no propongas compras nuevas; "
    "no digas que aprobaste el plan; la recomendación es consultiva y no "
    "ejecuta órdenes ni modifica inventario. Cita entre una y cuatro métricas "
    "de las alternativas."
)


def _abstencion(motivo: str) -> dict[str, Any]:
    """Falla cerrado si el motor no tiene evidencia suficiente."""

    limpio = " ".join(str(motivo or "").split())[:300]
    if not limpio:
        limpio = "No hay evidencia suficiente para comparar las alternativas."
    return {
        "modo": "determinista_sin_llm",
        "modelo": None,
        "explicacion": limpio,
        "evidencia": [],
        "riesgos": [limpio],
        "recomendacion": None,
        "abstencion": {"motivo": limpio},
        "alternativas_permitidas": list(ALTERNATIVAS),
        "no_recalcula_pronostico": True,
        "no_ordena_compras": True,
        "no_modifica_inventario": True,
        "advisory_only": True,
        "sin_consulta_proveedor": True,
        "origen_metricas": "simulacion_navegador",
        "metricas_recalculadas": False,
        "metricas_verificadas_servidor": False,
        "aviso": "simulacion",
    }


def analizar(settings: Settings, contexto: dict[str, Any]) -> dict[str, Any]:
    """Compara las alternativas recibidas o se abstiene sin llamar al modelo."""

    if contexto.get("suficiente") is False:
        return _abstencion(contexto.get("motivo_insuficiente", ""))

    ids = {
        str(fila.get("id"))
        for fila in contexto.get("alternativas", [])
        if isinstance(fila, dict)
    }

    def validar(datos: dict[str, Any]) -> dict[str, Any]:
        recomendacion = datos.get("recomendacion")
        if not isinstance(recomendacion, dict):
            raise cliente.LlmRespuestaInvalida("El modelo no devolvió una recomendación.")
        alternativa_id = cliente.texto(
            recomendacion.get("alternativa_id"),
            campo="recomendacion.alternativa_id",
            maximo=40,
        )
        if alternativa_id not in ids:
            raise cliente.LlmRespuestaInvalida(
                "La recomendación no corresponde a una alternativa recibida."
            )
        return {
            "explicacion": cliente.texto(
                datos.get("explicacion"), campo="explicacion", maximo=800
            ),
            "evidencia": cliente.lista(
                datos.get("evidencia"), campo="evidencia", maximo=4, largo=240
            ),
            "riesgos": cliente.lista(
                datos.get("riesgos"), campo="riesgos", maximo=4, largo=240
            ),
            "recomendacion": {
                "alternativa_id": alternativa_id,
                "justificacion": cliente.texto(
                    recomendacion.get("justificacion"),
                    campo="recomendacion.justificacion",
                    maximo=500,
                ),
            },
        }

    limpio, sobre = cliente.solicitar_json(
        settings,
        clave_limite="dockmind-comparacion",
        sistema=SISTEMA,
        datos=contexto,
        validar=validar,
        max_tokens=min(int(settings.llm_max_tokens), 700),
    )
    return {
        "modo": "openai",
        "modelo": str(settings.llm_model),
        **limpio,
        "abstencion": None,
        "alternativas_permitidas": list(ALTERNATIVAS),
        "no_recalcula_pronostico": True,
        "no_ordena_compras": True,
        "no_modifica_inventario": True,
        "advisory_only": True,
        "sin_consulta_proveedor": False,
        "origen_metricas": "simulacion_navegador",
        "metricas_recalculadas": False,
        "metricas_verificadas_servidor": False,
        "aviso": "simulacion",
        "uso": cliente.uso(sobre),
        "cargos_posibles": True,
    }
