"""API FastAPI que expõe o agente ao frontend. Contrato em docs/openapi.yaml."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from backend.guardrails import exigir_api_key, limitar_taxa, origens_cors
from root_cause_agent.avaliacao import resumir_lotes
from root_cause_agent.erros import (
    EtapaInvalidaError,
    FalhaLLMError,
    InvestigacaoOcupadaError,
    LimiteTentativasExcedidoError,
    LoteNaoElegivelError,
    LoteNaoEncontradoError,
    LoteSemLeiturasError,
)
from root_cause_agent.graph import build_graph
from root_cause_agent.investigacao import Investigacao
from root_cause_agent.reports import buscar_relatorio, gerar_pdf
from root_cause_agent.resumo_diario import montar_resumo_diario

MENSAGEM_LLM_INDISPONIVEL = "Serviço de IA indisponível, recarregue a página."
MENSAGEM_LIMITE_TENTATIVAS = (
    "Limite de respostas rejeitadas atingido para esta pergunta, "
    "investigação encerrada."
)

# Status HTTP e mensagem fixa de cada erro. Sem mensagem, usa a do próprio erro.
_RESPOSTAS_DE_ERRO: dict[type[Exception], tuple[int, str | None]] = {
    FalhaLLMError: (503, MENSAGEM_LLM_INDISPONIVEL),
    LimiteTentativasExcedidoError: (429, MENSAGEM_LIMITE_TENTATIVAS),
    LoteNaoEncontradoError: (404, None),
    LoteNaoElegivelError: (422, None),
    LoteSemLeiturasError: (422, None),
    InvestigacaoOcupadaError: (409, None),
    EtapaInvalidaError: (400, None),
}

app = FastAPI(
    title="Root-Spector API",
    version="0.1.0",
    description=(
        "API local que expõe o agente LangGraph do Root-Spector "
        "(investigação de causa raiz de NC via Ishikawa + 5 Porquês). "
        "Contrato completo em `specs/design.md` § Interface; diagrama do "
        "fluxo em `docs/diagrama-fluxo.md`."
    ),
    dependencies=[Depends(limitar_taxa)],
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=origens_cors(),
    allow_methods=["*"],
    allow_headers=["*"],
)


def _responder_erro(request: Request, erro: Exception) -> JSONResponse:
    status, mensagem = _RESPOSTAS_DE_ERRO[type(erro)]
    return JSONResponse({"detail": mensagem or str(erro)}, status_code=status)


for tipo_erro in _RESPOSTAS_DE_ERRO:
    app.add_exception_handler(tipo_erro, _responder_erro)

grafo = build_graph()


class RespostaOperador(BaseModel):
    resposta: str


@app.get(
    "/api/lotes",
    tags=["lotes"],
    summary="Listar lotes classificados pelo BiotecPredict",
    description=(
        "Lê `batches` (status COMPLETED, compliance_score não nulo) e "
        "devolve cada lote com `classification` recalculada, `elegivel` "
        "(`classification` WARNING/CRITICAL ou `risk_prediction` "
        "diferente de LOW_RISK) e `parametros_fora_da_faixa` (calculado "
        "a partir de `sensor_readings` só para os elegíveis; vazio nos "
        "demais)."
    ),
    dependencies=[Depends(exigir_api_key)],
)
def listar_lotes():
    return resumir_lotes()


@app.post(
    "/api/investigacoes/{batch_id}/iniciar",
    tags=["investigacoes"],
    summary="Iniciar (ou retomar) a investigação de um lote",
    description=(
        "Cria/retoma o `thread_id` (= `batch_id`) e roda o grafo até o "
        "primeiro `interrupt()`. Resposta: `{thread_id, fase: 'ishikawa', "
        "categoria, pergunta, nc: {...}}`. Devolve 503 "
        f"('{MENSAGEM_LLM_INDISPONIVEL}') se todos os provedores de LLM "
        "configurados falharem, 404 se o lote não existir ou não estiver "
        "concluído, 422 se ele não for elegível ou não tiver leituras e 409 "
        "se o lote ainda estiver sendo processado. Uma investigação em "
        "andamento é retomada na pergunta pendente; uma concluída devolve "
        "`{thread_id, status: 'pronto_para_revisao'}`."
    ),
    dependencies=[Depends(exigir_api_key)],
)
def iniciar_investigacao(batch_id: int):
    return Investigacao(grafo, str(batch_id)).iniciar()


@app.post(
    "/api/investigacoes/{thread_id}/responder",
    tags=["investigacoes"],
    summary="Enviar a resposta do operador à pergunta atual",
    description=(
        "`Command(resume=resposta)`, retoma o grafo a partir do "
        "`interrupt()` pausado. Se ainda houver perguntas, devolve a "
        "próxima (`{thread_id, fase, categoria|numero, pergunta, ...}`); "
        "ao concluir o 5º porquê, já grava o relatório na tabela "
        "`relatorios` e devolve `{thread_id, status: "
        "'pronto_para_revisao'}`. Devolve "
        f"503 ('{MENSAGEM_LLM_INDISPONIVEL}') se todos os provedores de "
        f"LLM configurados falharem, ou 429 ('{MENSAGEM_LIMITE_TENTATIVAS}') "
        "se o limite de respostas rejeitadas pela Camada 1 de validação for "
        "excedido (guardrail, ver root_cause_agent/nodes.py::MAX_TENTATIVAS_CAMADA_1). "
        "Devolve 400 se a investigação não tiver sido iniciada e 409 se o "
        "lote ainda estiver sendo processado. Após um 503, o reenvio "
        "substitui a resposta ainda não avaliada; se ela já estava "
        "registrada, é mantida e a resposta traz o campo `aviso`."
    ),
    dependencies=[Depends(exigir_api_key)],
)
def responder(thread_id: str, corpo: RespostaOperador):
    return Investigacao(grafo, thread_id).responder(corpo.resposta)


@app.get(
    "/api/investigacoes/{thread_id}/revisao",
    tags=["investigacoes"],
    summary="Consultar o diagnóstico concluído para revisão",
    description=(
        "Devolve a cadeia Ishikawa + 5 Porquês, `categoria_principal`, "
        "`categorias_descartadas`, `causa_raiz`, `narrativa`, "
        "`recomendacao_tratativa` + `fontes_rag` (Fase 2, RAG) e o link do "
        "`relatorio.json` já gerado. O PDF não tem link aqui, é gerado sob "
        "demanda em `GET /api/investigacoes/{thread_id}/relatorio.pdf`. "
        "Devolve 400 se o ciclo ainda não chegou à revisão (5º porquê "
        "ainda não respondido)."
    ),
    dependencies=[Depends(exigir_api_key)],
)
def revisao(thread_id: str):
    investigacao = Investigacao(grafo, thread_id)
    campos = {
        "respostas_ishikawa",
        "categoria_principal",
        "categorias_descartadas",
        "cadeia_de_porques",
        "causa_raiz",
        "narrativa",
        "recomendacao_tratativa",
        "fontes_rag",
    }
    return {
        "thread_id": thread_id,
        **investigacao.diagnostico().model_dump(include=campos),
        "relatorio": {"json": investigacao.link_relatorio()},
    }


@app.get(
    "/api/investigacoes/{thread_id}/relatorio.pdf",
    tags=["investigacoes"],
    summary="Gerar o PDF do relatório sob demanda",
    description=(
        "Lê o `Diagnostico` já concluído direto do checkpoint da "
        "investigação e gera o PDF na hora, em memória, sem nunca salvar "
        "em disco (diferente do relatório, que é gravado na tabela "
        "`relatorios` automaticamente ao fim da investigação). Devolve 400 se o ciclo "
        "ainda não chegou à revisão."
    ),
)
def relatorio_pdf(thread_id: str):
    diagnostico = Investigacao(grafo, thread_id).diagnostico()
    nome_arquivo = f"{diagnostico.nc.batch_id}_relatorio.pdf"
    return Response(
        content=gerar_pdf(diagnostico),
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{nome_arquivo}"'},
    )


@app.post(
    "/api/investigacoes/{thread_id}/ajustar",
    tags=["investigacoes"],
    summary="Pedir ajuste, arquivar o ciclo atual e reabrir um novo",
    description=(
        "Move o diagnóstico atual para `ciclos_anteriores` (auditoria, "
        "nunca sobrescrito) e reinicia o grafo para o mesmo `batch_id`, "
        "devolvendo a 1ª pergunta do novo ciclo Ishikawa (mesmo formato de "
        "`iniciar`). Devolve 400 se não houver diagnóstico em revisão e 409 "
        "se o lote ainda estiver sendo processado."
    ),
    dependencies=[Depends(exigir_api_key)],
)
def ajustar(thread_id: str):
    return Investigacao(grafo, thread_id).ajustar()


@app.get(
    "/api/relatorios/resumo-diario",
    tags=["relatorios"],
    summary="Resumo diário de investigações concluídas",
    description=(
        "Varre os relatórios do dia pedido (padrão: ontem, já que o "
        "workflow n8n roda 1x por dia pedindo o dia anterior) e devolve um "
        "resumo por investigação (classificação, causa raiz, recorrência, "
        "recomendação de tratativa, link do PDF sob demanda) mais métricas "
        "de eficiência operacional agregadas do log estruturado do dia "
        "(Fase 2, low-code, ver specs/fase02/design.md § Low-code). "
        "total_investigacoes=0 sinaliza um dia sem investigações; o "
        "workflow n8n não envia e-mail nesse caso."
    ),
    dependencies=[Depends(exigir_api_key)],
)
def resumo_diario(request: Request, data: str | None = None):
    try:
        dia = date.fromisoformat(data) if data else _ontem()
    except ValueError as exc:
        raise HTTPException(422, "Parâmetro 'data' inválido, use o formato AAAA-MM-DD.") from exc
    return montar_resumo_diario(dia, base_url=str(request.base_url).rstrip("/"))


def _ontem() -> date:
    """Dia anterior em UTC, o mesmo fuso dos registros."""
    return datetime.now(UTC).date() - timedelta(days=1)


@app.get(
    "/api/relatorios/{relatorio_id}",
    tags=["relatorios"],
    summary="Consultar o relatório JSON gravado no banco",
    description=(
        "Devolve o `Diagnostico` completo gravado na tabela `relatorios` "
        "(reports.py::salvar_relatorio), pelo id devolvido em "
        "`relatorio.json` (rota de revisão). Devolve 404 se o id não existir."
    ),
    dependencies=[Depends(exigir_api_key)],
)
def obter_relatorio(relatorio_id: int):
    diagnostico = buscar_relatorio(relatorio_id)
    if diagnostico is None:
        raise HTTPException(404, "Relatório não encontrado.")
    return diagnostico.model_dump()
