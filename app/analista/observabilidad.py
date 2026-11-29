"""Trazas OpenTelemetry del analista hacia Arize Phoenix autoalojado.

La exportación está **apagada por omisión**. Se activa con ``PHOENIX_TRACING=true``
y un endpoint OTLP HTTP válido. Es independiente de la traza del Data Incident
Commander: usa su propio ``TracerProvider``, servicio y proyecto para que ambos
pilotos no se mezclen en Phoenix.

La instrumentación es manual (sin auto-instrumentación de OpenAI, HTTP ni
LangChain) para controlar qué sale del proceso. Cada corrida produce:

* ``analista.run``: consulta anonimizada (id efímero y número de caracteres),
  modo, orden de herramientas, llamadas, tokens y desenlace;
* ``analista.model``: una vuelta, con paso, herramientas elegidas, tokens y si
  fue la respuesta final;
* ``analista.tool.<herramienta>``: nombre, paso, duración, resumen acotado y
  ``evidencia_id``.

Nunca se exportan la pregunta, prompts, mensajes, argumentos, citas, filas,
credenciales ni la IP del visitante.
"""

from __future__ import annotations

import logging
import os
import threading
from contextlib import contextmanager
from typing import Any, Iterator
from urllib.parse import urlparse

logger = logging.getLogger("app.analista.observabilidad")

_ENDPOINT_POR_OMISION = "http://127.0.0.1:6006/v1/traces"
_PROYECTO_POR_OMISION = "portafolio-analista"

_CANDADO = threading.RLock()
_PROVEEDOR: Any = None
_TRACER: Any = None
_ERROR_REPORTADO = False


def _booleano(nombre: str) -> bool:
    return (os.getenv(nombre) or "").strip().lower() in {"1", "true", "yes", "on"}


def _configuracion() -> tuple[str, str] | None:
    if not _booleano("PHOENIX_TRACING"):
        return None
    endpoint = (os.getenv("PHOENIX_OTLP_ENDPOINT") or _ENDPOINT_POR_OMISION).strip()
    partes = urlparse(endpoint)
    if partes.scheme not in {"http", "https"} or not partes.netloc:
        logger.warning("PHOENIX_OTLP_ENDPOINT no es una URL HTTP(S) válida; traza apagada.")
        return None
    proyecto = (os.getenv("PHOENIX_PROJECT_NAME") or _PROYECTO_POR_OMISION).strip()
    return endpoint, (proyecto or _PROYECTO_POR_OMISION)


def _proveedor() -> Any:
    global _PROVEEDOR, _ERROR_REPORTADO
    with _CANDADO:
        if _PROVEEDOR is not None:
            return _PROVEEDOR
        configuracion = _configuracion()
        if configuracion is None:
            return None
        endpoint, proyecto = configuracion
        try:
            from opentelemetry.exporter.otlp.proto.http.trace_exporter import (
                OTLPSpanExporter,
            )
            from opentelemetry.sdk.resources import Resource
            from opentelemetry.sdk.trace import TracerProvider
            from opentelemetry.sdk.trace.export import BatchSpanProcessor

            recurso = Resource.create(
                {
                    "service.name": "portfolio-api-analista",
                    "service.version": "1",
                    "openinference.project.name": proyecto,
                }
            )
            proveedor = TracerProvider(resource=recurso)
            exportador = OTLPSpanExporter(endpoint=endpoint, timeout=2)
            proveedor.add_span_processor(
                BatchSpanProcessor(
                    exportador,
                    schedule_delay_millis=500,
                    export_timeout_millis=2000,
                    max_export_batch_size=256,
                )
            )
            _PROVEEDOR = proveedor
            _ERROR_REPORTADO = False
            return proveedor
        except Exception:
            if not _ERROR_REPORTADO:
                logger.warning(
                    "Phoenix no está disponible; el analista continúa sin traza externa."
                )
                _ERROR_REPORTADO = True
            return None


def _tracer() -> Any:
    global _TRACER
    with _CANDADO:
        if _TRACER is not None:
            return _TRACER
        proveedor = _proveedor()
        if proveedor is None:
            return None
        _TRACER = proveedor.get_tracer("app.analista", "1.0.0")
        return _TRACER


def reiniciar() -> None:
    """Olvida el proveedor actual; solo para pruebas o cambios de entorno."""
    global _PROVEEDOR, _TRACER, _ERROR_REPORTADO
    with _CANDADO:
        proveedor = _PROVEEDOR
        _PROVEEDOR = None
        _TRACER = None
        _ERROR_REPORTADO = False
    if proveedor is not None:
        try:
            proveedor.shutdown()
        except Exception:
            pass


def habilitado() -> bool:
    return _tracer() is not None


def estado_publico() -> dict[str, str]:
    return {"phoenix": "activado" if habilitado() else "desactivado"}


def modo_para_modelo(modelo: str) -> str:
    nombre = str(modelo or "").lower()
    return "simulado" if ("mock" in nombre or "simulad" in nombre) else "real"


def trace_id_de_span(span: Any) -> str | None:
    if span is None:
        return None
    try:
        trace_id = span.get_span_context().trace_id
        return format(int(trace_id), "032x") if trace_id else None
    except Exception:
        return None


