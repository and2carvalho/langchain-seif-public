import { useEffect, useMemo, useState } from 'react';
import { QueryClientProvider } from '@tanstack/react-query';
import { newQueryClient, useDescriptor, useGraph } from './api/hooks';
import { store as defaultStore, useConnection } from './api/session';
import type { ConnectionStore } from './api/session';
import type { PreflightResult } from './api/types';
import { PERSPECTIVES, buildIndex, findPath, nodeById, perspectiveById, roots } from './model/explorer';
import { BottomPanel } from './ui/BottomPanel';
import { ConnectionPanel } from './ui/ConnectionPanel';
import { ExportTab } from './ui/ExportTab';
import { Breadcrumb, Cards, Controls, Tree } from './ui/Explorer';
import type { ExplorerState } from './ui/Explorer';
import { Inspector } from './ui/Inspector';
import { ViewsTab } from './ui/ViewsTab';
import { PrincipalsTab } from './ui/PrincipalsTab';
import { HomePage } from './ui/HomePage';
import { GraphPage } from './ui/GraphPage';
import { CapabilitiesTab } from './ui/CapabilitiesTab';
import { ViewChatPanel } from './ui/ViewChatPanel';

type Tab = 'explorar' | 'views' | 'principais' | 'capacidades' | 'exportar';

function Workspace({ store }: { store: ConnectionStore }) {
  const conn = useConnection(store);
  const descriptor = useDescriptor(store);
  const graph = useGraph(store);
  const [tab, setTab] = useState<Tab>('explorar');
  const [state, setState] = useState<ExplorerState>({ perspective: 'composicao', level: PERSPECTIVES[0].levels.length - 1, expanded: new Set(), path: [] });
  const [preflights, setPreflights] = useState<Record<number, PreflightResult>>({});

  const index = useMemo(() => (graph.data ? buildIndex(graph.data) : null), [graph.data]);

  // Na primeira leitura, seleciona a raiz e a abre.
  useEffect(() => {
    if (!index || state.path.length > 0) return;
    const raiz = roots(index)[0];
    if (raiz) setState((s) => ({ ...s, path: [raiz.id], expanded: new Set([raiz.id]) }));
  }, [index, state.path.length]);

  const selecionado = state.path[state.path.length - 1];
  const navegar = (id: string): void => {
    if (!index) return;
    const atual = perspectiveById(state.perspective);
    const candidatas = [atual, ...PERSPECTIVES.filter((p) => p.id !== atual.id)];
    for (const p of candidatas) {
      const caminho = findPath(index, p, id);
      if (caminho) {
        setState((s) => ({ ...s, perspective: p.id, level: p.levels.length - 1, path: caminho, expanded: new Set([...(p.id === s.perspective ? s.expanded : []), ...caminho.slice(0, -1).map((_, i) => caminho.slice(0, i + 1).join(' > '))]) }));
        return;
      }
    }
    if (nodeById(index, id)) setState((s) => ({ ...s, path: [id] }));
  };

  const erro = descriptor.error ?? graph.error;
  return (
    <div className="app">
      <header className="topbar">
        <div className="brand"><span className="brand-mark" aria-hidden="true" />LangChain SEIF Studio<span className="brand-sub">Projeto: {descriptor.data?.projeto.nome ?? '—'}</span></div>
        <ConnectionPanel store={store} />
      </header>
      {!conn.connected ? (
        <main className="welcome"><h2>Conecte-se à API do projeto</h2><p className="muted">O Studio lê e edita um projeto langchain-seif só pela API do framework. Nenhuma regra de domínio mora aqui.</p></main>
      ) : (
        <>
          <nav className="left" aria-label="Explorador">
            <h3>Explorador</h3>
            {index && <><Controls state={state} onChange={setState} /><Tree index={index} state={state} onChange={setState} /></>}
            {graph.isPending && <p className="muted small">Lendo o grafo…</p>}
          </nav>
          <main className="center">
            <div role="tablist" className="tabs">
              {([['explorar', 'Explorar'], ['views', 'Views'], ['principais', 'Principais'], ['capacidades', 'Capacidades'], ['exportar', 'Exportar']] as [Tab, string][]).map(([id, rotulo]) => (
                <button key={id} role="tab" type="button" aria-selected={tab === id} onClick={() => setTab(id)}>{rotulo}</button>
              ))}
            </div>
            {erro && <p className="error" role="alert" data-testid="load-error">{erro.message}</p>}
            {tab === 'explorar' && index && state.path.length > 0 && (
              <div data-testid="explore">
                <Breadcrumb index={index} path={state.path} onSelect={(path) => setState({ ...state, path })} />
                <Cards index={index} state={state} onChange={setState} />
                {graph.data?.truncated && <p className="warn small">O grafo veio truncado em {graph.data.maxNodes} nós.</p>}
              </div>
            )}
            {tab === 'views' && <ViewsTab descriptor={descriptor.data} workstationOrigin={conn.workstationOrigin} canWrite={Boolean(conn.credentials.operator)} />}
            {tab === 'principais' && <PrincipalsTab />}
            {tab === 'capacidades' && <CapabilitiesTab store={store} />}
            {tab === 'exportar' && <ExportTab />}
          </main>
          {index && <Inspector index={index} nodeId={selecionado} descriptor={descriptor.data} onNavigate={navegar} onPreflight={(id, r) => setPreflights((p) => ({ ...p, [id]: r }))} />}
          <BottomPanel descriptor={descriptor.data} graph={graph.data} preflights={preflights} teams={index ? [...index.nodes.values()].filter((n) => n.kind === 'team') : []} />
        </>
      )}
      <ViewChatPanel viewId="/" store={store} />
    </div>
  );
}

export default function App({ store = defaultStore }: { store?: ConnectionStore }) {
  const [client] = useState(newQueryClient);
  if (window.location.pathname === '/seif-graph' || window.location.pathname === '/seif-graph/') return <GraphPage store={store} />;
  if (window.location.pathname === '/home' || window.location.pathname === '/home/') return <HomePage store={store} />;
  return <QueryClientProvider client={client}><Workspace store={store} /></QueryClientProvider>;
}
