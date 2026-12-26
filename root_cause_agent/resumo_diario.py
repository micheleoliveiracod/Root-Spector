"""Resumo diário das investigações, consumido pelo workflow n8n."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from datetime import date

from root_cause_agent import banco
from root_cause_agent.models import Diagnostico
from root_cause_agent.reports import listar_relatorios


def _media(valores: Sequence[float]) -> float:
    return round(sum(valores) / len(valores), 3) if valores else 0.0


def _eventos_do_dia(dia: date, mensagem: str) -> list:
    return banco.consultar(
        "SELECT * FROM eventos_log WHERE mensagem = ? AND timestamp LIKE ?",
        (mensagem, f"{dia.isoformat()}%"),
    )


def _resumo_recorrencia(diagnostico: Diagnostico) -> str:
    total = len(diagnostico.casos_semelhantes)
    if total == 0:
        return "Primeiro caso registrado com esse padrão."
    return f"{total} caso(s) semelhante(s) encontrado(s) anteriormente."


def _respostas_com_2_tentativas(diagnostico: Diagnostico) -> int:
    respostas = [*diagnostico.respostas_ishikawa, *diagnostico.cadeia_de_porques]
    return sum(len(r.tentativas) == 2 for r in respostas)


def _desempenho_por_provedor(chamadas: list) -> dict[str, dict]:
    por_provedor = defaultdict(list)
    for chamada in chamadas:
        por_provedor[chamada["provedor"]].append(chamada)
    return {
        provedor: {
            "chamadas": len(itens),
            "sucessos": sum(bool(c["sucesso"]) for c in itens),
            "falhas": sum(not c["sucesso"] for c in itens),
            "duracao_media_s": _media([c["duracao_s"] for c in itens]),
        }
        for provedor, itens in por_provedor.items()
    }


def _eficiencia_operacional(dia: date, diagnosticos: list[Diagnostico]) -> dict:
    """Tempos de processamento, sem a espera pelo operador, e uso do LLM."""
    duracoes_por_no = defaultdict(list)
    duracao_por_thread = defaultdict(float)
    for evento in _eventos_do_dia(dia, "no_executado"):
        duracoes_por_no[evento["no"]].append(evento["duracao_s"])
        duracao_por_thread[evento["thread_id"]] += evento["duracao_s"]

    desempenho = _desempenho_por_provedor(_eventos_do_dia(dia, "chamada_llm"))
    return {
        "tempo_medio_investigacao_s": _media(list(duracao_por_thread.values())),
        "tempo_medio_por_no": {no: _media(d) for no, d in duracoes_por_no.items()},
        "fallback_llm_acionado": sum(d["falhas"] for d in desempenho.values()),
        "respostas_com_2_tentativas": sum(map(_respostas_com_2_tentativas, diagnosticos)),
        "desempenho_llm_por_provedor": desempenho,
    }


def _resumir(diagnostico: Diagnostico, base_url: str) -> dict:
    nc = diagnostico.nc
    return {
        "batch_id": nc.batch_id,
        "classification": nc.classification,
        "risk_prediction": nc.risk_prediction,
        "categoria_principal": diagnostico.categoria_principal.categoria,
        "causa_raiz": diagnostico.causa_raiz,
        "recorrencia": _resumo_recorrencia(diagnostico),
        "recomendacao_tratativa": diagnostico.recomendacao_tratativa,
        "link_relatorio_pdf": f"{base_url}/api/investigacoes/{nc.batch_id}/relatorio.pdf",
    }


def montar_resumo_diario(dia: date, base_url: str) -> dict:
    diagnosticos = [d for d in listar_relatorios() if d.gerado_em.date() == dia]
    # Após um ajuste, vale o último ciclo do lote, o mesmo que o link do PDF abre.
    ultimo_por_lote = {d.nc.batch_id: d for d in diagnosticos}
    return {
        "data": dia.isoformat(),
        "total_investigacoes": len(ultimo_por_lote),
        "investigacoes": [_resumir(d, base_url) for d in ultimo_por_lote.values()],
        "eficiencia_operacional": _eficiencia_operacional(dia, diagnosticos),
    }
