import { act, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { store } from '../api/session';
import { EMBED_SCHEMA } from '../embed/protocol';
import { ViewsTab } from './ViewsTab';
import { connect, descriptor, mockFetch, withClient } from '../test/helpers';
import type { ViewManifest } from '../api/types';

const ORIGEM = 'http://127.0.0.1:5173';
const visaoGeral = descriptor.views!.find((v) => v.id === 'visao-geral')!;
const auditoria = descriptor.views!.find((v) => v.id === 'auditoria')!;

beforeEach(() => store.disconnect());
afterEach(() => { store.disconnect(); vi.unstubAllGlobals(); });

function abrir(canWrite = true) {
  withClient(<ViewsTab descriptor={descriptor} workstationOrigin={ORIGEM} canWrite={canWrite} />);
}

async function abrirDesigner(user: ReturnType<typeof userEvent.setup>, titulo: string) {
  await user.click(screen.getByRole('button', { name: titulo }));
  await user.click(screen.getByRole('button', { name: 'Abrir o designer do Workstation' }));
  const iframe = screen.getByTestId('embed-frame') as HTMLIFrameElement;
  const enviada = vi.spyOn(iframe.contentWindow!, 'postMessage').mockImplementation(() => undefined);
  const dizer = (data: unknown, origin = ORIGEM, source: unknown = iframe.contentWindow) =>
    act(() => { window.dispatchEvent(new MessageEvent('message', { data, origin, source: source as MessageEventSource | null })); });
  return { iframe, enviada, dizer };
}

describe('aba Views', () => {
  it('lista as views do descritor, com versão, digest, e marca a que exige aceite e está pendente', () => {
    connect();
    abrir();
    expect(screen.getByText('Visão geral do atendimento')).toBeInTheDocument();
    const item = screen.getByRole('button', { name: 'Auditoria com evidências' }).closest('li')!;
    expect(within(item).getByText('exige aceite')).toBeInTheDocument();
    expect(within(item).getByTestId('view-pending')).toBeInTheDocument();
    const outra = screen.getByRole('button', { name: 'Visão geral do atendimento' }).closest('li')!;
    expect(within(outra).queryByText('exige aceite')).toBeNull();
    expect(within(outra).queryByTestId('view-pending')).toBeNull();
    expect(within(outra).getByText(/sha256:/)).toBeInTheDocument();
  });

  it('carrega a view no designer embutido só depois do ready e recebe o exportado', async () => {
    const user = userEvent.setup();
    connect();
    abrir();
    const { iframe, enviada, dizer } = await abrirDesigner(user, 'Visão geral do atendimento');
    expect(iframe.getAttribute('src')).toBe(`${ORIGEM}/?embed=design`);
    expect(enviada).not.toHaveBeenCalled();
    dizer({ schema: EMBED_SCHEMA, type: 'ready' });
    expect(enviada).toHaveBeenCalledWith({ schema: EMBED_SCHEMA, type: 'load', manifest: visaoGeral.manifesto }, ORIGEM);
    // outra origem tentando entregar um "exported": ignorado, nada aparece para salvar
    dizer({ schema: EMBED_SCHEMA, type: 'exported', manifest: { ...visaoGeral.manifesto!, version: 2 } }, 'http://127.0.0.1:6666');
    expect(screen.queryByTestId('savebox')).toBeNull();
    expect(screen.getByTestId('embed-ignored')).toHaveTextContent('1');
  });

  it('exportado pelo designer: mostra o diff contra a view salva e grava pelo PUT com o digest lido', async () => {
    const user = userEvent.setup();
    const { calls } = mockFetch({
      'PUT /api/projeto/views/visao-geral': (call) => ({ body: { id: 'visao-geral', arquivo: 'views/visao-geral.view.yaml', digest: 'sha256:' + 'b'.repeat(64), digest_anterior: visaoGeral.digest, versao: (call.body as { manifesto: ViewManifest }).manifesto.version, aceite_local: false, aceite_pendente: false, comando_de_aceite: null } }),
    });
    connect({ operator: 'op-secreto' });
    abrir();
    const { dizer } = await abrirDesigner(user, 'Visão geral do atendimento');
    dizer({ schema: EMBED_SCHEMA, type: 'ready' });
    const novo: ViewManifest = { ...visaoGeral.manifesto!, version: 2, title: 'Visão geral v2' };
    dizer({ schema: EMBED_SCHEMA, type: 'exported', manifest: novo, digest: 'sha256:' + 'c'.repeat(64) });
    const caixa = screen.getByTestId('savebox');
    const diff = within(caixa).getByTestId('diff');
    expect(diff).toHaveTextContent('version');
    expect(diff).toHaveTextContent('Visão geral v2');
    await user.click(within(caixa).getByRole('button', { name: 'Salvar no projeto' }));
    const resultado = await screen.findByTestId('save-result');
    expect(resultado).toHaveTextContent('views/visao-geral.view.yaml');
    expect(resultado).toHaveTextContent('não precisa de aceite');
    const put = calls.find((c) => c.method === 'PUT')!;
    expect(put.body).toEqual({ manifesto: novo, digest_esperado: visaoGeral.digest });
    expect(put.headers['X-Operator-Token']).toBe('op-secreto');
  });

  it('view com exposição de evidências: depois de salvar mostra o comando de aceite e não aceita', async () => {
    const user = userEvent.setup();
    mockFetch({
      'PUT /api/projeto/views/auditoria': { body: { id: 'auditoria', arquivo: 'views/auditoria.view.yaml', digest: 'sha256:' + 'd'.repeat(64), digest_anterior: auditoria.digest, versao: 2, aceite_local: true, aceite_pendente: true, comando_de_aceite: 'langchain-seif projeto aceitar --arquivo views/auditoria.view.yaml --motivo "<motivo>"' } },
    });
    connect();
    abrir();
    const { dizer } = await abrirDesigner(user, 'Auditoria com evidências');
    dizer({ schema: EMBED_SCHEMA, type: 'ready' });
    dizer({ schema: EMBED_SCHEMA, type: 'exported', manifest: { ...auditoria.manifesto!, version: 2 } });
    await user.click(screen.getByRole('button', { name: 'Salvar no projeto' }));
    const resultado = await screen.findByTestId('save-result');
    expect(resultado).toHaveTextContent('pendente de aceite local');
    expect(screen.getByTestId('save-accept-command')).toHaveTextContent('langchain-seif projeto aceitar --arquivo views/auditoria.view.yaml --motivo "<motivo da revisão>"');
    expect(screen.queryByRole('button', { name: /^aceitar/i })).toBeNull();
  });

  it('erro de validação do servidor aparece com os códigos da spec', async () => {
    const user = userEvent.setup();
    mockFetch({ 'PUT /api/projeto/views/visao-geral': { status: 422, body: { detail: { erro: { codigo: 'view_invalida', mensagem: 'R7 painel', violacoes: [{ codigo: 'R7', caminho: 'panels[1].options.content', mensagem: 'URL ou esquema perigoso' }] } } } } });
    connect();
    abrir();
    const { dizer } = await abrirDesigner(user, 'Visão geral do atendimento');
    dizer({ schema: EMBED_SCHEMA, type: 'ready' });
    dizer({ schema: EMBED_SCHEMA, type: 'exported', manifest: { ...visaoGeral.manifesto!, version: 3 } });
    await user.click(screen.getByRole('button', { name: 'Salvar no projeto' }));
    const erro = await screen.findByTestId('save-error');
    expect(erro).toHaveTextContent('HTTP 422');
    expect(erro).toHaveTextContent('R7');
    expect(erro).toHaveTextContent('panels[1].options.content');
  });

  it('sem token de operador não salva e diz o motivo', async () => {
    const user = userEvent.setup();
    connect({ observer: 'ob' });
    abrir(false);
    const { dizer } = await abrirDesigner(user, 'Visão geral do atendimento');
    dizer({ schema: EMBED_SCHEMA, type: 'ready' });
    dizer({ schema: EMBED_SCHEMA, type: 'exported', manifest: { ...visaoGeral.manifesto!, version: 2 } });
    expect(screen.getByRole('button', { name: 'Salvar no projeto' })).toBeDisabled();
    expect(screen.getByRole('note')).toHaveTextContent(/precisa do token de operador/i);
  });

  it('nova view: valida o id, parte de um modelo mínimo e manda null como digest esperado', async () => {
    const user = userEvent.setup();
    const { calls } = mockFetch({ 'PUT /api/projeto/views/nova': { body: { id: 'nova', arquivo: 'views/nova.view.yaml', digest: 'sha256:' + 'e'.repeat(64), digest_anterior: null, versao: 1, aceite_local: false, aceite_pendente: false, comando_de_aceite: null } } });
    connect();
    abrir();
    const form = screen.getByRole('heading', { name: 'Nova view' }).closest('form')!;
    await user.type(within(form).getByLabelText('Id'), 'Nova Maiuscula');
    expect(within(form).getByRole('button', { name: 'Começar' })).toBeDisabled();
    await user.clear(within(form).getByLabelText('Id'));
    await user.type(within(form).getByLabelText('Id'), 'visao-geral'); // já existe
    expect(within(form).getByRole('button', { name: 'Começar' })).toBeDisabled();
    await user.clear(within(form).getByLabelText('Id'));
    await user.type(within(form).getByLabelText('Id'), 'nova');
    await user.type(within(form).getByLabelText('Título'), 'Nova view');
    await user.click(within(form).getByRole('button', { name: 'Começar' }));
    await user.click(screen.getByRole('button', { name: 'Abrir o designer do Workstation' }));
    const iframe = screen.getByTestId('embed-frame') as HTMLIFrameElement;
    const enviada = vi.spyOn(iframe.contentWindow!, 'postMessage').mockImplementation(() => undefined);
    act(() => { window.dispatchEvent(new MessageEvent('message', { data: { schema: EMBED_SCHEMA, type: 'ready' }, origin: ORIGEM, source: iframe.contentWindow })); });
    const carregado = (enviada.mock.calls[0][0] as { manifest: ViewManifest }).manifest;
    expect(carregado).toMatchObject({ id: 'nova', title: 'Nova view', version: 1, project: { ref: 'project:lcs:exemplo' } });
    act(() => { window.dispatchEvent(new MessageEvent('message', { data: { schema: EMBED_SCHEMA, type: 'exported', manifest: carregado }, origin: ORIGEM, source: iframe.contentWindow })); });
    await user.click(screen.getByRole('button', { name: 'Salvar no projeto' }));
    await waitFor(() => expect(calls.some((c) => c.method === 'PUT')).toBe(true));
    expect(calls.find((c) => c.method === 'PUT')!.body).toEqual({ manifesto: carregado, digest_esperado: null });
  });
});
