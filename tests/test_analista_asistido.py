"""Pruebas del piloto «Analista asistido por IA» sin red ni proveedor real.

La simulación no demuestra acierto del modelo: verifica el contrato del grafo, la
validación de herramientas y citas, los límites y la abstención. La evaluación
real requiere credenciales y cuota, y se registra aparte.
"""

from __future__ import annotations

import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.analista import grafo, observabilidad
from app.analista.service import AnalistaAsistido
from app.api.v1.routes import analista as rutas
from app.config import BACKEND_DIR, Settings
from app.llm import cliente
from app.nl_sql.service import CopilotoNlSql
from app.rag_banxico.service import BriefingBanxico

CLAVE = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
CITA_TASA = (
    "El 5 de noviembre de 2026, la Junta de Gobierno redujo en 25 puntos base "
    "el objetivo de la tasa interbancaria a un día, a 6.25%."
)


class FakeDatabase:
    """Base mínima: ambas herramientas funcionan sin Atlas."""

    ping = False
    client = None


def ajustes(**extra) -> Settings:
    base = {
        "_env_file": None,
        "rag_banxico_corpus_path": str(
            BACKEND_DIR / "data" / "snapshots" / "banxico" / "corpus.json"
        ),
        "nl_sql_data_path": str(
            BACKEND_DIR / "data" / "snapshots" / "copiloto" / "data.json"
        ),
        "nl_sql_audit_enabled": False,
        "llm_base_url": "https://proveedor-simulado.invalid/v1",
        "llm_api_key": "clave-ficticia-de-evaluacion",
        "llm_model": "mock-analista-v1",
        "llm_cuota_hmac_key": CLAVE,
        "llm_consultas_por_minuto": 120,
        "llm_analista_max_pasos": 6,
        "llm_analista_max_segundos": 60,
        "llm_analista_presupuesto_tokens": 23_000,
        "analista_consulta_publica_habilitada": True,
    }
    base.update(extra)
    return Settings(**base)


@pytest.fixture(autouse=True)
def _sin_cuotas(monkeypatch):
    from app.llm import limites

    monkeypatch.setattr(
        limites,
        "reservar_llamada",
        lambda settings, *, ip=None, costo_tokens=None: {"visitante_del_dia": 1},
    )
    monkeypatch.setattr(
        limites,
        "reservar_run",
        lambda settings, *, ip=None, presupuesto_tokens=None: {"visitante_del_dia": 1},
    )


@pytest.fixture(autouse=True)
def _phoenix_limpio(monkeypatch):
    for nombre in ("PHOENIX_TRACING", "PHOENIX_OTLP_ENDPOINT", "PHOENIX_PROJECT_NAME"):
        monkeypatch.delenv(nombre, raising=False)
    observabilidad.reiniciar()
    yield
    observabilidad.reiniciar()


@pytest.fixture
def analista(tmp_path) -> AnalistaAsistido:
    settings = ajustes(
        nl_sql_db_path=str(tmp_path / "wdi.sqlite3"),
    )
    return AnalistaAsistido(
        settings,
        BriefingBanxico(FakeDatabase(), settings),
        CopilotoNlSql(None, settings),
    )


def tool_call(
    nombre: str,
    argumentos: dict | None = None,
    *,
    identificador: str = "call-1",
) -> dict:
    return {
        "choices": [
            {
                "message": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "id": identificador,
                            "type": "function",
                            "function": {
                                "name": nombre,
                                "arguments": json.dumps(argumentos or {}),
                            },
                        }
                    ],
                }
            }
        ],
        "usage": {"total_tokens": 100},
    }


def tool_calls(*llamadas: tuple[str, dict]) -> dict:
    return {
        "choices": [
            {
                "message": {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "id": f"call-{indice + 1}",
                            "type": "function",
                            "function": {
                                "name": nombre,
                                "arguments": json.dumps(argumentos),
                            },
                        }
                        for indice, (nombre, argumentos) in enumerate(llamadas)
                    ],
                }
            }
        ],
        "usage": {"total_tokens": 100},
    }


def final(payload: dict) -> dict:
    return {
        "choices": [{"message": {"content": json.dumps(payload, ensure_ascii=False)}}],
        "usage": {"total_tokens": 100},
    }


def respuesta_documental(quote: str = CITA_TASA) -> dict:
    return final(
        {
            "answer": "Banxico redujo la tasa objetivo a 6.25% en su anuncio de noviembre de 2026.",
            "claims": [
                {
                    "kind": "documental",
                    "chunk_id": "BM-2026-11-05-TASA",
                    "quote": quote,
                }
            ],
        }
    )


