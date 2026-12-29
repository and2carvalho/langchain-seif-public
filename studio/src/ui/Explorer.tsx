import type { GraphNode } from '../api/types';
import { PERSPECTIVES, breadcrumb, childrenOf, flatten, nodeById, occurrences, pathKey, uniqueResources } from '../model/explorer';
import type { ExplorerIndex, Perspective } from '../model/explorer';

export interface ExplorerState {
  perspective: Perspective['id'];
  level: number;
  expanded: ReadonlySet<string>;
  path: string[];
}

export const KIND_LABEL: Record<string, string> = {
  project: 'Projeto', team: 'Equipe', agent: 'Agente', objective: 'Objetivo', profile: 'Perfil', context: 'Contexto', flow: 'Fluxo',
  source: 'Fonte', toolkit: 'Toolkit', tool: 'Tool', contract: 'Contrato', invariant: 'Invariante', capability: 'Capacidade', skill: 'Skill',
  member: 'Membro', release: 'Release', destination: 'Destino',
};
export const kindLabel = (kind: string): string => KIND_LABEL[kind] ?? kind;

export function Breadcrumb({ index, path, onSelect }: { index: ExplorerIndex; path: string[]; onSelect: (path: string[]) => void }) {
  const nos = breadcrumb(index, path);
  return (
    <nav aria-label="Trilha do recurso" className="breadcrumb" data-testid="breadcrumb">
      {nos.map((no, i) => (
        <span key={`${no.id}:${i}`}>
          {i > 0 && <span className="sep" aria-hidden="true"> › </span>}
          {i === nos.length - 1
            ? <span aria-current="page" className="crumb current">{no.rotulo}</span>
            : <button type="button" className="crumb link" onClick={() => onSelect(path.slice(0, i + 1))}>{no.rotulo}</button>}
        </span>
      ))}
    </nav>
  );
}

export function Controls({ state, onChange }: { state: ExplorerState; onChange: (next: ExplorerState) => void }) {
  const perspectiva = PERSPECTIVES.find((p) => p.id === state.perspective) ?? PERSPECTIVES[0];
  return (
    <div className="explorer-controls">
      <label>Perspectiva
        <select value={perspectiva.id} onChange={(e) => onChange({ ...state, perspective: e.target.value as Perspective['id'], level: PERSPECTIVES.find((p) => p.id === e.target.value)!.levels.length - 1, expanded: new Set(), path: state.path.slice(0, 1) })}>
          {PERSPECTIVES.map((p) => <option key={p.id} value={p.id}>{p.label}</option>)}
        </select>
      </label>
      <fieldset className="granularity">
        <legend>Granularidade</legend>
        {perspectiva.levels.map((nivel, i) => (
          <button key={nivel.id} type="button" aria-pressed={state.level === i} title={nivel.label} onClick={() => onChange({ ...state, level: i })}>{nivel.label.split(',')[0]}</button>
        ))}
      </fieldset>
    </div>
  );
}

export function Tree({ index, state, onChange }: { index: ExplorerIndex; state: ExplorerState; onChange: (next: ExplorerState) => void }) {
  const perspectiva = PERSPECTIVES.find((p) => p.id === state.perspective) ?? PERSPECTIVES[0];
  const linhas = flatten(index, perspectiva, state.level, state.expanded);
  const selecionada = pathKey(state.path);
  const alternar = (key: string): void => {
    const next = new Set(state.expanded);
    if (next.has(key)) next.delete(key); else next.add(key);
    onChange({ ...state, expanded: next });
  };
  return (
    <div className="tree-wrap">
      <ul role="tree" aria-label="Recursos do projeto" className="tree" data-testid="tree">
        {linhas.map((linha) => (
          <li key={linha.key} role="treeitem" aria-level={linha.depth + 1} aria-selected={linha.key === selecionada} aria-expanded={linha.hasChildren ? linha.expanded : undefined}
              style={{ paddingLeft: 6 + linha.depth * 14 }} className={linha.key === selecionada ? 'row selected' : 'row'} data-resource={linha.node.id} data-repeated={linha.repeated || undefined}>
            <button type="button" className="twisty" aria-label={linha.expanded ? 'Recolher' : 'Expandir'} disabled={!linha.hasChildren} onClick={() => alternar(linha.key)}>{linha.hasChildren ? (linha.expanded ? '▾' : '▸') : '·'}</button>
            <button type="button" className="rowlabel" onClick={() => onChange({ ...state, path: linha.path })}>
              <span className={`dot k-${linha.node.kind}`} aria-hidden="true" />{linha.node.rotulo}
              <span className="kind">{kindLabel(linha.node.kind)}</span>
              {linha.repeated && <span className="ref" title="O mesmo recurso, já mostrado em outro lugar da árvore">mesmo recurso</span>}
            </button>
          </li>
        ))}
      </ul>
      <p className="muted small" data-testid="tree-count">{uniqueResources(linhas)} recurso(s) único(s) em {linhas.length} linha(s)</p>
    </div>
  );
}

/** Os filhos do recurso selecionado, em cartões agrupados por tipo: o mesmo modelo da árvore, para descer um nível por vez. */
export function Cards({ index, state, onChange }: { index: ExplorerIndex; state: ExplorerState; onChange: (next: ExplorerState) => void }) {
  const perspectiva = PERSPECTIVES.find((p) => p.id === state.perspective) ?? PERSPECTIVES[0];
  const atual = state.path[state.path.length - 1];
  const filhos = childrenOf(index, atual, perspectiva, state.level);
  const grupos = new Map<string, GraphNode[]>();
  for (const f of filhos) grupos.set(f.kind, [...(grupos.get(f.kind) ?? []), f]);
  if (filhos.length === 0) {
    const no = nodeById(index, atual);
    return <p className="empty" data-testid="cards-empty">{no ? `${no.rotulo} não tem filhos nesta perspectiva e granularidade.` : 'Selecione um recurso.'}</p>;
  }
  return (
    <div className="cards" data-testid="cards">
      {[...grupos.entries()].map(([kind, nos]) => (
        <section key={kind} aria-label={kindLabel(kind)}>
          <h4>{kindLabel(kind)} <span className="muted small">{nos.length}</span></h4>
          <div className="cardgrid">
            {nos.map((no) => {
              const lugares = occurrences(index, no.id).reduce((n, o) => n + o.parents.length, 0);
              return (
                <button key={no.id} type="button" className="card" onClick={() => onChange({ ...state, path: [...state.path, no.id], expanded: new Set([...state.expanded, pathKey(state.path)]) })}>
                  <span className={`dot k-${no.kind}`} aria-hidden="true" />
                  <strong>{no.rotulo}</strong>
                  <span className="muted small">{no.id.startsWith('lcs:') ? no.id.slice(4) : no.id}</span>
                  {lugares > 1 && <span className="ref">em {lugares} lugares</span>}
                </button>
              );
            })}
          </div>
        </section>
      ))}
    </div>
  );
}
