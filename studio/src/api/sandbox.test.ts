import { describe, expect, it, vi } from 'vitest';
import { createSandboxSession, sandboxOrigin, sandboxWebSocketUrl } from './sandbox';

describe('sandbox protocol', () => {
  it('deriva a origem hardened na porta dedicada e usa os caminhos publicados', () => {
    const origin = sandboxOrigin('http://127.0.0.1:8000');
    expect(origin).toBe('http://127.0.0.1:8001');
    expect(sandboxWebSocketUrl(origin)).toBe('ws://127.0.0.1:8001/sandbox');
    expect(sandboxWebSocketUrl('https://studio.example:8001')).toBe('wss://studio.example:8001/sandbox');
  });

  it('faz bootstrap POST sem cache, cookies ou token em URL', async () => {
    const fetcher = vi.fn().mockResolvedValue(new Response(JSON.stringify({ sessionId: 'sid', token: 'secret-session-token', expiresIn: 1800 }), { status: 201 }));
    const session = await createSandboxSession('http://127.0.0.1:8001', fetcher);
    expect(session).toEqual({ sessionId: 'sid', token: 'secret-session-token', expiresIn: 1800 });
    expect(fetcher).toHaveBeenCalledWith(new URL('http://127.0.0.1:8001/sandbox/session'), expect.objectContaining({
      method: 'POST', cache: 'no-store', credentials: 'omit', redirect: 'error',
    }));
    expect(String(fetcher.mock.calls[0]?.[0])).not.toContain(session.token);
  });

  it('expõe falha HTTP e rejeita bootstrap malformado', async () => {
    await expect(createSandboxSession('http://127.0.0.1:8001', vi.fn().mockResolvedValue(new Response('', { status: 403 }))))
      .rejects.toThrow('HTTP 403');
    await expect(createSandboxSession('http://127.0.0.1:8001', vi.fn().mockResolvedValue(new Response('{}', { status: 201 }))))
      .rejects.toThrow('bootstrap de sandbox inválido');
  });
});
