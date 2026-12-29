import type { GraphEdge, GraphNode, ProjectGraph } from '../api/types';

/**
 * Navegação sobre o grafo v2: só apresentação. O grafo diz quais recursos existem e quem os afirma; este módulo escolhe
 * por quais arestas descer em cada perspectiva e em que granularidade, sem inventar recurso nem relação.
 *
 * Um recurso é uma entidade só (um id `lcs:`). Se vários pais o alcançam, ele aparece sob cada um, como referência ao mesmo
 * recurso, e a contagem de recursos únicos não cresce.
 */

export interface Perspective {
  id: 'composicao' | 'ferramentas' | 'politicas';
  label: string;
  /** Relações que a perspectiva segue ao descer. */
  relations: ReadonlySet<string>;
  /** Níveis de granularidade, do mais grosso ao mais fino; cada nível agrupa kinds. */
  levels: { id: string; label: string; kinds: readonly string[] }[];
}

export const PERSPECTIVES: readonly Perspective[] = [
  {
    id: 'composicao',
    label: 'Composição',
    relations: new Set(['contem', 'tem', 'persegue', 'segue_papel', 'le_contexto', 'ancora_por', 'include', 'exclude']),
    levels: [
      { id: 'project', label: 'Projeto', kinds: ['project'] },
      { id: 'team', label: 'Equipe', kinds: ['team'] },
      { id: 'agent', label: 'Agente', kinds: ['agent'] },
      { id: 'objective', label: 'Objetivo', kinds: ['objective'] },
      { id: 'detail', label: 'Perfil, contexto e fonte', kinds: ['profile', 'context', 'source', 'flow', 'tool', 'skill'] },
    ],
  },
  {
    id: 'ferramentas',
    label: 'Ferramentas',
    relations: new Set(['contem', 'usa', 'agrupa', 'fornece', 'inclui']),
    levels: [
      { id: 'project', label: 'Projeto', kinds: ['project'] },
      { id: 'team', label: 'Equipe', kinds: ['team'] },
      { id: 'toolkit', label: 'Toolkit', kinds: ['toolkit'] },
      { id: 'source', label: 'Fonte', kinds: ['source'] },
      { id: 'tool', label: 'Tool', kinds: ['tool'] },
      { id: 'contract', label: 'Contrato', kinds: ['contract'] },
    ],
  },
  {
    id: 'politicas',
    label: 'Políticas',
    relations: new Set(['contem', 'sujeita_a', 'usa', 'cumprida_por']),
    levels: [
      { id: 'project', label: 'Projeto', kinds: ['project'] },
      { id: 'team', label: 'Equipe', kinds: ['team'] },
      { id: 'detail', label: 'Toolkit, invariante e capacidade', kinds: ['toolkit', 'invariant', 'capability', 'profile', 'tool'] },
    ],
  },
];

export const perspectiveById = (id: Perspective['id']): Perspective => PERSPECTIVES.find((p) => p.id === id) ?? PERSPECTIVES[0];

export interface ExplorerIndex {
  nodes: Map<string, GraphNode>;
  out: Map<string, GraphEdge[]>;
  inn: Map<string, GraphEdge[]>;
}

export function buildIndex(graph: Pick<ProjectGraph, 'nodes' | 'edges'>): ExplorerIndex {
  const nodes = new Map<string, GraphNode>();
  for (const node of graph.nodes) if (!nodes.has(node.id)) nodes.set(node.id, node);
  const out = new Map<string, GraphEdge[]>();
  const inn = new Map<string, GraphEdge[]>();
  for (const edge of graph.edges) {
    if (!nodes.has(edge.de) || !nodes.has(edge.para)) continue; // grafo truncado: a ponta que falta não vira recurso
    (out.get(edge.de) ?? out.set(edge.de, []).get(edge.de)!).push(edge);
    (inn.get(edge.para) ?? inn.set(edge.para, []).get(edge.para)!).push(edge);
  }
  return { nodes, out, inn };
}

