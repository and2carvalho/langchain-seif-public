import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import App from './App';
import { store } from './api/session';
import { mockFetch, readRoutes } from './test/helpers';

beforeEach(() => store.disconnect());
afterEach(() => { store.disconnect(); window.history.replaceState({}, '', '/'); vi.unstubAllGlobals(); });

describe('Studio', () => {
  it('seleciona as rotas Home e Graph com conteúdo e link do Workstation pelo proxy local', () => {
    window.history.replaceState({}, '', '/home');
    const { unmount } = render(<App />);
    expect(screen.getByRole('heading', { name: 'Bem-vindo ao SEIF Runtime' })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /Abrir Workstation/ })).toHaveAttribute('href', '/open');
    unmount();
    window.history.replaceState({}, '', '/seif-graph');
    render(<App />);
    expect(screen.getByRole('heading', { name: 'SEIF CLI — Grafo Hierárquico' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /Sandbox/ })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Abrir Workstation ↗' })).toHaveAttribute('href', '/open');
  });

  it('antes de conectar não consulta nada', () => {
    const { fn } = mockFetch(readRoutes);
    render(<App />);
    expect(screen.getByText('Conecte-se à API do projeto')).toBeInTheDocument();
    expect(fn).not.toHaveBeenCalled();
  });

  it('recusa API fora do loopback com a mensagem e não consulta', async () => {
    const user = userEvent.setup();
    const { fn } = mockFetch(readRoutes);
    render(<App />);
    const api = screen.getByLabelText('API');
    await user.clear(api);
    await user.type(api, 'http://exemplo.com:8000');
    await user.click(screen.getByRole('button', { name: 'Conectar' }));
    expect(screen.getByRole('alert')).toHaveTextContent('loopback');
    expect(fn).not.toHaveBeenCalled();
  });

  it('recusa API remota que não consta na declaração, sem enviar o token', async () => {
    const user = userEvent.setup();
    const { calls } = mockFetch({
      'GET /api/rede-confiavel': { body: { api: ['https://studio.node.example.invalid:8443'], workstation: ['https://studio.node.example.invalid:10000'] } },
    });
    render(<App />);
    await user.clear(screen.getByLabelText('API'));
    await user.type(screen.getByLabelText('API'), 'https://evil.example:8443');
    await user.clear(screen.getByLabelText('Workstation'));
    await user.type(screen.getByLabelText('Workstation'), 'https://studio.node.example.invalid:10000');
    await user.type(screen.getByLabelText('Token do operador'), 'segredo-nao-enviar');
    await user.click(screen.getByRole('button', { name: 'Conectar' }));

    expect(await screen.findByRole('alert')).toHaveTextContent('declarada');
    expect(calls).toHaveLength(1);
    expect(calls[0]?.path).toBe('/api/rede-confiavel');
    expect(calls[0]?.headers['X-Operator-Token']).toBeUndefined();
    expect(calls[0]?.origin).toBe('https://evil.example:8443');
    expect(store.getState().connected).toBe(false);
  });

  it('consulta a lista sem token e envia credenciais só à API HTTPS declarada', async () => {
    const user = userEvent.setup();
    const api = 'https://studio.node.example.invalid:8443';
    const { calls } = mockFetch({
      ...readRoutes,
      'GET /api/rede-confiavel': { body: { api: [api], workstation: ['https://studio.node.example.invalid:10000'] } },
    });
    render(<App />);
    await user.clear(screen.getByLabelText('API'));
    await user.type(screen.getByLabelText('API'), api);
    await user.clear(screen.getByLabelText('Workstation'));
    await user.type(screen.getByLabelText('Workstation'), 'https://studio.node.example.invalid:10000');
    await user.type(screen.getByLabelText('Token do observador'), 'segredo-observador-remoto');
    await user.click(screen.getByRole('button', { name: 'Conectar' }));

    expect(await screen.findByTestId('tree')).toBeInTheDocument();
    const descoberta = calls.find((call) => call.path === '/api/rede-confiavel');
    expect(descoberta?.headers['X-Observer-Token']).toBeUndefined();
    expect(calls.filter((call) => call.path !== '/api/rede-confiavel').every((call) => call.origin === api)).toBe(true);
    expect(calls.filter((call) => call.path !== '/api/rede-confiavel').every((call) => call.headers['X-Observer-Token'] === 'segredo-observador-remoto')).toBe(true);
  });

  it('conecta, lê descritor e grafo com o observador e mostra explorador, inspector e validação', async () => {
    const user = userEvent.setup();
    const { calls } = mockFetch(readRoutes);
    const setItem = vi.spyOn(Storage.prototype, 'setItem');
    render(<App />);
    await user.type(screen.getByLabelText('Token do observador'), 'segredo-observador');
    await user.type(screen.getByLabelText('Token do operador'), 'segredo-operador');
    await user.click(screen.getByRole('button', { name: 'Conectar' }));

    expect(await screen.findByTestId('tree')).toBeInTheDocument();
    expect(screen.getByTestId('breadcrumb')).toHaveTextContent('exemplo');
    expect(screen.getByTestId('inspector-id')).toHaveTextContent('lcs:exemplo/project/exemplo');
    await waitFor(() => expect(screen.getByText(/Projeto: exemplo/)).toBeInTheDocument());

    const leituras = calls.filter((c) => c.method === 'GET').map((c) => c.path).sort();
    expect(leituras).toEqual(['/api/projeto/descritor', '/api/projeto/grafo']);
    for (const c of calls) {
      expect(c.headers['X-Observer-Token']).toBe('segredo-observador'); // leitura usa o papel mais fraco
      expect(c.headers['X-Operator-Token']).toBeUndefined();
      expect(c.credentials).toBe('omit');
    }
    // tokens: nem em storage, nem em cookie, nem na tela
    expect(setItem).not.toHaveBeenCalled();
    expect(document.cookie).toBe('');
    expect(document.body.textContent).not.toContain('segredo-');
    expect(window.location.search).toBe('');

    // validação do descritor: aceite pendente com o comando
    const validacao = screen.getByTestId('tab-validacao');
    expect(within(validacao).getByTestId('accept-command')).toHaveTextContent('views/auditoria.view.yaml');
  });

  it('desconectar apaga os tokens da memória', async () => {
    const user = userEvent.setup();
    mockFetch(readRoutes);
    render(<App />);
    await user.type(screen.getByLabelText('Token do operador'), 'segredo-operador');
    await user.click(screen.getByRole('button', { name: 'Conectar' }));
    await screen.findByTestId('tree');
    expect(store.credentials()).toEqual({ operator: 'segredo-operador' });
    await user.click(screen.getByRole('button', { name: 'Desconectar' }));
    expect(store.credentials()).toEqual({});
    expect(screen.getByText('Conecte-se à API do projeto')).toBeInTheDocument();
  });

  it('navega pelo inspector entre perspectivas e abre as abas Views e Exportar', async () => {
    const user = userEvent.setup();
    mockFetch(readRoutes);
    render(<App />);
    await user.click(screen.getByRole('button', { name: 'Conectar' }));
    await screen.findByTestId('tree');
    await user.click(within(screen.getByTestId('cards')).getByRole('button', { name: /atendimento/ }));
    expect(screen.getByTestId('inspector-id')).toHaveTextContent('lcs:exemplo/team/atendimento');
    // o toolkit só existe na perspectiva de ferramentas: o inspector leva até lá
    await user.click(within(screen.getByTestId('relations')).getByRole('button', { name: 'atendimento-basico' }));
    expect(screen.getByTestId('inspector-id')).toHaveTextContent('lcs:exemplo/toolkit/atendimento-basico');
    expect(screen.getByLabelText('Perspectiva')).toHaveValue('ferramentas');
    await user.click(screen.getByRole('tab', { name: 'Views' }));
    expect(screen.getByTestId('views-tab')).toBeInTheDocument();
    await user.click(screen.getByRole('tab', { name: 'Exportar' }));
    expect(screen.getByTestId('export-tab')).toBeInTheDocument();
  });

  it('release: sem rota HTTP, fica indisponível com o motivo e o comando', async () => {
    const user = userEvent.setup();
    mockFetch(readRoutes);
    render(<App />);
    await user.click(screen.getByRole('button', { name: 'Conectar' }));
    await screen.findByTestId('tree');
    await user.click(screen.getByRole('tab', { name: 'Build / Release' }));
    const build = screen.getByTestId('tab-build');
    expect(within(build).getByRole('button', { name: 'Construir release' })).toBeDisabled();
    expect(build).toHaveTextContent('construir release não tem rota HTTP');
    expect(build).toHaveTextContent('langchain-seif release construir --equipe 1');
  });
});
