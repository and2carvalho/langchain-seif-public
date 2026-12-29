import { render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { useState } from 'react';
import { describe, expect, it } from 'vitest';
import { PERSPECTIVES, buildIndex } from '../model/explorer';
import { Breadcrumb, Cards, Controls, Tree } from './Explorer';
import type { ExplorerState } from './Explorer';
import { graph } from '../test/helpers';

const index = buildIndex(graph);
const raiz = graph.nodes.find((n) => n.kind === 'project')!.id;

function Harness({ inicial }: { inicial?: Partial<ExplorerState> }) {
  const [state, setState] = useState<ExplorerState>({ perspective: 'composicao', level: PERSPECTIVES[0].levels.length - 1, expanded: new Set([raiz]), path: [raiz], ...inicial });
  return (
    <>
      <Controls state={state} onChange={setState} />
      <Breadcrumb index={index} path={state.path} onSelect={(path) => setState({ ...state, path })} />
      <Tree index={index} state={state} onChange={setState} />
      <Cards index={index} state={state} onChange={setState} />
    </>
  );
}

describe('explorador', () => {
  it('mostra a árvore do projeto com ids lcs e desce pelos cartões, com breadcrumb', async () => {
    const user = userEvent.setup();
    render(<Harness />);
    expect(screen.getByTestId('breadcrumb')).toHaveTextContent('exemplo');
    // o projeto tem a equipe como filho
    await user.click(within(screen.getByTestId('cards')).getByRole('button', { name: /atendimento/ }));
    expect(screen.getByTestId('breadcrumb')).toHaveTextContent('exemplo › atendimento');
    await user.click(within(screen.getByTestId('cards')).getByRole('button', { name: /atendente/ }));
    await user.click(within(screen.getByTestId('cards')).getByRole('button', { name: /responder/ }));
    expect(screen.getByTestId('breadcrumb')).toHaveTextContent('exemplo › atendimento › atendente › responder');
    const cartoes = within(screen.getByTestId('cards'));
    expect(cartoes.getByRole('region', { name: 'Tool' })).toBeInTheDocument();
    expect(cartoes.getByRole('region', { name: 'Perfil' })).toBeInTheDocument();
    expect(cartoes.getByRole('region', { name: 'Contexto' })).toBeInTheDocument();
    // volta pelo breadcrumb
    await user.click(within(screen.getByTestId('breadcrumb')).getByRole('button', { name: 'atendimento' }));
    expect(screen.getByTestId('breadcrumb')).toHaveTextContent(/^exemplo › atendimento$/);
  });

  it('a granularidade esconde os níveis mais finos', async () => {
    const user = userEvent.setup();
    render(<Harness inicial={{ expanded: new Set() }} />);
    const arvore = screen.getByTestId('tree');
    await user.click(screen.getByRole('button', { name: 'Expandir' }));
    expect(within(arvore).getAllByRole('treeitem').map((l) => l.getAttribute('data-resource'))).toContain('lcs:exemplo/team/atendimento');
    await user.click(screen.getByRole('button', { name: 'Projeto' }));
    expect(within(arvore).getAllByRole('treeitem')).toHaveLength(1);
    expect(screen.getByTestId('tree-count')).toHaveTextContent('1 recurso(s) único(s) em 1 linha(s)');
  });

  it('o mesmo recurso sob dois pais é marcado como o mesmo recurso e contado uma vez', async () => {
    const user = userEvent.setup();
    render(<Harness />);
    await user.selectOptions(screen.getByLabelText('Perspectiva'), 'ferramentas');
    // expandir equipe, toolkit e fonte
    for (let i = 0; i < 6; i += 1) {
      const fechado = screen.queryAllByRole('button', { name: 'Expandir' }).find((b) => !(b as HTMLButtonElement).disabled);
      if (!fechado) break;
      await user.click(fechado);
    }
    const linhas = within(screen.getByTestId('tree')).getAllByRole('treeitem');
    const consultas = linhas.filter((l) => l.getAttribute('data-resource') === 'lcs:exemplo/tool/consultar_pedido');
    expect(consultas).toHaveLength(2);
    expect(consultas.filter((l) => l.hasAttribute('data-repeated'))).toHaveLength(1);
    expect(within(consultas[1]).getByText('mesmo recurso')).toBeInTheDocument();
    const [unicos, total] = /(\d+) recurso\(s\) único\(s\) em (\d+) linha/.exec(screen.getByTestId('tree-count').textContent!)!.slice(1).map(Number);
    expect(unicos).toBeLessThan(total);
  });

  it('um recurso sem filhos na perspectiva diz isso', () => {
    render(<Harness inicial={{ path: [raiz, 'lcs:exemplo/team/atendimento', 'lcs:exemplo/agent/atendimento:atendimento', 'lcs:exemplo/objective/atendimento:atendimento:responder', 'lcs:exemplo/tool/saude'] }} />);
    expect(screen.getByTestId('cards-empty')).toHaveTextContent('não tem filhos');
  });
});
