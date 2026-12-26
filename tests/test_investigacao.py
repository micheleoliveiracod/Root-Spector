"""Retomada, falhas e entradas inválidas do ciclo de investigação."""

from __future__ import annotations

import logging
import shutil
import sqlite3
from threading import Event, Thread

import pytest
from fastapi.testclient import TestClient
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage

from root_cause_agent import banco, config, llm, nodes, observabilidade, reports
from root_cause_agent.fake_llm import FakeChatModel
from root_cause_agent.graph import build_graph
from root_cause_agent.investigacao import AVISO_RESPOSTA_MANTIDA
from root_cause_agent.models import Classification
from root_cause_agent.tools import _sem_acentos

RESPOSTA = "resposta detalhada"


@pytest.fixture
def client(fake_llm, monkeypatch):
    import backend.main as backend_main

    monkeypatch.setattr(backend_main, "grafo", build_graph(":memory:"))
    return TestClient(backend_main.app)


@pytest.fixture
def banco_editavel(monkeypatch, tmp_path):
    caminho = tmp_path / "biotecpredict.db"
    shutil.copy(config.DB_PATH, caminho)
    monkeypatch.setattr(config, "DB_PATH", caminho)

    def inserir_lote(status="COMPLETED", score=70, risco="HIGH_RISK", leituras=1, ph=7):
        conn = sqlite3.connect(caminho)
        conn.execute(
            "INSERT INTO batches VALUES (900, '2026-07-10T08:00:00+00:00', ?, ?, ?)",
            (status, score, risco),
        )
        for _ in range(leituras):
            conn.execute(
                "INSERT INTO sensor_readings (batch_id, temperature, ph, dissolved_oxygen, "
                "pressure, agitator_speed, recorded_at) "
                "VALUES (900, 25, ?, 85, 5.1, 250, '2026-07-10T08:00:00+00:00')",
                (ph,),
            )
        conn.commit()
        conn.close()

    return inserir_lote


def _iniciar(client, lote):
    return client.post(f"/api/investigacoes/{lote}/iniciar")


def _responder(client, lote, resposta=RESPOSTA):
    return client.post(f"/api/investigacoes/{lote}/responder", json={"resposta": resposta})


def _derrubar_llm(monkeypatch):
    def falhar():
        raise RuntimeError("provedores fora do ar")

    class _Indisponivel(FakeChatModel):
        def bind_tools(self, tools):
            return type("_Falha", (), {"invoke": lambda *_: falhar()})()

        def with_structured_output(self, schema):
            return self.bind_tools([])

    monkeypatch.setattr(nodes, "get_llm", _Indisponivel)


def _restaurar_llm(monkeypatch):
    monkeypatch.setattr(nodes, "get_llm", FakeChatModel)


def test_iniciar_retoma_a_pergunta_pendente(client):
    _iniciar(client, 511)
    for _ in range(3):
        pendente = _responder(client, 511).json()

    assert _iniciar(client, 511).json() == pendente
    assert pendente["indice"] == 4


@pytest.mark.parametrize("retomar", [_iniciar, _responder])
@pytest.mark.parametrize("respondidas", [1, 5, 10])
def test_falha_do_llm_preserva_o_progresso(client, monkeypatch, retomar, respondidas):
    _iniciar(client, 511)
    for _ in range(respondidas):
        _responder(client, 511)

    _derrubar_llm(monkeypatch)
    assert _responder(client, 511, "resposta antes da falha").status_code == 503
    assert client.get("/api/investigacoes/511/revisao").status_code == 400

    _restaurar_llm(monkeypatch)
    corpo = retomar(client, 511).json()
    if respondidas == 10:
        assert corpo["status"] == "pronto_para_revisao"
        revisao = client.get("/api/investigacoes/511/revisao").json()
        esperada = RESPOSTA if retomar is _responder else "resposta antes da falha"
        assert revisao["cadeia_de_porques"][-1]["resposta"] == esperada
        return
    posicao = respondidas + 2
    assert (corpo["fase"], corpo["indice"]) == (
        ("ishikawa", posicao) if posicao <= 6 else ("porques", posicao - 6)
    )


def test_limite_de_rejeicoes_encerra_e_permite_nova_investigacao(client):
    _iniciar(client, 511)
    _responder(client, 511)
    respostas = [_responder(client, 511, "-").status_code for _ in range(5)]

    assert respostas == [200, 200, 200, 200, 429]
    assert _iniciar(client, 511).json()["indice"] == 1


