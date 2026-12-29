import type { Credentials } from '../api/client';
import type { ApiPath } from '../api/client';
import type { DescriptorOperation, GraphNode, ProjectDescriptor } from '../api/types';
import { buildReleaseCommand, acceptAllCommand } from './commands';

/**
 * Ações de composição: só o que a API já expõe, cada uma ligada a uma operação que o descritor declara.
 * O Studio não decide papel nem efeito: lê `operations[]` e o que o operador configurou. O que não tem superfície
 * fica indisponível com o motivo, sem botão falso.
 */

export interface FieldDef {
  name: string;
  label: string;
  kind: 'text' | 'textarea' | 'select' | 'number';
  options?: { value: string; label: string }[];
  /** Opções vindas da API em vez de fixas. */
  optionsFrom?: 'perfis';
  required?: boolean;
  help?: string;
}

export type CurrentFrom = 'equipe' | 'toolkit' | 'comando' | 'perfil-do-objetivo';

export interface ActionDef {
  id: string;
  label: string;
  /** Operação declarada em `operations[]` do descritor. */
  operationId: string;
  method: 'POST' | 'PUT' | 'PATCH';
  path: ApiPath;
  mode: 'update' | 'create';
  applies: (node: GraphNode) => boolean;
  /** Parâmetros de caminho, do id do banco do recurso (`db_id`, informativo no grafo). */
  params: (node: GraphNode) => Record<string, number>;
  fields: FieldDef[];
  currentFrom?: CurrentFrom;
  /** Corpo da requisição a partir do que o formulário preencheu. Campo vazio não é enviado. */
  body: (values: Record<string, string>, node: GraphNode) => Record<string, unknown>;
}

const dbId = (node: GraphNode): Record<string, number> => ({ id: node.db_id ?? -1 });
const preenchidos = (values: Record<string, string>, nomes: string[]): Record<string, unknown> =>
  Object.fromEntries(nomes.filter((n) => (values[n] ?? '').trim() !== '').map((n) => [n, values[n].trim()]));

export const ACTIONS: readonly ActionDef[] = [
  {
    id: 'equipe.atualizar', label: 'Editar equipe', operationId: 'equipe.atualizar', method: 'PUT', path: '/api/equipes/{equipe_id}', mode: 'update',
    applies: (n) => n.kind === 'team', params: (n) => ({ equipe_id: dbId(n).id }), currentFrom: 'equipe',
    fields: [{ name: 'nome', label: 'Nome', kind: 'text' }, { name: 'descricao', label: 'Descrição', kind: 'textarea' }],
    body: (v) => preenchidos(v, ['nome', 'descricao']),
  },
  {
    id: 'toolkit.atualizar', label: 'Editar toolkit', operationId: 'toolkit.atualizar', method: 'PUT', path: '/api/toolkits/{toolkit_id}', mode: 'update',
    applies: (n) => n.kind === 'toolkit', params: (n) => ({ toolkit_id: dbId(n).id }), currentFrom: 'toolkit',
    fields: [{ name: 'nome', label: 'Nome', kind: 'text' }, { name: 'descricao', label: 'Descrição', kind: 'textarea' }],
    body: (v) => preenchidos(v, ['nome', 'descricao']),
  },
  {
    id: 'comando.classificar', label: 'Liberação e classificação da tool', operationId: 'comando.classificar', method: 'PATCH',
    path: '/api/comandos/{comando_id}', mode: 'update',
    applies: (n) => n.kind === 'tool', params: (n) => ({ comando_id: dbId(n).id }), currentFrom: 'comando',
    fields: [
      { name: 'liberacao', label: 'Liberação', kind: 'select', options: [{ value: 'quarentena', label: 'quarentena' }, { value: 'liberado', label: 'liberado' }, { value: 'bloqueado', label: 'bloqueado' }] },
      { name: 'efeito', label: 'Efeito', kind: 'select', options: [{ value: 'read', label: 'read (lê)' }, { value: 'write', label: 'write (escreve)' }] },
      { name: 'motivo', label: 'Motivo da mudança', kind: 'textarea' },
      { name: 'revisor', label: 'Revisor', kind: 'text' },
    ],
    body: (v) => {
      const corpo = preenchidos(v, ['liberacao', 'efeito', 'motivo', 'revisor']);
      if (corpo.efeito !== undefined) corpo.efeito_classificado = true;
      return corpo;
    },
  },
  {
    id: 'agente.criar', label: 'Novo agente na equipe', operationId: 'agente.criar', method: 'POST', path: '/api/agentes', mode: 'create',
    applies: (n) => n.kind === 'team', params: () => ({}),
    fields: [
      { name: 'nome', label: 'Nome', kind: 'text', required: true },
      { name: 'modelo', label: 'Modelo', kind: 'text', required: true },
      { name: 'consumer_id', label: 'Consumer (id do motor)', kind: 'text' },
      { name: 'papel', label: 'Papel', kind: 'textarea' },
    ],
    body: (v, n) => ({ equipe_id: n.db_id, ...preenchidos(v, ['nome', 'modelo', 'consumer_id', 'papel']) }),
  },
  {
    id: 'objetivo.criar', label: 'Novo objetivo do agente', operationId: 'objetivo.criar', method: 'POST', path: '/api/agentes/{agente_id}/objetivos', mode: 'create',
    applies: (n) => n.kind === 'agent', params: (n) => ({ agente_id: dbId(n).id }),
    fields: [
      { name: 'nome', label: 'Nome (id do motor)', kind: 'text', required: true },
      { name: 'modo', label: 'Modo', kind: 'select', options: [{ value: 'agentico', label: 'agentico' }, { value: 'rotina', label: 'rotina' }] },
    ],
    body: (v) => preenchidos(v, ['nome', 'modo']),
  },
  {
    id: 'objetivo.perfil.definir', label: 'Perfil do objetivo', operationId: 'objetivo.perfil.definir', method: 'PUT', path: '/api/objetivos/{objetivo_id}/perfil', mode: 'update',
    applies: (n) => n.kind === 'objective', params: (n) => ({ objetivo_id: dbId(n).id }), currentFrom: 'perfil-do-objetivo',
    fields: [{ name: 'perfil_id', label: 'Perfil de papel', kind: 'select', optionsFrom: 'perfis', help: 'Vazio remove o perfil.' }],
    body: (v) => ({ perfil_id: (v.perfil_id ?? '') === '' ? null : Number(v.perfil_id) }),
  },
];

