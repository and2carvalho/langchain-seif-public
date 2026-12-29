export interface SandboxSession { sessionId: string; token: string; expiresIn: number }

export function sandboxOrigin(apiBase: string): string {
  const url = new URL(apiBase);
  url.port = '8001';
  url.pathname = '';
  url.search = '';
  url.hash = '';
  return url.origin;
}

export async function createSandboxSession(origin: string, fetcher: typeof fetch = fetch): Promise<SandboxSession> {
  const response = await fetcher(new URL('/sandbox/session', origin), {
    method: 'POST',
    headers: { Accept: 'application/json' },
    cache: 'no-store',
    credentials: 'omit',
    redirect: 'error',
  });
  if (!response.ok) throw new Error(`Bootstrap do sandbox recusado (HTTP ${response.status}).`);
  const data: unknown = await response.json();
  if (!data || typeof data !== 'object' || !('sessionId' in data) || !('token' in data) || !('expiresIn' in data) ||
      typeof data.sessionId !== 'string' || !data.sessionId || typeof data.token !== 'string' || !data.token ||
      typeof data.expiresIn !== 'number' || data.expiresIn <= 0) {
    throw new Error('O servidor retornou um bootstrap de sandbox inválido.');
  }
  return { sessionId: data.sessionId, token: data.token, expiresIn: data.expiresIn };
}

export function sandboxWebSocketUrl(origin: string): string {
  const url = new URL('/sandbox', origin);
  url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:';
  return url.toString();
}
