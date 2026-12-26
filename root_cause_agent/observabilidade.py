"""Log estruturado: JSON em stdout e registro na tabela `eventos_log`."""

from __future__ import annotations

import json
import logging
import sys
import time
from datetime import UTC, datetime
from typing import Any

from langchain_core.callbacks import BaseCallbackHandler

from root_cause_agent import banco

NOME_LOGGER = "root_cause_agent"

DDL_EVENTOS_LOG = """
CREATE TABLE IF NOT EXISTS eventos_log (
    id {id},
    timestamp TEXT NOT NULL,
    nivel TEXT NOT NULL,
    mensagem TEXT NOT NULL,
    thread_id TEXT,
    batch_id INTEGER,
    no TEXT,
    duracao_s DOUBLE PRECISION,
    provedor TEXT,
    modelo TEXT,
    sucesso BOOLEAN,
    erro TEXT
)
"""

_COLUNAS_DADOS = (
    "thread_id",
    "batch_id",
    "no",
    "duracao_s",
    "provedor",
    "modelo",
    "sucesso",
    "erro",
)
_COLUNAS = ("timestamp", "nivel", "mensagem", *_COLUNAS_DADOS)
_SQL_INSERIR_EVENTO = (
    f"INSERT INTO eventos_log ({', '.join(_COLUNAS)}) VALUES ({', '.join('?' * len(_COLUNAS))})"
)


def _campos_basicos(record: logging.LogRecord) -> dict:
    return {
        "timestamp": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
        "nivel": record.levelname,
        "mensagem": record.getMessage(),
    }


class FormatadorJSON(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        dados = getattr(record, "dados_estruturados", {})
        return json.dumps({**_campos_basicos(record), **dados}, ensure_ascii=False)


class HandlerBancoDeDados(logging.Handler):
    """Grava cada registro em `eventos_log`. Uma falha de gravação não
    interrompe a investigação, e a conexão é refeita no registro seguinte."""

    def __init__(self) -> None:
        super().__init__()
        self._conexao = None

    def emit(self, record: logging.LogRecord) -> None:
        try:
            if self._conexao is None:
                self._conexao = banco.conectar()
                banco.criar_tabela(self._conexao, DDL_EVENTOS_LOG)
            dados = getattr(record, "dados_estruturados", {})
            linha = (*_campos_basicos(record).values(), *(dados.get(c) for c in _COLUNAS_DADOS))
            banco.executar(self._conexao, _SQL_INSERIR_EVENTO, linha)
        except Exception:
            self._descartar_conexao()
            self.handleError(record)

    def _descartar_conexao(self) -> None:
        conexao, self._conexao = self._conexao, None
        if conexao is not None:
            conexao.close()

    def close(self) -> None:
        self._descartar_conexao()
        super().close()


def configurar_logging() -> logging.Logger:
    """Anexa os handlers ao logger do agente uma única vez."""
    logger = logging.getLogger(NOME_LOGGER)
    if not any(isinstance(h, HandlerBancoDeDados) for h in logger.handlers):
        handler_stdout = logging.StreamHandler(sys.stdout)
        handler_stdout.setFormatter(FormatadorJSON())
        logger.addHandler(handler_stdout)
        logger.addHandler(HandlerBancoDeDados())
        logger.setLevel(logging.INFO)
        logger.propagate = False
    return logger


def _registrar(mensagem: str, **dados) -> None:
    logging.getLogger(NOME_LOGGER).info(mensagem, extra={"dados_estruturados": dados})


def log_no_executado(
    no: str, thread_id: str | None, batch_id: int | None, duracao_s: float
) -> None:
    _registrar(
        "no_executado",
        thread_id=thread_id,
        batch_id=batch_id,
        no=no,
        duracao_s=round(duracao_s, 4),
    )


def log_chamada_llm(
    provedor: str, modelo: str | None, duracao_s: float, sucesso: bool, erro: str | None = None
) -> None:
    _registrar(
        "chamada_llm",
        provedor=provedor,
        modelo=modelo,
        duracao_s=round(duracao_s, 4),
        sucesso=sucesso,
        erro=erro,
    )


class CallbackObservabilidadeLLM(BaseCallbackHandler):
    """Registra cada tentativa de chamada, inclusive as que acionam o fallback."""

    def __init__(self) -> None:
        self._inicios: dict[Any, tuple[float, str, str | None]] = {}

    def on_chat_model_start(self, serialized, messages, *, run_id, **kwargs) -> None:
        serialized = serialized or {}
        identificador = serialized.get("id") or [serialized.get("name", "desconhecido")]
        parametros = {**(serialized.get("kwargs") or {}), **(kwargs.get("invocation_params") or {})}
        modelo = parametros.get("model") or parametros.get("model_name")
        self._inicios[run_id] = (time.monotonic(), identificador[-1], modelo)

    def on_llm_end(self, response, *, run_id, **kwargs) -> None:
        self._encerrar(run_id, sucesso=True)

    def on_llm_error(self, error, *, run_id, **kwargs) -> None:
        self._encerrar(run_id, sucesso=False, erro=str(error))

    def _encerrar(self, run_id, sucesso: bool, erro: str | None = None) -> None:
        inicio = self._inicios.pop(run_id, None)
        if inicio is None:
            return
        momento, provedor, modelo = inicio
        log_chamada_llm(provedor, modelo, time.monotonic() - momento, sucesso, erro)
