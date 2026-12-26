"""Limite de taxa, chave de API interna e origens de CORS."""

from __future__ import annotations

import os
import secrets
import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request

LIMITE_REQUISICOES_POR_JANELA = 20
JANELA_LIMITE_TAXA_SEGUNDOS = 60
MENSAGEM_LIMITE_TAXA = "Limite de requisições excedido, tente novamente em instantes."
MENSAGEM_API_KEY_INVALIDA = "Chave de API ausente ou inválida."

# Contador por processo: com várias réplicas, seria preciso um compartilhado.
_requisicoes_por_ip: dict[str, deque[float]] = defaultdict(deque)


def limitar_taxa(request: Request) -> None:
    """Limita as requisições por IP. Sem efeito com `LLM_PROVIDER=fake`."""
    if os.getenv("LLM_PROVIDER") == "fake":
        return
    agora = time.monotonic()
    janela = _requisicoes_por_ip[request.client.host if request.client else "desconhecido"]
    while janela and agora - janela[0] > JANELA_LIMITE_TAXA_SEGUNDOS:
        janela.popleft()
    if len(janela) >= LIMITE_REQUISICOES_POR_JANELA:
        raise HTTPException(429, MENSAGEM_LIMITE_TAXA)
    janela.append(agora)


def exigir_api_key(request: Request) -> None:
    """Exige `X-API-Key` quando INTERNAL_API_KEY estiver definida."""
    esperada = os.getenv("INTERNAL_API_KEY")
    recebida = request.headers.get("X-API-Key", "")
    if esperada and not secrets.compare_digest(recebida.encode(), esperada.encode()):
        raise HTTPException(401, MENSAGEM_API_KEY_INVALIDA)


def origens_cors() -> list[str]:
    origens = os.getenv("CORS_ALLOWED_ORIGINS", "*")
    return [origem.strip() for origem in origens.split(",") if origem.strip()]
