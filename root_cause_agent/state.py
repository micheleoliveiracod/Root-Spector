"""Estado compartilhado do grafo."""

from __future__ import annotations

from typing import Annotated

from langchain_core.messages import BaseMessage
from langgraph.graph.message import add_messages
from typing_extensions import TypedDict

from root_cause_agent.models import (
    CandidatoRAG,
    CategoriaAnalise,
    CategoriaDescartada,
    CicloAnterior,
    Diagnostico,
    NaoConformidade,
    PorQue,
    RespostaIshikawa,
)

# Ordem fixa das perguntas da fase Ishikawa.
CATEGORIAS_ISHIKAWA_ORDEM: list[str] = [
    "Metodo",
    "Maquina",
    "Material",
    "Mao de obra",
    "Meio ambiente",
    "Medicao",
]


class AgentState(TypedDict):
    batch_id: int
    nc_input: NaoConformidade
    regras_setor: dict
    messages: Annotated[list[BaseMessage], add_messages]

    # Ishikawa
    respostas_ishikawa: dict[str, RespostaIshikawa]
    categoria_atual: str | None
    categoria_principal: CategoriaAnalise | None
    categorias_descartadas: list[CategoriaDescartada]

    # 5 Porquês
    cadeia_porques: list[PorQue]
    numero_porque: int

    # Pergunta em andamento e respostas já aceitas pela Camada 1
    pergunta_atual: str | None
    tentativas_pergunta_atual: list[str]
    erro_informatividade: str | None

    # Resultado
    candidatos_rag: list[CandidatoRAG]
    recomendacao_tratativa: str | None
    diagnostico: Diagnostico | None
    ciclos_anteriores: list[CicloAnterior]
    relatorio_json: str | None