def test_banxico_solo_vincula_cita_y_fuente(monkeypatch, analista) -> None:
    respuestas = [
        tool_call(
            "buscar_evidencia_banxico",
            {"consulta": "decisión sobre la tasa y vigencia"},
        ),
        respuesta_documental(),
    ]
    monkeypatch.setattr(cliente, "post_chat", lambda *a, **k: respuestas.pop(0))

    resultado = analista.consultar("¿Qué decidió Banxico sobre la tasa en noviembre de 2026?")

    assert resultado["estado"] == "completado"
    assert resultado["abstencion"] is False
    assert resultado["modo_ejecucion"] == "simulado"
    assert resultado["herramientas_usadas"] == ["buscar_evidencia_banxico"]
    assert [claim["kind"] for claim in resultado["claims"]] == ["documental"]
    claim = resultado["claims"][0]
    assert claim["chunk_id"] == "BM-2026-11-05-TASA"
    assert claim["quote"] == CITA_TASA
    assert claim["source"]["url"].startswith("https://www.banxico.org.mx/")
    assert resultado["fuentes"][0]["tipo"] == "documental"
    assert resultado["cobertura"] == {"documental": 1, "numerica": 0}
    assert resultado["solo_lectura"] is True
    assert resultado["external_writes"] == 0
    assert "trace_id" not in resultado  # Phoenix apagado por omisión.


def test_indicador_solo_vincula_cifra_anio_y_fuente(monkeypatch, analista) -> None:
    respuestas = [
        tool_call(
            "consultar_indicador",
            {
                "indicadores": ["FP.CPI.TOTL.ZG"],
                "anio_inicio": 2019,
                "anio_fin": 2025,
                "operacion": "maximo",
            },
        ),
        final(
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
            }
        ),
    ]
    monkeypatch.setattr(cliente, "post_chat", lambda *a, **k: respuestas.pop(0))

    resultado = analista.consultar("¿En qué año fue mayor la inflación entre 2019 y 2025?")

    assert resultado["estado"] == "completado"
    assert resultado["herramientas_usadas"] == ["consultar_indicador"]
    claim = resultado["claims"][0]
    assert claim["kind"] == "numerico"
    assert claim["indicator_code"] == "FP.CPI.TOTL.ZG"
    assert claim["year"] == 2022
    assert claim["value"] == pytest.approx(7.8962761917)
    assert claim["unit"] == "% anual"
    assert claim["source"]["url"].startswith("https://data.worldbank.org/")
    assert resultado["filas_consultadas"] == 7
    assert resultado["cobertura"] == {"documental": 0, "numerica": 1}