def test_reenvio_da_ultima_resposta_nao_duplica_o_relatorio(client):
    _iniciar(client, 511)
    for _ in range(11):
        _responder(client, 511)

    assert _responder(client, 511).json()["status"] == "pronto_para_revisao"
    assert len(reports.listar_relatorios()) == 1


def test_responder_sem_iniciar_devolve_400(client):
    assert _responder(client, 511).status_code == 400


def test_lote_inexistente_ou_nao_concluido_devolve_404(client, banco_editavel):
    banco_editavel(status="PROCESSING", score=None, risco=None)

    assert _iniciar(client, 99999).status_code == 404
    assert _iniciar(client, 900).status_code == 404


def test_lote_sem_leituras_nao_derruba_a_lista(client, banco_editavel):
    banco_editavel(leituras=0)

    assert client.get("/api/lotes").status_code == 200
    assert _iniciar(client, 900).status_code == 422


def test_lote_sem_predicao_de_risco_pode_ser_investigado(client, banco_editavel):
    banco_editavel(score=90, risco=None)

    lote = next(x for x in client.get("/api/lotes").json() if x["batch_id"] == 900)
    assert lote["risk_prediction"] is None
    assert lote["classification"] == Classification.ACCEPTABLE
    assert lote["elegivel"] is True

    _iniciar(client, 900)
    for _ in range(11):
        _responder(client, 900)
    pdf = client.get("/api/investigacoes/900/relatorio.pdf")
    assert pdf.content.startswith(b"%PDF")


def test_ferramenta_de_leituras_funciona_dentro_do_grafo(client, monkeypatch):
    """A validação do estado injetado exige todos os campos de AgentState."""
    recebidas = []

    class _ComFerramenta(FakeChatModel):
        def bind_tools(self, tools):
            chamada = {
                "name": tools[0].name,
                "args": {"data_inicio": "2026-07-08", "data_fim": "2026-07-11"},
                "id": "1",
            }
            resposta = AIMessage(content="", tool_calls=[chamada])
            return type("_Modelo", (), {"invoke": lambda *_: resposta})()

        def invoke(self, mensagens):
            recebidas.append(mensagens[-1].content)
            return AIMessage(content="pergunta com evidência")

    monkeypatch.setattr(nodes, "get_llm", _ComFerramenta)

    assert _iniciar(client, 511).json()["pergunta"] == "pergunta com evidência"
    assert recebidas[0].startswith("48 leituras do lote 511")


def test_pdf_escapa_html_da_resposta(client, monkeypatch):
    renderizados = []
    original = reports.pisa.CreatePDF

    def espiar(src, dest):
        renderizados.append(src)
        return original(src=src, dest=dest)

    monkeypatch.setattr(reports.pisa, "CreatePDF", espiar)
    _iniciar(client, 511)
    for _ in range(11):
        _responder(client, 511, '<img src="http://exemplo.invalid/x.png"> pH < 6')
    client.get("/api/investigacoes/511/relatorio.pdf")

    assert "<img" not in renderizados[0]
    assert "pH &lt; 6" in renderizados[0]


def test_falha_no_banco_de_log_nao_interrompe_e_reconecta(monkeypatch, capsys):
    handler = observabilidade.HandlerBancoDeDados()
    registro = logging.LogRecord("x", logging.INFO, __file__, 1, "no_executado", (), None)
    conectar = banco.conectar

    def falhar():
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(banco, "conectar", falhar)
    handler.emit(registro)
    monkeypatch.setattr(banco, "conectar", conectar)
    handler.emit(registro)
    handler.close()

    assert len(banco.consultar("SELECT * FROM eventos_log")) == 1