export const CONTRACT_SUFFIX = '#contrato';

/** O contrato de uma tool é uma vista do próprio recurso: um nó virtual, com os mesmos atributos. */
export function contractNode(tool: GraphNode): GraphNode {
  return { ...tool, id: tool.id + CONTRACT_SUFFIX, kind: 'contract', tipo: 'contrato', rotulo: `contrato de ${tool.rotulo}` };
}

export const isContract = (id: string): boolean => id.endsWith(CONTRACT_SUFFIX);

export function nodeById(index: ExplorerIndex, id: string): GraphNode | undefined {
  if (isContract(id)) {
    const tool = index.nodes.get(id.slice(0, -CONTRACT_SUFFIX.length));
    return tool ? contractNode(tool) : undefined;
  }
  return index.nodes.get(id);
}

export function levelIndex(perspective: Perspective, kind: string): number {
  const i = perspective.levels.findIndex((l) => l.kinds.includes(kind));
  return i === -1 ? perspective.levels.length - 1 : i;
}

const KIND_ORDER = ['team', 'toolkit', 'agent', 'objective', 'profile', 'context', 'flow', 'source', 'tool', 'invariant', 'capability', 'skill'];
const kindRank = (kind: string): number => { const i = KIND_ORDER.indexOf(kind); return i === -1 ? KIND_ORDER.length : i; };

export const sortNodes = (a: GraphNode, b: GraphNode): number => kindRank(a.kind) - kindRank(b.kind) || a.rotulo.localeCompare(b.rotulo, 'pt-BR') || a.id.localeCompare(b.id);

/** Filhos de um recurso na perspectiva, até o nível de granularidade pedido. */
export function childrenOf(index: ExplorerIndex, id: string, perspective: Perspective, level: number): GraphNode[] {
  if (isContract(id)) return [];
  const node = index.nodes.get(id);
  if (!node) return [];
  const filhos = new Map<string, GraphNode>();
  const parentLevel = levelIndex(perspective, node.kind);
  for (const edge of index.out.get(id) ?? []) {
    if (!perspective.relations.has(edge.relacao)) continue;
    const alvo = index.nodes.get(edge.para);
    if (alvo && levelIndex(perspective, alvo.kind) <= level && levelIndex(perspective, alvo.kind) > parentLevel) filhos.set(alvo.id, alvo);
  }
  const lista = [...filhos.values()].sort(sortNodes);
  const contractLevel = perspective.levels.findIndex((l) => l.kinds.includes('contract'));
  if (node.kind === 'tool' && contractLevel !== -1 && contractLevel <= level) lista.push(contractNode(node));
  return lista;
}

export function roots(index: ExplorerIndex): GraphNode[] {
  const projetos = [...index.nodes.values()].filter((n) => n.kind === 'project');
  return (projetos.length ? projetos : [...index.nodes.values()].filter((n) => !(index.inn.get(n.id)?.length))).sort(sortNodes);
}

export interface TreeRow {
  /** Chave do caminho: a mesma entidade sob dois pais tem duas chaves. */
  key: string;
  node: GraphNode;
  depth: number;
  path: string[];
  hasChildren: boolean;
  expanded: boolean;
  /** O recurso já apareceu antes na árvore (outro pai): é referência ao mesmo recurso, não outra cópia. */
  repeated: boolean;
}

export const pathKey = (path: readonly string[]): string => path.join(' > ');

export function flatten(index: ExplorerIndex, perspective: Perspective, level: number, expanded: ReadonlySet<string>): TreeRow[] {
  const rows: TreeRow[] = [];
  const vistos = new Set<string>();
  const visitar = (node: GraphNode, path: string[]): void => {
    const key = pathKey(path);
    const filhos = childrenOf(index, node.id, perspective, level);
    const aberto = expanded.has(key);
    rows.push({ key, node, depth: path.length - 1, path, hasChildren: filhos.length > 0, expanded: aberto && filhos.length > 0, repeated: vistos.has(node.id) });
    vistos.add(node.id);
    if (!aberto) return;
    for (const filho of filhos) {
      if (path.includes(filho.id)) continue; // ciclo
      visitar(filho, [...path, filho.id]);
    }
  };
  for (const raiz of roots(index)) visitar(raiz, [raiz.id]);
  return rows;
}