export interface Availability { available: boolean; reason?: string }

export function operationAvailability(descriptor: ProjectDescriptor | undefined, operationId: string, credentials: Credentials): Availability {
  if (!descriptor) return { available: false, reason: 'O descritor do projeto ainda não foi lido.' };
  const op: DescriptorOperation | undefined = descriptor.operations.find((o) => o.id === operationId);
  if (!op) return { available: false, reason: `A API não declara a operação ${operationId}.` };
  if (op.availability !== 'available') return { available: false, reason: `Indisponível na API (${op.reason_code ?? 'sem motivo declarado'}).` };
  if (op.gate === 'operator' && !credentials.operator) return { available: false, reason: 'Precisa do token de operador (X-Operator-Token): informe-o na conexão.' };
  if (op.gate === 'approver' && !credentials.approver) return { available: false, reason: 'Precisa do token de aprovador.' };
  return { available: true };
}

export interface Gap { id: string; label: string; reason: string; command?: string; appliesTo: (node: GraphNode) => boolean }

/** O que o Studio não oferece porque o framework não tem superfície HTTP para isso. Um teste confere cada lacuna contra o OpenAPI. */
export const gaps = (node: GraphNode): Gap[] => GAPS.filter((g) => g.appliesTo(node)).map((g) =>
  g.id === 'release.construir' && node.db_id !== undefined ? { ...g, command: buildReleaseCommand(node.db_id) } : g);

export const GAPS: readonly Gap[] = [
  { id: 'agente.atualizar', label: 'Editar agente', appliesTo: (n) => n.kind === 'agent', reason: 'A API só cria agentes (POST /api/agentes). Não há rota para editar um agente existente.' },
  { id: 'objetivo.atualizar', label: 'Editar objetivo', appliesTo: (n) => n.kind === 'objective', reason: 'A API só cria objetivos e associa tools a eles. Não há rota para editar nem remover um objetivo.' },
  { id: 'release.construir', label: 'Construir release', appliesTo: (n) => n.kind === 'team', reason: 'Construir release não tem rota HTTP. Rode no terminal do projeto.' },
  { id: 'projeto.aceitar', label: 'Aceitar arquivos de segurança', appliesTo: (n) => n.kind === 'project', reason: 'O aceite é local e exige o operador no terminal: o Studio mostra o comando e não o contorna.', command: acceptAllCommand() },
];

/** Rota HTTP de cada lacuna que deve continuar ausente do OpenAPI (o teste falha quando a API passar a oferecê-la). */
export const ABSENT_ROUTES: readonly { gap: string; path: string; method: 'put' | 'patch' | 'delete' | 'post' }[] = [
  { gap: 'agente.atualizar', path: '/api/agentes/{agente_id}', method: 'put' },
  { gap: 'agente.atualizar', path: '/api/agentes/{agente_id}', method: 'patch' },
  { gap: 'objetivo.atualizar', path: '/api/objetivos/{objetivo_id}', method: 'put' },
];