def test_ambas_herramientas_en_la_misma_respuesta(monkeypatch, analista) -> None:
    respuestas = [
        tool_calls(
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
        ),
        final(
            {
                "answer": (
                    "Banxico redujo la tasa a 6.25% mientras la inflación anual de "
                    "2022 fue 7.90%."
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
            }
        ),
    ]
    monkeypatch.setattr(cliente, "post_chat", lambda *a, **k: respuestas.pop(0))

    resultado = analista.consultar(
        "¿Cómo se relacionan la decisión de tasa y la inflación de 2022?"
    )

    assert resultado["estado"] == "completado"
    assert set(resultado["herramientas_usadas"]) == {
        "buscar_evidencia_banxico",
        "consultar_indicador",
    }
    assert resultado["llamadas_herramientas"] == 2
    assert resultado["cobertura"] == {"documental": 1, "numerica": 1}
    assert {fuente["tipo"] for fuente in resultado["fuentes"]} == {
        "documental",
        "indicador",
    }


def test_resultado_de_la_primera_herramienta_cambia_el_siguiente_paso(
    monkeypatch, analista
) -> None:
    capturados: list[dict] = []

    def responder(settings, payload, *, timeout=None):
        capturados.append(payload)
        if len(capturados) == 1:
            assert not any(mensaje["role"] == "tool" for mensaje in payload["messages"])
            return tool_call(
                "buscar_evidencia_banxico",
                {"consulta": "decisión sobre la tasa"},
            )
        if len(capturados) == 2:
            herramientas = [
                mensaje for mensaje in payload["messages"] if mensaje["role"] == "tool"
            ]
            assert herramientas and "BM-2026-11-05-TASA" in herramientas[0]["content"]
            return tool_call(
                "consultar_indicador",
                {
                    "indicadores": ["FP.CPI.TOTL.ZG"],
                    "anio_inicio": 2022,
                    "anio_fin": 2022,
                    "operacion": "tendencia",
                },
            )
        return final(
            {
                "answer": "La tasa bajó a 6.25% y la inflación de 2022 fue 7.90%.",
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
            }
        )

    monkeypatch.setattr(cliente, "post_chat", responder)
    resultado = analista.consultar(
        "Explica la decisión de tasa y compárala con la inflación de 2022."
    )

    assert len(capturados) == 3
    assert resultado["herramientas_usadas"] == [
        "buscar_evidencia_banxico",
        "consultar_indicador",
    ]
    assert resultado["pasos"] == 3
    assert resultado["llamadas_modelo"] == 3


def test_abstencion_tras_evidencia_vacia(monkeypatch, analista) -> None:
    capturados: list[dict] = []

    def responder(settings, payload, *, timeout=None):
        capturados.append(payload)
        if len(capturados) == 1:
            return tool_call(
                "buscar_evidencia_banxico",
                {"consulta": "capital de Francia"},
            )
        herramientas = [
            mensaje for mensaje in payload["messages"] if mensaje["role"] == "tool"
        ]
        assert herramientas and "sin-coincidencias" in herramientas[0]["content"]
        return final(
            {
                "abstain": True,
                "reason": "El corpus de Banxico no contiene evidencia sobre la capital de Francia.",
            }
        )

    monkeypatch.setattr(cliente, "post_chat", responder)
    resultado = analista.consultar("¿Cuál es la capital de Francia según Banxico?")

    assert resultado["estado"] == "abstencion"
    assert resultado["abstencion"] is True
    assert resultado["motivo_parada"] == "evidencia_insuficiente"
    assert resultado["claims"] == []
    assert resultado["fuentes"] == []
    assert resultado["herramientas_usadas"] == ["buscar_evidencia_banxico"]
    assert "no contiene evidencia" in resultado["answer"]
    assert resultado["eventos"][-1]["tipo"] == "parada"


def test_cita_parafraseada_se_rechaza(monkeypatch, analista) -> None:
    respuestas = [
        tool_call(
            "buscar_evidencia_banxico",
            {"consulta": "decisión sobre la tasa"},
        ),
        respuesta_documental(quote="La tasa se redujo a 6.25 por ciento en noviembre."),
        respuesta_documental(quote="La tasa se redujo a 6.25 por ciento en noviembre."),
    ]
    monkeypatch.setattr(cliente, "post_chat", lambda *a, **k: respuestas.pop(0))

    with pytest.raises(cliente.LlmRespuestaInvalida):
        analista.consultar("¿Qué pasó con la tasa?")


def test_cifra_inventada_se_rechaza(monkeypatch, analista) -> None:
    respuesta = final(
        {
            "answer": "La inflación fue 8.5% en 2022.",
            "claims": [
                {
                    "kind": "numerico",
                    "indicator_code": "FP.CPI.TOTL.ZG",
                    "year": 2022,
                    "value": 8.5,
                    "unit": "% anual",
                }
            ],
        }
    )
    respuestas = [
        tool_call(
            "consultar_indicador",
            {
                "indicadores": ["FP.CPI.TOTL.ZG"],
                "anio_inicio": 2022,
                "anio_fin": 2022,
                "operacion": "tendencia",
            },
        ),
        respuesta,
        respuesta,
    ]
    monkeypatch.setattr(cliente, "post_chat", lambda *a, **k: respuestas.pop(0))

    with pytest.raises(cliente.LlmRespuestaInvalida):
        analista.consultar("¿Cuánto fue la inflación en 2022?")


def test_sin_herramientas_una_respuesta_se_rechaza(monkeypatch, analista) -> None:
    respuesta = respuesta_documental()
    monkeypatch.setattr(cliente, "post_chat", lambda *a, **k: respuesta)

    with pytest.raises(cliente.LlmRespuestaInvalida):
        analista.consultar("¿Qué decidió Banxico sobre la tasa?")


def test_limite_de_pasos(monkeypatch, analista) -> None:
    monkeypatch.setattr(
        cliente,
        "post_chat",
        lambda *a, **k: tool_call(
            "buscar_evidencia_banxico",
            {"consulta": "decisión sobre la tasa"},
        ),
    )
    with pytest.raises(grafo.AnalistaLimitePasos):
        grafo.ejecutar(
            analista,
            "¿Qué decidió Banxico sobre la tasa?",
            analista.settings,
            max_pasos=1,
        )


def test_limite_de_tiempo(monkeypatch, analista) -> None:
    monkeypatch.setattr(
        cliente,
        "post_chat",
        lambda *a, **k: tool_call(
            "buscar_evidencia_banxico",
            {"consulta": "decisión sobre la tasa"},
        ),
    )
    with pytest.raises(grafo.AnalistaTiempo):
        grafo.ejecutar(
            analista,
            "¿Qué decidió Banxico sobre la tasa?",
            analista.settings,
            max_segundos=0.000001,
        )


def test_limite_de_presupuesto(monkeypatch, analista) -> None:
    monkeypatch.setattr(
        cliente,
        "post_chat",
        lambda *a, **k: tool_call(
            "buscar_evidencia_banxico",
            {"consulta": "decisión sobre la tasa"},
        ),
    )
    with pytest.raises(grafo.AnalistaPresupuesto):
        grafo.ejecutar(
            analista,
            "¿Qué decidió Banxico sobre la tasa?",
            analista.settings,
            presupuesto_tokens=1_000,
        )


def test_sin_configuracion_falla_cerrado(monkeypatch) -> None:
    settings = ajustes(
        llm_base_url=None,
        llm_api_key=None,
        llm_model=None,
    )
    servicio = AnalistaAsistido(
        settings,
        BriefingBanxico(FakeDatabase(), settings),
        CopilotoNlSql(None, settings),
    )
    monkeypatch.setattr(
        cliente,
        "post_chat",
        lambda *a, **k: pytest.fail("no debe llamar al proveedor sin configuración"),
    )
    with pytest.raises(cliente.LlmNoConfigurado):
        servicio.consultar("¿Qué decidió Banxico sobre la tasa?")


def test_phoenix_exporta_spans_sanitizados(monkeypatch, analista) -> None:
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
        InMemorySpanExporter,
    )

    exportador = InMemorySpanExporter()
    proveedor = TracerProvider()
    proveedor.add_span_processor(SimpleSpanProcessor(exportador))
    monkeypatch.setattr(observabilidad, "_PROVEEDOR", proveedor)
    monkeypatch.setattr(observabilidad, "_TRACER", None)

    respuestas = [
        tool_calls(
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
        ),
        final(
            {
                "answer": "La tasa bajó a 6.25% y la inflación de 2022 fue 7.90%.",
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
            }
        ),
    ]
    monkeypatch.setattr(cliente, "post_chat", lambda *a, **k: respuestas.pop(0))
    resultado = analista.consultar(
        "¿Cómo se relacionan la decisión de tasa y la inflación de 2022?"
    )

    spans = exportador.get_finished_spans()
    por_nombre = {span.name: span for span in spans}
    raiz = por_nombre["analista.run"]
    assert raiz.attributes["analista.consulta_id"] == resultado["consulta_id"]
    assert raiz.attributes["analista.mode"] == "simulado"
    assert raiz.attributes["analista.tools_order"] == (
        "buscar_evidencia_banxico,consultar_indicador"
    )
    assert raiz.attributes["analista.outcome"] == "completado"
    assert raiz.attributes["analista.calls_model"] == 2
    assert raiz.attributes["analista.calls_tools"] == 2
    assert raiz.attributes["analista.claims_documental"] == 1
    assert raiz.attributes["analista.claims_numerico"] == 1
    assert raiz.attributes["analista.external_writes"] == 0

    modelos = [span for span in spans if span.name == "analista.model"]
    herramientas = [span for span in spans if span.name.startswith("analista.tool.")]
    assert len(modelos) == 2
    assert {span.name for span in herramientas} == {
        "analista.tool.buscar_evidencia_banxico",
        "analista.tool.consultar_indicador",
    }
    assert all(
        span.parent.span_id == raiz.context.span_id for span in modelos + herramientas
    )
    assert modelos[0].attributes["analista.tools"] == (
        "buscar_evidencia_banxico,consultar_indicador"
    )
    assert modelos[-1].attributes["analista.final"] is True

    serializado = json.dumps(
        [
            {"nombre": span.name, "atributos": dict(span.attributes)}
            for span in spans
        ],
        ensure_ascii=False,
        default=str,
    )
    for prohibido in (
        "Cómo se relacionan",
        CITA_TASA,
        "7.8962761917",
        "clave-ficticia",
        "argumentos",
        "respuesta cruda",
        "127.0.0.1",
    ):
        assert prohibido not in serializado
    assert resultado["observabilidad"] == {"phoenix": "activado"}
    assert resultado["trace_id"] == format(raiz.context.trace_id, "032x")


