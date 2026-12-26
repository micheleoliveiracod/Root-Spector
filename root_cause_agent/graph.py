"""Montagem e compilação do StateGraph."""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path
from typing import Optional

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, StateGraph
from langgraph.prebuilt import ToolNode, tools_condition

from root_cause_agent import models, nodes
from root_cause_agent.banco import url_postgres
from root_cause_agent.config import CHECKPOINT_DB_PATH
from root_cause_agent.observabilidade import configurar_logging, log_no_executado
from root_cause_agent.state import AgentState
from root_cause_agent.tools import TOOLS


def _com_log_estruturado(nome: str, no):
    """Emite um log por execução do nó, inclusive quando ele pausa ou falha."""
    chamar = no.invoke if hasattr(no, "invoke") else no

    # O LangGraph só injeta o config com a anotação Optional explícita.
    def envolto(state: AgentState, config: Optional[RunnableConfig] = None) -> dict:  # noqa: UP045
        inicio = time.monotonic()
        try:
            return chamar(state)
        finally:
            duracao = time.monotonic() - inicio
            thread_id = ((config or {}).get("configurable") or {}).get("thread_id")
            log_no_executado(nome, thread_id, state.get("batch_id"), duracao)

    return envolto


def _checkpointer_postgres(url: str, serde: JsonPlusSerializer):
    from langgraph.checkpoint.postgres import PostgresSaver
    from psycopg import Connection
    from psycopg.rows import dict_row

    # from_conn_string() fecharia a conexão, que precisa durar todo o processo.
    conn = Connection.connect(url, autocommit=True, prepare_threshold=0, row_factory=dict_row)
    checkpointer = PostgresSaver(conn, serde=serde)
    checkpointer.setup()
    return checkpointer


def _criar_checkpointer(checkpoint_db_path: str | None):
    """Postgres quando DATABASE_URL estiver definida; senão, SQLite local."""
    serde = JsonPlusSerializer(
        allowed_msgpack_modules={("root_cause_agent.models", nome) for nome in models.__all__}
    )
    url = url_postgres()
    if url:
        return _checkpointer_postgres(url, serde)

    caminho = checkpoint_db_path or str(CHECKPOINT_DB_PATH)
    if caminho != ":memory:":
        Path(caminho).parent.mkdir(parents=True, exist_ok=True)
    return SqliteSaver(sqlite3.connect(caminho, check_same_thread=False), serde=serde)


def build_graph(checkpoint_db_path: str | None = None):
    """Compila o grafo. Aceita outro caminho de checkpoint, como ":memory:"."""
    configurar_logging()
    g = StateGraph(AgentState)

    nos = {
        "preparar_contexto": nodes.preparar_contexto,
        "formular_pergunta_ishikawa": nodes.formular_pergunta_ishikawa,
        "usar_ferramenta": ToolNode(TOOLS),
        "perguntar_operador": nodes.perguntar_operador,
        "avaliar_informatividade": nodes.avaliar_informatividade,
        "orquestrar_analise": nodes.orquestrar_analise,
        "formular_porque": nodes.formular_porque,
        "gerar_causa_raiz": nodes.gerar_causa_raiz,
        "pre_busca_rag": nodes.pre_busca_rag,
        "recomendar_tratativa": nodes.recomendar_tratativa,
    }
    for nome, no in nos.items():
        g.add_node(nome, _com_log_estruturado(nome, no))

    g.set_entry_point("preparar_contexto")
    g.add_edge("preparar_contexto", "formular_pergunta_ishikawa")
    for formular in ("formular_pergunta_ishikawa", "formular_porque"):
        g.add_conditional_edges(
            formular, tools_condition, {"tools": "usar_ferramenta", END: "perguntar_operador"}
        )
    g.add_conditional_edges(
        "usar_ferramenta",
        nodes.rotear_apos_ferramenta,
        ["formular_pergunta_ishikawa", "formular_porque"],
    )
    g.add_edge("perguntar_operador", "avaliar_informatividade")
    g.add_conditional_edges(
        "avaliar_informatividade",
        nodes.rotear_apos_avaliar,
        [
            "perguntar_operador",
            "formular_pergunta_ishikawa",
            "orquestrar_analise",
            "formular_porque",
            "gerar_causa_raiz",
        ],
    )

    # Ramos paralelos. Não há aresta de pre_busca_rag para recomendar_tratativa:
    # a junção dispararia antes do fim dos 5 Porquês, ainda sem diagnóstico.
    g.add_edge("orquestrar_analise", "formular_porque")
    g.add_edge("orquestrar_analise", "pre_busca_rag")
    g.add_edge("gerar_causa_raiz", "recomendar_tratativa")
    g.add_edge("recomendar_tratativa", END)

    return g.compile(checkpointer=_criar_checkpointer(checkpoint_db_path))
