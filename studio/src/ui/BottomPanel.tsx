import { useState } from 'react';
import { useExecutions } from '../api/hooks';
import type { GraphNode, PreflightResult, ProjectDescriptor, ProjectGraph } from '../api/types';
import { buildReleaseCommand } from '../model/commands';
import { AcceptancePanel } from './Compose';

type Tab = 'validacao' | 'preflight' | 'build' | 'historico';

export interface BottomPanelProps {
  descriptor: ProjectDescriptor | undefined;
  graph: ProjectGraph | undefined;
  preflights: Record<number, PreflightResult>;
  teams: GraphNode[];
}

/** Só monta (e só consulta) quando a aba é aberta. */
function History() {
  const execucoes = useExecutions();
  return (
    <div data-testid="tab-historico">
      {execucoes.isError && <p className="error small">{execucoes.error.message}</p>}
      {execucoes.isPending && <p className="muted small">Lendo os registros…</p>}
      {execucoes.data && execucoes.data.itens.length === 0 && <p className="muted small">Nenhum registro em <code>.langchain-seif/execucoes/</code>.</p>}
      <ul>{execucoes.data?.itens.map((x) => <li key={x.execucao_id} className="small"><code>{x.execucao_id}</code> {x.registrado_em} · {x.chamadas} chamada(s) · {x.integro ? 'íntegro' : <span className="error">digest não confere</span>}</li>)}</ul>
    </div>
  );
}

export function BottomPanel({ descriptor, graph, preflights, teams }: BottomPanelProps) {
  const [tab, setTab] = useState<Tab>('validacao');
  const abas: [Tab, string][] = [['validacao', 'Validação'], ['preflight', 'Pré-flight'], ['build', 'Build / Release'], ['historico', 'Histórico']];
  const unknowns = [...(descriptor?.unknowns ?? []), ...(graph?.unknowns ?? [])];
  return (
    <section className="bottom" aria-label="Validação, pré-flight, build e histórico" data-testid="bottom">
      <div role="tablist" className="tabs">{abas.map(([id, rotulo]) => <button key={id} role="tab" type="button" aria-selected={tab === id} onClick={() => setTab(id)}>{rotulo}</button>)}</div>
      {tab === 'validacao' && (
        <div className="bottomgrid" data-testid="tab-validacao">
          <div>
            <h4>Pendências</h4>
            {descriptor && descriptor.pendente.length === 0 && <p className="ok small">Nenhuma pendência declarada pela API.</p>}
            <ul>{descriptor?.pendente.map((p, i) => <li key={i} className="small"><code>{p.tipo}</code> {p.ref}: {p.motivo}</li>)}</ul>
            <h4>Desconhecido</h4>
            {unknowns.length === 0 ? <p className="muted small">Nada declarado como desconhecido.</p> : <ul>{unknowns.map((u, i) => <li key={i} className="small"><span className="unknown">{u.code}</span> {u.detail}</li>)}</ul>}
          </div>
          <AcceptancePanel descriptor={descriptor} />
        </div>
      )}
      {tab === 'preflight' && (
        <div data-testid="tab-preflight">
          {Object.keys(preflights).length === 0 && <p className="muted small">Nenhum preflight rodado nesta sessão. Escolha um agente e use a aba Pré-flight do inspector.</p>}
          <ul>{Object.entries(preflights).map(([id, r]) => <li key={id} className="small">agente {id}: <span className={`status s-${r.status}`}>{r.status}</span> ({r.achados.length} achado(s))</li>)}</ul>
          {descriptor?.equipes.some((e) => e.preflight) && <ul>{descriptor.equipes.filter((e) => e.preflight).map((e) => <li key={e.id} className="small">{e.nome}: {e.preflight!.status}</li>)}</ul>}
        </div>
      )}
      {tab === 'build' && (
        <div data-testid="tab-build">
          <h4>Releases locais</h4>
          {(descriptor?.releases ?? []).length === 0 && <p className="muted small">Nenhum release em <code>releases/</code>.</p>}
          <ul>{descriptor?.releases.map((r) => <li key={r.pasta} className="small"><code>{r.pasta}</code> {r.integridade_interna ? <span className="ok">íntegro</span> : <span className="error">adulterado: {r.motivo}</span>}</li>)}</ul>
          <button type="button" disabled title="Construir release não tem rota HTTP no framework">Construir release</button>
          <p className="unavailable small" role="note">Indisponível: construir release não tem rota HTTP. Rode no terminal do projeto{teams[0]?.db_id !== undefined ? <>: <code className="cmd">{buildReleaseCommand(teams[0].db_id)}</code></> : '.'}</p>
        </div>
      )}
      {tab === 'historico' && <History />}
    </section>
  );
}
