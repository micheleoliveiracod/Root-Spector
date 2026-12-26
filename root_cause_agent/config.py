"""Caminhos dos bancos e regras do setor."""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

import yaml
from dotenv import load_dotenv

load_dotenv()

REPO_ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = REPO_ROOT / "config" / "regras_bioprocesso.yaml"


def _caminho(variavel: str, arquivo_padrao: str) -> Path:
    """Variável ausente ou em branco usa o arquivo padrão de `data/`."""
    return Path(os.getenv(variavel) or REPO_ROOT / "data" / arquivo_padrao)


DB_PATH = _caminho("BIOTECPREDICT_DB_PATH", "biotecpredict.db")
CHECKPOINT_DB_PATH = _caminho("CHECKPOINT_DB_PATH", "checkpoints.db")
OBSERVABILIDADE_DB_PATH = _caminho("OBSERVABILIDADE_DB_PATH", "observabilidade.db")


@lru_cache
def carregar_regras_setor() -> dict:
    """Limites de classificação, faixas dos sensores e categorias do Ishikawa."""
    return yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8"))
