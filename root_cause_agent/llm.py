"""Seleção do LLM por variável de ambiente, com cadeia de fallback."""

from __future__ import annotations

import os

from root_cause_agent.erros import FalhaLLMError
from root_cause_agent.observabilidade import CallbackObservabilidadeLLM, log_chamada_llm

# (variável da chave, variável do modelo, modelo padrão, provedor), em ordem de acionamento.
_FALLBACKS = (
    ("GOOGLE_API_KEY", "LLM_FALLBACK_GEMINI_MODEL", "gemini-2.5-flash", "google_genai"),
    (
        "ANTHROPIC_API_KEY",
        "LLM_FALLBACK_ANTHROPIC_MODEL",
        "claude-3-5-haiku-latest",
        "anthropic",
    ),
    ("OPENAI_API_KEY", "LLM_FALLBACK_OPENAI_MODEL", "gpt-4o-mini", "openai"),
)

_callback_observabilidade = CallbackObservabilidadeLLM()


def _criar_modelo(modelo: str, provedor: str):
    from langchain.chat_models import init_chat_model

    # O callback fica no modelo porque bind_tools() descarta o de with_config().
    return init_chat_model(modelo, model_provider=provedor, callbacks=[_callback_observabilidade])


def _criar_modelos_disponiveis(candidatos: list[tuple[str, str]]) -> list:
    """Ignora, com registro no log, o provedor que não pode ser criado, como
    o principal sem chave de API."""
    modelos = []
    for modelo, provedor in candidatos:
        try:
            modelos.append(_criar_modelo(modelo, provedor))
        except Exception as erro:
            log_chamada_llm(provedor, modelo, 0.0, sucesso=False, erro=str(erro))
    return modelos


def get_llm():
    """Provedor principal seguido dos que têm chave configurada.
    `LLM_PROVIDER=fake` ativa um modelo determinístico, sem rede."""
    provedor = os.getenv("LLM_PROVIDER", "groq")
    if provedor == "fake":
        from root_cause_agent.fake_llm import FakeChatModel

        return FakeChatModel()

    candidatos = [(os.getenv("LLM_MODEL", "openai/gpt-oss-120b"), provedor)]
    candidatos += [
        (os.getenv(variavel_modelo, modelo_padrao), provedor_fallback)
        for chave, variavel_modelo, modelo_padrao, provedor_fallback in _FALLBACKS
        if os.getenv(chave)
    ]
    modelos = _criar_modelos_disponiveis(candidatos)
    if not modelos:
        raise FalhaLLMError("Nenhum provedor de LLM configurado.")
    principal, *fallbacks = modelos
    return principal.with_fallbacks(fallbacks) if fallbacks else principal
