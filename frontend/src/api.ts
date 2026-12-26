// Sem as variáveis de build, usa o backend local e nenhuma chave.
export const BASE_URL = import.meta.env.VITE_API_URL ?? "http://localhost:8000";
const API_KEY = import.meta.env.VITE_API_KEY ?? "";

export interface Lote {
  batch_id: number;
  upload_date: string;
  compliance_score: number;
  risk_prediction: string | null;
  classification: string;
  elegivel: boolean;
  parametros_fora_da_faixa: string[];
}

export interface MetricaSensor {
  parametro: string;
  media: number;
  minimo: number;
  maximo: number;
  unidade: string;
  dentro_da_faixa: boolean;
}

export interface NaoConformidade {
  batch_id: number;
  upload_date: string;
  compliance_score: number;
  classification: string;
  risk_prediction: string | null;
  sensor_metrics: Record<string, MetricaSensor>;
  parametros_fora_da_faixa: string[];
}

export interface Pergunta {
  thread_id: string;
  pergunta: string;
  nc: NaoConformidade;
  fase: string;
  indice: number;
  total: number;
  categoria?: string;
  erro?: string;
  /** Presente quando a resposta reenviada após uma falha não foi usada. */
  aviso?: string;
}

export interface StatusRevisao {
  thread_id: string;
  status: "pronto_para_revisao";
}

export interface RespostaIshikawa {
  categoria: string;
  pergunta: string;
  resposta: string;
}

export interface PorQue {
  numero: number;
  pergunta: string;
  resposta: string;
}

export interface CategoriaAnalise {
  categoria: string;
  justificativa: string;
}

export interface CategoriaDescartada {
  categoria: string;
  motivo: string;
}

export interface RelatorioLinks {
  json: string;
}

export interface Revisao {
  thread_id: string;
  respostas_ishikawa: RespostaIshikawa[];
  categoria_principal: CategoriaAnalise;
  categorias_descartadas: CategoriaDescartada[];
  cadeia_de_porques: PorQue[];
  causa_raiz: string;
  narrativa: string;
  recomendacao_tratativa: string | null;
  fontes_rag: string[];
  relatorio: RelatorioLinks;
}

async function requisitar(url: string, options: RequestInit = {}): Promise<Response> {
  const headers = { ...options.headers, ...(API_KEY ? { "X-API-Key": API_KEY } : {}) };
  const resposta = await fetch(`${BASE_URL}${url}`, { ...options, headers });
  if (!resposta.ok) {
    const corpo = await resposta.json().catch(() => null);
    const detalhe = typeof corpo?.detail === "string" ? corpo.detail : null;
    throw new Error(detalhe ?? `Erro ${resposta.status}`);
  }
  return resposta;
}

async function requisitarJson<T>(url: string, options?: RequestInit): Promise<T> {
  return (await requisitar(url, options)).json();
}

async function requisitarBlob(url: string): Promise<Blob> {
  return (await requisitar(url)).blob();
}

export function listarLotes(): Promise<Lote[]> {
  return requisitarJson("/api/lotes");
}

/** Devolve a revisão quando a investigação do lote já foi concluída. */
export function iniciarInvestigacao(batchId: number): Promise<Pergunta | StatusRevisao> {
  return requisitarJson(`/api/investigacoes/${batchId}/iniciar`, { method: "POST" });
}

export function responder(threadId: string, resposta: string): Promise<Pergunta | StatusRevisao> {
  return requisitarJson(`/api/investigacoes/${threadId}/responder`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ resposta }),
  });
}

export function buscarRevisao(threadId: string): Promise<Revisao> {
  return requisitarJson(`/api/investigacoes/${threadId}/revisao`);
}

export function ajustar(threadId: string): Promise<Pergunta> {
  return requisitarJson(`/api/investigacoes/${threadId}/ajustar`, { method: "POST" });
}

export function gerarRelatorioPdf(threadId: string): Promise<Blob> {
  return requisitarBlob(`/api/investigacoes/${threadId}/relatorio.pdf`);
}

export function baixarRelatorioJson(relatorioLink: string): Promise<Blob> {
  return requisitarBlob(relatorioLink);
}
