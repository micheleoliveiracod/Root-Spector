"""Teste básico: consultar_leituras_biosensor filtra corretamente a janela
de datas em sensor_readings (tests/fixtures/biotecpredict_teste.db), e
validar_resposta_operador rejeita vazio/frases evasivas.
"""

from __future__ import annotations

import sqlite3

import pytest

from root_cause_agent import config, lotes, tools
from root_cause_agent.models import Classification, NaoConformidade, RiskPrediction
from root_cause_agent.tools import (
    TAMANHO_MAXIMO_RESPOSTA,
    consultar_leituras_biosensor,
    validar_resposta_operador,
)


def _estado(batch_id: int) -> dict:
    nc = NaoConformidade(
        batch_id=batch_id,
        upload_date="2026-07-10T08:00:00+00:00",
        compliance_score=38.0,
        classification=Classification.CRITICAL,
        risk_prediction=RiskPrediction.HIGH_RISK,
        sensor_metrics={},
        parametros_fora_da_faixa=[],
    )
    return {"nc_input": nc}


def test_janela_de_datas_filtra_corretamente():
    # leituras do lote 511 na fixture vão de 2026-07-08T08:00:00+00:00 até
    # 2026-07-10T07:00:00+00:00
    resultado = consultar_leituras_biosensor.func(
        data_inicio="2026-07-08T00:00:00",
        data_fim="2026-07-10T08:00:00",
        state=_estado(511),
    )
    assert "leituras do lote 511" in resultado
    assert "Nenhuma leitura" not in resultado


def test_janela_sem_leituras_correspondentes():
    resultado = consultar_leituras_biosensor.func(
        data_inicio="2020-01-01T00:00:00",
        data_fim="2020-01-02T00:00:00",
        state=_estado(511),
    )
    assert "Nenhuma leitura encontrada" in resultado


@pytest.mark.parametrize("gravada", [
    "2026-07-19T19:29:20+00:00",
    "2026-07-19 19:29:20.225564",
    "2026-07-19T16:29:20-03:00",
])
@pytest.mark.parametrize("inicio, fim, encontra", [
    ("2026-07-19T00:00:00", "2026-07-19T23:59:59", True),
    ("2026-07-19 19:00:00", "2026-07-19T20:00:00Z", True),
    ("2026-07-19T16:00:00-03:00", "2026-07-19T17:00:00-03:00", True),
    ("2026-07-19T20:00:00", "2026-07-19T23:59:59", False),
    ("2026-07-19T00:00:00", "2026-07-19T19:00:00", False),
])
def test_janela_independe_do_formato_da_data(monkeypatch, tmp_path, gravada, inicio, fim, encontra):
    banco = tmp_path / "formatos.db"
    conn = sqlite3.connect(banco)
    conn.execute(
        "CREATE TABLE sensor_readings (id INTEGER PRIMARY KEY, batch_id, temperature, ph, "
        "dissolved_oxygen, pressure, agitator_speed, recorded_at)"
    )
    conn.execute("INSERT INTO sensor_readings VALUES (1, 511, 25, 7, 87, 5, 260, ?)", (gravada,))
    conn.commit()
    conn.close()
    monkeypatch.setattr(config, "DB_PATH", banco)

    resultado = consultar_leituras_biosensor.func(
        data_inicio=inicio, data_fim=fim, state=_estado(511)
    )

    assert ("1 leituras do lote 511" in resultado) is encontra


def test_data_invalida_retorna_mensagem_de_erro_sem_lancar_excecao():
    resultado = consultar_leituras_biosensor.func(
        data_inicio="não-é-uma-data",
        data_fim="2026-07-11T08:00:00",
        state=_estado(511),
    )
    assert "Datas inválidas" in resultado


def test_janela_invertida_retorna_mensagem_de_erro():
    resultado = consultar_leituras_biosensor.func(
        data_inicio="2026-07-11T08:00:00",
        data_fim="2026-07-10T08:00:00",
        state=_estado(511),
    )
    assert "inverta a janela" in resultado


