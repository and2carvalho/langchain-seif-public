import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ConnectionStore } from '../api/session';
import { GraphPage } from './GraphPage';

class FakeWebSocket {
  static OPEN = 1;
  readyState = 0;
  sent: string[] = [];
  onopen: (() => void) | null = null;
  onmessage: ((event: { data: string }) => void) | null = null;
  onerror: (() => void) | null = null;
  onclose: ((event: { code: number }) => void) | null = null;
  constructor(public url: string) { FakeWebSocket.latest = this; }
  static latest: FakeWebSocket;
  send(data: string) { this.sent.push(data); }
  close() { this.readyState = 3; this.onclose?.({ code: 1000 }); }
  open() { this.readyState = FakeWebSocket.OPEN; this.onopen?.(); }
  message(data: unknown) { this.onmessage?.({ data: JSON.stringify(data) }); }
}

afterEach(() => vi.unstubAllGlobals());

describe('GraphPage sandbox shell', () => {
  it('bootstraps a session, authenticates first, and sends only allowlisted command shapes', async () => {
    const user = userEvent.setup();
    const store = new ConnectionStore();
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify({ sessionId: 'sid', token: 'secret-token', expiresIn: 1800 }), { status: 201 })));
    vi.stubGlobal('WebSocket', FakeWebSocket);
    render(<GraphPage store={store} />);
    await user.click(screen.getByRole('button', { name: 'Conectar' }));
    await user.click(screen.getByRole('button', { name: /Sandbox/ }));
    await user.click(screen.getByRole('button', { name: /^Conectar$/ }));
    await waitFor(() => expect(FakeWebSocket.latest).toBeDefined());
    expect(FakeWebSocket.latest.url).toBe('ws://127.0.0.1:8001/sandbox');
    FakeWebSocket.latest.open();
    expect(JSON.parse(FakeWebSocket.latest.sent[0] ?? '{}')).toEqual({ type: 'auth', sessionId: 'sid', token: 'secret-token' });
    FakeWebSocket.latest.message({ type: 'ready' });
    await user.click(screen.getByRole('button', { name: 'seif status' }));
    expect(JSON.parse(FakeWebSocket.latest.sent[1] ?? '{}')).toMatchObject({ type: 'cmd', verb: 'status', args: [] });
    expect(document.body.textContent).not.toContain('secret-token');
  });

  it('mostra recusas de bootstrap e barra comandos fora da allowlist sem enviá-los', async () => {
    const user = userEvent.setup();
    const store = new ConnectionStore();
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response('', { status: 403 })));
    vi.stubGlobal('WebSocket', FakeWebSocket);
    render(<GraphPage store={store} />);
    await user.click(screen.getByRole('button', { name: 'Conectar' }));
    await user.click(screen.getByRole('button', { name: /Sandbox/ }));
    await user.click(screen.getByRole('button', { name: /^Conectar$/ }));
    expect(await screen.findByRole('alert')).toHaveTextContent('HTTP 403');
    const input = screen.getByLabelText('$');
    await user.type(input, 'rm -rf /{enter}');
    expect(await screen.findByRole('alert')).toHaveTextContent(/Comando não permitido/);
  });
});
