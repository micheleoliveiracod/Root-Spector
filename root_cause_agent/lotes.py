"""Leitura do banco do BiotecPredict, aberto somente para consulta."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime

from root_cause_agent import config
from root_cause_agent.erros import LoteNaoEncontradoError

PARAMETROS_BIOSENSOR = ("temperature", "ph", "dissolved_oxygen", "pressure", "agitator_speed")
TIMEOUT_SEGUNDOS = 5.0

_SQL_LOTES = (
    "SELECT id, upload_date, compliance_score, risk_prediction FROM batches "
    "WHERE status = 'COMPLETED' AND compliance_score IS NOT NULL"
)
_SQL_LEITURAS = (
    f"SELECT {', '.join(PARAMETROS_BIOSENSOR)}, recorded_at "
    "FROM sensor_readings WHERE batch_id = ?"
)


@contextmanager
def _conexao(timeout: float) -> Iterator[sqlite3.Connection]:
    uri = f"{config.DB_PATH.resolve().as_uri()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=timeout)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
    finally:
        conn.close()


def _consultar(sql: str, params: tuple = (), timeout: float = TIMEOUT_SEGUNDOS) -> list:
    with _conexao(timeout) as conn:
        return conn.execute(sql, params).fetchall()


def listar_lotes() -> list[sqlite3.Row]:
    return _consultar(f"{_SQL_LOTES} ORDER BY id")


def buscar_lote(batch_id: int) -> sqlite3.Row:
    lotes = _consultar(f"{_SQL_LOTES} AND id = ?", (batch_id,))
    if not lotes:
        raise LoteNaoEncontradoError(f"Lote {batch_id} não encontrado ou não concluído.")
    return lotes[0]


def buscar_leituras(batch_id: int) -> list[sqlite3.Row]:
    return _consultar(_SQL_LEITURAS, (batch_id,))


def buscar_leituras_na_janela(batch_id: int, inicio: datetime, fim: datetime) -> list[sqlite3.Row]:
    """Leituras entre duas datas UTC. datetime() iguala os formatos gravados."""
    formato = "%Y-%m-%d %H:%M:%S"
    return _consultar(
        f"{_SQL_LEITURAS} AND datetime(recorded_at) BETWEEN ? AND ? "
        "ORDER BY datetime(recorded_at), id",
        (batch_id, inicio.strftime(formato), fim.strftime(formato)),
    )
