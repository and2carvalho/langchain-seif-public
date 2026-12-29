import type { paths } from './schema';

/** Papéis do framework. Os tokens vivem só em memória (ver `session.ts`): nunca em storage, cookie ou URL. */
export interface Credentials { operator?: string; observer?: string; approver?: string }

export type Intent =
  /** Leitura do projeto: observador ou operador. */
  | 'read'
  /** Escrita: só operador. */
  | 'write'
  /** Aprovações: observador ou aprovador. */
  | 'approvals';

const LOOPBACK_HOSTS = new Set(['127.0.0.1', 'localhost', '[::1]']);

/** Base de API: loopback legado ou URL HTTPS publicada pela API do projeto. */
export function parseApiBase(text: string, declaradas: string[] = []): URL | null {
  let url: URL;
  try { url = new URL(text.trim()); } catch { return null; }
  if (url.protocol !== 'http:' && url.protocol !== 'https:') return null;
  if (url.username || url.password || url.search || url.hash) return null;
  if (url.pathname !== '/') return null;
  if (!LOOPBACK_HOSTS.has(url.hostname) && (url.protocol !== 'https:' || !declaradas.includes(url.origin))) return null;
  return url;
}

/** Mantém o nome histórico usado nos testes e integrações locais. */
export const parseLoopbackBase = (text: string): URL | null => parseApiBase(text);

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly violations: { codigo: string; caminho: string; mensagem: string }[];
  constructor(status: number, code: string, message: string, violations: ApiError['violations'] = []) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
    this.violations = violations;
  }
}

type Json = Record<string, unknown>;
const isRecord = (v: unknown): v is Json => typeof v === 'object' && v !== null && !Array.isArray(v);

/**
 * Algumas rotas antigas levantam `HTTPException(detail={...})` e o handler do framework põe o `str()` do dict em `mensagem`.
 * Quando é isso, o Studio mostra só o texto de `mensagem`.
 */
export function plainMessage(texto: string): string {
  const achado = /^\{'mensagem': (?:'((?:[^'\\]|\\.)*)'|"((?:[^"\\]|\\.)*)")/.exec(texto);
  return achado ? (achado[1] ?? achado[2]).replace(/\\(.)/g, '$1') : texto;
}

/** Lê o corpo de erro nos formatos do framework: `{erro:{codigo,mensagem}}`, `{detail:{erro:...}}`, `{detail:"..."}` ou 422 do FastAPI. */
export function parseError(status: number, body: unknown): ApiError {
  let detail: unknown = body;
  if (isRecord(body) && 'detail' in body) detail = body.detail;
  if (isRecord(detail) && isRecord(detail.erro)) {
    const erro = detail.erro;
    const violations = Array.isArray(erro.violacoes) ? (erro.violacoes as ApiError['violations']) : [];
    return new ApiError(status, String(erro.codigo ?? `http_${status}`), plainMessage(String(erro.mensagem ?? `HTTP ${status}`)), violations);
  }
  if (isRecord(detail) && typeof detail.mensagem === 'string') return new ApiError(status, `http_${status}`, detail.mensagem);
  if (typeof detail === 'string') return new ApiError(status, `http_${status}`, detail);
  if (Array.isArray(detail)) {
    const texto = detail.map((d) => (isRecord(d) ? `${(d.loc as unknown[] | undefined)?.join('.') ?? ''}: ${String(d.msg ?? '')}` : String(d))).join('; ');
    return new ApiError(status, 'validacao', texto || `HTTP ${status}`);
  }
  return new ApiError(status, `http_${status}`, `HTTP ${status}`);
}

/** Cabeçalhos da intenção. Ordem de preferência: o papel mais fraco que serve (observador antes de operador). */
export function headersFor(intent: Intent, credentials: Credentials): Record<string, string> {
  if (intent === 'write') return credentials.operator ? { 'X-Operator-Token': credentials.operator } : {};
  if (intent === 'approvals') {
    if (credentials.approver) return { 'X-Approver-Token': credentials.approver };
    return credentials.observer ? { 'X-Observer-Token': credentials.observer } : {};
  }
  if (credentials.observer) return { 'X-Observer-Token': credentials.observer };
  return credentials.operator ? { 'X-Operator-Token': credentials.operator } : {};
}

export type ApiPath = keyof paths | (string & {});

/** Preenche `{param}` de um caminho que existe no OpenAPI gerado; o tipo recusa um caminho inexistente. */
export function fill<P extends ApiPath>(template: P, params: Record<string, string | number> = {}): string {
  return template.replace(/\{(\w+)\}/g, (_m, nome: string) => {
    const valor = params[nome];
    if (valor === undefined) throw new Error(`falta o parâmetro ${nome} de ${template}`);
    return encodeURIComponent(String(valor));
  });
}

export interface RequestOptions {
  intent?: Intent;
  query?: Record<string, string | number | boolean | undefined>;
  body?: unknown;
  signal?: AbortSignal;
}

export interface Api {
  readonly baseUrl: string;
  request<T>(method: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE', path: string, options?: RequestOptions): Promise<T>;
}

export function createApi(baseUrl: string, getCredentials: () => Credentials, fetchImpl: typeof fetch = (...a) => fetch(...a), declaradas: string[] = []): Api {
  const base = parseApiBase(baseUrl, declaradas);
  if (!base) throw new Error('A API precisa estar em loopback ou ser HTTPS e estar declarada pela API do projeto.');
  const origin = base.origin;
  return {
    baseUrl: origin,
    async request<T>(method: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE', path: string, options: RequestOptions = {}): Promise<T> {
      const url = new URL(path, origin);
      if (url.origin !== origin) throw new Error('caminho fora da origem da API');
      for (const [chave, valor] of Object.entries(options.query ?? {})) if (valor !== undefined) url.searchParams.set(chave, String(valor));
      const headers: Record<string, string> = { Accept: 'application/json', ...headersFor(options.intent ?? (method === 'GET' ? 'read' : 'write'), getCredentials()) };
      const init: RequestInit = { method, headers, signal: options.signal, credentials: 'omit', cache: 'no-store', redirect: 'error' };
      if (options.body !== undefined) {
        headers['Content-Type'] = 'application/json';
        init.body = JSON.stringify(options.body);
      }
      let resposta: Response;
      try {
        resposta = await fetchImpl(url.toString(), init);
      } catch (erro) {
        if (erro instanceof DOMException && erro.name === 'AbortError') throw erro;
        throw new ApiError(0, 'sem_conexao', 'Sem resposta da API. Ela está de pé, e a origem do Studio está na allowlist CORS?');
      }
      const texto = await resposta.text();
      let corpo: unknown = null;
      if (texto) { try { corpo = JSON.parse(texto); } catch { corpo = texto; } }
      if (!resposta.ok) throw parseError(resposta.status, corpo);
      return corpo as T;
    },
  };
}