def test_herramienta_fuera_del_catalogo_se_rechaza(monkeypatch, analista) -> None:
    monkeypatch.setattr(
        cliente,
        "post_chat",
        lambda *a, **k: tool_call("borrar_todo", {"confirmar": True}),
    )
    with pytest.raises(grafo.AnalistaPolitica):
        analista.consultar("¿Qué decidió Banxico sobre la tasa?")


def test_argumentos_invalidos_se_rechazan_antes_de_ejecutar(monkeypatch, analista) -> None:
    monkeypatch.setattr(
        cliente,
        "post_chat",
        lambda *a, **k: tool_call(
            "consultar_indicador",
            {
                "indicadores": ["FP.CPI.TOTL.ZG"],
                "anio_inicio": 2025,
                "anio_fin": 2019,
                "operacion": "maximo",
            },
        ),
    )
    with pytest.raises(grafo.AnalistaPolitica):
        analista.consultar("¿Cuál fue la inflación máxima?")


def test_ruta_http_devuelve_respuesta_verificada(monkeypatch, analista) -> None:
    respuestas = [
        tool_call(
            "buscar_evidencia_banxico",
            {"consulta": "decisión sobre la tasa"},
        ),
        respuesta_documental(),
    ]
    monkeypatch.setattr(cliente, "post_chat", lambda *a, **k: respuestas.pop(0))
    app = FastAPI()
    app.include_router(rutas.router, prefix="/api/v1")
    app.dependency_overrides[rutas.get_analista_service] = lambda: analista
    http = TestClient(app)

    respuesta = http.post(
        "/api/v1/analista/query",
        json={"question": "¿Qué decidió Banxico sobre la tasa en noviembre?"},
    )

    assert respuesta.status_code == 200
    assert respuesta.headers["Cache-Control"] == "no-store, max-age=0"
    body = respuesta.json()
    assert body["estado"] == "completado"
    assert body["modo_ejecucion"] == "simulado"
    assert body["claims"][0]["chunk_id"] == "BM-2026-11-05-TASA"


