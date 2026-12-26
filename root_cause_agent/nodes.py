"""Nós do grafo: Ishikawa, 5 Porquês, síntese e pausas para o operador."""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from langchain_core.messages import HumanMessage, RemoveMessage, SystemMessage
from langgraph.types import interrupt
from pydantic import BaseModel

from root_cause_agent.avaliacao import montar_nao_conformidade
from root_cause_agent.config import carregar_regras_setor
from root_cause_agent.erros import FalhaLLMError, LimiteTentativasExcedidoError
from root_cause_agent.llm import get_llm
from root_cause_agent.models import (
    CategoriaAnalise,
    CategoriaDescartada,
    Diagnostico,
    NaoConformidade,
    PorQue,
    RespostaIshikawa,
)
from root_cause_agent.rag import buscar_candidatos
from root_cause_agent.state import CATEGORIAS_ISHIKAWA_ORDEM, AgentState
from root_cause_agent.tools import (
    TAMANHO_MAXIMO_RESPOSTA,
    TOOLS,
    buscar_casos_semelhantes,
    consultar_recorrencia,
    validar_resposta_operador,
)

TOTAL_PORQUES = 5
MAX_TENTATIVAS_CAMADA_1 = 5
MAX_TENTATIVAS_CAMADA_2 = 2


# Esquemas de saída estruturada. Nomes e campos fazem parte do que o LLM recebe.
class _Analise(BaseModel):
    categoria_principal: CategoriaAnalise
    categorias_descartadas: list[CategoriaDescartada]


class _CausaRaiz(BaseModel):
    causa_raiz: str
    narrativa: str


class _Recomendacao(BaseModel):
    recomendacao_tratativa: str


class _Julgamento(BaseModel):
    informativa: bool


