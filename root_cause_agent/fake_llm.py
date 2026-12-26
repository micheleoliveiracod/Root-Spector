"""LLM determinístico e sem rede, ativado por `LLM_PROVIDER=fake`."""

from __future__ import annotations

from typing import get_origin

from langchain_core.messages import AIMessage
from pydantic import BaseModel

RESPOSTA_FAKE = "Pergunta gerada pelo LLM fake (LLM_PROVIDER=fake)?"


def _valor_dummy(annotation):
    origin = get_origin(annotation)
    if origin is list:
        return []
    if annotation is bool:
        return True
    if annotation is str:
        return "resposta gerada pelo LLM fake (LLM_PROVIDER=fake)"
    if annotation is int:
        return 1
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return _instancia_dummy(annotation)
    return None


def _instancia_dummy(schema: type[BaseModel]) -> BaseModel:
    valores = {nome: _valor_dummy(campo.annotation) for nome, campo in schema.model_fields.items()}
    return schema(**valores)


class _FakeBound:
    def __init__(self, tools=None):
        self._tools = tools or []

    def invoke(self, mensagens):
        # Cobre o ramo em que o LLM decide consultar a recorrência.
        nomes = {getattr(t, "name", None) for t in self._tools}
        if "consultar_recorrencia" in nomes:
            return AIMessage(
                content="",
                tool_calls=[
                    {"name": "consultar_recorrencia", "args": {}, "id": "fake-tool-call-1"}
                ],
            )
        return AIMessage(content=RESPOSTA_FAKE)


class _FakeStructured:
    def __init__(self, schema: type[BaseModel]):
        self.schema = schema

    def invoke(self, mensagens):
        return _instancia_dummy(self.schema)


class FakeChatModel:
    """Interface mínima de ChatModel usada pelos nós."""

    def bind_tools(self, tools):
        return _FakeBound(tools)

    def with_structured_output(self, schema: type[BaseModel]):
        return _FakeStructured(schema)

    def invoke(self, mensagens):
        return AIMessage(content=RESPOSTA_FAKE)

    def with_fallbacks(self, fallbacks):
        return self
