"""Avaliação determinística dos lotes conforme as regras do setor."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from root_cause_agent import lotes
from root_cause_agent.config import carregar_regras_setor
from root_cause_agent.erros import LoteNaoElegivelError, LoteSemLeiturasError
from root_cause_agent.models import (
    Classification,
    MetricaSensor,
    NaoConformidade,
    RiskPrediction,
)


def classificar(score: float) -> Classification:
    limites = carregar_regras_setor()["classification_thresholds"]
    if score >= limites["acceptable_min"]:
        return Classification.ACCEPTABLE
    if score >= limites["warning_min"]:
        return Classification.WARNING
    return Classification.CRITICAL


def calcular_sensor_metrics(leituras: Sequence[Mapping]) -> dict[str, MetricaSensor]:
    """Média, mínimo e máximo por parâmetro. Um extremo fora da faixa
    aceitável basta para o parâmetro ser considerado fora. Leituras nulas
    são ignoradas; um parâmetro sem nenhuma leitura fica sem métrica."""
    faixas = carregar_regras_setor()["parametros_biosensor"]
    metricas = {}
    for parametro in lotes.PARAMETROS_BIOSENSOR:
        valores = [leitura[parametro] for leitura in leituras if leitura[parametro] is not None]
        if not valores:
            continue
        faixa = faixas[parametro]
        minimo, maximo = min(valores), max(valores)
        metricas[parametro] = MetricaSensor(
            parametro=parametro,
            media=sum(valores) / len(valores),
            minimo=minimo,
            maximo=maximo,
            unidade=faixa["unidade"],
            dentro_da_faixa=faixa["aceitavel_min"] <= minimo and maximo <= faixa["aceitavel_max"],
        )
    return metricas


def parametros_fora_da_faixa(metricas: Mapping[str, MetricaSensor]) -> list[str]:
    return [nome for nome, metrica in metricas.items() if not metrica.dentro_da_faixa]


def montar_nao_conformidade(batch_id: int) -> NaoConformidade:
    lote = lotes.buscar_lote(batch_id)
    metricas = calcular_sensor_metrics(lotes.buscar_leituras(batch_id))
    if not metricas:
        raise LoteSemLeiturasError(f"Lote {batch_id} sem leituras de biosensor.")
    return NaoConformidade(
        batch_id=lote["id"],
        upload_date=lote["upload_date"],
        compliance_score=lote["compliance_score"],
        classification=classificar(lote["compliance_score"]),
        risk_prediction=lote["risk_prediction"],
        sensor_metrics=metricas,
        parametros_fora_da_faixa=parametros_fora_da_faixa(metricas),
    )


def _elegivel(lote: Mapping) -> bool:
    """Score e risco são independentes: basta um deles indicar problema."""
    return (
        classificar(lote["compliance_score"]) != Classification.ACCEPTABLE
        or lote["risk_prediction"] != RiskPrediction.LOW_RISK
    )


def exigir_elegibilidade(batch_id: int) -> None:
    if not _elegivel(lotes.buscar_lote(batch_id)):
        raise LoteNaoElegivelError(f"Lote {batch_id} não é elegível para investigação.")


def _resumir_lote(lote: Mapping) -> dict:
    elegivel = _elegivel(lote)
    metricas = calcular_sensor_metrics(lotes.buscar_leituras(lote["id"])) if elegivel else {}
    return {
        "batch_id": lote["id"],
        "upload_date": lote["upload_date"],
        "compliance_score": lote["compliance_score"],
        "risk_prediction": lote["risk_prediction"],
        "classification": classificar(lote["compliance_score"]).value,
        "elegivel": elegivel,
        "parametros_fora_da_faixa": parametros_fora_da_faixa(metricas),
    }


def resumir_lotes() -> list[dict]:
    """Lotes concluídos com classificação e elegibilidade para investigação."""
    return [_resumir_lote(lote) for lote in lotes.listar_lotes()]