def _invocar_ou_falhar(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except Exception as exc:
        raise FalhaLLMError(str(exc)) from exc


def _mensagens(instrucao: str, contexto: str) -> list:
    return [SystemMessage(content=instrucao), HumanMessage(content=contexto)]


def _estruturar(esquema: type[BaseModel], instrucao: str, contexto: str):
    return _invocar_ou_falhar(
        get_llm().with_structured_output(esquema).invoke, _mensagens(instrucao, contexto)
    )


def _resumo_nc(nc: NaoConformidade) -> str:
    fora_da_faixa = ", ".join(nc.parametros_fora_da_faixa) or "nenhum"
    metricas = "; ".join(
        f"{p}: média {m.media:.1f}{m.unidade} (min {m.minimo:.1f}, max {m.maximo:.1f})"
        for p, m in nc.sensor_metrics.items()
    )
    return (
        f"Lote {nc.batch_id}, classificação {nc.classification.value} "
        f"(compliance_score={nc.compliance_score}, "
        f"risk_prediction={nc.risk_prediction or 'indisponível'}). "
        f"Parâmetro(s) fora da faixa: {fora_da_faixa}. Métricas: {metricas}."
    )


def _limpar_mensagens(state: AgentState) -> list:
    return [RemoveMessage(id=m.id) for m in state.get("messages", [])]


def _em_ishikawa(state: AgentState) -> bool:
    return state["categoria_principal"] is None


def _progresso_pergunta(state: AgentState) -> dict:
    if _em_ishikawa(state):
        categoria = state["categoria_atual"]
        return {
            "fase": "ishikawa",
            "categoria": categoria,
            "indice": CATEGORIAS_ISHIKAWA_ORDEM.index(categoria) + 1,
            "total": len(CATEGORIAS_ISHIKAWA_ORDEM),
        }
    return {"fase": "porques", "indice": state["numero_porque"], "total": TOTAL_PORQUES}


def preparar_contexto(state: AgentState) -> dict:
    """Carrega o lote e inicia um ciclo, preservando os ciclos anteriores."""
    return {
        "nc_input": montar_nao_conformidade(state["batch_id"]),
        "regras_setor": carregar_regras_setor(),
        "categoria_atual": CATEGORIAS_ISHIKAWA_ORDEM[0],
        "respostas_ishikawa": {},
        "categoria_principal": None,
        "categorias_descartadas": [],
        "cadeia_porques": [],
        "numero_porque": 1,
        "pergunta_atual": None,
        "tentativas_pergunta_atual": [],
        "erro_informatividade": None,
        "candidatos_rag": [],
        "recomendacao_tratativa": None,
        "diagnostico": None,
        "relatorio_json": None,
        "ciclos_anteriores": state.get("ciclos_anteriores", []),
        "messages": _limpar_mensagens(state),
    }


def _formular_pergunta(state: AgentState, instrucao: str, contexto: str) -> dict:
    """Só a primeira chamada tem ferramentas, o que limita a uma consulta por pergunta."""
    if state["messages"]:
        novas = []
        resposta = _invocar_ou_falhar(get_llm().invoke, state["messages"])
    else:
        novas = _mensagens(instrucao, contexto)
        resposta = _invocar_ou_falhar(get_llm().bind_tools(TOOLS).invoke, novas)

    atualizacao: dict = {"messages": [*novas, resposta]}
    if not getattr(resposta, "tool_calls", None):
        # .text normaliza provedores que devolvem content em blocos.
        atualizacao["pergunta_atual"] = resposta.text
    return atualizacao


def formular_pergunta_ishikawa(state: AgentState) -> dict:
    categoria = state["categoria_atual"]
    pergunta_modelo = next(
        c["pergunta_modelo"]
        for c in state["regras_setor"]["categorias_ishikawa"]
        if c["categoria"] == categoria
    )
    instrucao = (
        "Você conduz uma investigação de causa raiz de não-conformidade de "
        "bioprocesso usando o diagrama de Ishikawa (6M). Formule UMA pergunta "
        f"de contexto para a categoria '{categoria}', adaptando (sem repetir "
        f"literalmente) esta pergunta-modelo: \"{pergunta_modelo}\". A pergunta "
        "deve buscar contexto da categoria, não perguntar diretamente sobre o "
        "parâmetro fora da faixa. Use a ferramenta disponível no máximo uma "
        "vez, só se precisar de dado histórico de biosensor para contextualizar."
    )
    return _formular_pergunta(state, instrucao, _resumo_nc(state["nc_input"]))


def orquestrar_analise(state: AgentState) -> dict:
    respostas_texto = "\n".join(
        f"- {cat}: {state['respostas_ishikawa'][cat].resposta}" for cat in CATEGORIAS_ISHIKAWA_ORDEM
    )
    instrucao = (
        "Analise as 6 respostas do mapeamento Ishikawa (Método, Máquina, "
        "Material, Mão de obra, Meio ambiente, Medição) desta investigação de "
        "não-conformidade de bioprocesso. Identifique a categoria mais "
        "provável de conter a causa raiz (com justificativa) e registre as "
        "demais categorias como descartadas (com o motivo), verificando "
        "inconsistências entre as respostas."
    )
    contexto = _resumo_nc(state["nc_input"]) + "\n\nRespostas:\n" + respostas_texto
    resultado = _estruturar(_Analise, instrucao, contexto)
    return {
        "categoria_principal": resultado.categoria_principal,
        "categorias_descartadas": resultado.categorias_descartadas,
    }


def pre_busca_rag(state: AgentState) -> dict:
    """Roda em paralelo a formular_porque. Uma falha de embeddings não
    interrompe a investigação: a recomendação segue sem candidatos."""
    try:
        candidatos = buscar_candidatos(
            state["categoria_principal"].categoria, _resumo_nc(state["nc_input"])
        )
    except Exception:
        logging.getLogger(__name__).warning(
            "Busca RAG falhou (embeddings), seguindo sem candidatos.", exc_info=True
        )
        candidatos = []
    return {"candidatos_rag": candidatos}


def formular_porque(state: AgentState) -> dict:
    numero = state["numero_porque"]
    if numero == 1:
        ancora = (
            f"Categoria identificada como mais provável: {state['categoria_principal'].categoria}. "
            f"Justificativa: {state['categoria_principal'].justificativa}"
        )
    else:
        ancora = f"Resposta anterior: {state['cadeia_porques'][-1].resposta}"
    instrucao = (
        "Você conduz o método dos 5 Porquês, aprofundando a causa raiz de uma "
        f"não-conformidade de bioprocesso. Esta é a pergunta nº {numero} de 5. "
        "Formule UMA pergunta 'por quê' que aprofunde a partir da âncora "
        "abaixo. Use a ferramenta disponível no máximo uma vez, só se "
        "precisar de mais evidência de biosensor."
    )
    contexto = _resumo_nc(state["nc_input"]) + "\n" + ancora
    return _formular_pergunta(state, instrucao, contexto)


def gerar_causa_raiz(state: AgentState) -> dict:
    porques_texto = "\n".join(
        f"{p.numero}. {p.pergunta} -> {p.resposta}" for p in state["cadeia_porques"]
    )
    instrucao = (
        "Sintetize a causa raiz sistêmica desta investigação de "
        "não-conformidade de bioprocesso, a partir da categoria Ishikawa "
        "principal e da cadeia completa dos 5 Porquês. Produza uma causa raiz "
        "objetiva e uma narrativa curta explicando o raciocínio."
    )
    contexto = (
        _resumo_nc(state["nc_input"])
        + f"\nCategoria principal: {state['categoria_principal'].categoria} "
        f"({state['categoria_principal'].justificativa})\nCadeia de 5 Porquês:\n{porques_texto}"
    )
    resultado = _estruturar(_CausaRaiz, instrucao, contexto)

    diagnostico = Diagnostico(
        nc=state["nc_input"],
        respostas_ishikawa=[state["respostas_ishikawa"][c] for c in CATEGORIAS_ISHIKAWA_ORDEM],
        categoria_principal=state["categoria_principal"],
        categorias_descartadas=state["categorias_descartadas"],
        cadeia_de_porques=state["cadeia_porques"],
        causa_raiz=resultado.causa_raiz,
        narrativa=resultado.narrativa,
        ciclos_anteriores=state["ciclos_anteriores"],
        gerado_em=datetime.now(UTC),
    )
    # O link do ciclo anterior não vale para o novo diagnóstico.
    return {"diagnostico": diagnostico, "relatorio_json": None}


def _consultar_recorrencia_se_llm_decidir(state: AgentState) -> list:
    instrucao = (
        "Antes de recomendar a tratativa para esta não-conformidade de "
        "bioprocesso, avalie se vale a pena checar se um caso semelhante já "
        "ocorreu antes. Use a ferramenta disponível se achar relevante -- "
        "ela já sabe qual é o lote e a categoria, não recebe parâmetro seu."
    )
    resposta = _invocar_ou_falhar(
        get_llm().bind_tools([consultar_recorrencia]).invoke,
        _mensagens(instrucao, _resumo_nc(state["nc_input"])),
    )
    if not getattr(resposta, "tool_calls", None):
        return []
    return buscar_casos_semelhantes(state)


def recomendar_tratativa(state: AgentState) -> dict:
    candidatos = state["candidatos_rag"]
    diagnostico = state["diagnostico"]

    if candidatos:
        contexto_rag = "\n".join(f"- ({c.fonte}) {c.texto}" for c in candidatos)
    else:
        contexto_rag = "(nenhum candidato relevante encontrado na base de conhecimento)"

    casos_semelhantes = _consultar_recorrencia_se_llm_decidir(state)
    if casos_semelhantes:
        contexto_recorrencia = "\n".join(
            f"- Lote {c.batch_id} ({c.gerado_em.date()}): {c.causa_raiz}" for c in casos_semelhantes
        )
    else:
        contexto_recorrencia = "(nenhuma recorrência conhecida)"

    instrucao = (
        "Recomende a tratativa (ação corretiva + preventiva, metodologia "
        "CAPA/PDCA) para esta não-conformidade de bioprocesso, a partir da "
        "causa raiz já identificada, dos trechos de referência recuperados "
        "da base de conhecimento e de casos semelhantes anteriores (se "
        "houver) abaixo. Diga se o caso é inédito ou recorrente. Seja "
        "objetivo, cite a metodologia quando pertinente, e não invente "
        "prática que não esteja nos trechos fornecidos ou na causa raiz."
    )
    contexto = (
        f"Causa raiz: {diagnostico.causa_raiz}\nNarrativa: {diagnostico.narrativa}\n\n"
        f"Trechos de referência:\n{contexto_rag}\n\n"
        f"Casos semelhantes anteriores:\n{contexto_recorrencia}"
    )
    resultado = _estruturar(_Recomendacao, instrucao, contexto)

    fontes = sorted({c.fonte for c in candidatos})
    diagnostico_atualizado = diagnostico.model_copy(
        update={
            "recomendacao_tratativa": resultado.recomendacao_tratativa,
            "fontes_rag": fontes,
            "casos_semelhantes": casos_semelhantes,
        }
    )
    return {"diagnostico": diagnostico_atualizado}


def _erro_camada_1(resposta: str) -> str:
    if len(resposta) > TAMANHO_MAXIMO_RESPOSTA:
        return f"Resposta longa demais (máximo de {TAMANHO_MAXIMO_RESPOSTA} caracteres)."
    return "Este tipo de resposta não é aceito."


def perguntar_operador(state: AgentState) -> dict:
    """Pausa até o operador responder e repete a pergunta enquanto a
    resposta for rejeitada pela Camada 1, até o limite de tentativas."""
    payload = {
        "pergunta": state["pergunta_atual"],
        "nc": state["nc_input"].model_dump(mode="json"),
        **_progresso_pergunta(state),
    }
    erro = state.get("erro_informatividade")
    for _ in range(MAX_TENTATIVAS_CAMADA_1):
        resposta = interrupt({**payload, "erro": erro} if erro else payload)
        if validar_resposta_operador(resposta):
            return {
                "tentativas_pergunta_atual": [*state["tentativas_pergunta_atual"], resposta],
                "erro_informatividade": None,
            }
        erro = _erro_camada_1(resposta)
    raise LimiteTentativasExcedidoError(
        f"Limite de {MAX_TENTATIVAS_CAMADA_1} respostas rejeitadas atingido para esta pergunta."
    )


def _registrar_ishikawa(state: AgentState, resposta: dict) -> dict:
    categoria = state["categoria_atual"]
    proximo = CATEGORIAS_ISHIKAWA_ORDEM.index(categoria) + 1
    return {
        "respostas_ishikawa": {
            **state["respostas_ishikawa"],
            categoria: RespostaIshikawa(categoria=categoria, **resposta),
        },
        "categoria_atual": (
            CATEGORIAS_ISHIKAWA_ORDEM[proximo] if proximo < len(CATEGORIAS_ISHIKAWA_ORDEM) else None
        ),
    }


def _registrar_porque(state: AgentState, resposta: dict) -> dict:
    numero = state["numero_porque"]
    return {
        "cadeia_porques": [*state["cadeia_porques"], PorQue(numero=numero, **resposta)],
        "numero_porque": numero + 1,
    }


def avaliar_informatividade(state: AgentState) -> dict:
    """Camada 2: o LLM julga se a resposta informa a pergunta. Esgotadas as
    tentativas, a investigação avança e registra `informativa=False`."""
    pergunta = state["pergunta_atual"]
    tentativas = state["tentativas_pergunta_atual"]
    julgamento = _estruturar(
        _Julgamento,
        "Julgue se a resposta do operador realmente informa a "
        "pergunta feita -- não é sobre estar 'certa', é sobre não "
        "ser vaga, fora do assunto ou contraditória.",
        f"Pergunta: {pergunta}\nResposta: {tentativas[-1]}",
    )
    if not julgamento.informativa and len(tentativas) < MAX_TENTATIVAS_CAMADA_2:
        return {
            "erro_informatividade": (
                "Essa resposta parece pouco específica para a pergunta. "
                "Pode detalhar mais?"
            )
        }

    resposta = {
        "pergunta": pergunta,
        "resposta": tentativas[-1],
        "tentativas": list(tentativas),
        "informativa": julgamento.informativa,
    }
    registrar = _registrar_ishikawa if _em_ishikawa(state) else _registrar_porque
    return {
        **registrar(state, resposta),
        "tentativas_pergunta_atual": [],
        "pergunta_atual": None,
        "messages": _limpar_mensagens(state),
    }


def rotear_apos_ferramenta(state: AgentState) -> str:
    return "formular_pergunta_ishikawa" if _em_ishikawa(state) else "formular_porque"


def rotear_apos_avaliar(state: AgentState) -> str:
    if state["pergunta_atual"] is not None:
        return "perguntar_operador"
    if _em_ishikawa(state):
        return "formular_pergunta_ishikawa" if state["categoria_atual"] else "orquestrar_analise"
    return "formular_porque" if state["numero_porque"] <= TOTAL_PORQUES else "gerar_causa_raiz"
