import { QueryClientProvider } from '@tanstack/react-query';
import { render } from '@testing-library/react';
import type { ReactElement } from 'react';
import { vi } from 'vitest';
import { newQueryClient } from '../api/hooks';
import { store } from '../api/session';
import type { Credentials } from '../api/client';
import type { GraphNode, ProjectDescriptor, ProjectGraph } from '../api/types';
import descriptorJson from './descriptor.json';
import graphJson from './graph.json';

/** Saída real de `projeto descrever` e `projeto grafo --json` sobre o projeto de exemplo do repositório. */
export const descriptor = descriptorJson as unknown as ProjectDescriptor;
export const graph = graphJson as unknown as ProjectGraph;

export const nodeOf = (kind: string, rotulo: string): GraphNode => {
  const no = graph.nodes.find((n) => n.kind === kind && n.rotulo === rotulo);
  if (!no) throw new Error(`nó ausente da fixture: ${kind} ${rotulo}`);
  return no;
};

export const withClient = (ui: ReactElement) => render(<QueryClientProvider client={newQueryClient()}>{ui}</QueryClientProvider>);

export interface Call { method: string; path: string; origin: string; headers: Record<string, string>; body: unknown; credentials?: RequestCredentials }
type Reply = { status?: number; body?: unknown } | ((call: Call) => { status?: number; body?: unknown });

/** `fetch` falso: um mapa `"METODO /caminho"` para a resposta. Guarda cada chamada para as asserções. */
export function mockFetch(routes: Record<string, Reply>) {
  const calls: Call[] = [];
  const fn = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input));
    const call: Call = {
      method: init?.method ?? 'GET', path: url.pathname, origin: url.origin, headers: { ...(init?.headers as Record<string, string>) },
      body: init?.body ? JSON.parse(String(init.body)) : undefined, credentials: init?.credentials,
    };
    calls.push(call);
    const rota = routes[`${call.method} ${call.path}`];
    if (!rota) return new Response(JSON.stringify({ detail: `sem rota ${call.method} ${call.path}` }), { status: 404 });
    const { status = 200, body = {} } = typeof rota === 'function' ? rota(call) : rota;
    return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
  });
  vi.stubGlobal('fetch', fn);
  return { calls, fn };
}

export const readRoutes = {
  'GET /api/projeto/descritor': { body: descriptor },
  'GET /api/projeto/grafo': { body: graph },
  'GET /api/execucoes': { body: { itens: [], total: 0, limit: 20, offset: 0, unknowns: [] } },
};

export function connect(credentials: Credentials = { operator: 'op-teste' }) {
  const erro = store.connect({ apiBase: 'http://127.0.0.1:8000', workstationOrigin: 'http://127.0.0.1:5173', credentials });
  if (erro) throw new Error(erro);
}
