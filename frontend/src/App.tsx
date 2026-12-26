import { useState } from "react";

import * as api from "./api";
import type { Lote, Pergunta, Revisao, StatusRevisao } from "./api";
import { ListaLotes } from "./components/ListaLotes";
import { PerguntaAtual } from "./components/PerguntaAtual";
import { RevisaoRespostas } from "./components/RevisaoRespostas";

type Tela = "lista" | "pergunta" | "revisao";

// Aviso exibido somente na instância pública de demonstração.
const MODO_DEMO = import.meta.env.VITE_MODO_DEMO === "true";

export default function App() {
  const [tela, setTela] = useState<Tela>("lista");
  const [threadId, setThreadId] = useState<string | null>(null);
  const [pergunta, setPergunta] = useState<Pergunta | null>(null);
  const [revisao, setRevisao] = useState<Revisao | null>(null);
  const [erro, setErro] = useState<string | null>(null);
  const [processando, setProcessando] = useState(false);

  async function executar(acao: () => Promise<void>) {
    setErro(null);
    setProcessando(true);
    try {
      await acao();
    } catch (e) {
      setErro((e as Error).message);
    } finally {
      setProcessando(false);
    }
  }

  async function avancar(resultado: Pergunta | StatusRevisao) {
    setThreadId(resultado.thread_id);
    if ("status" in resultado) {
      setRevisao(await api.buscarRevisao(resultado.thread_id));
      setTela("revisao");
    } else {
      setPergunta(resultado);
      setTela("pergunta");
    }
  }

  const escolherLote = (lote: Lote) =>
    executar(async () => avancar(await api.iniciarInvestigacao(lote.batch_id)));

  const enviarResposta = (resposta: string) =>
    executar(async () => {
      if (threadId) await avancar(await api.responder(threadId, resposta));
    });

  const pedirAjuste = () =>
    executar(async () => {
      if (threadId) await avancar(await api.ajustar(threadId));
    });

  function reiniciar() {
    setTela("lista");
    setThreadId(null);
    setPergunta(null);
    setRevisao(null);
    setErro(null);
  }

  return (
    <main className="page">
      <header className="masthead">
        <div className="masthead-arte on-dark">
          <img src="/logo-lockup.png" alt="Root-Spector" />
        </div>
        <p className="eyebrow">Root-Spector</p>
        <h1>Investigação de causa raiz</h1>
        <p className="dek">
          Mapeamento Ishikawa e 5 Porquês, conduzidos em conjunto com o operador.
        </p>
      </header>
      {MODO_DEMO && (
        <p className="alert alert--warn">
          <strong>Demonstração inicial.</strong> As chamadas de IA nesta instância
          pública estão desativadas para não consumir cota de API. Para rodar a
          investigação completa, com respostas geradas de verdade, siga "Como
          executar" no README e teste localmente.
        </p>
      )}
      {erro && <p className="alert alert--critical">{erro}</p>}
      {tela === "lista" && <ListaLotes onEscolher={escolherLote} processando={processando} />}
      {tela === "pergunta" && pergunta && (
        <PerguntaAtual pergunta={pergunta} onResponder={enviarResposta} processando={processando} />
      )}
      {tela === "revisao" && revisao && (
        <RevisaoRespostas
          revisao={revisao}
          onAjustar={pedirAjuste}
          onReiniciar={reiniciar}
          processando={processando}
        />
      )}
      <footer className="app-footer">
        © {new Date().getFullYear()} Michele Oliveira. Todos os direitos reservados.
      </footer>
    </main>
  );
}
