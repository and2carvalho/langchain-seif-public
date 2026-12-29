import { QueryClient, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import type { components, paths } from './schema';
import { ApiError, fill } from './client';
import { store, useConnection } from './session';
import type { ConnectionStore } from './session';
import type { CapabilityEvent, CapabilityRequest, ExecutionList, PreflightResult, ProjectDescriptor, ProjectGraph, RoleCapabilitiesProfile, ViewManifest, ViewPackage, ViewSaveResult } from './types';

export type Schemas = components['schemas'];

export const newQueryClient = (): QueryClient => new QueryClient({
  defaultOptions: {
    queries: {
      staleTime: 5_000,
      refetchOnWindowFocus: false,
      retry: (falhas, erro) => !(erro instanceof ApiError && (erro.status < 500 || erro.status === 0)) && falhas < 2,
    },
  },
});

const k = {
  descriptor: ['descriptor'] as const,
  graph: ['graph'] as const,
  executions: ['executions'] as const,
  approvals: ['approvals'] as const,
  catalog: (nome: string, id?: number | string) => ['catalog', nome, id ?? null] as const,
};

const PATHS = {
  descriptor: '/api/projeto/descritor',
  graph: '/api/projeto/grafo',
  executions: '/api/execucoes',
  approvals: '/api/aprovacoes',
  views: '/api/projeto/views/{view_id}',
  viewPackage: '/api/projeto/views/pacote',
  preflight: '/api/agentes/{agente_id}/preflight',
  equipe: '/api/equipes/{equipe_id}',
  toolkits: '/api/toolkits',
  comando: '/api/comandos/{comando_id}',
  perfis: '/api/perfis',
  principais: '/api/principais',
  principalScope: '/api/principais/{principal_id}/escopo',
  capabilityProfile: '/api/capacidades/perfil',
  capabilityRequests: '/api/capacidades/solicitacoes',
  capabilityRequest: '/api/capacidades/solicitacoes/{request_id}',
  capabilityEvents: '/api/capacidades/eventos',
} as const;

export const ENDPOINTS: { [K in keyof typeof PATHS]: (typeof PATHS)[K] } = PATHS;
export type KnownPath = keyof paths;

function useEnabled(s: ConnectionStore): boolean { return useConnection(s).connected; }

export function useDescriptor(s: ConnectionStore = store) {
  const enabled = useEnabled(s);
  return useQuery({
    queryKey: k.descriptor, enabled,
    queryFn: ({ signal }) => s.getApi().request<ProjectDescriptor>('GET', PATHS.descriptor, { query: { preflight: false }, signal }),
  });
}

export function useGraph(s: ConnectionStore = store) {
  const enabled = useEnabled(s);
  return useQuery({
    queryKey: k.graph, enabled,
    queryFn: ({ signal }) => s.getApi().request<ProjectGraph>('GET', PATHS.graph, { query: { max_nos: 5000 }, signal }),
  });
}

export function useExecutions(s: ConnectionStore = store) {
  const enabled = useEnabled(s);
  return useQuery({
    queryKey: k.executions, enabled,
    queryFn: ({ signal }) => s.getApi().request<ExecutionList>('GET', PATHS.executions, { query: { limit: 20 }, signal }),
  });
}

/** "Valor atual" de um recurso para o diff de uma edição. Leituras do catálogo. */
export function useCurrent(kind: 'equipe' | 'toolkit' | 'comando' | undefined, id: number | undefined, s: ConnectionStore = store) {
  const enabled = useEnabled(s) && kind !== undefined && id !== undefined && id >= 0;
  return useQuery({
    queryKey: k.catalog(kind ?? 'nenhum', id), enabled,
    queryFn: async ({ signal }): Promise<Record<string, unknown> | null> => {
      const api = s.getApi();
      if (kind === 'equipe') return api.request('GET', fill(PATHS.equipe, { equipe_id: id! }), { signal });
      if (kind === 'comando') return api.request('GET', fill(PATHS.comando, { comando_id: id! }), { signal });
      const lista = await api.request<Record<string, unknown>[]>('GET', PATHS.toolkits, { signal });
      return lista.find((t) => t.id === id) ?? null;
    },
  });
}

export function usePrincipais(s: ConnectionStore = store) {
  const enabled = useEnabled(s);
  return useQuery({
    queryKey: ['catalog', 'principais'], enabled,
    queryFn: ({ signal }) => s.getApi().request<Schemas['PrincipalRead'][]>("GET", PATHS.principais, { intent: 'read', signal }),
  });
}

export function usePrincipalEscopo(principalId: string | undefined, s: ConnectionStore = store) {
  const enabled = useEnabled(s) && Boolean(principalId);
  return useQuery({
    queryKey: ['catalog', 'principal-escopo', principalId ?? null], enabled,
    queryFn: ({ signal }) => s.getApi().request<Schemas['PrincipalEscopoRead']>(
      'GET', fill(PATHS.principalScope, { principal_id: principalId! }), { intent: 'read', signal },
    ),
  });
}

export function usePerfis(enabled: boolean, s: ConnectionStore = store) {
  const ligado = useEnabled(s) && enabled;
  return useQuery({
    queryKey: ['catalog', 'perfis'], enabled: ligado,
    queryFn: ({ signal }) => s.getApi().request<{ id: number; nome: string }[]>('GET', PATHS.perfis, { intent: 'write', signal }),
  });
}

export function useRoleCapabilities(s: ConnectionStore = store) {
  return useQuery({
    queryKey: ['capabilities', 'profile'],
    enabled: useEnabled(s),
    queryFn: ({ signal }) => s.getApi().request<RoleCapabilitiesProfile>('GET', PATHS.capabilityProfile, { intent: 'read', signal }),
  });
}

export function useCapabilityRequests(s: ConnectionStore = store) {
  return useQuery({
    queryKey: ['capabilities', 'requests'],
    enabled: useEnabled(s),
    queryFn: ({ signal }) => s.getApi().request<CapabilityRequest[]>('GET', PATHS.capabilityRequests, { intent: 'approvals', signal }),
  });
}

export function useCapabilityEvents(s: ConnectionStore = store) {
  return useQuery({
    queryKey: ['capabilities', 'events'],
    enabled: useEnabled(s),
    queryFn: ({ signal }) => s.getApi().request<CapabilityEvent[]>('GET', PATHS.capabilityEvents, { intent: 'read', signal }),
  });
}

export function useDecideCapabilityRequest(s: ConnectionStore = store) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ id, decision, owner, reason, ratifiedDecision }: {
      id: string;
      decision: 'approve' | 'reject';
      owner: string;
      reason?: string;
      ratifiedDecision?: string;
    }) => {
      const path = `${PATHS.capabilityRequests}/${encodeURIComponent(id)}/${decision === 'approve' ? 'aprovar' : 'recusar'}`;
      const body = decision === 'approve'
        ? { decision: ratifiedDecision || '', owner }
        : { owner, reason: reason || 'Rejected in Studio' };
      return s.getApi().request<CapabilityRequest>('POST', path, { intent: 'approvals', body });
    },
    onSettled: () => client.invalidateQueries({ queryKey: ['capabilities'] }),
  });
}

