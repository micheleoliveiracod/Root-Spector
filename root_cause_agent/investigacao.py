"""Ciclo de vida de uma investigação sobre o grafo, sem dependência da API."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from threading import Lock

from langgraph.types import Command

from root_cause_agent.avaliacao import exigir_elegibilidade
from root_cause_agent.erros import (
    EtapaInvalidaError,
    InvestigacaoOcupadaError,
    LimiteTentativasExcedidoError,
)
from root_cause_agent.models import CicloAnterior, Diagnostico
from root_cause_agent.nodes import rotear_apos_ferramenta
from root_cause_agent.reports import salvar_relatorio

STATUS_REVISAO = "pronto_para_revisao"
AVISO_RESPOSTA_MANTIDA = (
    "Sua resposta anterior já estava registrada e foi mantida. "
    "Para corrigi-la, peça ajuste na revisão."
)

# Controle por processo: com várias réplicas, seria preciso um compartilhado.
_trava = Lock()
_em_execucao: set[str] = set()


@contextmanager
def _execucao_exclusiva(thread_id: str) -> Iterator[None]:
    """Impede que duas requisições avancem o mesmo lote ao mesmo tempo."""
    with _trava:
        if thread_id in _em_execucao:
            raise InvestigacaoOcupadaError(
                "Este lote ainda está sendo processado. Aguarde alguns instantes e tente de novo."
            )
        _em_execucao.add(thread_id)
    try:
        yield
    finally:
        with _trava:
            _em_execucao.discard(thread_id)


class Investigacao:
    """Investigação de um lote. O `thread_id` é o próprio `batch_id`."""

    def __init__(self, grafo, thread_id: str) -> None:
        self._grafo = grafo
        self._thread_id = thread_id
        self._config = {"configurable": {"thread_id": thread_id}}

    def iniciar(self) -> dict:
        """Retoma a investigação em andamento, reabre a revisão de uma
        concluída ou começa uma nova. Só `ajustar` abre outro ciclo."""
        with _execucao_exclusiva(self._thread_id):
            estado = self._estado()
            if self._encerrada_por_limite(estado):
                return self._comecar()
            if self._interrupcoes(estado):
                return self._pergunta(self._interrupcoes(estado)[0])
            if self._interrompida_por_falha(estado):
                return self._avancar(None)
            if estado.values.get("diagnostico"):
                return self._concluir()
            return self._comecar()

    def responder(self, resposta: str) -> dict:
        with _execucao_exclusiva(self._thread_id):
            estado = self._estado()
            if self._interrupcoes(estado):
                return self._avancar(Command(resume=resposta))
            if "avaliar_informatividade" in estado.next:
                return self._substituir_resposta(estado, resposta)
            if self._interrompida_por_falha(estado):
                return {**self._avancar(None), "aviso": AVISO_RESPOSTA_MANTIDA}
            if estado.values.get("diagnostico") is None:
                raise EtapaInvalidaError("Investigação ainda não iniciada.")
            return self._concluir()

    def ajustar(self) -> dict:
        """Arquiva o ciclo concluído e abre um novo."""
        with _execucao_exclusiva(self._thread_id):
            return self._abrir_novo_ciclo()

    def _abrir_novo_ciclo(self) -> dict:
        diagnostico = self.diagnostico("Nenhum diagnóstico em revisão para ajustar.")
        ciclo = CicloAnterior(
            numero_ciclo=len(diagnostico.ciclos_anteriores) + 1,
            encerrado_em=datetime.now(UTC),
            **{
                campo: getattr(diagnostico, campo)
                for campo in (
                    "respostas_ishikawa",
                    "categoria_principal",
                    "categorias_descartadas",
                    "cadeia_de_porques",
                    "causa_raiz",
                )
            },
        )
        return self._comecar(ciclos_anteriores=[*diagnostico.ciclos_anteriores, ciclo])

    def diagnostico(
        self, mensagem_ausente: str = "Investigação ainda não chegou à revisão."
    ) -> Diagnostico:
        estado = self._estado()
        diagnostico = estado.values.get("diagnostico")
        if diagnostico is None or self._interrompida_por_falha(estado):
            raise EtapaInvalidaError(mensagem_ausente)
        return diagnostico

    def link_relatorio(self) -> str:
        """Link do relatório gravado, criando o registro se ainda não existir."""
        link = self._estado().values.get("relatorio_json")
        if link is None:
            link = f"/api/relatorios/{salvar_relatorio(self.diagnostico())}"
            self._grafo.update_state(self._config, {"relatorio_json": link})
        return link

    def _comecar(self, **entrada) -> dict:
        batch_id = int(self._thread_id)
        exigir_elegibilidade(batch_id)
        return self._avancar({"batch_id": batch_id, **entrada})

    def _substituir_resposta(self, estado, resposta: str) -> dict:
        """Volta à pergunta cuja avaliação falhou, para que o novo texto
        passe pelas duas camadas de validação."""
        self._grafo.update_state(
            self._config,
            {"tentativas_pergunta_atual": estado.values["tentativas_pergunta_atual"][:-1]},
            as_node=rotear_apos_ferramenta(estado.values),
        )
        self._grafo.invoke(None, config=self._config)
        return self._avancar(Command(resume=resposta))

    def _avancar(self, entrada) -> dict:
        resultado = self._grafo.invoke(entrada, config=self._config)
        if "__interrupt__" in resultado:
            return self._pergunta(resultado["__interrupt__"][0])
        return self._concluir()

    def _concluir(self) -> dict:
        self.link_relatorio()
        return {"thread_id": self._thread_id, "status": STATUS_REVISAO}

    def _pergunta(self, interrupcao) -> dict:
        return {"thread_id": self._thread_id, **interrupcao.value}

    def _estado(self):
        return self._grafo.get_state(self._config)

    @staticmethod
    def _interrupcoes(estado) -> list:
        return [i for tarefa in estado.tasks for i in tarefa.interrupts]

    @staticmethod
    def _interrompida_por_falha(estado) -> bool:
        return bool(estado.next) or any(tarefa.error for tarefa in estado.tasks)

    @staticmethod
    def _encerrada_por_limite(estado) -> bool:
        nome = LimiteTentativasExcedidoError.__name__
        return any(nome in str(tarefa.error) for tarefa in estado.tasks if tarefa.error)
