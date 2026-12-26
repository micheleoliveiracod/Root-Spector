"""Busca semântica na base de conhecimento, em memória ou Postgres."""

from __future__ import annotations

import hashlib
import os
from functools import lru_cache
from pathlib import Path

from langchain_core.vectorstores import InMemoryVectorStore
from langchain_text_splitters import RecursiveCharacterTextSplitter

from root_cause_agent.banco import url_postgres
from root_cause_agent.config import REPO_ROOT
from root_cause_agent.models import CandidatoRAG

BASE_CONHECIMENTO_DIR = REPO_ROOT / "data" / "base_conhecimento"

CHUNK_SIZE = 500
CHUNK_OVERLAP = 50

_COLECAO_RAG = "root_spector_base_conhecimento"
_SQL_CRIAR_TABELA_INDICE_HASH = """
CREATE TABLE IF NOT EXISTS rag_indice_hash (
    colecao TEXT PRIMARY KEY,
    hash TEXT NOT NULL
)
"""


def _obter_embeddings():
    if os.getenv("LLM_PROVIDER") == "fake":
        from langchain_core.embeddings import DeterministicFakeEmbedding

        return DeterministicFakeEmbedding(size=768)

    from langchain_google_genai import GoogleGenerativeAIEmbeddings

    return GoogleGenerativeAIEmbeddings(model="models/gemini-embedding-001")


def _hash_base_conhecimento() -> str:
    """Identifica mudanças no conteúdo da base de conhecimento."""
    hasher = hashlib.sha256()
    for caminho in sorted(BASE_CONHECIMENTO_DIR.glob("*.md")):
        hasher.update(caminho.name.encode("utf-8"))
        hasher.update(caminho.read_bytes())
    return hasher.hexdigest()


def _chunkear_base_conhecimento(caminho_dir: Path) -> tuple[list[str], list[dict]]:
    """Divide os arquivos em trechos, com o arquivo de origem em `fonte`."""
    splitter = RecursiveCharacterTextSplitter(chunk_size=CHUNK_SIZE, chunk_overlap=CHUNK_OVERLAP)
    textos: list[str] = []
    metadados: list[dict] = []
    for caminho in sorted(caminho_dir.glob("*.md")):
        for chunk in splitter.split_text(caminho.read_text(encoding="utf-8")):
            textos.append(chunk)
            metadados.append({"fonte": caminho.name})
    return textos, metadados


def _vector_store_memoria() -> InMemoryVectorStore:
    store = InMemoryVectorStore(_obter_embeddings())
    textos, metadados = _chunkear_base_conhecimento(BASE_CONHECIMENTO_DIR)
    if textos:
        store.add_texts(textos, metadatas=metadados)
    return store


def _url_para_sqlalchemy(database_url: str) -> str:
    """Seleciona o driver psycopg 3, pois o padrão do SQLAlchemy é o psycopg2."""
    if database_url.startswith("postgresql://"):
        return "postgresql+psycopg://" + database_url[len("postgresql://") :]
    return database_url


def _vector_store_postgres(database_url: str):
    """Reindexa somente quando o conteúdo da base de conhecimento muda."""
    import psycopg
    from langchain_postgres import PGVector

    hash_atual = _hash_base_conhecimento()
    with psycopg.connect(database_url, autocommit=True) as conn:
        conn.execute(_SQL_CRIAR_TABELA_INDICE_HASH)
        linha = conn.execute(
            "SELECT hash FROM rag_indice_hash WHERE colecao = %s", (_COLECAO_RAG,)
        ).fetchone()
        hash_persistido = linha[0] if linha else None
        precisa_reindexar = hash_persistido != hash_atual

        store = PGVector(
            embeddings=_obter_embeddings(),
            collection_name=_COLECAO_RAG,
            connection=_url_para_sqlalchemy(database_url),
            use_jsonb=True,
            pre_delete_collection=precisa_reindexar,
        )

        if precisa_reindexar:
            textos, metadados = _chunkear_base_conhecimento(BASE_CONHECIMENTO_DIR)
            if textos:
                store.add_texts(textos, metadatas=metadados)
            conn.execute(
                "INSERT INTO rag_indice_hash (colecao, hash) VALUES (%s, %s) "
                "ON CONFLICT (colecao) DO UPDATE SET hash = EXCLUDED.hash",
                (_COLECAO_RAG, hash_atual),
            )
    return store


@lru_cache
def _vector_store():
    url = url_postgres()
    return _vector_store_postgres(url) if url else _vector_store_memoria()


def limpar_cache() -> None:
    _vector_store.cache_clear()


def buscar_candidatos(categoria: str, resumo_nc: str, k: int = 3) -> list[CandidatoRAG]:
    query = f"Categoria: {categoria}. {resumo_nc}"
    resultados = _vector_store().similarity_search(query, k=k)
    return [
        CandidatoRAG(texto=doc.page_content, fonte=doc.metadata["fonte"]) for doc in resultados
    ]
