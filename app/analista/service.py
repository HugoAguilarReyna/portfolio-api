"""Caso de uso del «Analista asistido por IA».

El analista es un piloto local, no un producto publicado: recibe una pregunta,
elige entre evidencia documental de Banxico y series económicas WDI, y devuelve
una respuesta con procedencia verificada o una abstención. No escribe datos, no
aprueba decisiones y no expone MCP ni credenciales.

La evaluación real requiere las tres variables del proveedor y cuota configurada.
Sin ellas, la API falla cerrado (503) y la evidencia reproducible es la simulación
de las pruebas y del script de evaluación.
"""

from __future__ import annotations

from typing import Any

from app.config import Settings
from app.llm import cliente
from app.nl_sql.service import CopilotoNlSql
from app.rag_banxico.service import BriefingBanxico
from app.analista import observabilidad

MAX_PREGUNTA = 500
MIN_PREGUNTA = 5


class ConsultaInvalida(ValueError):
    """La pregunta está vacía o fuera del límite de la demo."""


class AnalistaAsistido:
    """Coordina las dos herramientas existentes y el grafo del analista."""

    def __init__(
        self,
        settings: Settings,
        banxico: BriefingBanxico,
        nl_sql: CopilotoNlSql,
    ) -> None:
        self.settings = settings
        self.banxico = banxico
        self.nl_sql = nl_sql

    @property
    def llm_configurado(self) -> bool:
        return cliente.configurado(self.settings)

    def salud(self) -> dict[str, Any]:
        """Estado público: capacidades, límites y booleanos; nunca secretos."""
        from app.analista import herramientas

        return {
            "ok": True,
            "demo": "Analista asistido por IA · piloto local",
            "estado_producto": "piloto-local",
            "pregunta": {
                "min_caracteres": MIN_PREGUNTA,
                "max_caracteres": MAX_PREGUNTA,
            },
            "herramientas": [
                {
                    "nombre": herramienta.nombre,
                    "descripcion": herramienta.descripcion,
                }
                for herramienta in herramientas.HERRAMIENTAS.values()
            ],
            "evidencia": {
                "documental": "fragmento léxico de Banxico + cita literal verificada",
                "numerica": "catálogo WDI + plantilla SQL + SQLite de solo lectura",
                "vector_search": False,
            },
            "llm": {
                "configured": self.llm_configurado,
                "mode": "langgraph-openai-tools",
                "model": str(self.settings.llm_model) if self.llm_configurado else None,
            },
            "consulta_publica": {
                "habilitada": bool(
                    self.settings.analista_consulta_publica_habilitada
                ),
                "nota": (
                    "La demo simulada está disponible sin proveedor."
                    if not self.settings.analista_consulta_publica_habilitada
                    else "La consulta real usa cuota y proveedor compartidos."
                ),
            },
            "limites": {
                "max_pasos": int(self.settings.llm_analista_max_pasos),
                "max_segundos": float(self.settings.llm_analista_max_segundos),
                "presupuesto_tokens": int(
                    self.settings.llm_analista_presupuesto_tokens
                ),
                "max_tokens_salida": int(self.settings.llm_max_tokens),
                "consultas_por_minuto": int(self.settings.llm_consultas_por_minuto),
            },
            "phoenix": observabilidad.estado_publico(),
            "solo_lectura": True,
            "escrituras_externas": 0,
            "mcp": {
                "transporte": "stdio",
                "publico": False,
                "integrado_en_esta_ruta": False,
            },
        }

    def validar_pregunta(self, pregunta: str) -> str:
        limpia = " ".join(str(pregunta or "").split())
        if len(limpia) < MIN_PREGUNTA:
            raise ConsultaInvalida(
                f"La pregunta debe tener al menos {MIN_PREGUNTA} caracteres."
            )
        if len(limpia) > MAX_PREGUNTA:
            raise ConsultaInvalida(
                f"La pregunta no puede superar {MAX_PREGUNTA} caracteres."
            )
        return limpia

    def consultar(self, pregunta: str) -> dict[str, Any]:
        """Ejecuta el grafo; el transporte y las cuotas son las compartidas."""
        from app.analista import grafo

        limpia = self.validar_pregunta(pregunta)
        return grafo.ejecutar(self, limpia, self.settings)
