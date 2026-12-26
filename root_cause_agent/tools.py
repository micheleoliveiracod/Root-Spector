"""Ferramentas expostas ao LLM e validação determinística das respostas."""

from __future__ import annotations

import sqlite3
import time
import unicodedata
from datetime import UTC, datetime
from typing import Annotated

from langchain_core.tools import tool
from langgraph.prebuilt import InjectedState

from root_cause_agent import lotes
from root_cause_agent.models import CasoSemelhante
from root_cause_agent.reports import listar_relatorios
from root_cause_agent.state import AgentState

# "sim" e "não" ficam de fora: podem ser respostas legítimas.
RESPOSTAS_EVASIVAS_CONHECIDAS = {
    "não sei",
    "nao sei",
    "sei lá",
    "sei la",
    "não faço ideia",
    "nao faco ideia",
    "não lembro",
    "nao lembro",
    "não sabe",
    "nao sabe",
    "desconheço",
    "desconheco",
    "n/a",
    "na",
    "-",
}

TAMANHO_MAXIMO_RESPOSTA = 2000
MAX_TENTATIVAS_CONSULTA_SQL = 2
INTERVALO_ENTRE_TENTATIVAS = 0.5


def validar_resposta_operador(resposta: str) -> bool:
    """Camada 1: rejeita resposta vazia, longa demais ou evasiva."""
    texto = resposta.strip().lower()
    return (
        bool(texto)
        and len(resposta) <= TAMANHO_MAXIMO_RESPOSTA
        and texto not in RESPOSTAS_EVASIVAS_CONHECIDAS
    )


def _normalizar_data_utc(data: str) -> datetime:
    """Converte uma data ISO para UTC. Data sem fuso é tratada como UTC."""
    valor = datetime.fromisoformat(data)
    if valor.tzinfo is None:
        return valor.replace(tzinfo=UTC)
    return valor.astimezone(UTC)


def _buscar_leituras_com_nova_tentativa(batch_id: int, inicio: datetime, fim: datetime) -> list:
    for tentativa in range(1, MAX_TENTATIVAS_CONSULTA_SQL + 1):
        try:
            return lotes.buscar_leituras_na_janela(batch_id, inicio, fim)
        except sqlite3.OperationalError:
            if tentativa == MAX_TENTATIVAS_CONSULTA_SQL:
                raise
            time.sleep(INTERVALO_ENTRE_TENTATIVAS)
    return []


# Nas duas ferramentas, os dados da investigação vêm do estado, nunca do LLM.
@tool
def consultar_leituras_biosensor(
    data_inicio: str,
    data_fim: str,
    state: Annotated[AgentState, InjectedState],
) -> str:
    """Consulta o histórico de leituras de biosensor (temperatura, pH,
    oxigênio dissolvido, pressão, velocidade do agitador) do lote sob
    investigação, numa janela de datas. Use para embasar uma pergunta com
    dado bruto quando a evidência agregada não for suficiente.

    Args:
        data_inicio: início da janela, formato ISO (ex: "2026-07-10T00:00:00").
        data_fim: fim da janela, formato ISO.
    """
    batch_id = state["nc_input"].batch_id

    try:
        inicio = _normalizar_data_utc(data_inicio)
        fim = _normalizar_data_utc(data_fim)
    except (ValueError, OverflowError):
        return (
            f"Datas inválidas: '{data_inicio}' / '{data_fim}'. Use formato "
            "ISO (ex: '2026-07-10T00:00:00')."
        )
    if inicio > fim:
        return f"data_inicio ({data_inicio}) é depois de data_fim ({data_fim}) -- inverta a janela."

    try:
        leituras = _buscar_leituras_com_nova_tentativa(batch_id, inicio, fim)
    except sqlite3.OperationalError as exc:
        return (
            f"Banco de dados indisponível (timeout de {lotes.TIMEOUT_SEGUNDOS:.0f}s "
            f"excedido após {MAX_TENTATIVAS_CONSULTA_SQL} tentativa(s)): {exc}. "
            "Tente novamente em instantes."
        )
    if not leituras:
        return (
            f"Nenhuma leitura encontrada para o lote {batch_id} entre "
            f"{data_inicio} e {data_fim}."
        )

    linhas = [
        f"{r['recorded_at']}: temp={r['temperature']}C, pH={r['ph']}, "
        f"OD={r['dissolved_oxygen']}%, pressao={r['pressure']}bar, "
        f"agitador={r['agitator_speed']}RPM"
        for r in leituras
    ]
    return f"{len(leituras)} leituras do lote {batch_id}:\n" + "\n".join(linhas)


def _sem_acentos(texto: str) -> str:
    """Iguala variações do LLM, como "Método" e "Metodo"."""
    decomposto = unicodedata.normalize("NFD", texto.strip().casefold())
    return "".join(c for c in decomposto if not unicodedata.combining(c))


def buscar_casos_semelhantes(state: AgentState) -> list[CasoSemelhante]:
    """Relatórios de outros lotes com a mesma categoria principal e ao menos
    um parâmetro fora da faixa em comum."""
    nc = state["nc_input"]
    categoria = _sem_acentos(state["categoria_principal"].categoria)
    parametros = set(nc.parametros_fora_da_faixa)
    return [
        CasoSemelhante(
            batch_id=d.nc.batch_id,
            categoria_principal=d.categoria_principal.categoria,
            causa_raiz=d.causa_raiz,
            gerado_em=d.gerado_em,
        )
        for d in listar_relatorios()
        if d.nc.batch_id != nc.batch_id
        and _sem_acentos(d.categoria_principal.categoria) == categoria
        and parametros & set(d.nc.parametros_fora_da_faixa)
    ]


@tool
def consultar_recorrencia(state: Annotated[AgentState, InjectedState]) -> str:
    """Verifica se esta não-conformidade já ocorreu antes, buscando em
    relatórios de investigações anteriores por casos com a mesma categoria
    Ishikawa principal e ao menos 1 parâmetro de biosensor fora da faixa em
    comum. Use antes de recomendar a tratativa, para informar no relatório
    se o caso é inédito ou recorrente."""
    casos = buscar_casos_semelhantes(state)
    if not casos:
        return "Nenhum caso semelhante encontrado -- esta não-conformidade parece inédita."
    linhas = [
        f"- Lote {c.batch_id} ({c.categoria_principal}, {c.gerado_em.date()}): {c.causa_raiz}"
        for c in casos
    ]
    return (
        f"{len(casos)} caso(s) semelhante(s) encontrado(s) em investigações anteriores:\n"
        + "\n".join(linhas)
    )


TOOLS = [consultar_leituras_biosensor]
