"""Schemas Pydantic do agente."""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, Field

__all__ = [
    "Classification",
    "RiskPrediction",
    "MetricaSensor",
    "NaoConformidade",
    "RespostaIshikawa",
    "PorQue",
    "CategoriaAnalise",
    "CategoriaDescartada",
    "CicloAnterior",
    "CandidatoRAG",
    "CasoSemelhante",
    "Diagnostico",
]


class Classification(StrEnum):
    """Classificação derivada do compliance_score."""

    ACCEPTABLE = "ACCEPTABLE"
    WARNING = "WARNING"
    CRITICAL = "CRITICAL"


class RiskPrediction(StrEnum):
    """Risco previsto pelo BiotecPredict, independente do score."""

    LOW_RISK = "LOW_RISK"
    MEDIUM_RISK = "MEDIUM_RISK"
    HIGH_RISK = "HIGH_RISK"


class MetricaSensor(BaseModel):
    """Estatísticas de um parâmetro de biosensor no lote."""

    parametro: str
    media: float
    minimo: float
    maximo: float
    unidade: str
    dentro_da_faixa: bool


class NaoConformidade(BaseModel):
    """Entrada do agente. O risco é nulo quando a predição falhou no upload."""

    batch_id: int
    upload_date: datetime
    compliance_score: float
    classification: Classification
    risk_prediction: RiskPrediction | None
    sensor_metrics: dict[str, MetricaSensor]
    parametros_fora_da_faixa: list[str]


class RespostaIshikawa(BaseModel):
    """Resposta de uma categoria. `resposta` é a última de `tentativas`;
    `informativa` só é falso quando todas foram julgadas não informativas."""

    categoria: str
    pergunta: str
    resposta: str
    tentativas: list[str] = Field(default_factory=list)
    informativa: bool = True
    evidencia: str | None = None


class PorQue(BaseModel):
    """Uma iteração dos 5 Porquês, com as mesmas regras de RespostaIshikawa."""

    numero: int = Field(ge=1, le=5)
    pergunta: str
    resposta: str
    tentativas: list[str] = Field(default_factory=list)
    informativa: bool = True
    evidencia: str | None = None


class CategoriaAnalise(BaseModel):
    """Saída de orquestrar_analise: a categoria identificada como mais
    provável, com a justificativa do LLM."""

    categoria: str
    justificativa: str


class CategoriaDescartada(BaseModel):
    categoria: str
    motivo: str


class CicloAnterior(BaseModel):
    """Ciclo arquivado para auditoria quando o operador pede ajuste."""

    numero_ciclo: int
    respostas_ishikawa: list[RespostaIshikawa]
    categoria_principal: CategoriaAnalise
    categorias_descartadas: list[CategoriaDescartada]
    cadeia_de_porques: list[PorQue]
    causa_raiz: str
    encerrado_em: datetime


class CandidatoRAG(BaseModel):
    """Trecho recuperado da base de conhecimento e seu arquivo de origem."""

    texto: str
    fonte: str


class CasoSemelhante(BaseModel):
    """Investigação anterior com a mesma categoria e parâmetro em comum."""

    batch_id: int
    categoria_principal: str
    causa_raiz: str
    gerado_em: datetime


class Diagnostico(BaseModel):
    """Resultado final da investigação."""

    nc: NaoConformidade
    respostas_ishikawa: list[RespostaIshikawa]
    categoria_principal: CategoriaAnalise
    categorias_descartadas: list[CategoriaDescartada]
    cadeia_de_porques: list[PorQue]
    causa_raiz: str
    narrativa: str
    ciclos_anteriores: list[CicloAnterior] = Field(default_factory=list)
    recomendacao_tratativa: str | None = None
    fontes_rag: list[str] = Field(default_factory=list)
    casos_semelhantes: list[CasoSemelhante] = Field(default_factory=list)
    gerado_em: datetime
