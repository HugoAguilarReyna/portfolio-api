"""API local del «Analista asistido por IA» (piloto).

La ruta es de solo lectura: recupera fragmentos, ejecuta SQL de plantilla y pide
al modelo una respuesta con procedencia verificada o una abstención. No hay
aprobación, escritura ni MCP público. La interfaz local vive en el sitio; esta
ruta solo entrega JSON.

El punto de entrada es ``POST /query`` con ``{"question": "..."}``. La pregunta
se valida antes de reservar cuota o llamar al proveedor y la respuesta nunca se
guarda en caché.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.analista import herramientas
from app.analista.grafo import (
    AnalistaLimitePasos,
    AnalistaPolitica,
    AnalistaPresupuesto,
    AnalistaTiempo,
)
from app.analista.service import AnalistaAsistido, ConsultaInvalida
from app.api.deps import DatabaseDep, SettingsDep
from app.llm import cliente
from app.nl_sql.service import CopilotoNlSql, DatasetError
from app.rag_banxico.service import BriefingBanxico, CorpusError

router = APIRouter(prefix="/analista", tags=["Analista asistido por IA · piloto local"])


class ConsultaRequest(BaseModel):
    """Cuerpo único del punto de entrada; no admite campos de más."""

    model_config = ConfigDict(extra="forbid")

    question: str = Field(
        min_length=5,
        max_length=500,
        description=(
            "Pregunta sobre documentos de Banxico, indicadores WDI de México "
            "o ambos."
        ),
    )

    @field_validator("question")
    @classmethod
    def _pregunta_util(cls, valor: str) -> str:
        limpia = " ".join(str(valor or "").split())
        if not 5 <= len(limpia) <= 500:
            raise ValueError("La pregunta debe tener entre 5 y 500 caracteres.")
        return limpia


def get_analista_service(db: DatabaseDep, settings: SettingsDep) -> AnalistaAsistido:
    try:
        banxico = BriefingBanxico(db, settings)
        nl_sql = CopilotoNlSql(db, settings)
    except (CorpusError, DatasetError) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    return AnalistaAsistido(settings, banxico, nl_sql)


AnalistaDep = Annotated[AnalistaAsistido, Depends(get_analista_service)]


@router.get("/health", summary="Estado del piloto, herramientas y límites")
def health(servicio: AnalistaDep) -> dict:
    """Expone booleanos y límites; nunca credenciales ni la URI de Mongo."""
    return servicio.salud()


@router.get("/tools", summary="Contrato de las dos herramientas de lectura")
def tools() -> dict:
    """Esquemas de función que recibe el modelo; el servidor sigue validando."""
    return {
        "herramientas": [
            {
                "nombre": herramienta.nombre,
                "descripcion": herramienta.descripcion,
                "esquema": herramienta.esquema(),
            }
            for herramienta in herramientas.HERRAMIENTAS.values()
        ],
        "solo_lectura": True,
    }


@router.post("/query", summary="Responde con evidencia verificable o se abstiene")
def query(
    body: ConsultaRequest,
    servicio: AnalistaDep,
    response: Response,
) -> dict:
    """Valida el cuerpo antes de reservar cuota; nunca cachea la respuesta."""
    response.headers["Cache-Control"] = "no-store, max-age=0"
    response.headers["Pragma"] = "no-cache"
    if not servicio.settings.analista_consulta_publica_habilitada:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "La consulta real del Analista está desactivada en este "
                "despliegue. La demo simulada del sitio sigue disponible."
            ),
            headers={"Cache-Control": "no-store, max-age=0"},
        )
    try:
        return servicio.consultar(body.question)
    except ConsultaInvalida as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
    except cliente.LlmNoConfigurado as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    except cliente.CuotaExcedida as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=str(exc),
            headers={"Retry-After": str(exc.reintentar_en)},
        ) from exc
    except (cliente.LimitesNoConfigurados, cliente.LimitesNoDisponibles) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    except cliente.LlmLimiteExcedido as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=str(exc),
        ) from exc
    except AnalistaPolitica as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={"detail": str(exc), "traza": exc.traza, "eventos": exc.eventos},
        ) from exc
    except AnalistaPresupuesto as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail={
                "detail": str(exc),
                "traza": exc.traza,
                "eventos": exc.eventos,
                "motivo": "presupuesto",
            },
        ) from exc
    except AnalistaTiempo as exc:
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail={
                "detail": str(exc),
                "traza": exc.traza,
                "eventos": exc.eventos,
                "motivo": "tiempo",
            },
        ) from exc
    except AnalistaLimitePasos as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail={"detail": str(exc), "traza": exc.traza, "eventos": exc.eventos},
        ) from exc
    except (cliente.LlmUpstreamError, cliente.LlmRespuestaInvalida) as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=str(exc),
        ) from exc
