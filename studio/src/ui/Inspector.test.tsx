import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { describe, expect, it, vi } from 'vitest';
import { buildIndex } from '../model/explorer';
import { Inspector } from './Inspector';
import { descriptor, graph, withClient } from '../test/helpers';

const index = buildIndex(graph);
const id = (kind: string, nome: string) => graph.nodes.find((n) => n.kind === kind && n.rotulo === nome)!.id;

describe('inspector', () => {
  it('mostra identidade lcs, db_id como informativo, atributos e as relações com a origem', () => {
    const onNavigate = vi.fn();
    render(<Inspector index={index} nodeId={id('tool', 'registrar_nota')} descriptor={descriptor} onNavigate={onNavigate} onPreflight={vi.fn()} />);
    expect(screen.getByTestId('inspector-id')).toHaveTextContent('lcs:exemplo/tool/registrar_nota');
    expect(screen.getByText(/informativo: muda se o banco for recriado/)).toBeInTheDocument();
    expect(within(screen.getByTestId('contract')).getByText('write')).toBeInTheDocument();
    expect(screen.getByText('Executor').nextSibling).toHaveTextContent('python');
    expect(within(screen.getByTestId('relations')).getAllByText(/^db:/).length).toBeGreaterThan(0);
  });

  it('o recurso compartilhado lista cada perspectiva e cada pai uma vez e navega por eles', async () => {
    const user = userEvent.setup();
    const onNavigate = vi.fn();
    render(<Inspector index={index} nodeId={id('tool', 'consultar_pedido')} descriptor={descriptor} onNavigate={onNavigate} onPreflight={vi.fn()} />);
    const onde = within(screen.getByTestId('occurrences'));
    expect(onde.getByText('Composição:')).toBeInTheDocument();
    expect(onde.getByText('Ferramentas:')).toBeInTheDocument();
    await user.click(onde.getByRole('button', { name: 'pedidos' }));
    expect(onNavigate).toHaveBeenCalledWith('lcs:exemplo/source/pedidos');
  });

  it('contrato da tool: digest ausente aparece como UNKNOWN, nunca preenchido', () => {
    render(<Inspector index={index} nodeId={id('tool', 'saude') + '#contrato'} descriptor={descriptor} onNavigate={vi.fn()} onPreflight={vi.fn()} />);
    const contrato = within(screen.getByTestId('contract'));
    expect(contrato.getAllByText('UNKNOWN').length).toBeGreaterThanOrEqual(1);
    expect(contrato.getByText('read')).toBeInTheDocument();
    expect(screen.getByTestId('inspector-id')).toHaveTextContent('lcs:exemplo/tool/saude');
  });

  it('agente tem aba de pré-flight; objetivos vêm do descritor', async () => {
    const user = userEvent.setup();
    const onNavigate = vi.fn();
    withClient(<Inspector index={index} nodeId={id('agent', 'atendente')} descriptor={descriptor} onNavigate={onNavigate} onPreflight={vi.fn()} />);
    expect(screen.getByRole('tab', { name: 'Pré-flight' })).toBeInTheDocument();
    await user.click(within(screen.getByText('Objetivos declarados').closest('section')!).getByRole('button', { name: 'responder' }));
    expect(onNavigate).toHaveBeenCalledWith('lcs:exemplo/objective/atendimento:atendimento:responder');
  });

  it('sem seleção, pede uma', () => {
    render(<Inspector index={index} nodeId={undefined} descriptor={descriptor} onNavigate={vi.fn()} onPreflight={vi.fn()} />);
    expect(screen.getByText(/Selecione um recurso/)).toBeInTheDocument();
  });
});
