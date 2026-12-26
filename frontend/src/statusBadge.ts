// Mapeamento único dos valores da API para o tom visual.
const MAPA: Record<string, string> = {
  ACCEPTABLE: "badge--ok",
  LOW_RISK: "badge--ok",
  WARNING: "badge--warn",
  MEDIUM_RISK: "badge--warn",
  CRITICAL: "badge--critical",
  HIGH_RISK: "badge--critical",
};

export function badgeClass(valor: string): string {
  return MAPA[valor] ?? "badge--neutral";
}

export interface EstadoLote {
  classe: string;
  rotulo: string;
  acao: string;
}

const MAPA_ESTADO: Record<string, EstadoLote> = {
  CRITICAL: { classe: "estado--critical", rotulo: "Crítico", acao: "Investigar agora" },
  HIGH_RISK: { classe: "estado--critical", rotulo: "Crítico", acao: "Investigar agora" },
  WARNING: { classe: "estado--warn", rotulo: "Atenção", acao: "Avaliar antes de liberar" },
  MEDIUM_RISK: { classe: "estado--warn", rotulo: "Atenção", acao: "Avaliar antes de liberar" },
  ACCEPTABLE: { classe: "estado--ok", rotulo: "Aceitável", acao: "Seguir o processo" },
  LOW_RISK: { classe: "estado--ok", rotulo: "Aceitável", acao: "Seguir o processo" },
};

const SEM_PREDICAO: EstadoLote = {
  classe: "estado--neutral",
  rotulo: "Sem predição",
  acao: "Avaliar antes de liberar",
};

/** Estado exibido ao operador para um código técnico. Nulo indica predição que falhou. */
export function estadoLote(valor: string | null): EstadoLote {
  if (valor === null) return SEM_PREDICAO;
  return (
    MAPA_ESTADO[valor] ?? {
      classe: "estado--neutral",
      rotulo: "Sem classificação",
      acao: "Aguardar o sistema",
    }
  );
}
