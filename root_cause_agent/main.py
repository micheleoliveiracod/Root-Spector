"""Execução do grafo com respostas prontas, sem API, para testes."""

from __future__ import annotations

from langgraph.types import Command

from root_cause_agent.graph import build_graph
from root_cause_agent.models import Diagnostico


def rodar_investigacao_com_respostas(
    batch_id: int,
    respostas: list[str],
    *,
    graph=None,
    ciclos_anteriores: list | None = None,
) -> tuple[Diagnostico, object]:
    """Responde cada pausa com o próximo item de `respostas`. Retorna o
    diagnóstico e o grafo, que pode ser reutilizado em um novo ciclo."""
    if graph is None:
        graph = build_graph(":memory:")
    config = {"configurable": {"thread_id": str(batch_id)}}

    entrada: dict = {"batch_id": batch_id}
    if ciclos_anteriores is not None:
        entrada["ciclos_anteriores"] = ciclos_anteriores

    respostas_restantes = list(respostas)
    resultado = graph.invoke(entrada, config=config)
    while "__interrupt__" in resultado:
        resposta = respostas_restantes.pop(0)
        resultado = graph.invoke(Command(resume=resposta), config=config)

    return resultado["diagnostico"], graph
