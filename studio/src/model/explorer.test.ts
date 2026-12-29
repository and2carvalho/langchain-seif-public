import { describe, expect, it } from 'vitest';
import { PERSPECTIVES, allKeys, breadcrumb, buildIndex, childrenOf, contractNode, findPath, flatten, nodeById, occurrences, perspectiveById, relationsOf, roots, uniqueResources } from './explorer';
import { graph } from '../test/helpers';

const index = buildIndex(graph);
const composicao = perspectiveById('composicao');
const ferramentas = perspectiveById('ferramentas');
const ID = (kind: string, nome: string): string => graph.nodes.find((n) => n.kind === kind && n.rotulo === nome)!.id;
const rotulos = (rows: { node: { rotulo: string } }[]): string[] => rows.map((r) => r.node.rotulo);

describe('explorador por granularidade', () => {
  it('não transforma relações entre nós do mesmo nível em pai e filho e respeita o nível pedido', () => {
    const toolkit = { id: 'lcs:toolkit:1', kind: 'toolkit', tipo: 'toolkit', rotulo: 'kit' };
    const primeira = { id: 'lcs:tool:1', kind: 'tool', tipo: 'tool', rotulo: 'primeira' };
    const segunda = { id: 'lcs:tool:2', kind: 'tool', tipo: 'tool', rotulo: 'segunda' };
    const local = buildIndex({
      nodes: [toolkit, primeira, segunda],
      edges: [
        { de: toolkit.id, para: primeira.id, relacao: 'inclui', origin: 'test' },
        { de: primeira.id, para: segunda.id, relacao: 'inclui', origin: 'test' },
      ],
    });
    const nivelTool = ferramentas.levels.findIndex((nivel) => nivel.id === 'tool');
    const nivelToolkit = ferramentas.levels.findIndex((nivel) => nivel.id === 'toolkit');

    expect(childrenOf(local, primeira.id, ferramentas, nivelTool).map((node) => node.id)).toEqual([]);
    expect(childrenOf(local, toolkit.id, ferramentas, nivelToolkit).map((node) => node.id)).toEqual([]);
    expect(childrenOf(local, toolkit.id, ferramentas, nivelTool).map((node) => node.id)).toEqual([primeira.id]);
  });

  it('a raiz é o projeto e os ids são lcs', () => {
    const [raiz] = roots(index);
    expect(raiz.kind).toBe('project');
    expect(graph.nodes.every((n) => n.id.startsWith('lcs:'))).toBe(true);
  });

  it('desce projeto → equipe → agente → objetivo → perfil, contexto e tool', () => {
    const todas = allKeys(index, composicao, composicao.levels.length - 1);
    const linhas = flatten(index, composicao, composicao.levels.length - 1, todas);
    expect(rotulos(linhas).slice(0, 4)).toEqual(['exemplo', 'atendimento', 'atendente', 'responder']);
    const objetivo = linhas.find((l) => l.node.kind === 'objective')!;
    const filhos = childrenOf(index, objetivo.node.id, composicao, 4).map((n) => n.kind);
    expect(filhos).toEqual(expect.arrayContaining(['profile', 'context', 'tool']));
  });

  it('a granularidade corta os níveis abaixo do escolhido', () => {
    const porNivel = composicao.levels.map((_, nivel) => flatten(index, composicao, nivel, allKeys(index, composicao, nivel)).length);
    expect(porNivel[0]).toBe(1); // só o projeto
    expect(porNivel[1]).toBe(2); // + equipe
    expect(porNivel[2]).toBe(3); // + agente
    expect(porNivel[3]).toBe(4); // + objetivo
    expect(porNivel[4]).toBeGreaterThan(porNivel[3]);
    expect(flatten(index, composicao, 1, allKeys(index, composicao, 1)).some((l) => l.node.kind === 'agent')).toBe(false);
  });

  it('perspectiva de ferramentas: projeto → equipe → toolkit → fonte → tool → contrato', () => {
    const nivel = ferramentas.levels.length - 1;
    const linhas = flatten(index, ferramentas, nivel, allKeys(index, ferramentas, nivel));
    const caminho = linhas.find((l) => l.node.kind === 'contract')!.path.map((id) => nodeById(index, id)!.kind);
    expect(caminho).toEqual(['project', 'team', 'toolkit', 'source', 'tool', 'contract']);
  });

  it('recurso compartilhado aparece em várias perspectivas e sob vários pais sem duplicar o recurso', () => {
    const tool = ID('tool', 'consultar_pedido');
    const nivel = ferramentas.levels.length - 2; // até tool, sem contrato
    const linhas = flatten(index, ferramentas, nivel, allKeys(index, ferramentas, nivel));
    const ocorrenciasNaArvore = linhas.filter((l) => l.node.id === tool);
    expect(ocorrenciasNaArvore).toHaveLength(2); // sob a equipe e sob a fonte
    expect(ocorrenciasNaArvore.map((l) => l.repeated)).toEqual([false, true]);
    expect(new Set(ocorrenciasNaArvore.map((l) => l.key)).size).toBe(2);
    // uma entidade só: as linhas são mais do que os recursos
    expect(uniqueResources(linhas)).toBeLessThan(linhas.length);
    expect(uniqueResources(linhas)).toBe(new Set(linhas.map((l) => l.node.id)).size);
    // e em perspectivas diferentes
    const onde = occurrences(index, tool);
    expect(onde.map((o) => o.perspective.id)).toEqual(['composicao', 'ferramentas']);
    expect(onde.find((o) => o.perspective.id === 'ferramentas')!.parents.map((p) => p.rotulo)).toEqual(['atendimento', 'pedidos']);
    expect(index.nodes.size).toBe(new Set(graph.nodes.map((n) => n.id)).size);
  });

  it('breadcrumb e caminho até um recurso', () => {
    const tool = ID('tool', 'registrar_nota');
    const caminho = findPath(index, ferramentas, tool)!;
    expect(breadcrumb(index, caminho).map((n) => n.rotulo)).toEqual(['exemplo', 'atendimento', 'registrar_nota']);
    expect(findPath(index, composicao, ID('toolkit', 'atendimento-basico'))).toBeNull();
    expect(breadcrumb(index, [...caminho, tool + '#contrato']).at(-1)!.kind).toBe('contract');
  });

  it('o contrato é uma vista da própria tool, com os mesmos atributos', () => {
    const tool = graph.nodes.find((n) => n.id === ID('tool', 'registrar_nota'))!;
    const contrato = contractNode(tool);
    expect(contrato).toMatchObject({ kind: 'contract', efeito: 'write', liberacao: 'liberado' });
    expect(nodeById(index, contrato.id)).toEqual(contrato);
    expect(childrenOf(index, contrato.id, ferramentas, 5)).toEqual([]);
  });

  it('relações do recurso, com a origem de cada aresta', () => {
    const grupos = relationsOf(index, ID('tool', 'consultar_pedido'));
    const chaves = grupos.map((g) => `${g.direction}:${g.relacao}`);
    expect(chaves).toEqual(expect.arrayContaining(['in:fornece', 'in:inclui', 'in:include']));
    expect(grupos.find((g) => g.relacao === 'fornece')!.items[0].origin).toMatch(/^db:/);
  });

  it('grafo truncado: aresta para nó ausente é descartada, sem inventar recurso', () => {
    const parcial = buildIndex({ nodes: graph.nodes.slice(0, 3), edges: graph.edges });
    expect(parcial.nodes.size).toBe(3);
    expect([...parcial.out.values()].flat().every((e) => parcial.nodes.has(e.para))).toBe(true);
  });

  it('as perspectivas cobrem o que o grafo diz', () => {
    expect(PERSPECTIVES.map((p) => p.id)).toEqual(['composicao', 'ferramentas', 'politicas']);
    const politicas = perspectiveById('politicas');
    const nos = flatten(index, politicas, 2, allKeys(index, politicas, 2)).map((l) => l.node.kind);
    expect(nos).toEqual(expect.arrayContaining(['invariant', 'toolkit']));
  });
});
