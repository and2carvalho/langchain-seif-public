import { useState } from 'react';
import type { GraphNode, ProjectDescriptor } from '../api/types';
import { nodeById, occurrences, relationsOf } from '../model/explorer';
import type { ExplorerIndex } from '../model/explorer';
import { kindLabel } from './Explorer';
import { ComposeTab, PreflightTab } from './Compose';
import type { PreflightResult } from '../api/types';

const ATTRIBUTES: [keyof GraphNode, string][] = [
  ['consumer', 'Consumer'], ['modo', 'Modo'], ['status', 'Status'], ['executor', 'Executor'], ['efeito', 'Efeito'],
  ['liberacao', 'Liberação'], ['tipo_fonte', 'Tipo de fonte'], ['estado', 'Estado'],
];

export interface InspectorProps {
  index: ExplorerIndex;
  nodeId: string | undefined;
  descriptor: ProjectDescriptor | undefined;
  onNavigate: (id: string) => void;
  onPreflight: (agentDbId: number, result: PreflightResult) => void;
}

type Tab = 'detalhes' | 'compor' | 'preflight';

export function Inspector({ index, nodeId, descriptor, onNavigate, onPreflight }: InspectorProps) {
  const [tab, setTab] = useState<Tab>('detalhes');
  const no = nodeId ? nodeById(index, nodeId) : undefined;
  if (!no) return <aside className="inspector" aria-label="Inspector"><p className="empty">Selecione um recurso para inspecionar.</p></aside>;
  const base = no.kind === 'contract' ? index.nodes.get(no.id.replace(/#contrato$/, '')) ?? no : no;
  const ocorrencias = occurrences(index, no.id);
  const relacoes = relationsOf(index, base.id);
  const consumer = descriptor?.equipes.flatMap((e) => e.consumers).find((c) => c.id === base.id);
  const abas: [Tab, string][] = [['detalhes', 'Detalhes'], ['compor', 'Compor'], ...(base.kind === 'agent' ? [['preflight', 'Pré-flight'] as [Tab, string]] : [])];
  return (
    <aside className="inspector" aria-label="Inspector" data-testid="inspector">
      <header>
        <span className={`dot k-${no.kind}`} aria-hidden="true" />
        <h3>{no.rotulo}</h3>
        <span className="badge">{kindLabel(no.kind)}</span>
      </header>
      <div role="tablist" className="tabs small">
        {abas.map(([id, rotulo]) => (
          <button key={id} role="tab" type="button" aria-selected={tab === id} onClick={() => setTab(id)}>{rotulo}</button>
        ))}
      </div>
      {tab === 'detalhes' && (
        <div className="tabpanel">
          <section>
            <h4>Identidade</h4>
            <dl>
              <dt>Id</dt><dd><code className="wrap" data-testid="inspector-id">{base.id}</code></dd>
              {base.db_id !== undefined && <><dt>Id do banco</dt><dd>{base.db_id} <span className="muted small">(informativo: muda se o banco for recriado)</span></dd></>}
              {ATTRIBUTES.filter(([campo]) => base[campo] !== undefined && !(base.kind === 'tool' && (campo === 'efeito' || campo === 'liberacao'))).map(([campo, rotulo]) => <><dt key={`t-${campo}`}>{rotulo}</dt><dd key={`d-${campo}`}>{String(base[campo])}</dd></>)}
            </dl>
          </section>
          {no.kind === 'contract' || base.kind === 'tool' ? (
            <section data-testid="contract">
              <h4>Contrato</h4>
              <dl>
                <dt>Digest do contrato</dt><dd>{base.contrato_digest ? <code className="wrap">{base.contrato_digest}</code> : <span className="unknown" title="O grafo não traz o digest do contrato desta tool">UNKNOWN</span>}</dd>
                <dt>Efeito</dt><dd>{base.efeito ?? <span className="unknown">UNKNOWN</span>}</dd>
                <dt>Liberação</dt><dd>{base.liberacao ?? <span className="unknown">UNKNOWN</span>}</dd>
              </dl>
            </section>
          ) : null}
          {consumer && (
            <section>
              <h4>Objetivos declarados</h4>
              <ul>{consumer.objetivos.map((o) => <li key={o.id}><button type="button" className="link" onClick={() => onNavigate(o.id)}>{o.nome}</button></li>)}</ul>
            </section>
          )}
          <section data-testid="occurrences">
            <h4>Aparece em</h4>
            {ocorrencias.length === 0 ? <p className="muted small">Nenhuma perspectiva desce até este recurso (é a raiz ou fica fora delas).</p> : (
              <ul>
                {ocorrencias.map((o) => (
                  <li key={o.perspective.id}><strong>{o.perspective.label}:</strong>{' '}
                    {o.parents.map((p, i) => <span key={p.id}>{i > 0 && ', '}<button type="button" className="link" onClick={() => onNavigate(p.id)}>{p.rotulo}</button></span>)}
                  </li>
                ))}
              </ul>
            )}
          </section>
          <section data-testid="relations">
            <h4>Relações</h4>
            {relacoes.length === 0 ? <p className="muted small">Sem relações no grafo.</p> : relacoes.map((g) => (
              <div key={`${g.direction}:${g.relacao}`} className="relgroup">
                <span className="muted small">{g.direction === 'out' ? '→' : '←'} {g.relacao}</span>
                <ul>{g.items.map((it) => <li key={it.node.id}><button type="button" className="link" onClick={() => onNavigate(it.node.id)}>{it.node.rotulo}</button> <span className="muted small" title="Quem afirma a relação">{it.origin}</span></li>)}</ul>
              </div>
            ))}
          </section>
        </div>
      )}
      {tab === 'compor' && <ComposeTab node={base} index={index} descriptor={descriptor} />}
      {tab === 'preflight' && base.kind === 'agent' && <PreflightTab node={base} onResult={onPreflight} />}
    </aside>
  );
}