@pytest.mark.parametrize("usar", ["direto", "bind_tools"])
def test_chamada_ao_llm_e_registrada_mesmo_com_ferramentas(monkeypatch, mocker, usar):
    registros = []
    monkeypatch.setattr(
        observabilidade, "log_chamada_llm", lambda provedor, *resto: registros.append(provedor)
    )

    class _Modelo(GenericFakeChatModel):
        def bind_tools(self, tools, **kwargs):
            return self.bind(tools=tools)

    mocker.patch(
        "langchain.chat_models.init_chat_model",
        side_effect=lambda model, model_provider, callbacks: _Modelo(
            messages=iter([AIMessage(content="ok")]), callbacks=callbacks
        ),
    )
    for chave in ("GOOGLE_API_KEY", "ANTHROPIC_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(chave, raising=False)
    monkeypatch.setenv("LLM_PROVIDER", "groq")

    modelo = llm.get_llm()
    (modelo.bind_tools([]) if usar == "bind_tools" else modelo).invoke("oi")

    assert registros == ["_Modelo"]


def test_categoria_ignora_acentos_e_caixa():
    assert _sem_acentos("Método ") == _sem_acentos("metodo")


def _concluir_ciclo(client, lote):
    for _ in range(11):
        corpo = _responder(client, lote).json()
    assert corpo["status"] == "pronto_para_revisao"


def _estado(lote):
    import backend.main as backend_main

    return backend_main.grafo.get_state({"configurable": {"thread_id": str(lote)}}).values


def test_iniciar_lote_concluido_reabre_a_revisao_sem_perder_o_ciclo(client):
    _iniciar(client, 511)
    _concluir_ciclo(client, 511)

    assert _iniciar(client, 511).json()["status"] == "pronto_para_revisao"
    assert client.get("/api/investigacoes/511/relatorio.pdf").status_code == 200
    assert len(reports.listar_relatorios()) == 1


def test_lote_nao_elegivel_devolve_422(client):
    assert _iniciar(client, 501).status_code == 422


def test_leitura_nula_nao_derruba_a_lista_nem_a_investigacao(client, banco_editavel):
    banco_editavel(ph=None)

    assert client.get("/api/lotes").status_code == 200
    metricas = _iniciar(client, 900).json()["nc"]["sensor_metrics"]
    assert "ph" not in metricas
    assert "temperature" in metricas


def test_resposta_corrigida_apos_falha_substitui_a_nao_avaliada(client, monkeypatch):
    _iniciar(client, 511)
    _derrubar_llm(monkeypatch)
    assert _responder(client, 511, "texto original").status_code == 503

    _restaurar_llm(monkeypatch)
    corpo = _responder(client, 511, "texto corrigido").json()

    assert corpo["indice"] == 2
    assert "aviso" not in corpo
    registrada = _estado(511)["respostas_ishikawa"]["Metodo"]
    assert registrada.resposta == "texto corrigido"
    assert registrada.tentativas == ["texto corrigido"]


def test_resposta_corrigida_apos_falha_passa_pela_camada_1(client, monkeypatch):
    _iniciar(client, 511)
    _derrubar_llm(monkeypatch)
    _responder(client, 511, "texto original")

    _restaurar_llm(monkeypatch)
    corpo = _responder(client, 511, "não sei").json()

    assert corpo["indice"] == 1
    assert corpo["erro"]


def test_reenvio_avisa_quando_a_resposta_ja_estava_registrada(client, monkeypatch):
    class _FalhaAoPerguntar(FakeChatModel):
        def bind_tools(self, tools):
            raise nodes.FalhaLLMError("fora do ar")

    _iniciar(client, 511)
    monkeypatch.setattr(nodes, "get_llm", _FalhaAoPerguntar)
    assert _responder(client, 511, "texto original").status_code == 503

    _restaurar_llm(monkeypatch)
    corpo = _responder(client, 511, "texto corrigido").json()

    assert corpo["indice"] == 2
    assert corpo["aviso"] == AVISO_RESPOSTA_MANTIDA
    assert _estado(511)["respostas_ishikawa"]["Metodo"].resposta == "texto original"


def test_requisicao_simultanea_no_mesmo_lote_devolve_409(client, monkeypatch):
    avaliando, liberar = Event(), Event()

    class _Lento(FakeChatModel):
        def with_structured_output(self, schema):
            avaliando.set()
            assert liberar.wait(timeout=10)
            return super().with_structured_output(schema)

    _iniciar(client, 511)
    monkeypatch.setattr(nodes, "get_llm", _Lento)
    respostas = []
    envio = Thread(target=lambda: respostas.append(_responder(client, 511)))
    envio.start()
    try:
        assert avaliando.wait(timeout=10)
        assert _iniciar(client, 511).status_code == 409
        assert _responder(client, 511).status_code == 409
        assert _iniciar(client, 512).status_code == 200
    finally:
        liberar.set()
        envio.join()

    assert respostas[0].json()["indice"] == 2
    assert _iniciar(client, 511).json()["indice"] == 2


def test_novo_ciclo_grava_relatorio_mesmo_com_link_antigo_no_checkpoint(client):
    """Versões anteriores não limpavam `relatorio_json` ao abrir um ciclo."""
    import backend.main as backend_main

    _iniciar(client, 511)
    backend_main.grafo.update_state(
        {"configurable": {"thread_id": "511"}},
        {"relatorio_json": "/api/relatorios/999"},
        as_node="formular_pergunta_ishikawa",
    )
    _iniciar(client, 511)
    _concluir_ciclo(client, 511)

    link = client.get("/api/investigacoes/511/revisao").json()["relatorio"]["json"]
    assert link != "/api/relatorios/999"
    assert client.get(link).status_code == 200
