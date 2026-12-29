/**
 * Formas das leituras v2 do framework (`docs/ProjectDescriptor.v2.schema.json`, `docs/ProjectGraph.v2.schema.json`).
 * O OpenAPI descreve essas respostas como objeto livre, então os tipos vêm dos JSON Schemas publicados.
 * Só tipos: nenhuma regra de domínio mora aqui.
 */

export interface UnknownItem { code: string; detail: string }

export interface GraphNode {
  id: string;
  kind: string;
  tipo: string;
  rotulo: string;
  db_id?: number;
  consumer?: string;
  modo?: string;
  status?: string;
  executor?: string;
  efeito?: string;
  liberacao?: string;
  contrato_digest?: string;
  tipo_fonte?: string;
  estado?: string;
}

export interface GraphEdge { de: string; para: string; relacao: string; origin: string; obrigatorio?: boolean }

export interface ProjectGraph {
  formato: 'langchain-seif.project-graph.v2';
  nodes: GraphNode[];
  edges: GraphEdge[];
  unknowns: UnknownItem[];
  maxNodes: number;
  truncated: boolean;
}

export type PreflightStatus = 'READY' | 'READY_WITH_UNKNOWNS' | 'BLOCKED';

export interface DescriptorObjective { id: string; db_id: number; nome: string }
export interface DescriptorConsumer {
  id: string;
  db_id: number;
  agente: string;
  consumer_id: string | null;
  objetivos: DescriptorObjective[];
}
export interface DescriptorTeam {
  id: string;
  db_id: number;
  nome: string;
  consumers: DescriptorConsumer[];
  preflight?: { status: PreflightStatus; agentes: { agente: string; status: PreflightStatus }[] };
}

export interface DescriptorOperation {
  id: string;
  effect: 'read' | 'write_local' | 'write_remote' | 'approve';
  gate: 'none' | 'operator' | 'approver';
  roles: string[];
  availability: 'available' | 'unavailable';
  reason_code?: string;
  surface: string;
}

export interface DescriptorView {
  arquivo: string;
  id: string | null;
  versao?: number;
  titulo?: string;
  valida: boolean;
  codigos: string[];
  digest?: string;
  aceite_local: boolean;
  manifesto?: ViewManifest;
}

/** Um manifesto `seif.view.v1`: o Studio o carrega e o devolve sem interpretar o que há dentro. */
export type ViewManifest = Record<string, unknown> & { id: string; version: number; title: string };

export interface DescriptorRelease {
  id?: string;
  pasta: string;
  integridade_interna: boolean;
  digest_declarado?: string;
  policy_digest?: string;
  motivo?: string;
}

export interface ProjectDescriptor {
  formato: 'langchain-seif.project-descriptor.v2';
  projeto: { id: string; ref: string; nome: string | null; formato_versao: number | null; seif_habilitado: boolean };
  tipo: 'unitario' | 'composto';
  membros: { id: string; caminho: string; digest_esperado: string; papel: string }[];
  destinos: { id: string; tipo: string; modo: string; consumers: string[] }[];
  equipes: DescriptorTeam[];
  aceites: { pendentes: string[] };
  tools: Record<'total' | 'liberado' | 'quarentena' | 'bloqueado' | 'obsoletas' | 'nao_classificadas', number>;
  releases: DescriptorRelease[];
  pendente: { tipo: string; ref: string; motivo: string }[];
  unknowns: UnknownItem[];
  operations: DescriptorOperation[];
  views?: DescriptorView[];
}

export interface ExecutionSummary {
  execucao_id: string;
  registrado_em: string;
  release_digest: string | null;
  observado_por: string;
  chamadas: number;
  digest: string;
  integro: boolean;
}
export interface ExecutionList { itens: ExecutionSummary[]; total: number; limit: number; offset: number; unknowns: UnknownItem[] }

export interface PreflightFinding { status?: string; codigo?: string; mensagem?: string; [chave: string]: unknown }
export interface PreflightResult { agente_id: number; status: PreflightStatus; achados: PreflightFinding[] }

export interface ViewPackage { digest: string; arquivos: { caminho: string; conteudo: string }[] }
export interface ViewSaveResult {
  id: string;
  arquivo: string;
  digest: string;
  digest_anterior: string | null;
  versao: number;
  aceite_local: boolean;
  aceite_pendente: boolean;
  comando_de_aceite: string | null;
}

export interface RoleCapabilityScope {
  repos?: string[];
  paths?: string[];
  worktree?: string;
}

export interface RoleCapability {
  action: string;
  scope: RoleCapabilityScope;
}

export interface RoleCapabilitiesProfile {
  schema: 'SEIF-ROLE-CAPABILITIES-v1';
  roles: { id: string; capabilities: RoleCapability[] }[];
}

export interface CapabilityRequest {
  schema: 'SEIF-CAPABILITY-REQUEST-v1';
  id: string;
  agent: string;
  role: string;
  session: string;
  action: string;
  scope: RoleCapabilityScope;
  reason: string;
  status: 'requested' | 'approved' | 'rejected' | 'withdrawn';
  requested_at: string;
  decided_at?: string;
  approval_evidence?: { kind: string; ref: string; approver: string };
  rejection_reason?: string;
}

export interface CapabilityEvent {
  event: 'role capability allow' | 'role capability deny';
  decision: 'allow' | 'deny';
  agent: string;
  role: string;
  session?: string;
  action?: string;
  scope?: RoleCapabilityScope;
  rule?: string;
  reason?: string;
  timestamp?: string;
}
