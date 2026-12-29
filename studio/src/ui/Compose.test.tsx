import { screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { store } from '../api/session';
import { ABSENT_ROUTES, ACTIONS, GAPS, operationAvailability } from '../model/actions';
import { buildIndex } from '../model/explorer';
import { ComposeTab } from './Compose';
import { connect, descriptor, mockFetch, nodeOf, withClient } from '../test/helpers';
import type { ProjectDescriptor } from '../api/types';

const index = buildIndex({ nodes: [], edges: [] });
const comPendencia: ProjectDescriptor = { ...descriptor, aceites: { pendentes: ['liberacoes.yaml', 'views/auditoria.view.yaml'] } };

beforeEach(() => store.disconnect());
afterEach(() => { store.disconnect(); vi.unstubAllGlobals(); });

describe('composição pelos serviços oficiais', () => {
  it('tool: revisa o diff antes de aplicar e envia só o campo mudado, com o token do operador', async () => {
    const user = userEvent.setup();
    const { calls } = mockFetch({
      'GET /api/comandos/3': { body: { id: 3, nome: 'registrar_nota', liberacao: 'liberado', efeito: 'write', aprovacao: 'humana' } },
      'PATCH /api/comandos/3': { body: { id: 3, liberacao: 'bloqueado' } },
    });
    connect({ operator: 'op-secreto' });
    const tool = nodeOf('tool', 'registrar_nota');
    withClient(<ComposeTab node={tool} index={index} descriptor={descriptor} />);
    const form = await screen.findByRole('form', { name: 'Liberação e classificação da tool' });
    await waitFor(() => expect(within(form).getByLabelText('Liberação')).toHaveValue('liberado'));
    expect(within(form).getByRole('button', { name: 'Revisar mudanças' })).toBeDisabled(); // nada mudou
    await user.selectOptions(within(form).getByLabelText('Liberação'), 'bloqueado');
    await user.click(within(form).getByRole('button', { name: 'Revisar mudanças' }));
    const diff = within(screen.getByTestId('review')).getByTestId('diff');
    expect(diff).toHaveTextContent('liberacao');
    expect(diff).toHaveTextContent('liberado');
    expect(diff).toHaveTextContent('bloqueado');
    expect(calls.filter((c) => c.method === 'PATCH')).toHaveLength(0); // revisar não escreve
    await user.click(screen.getByRole('button', { name: 'Confirmar e aplicar' }));
    await screen.findByTestId('applied');
    const patch = calls.find((c) => c.method === 'PATCH')!;
    expect(patch.path).toBe('/api/comandos/3');
    expect(patch.body).toEqual({ liberacao: 'bloqueado' });
    expect(patch.headers['X-Operator-Token']).toBe('op-secreto');
    expect(patch.credentials).toBe('omit');
  });

  it('muda o efeito: marca efeito_classificado e mostra o 409 de arquivo pendente com a saída para o terminal', async () => {
    const user = userEvent.setup();
    const { calls } = mockFetch({
      'GET /api/comandos/3': { body: { id: 3, liberacao: 'liberado', efeito: 'write' } },
      'PATCH /api/comandos/3': { status: 409, body: { detail: { mensagem: 'Há arquivos de segurança pendentes de aceite local.' } } },
    });
    connect();
    withClient(<ComposeTab node={nodeOf('tool', 'registrar_nota')} index={index} descriptor={comPendencia} />);
    const form = await screen.findByRole('form', { name: 'Liberação e classificação da tool' });
    await waitFor(() => expect(within(form).getByLabelText('Efeito')).toHaveValue('write'));
    await user.selectOptions(within(form).getByLabelText('Efeito'), 'read');
    await user.click(within(form).getByRole('button', { name: 'Revisar mudanças' }));
    await user.click(screen.getByRole('button', { name: 'Confirmar e aplicar' }));
    const erro = await screen.findByTestId('write-error');
    expect(erro).toHaveTextContent('HTTP 409');
    expect(erro).toHaveTextContent('aceite-o no terminal');
    expect(calls.find((c) => c.method === 'PATCH')!.body).toEqual({ efeito: 'read', efeito_classificado: true });
  });

  it('mostra o estado de aceite local e o comando, sem aceitar nada', async () => {
    mockFetch({});
    connect();
    withClient(<ComposeTab node={nodeOf('team', 'atendimento')} index={index} descriptor={comPendencia} />);
    const comandos = (await screen.findAllByTestId('accept-command')).map((c) => c.textContent);
    expect(comandos).toEqual([
      'langchain-seif projeto aceitar --arquivo liberacoes.yaml --motivo "<motivo da revisão>"',
      'langchain-seif projeto aceitar --arquivo views/auditoria.view.yaml --motivo "<motivo da revisão>"',
    ]);
    expect(screen.queryByRole('button', { name: /aceitar/i })).toBeNull();
  });

  it('sem pendência o aceite está em dia', () => {
    connect();
    withClient(<ComposeTab node={nodeOf('team', 'atendimento')} index={index} descriptor={{ ...descriptor, aceites: { pendentes: [] } }} />);
    expect(screen.getByTestId('acceptance-ok')).toBeInTheDocument();
  });

  it('sem token de operador a escrita fica indisponível com o motivo, sem botão ativo', async () => {
    mockFetch({ 'GET /api/equipes/1': { body: { id: 1, nome: 'atendimento', descricao: '' } } });
    connect({ observer: 'so-leitura' });
    withClient(<ComposeTab node={nodeOf('team', 'atendimento')} index={index} descriptor={descriptor} />);
    const form = await screen.findByRole('form', { name: 'Editar equipe' });
    expect(within(form).getByTestId('unavailable')).toHaveTextContent('Precisa do token de operador');
    expect(within(form).getByLabelText('Nome')).toBeDisabled();
    expect(within(form).getByRole('button', { name: 'Revisar mudanças' })).toBeDisabled();
  });

  it('operação que a API não declara fica indisponível', () => {
    connect();
    const semOp = { ...descriptor, operations: descriptor.operations.filter((o) => o.id !== 'equipe.atualizar') };
    expect(operationAvailability(semOp, 'equipe.atualizar', { operator: 'x' })).toEqual({ available: false, reason: 'A API não declara a operação equipe.atualizar.' });
    const marcada = { ...descriptor, operations: descriptor.operations.map((o) => (o.id === 'equipe.atualizar' ? { ...o, availability: 'unavailable' as const, reason_code: 'READ_ONLY' } : o)) };
    expect(operationAvailability(marcada, 'equipe.atualizar', { operator: 'x' }).reason).toContain('READ_ONLY');
    expect(operationAvailability(undefined, 'x', {}).available).toBe(false);
  });

  it('agente: só criar objetivo; editar agente e construir release são lacunas com motivo e comando', () => {
    mockFetch({});
    connect();
    const { unmount } = withClient(<ComposeTab node={nodeOf('agent', 'atendente')} index={index} descriptor={descriptor} />);
    expect(screen.getByRole('form', { name: 'Novo objetivo do agente' })).toBeInTheDocument();
    const lacuna = screen.getByTestId('gap-agente.atualizar');
    expect(lacuna).toHaveTextContent('Indisponível: A API só cria agentes');
    expect(within(lacuna).queryByRole('button')).toBeNull();
    unmount();
    withClient(<ComposeTab node={nodeOf('team', 'atendimento')} index={index} descriptor={descriptor} />);
    expect(screen.getByTestId('gap-release.construir')).toHaveTextContent('langchain-seif release construir --equipe 1');
  });

  it('criar objetivo: o diff é de criação e o corpo vai para a rota do agente', async () => {
    const user = userEvent.setup();
    const { calls } = mockFetch({ 'POST /api/agentes/1/objetivos': { status: 201, body: { id: 9, nome: 'triagem' } } });
    connect();
    withClient(<ComposeTab node={nodeOf('agent', 'atendente')} index={index} descriptor={descriptor} />);
    const form = screen.getByRole('form', { name: 'Novo objetivo do agente' });
    expect(within(form).getByRole('button', { name: 'Revisar mudanças' })).toBeDisabled();
    await user.type(within(form).getByLabelText(/Nome/), 'triagem');
    await user.click(within(form).getByRole('button', { name: 'Revisar mudanças' }));
    expect(within(screen.getByTestId('review')).getByTestId('diff')).toHaveTextContent('triagem');
    await user.click(screen.getByRole('button', { name: 'Confirmar e aplicar' }));
    await screen.findByTestId('applied');
    expect(calls.find((c) => c.method === 'POST')).toMatchObject({ path: '/api/agentes/1/objetivos', body: { nome: 'triagem' } });
  });
});

describe('o que as ações usam existe no OpenAPI gerado', () => {
  const openapi = JSON.parse(readFileSync(resolve(process.cwd(), '../docs/openapi.json'), 'utf-8')) as { paths: Record<string, Record<string, unknown>> };

  it('cada ação aponta para uma rota e um método reais, e para uma operação declarada no descritor', () => {
    for (const a of ACTIONS) {
      expect(openapi.paths[a.path], a.id).toBeDefined();
      expect(openapi.paths[a.path][a.method.toLowerCase()], a.id).toBeDefined();
      const op = descriptor.operations.find((o) => o.id === a.operationId);
      expect(op, a.operationId).toBeDefined();
      expect(op!.surface).toBe(`${a.method} ${a.path}`);
    }
  });

  it('cada lacuna continua sendo lacuna: a rota que faltaria não existe', () => {
    for (const { gap, path, method } of ABSENT_ROUTES) {
      expect(GAPS.some((g) => g.id === gap)).toBe(true);
      expect(openapi.paths[path]?.[method], `${method} ${path} passou a existir: ofereça a ação no Studio`).toBeUndefined();
    }
    expect(openapi.paths['/api/agentes']).toHaveProperty('post');
    expect(openapi.paths['/api/agentes/{agente_id}']).not.toHaveProperty('put');
  });
});
