import { fireEvent, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { store } from '../api/session';
import { writePackage } from '../model/views';
import type { DirHandle } from '../model/views';
import { ExportTab } from './ExportTab';
import { connect, mockFetch, withClient } from '../test/helpers';

const digest = (c: string): string => 'sha256:' + c.repeat(64);
const indice = {
  schema: 'seif.view-app.v1', id: 'exemplo.app', version: 3, title: 'Views de exemplo', project: { ref: 'project:lcs:exemplo' },
  views: [{ path: 'views/visao-geral.view.yaml', digest: digest('a') }],
  source_types: [{ id: 'langchain-seif.project-graph.v2', version: '2.0.0', digest: digest('b'), proposal: 'source-types/langchain-seif.project-graph.v2.source-type.json' }],
};
const pacote = { digest: digest('c'), arquivos: [
  { caminho: 'seif-app.json', conteudo: JSON.stringify(indice) },
  { caminho: 'views/visao-geral.view.yaml', conteudo: 'id: visao-geral\n' },
  { caminho: 'source-types/langchain-seif.project-graph.v2.source-type.json', conteudo: '{}\n' },
] };

beforeEach(() => store.disconnect());
afterEach(() => { store.disconnect(); vi.unstubAllGlobals(); });

function pastaFalsa(existente: string[] = []) {
  const escritos: Record<string, string> = {};
  const criar = (prefixo: string): DirHandle => ({
    values: () => (async function* () { for (const n of prefixo === '' ? existente : []) yield n; })(),
    getDirectoryHandle: async (nome) => criar(`${prefixo}${nome}/`),
    getFileHandle: async (nome) => ({ createWritable: async () => { let texto = ''; return { write: async (d: string) => { texto += d; }, close: async () => { escritos[`${prefixo}${nome}`] = texto; } }; } }),
  });
  return { raiz: criar(''), escritos };
}

describe('exportar seif.view-app.v1', () => {
  it('monta o pacote pela API (versão escolhida) e mostra digest, views e source types exigidos', async () => {
    const user = userEvent.setup();
    const { calls } = mockFetch({ 'GET /api/projeto/views/pacote': { body: pacote } });
    connect({ observer: 'ob' });
    withClient(<ExportTab picker={undefined} />);
    const versao = screen.getByLabelText('Versão do pacote');
    fireEvent.change(versao, { target: { value: '3' } });
    expect(screen.getByTestId('export-command')).toHaveTextContent('--versao 3');
    await user.click(screen.getByRole('button', { name: 'Montar pacote' }));
    const resultado = await screen.findByTestId('export-result');
    expect(within(resultado).getByTestId('package-digest')).toHaveTextContent(digest('c'));
    expect(within(resultado).getByText('views/visao-geral.view.yaml')).toBeInTheDocument();
    expect(within(resultado).getByText('langchain-seif.project-graph.v2')).toBeInTheDocument();
    expect(within(resultado).getByText(/só proposta/)).toBeInTheDocument();
    expect(calls[0]).toMatchObject({ method: 'GET', path: '/api/projeto/views/pacote' });
    expect(calls[0].headers['X-Observer-Token']).toBe('ob');
    expect(screen.getByRole('button', { name: /Gravar o pacote numa pasta/ })).toBeDisabled(); // sem File System Access
  });

  it('a recusa do servidor (409) aparece como está, sem pacote', async () => {
    const user = userEvent.setup();
    mockFetch({ 'GET /api/projeto/views/pacote': { status: 409, body: { detail: { erro: { codigo: 'exportacao_recusada', mensagem: 'views/auditoria.view.yaml: declara exposição de evidências e está pendente de aceite local' } } } } });
    connect();
    withClient(<ExportTab picker={undefined} />);
    await user.click(screen.getByRole('button', { name: 'Montar pacote' }));
    expect(await screen.findByTestId('export-error')).toHaveTextContent('pendente de aceite local');
    expect(screen.queryByTestId('export-result')).toBeNull();
  });

  it('grava os arquivos na pasta escolhida, em subpastas, sem sobrescrever', async () => {
    const user = userEvent.setup();
    mockFetch({ 'GET /api/projeto/views/pacote': { body: pacote } });
    connect();
    const { raiz, escritos } = pastaFalsa();
    withClient(<ExportTab picker={async () => raiz} />);
    await user.click(screen.getByRole('button', { name: 'Montar pacote' }));
    await user.click(await screen.findByRole('button', { name: /Gravar o pacote numa pasta/ }));
    await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent('Pacote gravado'));
    expect(Object.keys(escritos).sort()).toEqual(['seif-app.json', 'source-types/langchain-seif.project-graph.v2.source-type.json', 'views/visao-geral.view.yaml']);
    await expect(writePackage(pacote.arquivos, pastaFalsa(['ja-existe.txt']).raiz)).rejects.toThrow('não está vazia');
    await expect(writePackage([{ caminho: '../fora.json', conteudo: '{}' }], pastaFalsa().raiz)).rejects.toThrow('caminho inválido');
  });
});