def test_conexao_usa_o_timeout_configurado(monkeypatch):
    """Issue #49: o timeout explícito (TIMEOUT_SEGUNDOS) precisa
    chegar de fato até sqlite3.connect, não só existir como constante."""
    chamadas = []
    connect_original = sqlite3.connect

    def connect_espiao(*args, **kwargs):
        chamadas.append(kwargs.get("timeout"))
        return connect_original(*args, **kwargs)

    monkeypatch.setattr(tools.sqlite3, "connect", connect_espiao)

    consultar_leituras_biosensor.func(
        data_inicio="2026-07-08T00:00:00",
        data_fim="2026-07-10T08:00:00",
        state=_estado(511),
    )

    assert chamadas == [lotes.TIMEOUT_SEGUNDOS]


def test_retry_recupera_apos_falha_transitoria(monkeypatch):
    """1ª tentativa falha com "database is locked" (ex. outro processo
    segurando o arquivo), 2ª tentativa recupera -- a tool não propaga a
    exceção nem desiste antes de esgotar MAX_TENTATIVAS_CONSULTA_SQL."""
    chamadas = {"n": 0}
    connect_original = sqlite3.connect

    def connect_falha_uma_vez(*args, **kwargs):
        chamadas["n"] += 1
        if chamadas["n"] == 1:
            raise sqlite3.OperationalError("database is locked")
        return connect_original(*args, **kwargs)

    monkeypatch.setattr(tools.sqlite3, "connect", connect_falha_uma_vez)
    monkeypatch.setattr(tools, "INTERVALO_ENTRE_TENTATIVAS", 0)

    resultado = consultar_leituras_biosensor.func(
        data_inicio="2026-07-08T00:00:00",
        data_fim="2026-07-10T08:00:00",
        state=_estado(511),
    )

    assert chamadas["n"] == 2
    assert "leituras do lote 511" in resultado


def test_retry_desiste_apos_esgotar_tentativas_e_retorna_mensagem_tratavel(monkeypatch):
    """Banco travado/corrompido de forma persistente: a tool retorna uma
    mensagem de erro tratável pro LLM em vez de lançar sqlite3.OperationalError."""

    def connect_sempre_falha(*args, **kwargs):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(tools.sqlite3, "connect", connect_sempre_falha)
    monkeypatch.setattr(tools, "INTERVALO_ENTRE_TENTATIVAS", 0)

    resultado = consultar_leituras_biosensor.func(
        data_inicio="2026-07-08T00:00:00",
        data_fim="2026-07-10T08:00:00",
        state=_estado(511),
    )

    assert "indisponível" in resultado.lower()
    assert "database is locked" in resultado


def test_consulta_restrita_ao_batch_id_do_estado_nao_ao_argumento():
    """batch_id nunca é um parâmetro exposto ao LLM -- vem de state via
    InjectedState. Confirma que a tool nem aceita esse argumento."""
    assert "batch_id" not in consultar_leituras_biosensor.args


@pytest.mark.parametrize(
    "resposta",
    ["", "   ", "não sei", "Não Sei", "sei lá", "não lembro", "n/a", "-", "desconheço"],
)
def test_validar_resposta_operador_rejeita_vazia_ou_evasiva(resposta):
    assert validar_resposta_operador(resposta) is False


@pytest.mark.parametrize(
    "resposta",
    ["sim", "não", "a manutenção estava atrasada", "Sim, seguimos o procedimento padrão"],
)
def test_validar_resposta_operador_aceita_respostas_curtas_legitimas(resposta):
    assert validar_resposta_operador(resposta) is True


def test_validar_resposta_operador_rejeita_acima_do_limite_de_tamanho():
    """Guardrail (Fase 2, governança): resposta acima de
    TAMANHO_MAXIMO_RESPOSTA caracteres é rejeitada, mesmo que não seja
    vazia nem bata com nenhuma frase evasiva conhecida."""
    resposta = "a" * (TAMANHO_MAXIMO_RESPOSTA + 1)
    assert validar_resposta_operador(resposta) is False


def test_validar_resposta_operador_aceita_ate_o_limite_de_tamanho():
    resposta = "a" * TAMANHO_MAXIMO_RESPOSTA
    assert validar_resposta_operador(resposta) is True
