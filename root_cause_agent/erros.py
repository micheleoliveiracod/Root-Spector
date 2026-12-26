"""Exceções de domínio do agente. A API as traduz em respostas HTTP."""


class FalhaLLMError(Exception):
    """Todos os provedores de LLM configurados falharam."""


class LimiteTentativasExcedidoError(Exception):
    """Respostas rejeitadas em excesso para uma única pergunta."""


class LoteNaoEncontradoError(Exception):
    """Lote inexistente, não concluído ou sem score."""


class LoteNaoElegivelError(Exception):
    """Lote aceitável e de baixo risco, sem não conformidade a investigar."""


class LoteSemLeiturasError(Exception):
    """Lote sem leituras de biosensor para investigar."""


class InvestigacaoOcupadaError(Exception):
    """Outra requisição do mesmo lote ainda está em processamento."""


class EtapaInvalidaError(Exception):
    """Operação incompatível com a etapa atual da investigação."""