/** Quantos recursos distintos a lista de linhas mostra (referências repetidas contam uma vez). */
export const uniqueResources = (rows: readonly TreeRow[]): number => new Set(rows.map((r) => r.node.id)).size;

/** Todos os caminhos expandíveis até o nível, para "expandir tudo". */
export function allKeys(index: ExplorerIndex, perspective: Perspective, level: number): Set<string> {
  const chaves = new Set<string>();
  const visitar = (id: string, path: string[]): void => {
    const filhos = childrenOf(index, id, perspective, level);
    if (!filhos.length) return;
    chaves.add(pathKey(path));
    for (const filho of filhos) if (!path.includes(filho.id)) visitar(filho.id, [...path, filho.id]);
  };
  for (const raiz of roots(index)) visitar(raiz.id, [raiz.id]);
  return chaves;
}

/** Menor caminho da raiz até o recurso na perspectiva (nível máximo), ou `null` se a perspectiva não o alcança. */
export function findPath(index: ExplorerIndex, perspective: Perspective, id: string): string[] | null {
  const alvo = isContract(id) ? id : id;
  const nivel = perspective.levels.length - 1;
  const fila: string[][] = roots(index).map((r) => [r.id]);
  const vistos = new Set<string>();
  while (fila.length) {
    const caminho = fila.shift()!;
    const atual = caminho[caminho.length - 1];
    if (atual === alvo) return caminho;
    if (vistos.has(atual)) continue;
    vistos.add(atual);
    for (const filho of childrenOf(index, atual, perspective, nivel)) fila.push([...caminho, filho.id]);
  }
  return null;
}

export function breadcrumb(index: ExplorerIndex, path: readonly string[]): GraphNode[] {
  return path.map((id) => nodeById(index, id)).filter((n): n is GraphNode => n !== undefined);
}

export interface Occurrence { perspective: Perspective; parents: GraphNode[] }

/** Em quais perspectivas, e sob quais pais, o recurso aparece. */
export function occurrences(index: ExplorerIndex, id: string): Occurrence[] {
  const baseId = isContract(id) ? id.slice(0, -CONTRACT_SUFFIX.length) : id;
  return PERSPECTIVES.map((perspective) => {
    const pais = new Map<string, GraphNode>();
    for (const edge of index.inn.get(baseId) ?? []) {
      const pai = index.nodes.get(edge.de);
      if (pai && perspective.relations.has(edge.relacao)) pais.set(pai.id, pai);
    }
    return { perspective, parents: [...pais.values()].sort(sortNodes) };
  }).filter((o) => o.parents.length > 0);
}

export interface RelationGroup { relacao: string; direction: 'out' | 'in'; items: { node: GraphNode; origin: string }[] }

/** Todas as relações do recurso, agrupadas, para o inspector (inclusive as que nenhuma perspectiva segue). */
export function relationsOf(index: ExplorerIndex, id: string): RelationGroup[] {
  const grupos = new Map<string, RelationGroup>();
  const adicionar = (edge: GraphEdge, direction: 'out' | 'in'): void => {
    const outro = index.nodes.get(direction === 'out' ? edge.para : edge.de);
    if (!outro) return;
    const chave = `${direction}:${edge.relacao}`;
    const grupo = grupos.get(chave) ?? { relacao: edge.relacao, direction, items: [] };
    grupo.items.push({ node: outro, origin: edge.origin });
    grupos.set(chave, grupo);
  };
  for (const edge of index.out.get(id) ?? []) adicionar(edge, 'out');
  for (const edge of index.inn.get(id) ?? []) adicionar(edge, 'in');
  return [...grupos.values()].sort((a, b) => a.direction.localeCompare(b.direction) || a.relacao.localeCompare(b.relacao));
}
