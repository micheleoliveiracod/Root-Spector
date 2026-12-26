import { useState } from "react";
import { baixarRelatorioJson, gerarRelatorioPdf, type Revisao } from "../api";

interface Props {
  revisao: Revisao;
  onAjustar: () => void;
  onReiniciar: () => void;
  processando: boolean;
}

function salvarArquivo(blob: Blob, nome: string) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = nome;
  link.click();
  URL.revokeObjectURL(url);
}

function useDownload(buscar: () => Promise<Blob>, nome: string) {
  const [baixando, setBaixando] = useState(false);
  const [erro, setErro] = useState<string | null>(null);

  async function baixar() {
    setBaixando(true);
    setErro(null);
    try {
      salvarArquivo(await buscar(), nome);
    } catch (e) {
      setErro(e instanceof Error ? e.message : "Falha ao baixar o relatório.");
    } finally {
      setBaixando(false);
    }
  }

  return { baixando, erro, baixar };
}

export function RevisaoRespostas({ revisao, onAjustar, onReiniciar, processando }: Props) {
  const nome = `${revisao.thread_id}_relatorio`;
  const pdf = useDownload(() => gerarRelatorioPdf(revisao.thread_id), `${nome}.pdf`);
  const json = useDownload(() => baixarRelatorioJson(revisao.relatorio.json), `${nome}.json`);

  return (
    <div className="card section">
      <h2>Revisão da investigação</h2>

      <div className="callout">
        <strong>{revisao.categoria_principal.categoria}</strong>:{" "}
        {revisao.categoria_principal.justificativa}
      </div>

      <h3>Ishikawa</h3>
      <ul className="qa-list">
        {revisao.respostas_ishikawa.map((r) => (
          <li key={r.categoria}>
            <span className="categoria">{r.categoria}</span>
            {r.pergunta} → {r.resposta}
          </li>
        ))}
      </ul>
      {revisao.categorias_descartadas.length > 0 && (
        <p className="muted">
          Categorias descartadas:{" "}
          {revisao.categorias_descartadas.map((c, i) => (
            <span key={c.categoria}>
              {i > 0 && ", "}
              {c.categoria} ({c.motivo})
            </span>
          ))}
        </p>
      )}

      <h3>5 Porquês</h3>
      <ul className="qa-list">
        {revisao.cadeia_de_porques.map((p) => (
          <li key={p.numero}>
            <span className="categoria">Porquê {p.numero}</span>
            {p.pergunta} → {p.resposta}
          </li>
        ))}
      </ul>

      <h3>Causa raiz</h3>
      <p>{revisao.causa_raiz}</p>
      <p className="muted">{revisao.narrativa}</p>

      {revisao.recomendacao_tratativa && (
        <>
          <h3>Recomendação de tratativa</h3>
          <p>{revisao.recomendacao_tratativa}</p>
          {revisao.fontes_rag.length > 0 && (
            <p className="muted">Fontes consultadas: {revisao.fontes_rag.join(", ")}</p>
          )}
        </>
      )}

      <h3>Relatório</h3>
      <div className="report-links">
        <button onClick={pdf.baixar} disabled={pdf.baixando}>
          {pdf.baixando ? "Gerando PDF..." : "Gerar relatório (PDF)"}
        </button>
        <button className="secondary" onClick={json.baixar} disabled={json.baixando}>
          {json.baixando ? "Baixando JSON..." : "Baixar JSON"}
        </button>
      </div>
      {pdf.erro && <p className="alert alert--critical">{pdf.erro}</p>}
      {json.erro && <p className="alert alert--critical">{json.erro}</p>}

      <div className="actions">
        <button className="secondary" onClick={onAjustar} disabled={processando}>
          {processando ? "Reabrindo ciclo..." : "Pedir ajuste"}
        </button>
        <button className="link" onClick={onReiniciar}>
          Voltar à lista de lotes
        </button>
      </div>
      {processando && (
        <div className="loading">
          <span className="spinner" aria-hidden="true" />
          <span>Reabrindo um novo ciclo de investigação, isso pode levar alguns instantes.</span>
        </div>
      )}
    </div>
  );
}