def test_ruta_rechaza_pregunta_invalida_antes_de_llamar_al_proveedor(
    monkeypatch, analista
) -> None:
    monkeypatch.setattr(
        cliente,
        "post_chat",
        lambda *a, **k: pytest.fail("una pregunta inválida no debe llamar al proveedor"),
    )
    app = FastAPI()
    app.include_router(rutas.router, prefix="/api/v1")
    app.dependency_overrides[rutas.get_analista_service] = lambda: analista
    http = TestClient(app)

    for cuerpo in (
        {"question": "abc"},
        {"question": "     "},
        {"question": "x" * 501},
    ):
        respuesta = http.post("/api/v1/analista/query", json=cuerpo)
        assert respuesta.status_code == 422

    extra = http.post(
        "/api/v1/analista/query",
        json={"question": "¿Qué pasó con la tasa?", "modelo": "otro"},
    )
    assert extra.status_code == 422


def test_ruta_bloquea_consulta_publica_por_omision(tmp_path, monkeypatch) -> None:
    """El interruptor de producción desactiva antes de cuota y proveedor."""
    settings = ajustes(
        analista_consulta_publica_habilitada=False,
        nl_sql_db_path=str(tmp_path / "wdi-bloqueado.sqlite3"),
    )
    servicio = AnalistaAsistido(
        settings,
        BriefingBanxico(FakeDatabase(), settings),
        CopilotoNlSql(None, settings),
    )
    monkeypatch.setattr(
        cliente,
        "post_chat",
        lambda *a, **k: pytest.fail("la consulta desactivada no debe llamar al proveedor"),
    )
    app = FastAPI()
    app.include_router(rutas.router, prefix="/api/v1")
    app.dependency_overrides[rutas.get_analista_service] = lambda: servicio
    http = TestClient(app)

    respuesta = http.post(
        "/api/v1/analista/query",
        json={"question": "¿Qué decidió Banxico sobre la tasa?"},
    )
    assert respuesta.status_code == 503
    assert "desactivada" in respuesta.json()["detail"]
    assert respuesta.headers["Cache-Control"] == "no-store, max-age=0"
    assert servicio.salud()["consulta_publica"]["habilitada"] is False


def test_salud_y_herramientas_no_exponen_secretos(analista) -> None:
    salud = analista.salud()
    serializado = json.dumps(salud, ensure_ascii=False).lower()
    assert salud["estado_producto"] == "piloto-local"
    assert salud["solo_lectura"] is True
    assert salud["evidencia"]["vector_search"] is False
    assert salud["consulta_publica"]["habilitada"] is True
    assert salud["mcp"]["publico"] is False
    assert "mongodb://" not in serializado
    assert "clave-ficticia" not in serializado
    assert "api_key" not in serializado
    nombres = {herramienta["nombre"] for herramienta in salud["herramientas"]}
    assert nombres == {"buscar_evidencia_banxico", "consultar_indicador"}
