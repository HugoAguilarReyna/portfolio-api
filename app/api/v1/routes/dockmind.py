"""API de «DockMind»: explicación consultiva del plan de compra.

El pronóstico, las restricciones y el plan salen del motor local de la demo. Esta
ruta recibe esas cifras ya calculadas y pide al modelo que las explique y sugiera
opciones; no recalcula, no ordena compras y no modifica inventario.
"""

from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel, Field, model_validator

from app.analisis import dockmind as analisis
from app.analisis import dockmind_comparacion as comparacion
from app.api.deps import SettingsDep
from app.api.v1.routes.comun_llm import ejecutar_consulta

router = APIRouter(prefix="/dockmind", tags=["DockMind · demanda"])


class Escenario(BaseModel):
    id: str = Field(min_length=1, max_length=40)
    nombre: str = Field(min_length=1, max_length=120)
    parametros: dict[str, float] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _parametros_acotados(self) -> "Escenario":
        if len(self.parametros) > 12:
            raise ValueError("«parametros» admite como máximo 12 claves.")
        return self


class Sku(BaseModel):
    sku: str = Field(min_length=1, max_length=40)
    nombre: str = Field(default="", max_length=120)
    categoria: str = Field(default="", max_length=60)
    lead: int = Field(ge=0, le=365)
    pack: int = Field(ge=1, le=10_000)
    stock: int = Field(ge=0, le=10_000_000)
    precio: float = Field(ge=0, le=1_000_000)
    costo: float = Field(ge=0, le=1_000_000)


class Pronostico(BaseModel):
    metodo: str = Field(min_length=1, max_length=60)
    wape: float = Field(ge=0, le=5)
    mae: float = Field(ge=0, le=1_000_000)
    horizonte: int = Field(ge=0, le=520)


class LineaCompra(BaseModel):
    semana: int = Field(ge=0, le=520)
    cantidad: int = Field(ge=0, le=10_000_000)
    costo: float = Field(ge=0, le=100_000_000)


class Restricciones(BaseModel):
    presupuesto: float = Field(ge=0, le=1_000_000_000)
    buffer_dias: int = Field(ge=0, le=365)


class Metricas(BaseModel):
    """Indicadores que la demo ya calculó (se envían tal cual, sin recalcular)."""

    valores: dict[str, float] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _acotadas(self) -> "Metricas":
        if len(self.valores) > 12:
            raise ValueError("«metricas» admite como máximo 12 indicadores.")
        for nombre, valor in self.valores.items():
            if len(nombre) > 40:
                raise ValueError("Los nombres de métrica admiten 40 caracteres.")
            if valor != valor or valor in (float("inf"), float("-inf")):
                raise ValueError("Los indicadores deben ser números finitos.")
        return self


class PeticionAnalisis(BaseModel):
    escenario: Escenario
    sku: Sku
    pronostico: Pronostico
    plan_compra: list[LineaCompra] = Field(default_factory=list, max_length=26)
    restricciones: Restricciones
    metricas: Metricas


class Alternativa(BaseModel):
    """Resultado ya calculado por el motor local para una política."""

    id: str = Field(min_length=1, max_length=40)
    nombre: str = Field(min_length=1, max_length=120)
    politica: str = Field(min_length=1, max_length=60)
    buffer: float = Field(ge=0, le=5)
    plan_compra: list[LineaCompra] = Field(default_factory=list, max_length=26)
    metricas: Metricas
    bloqueada: bool = False
    motivo_bloqueo: str = Field(default="", max_length=300)


class PeticionComparacion(BaseModel):
    escenario: Escenario
    sku: Sku
    pronostico: Pronostico
    restricciones: Restricciones
    alternativas: list[Alternativa] = Field(min_length=2, max_length=3)
    suficiente: bool = True
    motivo_insuficiente: str = Field(default="", max_length=300)

    @model_validator(mode="after")
    def _alternativas_validas(self) -> "PeticionComparacion":
        ids = [fila.id for fila in self.alternativas]
        if len(ids) != len(set(ids)):
            raise ValueError("Las alternativas deben tener identificadores únicos.")
        permitidas = set(comparacion.ALTERNATIVAS)
        if not set(ids).issubset(permitidas):
            raise ValueError("Hay una alternativa fuera del catálogo del simulador.")
        if not self.suficiente and not self.motivo_insuficiente.strip():
            raise ValueError("La abstención necesita un motivo observado.")
        return self


@router.get("/health", summary="Estado de la consulta consultiva")
def health(settings: SettingsDep) -> dict:
    from app.llm import cliente

    return {
        "ok": True,
        "demo": "DockMind · demanda",
        "llm": {"configured": cliente.configurado(settings), "mode": "consulta-json-validada"},
        "llm_executes": False,
        "opciones_permitidas": list(analisis.OPCIONES),
        "comparacion": {
            "disponible": True,
            "alternativas": list(comparacion.ALTERNATIVAS),
            "abstencion_sin_llm": True,
        },
    }


@router.post(
    "/analisis",
    summary="Explica el plan calculado y propone opciones (no ordena compras)",
)
def analizar_plan(
    peticion: PeticionAnalisis, settings: SettingsDep
) -> dict:
    contexto = peticion.model_dump()
    return ejecutar_consulta(lambda: analisis.analizar(settings, contexto))


@router.post(
    "/comparacion",
    summary="Compara dos políticas calculadas y recomienda una (consultiva)",
)
def comparar_planes(
    peticion: PeticionComparacion, settings: SettingsDep
) -> dict:
    contexto = peticion.model_dump()
    return ejecutar_consulta(lambda: comparacion.analizar(settings, contexto))