def _forzar_exportacion() -> None:
    proveedor = _PROVEEDOR
    if proveedor is None:
        return
    try:
        proveedor.force_flush(timeout_millis=1500)
    except Exception:
        pass


def _cerrar(span: Any, error: BaseException | None = None, *, flush: bool = False) -> None:
    if span is None:
        return
    try:
        if error is not None:
            from opentelemetry.trace import Status, StatusCode

            span.set_attribute("analista.outcome", "error")
            span.set_attribute("analista.error", type(error).__name__)
            span.set_status(Status(StatusCode.ERROR, type(error).__name__))
        span.end()
    except Exception:
        pass
    finally:
        if flush:
            _forzar_exportacion()


@contextmanager
def traza_run(
    *, consulta_id: str, caracteres_pregunta: int, modo: str
) -> Iterator[Any]:
    """Span raíz; no incluye la pregunta, solo su longitud."""
    tracer = _tracer()
    if tracer is None:
        yield None
        return
    span = tracer.start_span("analista.run")
    span.set_attributes(
        {
            "openinference.span.kind": "AGENT",
            "analista.consulta_id": str(consulta_id),
            "analista.question_chars": max(0, int(caracteres_pregunta)),
            "analista.mode": str(modo),
            "analista.read_only": True,
            "analista.external_writes": 0,
        }
    )
    try:
        from opentelemetry import trace as otel_trace

        with otel_trace.use_span(span, end_on_exit=False):
            yield span
    except BaseException as exc:
        _cerrar(span, exc, flush=True)
        raise
    else:
        _cerrar(span, flush=True)


def anotar_run(span: Any, resultado: dict[str, Any]) -> None:
    if span is None:
        return
    herramientas = [str(nombre) for nombre in (resultado.get("herramientas_usadas") or [])]
    claims = resultado.get("claims") or []
    documentales = sum(1 for claim in claims if claim.get("kind") == "documental")
    numericos = sum(1 for claim in claims if claim.get("kind") == "numerico")
    tokens = int(resultado.get("tokens_consumidos") or 0)
    span.set_attributes(
        {
            "analista.model": str(resultado.get("modelo") or ""),
            "analista.outcome": str(resultado.get("estado") or "desconocido"),
            "analista.tools_order": ",".join(herramientas),
            "analista.tools_count": len(herramientas),
            "analista.calls_model": int(resultado.get("llamadas_modelo") or 0),
            "analista.calls_tools": int(resultado.get("llamadas_herramientas") or 0),
            "analista.claims_documental": documentales,
            "analista.claims_numerico": numericos,
            "analista.tokens_total": tokens,
            "llm.token_count.total": tokens,
        }
    )
    try:
        from opentelemetry.trace import Status, StatusCode

        span.set_status(Status(StatusCode.OK))
    except Exception:
        pass


@contextmanager
def traza_modelo(*, paso: int, modelo: str) -> Iterator[Any]:
    tracer = _tracer()
    if tracer is None:
        yield None
        return
    span = tracer.start_span("analista.model")
    span.set_attributes(
        {
            "openinference.span.kind": "LLM",
            "llm.model_name": str(modelo),
            "analista.step": int(paso),
        }
    )
    try:
        from opentelemetry import trace as otel_trace

        with otel_trace.use_span(span, end_on_exit=False):
            yield span
    except BaseException as exc:
        _cerrar(span, exc)
        raise
    else:
        _cerrar(span)


def anotar_modelo(
    span: Any, *, uso: dict[str, int] | None, herramientas: list[str], final: bool
) -> None:
    if span is None:
        return
    span.set_attribute("analista.tools", ",".join(str(nombre) for nombre in herramientas))
    span.set_attribute("analista.final", bool(final))
    if isinstance(uso, dict):
        for clave, atributo in (
            ("prompt_tokens", "prompt"),
            ("completion_tokens", "completion"),
            ("total_tokens", "total"),
        ):
            valor = uso.get(clave)
            if isinstance(valor, int) and not isinstance(valor, bool):
                span.set_attribute(f"llm.token_count.{atributo}", valor)
    try:
        from opentelemetry.trace import Status, StatusCode

        span.set_status(Status(StatusCode.OK))
    except Exception:
        pass


@contextmanager
def traza_herramienta(*, nombre: str, paso: int) -> Iterator[Any]:
    tracer = _tracer()
    if tracer is None:
        yield None
        return
    span = tracer.start_span(f"analista.tool.{nombre}")
    span.set_attributes(
        {
            "openinference.span.kind": "TOOL",
            "tool.name": str(nombre),
            "analista.step": int(paso),
            "analista.read_only": True,
        }
    )
    try:
        from opentelemetry import trace as otel_trace

        with otel_trace.use_span(span, end_on_exit=False):
            yield span
    except BaseException as exc:
        _cerrar(span, exc)
        raise
    else:
        _cerrar(span)


def anotar_herramienta(span: Any, resultado: dict[str, Any]) -> None:
    if span is None:
        return
    span.set_attribute("analista.summary", str(resultado.get("resumen") or "")[:240])
    span.set_attribute(
        "analista.evidence_id", str(resultado.get("evidencia_id") or "")[:120]
    )
    try:
        from opentelemetry.trace import Status, StatusCode

        span.set_status(Status(StatusCode.OK))
    except Exception:
        pass
