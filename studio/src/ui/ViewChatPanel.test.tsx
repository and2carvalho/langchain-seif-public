import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, it, vi } from 'vitest';
import App from '../App';
import { ConnectionStore } from '../api/session';
import { readRoutes } from '../test/helpers';
import { ViewChatPanel } from './ViewChatPanel';

const PLAN = {
  schema: 'seif.boot-plan.v1',
  adapter: { id: 'opencode', model_env: 'OPENCODE_MODEL' },
  context: { source: 'seif.agent-context.v1', bootstrap_profile: 'standard', role: 'executor' },
  views: [
    { surface: 'studio', view_id: '/home', adapter: 'opencode', context_profile: 'minimal', prompt: 'prompts/studio-home.md' },
    { surface: 'studio', view_id: '/', adapter: 'opencode', context_profile: 'standard', prompt: 'prompts/studio-workspace.md' },
  ],
};

afterEach(() => {
  window.history.replaceState({}, '', '/');
  vi.unstubAllGlobals();
});

describe('Studio ViewChatPanel', () => {
  it('aparece recolhido em /home, /seif-graph e / com o view_id correspondente', () => {
    const store = new ConnectionStore();
    window.history.replaceState({}, '', '/home');
    const { unmount } = render(<App store={store} />);
    expect(screen.getByRole('button', { name: /Chat da view/ })).toHaveTextContent('/home');
    expect(screen.getByRole('button', { name: /Chat da view/ })).toHaveAttribute('aria-expanded', 'false');
    unmount();

    window.history.replaceState({}, '', '/seif-graph');
    const g = render(<App store={store} />);
    expect(screen.getByRole('button', { name: /Chat da view/ })).toHaveTextContent('/seif-graph');
    g.unmount();

    window.history.replaceState({}, '', '/');
    render(<App store={store} />);
    expect(screen.getByRole('button', { name: /Chat da view/ })).toHaveTextContent('/');
  });

  it('mostra abordagem declarada, fallback sem abordagem e streaming SSE autenticado', async () => {
    const user = userEvent.setup();
    const store = new ConnectionStore();
    store.connect({ apiBase: 'http://127.0.0.1:8000', workstationOrigin: 'http://127.0.0.1:5173', credentials: { operator: 'op-secret' } });

    const sseBody = new ReadableStream<Uint8Array>({
      start(controller) {
        const enc = new TextEncoder();
        controller.enqueue(enc.encode('data: {"type":"server.connected"}\n\n'));
        controller.enqueue(enc.encode('data: {"type":"session.text.delta","data":{"assistantMessageID":"m1","delta":"Resposta "}}\n\n'));
        controller.enqueue(enc.encode('data: {"type":"session.text.ended","data":{"assistantMessageID":"m1","text":"Resposta completa"}}\n\n'));
        controller.enqueue(enc.encode('data: {"type":"session.execution.succeeded"}\n\n'));
        controller.close();
      },
    });

    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = new URL(String(input));
      const hdrs = (init?.headers ?? {}) as Record<string, string>;
      expect(hdrs['X-Operator-Token']).toBe('op-secret');
      if (url.pathname === '/api/boot/plan') {
        return new Response(JSON.stringify(PLAN), { status: 200 });
      }
      if (url.pathname === '/api/chat/status') {
        return new Response(JSON.stringify({ available: true }), { status: 200 });
      }
      if (url.pathname === '/api/chat/sessions') {
        return new Response(JSON.stringify({
          session: { id: 'ses_studio_1', title: 'seif:studio:/home' },
          approach: { surface: 'studio', view_id: '/home', declared: true, adapter: 'opencode', context_profile: 'minimal' },
        }), { status: 200 });
      }
      if (url.pathname === '/api/chat/sessions/ses_studio_1/messages') {
        return new Response(JSON.stringify({ data: { id: 'msg_1' } }), { status: 200 });
      }
      if (url.pathname === '/api/chat/events') {
        return new Response(sseBody, { status: 200, headers: { 'Content-Type': 'text/event-stream' } });
      }
      const fallback = (readRoutes as Record<string, { body: unknown }>)[`GET ${url.pathname}`];
      return new Response(JSON.stringify(fallback?.body ?? {}), { status: fallback ? 200 : 404 });
    });
    vi.stubGlobal('fetch', fetchMock);

    const { rerender } = render(<ViewChatPanel viewId="/home" store={store} />);
    await user.click(screen.getByRole('button', { name: /Chat da view/ }));
    expect(await screen.findByText('prompt: prompts/studio-home.md')).toBeInTheDocument();

    await user.type(screen.getByLabelText('Mensagem para o adapter'), 'oi studio');
    await user.click(screen.getByRole('button', { name: 'Enviar' }));

    await waitFor(() => expect(screen.getByText('Resposta completa')).toBeInTheDocument());

    // Muda para view sem abordagem declarada (/seif-graph no PLAN de teste)
    rerender(<ViewChatPanel viewId="/seif-graph" store={store} />);
    expect(await screen.findByText('sem abordagem para esta view')).toBeInTheDocument();
    expect(screen.getByText(/Herança do topo/)).toBeInTheDocument();
  });

  it('mostra chat indisponivel quando desconectado ou sem OpenCode', async () => {
    const user = userEvent.setup();
    const store = new ConnectionStore();
    render(<ViewChatPanel viewId="/" store={store} />);
    await user.click(screen.getByRole('button', { name: /Chat da view/ }));
    expect(screen.getByRole('status')).toHaveTextContent('chat indisponível');
    expect(screen.getByLabelText('Mensagem para o adapter')).toBeDisabled();
  });
});
