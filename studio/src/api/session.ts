import { useSyncExternalStore } from 'react';
import { createApi, parseApiBase } from './client';
import type { Api, Credentials } from './client';

export const DEFAULT_API = 'http://127.0.0.1:8000';
export const DEFAULT_WORKSTATION = 'http://127.0.0.1:5173';

export interface Connection {
  apiBase: string;
  workstationOrigin: string;
  credentials: Credentials;
  /** `true` depois de "Conectar": só então as consultas rodam. */
  connected: boolean;
}

export interface TrustedAddresses { api: string[]; workstation: string[] }

const VAZIO: TrustedAddresses = { api: [], workstation: [] };

function parseAddress(text: string, declaradas: string[]): URL | null {
  const url = parseApiBase(text, declaradas);
  if (!url) return null;
  if (!['127.0.0.1', 'localhost', '[::1]'].includes(url.hostname) && url.protocol !== 'https:') return null;
  return url;
}

/**
 * Estado da conexão, **só em memória**. Os tokens nunca vão a localStorage, sessionStorage, cookie, IndexedDB nem à URL:
 * recarregar a página os apaga, e é de propósito.
 */
export class ConnectionStore {
  private state: Connection = { apiBase: DEFAULT_API, workstationOrigin: DEFAULT_WORKSTATION, credentials: {}, connected: false };
  private listeners = new Set<() => void>();
  private api: Api | null = null;

  getState = (): Connection => this.state;

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => { this.listeners.delete(listener); };
  };

  credentials = (): Credentials => this.state.credentials;

  /** Valida loopback ou endereços HTTPS publicados pela API e liga. */
  connect(next: { apiBase: string; workstationOrigin: string; credentials: Credentials }, declaradas: TrustedAddresses = VAZIO): string | null {
    const base = parseAddress(next.apiBase, declaradas.api);
    if (!base) return 'A API precisa estar em loopback ou ser HTTPS e estar declarada pela própria API do projeto.';
    const station = parseAddress(next.workstationOrigin, declaradas.workstation);
    if (!station) return 'O Workstation precisa estar em loopback ou ser HTTPS e estar declarado pela API do projeto.';
    const limpo: Credentials = {};
    for (const papel of ['operator', 'observer', 'approver'] as const) {
      const valor = next.credentials[papel]?.trim();
      if (valor) limpo[papel] = valor;
    }
    this.api = createApi(base.origin, this.credentials, (...args) => fetch(...args), declaradas.api);
    this.state = { apiBase: base.origin, workstationOrigin: station.origin, credentials: limpo, connected: true };
    this.emit();
    return null;
  }

  disconnect(): void {
    this.api = null;
    this.state = { ...this.state, credentials: {}, connected: false };
    this.emit();
  }

  getApi(): Api {
    if (!this.api) throw new Error('Sem conexão com a API.');
    return this.api;
  }

  private emit(): void { for (const l of this.listeners) l(); }
}

export const store = new ConnectionStore();

export const useConnection = (s: ConnectionStore = store): Connection => useSyncExternalStore(s.subscribe, s.getState);
