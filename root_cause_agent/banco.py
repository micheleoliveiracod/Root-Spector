"""Banco próprio do agente: SQLite local ou Postgres, conforme DATABASE_URL."""

from __future__ import annotations

import os
import sqlite3
from contextlib import closing

from root_cause_agent import config


def url_postgres() -> str | None:
    return os.getenv("DATABASE_URL") or None


def conectar():
    """Abre uma conexão em autocommit, com linhas acessíveis por nome."""
    url = url_postgres()
    if url:
        import psycopg
        from psycopg.rows import dict_row

        return psycopg.connect(url, autocommit=True, row_factory=dict_row)

    caminho = config.OBSERVABILIDADE_DB_PATH
    caminho.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(caminho), check_same_thread=False, isolation_level=None)
    conn.row_factory = sqlite3.Row
    return conn


def executar(conn, sql: str, params: tuple = ()):
    """Executa SQL escrito com marcadores `?` em qualquer um dos bancos."""
    return conn.execute(sql.replace("?", "%s") if url_postgres() else sql, params)


def criar_tabela(conn, ddl: str) -> None:
    """Cria a tabela, trocando `{id}` pela chave autoincremental do banco."""
    chave = "SERIAL PRIMARY KEY" if url_postgres() else "INTEGER PRIMARY KEY AUTOINCREMENT"
    conn.execute(ddl.format(id=chave))


def _tabela_ausente(erro: Exception) -> bool:
    return type(erro).__name__ == "UndefinedTable" or "no such table" in str(erro)


def consultar(sql: str, params: tuple = ()) -> list:
    """Retorna as linhas, ou lista vazia se a tabela ainda não existir."""
    with closing(conectar()) as conn:
        try:
            return executar(conn, sql, params).fetchall()
        except Exception as erro:
            if _tabela_ausente(erro):
                return []
            raise
