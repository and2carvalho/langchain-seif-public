import { useState } from 'react';
import type { FormEvent } from 'react';
import { useConnection, store as defaultStore } from '../api/session';
import type { TrustedAddresses } from '../api/session';
import type { ConnectionStore } from '../api/session';
import { corsHint } from '../model/commands';

const HOSTS_LOOPBACK = new Set(['127.0.0.1', 'localhost', '[::1]']);

function apiInicial(): string {
  const host = window.location.hostname;
  return HOSTS_LOOPBACK.has(host) ? 'http://127.0.0.1:8000' : `https://${host}:8443`;
}

function workstationInicial(): string {
  const host = window.location.hostname;
  return HOSTS_LOOPBACK.has(host) ? 'http://127.0.0.1:5173' : `https://${host}:10000`;
}

async function buscarEnderecosDeclarados(apiBase: string, workstationOrigin: string): Promise<TrustedAddresses> {
  let url: URL;
  try { url = new URL(apiBase.trim()); } catch { throw new Error('Informe uma URL válida para a API.'); }
  if ((url.protocol !== 'https:' && !HOSTS_LOOPBACK.has(url.hostname)) || url.username || url.password ||
      url.pathname !== '/' || url.search || url.hash) {
    throw new Error('A API fora do loopback precisa usar HTTPS e não pode ter caminho, credencial ou parâmetros.');
  }
  const precisaDeclaracao = !HOSTS_LOOPBACK.has(url.hostname) ||
    (() => { try { return !HOSTS_LOOPBACK.has(new URL(workstationOrigin.trim()).hostname); } catch { return true; } })();
  if (!precisaDeclaracao) return { api: [], workstation: [] };
  let resposta: Response;
  try {
    resposta = await fetch(new URL('/api/rede-confiavel', url.origin), {
      method: 'GET', headers: { Accept: 'application/json' }, credentials: 'omit', cache: 'no-store', redirect: 'error',
    });
  } catch {
    throw new Error('Não foi possível consultar os endereços declarados pela API.');
  }
  if (!resposta.ok) throw new Error('A API não publicou a lista de endereços declarados.');
  const dados: unknown = await resposta.json();
  if (typeof dados !== 'object' || dados === null || !('api' in dados) || !('workstation' in dados)) {
    throw new Error('A API retornou uma lista de endereços inválida.');
  }
  const { api, workstation } = dados as { api: unknown; workstation: unknown };
  if (!Array.isArray(api) || !api.every((item) => typeof item === 'string') ||
      !Array.isArray(workstation) || !workstation.every((item) => typeof item === 'string')) {
    throw new Error('A API retornou uma lista de endereços inválida.');
  }
  return { api, workstation };
}

/** Conexão com a API e o Workstation. Tokens só em memória: o campo é `password`, nada vai a storage, cookie ou URL. */
export function ConnectionPanel({ store = defaultStore }: { store?: ConnectionStore }) {
  const conn = useConnection(store);
  const [apiBase, setApiBase] = useState(apiInicial);
  const [station, setStation] = useState(workstationInicial);
  const [operator, setOperator] = useState('');
  const [observer, setObserver] = useState('');
  const [approver, setApprover] = useState('');
  const [error, setError] = useState<string | null>(null);

  const connect = async (e: FormEvent): Promise<void> => {
    e.preventDefault();
    try {
      const declaradas = await buscarEnderecosDeclarados(apiBase, station);
      const result = store.connect({ apiBase, workstationOrigin: station, credentials: { operator, observer, approver } }, declaradas);
      setError(result);
      if (!result) { setOperator(''); setObserver(''); setApprover(''); }
    } catch (erro) {
      setError(erro instanceof Error ? erro.message : 'Não foi possível validar os endereços.');
    }
  };

  if (conn.connected) {
    const papeis = (['operator', 'observer', 'approver'] as const).filter((p) => conn.credentials[p]);
    return (
      <div className="connection connected" data-testid="connection">
        <span className="dot ok" aria-hidden="true" /> API <code>{conn.apiBase}</code>
        <span className="muted small"> papéis: {papeis.length ? papeis.join(', ') : 'nenhum token (só leituras abertas)'}</span>
        <button type="button" onClick={() => store.disconnect()}>Desconectar</button>
      </div>
    );
  }
  return (
    <form className="connection" onSubmit={connect} data-testid="connection" aria-label="Conexão">
      <label>API<input value={apiBase} onChange={(e) => setApiBase(e.target.value)} autoComplete="off" spellCheck={false} /></label>
      <label>Workstation<input value={station} onChange={(e) => setStation(e.target.value)} autoComplete="off" spellCheck={false} /></label>
      <label>Token do operador<input type="password" value={operator} onChange={(e) => setOperator(e.target.value)} autoComplete="off" /></label>
      <label>Token do observador<input type="password" value={observer} onChange={(e) => setObserver(e.target.value)} autoComplete="off" /></label>
      <label>Token do aprovador<input type="password" value={approver} onChange={(e) => setApprover(e.target.value)} autoComplete="off" /></label>
      <button type="submit" className="primary">Conectar</button>
      {error && <p className="error small" role="alert">{error}</p>}
      <p className="muted small">Os tokens ficam só nesta aba, em memória, e somem ao recarregar. Para a API aceitar este Studio: <code>{corsHint(window.location.origin)}</code></p>
    </form>
  );
}