export function usePreflight(s: ConnectionStore = store) {
  return useMutation({
    mutationFn: (agenteDbId: number) => s.getApi().request<PreflightResult>('POST', fill(PATHS.preflight, { agente_id: agenteDbId }), { intent: 'read' }),
  });
}

export interface WriteArgs { method: 'POST' | 'PUT' | 'PATCH'; path: string; body: unknown }

/** Escrita pelos serviços oficiais. Depois dela o descritor e o grafo são relidos: o estado de aceite vem da API, não de suposição. */
export function useWrite(s: ConnectionStore = store) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ method, path, body }: WriteArgs) => s.getApi().request<unknown>(method, path, { intent: 'write', body }),
    onSettled: async () => {
      await Promise.all([k.descriptor, k.graph, ['catalog']].map((queryKey) => client.invalidateQueries({ queryKey })));
    },
  });
}

export function useSaveView(s: ConnectionStore = store) {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ manifesto, digestEsperado }: { manifesto: ViewManifest; digestEsperado: string | null }) =>
      s.getApi().request<ViewSaveResult>('PUT', fill(PATHS.views, { view_id: manifesto.id }), {
        intent: 'write', body: { manifesto, digest_esperado: digestEsperado },
      }),
    onSettled: () => client.invalidateQueries({ queryKey: k.descriptor }),
  });
}

export function useExportPackage(s: ConnectionStore = store) {
  return useMutation({
    mutationFn: (versao: number) => s.getApi().request<ViewPackage>('GET', PATHS.viewPackage, { query: { versao } }),
  });
}
